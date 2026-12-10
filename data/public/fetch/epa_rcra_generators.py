#!/usr/bin/env python3
"""epa_rcra_generators: EPA RCRAInfo hazardous-waste handler sites in metal-finishing / machining / aerospace NAICS.

Source (US EPA, ECHO RCRA download; no key, no login, User-Agent "public-data-fetch/1.0")
    https://echo.epa.gov/files/echodownloads/rcra_downloads.zip (about 120 MB, refreshed weekly) holding
    RCRA_FACILITIES.csv (one row per handler id), RCRA_NAICS.csv (handler id -> NAICS, several per id),
    RCRA_VIOLATIONS.csv, RCRA_ENFORCEMENTS.csv, RCRA_EVALUATIONS.csv and RCRA_VIOSNC_HISTORY.csv.
    Column list: https://echo.epa.gov/tools/data-downloads/rcrainfo-download-summary
    The zip is streamed to disk; each CSV is read row by row from inside the zip.

Filters
    * Kept: handlers with at least one RCRA_NAICS code in the shared target list (epa_echo_facilities.naics_target:
      3327xx, 332811-3, 3329xx, 3364xx, 336992, 3344xx, 3345xx, 331xxx, 3399xx, 488190, 481xxx).
    * Every matched handler is staged with its name and street as published (owner decision 2026-12-09), sole
      proprietors and individual registrants included. individual = 1 when the shared person test
      (epa_echo_facilities.person_flag) reads the registrant as a person; a person-like name recurring at 3+ sites or
      in 2+ states is read as a company. trade_name holds the part after DBA. Only blank names are left out.
    * handlers_diligence holds only violation and enforcement counts and last dates (no descriptions, no amounts) and
      leaves individual = 1 handlers out (individuals stay out of compliance and enforcement tables).
      RCRA_EVALUATIONS is read only for the as-of date; RCRA_VIOSNC_HISTORY is not used.

Outputs
    stage  <cache>/stage/epa_rcra_generators/handlers.jsonl.gz            one row per kept handler (no compliance data)
    stage  <cache>/stage/epa_rcra_generators/handlers_diligence.jsonl.gz  FLAGGED: violation/enforcement counts, dates
    web    data/public/web/epa_rcra_generators.json   account map, at most 3,000 rows
    prov   data/public/provenance/epa_rcra_generators.json
    The raw zip goes to <cache>/raw/epa_rcra_generators/ and is deleted after staging unless --keep-raw (a zip
    already on disk whose size matches the server's Content-Length is reused).

Usage
    python3 data/public/fetch/epa_rcra_generators.py [--raw-dir DIR] [--stage-dir DIR] [--keep-raw]
                                                     [--retrieved YYYY-MM-DD]
"""
import argparse
import collections
import csv
import datetime as dt
import io
import json
import os
import shutil
import sys
import zipfile

DATASET = "epa_rcra_generators"
FETCH_DIR = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, FETCH_DIR)
import epa_echo_facilities as E  # noqa: E402  (shared NAICS list, name screen, download helpers)
import resolve  # noqa: E402

REPO = E.REPO
DEFAULT_RAW = os.path.join(E.CACHE, "raw", DATASET)
DEFAULT_STAGE = os.path.join(E.CACHE, "stage", DATASET)
WEB_PATH = os.path.join(REPO, "data", "public", "web", DATASET + ".json")
PROV_PATH = os.path.join(REPO, "data", "public", "provenance", DATASET + ".json")
URL = "https://echo.epa.gov/files/echodownloads/rcra_downloads.zip"
DOC_URL = "https://echo.epa.gov/tools/data-downloads/rcrainfo-download-summary"
LANDING_URL = "https://echo.epa.gov/tools/data-downloads"
WEB_MAX = 3000
GEN_SIZE = {"1": "LQG", "2": "SQG", "3": "VSQG"}
GEN_RANK = {"LQG": 0, "SQG": 1, "VSQG": 2}


def log(msg):
    E.log(msg, DATASET)


