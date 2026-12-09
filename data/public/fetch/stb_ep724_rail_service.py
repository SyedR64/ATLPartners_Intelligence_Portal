#!/usr/bin/env python3
"""stb_ep724_rail_service: Class I railroad service metrics filed with the Surface Transportation Board (EP 724),
weekly: train speed, terminal dwell and cars online, last ~1 year. Market context only: railroads, no person rows.

Source (keyless, U.S. Surface Transportation Board)
    https://www.stb.gov/reports-data/rail-service-data/   page linking the consolidated workbook
    https://www.stb.gov/wp-content/uploads/files/rsir/All%20Class%201%20Railroads/EP724%20Consolidated%20Data%20through%20<YYYY-MM-DD>.xlsx
        one sheet; columns: Railroad/Region, Category No., Sub-Category, Measure, Variable, Sub-Variable, then one
        column per reporting week headed by an Excel date serial (from 2017-03-29). Rows used here:
          Category 1 'Average Train Speed (MPH)', Variable = train type or 'System'
          Category 2 'Average Terminal Dwell Time (Excluding Cars on Run Through Trains) (Hours)', Variable = yard or 'System'
          Category 3 'Cars On Line (Count)', Variable = car type or 'Total'
        Railroads: BNSF, CN (U.S. operations), CPKC (from 2025; CP and KCS before), CSX, NS, UP. 'Chicago' rows
        (Chicago gateway metrics) are not used. The file name carries its newest week; the link is read from the
        page each run. Parsed as XLSX (zip + XML) with the standard library.
    Railroads file weekly (Wednesdays) for the prior week; STB posts the consolidated file after that.

Outputs
    stage  <cache>/stage/stb_ep724_rail_service/weekly.jsonl.gz   railroad x metric x variable x week, last 53 weeks
    web    data/public/web/stb_ep724_rail_service.json   latest week per railroad (system level) with year-earlier change
    prov   data/public/provenance/stb_ep724_rail_service.json

Usage
    python3 data/public/fetch/stb_ep724_rail_service.py [--raw-dir DIR] [--stage-dir DIR] [--retrieved YYYY-MM-DD] [--weeks N] [--keep-raw]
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

DATASET = "stb_ep724_rail_service"
TITLE = "STB EP 724 rail service data: Class I train speed, terminal dwell and cars online, weekly"
UA = "ATL-public-data/1.0"
HOME = os.path.expanduser("~")
REPO = os.path.abspath(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", ".."))
DEFAULT_RAW = os.path.join(HOME, "ATL", "public-data-cache", "raw", DATASET)
DEFAULT_STAGE = os.path.join(HOME, "ATL", "public-data-cache", "stage", DATASET)
WEB_PATH = os.path.join(REPO, "data", "public", "web", DATASET + ".json")
PROV_PATH = os.path.join(REPO, "data", "public", "provenance", DATASET + ".json")

PAGE = "https://www.stb.gov/reports-data/rail-service-data/"
LINK_RE = re.compile(r'href="([^"]*EP724%20Consolidated%20Data%20through%20(\d{4}-\d{2}-\d{2})\.xlsx)"')
NS = "{http://schemas.openxmlformats.org/spreadsheetml/2006/main}"
EXCEL_EPOCH = dt.date(1899, 12, 30)
# (category, measure as published, whitespace-normalised) -> (metric, unit, system-level variable)
METRICS = {
    ("1", "Average Train Speed (MPH)"): ("train_speed", "miles per hour", "System"),
    ("2", "Average Terminal Dwell Time (Excluding Cars on Run Through Trains) (Hours)"): ("terminal_dwell", "hours", "System"),
    ("3", "Cars On Line (Count)"): ("cars_online", "cars", "Total"),
}
RAILROADS = ["BNSF", "CN", "CPKC", "CSX", "NS", "UP", "CP", "KCS"]


def log(msg):
    print("[%s] %s" % (DATASET, msg), file=sys.stderr, flush=True)


def norm(s):
    return re.sub(r"\s+", " ", (s or "").replace("\xa0", " ")).strip()


def http_get(url, timeout=300):
    return urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": UA}), timeout=timeout)


def fetch(url, dest=None, tries=3):
    for attempt in range(1, tries + 1):
        try:
            with http_get(url) as r:
                hdr = dict(r.headers.items())
                if dest is None:
                    return r.read(), hdr
                h, n = hashlib.sha256(), 0
                with open(dest + ".part", "wb") as f:
                    while True:
                        chunk = r.read(1 << 20)
                        if not chunk:
                            break
                        f.write(chunk)
                        h.update(chunk)
                        n += len(chunk)
                os.replace(dest + ".part", dest)
                return (n, h.hexdigest()), hdr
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


def read_sheet(path):
    """Yield {col_index: text} per row of the first sheet, streaming."""
    z = zipfile.ZipFile(path)
    ss = []
    if "xl/sharedStrings.xml" in z.namelist():
        for _, el in ET.iterparse(z.open("xl/sharedStrings.xml")):
            if el.tag == NS + "si":
                ss.append("".join(t.text or "" for t in el.iter(NS + "t")))
                el.clear()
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
        yield d


def num(v):
    try:
        x = float(v)
    except (TypeError, ValueError):
        return None
    return int(x) if x.is_integer() else round(x, 4)


def main():
    t_start = time.time()
    ap = argparse.ArgumentParser()
    ap.add_argument("--raw-dir", default=DEFAULT_RAW)
    ap.add_argument("--stage-dir", default=DEFAULT_STAGE)
    ap.add_argument("--retrieved", default=dt.date.today().isoformat())
    ap.add_argument("--weeks", type=int, default=53)
    ap.add_argument("--keep-raw", action="store_true")
    a = ap.parse_args()
    os.makedirs(a.raw_dir, exist_ok=True)
    os.makedirs(a.stage_dir, exist_ok=True)

    page, _ = fetch(PAGE)
    links = sorted(set(LINK_RE.findall(page.decode("utf-8", "replace"))), key=lambda m: m[1])
    if not links:
        raise SystemExit("no 'EP724 Consolidated Data through <date>.xlsx' link on %s" % PAGE)
    href, through = links[-1]
    url = urllib.parse.urljoin(PAGE, href)
    raw_path = os.path.join(a.raw_dir, urllib.parse.unquote(url.rsplit("/", 1)[-1]))
    log("GET %s" % url)
    time.sleep(1)
    (nbytes, sha), hdr = fetch(url, raw_path)
    with open(raw_path, "rb") as f:
        if f.read(2) != b"PK":
            raise SystemExit("workbook is not an XLSX (zip) file; old BIFF .xls is not parsed here")
    log("%d bytes, sha256 %s, Last-Modified %s" % (nbytes, sha, hdr.get("Last-Modified")))

    rows = read_sheet(raw_path)
    header = next(rows)
    week_cols = {}
    for c, v in header.items():
        if c >= 6:
            n = num(v)
            if n:
                week_cols[c] = (EXCEL_EPOCH + dt.timedelta(days=int(n))).isoformat()
    cols_sorted = sorted(week_cols, key=lambda c: week_cols[c])
    keep_cols = cols_sorted[-a.weeks:]
    newest = week_cols[keep_cols[-1]]
    log("%d week columns from %s to %s; keeping %d from %s" % (len(cols_sorted), week_cols[cols_sorted[0]], newest,
                                                                len(keep_cols), week_cols[keep_cols[0]]))
    stage, src_rows, used_rows, skipped_blank = [], 0, 0, 0
    for r in rows:
        if not r:
            continue
        src_rows += 1
        key = (norm(r.get(1)), norm(r.get(3)))
        if key not in METRICS or norm(r.get(0)) not in RAILROADS:
            continue
        metric, unit, sys_var = METRICS[key]
        var = norm(r.get(4))
        used_rows += 1
        for c in keep_cols:
            v = num(r.get(c))
            if v is None:
                skipped_blank += 1
                continue
            stage.append({"railroad": norm(r.get(0)), "metric": metric, "variable": var,
                          "system_level": var == sys_var or var.startswith(sys_var + " ("), "week": week_cols[c], "value": v, "unit": unit,
                          "measure": key[1]})
    stage.sort(key=lambda x: (x["railroad"], x["metric"], x["variable"], x["week"]))
    write_jsonl_gz(os.path.join(a.stage_dir, "weekly.jsonl.gz"), stage)
    log("stage written: weekly %d rows from %d source rows" % (len(stage), used_rows))

    # ---- web: latest week per railroad, system level, vs 52 weeks earlier
    sysv = {}
    for x in stage:
        if x["system_level"]:
            sysv[(x["railroad"], x["metric"], x["week"])] = x["value"]
    rails = sorted({k[0] for k in sysv})
    web_rows = []
    for rr in rails:
        weeks = sorted({k[2] for k in sysv if k[0] == rr})
        lw = weeks[-1]
        ya = (dt.date.fromisoformat(lw) - dt.timedelta(weeks=52)).isoformat()
        row = [rr, lw]
        for m in ("train_speed", "terminal_dwell", "cars_online"):
            v, p = sysv.get((rr, m, lw)), sysv.get((rr, m, ya))
            row += [v, p, round(v - p, 2) if v is not None and p is not None else None,
                    round(100.0 * (v - p) / p, 1) if v is not None and p else None]
        web_rows.append(row)
    cols = ["railroad", "week", "train_speed_mph", "train_speed_mph_year_ago", "train_speed_change_calc",
            "train_speed_change_pct_calc", "terminal_dwell_h", "terminal_dwell_h_year_ago",
            "terminal_dwell_change_calc", "terminal_dwell_change_pct_calc", "cars_online", "cars_online_year_ago",
            "cars_online_change_calc", "cars_online_change_pct_calc"]
    note = (
        "Dated snapshot of the STB EP 724 consolidated rail service workbook ('through %s'), not a running feed: "
        "the newest reporting week is %s. Railroads file weekly and STB posts the consolidated file after the "
        "filings, so it is about a week behind. The week is the column date in STB's workbook; BTS republishes the "
        "same values dated to the Saturday before (e.g. %s here appears as %s in bts_supply_chain_freight_indicators). "
        "Rows: one per Class I railroad with system-level values for its latest week: average train speed (miles "
        "per hour, all train types), average terminal dwell (hours, excluding cars on run-through trains) and cars "
        "online (all car types), each with the value 52 weeks earlier; _calc columns are computed here. Each "
        "railroad measures these its own way, so compare a railroad with itself over time rather than across "
        "railroads. CN covers its U.S. operations. By-train-type, by-yard and by-car-type rows for the last %d "
        "weeks are in the stage table weekly."
        % (through, newest, newest, (dt.date.fromisoformat(newest) - dt.timedelta(days=4)).isoformat(), a.weeks))
    web = {"dataset": DATASET, "title": "Class I railroad service: train speed, terminal dwell, cars online, latest week (STB EP 724)",
           "source_url": PAGE, "retrieved": a.retrieved, "source_as_of": newest, "note": note, "cols": cols,
           "rows": web_rows}
    with open(WEB_PATH, "w") as f:
        json.dump(web, f, separators=(",", ":"), ensure_ascii=False)
    log("web written: %d rows (%d bytes)" % (len(web_rows), os.path.getsize(WEB_PATH)))

    prov = {
        "dataset": DATASET,
        "title": TITLE,
        "publisher": "U.S. Surface Transportation Board (data filed by the Class I railroads under docket EP 724)",
        "source_url": PAGE,
        "sources": [{
            "url": url, "file": os.path.basename(raw_path), "retrieved": a.retrieved, "bytes": nbytes, "sha256": sha,
            "source_as_of": newest,
            "source_as_of_note": ("Newest week column in the workbook (Excel serial header); the file name says "
                                  "'through %s'. HTTP Last-Modified %s." % (through, hdr.get("Last-Modified"))),
            "note": "Link read from %s; XLSX parsed with zipfile + ElementTree (first sheet)." % PAGE,
        }],
        "licence": "U.S. government publication (STB); public data filed in a public docket. No licence statement on the page.",
        "refresh": "Publisher: weekly (railroads file each Wednesday for the prior week; consolidated file posted after).",
        "filters": ("Categories 1-3 only: 'Average Train Speed (MPH)', 'Average Terminal Dwell Time (Excluding Cars "
                    "on Run Through Trains) (Hours)', 'Cars On Line (Count)'; railroads %s ('Chicago' gateway rows "
                    "left out); last %d week columns (%s to %s); blank cells skipped (%d)."
                    % (", ".join(RAILROADS), a.weeks, week_cols[keep_cols[0]], newest, skipped_blank)),
        "tables": {"weekly": {
            "rows_source": src_rows, "rows_kept": len(stage),
            "rows_source_note": ("non-empty data rows in the sheet (each a metric x variable series across %d "
                                 "weeks); %d of them are used; stage rows are series x week" % (len(cols_sorted), used_rows)),
            "fields": {
                "railroad": "Railroad/Region as published (reporting mark: BNSF, CN, CPKC, CSX, NS, UP; CP and KCS before CPKC)",
                "metric": "train_speed, terminal_dwell or cars_online (set here from Category No. and Measure)",
                "variable": "Variable as published: train type, terminal yard or car type; 'System' / 'Total' for the railroad as a whole (CN: 'System (U.S.)')",
                "system_level": "true for the railroad-wide row ('System' or 'System (U.S.)' for speed and dwell, 'Total' for cars online)",
                "week": "reporting week, from the column's Excel date serial (ISO)",
                "value": "value as published",
                "unit": "miles per hour, hours or cars",
                "measure": "Measure as published (whitespace normalised)",
            }}},
        "web": {"file": "data/public/web/%s.json" % DATASET,
                "rule": "one row per railroad: system-level speed, dwell and cars online for its latest week and 52 weeks earlier; changes computed here."},
        "keys": ["railroad, metric, variable, week"],
        "gaps": [
            "Railroads measure speed and dwell with their own methods (methodology PDFs on the STB page); compare within a railroad.",
            "CPKC rows start in 2025; earlier weeks are filed as CP and KCS, so a year-earlier CPKC value may be missing until the merged series is a year old.",
            "Train types, yards and car types differ by railroad; some cells are blank in some weeks.",
            "Only three of the EP 724 measures are kept; trains held, cars not moved, grain car orders and others are left out.",
        ],
        "person_rule": "Not applicable: railroad aggregates.",
        "person_rows_dropped": 0,
        "entity_match": "Railroads are named by reporting mark; no matching to other company tables is done here.",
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
