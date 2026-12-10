#!/usr/bin/env python3
"""faa_aip_grants_fy2026: FAA Airport Improvement Program (AIP) grants awarded in fiscal year 2026, one row per grant,
with fuel-farm and equipment flags read from the project summary.

Source (FAA Office of Airports, no key, no login, User-Agent "ATL-public-data/1.0")
    The FY2026 grant history page https://www.faa.gov/airports/aip/grant_histories/2026 links one workbook,
    currently https://www.faa.gov/sites/faa.gov/files/2026-11/FY2026-AIP-grants.xlsx (one sheet; row 1 reads
    "FY 2026 FAA Grant Detail Report As of <m/d/yyyy>", row 2 is the header). The script reads the page and takes
    the .xlsx it links (the upload folder changes when FAA reposts), falling back to FALLBACK_URL.
    Columns: State, City, Worksite, LocID, Sponsor, Grant Number, Award Date (Excel serial), Entitlement,
    Discretionary, Discretionary Noise, Discretionary MAP, Supp Discretionary, CARES, Econ Recover, AIG, FCT, FCT2,
    AFR, ATRM, Total Amount, Project Summary. The workbook is read with the standard-library xlsx reader in
    faa_airports_fuel.py (zipfile + xml).

Filters and flags
    * Every grant row is kept. individual = 1 (individual_basis = the test) when the sponsor name reads as a person's
      name under the shared screen; the sponsor stays as published.
    * fuel_farm = project summary mentions fuel farm, fuel storage, fueling facility or fuel system.
    * equipment = project summary names equipment or a vehicle (airfield equipment, snow removal equipment, ARFF
      vehicles and gear, weather equipment ...), not counting "... Equipment Building" alone.
    * block_grant = LocID starts with '*' (a state block-grant programme, not one airport).
    * icao, lat, lon are added from the FAA 5010 stage table (<cache>/stage/faa_airport_5010) matched on LocID.

Outputs
    stage  <stage-dir>/grants.jsonl.gz
    web    data/public/web/faa_aip_grants_fy2026.json   fuel-related grants, largest first
    prov   data/public/provenance/faa_aip_grants_fy2026.json
    The raw workbook goes to <cache>/raw/faa_aip_grants_fy2026/ and is deleted after staging unless --keep-raw (an
    xlsx is already zip-compressed, so it is kept as downloaded).

Usage
    python3 data/public/fetch/faa_aip_grants_fy2026.py [--raw-dir DIR] [--stage-dir DIR] [--retrieved YYYY-MM-DD]
        [--url XLSX_URL] [--keep-raw]
"""
import argparse
import collections
import datetime as dt
import gzip
import hashlib
import json
import os
import re
import shutil
import sys
import time
import urllib.error
import urllib.parse
import urllib.request

DATASET = "faa_aip_grants_fy2026"
FY = 2026
UA = "ATL-public-data/1.0"
HOME = os.path.expanduser("~")
FETCH_DIR = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.abspath(os.path.join(FETCH_DIR, "..", "..", ".."))
CACHE = os.path.join(HOME, "ATL", "public-data-cache")
DEFAULT_RAW = os.path.join(CACHE, "raw", DATASET)
DEFAULT_STAGE = os.path.join(CACHE, "stage", DATASET)
FAA_AIRCRAFT = os.path.join(CACHE, "stage", "faa_registry", "aircraft.jsonl.gz")
FAA_5010 = os.path.join(CACHE, "stage", "faa_airport_5010", "airports.jsonl.gz")
WEB_PATH = os.path.join(REPO, "data", "public", "web", DATASET + ".json")
PROV_PATH = os.path.join(REPO, "data", "public", "provenance", DATASET + ".json")

LANDING = "https://www.faa.gov/airports/aip/grant_histories/%d" % FY
FALLBACK_URL = "https://www.faa.gov/sites/faa.gov/files/2026-11/FY2026-AIP-grants.xlsx"
FUEL_RX = re.compile(r"\bfuel\s+farms?\b|\bfuel\s+storage\b|\bfuel(?:ing)?\s+facilit|\bfuel(?:ing)?\s+systems?\b", re.I)
EQUIP_RX = re.compile(r"\b(equipment|vehicles?)\b", re.I)
BUCKETS = [("Entitlement", "entitlement_usd"), ("Discretionary", "discretionary_usd"),
           ("Discretionary Noise", "discretionary_noise_usd"), ("Discretionary MAP", "discretionary_map_usd"),
           ("Supp Discretionary", "supp_discretionary_usd"), ("CARES", "cares_usd"),
           ("Econ Recover", "econ_recover_usd"), ("AIG", "aig_usd"), ("FCT", "fct_usd"), ("FCT2", "fct2_usd"),
           ("AFR", "afr_usd"), ("ATRM", "atrm_usd")]

