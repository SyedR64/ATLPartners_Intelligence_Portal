#!/usr/bin/env python3
"""faa_sdr: FAA Service Difficulty Reports (SDRs) on accessory, instrument, avionics, hydraulic, fuel, electrical and
landing-gear components, with the part manufacturer, for a part-maker x ATA-chapter watch list.

Source (FAA Aviation Safety, Service Difficulty Reporting System; no key, no login, User-Agent "ATL-public-data/1.0")
    Landing page https://www.faa.gov/av-info/download_SDR links one CSV per year:
        https://external.apic4e.faa.gov/sdrs/retrieve/SDR-<year>.csv
    The current year and the year before are read (26 MB and 33 MB on 2026-12-09). The files are sorted oldest first
    and the server ignores Range requests, so each file is pulled whole (streamed and gzip-compressed as written to
    <cache>/raw/faa_sdr/SDR-<year>.csv.gz, read once, then deleted unless --keep-raw). bytes and sha256 in provenance
    are those of the uncompressed CSV as served. 76 columns; one row per report.

Filters
    * Kept: reports whose JASC/ATA chapter (first two digits of JASCCode) is 24 electrical power, 28 fuel, 29 hydraulic
      power, 31 indicating/recording, 32 landing gear, 34 navigation, 36 pneumatic or 49 APU (basis 'ata'), plus
      reports in any other chapter whose part or component name is an accessory, instrument or avionics item
      (pump, actuator, servo, generator, starter, IDG, inverter, battery, fuel control, governor, valve, indicator,
      gauge, transducer, sensor, probe, display, computer, radio, transceiver, brake, wheel, strut; basis
      'part_name'). Structural chapters 51-57 are taken only on the part-name rule.
    * Never staged: operator designator, submitter designator, operator control number, FAA receiving office,
      registration (N-number), aircraft/engine/propeller/part/component serial numbers, structural location fields.
      The free-text discrepancy is kept only when it is 200 characters or less and holds no '@', phone-like number,
      or employee/badge/clock number; otherwise it is null.
    * name = part manufacturer (PartMake, FAA manufacturer code as published, trailing X padding removed); when the
      report gives no part maker, the component maker (ComponentMake) with name_source 'component_make'.
      Person flag: the shared sam_fpds_entities.person_name_basis runs on PartMake and ComponentMake; makers are kept as
      published, and individual = 1 (individual_basis = the test) when the row's name reads as a person's name.

Outputs
    <stage-dir>/reports.jsonl.gz       one row per kept report
    data/public/web/faa_sdr.json       watch list: part maker x ATA chapter, reports in the last 12 months, top 300
    data/public/provenance/faa_sdr.json

Usage
    python3 data/public/fetch/faa_sdr.py [--stage-dir DIR] [--raw-dir DIR] [--retrieved YYYY-MM-DD]
        [--years 2026 2025] [--keep-raw] [--no-download]
"""
import argparse
import collections
import csv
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
import urllib.request

DATASET = "faa_sdr"
UA = "ATL-public-data/1.0"
HOME = os.path.expanduser("~")
FETCH_DIR = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.abspath(os.path.join(FETCH_DIR, "..", "..", ".."))
CACHE = os.path.join(HOME, "ATL", "public-data-cache")
DEFAULT_RAW = os.path.join(CACHE, "raw", DATASET)
DEFAULT_STAGE = os.path.join(CACHE, "stage", DATASET)
FAA_AIRCRAFT = os.path.join(CACHE, "stage", "faa_registry", "aircraft.jsonl.gz")
WEB_PATH = os.path.join(REPO, "data", "public", "web", DATASET + ".json")
PROV_PATH = os.path.join(REPO, "data", "public", "provenance", DATASET + ".json")

LANDING = "https://www.faa.gov/av-info/download_SDR"
FILE_URL = "https://external.apic4e.faa.gov/sdrs/retrieve/SDR-%d.csv"
WEB_MAX = 300
NARRATIVE_MAX = 200

sys.path.insert(0, FETCH_DIR)
import resolve  # noqa: E402  (imports build_db; standard library only)
import sam_fpds_entities as sfe  # noqa: E402

