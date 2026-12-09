#!/usr/bin/env python3
"""epa_tri_facilities: EPA Toxics Release Inventory plants in metal-finishing / machining / aerospace NAICS, newest year.

Source (US EPA, TRI basic data files; no key, no login, User-Agent "ATL-public-data/1.0")
    https://data.epa.gov/efservice/downloads/tri/mv_tri_basic_download/<YEAR>_US/csv
    (landing page: https://www.epa.gov/toxics-release-inventory-tri-program/tri-basic-data-files-calendar-years-1987-present)
    One CSV per reporting year, one row per facility x chemical (122 columns). The script probes from the current
    calendar year downwards and takes the newest year that answers (a missing year answers 404 with a JSON error).
    The server ignores Range, so the whole file (about 60 MB for 2024) is streamed to disk.

Filters
    * Kept: facilities whose primary or secondary NAICS (columns 30-35) has a code in the shared target list
      (epa_echo_facilities.naics_target: 3327xx, 332811-3, 3329xx, 3364xx, 336992, 3344xx, 3345xx, 331xxx, 3399xx,
      488190, 481xxx). Rows are rolled up to one row per facility (TRIFD).
    * Facility names that read as a person's name are not staged; parent-company names that do are blanked. Street
      addresses, document control numbers, chemical-level rows and per-medium quantities are never staged.
    * Release and waste quantities are an environmental metric: they go only to facilities_diligence (flagged).

Outputs
    stage  <cache>/stage/epa_tri_facilities/facilities.jsonl.gz            one row per TRI facility (no quantities)
    stage  <cache>/stage/epa_tri_facilities/facilities_diligence.jsonl.gz  FLAGGED: release and waste totals (lb)
    web    data/public/web/epa_tri_facilities.json   account map with parent company, at most 3,000 rows
    prov   data/public/provenance/epa_tri_facilities.json
    The raw CSV goes to <cache>/raw/epa_tri_facilities/ and is deleted after staging unless --keep-raw.

Usage
    python3 data/public/fetch/epa_tri_facilities.py [--year YYYY] [--raw-dir DIR] [--stage-dir DIR] [--keep-raw]
                                                    [--retrieved YYYY-MM-DD]
"""
import argparse
import collections
import csv
import datetime as dt
import hashlib
import json
import os
import re
import shutil
import sys
import time
import urllib.error
import urllib.request

DATASET = "epa_tri_facilities"
FETCH_DIR = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, FETCH_DIR)
import epa_echo_facilities as E  # noqa: E402  (shared NAICS list, name screen, helpers)
import resolve  # noqa: E402

REPO = E.REPO
DEFAULT_RAW = os.path.join(E.CACHE, "raw", DATASET)
DEFAULT_STAGE = os.path.join(E.CACHE, "stage", DATASET)
WEB_PATH = os.path.join(REPO, "data", "public", "web", DATASET + ".json")
PROV_PATH = os.path.join(REPO, "data", "public", "provenance", DATASET + ".json")
URL_FMT = "https://data.epa.gov/efservice/downloads/tri/mv_tri_basic_download/{y}_US/csv"
LANDING_URL = ("https://www.epa.gov/toxics-release-inventory-tri-program/"
               "tri-basic-data-files-calendar-years-1987-present")
DOC_URL = "https://www.epa.gov/toxics-release-inventory-tri-program/tri-basic-data-files-guide"
WEB_MAX = 3000
GRAMS_PER_LB = 453.59237


def log(msg):
    E.log(msg, DATASET)


def fetch_year(y, dest):
    """Stream one year's CSV to dest. Returns True on 200, False on 404; retries 403/429/5xx."""
    url = URL_FMT.format(y=y)
    for i in range(4):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": E.UA})
            with urllib.request.urlopen(req, timeout=300) as r, open(dest + ".part", "wb") as out:
                shutil.copyfileobj(r, out, 1 << 20)
            os.replace(dest + ".part", dest)
            return True
        except urllib.error.HTTPError as e:
            if e.code in (400, 404):
                return False
            log("HTTP %s (%d/4) %s" % (e.code, i + 1, url))
        except Exception as e:  # noqa: BLE001
            log("GET failed (%d/4) %s: %s" % (i + 1, url, e))
        time.sleep(10 * (i + 1))
    raise SystemExit("giving up on " + url)


