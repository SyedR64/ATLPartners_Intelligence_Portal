#!/usr/bin/env python3
"""faa_cy_all_cargo_airports: FAA all-cargo landed weight by U.S. airport for the latest calendar year.
Market context only: airports (public FAA location IDs), no carrier, company or person rows.

Source (keyless, U.S. Federal Aviation Administration, Office of Airports)
    https://www.faa.gov/airports/planning_capacity/passenger_allcargo_stats/passenger   landing page
    https://www.faa.gov/airports/planning_capacity/passenger_allcargo_stats/passenger/ARP-CY<YYYY>-all-cargo-airports.xlsx
        one sheet, one row per airport with all-cargo landed weight of at least 100 million lbs in either year
        (the FAA's cargo-airport threshold) plus airports that fell to zero: Rank, RO (FAA region), ADO (Airports
        District Office), ST, Locid, Airport Name, City, Svc Lvl (P primary, CS non-primary commercial service, R
        reliever, GA general aviation), Hub (L, M, S, N or '-'), <YYYY> Landed Weight (lbs.), <YYYY-1> Landed Weight
        (lbs.), % Change (a fraction). Rank 9999 marks airports with no landed weight in the newer year.
        Landed weight is the weight of aircraft flying only cargo (all-cargo carriers) that landed at the airport,
        as reported for the Airport Improvement Program cargo entitlement.
    The newest CY<YYYY> link on the landing page is used. FAA publishes once a year (CY2025 in September 2026).

Outputs
    stage  <cache>/stage/faa_cy_all_cargo_airports/airports.jsonl.gz   every airport row in the file
    web    data/public/web/faa_cy_all_cargo_airports.json   top 100 airports by landed weight
    prov   data/public/provenance/faa_cy_all_cargo_airports.json

Usage
    python3 data/public/fetch/faa_cy_all_cargo_airports.py [--raw-dir DIR] [--stage-dir DIR] [--retrieved YYYY-MM-DD] [--top N] [--keep-raw]
"""
import argparse
import datetime as dt
import gzip
import hashlib
import json
import os
import re
import sys
import time
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
import zipfile