def reader(z, member):
    return csv.DictReader(io.TextIOWrapper(z.open(member), encoding="latin-1", newline=""))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--raw-dir", default=DEFAULT_RAW)
    ap.add_argument("--stage-dir", default=DEFAULT_STAGE)
    ap.add_argument("--keep-raw", action="store_true")
    ap.add_argument("--retrieved", default=dt.date.today().isoformat())
    a = ap.parse_args()
    os.makedirs(a.raw_dir, exist_ok=True)
    os.makedirs(a.stage_dir, exist_ok=True)

    given, surnames = E.load_screen()
    log("person screen: %d given names, %d surnames" % (len(given), len(surnames)))
    st, hdr = E.http_head(URL, DATASET)
    if st != 200:
        raise SystemExit("RCRA download answered HTTP %s; nothing written" % st)
    expect = int(hdr.get("Content-Length") or 0) or None
    file_date = E.http_date(hdr.get("Last-Modified"))
    dest = os.path.join(a.raw_dir, "rcra_downloads.zip")
    nbytes, digest = E.download(URL, dest, DATASET, expect_bytes=expect)
    log("zip: %d bytes, last-modified %s" % (nbytes, file_date))
    z = zipfile.ZipFile(dest)
    members = {i.filename: i for i in z.infolist()}
    for m in ("RCRA_FACILITIES.csv", "RCRA_NAICS.csv", "RCRA_VIOLATIONS.csv", "RCRA_ENFORCEMENTS.csv",
              "RCRA_EVALUATIONS.csv"):
        if m not in members:
            raise SystemExit("zip lacks %s" % m)
    member_date = max(dt.date(*i.date_time[:3]).isoformat() for i in members.values())
    cap = max(x for x in (file_date, member_date) if x)
    stats = collections.Counter()

    # ---- NAICS per handler (published order, several rows per id)
    codes_of = collections.OrderedDict()
    for r in reader(z, "RCRA_NAICS.csv"):
        stats["naics_rows"] += 1
        hid = (r["ID_NUMBER"] or "").strip()
        c = "".join(ch for ch in (r["NAICS_CODE"] or "") if ch.isdigit())
        if hid and c:
            lst = codes_of.setdefault(hid, [])
            if c not in lst:
                lst.append(c)
    target = {hid: cs for hid, cs in codes_of.items() if E.pick_naics(cs)}
    log("NAICS: %d rows, %d handlers with NAICS, %d in target list" % (stats["naics_rows"], len(codes_of), len(target)))
    del codes_of

    # ---- handlers
    person_reasons = collections.Counter()
    handlers, whole_name_person = [], []
    name_rows, name_states = collections.Counter(), collections.defaultdict(set)
    street_col = None

    def add(r, name, basis):
        hid = r["ID_NUMBER"].strip()
        cs = target[hid]
        naics = E.pick_naics(cs)
        gcode = (r["FED_WASTE_GENERATOR"] or "").strip()
        flags = (r["ACTIVE_SITE"] or "").strip()
        tsdf = (r["OPERATING_TSDF"] or "").strip()
        handlers.append({
            "handler_id": hid, "name": name, "name_key": resolve.nm(name), "trade_name": E.trade_name_of(name),
            "individual": 1 if basis else 0, "individual_basis": basis,
            "street": E.clean(r[street_col]), "city": E.clean(r["CITY_NAME"]), "state": (r["STATE_CODE"] or "").strip().upper() or None,
            "zip5": E.zip5(r["ZIP_CODE"]), "lat": E.coord(r["LATITUDE83"], -90, 90),
            "lon": E.coord(r["LONGITUDE83"], -180, 180),
            "naics": naics, "naics_list": cs, "naics_group": E.naics_group(naics),
            "generator_size": GEN_SIZE.get(gcode),
            "generator_code": gcode or None,
            "biennial_report_universe": E.clean(r["HREPORT_UNIVERSE_RECORD"]),
            "transporter": (r["TRANSPORTER"] or "").strip().upper() == "Y",
            "operating_tsdf": bool(tsdf.strip("-")),
            "active": flags[:1] == "H",
            "active_site_flags": flags or None,
            "name_restored_recurring": False,
            "source_as_of": None,
        })

    rd = reader(z, "RCRA_FACILITIES.csv")
    street_col = next((c for c in ("STREET_ADDRESS", "LOCATION_STREET", "STREET") if c in (rd.fieldnames or [])), None)
    if not street_col:
        raise SystemExit("RCRA_FACILITIES.csv has no street column: %s" % rd.fieldnames)
    for r in rd:
        stats["rows_source"] += 1
        hid = (r["ID_NUMBER"] or "").strip()
        if hid not in target:
            continue
        stats["naics_match"] += 1
        raw = (r["FACILITY_NAME"] or "").strip()
        basis, whole = E.person_flag(raw, given, surnames)
        if basis == "blank":  # a placeholder with no name
            stats["blank_name"] += 1
            continue
        nk, stt = raw.upper(), (r["STATE_CODE"] or "").strip().upper()
        name_rows[nk] += 1
        name_states[nk].add(stt)
        if E.trade_name_of(raw):
            stats["dba_rows"] += 1
        if basis and whole:
            whole_name_person.append((len(handlers), nk))
        add(r, raw, basis)
    # a whole name that reads as a person but recurs at 3+ sites or in 2+ states is a company: individual = 0
    for i, nk in whole_name_person:
        if name_rows[nk] >= 3 or len(name_states[nk]) >= 2:
            h = handlers[i]
            h["individual"], h["individual_basis"], h["name_restored_recurring"] = 0, None, True
            stats["restored_recurring_name"] += 1
    whole_name_person = None
    for h in handlers:
        if h["individual"]:
            person_reasons[h["individual_basis"]] += 1
    stats["individual"] = sum(h["individual"] for h in handlers)
    stats["dba_owner_individual"] = sum(1 for h in handlers if h["individual"]
                                        and (h["individual_basis"] or "").startswith("dba_owner_"))
    log("handlers: %d kept of %d (NAICS match %d, blank name %d, individual %d, DBA rows %d, recurring person-like "
        "names read as companies %d)"
        % (len(handlers), stats["rows_source"], stats["naics_match"], stats["blank_name"], stats["individual"],
           stats["dba_rows"], stats["restored_recurring_name"]))
    kept_ids = {h["handler_id"] for h in handlers if not h["individual"]}  # diligence: organisations only

    # ---- diligence: violation and enforcement counts and last dates; as-of from all three activity tables
    max_date = None
    vio = collections.defaultdict(lambda: [0, None, 0])  # count, last date, unresolved count
    for r in reader(z, "RCRA_VIOLATIONS.csv"):
        d = E.iso_mdy(r["DATE_VIOLATION_DETERMINED"])
        if d and d > cap:
            d = None
        if d and (max_date is None or d > max_date):
            max_date = d
        hid = (r["ID_NUMBER"] or "").strip()
        if hid in kept_ids:
            v = vio[hid]
            v[0] += 1
            if d and (v[1] is None or d > v[1]):
                v[1] = d
            if not (r["ACTUAL_RTC_DATE"] or "").strip():
                v[2] += 1
    enf = collections.defaultdict(lambda: [0, None])
    for r in reader(z, "RCRA_ENFORCEMENTS.csv"):
        d = E.iso_mdy(r["ENFORCEMENT_ACTION_DATE"])
        if d and d > cap:
            d = None
        if d and (max_date is None or d > max_date):
            max_date = d
        hid = (r["ID_NUMBER"] or "").strip()
        if hid in kept_ids:
            v = enf[hid]
            v[0] += 1
            if d and (v[1] is None or d > v[1]):
                v[1] = d
    for r in reader(z, "RCRA_EVALUATIONS.csv"):
        d = E.iso_mdy(r["EVALUATION_START_DATE"])
        if d and d <= cap and (max_date is None or d > max_date):
            max_date = d
    z.close()
    source_as_of = min(max_date or cap, cap)
    diligence = []
    for h in handlers:
        h["source_as_of"] = source_as_of
        if h["individual"]:
            continue  # individuals stay out of compliance and enforcement tables
        v = vio.get(h["handler_id"], [0, None, 0])
        e = enf.get(h["handler_id"], [0, None])
        diligence.append({"handler_id": h["handler_id"], "name": h["name"], "state": h["state"], "individual": 0,
                          "violation_count": v[0], "violation_last_date": v[1],
                          "violations_without_return_to_compliance_date": v[2],
                          "enforcement_count": e[0], "enforcement_last_date": e[1], "source_as_of": source_as_of})
    with_vio = sum(1 for d in diligence if d["violation_count"])
    with_enf = sum(1 for d in diligence if d["enforcement_count"])
    log("diligence: %d handlers with violations, %d with enforcement; as-of %s" % (with_vio, with_enf, source_as_of))

    p_h = os.path.join(a.stage_dir, "handlers.jsonl.gz")
    p_d = os.path.join(a.stage_dir, "handlers_diligence.jsonl.gz")
    E.write_jsonl(p_h, handlers)
    E.write_jsonl(p_d, diligence)

    # ---- web: account map, no compliance fields
    mapped = [h for h in handlers if h["lat"] is not None and h["lon"] is not None]
    pick = E.web_pick(mapped, lambda h: not h["active"],
                      lambda h: (GEN_RANK.get(h["generator_size"], 3), h["name_key"] or "", h["handler_id"]), WEB_MAX)
    gen_counts = collections.Counter(h["generator_size"] or "not a generator / unknown" for h in handlers)
    web = {
        "dataset": DATASET,
        "title": "Metal-finishing and aerospace manufacturing sites registered as waste handlers (EPA RCRAInfo, "
                 "snapshot)",
        "source_url": LANDING_URL,
        "retrieved": a.retrieved,
        "source_as_of": source_as_of,
        "note": ("Account map of sites registered with EPA's RCRAInfo whose NAICS codes include machine shops (3327), "
                 "coating, plating and heat treating (33281), other fabricated metal (3329), aerospace products and "
                 "parts (3364), military vehicles (336992), electronic components (3344), instruments (3345), "
                 "primary metals (331), other miscellaneous manufacturing (3399), aircraft support/MRO (488190) or "
                 "air transportation (481). Snapshot of EPA's weekly RCRA download of %s (newest date in the data: "
                 "%s). generator_size is the federal generator class (LQG large, SQG small, VSQG very small "
                 "quantity generator), a rough size signal. Rule: active handlers with coordinates first; within "
                 "them aerospace (3364xx), machine-shop (332710) and coating/plating (3328xx) codes first, taken in "
                 "turn, then the other codes; within each group larger generator class first; at most %d rows (%d "
                 "listed of %d kept sites, %d with coordinates). City/ZIP level (the street is in the stage "
                 "table). Includes sole proprietors and individual registrants as published; individual = 1 marks a "
                 "name that reads as a person or sole proprietor."
                 % (file_date or member_date, source_as_of, WEB_MAX, len(pick), len(handlers), len(mapped))),
        "cols": ["name", "city", "state", "zip5", "naics", "generator_size", "lat", "lon", "individual"],
        "rows": [[h["name"], h["city"], h["state"], h["zip5"], h["naics"], h["generator_size"], h["lat"], h["lon"],
                  h["individual"]] for h in pick],
    }
    with open(WEB_PATH, "w", encoding="utf-8") as f:
        json.dump(web, f, ensure_ascii=False, separators=(",", ":"))
    log("web: %d rows, %d bytes" % (len(pick), os.path.getsize(WEB_PATH)))

    prov = {
        "dataset": DATASET,
        "title": "EPA RCRAInfo handler sites (ECHO RCRA download): metal-finishing, machining, aerospace and metals NAICS",
        "publisher": "US Environmental Protection Agency (RCRAInfo, via ECHO data downloads)",
        "source_url": LANDING_URL,
        "sources": [{"url": URL, "file": "rcra_downloads.zip", "retrieved": a.retrieved, "bytes": nbytes,
                     "sha256": digest, "last_modified": file_date,
                     "members": {k: v.file_size for k, v in members.items()},
                     "rows": stats["rows_source"], "source_as_of": source_as_of}],
        "data_dictionary": DOC_URL,
        "source_as_of": source_as_of,
        "source_as_of_note": ("Newest violation, enforcement or evaluation date in the download (%s), not later than "
                              "the file's own date (%s, HTTP Last-Modified; members dated %s). Refreshed weekly."
                              % (source_as_of, file_date, member_date)),
        "licence": "US Government work, not subject to copyright in the US (17 U.S.C. 105); ECHO downloads are public "
                   "with no key or registration (https://echo.epa.gov/tools/data-downloads).",
        "refresh": "Weekly. Re-running the script downloads the zip (about 120 MB, one request plus a HEAD), streams the "
                   "tables and rewrites all outputs.",
        "filters": ("Kept: handlers with at least one RCRA_NAICS code in the target list (prefixes %s; coarse codes %s). "
                    "%d of %d handler rows matched; %d with a blank name were left out. Every other matched row is "
                    "staged with its name and street as published: %d carry individual = 1 (%d of them 'OWNER DBA "
                    "TRADE NAME' rows whose owner reads as a person; %d rows carry a DBA and its trade_name); %d "
                    "person-like names recurring at 3+ sites or in 2+ states are read as companies (individual = 0). "
                    "Violation and enforcement data appear only as counts and last dates in handlers_diligence, "
                    "which leaves the individual = 1 handlers out."
                    % (", ".join(E.NAICS_PREFIXES), ", ".join(sorted(E.NAICS_COARSE_OK)), stats["naics_match"],
                       stats["rows_source"], stats["blank_name"], stats["individual"], stats["dba_owner_individual"],
                       stats["dba_rows"], stats["restored_recurring_name"])),
        "tables": {
            "handlers": {
                "rows_source": stats["rows_source"], "rows_kept": len(handlers), "gz_bytes": E.gz_size(p_h),
                "individual_rows": stats["individual"],
                "level": "one row per RCRAInfo handler id in the target NAICS list; no compliance data",
                "fields": {
                    "handler_id": "RCRAInfo handler id (ID_NUMBER); ECHO facilities.rcra_ids lists these",
                    "name": "FACILITY_NAME as published (the whole 'OWNER DBA TRADE NAME' when it has one)",
                    "name_key": "resolve.nm(name)",
                    "trade_name": "the part of FACILITY_NAME after DBA / D/B/A, else null",
                    "individual": "1 when the person test reads the registrant as a person or sole proprietor (see "
                                  "person_rule), else 0",
                    "individual_basis": "the person screen's reason when individual = 1, else null",
                    "street": "%s as published" % street_col, "city": "CITY_NAME", "state": "STATE_CODE",
                    "zip5": "first 5 digits of ZIP_CODE", "lat": "LATITUDE83 (NAD83, 5 dp), null when absent",
                    "lon": "LONGITUDE83",
                    "naics": "first listed RCRA_NAICS code when it is a target, else the first target code "
                             "(RCRAInfo marks no primary code)",
                    "naics_list": "all RCRA_NAICS codes for the id, in file order",
                    "naics_group": "plain-English group of naics",
                    "generator_size": "FED_WASTE_GENERATOR: 1 = LQG, 2 = SQG, 3 = VSQG; null for N (not a "
                                      "generator) or blank",
                    "generator_code": "FED_WASTE_GENERATOR as published",
                    "biennial_report_universe": "HREPORT_UNIVERSE_RECORD as published (e.g. LQG, SQG, Other)",
                    "transporter": "TRANSPORTER = Y", "operating_tsdf": "OPERATING_TSDF has any flag set",
                    "active": "first character of ACTIVE_SITE is 'H' (active handler activity); EPA does not "
                              "document the flag string, so this is an interpretation",
                    "active_site_flags": "ACTIVE_SITE as published (5 positional flags)",
                    "name_restored_recurring": "person-like name read as a company (individual = 0) because it "
                                               "recurs at 3+ sites or in 2+ states",
                    "source_as_of": "dataset as-of date",
                },
            },
            "handlers_diligence": {
                "rows_kept": len(diligence), "gz_bytes": E.gz_size(p_d), "flagged": "diligence", "sensitive": True,
                "individual_rows": 0, "individual_rows_left_out": stats["individual"],
                "level": "one row per handler in 'handlers' with individual = 0 (individuals stay out of compliance "
                         "tables): violation and enforcement counts and last dates only; "
                         "no descriptions, citations or amounts. Never used in web files, titles or notes.",
                "fields": {
                    "handler_id": "ID_NUMBER", "name": "as in handlers", "state": "STATE_CODE",
                    "individual": "always 0 (individual = 1 handlers are left out)",
                    "violation_count": "rows in RCRA_VIOLATIONS for the id",
                    "violation_last_date": "latest DATE_VIOLATION_DETERMINED (ISO)",
                    "violations_without_return_to_compliance_date": "violation rows with no ACTUAL_RTC_DATE",
                    "enforcement_count": "rows in RCRA_ENFORCEMENTS for the id (informal and formal)",
                    "enforcement_last_date": "latest ENFORCEMENT_ACTION_DATE (ISO)",
                    "source_as_of": "dataset as-of date",
                },
                "handlers_with_violations": with_vio, "handlers_with_enforcement": with_enf,
            },
        },
        "generator_size_counts": dict(gen_counts),
        "naics_groups_kept": dict(collections.Counter(h["naics_group"] for h in handlers).most_common()),
        "keys": ["handler_id", "name", "name_key", "city", "state", "zip5", "lat", "lon", "naics"],
        "summary": {"handlers": len(handlers), "active": sum(1 for h in handlers if h["active"]),
                    "with_coordinates": len(mapped), "web_rows": len(pick),
                    "web_individual_rows": sum(h["individual"] for h in pick)},
        "person_rule": E.PERSON_RULE,
        "person_rows_dropped": 0,
        "individual_rows": {"handlers": stats["individual"], "handlers_diligence": 0},
        "individual_reasons": {k: v for k, v in person_reasons.items() if k},
        "blank_name_rows_dropped": stats["blank_name"],
        "gaps": [
            "Includes sole proprietors and individual registrants as published (name, trade name and street); "
            "individual = 1 marks them (%d handlers) so lists can be narrowed to organisations. The flag comes from "
            "a name screen and can misread a few names either way. handlers_diligence leaves them out."
            % stats["individual"],
            "NAICS sits in a separate self-reported table; many handlers have none and are missed, and codes can be "
            "stale. Several codes per id, none marked primary.",
            "No registration or notification date is in the facility table, so this is an account list, not a "
            "trigger.",
            "The ACTIVE_SITE flag string is undocumented in the download summary; 'active' reads its first position "
            "('H' = active handler) and the raw string is kept.",
            "Many sites lack coordinates (lat/lon null); they stay in the stage table but not in the web map.",
            "Generator class is the latest notification, a rough size proxy only; competing platers (33281x) appear "
            "alongside buyers.",
        ],
        "script": "data/public/fetch/%s.py" % DATASET,
    }
    with open(PROV_PATH, "w", encoding="utf-8") as f:
        json.dump(prov, f, ensure_ascii=False, indent=1)
        f.write("\n")
    if not a.keep_raw:
        shutil.rmtree(a.raw_dir, ignore_errors=True)
        log("raw folder deleted")
    print(json.dumps({"handlers": len(handlers), "diligence": len(diligence), "web_rows": len(pick),
                      "source_as_of": source_as_of, "file_date": file_date,
                      "person_dropped": 0, "individual": stats["individual"], "generator_size": dict(gen_counts),
                      "gz": {"handlers": E.gz_size(p_h), "handlers_diligence": E.gz_size(p_d)}}))


if __name__ == "__main__":
    main()