def strip_hdr(h):
    """'30. PRIMARY NAICS' -> 'PRIMARY NAICS'."""
    return re.sub(r"^\s*\d+\.\s*", "", h).strip()


def na(v):
    v = (v or "").strip()
    return None if not v or v.upper() in ("NA", "N/A") else v


def qty(v):
    try:
        return float((v or "").replace(",", "").strip() or 0)
    except ValueError:
        return 0.0


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--year", type=int, default=None, help="reporting year (default: newest that answers)")
    ap.add_argument("--raw-dir", default=DEFAULT_RAW)
    ap.add_argument("--stage-dir", default=DEFAULT_STAGE)
    ap.add_argument("--keep-raw", action="store_true")
    ap.add_argument("--retrieved", default=dt.date.today().isoformat())
    a = ap.parse_args()
    os.makedirs(a.raw_dir, exist_ok=True)
    os.makedirs(a.stage_dir, exist_ok=True)
    given, surnames = E.load_screen()
    log("person screen: %d given names, %d surnames" % (len(given), len(surnames)))

    probes = []
    years = [a.year] if a.year else list(range(dt.date.today().year, dt.date.today().year - 5, -1))
    year = None
    for y in years:
        dest = os.path.join(a.raw_dir, "%d_us.csv" % y)
        if a.keep_raw and os.path.exists(dest) and os.path.getsize(dest) > 1000000:
            log("raw present: %s" % os.path.basename(dest))
            ok = True
        else:
            ok = fetch_year(y, dest)
            time.sleep(1)
        probes.append({"url": URL_FMT.format(y=y), "found": ok})
        if ok:
            year = y
            break
    if year is None:
        raise SystemExit("no TRI basic file answered for %s; nothing written" % years)
    url = URL_FMT.format(y=year)
    h = hashlib.sha256()
    with open(dest, "rb") as f:
        for b in iter(lambda: f.read(1 << 20), b""):
            h.update(b)
    nbytes = os.path.getsize(dest)
    log("year %d: %d bytes" % (year, nbytes))

    stats = collections.Counter()
    fac = collections.OrderedDict()
    parent_trifds = collections.defaultdict(set)  # parent name -> plants naming it, whole file (all industries)
    with open(dest, encoding="latin-1", newline="") as f:
        rd = csv.reader(f)
        hdr = [strip_hdr(x) for x in next(rd)]
        ix = {k: i for i, k in enumerate(hdr)}
        need = ["YEAR", "TRIFD", "FRS ID", "FACILITY NAME", "CITY", "COUNTY", "ST", "ZIP", "LATITUDE", "LONGITUDE",
                "PARENT CO NAME", "PARENT CO DB NUM", "STANDARD PARENT CO NAME", "STANDARD FOREIGN PARENT CO NAME",
                "FEDERAL FACILITY", "INDUSTRY SECTOR", "PRIMARY NAICS", "NAICS 2", "NAICS 3", "NAICS 4", "NAICS 5",
                "NAICS 6", "CHEMICAL", "TRI CHEMICAL/COMPOUND ID", "FORM TYPE", "UNIT OF MEASURE",
                "ON-SITE RELEASE TOTAL", "OFF-SITE RELEASE TOTAL", "TOTAL RELEASES", "PRODUCTION WSTE (8.1-8.7)"]
        missing = [k for k in need if k not in ix]
        if missing:
            raise SystemExit("missing columns: %s" % missing)

        def g(row, k):
            return row[ix[k]] if ix[k] < len(row) else ""
        for row in rd:
            stats["rows_source"] += 1
            trifd = g(row, "TRIFD").strip()
            for col in ("PARENT CO NAME", "STANDARD PARENT CO NAME", "STANDARD FOREIGN PARENT CO NAME"):
                pv = na(g(row, col))
                if pv:
                    parent_trifds[pv.upper()].add(trifd)
            codes = E.split_codes(*[g(row, k) for k in ("PRIMARY NAICS", "NAICS 2", "NAICS 3", "NAICS 4",
                                                        "NAICS 5", "NAICS 6")])
            naics = E.pick_naics(codes)
            if not naics or not trifd:
                continue
            stats["rows_naics_match"] += 1
            r = fac.get(trifd)
            if r is None:
                r = fac[trifd] = {"row": row, "codes": codes, "naics": naics, "chems": set(), "form_a": 0,
                                  "on": 0.0, "off": 0.0, "total": 0.0, "waste": 0.0, "grams_rows": 0}
            r["chems"].add(g(row, "TRI CHEMICAL/COMPOUND ID").strip() or g(row, "CHEMICAL").strip())
            if g(row, "FORM TYPE").strip().upper() == "A":
                r["form_a"] += 1
            k = 1.0
            if g(row, "UNIT OF MEASURE").strip().lower() == "grams":
                k = 1.0 / GRAMS_PER_LB
                r["grams_rows"] += 1
            r["on"] += qty(g(row, "ON-SITE RELEASE TOTAL")) * k
            r["off"] += qty(g(row, "OFF-SITE RELEASE TOTAL")) * k
            r["total"] += qty(g(row, "TOTAL RELEASES")) * k
            r["waste"] += qty(g(row, "PRODUCTION WSTE (8.1-8.7)")) * k

    person_reasons = collections.Counter()
    facilities, diligence = [], []
    name_plants = collections.Counter(
        (r["row"][ix["FACILITY NAME"]] or "").strip().upper() for r in fac.values())
    for trifd, r in fac.items():
        row = r["row"]

        def g(k):
            return row[ix[k]] if ix[k] < len(row) else ""
        parents = {}
        for fld, col in (("parent_name", "PARENT CO NAME"), ("parent_standard_name", "STANDARD PARENT CO NAME"),
                         ("foreign_parent_standard_name", "STANDARD FOREIGN PARENT CO NAME")):
            p = na(g(col))
            if p:
                pn, pb, p_trade = E.screen_name(p, given, surnames)
                if (not pn or p_trade) and len(parent_trifds[p.upper()]) >= 2:
                    stats["parent_restored_recurring"] += 1  # parent of 2+ plants: a company
                elif not pn or p_trade:
                    stats["parent_blanked"] += 1
                    person_reasons["parent_" + (pb or "blank")] += 1
                    p = None
            parents[fld] = p
        raw_name = g("FACILITY NAME").strip()
        name, basis, trade_only = E.screen_name(raw_name, given, surnames)
        restored = False
        if not name and basis != "blank" and (parents["parent_standard_name"] or parents["parent_name"]
                                              or name_plants[raw_name.upper()] >= 2):
            # a TRI filer that reports a corporate parent, or whose name recurs at 2+ plants, is a company
            # (e.g. CURTISS-WRIGHT, ROCKWELL COLLINS, WYMAN-GORDON), not a private person
            name, restored = raw_name, True
            stats["restored_company_name"] += 1
        if not name:
            stats["person_or_blank"] += 1
            person_reasons[basis] += 1
            continue
        yr = g("YEAR").strip()
        facilities.append({
            "trifd": trifd, "registry_id": na(g("FRS ID")), "name": name, "name_key": resolve.nm(name),
            "parent_name": parents["parent_name"], "parent_standard_name": parents["parent_standard_name"],
            "parent_key": resolve.nm(parents["parent_standard_name"] or parents["parent_name"] or "") or None,
            "foreign_parent_standard_name": parents["foreign_parent_standard_name"],
            "parent_duns": na(g("PARENT CO DB NUM")) if (parents["parent_name"] or parents["parent_standard_name"])
            else None,
            "city": E.clean(g("CITY")), "county": E.clean(g("COUNTY")), "state": E.clean(g("ST")),
            "zip5": E.zip5(g("ZIP")), "lat": E.coord(g("LATITUDE"), -90, 90), "lon": E.coord(g("LONGITUDE"), -180, 180),
            "naics": r["naics"], "naics_primary": r["codes"][0] if r["codes"] else None, "naics_list": r["codes"],
            "naics_group": E.naics_group(r["naics"]), "industry_sector": E.clean(g("INDUSTRY SECTOR")),
            "federal_facility": g("FEDERAL FACILITY").strip().upper() == "YES",
            "year": int(yr) if yr.isdigit() else year, "chemicals_reported": len(r["chems"]),
            "name_trade_only": trade_only, "name_restored_company": restored,
            "source_as_of": "%d-12-31" % year,
        })
        diligence.append({
            "trifd": trifd, "name": name, "state": E.clean(g("ST")), "year": int(yr) if yr.isdigit() else year,
            "total_releases_lb": round(r["total"], 3), "on_site_releases_lb": round(r["on"], 3),
            "off_site_releases_lb": round(r["off"], 3), "production_waste_lb": round(r["waste"], 3),
            "chemicals_reported": len(r["chems"]), "form_a_chemicals": r["form_a"],
            "dioxin_gram_rows_converted": r["grams_rows"], "source_as_of": "%d-12-31" % year,
        })
    source_as_of = "%d-12-31" % year
    log("facilities: %d kept (%d chemical rows matched of %d; person/blank %d, company names kept %d, parent names "
        "blanked %d)" % (len(facilities), stats["rows_naics_match"], stats["rows_source"], stats["person_or_blank"],
                         stats["restored_company_name"], stats["parent_blanked"]))

    p_f = os.path.join(a.stage_dir, "facilities.jsonl.gz")
    p_d = os.path.join(a.stage_dir, "facilities_diligence.jsonl.gz")
    E.write_jsonl(p_f, facilities)
    E.write_jsonl(p_d, diligence)

    mapped = [r for r in facilities if r["lat"] is not None and r["lon"] is not None]
    pick = E.web_pick(mapped, lambda r: 0, lambda r: (r["parent_key"] or "~", r["name_key"] or "", r["trifd"]),
                      WEB_MAX)
    web = {
        "dataset": DATASET,
        "title": "Metal-finishing and aerospace manufacturing plants with parent company (EPA TRI %d, snapshot)" % year,
        "source_url": LANDING_URL,
        "retrieved": a.retrieved,
        "source_as_of": source_as_of,
        "note": ("Account map of plants that filed Toxics Release Inventory reports for reporting year %d (the newest "
                 "year EPA publishes as a basic data file; shown as of %s, the end of that year), limited to NAICS "
                 "machine shops (3327), coating, plating and heat treating (33281), other fabricated metal (3329), "
                 "aerospace products and parts (3364), military vehicles (336992), electronic components (3344), "
                 "instruments (3345), primary metals (331), other miscellaneous manufacturing (3399), aircraft "
                 "support/MRO (488190) and air transportation (481). parent is EPA's standardised parent company name "
                 "(the reported name when no standard name is given). Only plants above TRI's employee and chemical "
                 "thresholds report. Rule: aerospace (3364xx), machine-shop (332710) and coating/plating "
                 "(3328xx) codes first, taken in turn, then the other codes; each group by parent and name; at most "
                 "%d rows (%d listed of %d kept plants, %d with coordinates). City level; no street."
                 % (year, source_as_of, WEB_MAX, len(pick), len(facilities), len(mapped))),
        "cols": ["name", "parent", "city", "state", "naics", "lat", "lon"],
        "rows": [[r["name"], r["parent_standard_name"] or r["parent_name"], r["city"], r["state"], r["naics"],
                  r["lat"], r["lon"]] for r in pick],
    }
    with open(WEB_PATH, "w", encoding="utf-8") as f:
        json.dump(web, f, ensure_ascii=False, separators=(",", ":"))
    log("web: %d rows, %d bytes" % (len(pick), os.path.getsize(WEB_PATH)))

    parents = collections.Counter(r["parent_key"] for r in facilities if r["parent_key"])
    prov = {
        "dataset": DATASET,
        "title": "EPA Toxics Release Inventory basic data file, reporting year %d: metal-finishing, machining, "
                 "aerospace and metals plants" % year,
        "publisher": "US Environmental Protection Agency, Toxics Release Inventory Program",
        "source_url": LANDING_URL,
        "sources": [{"url": url, "file": "%d_us.csv" % year, "retrieved": a.retrieved, "bytes": nbytes,
                     "sha256": h.hexdigest(), "rows": stats["rows_source"], "reporting_year": year,
                     "source_as_of": source_as_of}],
        "year_probes": probes,
        "data_dictionary": DOC_URL,
        "source_as_of": source_as_of,
        "source_as_of_note": ("TRI reports cover a calendar year; reporting year %d is the newest basic data file EPA "
                              "serves (later years answered 404), so the as-of date is the last day of that year. "
                              "EPA revises prior years when facilities resubmit." % year),
        "licence": "US Government work, not subject to copyright in the US (17 U.S.C. 105); TRI data are public with "
                   "no key or registration (" + LANDING_URL + ").",
        "refresh": "Annual: reporting-year data are due 1 July and EPA publishes the basic data files from late July, "
                   "with revisions through the year. A scheduled run each August (and after revisions) probes the "
                   "current calendar year downwards and stages the newest year (one ~60 MB download).",
        "filters": ("Kept: facilities with a target NAICS code (prefixes %s; coarse codes %s) among PRIMARY NAICS and "
                    "NAICS 2-6, rolled up from facility x chemical rows to one row per TRIFD. %d of %d chemical rows "
                    "matched; %d facilities were not staged because the name read as a person's name (%d person-like names "
                    "were kept because the plant reports a corporate parent or the name recurs at 2+ plants); %d "
                    "parent names were blanked by the same screen. Street, document numbers, chemical-level and per-medium "
                    "rows are never staged."
                    % (", ".join(E.NAICS_PREFIXES), ", ".join(sorted(E.NAICS_COARSE_OK)), stats["rows_naics_match"],
                       stats["rows_source"], stats["person_or_blank"], stats["restored_company_name"],
                       stats["parent_blanked"])),
        "tables": {
            "facilities": {
                "rows_source": stats["rows_source"], "rows_kept": len(facilities), "gz_bytes": E.gz_size(p_f),
                "level": "one row per TRI facility (TRIFD) for the reporting year; no release quantities",
                "fields": {
                    "trifd": "TRI facility id (TRIFD); ECHO facilities.tri_ids lists these",
                    "registry_id": "FRS ID (joins epa_echo_facilities.registry_id)",
                    "name": "FACILITY NAME", "name_key": "resolve.nm(name)",
                    "parent_name": "PARENT CO NAME as reported ('NA' -> null; blanked if it reads as a person)",
                    "parent_standard_name": "STANDARD PARENT CO NAME (EPA-standardised; same screen)",
                    "parent_key": "resolve.nm(parent_standard_name, else parent_name)",
                    "foreign_parent_standard_name": "STANDARD FOREIGN PARENT CO NAME ('NA' -> null)",
                    "parent_duns": "PARENT CO DB NUM (Dun & Bradstreet number as published) when a parent is kept",
                    "city": "CITY", "county": "COUNTY", "state": "ST", "zip5": "ZIP first 5",
                    "lat": "LATITUDE (5 dp)", "lon": "LONGITUDE (5 dp)",
                    "naics": "PRIMARY NAICS when it is a target code, else the first target code among NAICS 2-6",
                    "naics_primary": "PRIMARY NAICS", "naics_list": "PRIMARY NAICS then NAICS 2-6",
                    "naics_group": "plain-English group of naics", "industry_sector": "INDUSTRY SECTOR",
                    "federal_facility": "FEDERAL FACILITY = YES", "year": "reporting year",
                    "chemicals_reported": "distinct TRI chemicals (or compound categories) reported",
                    "name_trade_only": "only the trade name of 'OWNER DBA TRADE NAME' was kept",
                    "name_restored_company": "name reads as a person's but the plant reports a corporate parent or "
                                             "the name recurs at 2+ plants, so it is kept as a company name",
                    "source_as_of": "last day of the reporting year",
                },
            },
            "facilities_diligence": {
                "rows_kept": len(diligence), "gz_bytes": E.gz_size(p_d), "flagged": "diligence", "sensitive": True,
                "level": "one row per facility in 'facilities': reported release and waste totals for the year, "
                         "pounds. Environmental metric; never used in web files, titles or notes.",
                "fields": {
                    "trifd": "TRIFD", "name": "as in facilities", "state": "ST", "year": "reporting year",
                    "total_releases_lb": "sum of TOTAL RELEASES over the facility's chemicals, pounds (gram-reported "
                                         "dioxin rows converted at 453.59237 g/lb)",
                    "on_site_releases_lb": "sum of ON-SITE RELEASE TOTAL, pounds",
                    "off_site_releases_lb": "sum of OFF-SITE RELEASE TOTAL, pounds",
                    "production_waste_lb": "sum of PRODUCTION WSTE (8.1-8.7), pounds",
                    "chemicals_reported": "distinct chemicals", "form_a_chemicals": "chemical rows filed on Form A "
                                                                                    "(no quantities reported)",
                    "dioxin_gram_rows_converted": "rows reported in grams and converted",
                    "source_as_of": "last day of the reporting year",
                },
            },
        },
        "naics_groups_kept": dict(collections.Counter(r["naics_group"] for r in facilities).most_common()),
        "top_parents": [{"parent_key": k, "plants": v} for k, v in parents.most_common(25)],
        "keys": ["trifd", "registry_id", "name", "name_key", "parent_key", "city", "state", "zip5", "lat", "lon",
                 "naics"],
        "summary": {"facilities": len(facilities), "with_parent": sum(1 for r in facilities if r["parent_key"]),
                    "with_coordinates": len(mapped), "web_rows": len(pick), "reporting_year": year},
        "person_rule": E.PERSON_RULE + (" For TRI the recurrence rule is replaced by: a person-like facility name is "
                                         "kept when the plant reports a corporate parent or the name recurs at 2+ "
                                         "plants. Parent-company names that read as a person are blanked unless the same "
                                         "parent name is reported by 2+ plants in the year's file."),
        "person_rows_dropped": stats["person_or_blank"],
        "person_reasons": {k: v for k, v in person_reasons.items() if k},
        "gaps": [
            "Only plants with 10+ full-time employees that exceed a TRI chemical threshold report, so many small "
            "machine shops and platers are missing (ECHO and RCRAInfo cover more of them).",
            "Reporting year %d is the newest basic data file; %s answered 404 at retrieval." %
            (year, ", ".join(str(p["url"].split("/")[-2][:4]) for p in probes if not p["found"]) or "none"),
            "Release totals are chemical pounds, a rough activity proxy, and are kept only in facilities_diligence.",
            "Facility, parent and NAICS fields are as reported for the year; parents change after acquisitions.",
        ],
        "script": "data/public/fetch/%s.py" % DATASET,
    }
    with open(PROV_PATH, "w", encoding="utf-8") as f:
        json.dump(prov, f, ensure_ascii=False, indent=1)
        f.write("\n")
    if not a.keep_raw:
        shutil.rmtree(a.raw_dir, ignore_errors=True)
        log("raw folder deleted")
    print(json.dumps({"facilities": len(facilities), "diligence": len(diligence), "web_rows": len(pick),
                      "year": year, "person_dropped": stats["person_or_blank"], "parent_blanked": stats["parent_blanked"],
                      "gz": {"facilities": E.gz_size(p_f), "facilities_diligence": E.gz_size(p_d)}}))


if __name__ == "__main__":
    main()