KEEP_CHAPTERS = {"24", "28", "29", "31", "32", "34", "36", "49"}
STRUCTURE_CHAPTERS = {"51", "52", "53", "54", "55", "56", "57"}
CHAPTER_NAMES = {
    "21": "air conditioning", "22": "auto flight", "23": "communications", "24": "electrical power",
    "25": "equipment/furnishings", "26": "fire protection", "27": "flight controls", "28": "fuel",
    "29": "hydraulic power", "30": "ice and rain protection", "31": "indicating/recording systems",
    "32": "landing gear", "33": "lights", "34": "navigation", "35": "oxygen", "36": "pneumatic",
    "38": "water/waste", "45": "central maintenance system", "46": "information systems", "49": "airborne APU",
    "51": "standard practices/structures", "52": "doors", "53": "fuselage", "54": "nacelles/pylons",
    "55": "stabilizers", "56": "windows", "57": "wings", "61": "propellers", "62": "main rotor",
    "63": "main rotor drive", "64": "tail rotor", "65": "tail rotor drive", "67": "rotors flight control",
    "71": "powerplant", "72": "engine", "73": "engine fuel and control", "74": "ignition", "75": "engine air",
    "76": "engine controls", "77": "engine indicating", "78": "exhaust", "79": "engine oil", "80": "starting",
    "81": "turbines", "82": "water injection", "83": "accessory gearboxes", "85": "reciprocating engine",
    "11": "placards and markings", "12": "servicing", "05": "time limits/maintenance checks",
}
PART_RX = re.compile(
    r"\b(PUMPS?|ACTUATORS?|ACTR|ACTUATOR ASSY|SERVOS?|SERVO ?VALVE|GENERATORS?|GEN|STARTERS?|STARTER[- ]GENERATOR|"
    r"ALTERNATORS?|INVERTERS?|IDG|CSD|TRU|TRANSFORMER|RECTIFIER|BATTERY|BATTERIES|FUEL CONTROL|FCU|FMU|HMU|"
    r"GOVERNOR|VALVES?|VLV|INDICATORS?|IND|GAUGES?|INSTRUMENTS?|TRANSDUCERS?|TRANSMITTERS?|SENSORS?|PROBES?|"
    r"ACCUMULATORS?|DISPLAYS?|COMPUTERS?|RADIOS?|TRANSCEIVERS?|TRANSPONDERS?|AUTOPILOT|AHRS|ADIRU|ADC|EFIS|"
    r"BRAKES?|BRAKE ASSY|WHEELS?|STRUTS?|SHOCK STRUT|GEARBOX|FILTER|MANIFOLD|NOZZLE|SWITCH|RELAY|CONTROLLER|"
    r"CONTROL UNIT|MODULE)\b")
PII_RX = re.compile(r"@|\b\d{3}[-. ]\d{3}[-. ]\d{4}\b|\b(?:EMP|EMPLOYEE|BADGE|CLOCK|STAMP)\s*(?:NO|NUMBER|#|ID)?\s*"
                    r"[:#.]?\s*\d", re.I)
PLACEHOLDER = {"", "UNK", "UNKNOWN", "N/A", "NA", "NONE", "UNKNWN", "UNKOWN", "NOT LISTED", "-", "--", "OTHER", "XXX"}

FIELDS = ["DifficultyDate", "SubmissionDate", "SubmitterTypeCode", "SDRType", "JASCCode", "NatureOfConditionA",
          "NatureOfConditionB", "NatureOfConditionC", "PrecautionaryProcedureA", "StageOfOperationCode",
          "HowDiscoveredCode", "AircraftMake", "AircraftModel", "EngineMake", "EngineModel", "PartMake", "PartName",
          "PartNumber", "PartCondition", "PartLocation", "PartTotalTime", "PartTimeSince", "PartSinceCode",
          "ComponentMake", "ComponentModel", "ComponentName", "ComponentPartNumber", "Discrepancy"]


def log(msg):
    print("[%s] %s" % (DATASET, msg), file=sys.stderr, flush=True)