sys.path.insert(0, FETCH_DIR)
import resolve  # noqa: E402  (imports build_db; nm())
import sam_fpds_entities as sfe  # noqa: E402  (shared person-name screen)
from faa_airports_fuel import xlsx_rows  # noqa: E402  (standard-library xlsx reader)


def log(msg):
    print("[%s] %s" % (DATASET, msg), file=sys.stderr, flush=True)


def http_get(url, tries=4, timeout=180):
    for i in range(tries):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": UA})
            with urllib.request.urlopen(req, timeout=timeout) as r:
                return r.status, {k.lower(): v for k, v in r.headers.items()}, r.read()
        except urllib.error.HTTPError as e:
            if e.code not in (403, 429) and e.code < 500:
                raise
            log("HTTP %s (%d/%d) %s" % (e.code, i + 1, tries, url))
        except Exception as e:  # noqa: BLE001
            log("GET failed (%d/%d) %s: %s" % (i + 1, tries, url, e))
        if i == tries - 1:
            raise RuntimeError("giving up on " + url)
        time.sleep(5 * (i + 1))


def find_xlsx():
    try:
        _, _, body = http_get(LANDING)
        links = re.findall(r'href="([^"]+\.xlsx)"', body.decode("utf-8", "replace"), re.I)
        links = [urllib.parse.urljoin(LANDING, h) for h in links if str(FY) in h]
        if links:
            return links[0], "linked from " + LANDING
    except Exception as e:  # noqa: BLE001
        log("landing page failed: %s" % e)
    return FALLBACK_URL, "fallback (landing page gave no FY%d .xlsx link)" % FY


def excel_date(v):
    try:
        f = float(v)
    except (TypeError, ValueError):
        m = re.match(r"^\s*(\d{1,2})/(\d{1,2})/(\d{4})", v or "")
        if m:
            return dt.date(int(m.group(3)), int(m.group(1)), int(m.group(2))).isoformat()
        return None
    if not 20000 < f < 80000:
        return None
    return (dt.date(1899, 12, 30) + dt.timedelta(days=int(f))).isoformat()


def money(v):
    try:
        f = float(str(v).replace(",", "").replace("$", ""))
    except (TypeError, ValueError):
        return None
    return int(round(f)) if abs(f - round(f)) < 1e-6 else round(f, 2)


def clean(v):
    v = re.sub(r"\s+", " ", v or "").strip()
    return v or None


def equipment_flag(summary):
    for p in re.split(r",\s*", summary or ""):
        if EQUIP_RX.search(p) and not re.search(r"equipment\s+building", p, re.I):
            return True
    return False


def load_5010():
    out = {}
    if not os.path.exists(FAA_5010):
        return out
    with gzip.open(FAA_5010, "rt") as f:
        for line in f:
            d = json.loads(line)
            k = d.get("faa_id")
            if k and (k not in out or (d.get("facility_type") == "AIRPORT" and out[k].get("facility_type") != "AIRPORT")):
                out[k] = d
    return out