DATASET = "faa_cy_all_cargo_airports"
TITLE = "FAA all-cargo landed weight by U.S. airport, calendar year"
UA = "ATL-public-data/1.0"
HOME = os.path.expanduser("~")
REPO = os.path.abspath(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", ".."))
DEFAULT_RAW = os.path.join(HOME, "ATL", "public-data-cache", "raw", DATASET)
DEFAULT_STAGE = os.path.join(HOME, "ATL", "public-data-cache", "stage", DATASET)
WEB_PATH = os.path.join(REPO, "data", "public", "web", DATASET + ".json")
PROV_PATH = os.path.join(REPO, "data", "public", "provenance", DATASET + ".json")

PAGE = "https://www.faa.gov/airports/planning_capacity/passenger_allcargo_stats/passenger"
LINK_RE = re.compile(r'href="([^"]*ARP-CY(\d{4})-all-cargo-airports\.xlsx)"', re.I)
NS = "{http://schemas.openxmlformats.org/spreadsheetml/2006/main}"
SVC = {"P": "primary", "CS": "non-primary commercial service", "R": "reliever", "GA": "general aviation"}


def log(msg):
    print("[%s] %s" % (DATASET, msg), file=sys.stderr, flush=True)


def fetch(url, tries=3):
    for attempt in range(1, tries + 1):
        try:
            with urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": UA}), timeout=120) as r:
                return r.read(), dict(r.headers.items()), r.geturl()
        except Exception as e:  # noqa: BLE001
            log("GET %s attempt %d failed: %s" % (url, attempt, e))
            if attempt == tries:
                raise
            time.sleep(10 * attempt)


def write_jsonl_gz(path, rows):
    tmp = path + ".tmp"
    with gzip.open(tmp, "wt", encoding="utf-8") as f:
        for r in rows:
            f.write(json.dumps(r, separators=(",", ":"), ensure_ascii=False) + "\n")
    os.replace(tmp, path)


def colnum(ref):
    n = 0
    for ch in re.match(r"[A-Z]+", ref).group(0):
        n = n * 26 + ord(ch) - 64
    return n - 1


def read_xlsx(path):
    """First sheet as a list of {col_index: text}; small file, still streamed."""
    z = zipfile.ZipFile(path)
    ss = []
    if "xl/sharedStrings.xml" in z.namelist():
        for _, el in ET.iterparse(z.open("xl/sharedStrings.xml")):
            if el.tag == NS + "si":
                ss.append("".join(t.text or "" for t in el.iter(NS + "t")))
                el.clear()
    out = []
    for _, el in ET.iterparse(z.open("xl/worksheets/sheet1.xml")):
        if el.tag != NS + "row":
            continue
        d = {}
        for c in el.findall(NS + "c"):
            t = c.get("t")
            if t == "inlineStr":
                val = "".join(x.text or "" for x in c.iter(NS + "t"))
            else:
                v = c.find(NS + "v")
                if v is None:
                    continue
                val = ss[int(v.text)] if t == "s" else v.text
            d[colnum(c.get("r"))] = val
        el.clear()
        if d:
            out.append(d)
    return out


def to_int(v):
    try:
        return int(round(float(v)))
    except (TypeError, ValueError):
        return None


def to_float(v):
    try:
        return float(v)
    except (TypeError, ValueError):
        return None


def clean(v):
    v = re.sub(r"\s+", " ", (v or "")).strip()
    return None if v in ("", "-") else v


def main():
    t_start = time.time()
    ap = argparse.ArgumentParser()
    ap.add_argument("--raw-dir", default=DEFAULT_RAW)
    ap.add_argument("--stage-dir", default=DEFAULT_STAGE)
    ap.add_argument("--retrieved", default=dt.date.today().isoformat())
    ap.add_argument("--top", type=int, default=100)
    ap.add_argument("--keep-raw", action="store_true")
    a = ap.parse_args()
    os.makedirs(a.raw_dir, exist_ok=True)
    os.makedirs(a.stage_dir, exist_ok=True)

    page, _, _ = fetch(PAGE)
    html = page.decode("utf-8", "replace")
    links = sorted(set(LINK_RE.findall(html)), key=lambda m: int(m[1]))
    if not links:
        raise SystemExit("no ARP-CY<year>-all-cargo-airports.xlsx link on %s" % PAGE)
    href, year = links[-1]
    year = int(year)
    m = re.search(r"updated:\s*([A-Za-z]+, [A-Za-z]+ \d{1,2}, \d{4})", html)
    page_updated = dt.datetime.strptime(m.group(1), "%A, %B %d, %Y").date().isoformat() if m else None
    url = urllib.parse.urljoin(PAGE + "/", href)
    log("GET %s" % url)
    time.sleep(1)
    body, hdr, final_url = fetch(url)
    if body[:2] != b"PK":
        raise SystemExit("file is not an XLSX (zip) file")
    raw_path = os.path.join(a.raw_dir, url.rsplit("/", 1)[-1])
    with open(raw_path, "wb") as f:
        f.write(body)
    sha = hashlib.sha256(body).hexdigest()
    log("%d bytes, sha256 %s, Last-Modified %s" % (len(body), sha, hdr.get("Last-Modified")))

    rows = read_xlsx(raw_path)
    hdr_row = {k: re.sub(r"\s+", " ", v).strip() for k, v in rows[0].items()}
    want = {"Rank": None, "RO": None, "ADO": None, "ST": None, "Locid": None, "Airport Name": None, "City": None,
            "Svc Lvl": None, "Hub": None, "%d Landed Weight (lbs.)" % year: None,
            "%d Landed Weight (lbs.)" % (year - 1): None, "% Change": None}
    for k, v in hdr_row.items():
        if v in want:
            want[v] = k
    missing = [k for k, v in want.items() if v is None]
    if missing:
        raise SystemExit("columns missing from the header: %s (header %r)" % (missing, hdr_row))
    g = lambda r, k: r.get(want[k])  # noqa: E731

    stage, skipped = [], 0
    for r in rows[1:]:
        loc = clean(g(r, "Locid"))
        if not loc:
            skipped += 1
            continue
        w_new, w_old = to_int(g(r, "%d Landed Weight (lbs.)" % year)), to_int(g(r, "%d Landed Weight (lbs.)" % (year - 1)))
        rank = to_int(g(r, "Rank"))
        frac = to_float(g(r, "% Change"))
        stage.append({
            "year": year, "rank": rank if rank != 9999 else None, "rank_as_published": rank,
            "locid": loc, "airport_name": clean(g(r, "Airport Name")), "city": clean(g(r, "City")),
            "state": clean(g(r, "ST")), "faa_region": clean(g(r, "RO")), "faa_ado": clean(g(r, "ADO")),
            "service_level": clean(g(r, "Svc Lvl")), "hub": clean(g(r, "Hub")),
            "landed_weight_lbs": w_new, "landed_weight_lbs_prior_year": w_old,
            "change_pct_published": round(frac * 100, 2) if frac is not None else None,
            "change_lbs_calc": (w_new - w_old) if w_new is not None and w_old is not None else None,
        })
    stage.sort(key=lambda x: (x["rank"] is None, x["rank"] or 0, x["locid"]))
    write_jsonl_gz(os.path.join(a.stage_dir, "airports.jsonl.gz"), stage)
    log("stage written: airports %d rows (%d rows without a Locid skipped)" % (len(stage), skipped))

    ranked = sorted([x for x in stage if x["landed_weight_lbs"]], key=lambda x: -x["landed_weight_lbs"])
    top = ranked[:a.top]
    total = sum(x["landed_weight_lbs"] for x in ranked)
    web_rows = [[x["rank"], x["locid"], x["airport_name"], x["city"], x["state"], x["service_level"], x["hub"],
                 x["landed_weight_lbs"], x["landed_weight_lbs_prior_year"], x["change_lbs_calc"],
                 x["change_pct_published"], round(100.0 * x["landed_weight_lbs"] / total, 2)] for x in top]
    cols = ["rank", "locid", "airport_name", "city", "state", "service_level", "hub", "landed_weight_lbs_%d" % year,
            "landed_weight_lbs_%d" % (year - 1), "change_lbs_calc", "change_pct", "share_of_listed_pct_calc"]
    source_as_of = "%d-12-31" % year
    try:
        posted = dt.datetime.strptime(hdr.get("Last-Modified", ""), "%a, %d %b %Y %H:%M:%S %Z").date().isoformat()
    except ValueError:
        posted = None
    note = (
        "Dated snapshot of FAA all-cargo airport data for calendar year %d, not a running series: the figures cover "
        "January to December %d (source_as_of is the year's last day). FAA publishes these once a year, about nine "
        "months after the year ends (the CY%d file was last modified %s; landing page last updated %s). Rows: the "
        "top %d of %d listed airports by %d all-cargo landed weight, i.e. the total landing weight of aircraft "
        "carrying only cargo, a measure of freighter activity, not of cargo tonnage, and leaving out belly cargo on "
        "passenger flights. change_pct is FAA's own percent change; change_lbs_calc and share_of_listed_pct_calc "
        "(share of the landed weight of all listed airports) are computed here. locid is the FAA location ID. "
        "service_level: P primary, CS non-primary commercial service, R reliever, GA general aviation; hub: L, M, "
        "S, N = large, medium, small, non-hub."
        % (year, year, year, posted or "unknown", page_updated or "unknown", len(top), len(stage), year))
    web = {"dataset": DATASET, "title": "Top U.S. all-cargo airports by landed weight, CY%d (FAA)" % year,
           "source_url": PAGE, "retrieved": a.retrieved, "source_as_of": source_as_of, "note": note, "cols": cols,
           "rows": web_rows}
    with open(WEB_PATH, "w") as f:
        json.dump(web, f, separators=(",", ":"), ensure_ascii=False)
    log("web written: %d rows (%d bytes)" % (len(web_rows), os.path.getsize(WEB_PATH)))

    prov = {
        "dataset": DATASET,
        "title": TITLE,
        "publisher": "U.S. Federal Aviation Administration, Office of Airports (Air Carrier Activity Information System)",
        "source_url": PAGE,
        "sources": [{
            "url": url, "file": os.path.basename(raw_path), "retrieved": a.retrieved, "bytes": len(body), "sha256": sha,
            "source_as_of": source_as_of,
            "source_as_of_note": ("Calendar-year figures for %d; the file gives the year only, so its last day is "
                                  "used. Landing page 'updated' %s; HTTP Last-Modified %s." % (year, page_updated, hdr.get("Last-Modified"))),
            "note": "Newest ARP-CY<year>-all-cargo-airports.xlsx link on the landing page (CY%d); the server redirects to %s." % (year, final_url),
        }],
        "licence": "U.S. government work (FAA); no licence statement on the page.",
        "refresh": "Publisher: yearly (calendar-year data, posted about nine months after the year ends).",
        "filters": "All airport rows in the file are staged (%d); rows without a Locid skipped (%d). Web: top %d by landed weight." % (len(stage), skipped, a.top),
        "tables": {"airports": {
            "rows_source": len(rows) - 1, "rows_kept": len(stage),
            "rows_source_note": "data rows under the header",
            "fields": {
                "year": "calendar year of landed_weight_lbs", "rank": "Rank as published; null where FAA prints 9999 (no landed weight in the year)",
                "rank_as_published": "Rank as published", "locid": "Locid (FAA location ID)", "airport_name": "Airport Name",
                "city": "City", "state": "ST", "faa_region": "RO (FAA region code)", "faa_ado": "ADO (Airports District Office code)",
                "service_level": "Svc Lvl: P, CS, R, GA (%s)" % ", ".join("%s %s" % kv for kv in SVC.items()),
                "hub": "Hub: L, M, S, N; null where '-'",
                "landed_weight_lbs": "%d Landed Weight (lbs.)" % year,
                "landed_weight_lbs_prior_year": "%d Landed Weight (lbs.)" % (year - 1),
                "change_pct_published": "% Change as published (a fraction in the file) times 100",
                "change_lbs_calc": "landed_weight_lbs - landed_weight_lbs_prior_year (computed here)",
            }}},
        "web": {"file": "data/public/web/%s.json" % DATASET,
                "rule": "top %d airports by landed weight in CY%d, with prior year, change and share of all listed airports." % (a.top, year)},
        "keys": ["locid (FAA location ID; joins to other airport tables)"],
        "gaps": [
            "Landed weight counts all-cargo aircraft only; belly cargo on passenger flights is not included, so passenger hubs are understated.",
            "Landed weight measures aircraft weight, not the weight of cargo carried.",
            "Yearly only; the newest year is posted about nine months after it ends.",
            "The file lists airports above FAA's cargo-entitlement threshold in either year, not every airport with freighter traffic.",
        ],
        "person_rule": "Not applicable: airports only.",
        "person_rows_dropped": 0,
        "entity_match": "Not applicable: no company rows.",
        "runtime_s": round(time.time() - t_start, 1),
        "script": "data/public/fetch/%s.py" % DATASET,
    }
    with open(PROV_PATH, "w") as f:
        json.dump(prov, f, indent=1, ensure_ascii=False)
        f.write("\n")
    log("provenance written")
    if not a.keep_raw and os.path.exists(raw_path):
        os.remove(raw_path)
        log("raw file deleted")


if __name__ == "__main__":
    main()