def download(url, dest, tries=4):
    """Stream url to dest (gzip-compressed as written when dest ends in .gz) with the plain client name; retry
    403/429/5xx and network errors with backoff. Returns (bytes, sha256) of the uncompressed content."""
    for i in range(tries):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": UA})
            h = hashlib.sha256()
            n = 0
            opener = gzip.open if dest.endswith(".gz") else open
            with urllib.request.urlopen(req, timeout=600) as r, opener(dest, "wb") as f:
                while True:
                    b = r.read(1 << 20)
                    if not b:
                        break
                    f.write(b)
                    h.update(b)
                    n += len(b)
            return n, h.hexdigest()
        except urllib.error.HTTPError as e:
            if e.code not in (403, 429) and e.code < 500:
                raise RuntimeError("HTTP %s for %s" % (e.code, url))
            log("HTTP %s (%d/%d) %s" % (e.code, i + 1, tries, url))
        except Exception as e:  # noqa: BLE001
            log("download failed (%d/%d) %s: %s" % (i + 1, tries, url, e))
        time.sleep(10 * (i + 1))
    raise RuntimeError("giving up on " + url)


def size_sha(path):
    """(bytes, sha256) of the content, uncompressed for .gz files."""
    h, n = hashlib.sha256(), 0
    with (gzip.open(path, "rb") if path.endswith(".gz") else open(path, "rb")) as f:
        for b in iter(lambda: f.read(1 << 20), b""):
            h.update(b)
            n += len(b)
    return n, h.hexdigest()


def clean(v):
    v = re.sub(r"\s+", " ", (v or "")).strip()
    return v or None


def maker(v):
    v = clean(v)
    if not v:
        return None
    v = re.sub(r"X{3,}$", "", v.upper()).strip(" -,.")
    return None if v in PLACEHOLDER else v


def mdy(v):
    m = re.match(r"^\s*(\d{1,2})/(\d{1,2})/(\d{4})", v or "")
    if not m:
        return None
    try:
        return dt.date(int(m.group(3)), int(m.group(1)), int(m.group(2))).isoformat()
    except ValueError:
        return None


def num(v):
    v = (v or "").replace(",", "").strip()
    try:
        f = float(v)
    except ValueError:
        return None
    return int(f) if f == int(f) else round(f, 1)


def narrative(v):
    v = clean(v)
    if not v or len(v) > NARRATIVE_MAX or PII_RX.search(v):
        return None
    return v