def write_jsonl(path, rows):
    tmp = path + ".tmp"
    with gzip.open(tmp, "wt", encoding="utf-8") as g:
        for r in rows:
            g.write(json.dumps(r, ensure_ascii=False, separators=(",", ":")) + "\n")
    os.replace(tmp, path)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--raw-dir", default=DEFAULT_RAW)
    ap.add_argument("--stage-dir", default=DEFAULT_STAGE)
    ap.add_argument("--retrieved", default=dt.date.today().isoformat())
    ap.add_argument("--url", default=None, help="workbook URL (default: the one linked from the FY page)")
    ap.add_argument("--keep-raw", action="store_true")
    a = ap.parse_args()
    os.makedirs(a.raw_dir, exist_ok=True)
    os.makedirs(a.stage_dir, exist_ok=True)

    url, how = (a.url, "given on the command line") if a.url else find_xlsx()
    time.sleep(1)
    _, hdr, body = http_get(url)
    if not body.startswith(b"PK"):
        raise SystemExit("not an xlsx: " + url)
    fname = urllib.parse.unquote(url.rsplit("/", 1)[-1])
    raw_path = os.path.join(a.raw_dir, fname)
    with open(raw_path, "wb") as f:
        f.write(body)
    sha, nbytes = hashlib.sha256(body).hexdigest(), len(body)
    last_mod = hdr.get("last-modified")
    log("downloaded %s (%d bytes, %s)" % (fname, nbytes, how))

    given, surnames = sfe.load_given_names(FAA_AIRCRAFT)
    apt = load_5010()

    rows = list(xlsx_rows(raw_path))
    title = next((c for r in rows[:3] for c in r if isinstance(c, str) and "Grant Detail" in c), None)
    m = re.search(r"As of\s*(\d{1,2})/(\d{1,2})/(\d{4})", title or "")
    stated_as_of = dt.date(int(m.group(3)), int(m.group(1)), int(m.group(2))).isoformat() if m else None
    hi = next(i for i, r in enumerate(rows) if r and any((c or "").strip() == "Project Summary" for c in r))
    header = [clean(c) for c in rows[hi]]
    ix = {h: i for i, h in enumerate(header) if h}
    need = ["State", "City", "Worksite", "LocID", "Sponsor", "Grant Number", "Award Date", "Total Amount",
            "Project Summary"] + [b for b, _ in BUCKETS]
    miss = [k for k in need if k not in ix]
    if miss:
        raise SystemExit("columns missing: %s" % miss)

    stats, reasons, out = collections.Counter(), collections.Counter(), []
    for r in rows[hi + 1:]:
        g = lambda k: (r[ix[k]] if ix[k] < len(r) else None)  # noqa: E731
        if not clean(g("Grant Number")) and not clean(g("Sponsor")):
            continue
        stats["rows_source"] += 1
        sponsor = clean(g("Sponsor"))
        b = sfe.person_name_basis(sponsor, given, surnames) if sponsor else None
        if b:  # kept and flagged, never dropped
            stats["individual_rows"] += 1
            reasons[b] += 1
        lid = clean(g("LocID"))
        summary = clean(g("Project Summary"))
        fa = apt.get(lid) if lid and not lid.startswith("*") else None
        rec = {
            "name": sponsor, "name_key": resolve.nm(sponsor) if sponsor else None,
            "individual": 1 if b else 0, "individual_basis": b,
            "city": clean(g("City")), "state": clean(g("State")),
            "faa_lid": lid, "icao": fa.get("icao_id") if fa else None,
            "lat": fa.get("lat") if fa else None, "lon": fa.get("lon") if fa else None,
            "worksite": clean(g("Worksite")), "block_grant": bool(lid and lid.startswith("*")),
            "grant_number": clean(g("Grant Number")), "grant_date": excel_date(g("Award Date")),
            "amount_usd": money(g("Total Amount")),
        }
        for src, col in BUCKETS:
            rec[col] = money(g(src))
        rec.update({"description": summary, "fuel_farm": bool(summary and FUEL_RX.search(summary)),
                    "equipment": equipment_flag(summary)})
        out.append(rec)
        stats["kept"] += 1
    out.sort(key=lambda x: (x["state"] or "", x["faa_lid"] or "", x["grant_number"] or ""))
    stage_path = os.path.join(a.stage_dir, "grants.jsonl.gz")
    write_jsonl(stage_path, out)
    gz_bytes = os.path.getsize(stage_path)
    dates = [x["grant_date"] for x in out if x["grant_date"]]
    source_as_of = max(dates) if dates else stated_as_of
    log("kept %d of %d grants (individual %d); fuel_farm %d, equipment %d; newest grant %s, stated as of %s"
        % (stats["kept"], stats["rows_source"], stats["individual_rows"], sum(x["fuel_farm"] for x in out),
           sum(x["equipment"] for x in out), source_as_of, stated_as_of))

    # ---------------- web: fuel-related grants, largest first ----------------
    fuel = sorted([x for x in out if x["fuel_farm"]], key=lambda x: (-(x["amount_usd"] or 0), x["grant_number"] or ""))
    cols = ["faa_lid", "worksite", "city", "state", "name", "amount_usd", "grant_date", "description", "individual"]
    web_rows = [[x[c] for c in cols] for x in fuel]
    web = {
        "dataset": DATASET,
        "title": "FAA AIP grants for airport fuel farms and fueling facilities, fiscal year 2026",
        "source_url": url,
        "retrieved": a.retrieved,
        "source_as_of": source_as_of,
        "note": ("FAA Airport Improvement Program grant detail for FY2026 (workbook stated as of %s; newest grant "
                 "date %s). Grants whose project summary mentions a fuel farm, fuel storage, fueling facility or "
                 "fuel system: %d of %d grants, largest total grant first. A grant often funds several projects, so "
                 "amount_usd is the whole grant, not the fuel work alone. name is the sponsor (the airport owner); "
                 "the fuel operator is not named. LocIDs starting with * are state block grants. individual = 1 "
                 "when the sponsor name reads as a person's name (kept as published)."
                 % (stated_as_of, source_as_of, len(web_rows), len(out))),
        "cols": cols,
        "rows": web_rows,
    }
    with open(WEB_PATH, "w", encoding="utf-8") as f:
        json.dump(web, f, ensure_ascii=False, separators=(",", ":"))

    fields = {
        "name": "sponsor (airport owner) as published (Sponsor), individuals included", "name_key": "resolve.nm(name)",
        "individual": "1 when the sponsor reads as a person's name under the shared screen, else 0",
        "individual_basis": "the screen's reason (initial, given_name, given_first), null when individual = 0",
        "city": "airport city (City)", "state": "2-letter state or territory (State)",
        "faa_lid": "FAA location identifier (LocID); a leading * marks a state block grant",
        "icao": "ICAO code from the FAA 5010 stage table matched on LocID (null when none)",
        "lat": "airport latitude from FAA 5010", "lon": "airport longitude from FAA 5010",
        "worksite": "worksite / airport name (Worksite)", "block_grant": "LocID starts with *",
        "grant_number": "AIP grant number (Grant Number)", "grant_date": "award date (Award Date, Excel serial), ISO date",
        "amount_usd": "total grant amount in US dollars (Total Amount)",
        "description": "project summary as published (Project Summary); several projects joined with commas",
        "fuel_farm": "description mentions fuel farm, fuel storage, fueling facility or fuel system",
        "equipment": "description names equipment or a vehicle (airfield, snow removal, ARFF, weather ...), not "
                     "counting '... Equipment Building' alone",
    }
    for src, col in BUCKETS:
        fields[col] = "funding from the %s bucket, US dollars (%s)" % (src, src)
    prov = {
        "dataset": DATASET,
        "title": "FAA Airport Improvement Program grant detail, fiscal year 2026",
        "publisher": "Federal Aviation Administration, Office of Airports",
        "source_url": url,
        "sources": [{"url": url, "file": fname, "retrieved": a.retrieved, "bytes": nbytes, "sha256": sha,
                     "source_as_of": source_as_of, "stated_as_of": stated_as_of, "last_modified_http": last_mod,
                     "found": how}],
        "landing_url": LANDING,
        "source_as_of": source_as_of,
        "source_as_of_note": "newest Award Date in the workbook; the workbook title states 'As of %s'" % stated_as_of,
        "licence": "U.S. Government work (FAA), public; not subject to U.S. copyright (17 U.S.C. 105).",
        "refresh": "FAA posts each fiscal year's grant detail workbook in the autumn after the year closes (this one "
                   "last modified %s); rerun yearly with FY and the landing page changed for the next year" % last_mod,
        "filters": "All grant rows kept, including %d whose sponsor reads as a person's name (flagged individual = "
                   "1). Flags as described in fields." % stats["individual_rows"],
        "tables": {"grants": {"rows_source": stats["rows_source"], "rows_kept": stats["kept"], "gz_bytes": gz_bytes,
                              "individual_rows": stats["individual_rows"],
                              "fields": fields, "fuel_farm_rows": sum(x["fuel_farm"] for x in out),
                              "equipment_rows": sum(x["equipment"] for x in out),
                              "block_grant_rows": sum(x["block_grant"] for x in out),
                              "faa_5010_matched": sum(1 for x in out if x["icao"] or x["lat"] is not None)}},
        "keys": ["faa_lid", "icao", "name (sponsor) + state", "grant_number"],
        "person_rule": "Rows are kept and flagged, never dropped or blanked: the shared screen "
                       "sam_fpds_entities.person_name_basis (FAA-registry given names and surnames) runs on Sponsor; a "
                       "match sets individual = 1 and individual_basis, and the sponsor stays as published.",
        "person_rows_dropped": 0,
        "individual_basis_counts": dict(reasons),
        "web": {"rows": len(web_rows), "rule": "fuel_farm true, largest amount_usd first; individual column included",
                "individual_rows": sum(x["individual"] for x in fuel)},
        "gaps": [
            "Includes sole proprietors and individual registrants as published: %d grants have a sponsor that reads "
            "as a person's name and carry individual = 1; sponsors are almost always public bodies, so this is "
            "usually 0." % stats["individual_rows"],
            "The fuel operator / FBO at the airport is not named; the sponsor is the airport owner.",
            "A grant often covers several projects; amount_usd is the whole grant, not the fuel-farm share.",
            "Flags are text matches on the project summary, not FAA work codes.",
            "Only FY%d is read; earlier years have their own pages and workbooks." % FY,
        ],
        "script": "data/public/fetch/%s.py" % DATASET,
    }
    with open(PROV_PATH, "w", encoding="utf-8") as f:
        json.dump(prov, f, ensure_ascii=False, indent=1)
    log("web rows %d; stage gz %d bytes" % (len(web_rows), gz_bytes))
    if not a.keep_raw:
        shutil.rmtree(a.raw_dir, ignore_errors=True)


if __name__ == "__main__":
    main()