def write_jsonl(path, rows):
    with gzip.open(path, "wt", encoding="utf-8") as g:
        for r in rows:
            g.write(json.dumps(r, ensure_ascii=False, separators=(",", ":")) + "\n")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--stage-dir", default=DEFAULT_STAGE)
    ap.add_argument("--raw-dir", default=DEFAULT_RAW)
    ap.add_argument("--retrieved", default=dt.date.today().isoformat(), help="retrieval date (ISO); default today")
    ap.add_argument("--years", type=int, nargs="+", default=None, help="file years; default this year and last")
    ap.add_argument("--keep-raw", action="store_true")
    ap.add_argument("--no-download", action="store_true",
                    help="reuse SDR-<year>.csv.gz (or .csv) already in the raw folder")
    a = ap.parse_args()
    os.makedirs(a.stage_dir, exist_ok=True)
    os.makedirs(a.raw_dir, exist_ok=True)
    today = dt.date.fromisoformat(a.retrieved)
    years = a.years or [today.year, today.year - 1]
    csv.field_size_limit(1 << 26)

    given, surnames = sfe.load_given_names(FAA_AIRCRAFT)
    log("person screen: %d given names, %d surnames" % (len(given), len(surnames)))

    stats = collections.Counter()
    person_reasons = collections.Counter()
    sources, rows = [], []
    max_sub = None
    for y in years:
        url = FILE_URL % y
        path = os.path.join(a.raw_dir, "SDR-%d.csv.gz" % y)
        plain = os.path.join(a.raw_dir, "SDR-%d.csv" % y)
        if a.no_download and not os.path.exists(path) and os.path.exists(plain):
            path = plain
        if a.no_download and os.path.exists(path):
            nbytes, sha = size_sha(path)
        else:
            log("downloading %s" % url)
            nbytes, sha = download(url, path)
            time.sleep(2)
        n = kept = 0
        ymax = None
        opener = gzip.open if path.endswith(".gz") else open
        with opener(path, "rt", encoding="utf-8-sig", errors="replace", newline="") as f:
            rd = csv.DictReader(f)
            missing = [c for c in FIELDS if c not in (rd.fieldnames or [])]
            if missing:
                raise SystemExit("SDR-%d.csv: missing columns %s" % (y, missing))
            ncols = len(rd.fieldnames)
            for r in rd:
                n += 1
                sub = (r.get("SubmissionDate") or "")[:10] or None
                if sub and (ymax is None or sub > ymax):
                    ymax = sub
                jasc = re.sub(r"\D", "", r.get("JASCCode") or "")
                ch = jasc[:2] if len(jasc) >= 2 else None
                pname, cname = clean(r.get("PartName")), clean(r.get("ComponentName"))
                if ch in KEEP_CHAPTERS:
                    basis = "ata"
                elif PART_RX.search((pname or "").upper()) or PART_RX.search((cname or "").upper()):
                    basis = "part_name"
                else:
                    stats["other_chapter"] += 1
                    continue
                pmake, cmake = maker(r.get("PartMake")), maker(r.get("ComponentMake"))
                pb = sfe.person_name_basis(pmake, given, surnames) if pmake else None
                cb = sfe.person_name_basis(cmake, given, surnames) if cmake else None
                for label, b in (("part_make", pb), ("component_make", cb)):
                    if b:  # counted only; the maker is kept as published
                        stats["person_" + label] += 1
                        person_reasons[b] += 1
                name, source = (pmake, "part_make") if pmake else ((cmake, "component_make") if cmake else (None, None))
                ibasis = (pb if source == "part_make" else cb) if source else None
                disc_raw = clean(r.get("Discrepancy"))
                disc = narrative(disc_raw)
                if disc_raw and not disc:
                    stats["narrative_dropped"] += 1
                rows.append({
                    "difficulty_date": mdy(r.get("DifficultyDate")),
                    "submission_date": sub,
                    "file_year": y,
                    "jasc_code": jasc or None,
                    "ata_chapter": ch,
                    "ata_chapter_name": CHAPTER_NAMES.get(ch),
                    "basis": basis,
                    "sdr_type": clean(r.get("SDRType")),
                    "submitter_type": clean(r.get("SubmitterTypeCode")),
                    "nature_of_condition": [c for c in (clean(r.get("NatureOfConditionA")),
                                                        clean(r.get("NatureOfConditionB")),
                                                        clean(r.get("NatureOfConditionC"))) if c] or None,
                    "precautionary_procedure": clean(r.get("PrecautionaryProcedureA")),
                    "stage_of_operation": clean(r.get("StageOfOperationCode")),
                    "how_discovered": clean(r.get("HowDiscoveredCode")),
                    "aircraft_make": clean(r.get("AircraftMake")),
                    "aircraft_model": clean(r.get("AircraftModel")),
                    "engine_make": clean(r.get("EngineMake")),
                    "engine_model": clean(r.get("EngineModel")),
                    "name": name,
                    "name_source": source,
                    "name_key": resolve.nm(name) if name else None,
                    "individual": 1 if ibasis else 0,
                    "individual_basis": ibasis,
                    "part_make": pmake,
                    "part_name": pname,
                    "part_number": clean(r.get("PartNumber")),
                    "part_condition": clean(r.get("PartCondition")),
                    "part_location": clean(r.get("PartLocation")),
                    "part_total_time_hrs": num(r.get("PartTotalTime")),
                    "part_time_since": num(r.get("PartTimeSince")),
                    "part_since_code": clean(r.get("PartSinceCode")),
                    "component_make": cmake,
                    "component_model": clean(r.get("ComponentModel")),
                    "component_name": cname,
                    "component_part_number": clean(r.get("ComponentPartNumber")),
                    "discrepancy_short": disc,
                })
                kept += 1
        stats["rows_source"] += n
        if ymax and (max_sub is None or ymax > max_sub):
            max_sub = ymax
        sources.append({"url": url, "file": "SDR-%d.csv" % y, "retrieved": a.retrieved, "bytes": nbytes,
                        "sha256": sha, "rows": n, "columns": ncols, "rows_kept": kept, "source_as_of": ymax})
        log("SDR-%d: %d rows, %d kept, newest submission %s" % (y, n, kept, ymax))
        if not a.keep_raw:
            os.remove(path)

    rows.sort(key=lambda r: (r["difficulty_date"] or "", r["submission_date"] or ""), reverse=True)
    max_diff = max(r["difficulty_date"] for r in rows if r["difficulty_date"])
    stage_path = os.path.join(a.stage_dir, "reports.jsonl.gz")
    write_jsonl(stage_path, rows)
    gz = os.path.getsize(stage_path)
    by_basis = collections.Counter(r["basis"] for r in rows)
    by_chapter = collections.Counter(r["ata_chapter"] for r in rows)
    named = sum(1 for r in rows if r["name"])
    log("kept %d reports (%s), %d with a maker; stage %d bytes" % (len(rows), dict(by_basis), named, gz))

    # ---- web: watch list, maker x ATA chapter over the last 12 months (by difficulty date)
    cutoff = (today - dt.timedelta(days=365)).isoformat()
    grp = {}
    for r in rows:
        if not r["name"] or not r["difficulty_date"] or r["difficulty_date"] < cutoff:
            continue
        k = (r["name"], r["ata_chapter"])
        g = grp.get(k)
        if g is None:
            g = grp[k] = {"n": 0, "latest": "", "pns": set(), "parts": collections.Counter(), "ind": r["individual"],
                          "models": collections.Counter(), "conds": collections.Counter(), "src": collections.Counter()}
        g["n"] += 1
        g["latest"] = max(g["latest"], r["difficulty_date"])
        if r["part_number"]:
            g["pns"].add(r["part_number"])
        if r["part_name"]:
            g["parts"][r["part_name"].upper()] += 1
        if r["aircraft_model"]:
            g["models"][((r["aircraft_make"] or "") + " " + r["aircraft_model"]).strip()] += 1
        if r["part_condition"]:
            g["conds"][r["part_condition"].upper()] += 1
        g["src"][r["name_source"]] += 1

    def top(c, n):
        return "; ".join(k for k, _ in sorted(c.items(), key=lambda kv: (-kv[1], kv[0]))[:n])

    watch = sorted(grp.items(), key=lambda kv: (-kv[1]["n"], -int(kv[1]["latest"].replace("-", "")), kv[0][0]))
    pick = watch[:WEB_MAX]
    in_window = sum(1 for r in rows if r["difficulty_date"] and r["difficulty_date"] >= cutoff)
    web = {
        "dataset": DATASET,
        "title": "FAA Service Difficulty Reports: part maker x ATA chapter watch list (12-month snapshot)",
        "source_url": LANDING,
        "retrieved": a.retrieved,
        "source_as_of": max_sub,
        "note": ("Service Difficulty Reports filed with the FAA (mostly by airlines' maintenance departments) on "
                 "electrical, fuel, hydraulic, instrument, landing-gear, navigation, pneumatic and APU components, "
                 "plus accessory items in other chapters (pumps, actuators, valves, generators, starters, "
                 "indicators, sensors), with a difficulty date from %s to %s. One row per part maker and ATA chapter, "
                 "ranked by reports in that window (top %d of %d pairs; %d reports in the window). name is the FAA "
                 "manufacturer code as published (e.g. HNYWL, HMLTNSNSTRND); when a report names no part maker the "
                 "component maker is used. Reports are filed by operators and repair stations, so large airlines "
                 "dominate and small operators are under-represented; operators are not shown. individual = 1 when "
                 "the maker name reads as a person's name (kept as published). Newest submission "
                 "%s; snapshot retrieved %s." % (cutoff, max_diff, len(pick), len(grp), in_window, max_sub,
                                                 a.retrieved)),
        "cols": ["name", "ata_chapter", "ata_chapter_name", "reports_12m", "latest_difficulty_date", "part_numbers",
                 "top_parts", "top_aircraft", "top_conditions", "individual"],
        "rows": [[k[0], k[1], CHAPTER_NAMES.get(k[1]), g["n"], g["latest"], len(g["pns"]), top(g["parts"], 3),
                  top(g["models"], 3), top(g["conds"], 3), g["ind"]] for k, g in pick],
    }
    with open(WEB_PATH, "w", encoding="utf-8") as f:
        json.dump(web, f, ensure_ascii=False, separators=(",", ":"))
    log("web: %d rows, %d bytes" % (len(pick), os.path.getsize(WEB_PATH)))

    prov = {
        "dataset": DATASET,
        "title": "FAA Service Difficulty Reports (%s): accessory, instrument, avionics, hydraulic, fuel, electrical "
                 "and landing-gear components" % ", ".join(str(y) for y in years),
        "publisher": "Federal Aviation Administration, Flight Standards Service (Service Difficulty Reporting System)",
        "source_url": LANDING,
        "sources": sources,
        "source_as_of": max_sub,
        "source_as_of_note": ("Newest SubmissionDate in the files (%s); newest DifficultyDate among kept rows %s."
                              % (max_sub, max_diff)),
        "licence": "U.S. Government work, not subject to copyright (17 U.S.C. 105). Public download, no key, login or "
                   "registration used.",
        "refresh": "The FAA appends reports daily to the current year's file. Re-running the script downloads this "
                   "year's and last year's files whole (about 60 MB; the server ignores Range requests and the files "
                   "are oldest first), rebuilds the table and deletes the raw files (with --keep-raw it keeps them "
                   "gzip-compressed as SDR-<year>.csv.gz). Weekly is enough for a watch "
                   "list. The FAA notes SDRS is being upgraded, so the file URL may change.",
        "filters": ("Kept %d of %d reports: ATA/JASC chapters 24, 28, 29, 31, 32, 34, 36, 49 (%d, basis 'ata'), plus "
                    "reports in other chapters whose part or component name is an accessory, instrument or avionics "
                    "item (%d, basis 'part_name'; see PART_RX in the script). Dropped %d reports in other chapters "
                    "with no such part name. Operator and submitter designators, operator control number, FAA office, "
                    "N-number and every serial number are never staged; the discrepancy text is kept only when 200 "
                    "characters or less with no '@', phone-like or employee/badge number (%d dropped)."
                    % (len(rows), stats["rows_source"], by_basis["ata"], by_basis["part_name"],
                       stats["other_chapter"], stats["narrative_dropped"])),
        "tables": {
            "reports": {
                "rows_source": stats["rows_source"], "rows_kept": len(rows), "gz_bytes": gz,
                "individual_rows": sum(r["individual"] for r in rows),
                "level": "one row per service difficulty report",
                "fields": {
                    "difficulty_date": "ISO date of the difficulty (DifficultyDate)",
                    "submission_date": "ISO date the report was submitted (SubmissionDate)",
                    "file_year": "year of the yearly file the row came from",
                    "jasc_code": "4-digit JASC code (FAA Joint Aircraft System/Component code, ATA-based)",
                    "ata_chapter": "first two digits of jasc_code", "ata_chapter_name": "chapter title (derived)",
                    "basis": "'ata' (kept chapter) or 'part_name' (accessory part name in another chapter)",
                    "sdr_type": "SDRType code as published",
                    "submitter_type": "SubmitterTypeCode as published (A = air carrier, most rows)",
                    "nature_of_condition": "NatureOfCondition A-C codes as published (list)",
                    "precautionary_procedure": "PrecautionaryProcedureA code",
                    "stage_of_operation": "StageOfOperationCode (e.g. CR cruise, IN inspection)",
                    "how_discovered": "HowDiscoveredCode",
                    "aircraft_make": "aircraft make as published", "aircraft_model": "aircraft model as published",
                    "engine_make": "engine make", "engine_model": "engine model",
                    "name": "part manufacturer (organisation, FAA code as published); the component maker when no "
                            "part maker is given",
                    "name_source": "'part_make' or 'component_make'", "name_key": "resolve.nm(name)",
                    "individual": "1 when name reads as a person's name under the shared screen "
                                  "(sam_fpds_entities.person_name_basis), else 0",
                    "individual_basis": "the screen's reason for name (initial, given_name, given_first), null when "
                                        "individual = 0",
                    "part_make": "PartMake as published (trailing X padding removed), including makers that read as "
                                 "a person's name",
                    "part_name": "PartName", "part_number": "PartNumber",
                    "part_condition": "PartCondition: short condition text (e.g. FAULTED, LEAKING, CRACKED)",
                    "part_location": "PartLocation (e.g. LEFT MLG, ZONE 900)",
                    "part_total_time_hrs": "PartTotalTime, hours", "part_time_since": "PartTimeSince (hours since "
                                                                                       "the event in part_since_code)",
                    "part_since_code": "PartSinceCode (e.g. overhaul, repair, new)",
                    "component_make": "ComponentMake (the higher assembly's maker) as published",
                    "component_model": "ComponentModel", "component_name": "ComponentName",
                    "component_part_number": "ComponentPartNumber",
                    "discrepancy_short": "free-text discrepancy when 200 characters or less and screened, else null",
                },
            },
        },
        "keys": ["name", "name_key", "part_number", "aircraft_model"],
        "summary": {"reports": len(rows), "by_basis": dict(by_basis), "with_maker": named,
                    "by_chapter": dict(by_chapter.most_common()), "web_pairs": len(grp), "web_rows": len(pick),
                    "reports_12m": in_window},
        "person_rule": ("Rows are kept and flagged, never dropped or blanked. sam_fpds_entities.person_name_basis (the "
                        "layer's shared screen) is run on PartMake and ComponentMake; makers are kept as published "
                        "(%d part makers and %d component makers read as a person's name), and individual = 1 with "
                        "individual_basis when the row's name (part maker, else component maker) reads as a person's "
                        "name. Operator designators, N-numbers and serial numbers are not part of this table, and long "
                        "narratives or ones holding an email, phone or employee number are dropped."
                        % (stats["person_part_make"], stats["person_component_make"])),
        "person_rows_dropped": 0,
        "person_rows_blanked": 0,
        "individual_rows": sum(r["individual"] for r in rows),
        "person_reasons": dict(person_reasons),
        "gaps": [
            "Includes sole proprietors and individual registrants as published: %d reports name a maker that reads "
            "as a person's name and carry individual = 1, with the maker as the FAA publishes it." % sum(
                r["individual"] for r in rows),
            "Operator designators are deliberately not staged (brief), so the feed cannot say which airline or "
            "charter operator filed a report; it is a part-maker and component watch list, not an operator lead "
            "list.",
            "%d%% of kept reports give neither a part maker nor a component maker, and many no part number; those "
            "rows keep name null and are left out of the watch list (%d of %d kept rows have a maker)."
            % (round(100 - 100.0 * named / max(len(rows), 1)), named, len(rows)),
            "Part makers are FAA manufacturer codes (HNYWL, HMLTNSNSTRND, RKWELL, CNDAIR); they are not expanded to "
            "company names and do not join the company table without a code list.",
            "Reports are filed mainly by large air carriers (submitter type A); small operators and general aviation "
            "are under-represented, so counts reflect fleet size as much as part reliability.",
            "The 2026 file is cumulative to the newest submission; difficulty dates can be weeks older than "
            "submission dates.",
        ],
        "script": "data/public/fetch/%s.py" % DATASET,
    }
    with open(PROV_PATH, "w", encoding="utf-8") as f:
        json.dump(prov, f, ensure_ascii=False, indent=1)
        f.write("\n")
    if not a.keep_raw:
        shutil.rmtree(a.raw_dir, ignore_errors=True)
    print(json.dumps({"reports": len(rows), "rows_source": stats["rows_source"], "gz_bytes": gz,
                      "by_basis": dict(by_basis), "with_maker": named, "source_as_of": max_sub,
                      "max_difficulty": max_diff, "web_rows": len(pick), "pairs": len(grp),
                      "narrative_dropped": stats["narrative_dropped"],
                      "person": [stats["person_part_make"], stats["person_component_make"]]}))


if __name__ == "__main__":
    main()
