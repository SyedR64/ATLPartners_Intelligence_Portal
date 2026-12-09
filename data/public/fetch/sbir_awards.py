#!/usr/bin/env python3
"""sbir_awards: SBIR/STTR awards (no-abstract file) for DOD, NASA, DOT, DHS and DOE, plus any award whose firm
matches a company the layer already resolved.

Source
    SBA / sbir.gov award data, "no abstract" version, one CSV (UTF-8 with BOM, 41 columns):
    https://data.www.sbir.gov/mod_awarddatapublic_no_abstract/award_data_no_abstract.csv
    Landing page: https://www.sbir.gov/data-resources . No key or login. About 92 MB; the publisher refreshes it
    roughly monthly (the HTTP Last-Modified header is recorded as source_as_of).

Filters
    Every row is read. A row is kept when its Agency is DOD, NASA, DOT, DHS or DOE (see AGENCY_SHORT), or when the
    firm matches an entity key of the layer (<cache>/entity_keys.json.gz: UEI, else resolve.nm(name)|zip5, else
    resolve.nm(name)|state). Rows are then dropped when the firm name is blank or redacted, or reads as a person's
    name under the shared screen (sam_fpds_entities.person_name_basis); dropped people are counted, never stored.
    SBIR has no NAICS field, so the sector NAICS filter does not apply here.

Columns never read into the stage files
    Contact Name/Title/Phone/Email, PI Name/Title/Phone/Email, RI Name, RI POC Name/Phone (people and their contact
    details) and the ownership-demographic flags (HUBZone Owned, Socially and Economically Disadvantaged, Woman Owned).

Outputs
    stage  <cache>/stage/sbir_awards/awards.jsonl.gz   one row per kept award
    stage  <cache>/stage/sbir_awards/firms.jsonl.gz    rollup per UEI, else per name_key + zip5
    web    data/public/web/sbir_awards.json            firms (no identifiers), rule stated in its note
    prov   data/public/provenance/sbir_awards.json
    The raw CSV is streamed to <cache>/raw/sbir_awards/, hashed, parsed and deleted (unless --keep-raw).

Usage
    python3 data/public/fetch/sbir_awards.py [--retrieved YYYY-MM-DD] [--keep-raw]
"""
import argparse
import collections
import csv
import datetime as dt
import email.utils
import gzip
import hashlib
import json
import os
import re
import sys
import time
import urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import resolve  # noqa: E402  (imports build_db; used for resolve.nm only)
import sam_fpds_entities as person_screen  # noqa: E402  (shared person-name screen)

DATASET = "sbir_awards"
URL = "https://data.www.sbir.gov/mod_awarddatapublic_no_abstract/award_data_no_abstract.csv"
LANDING = "https://www.sbir.gov/data-resources"
UA = "ATL-public-data/1.0"
CACHE = os.path.expanduser("~/ATL/public-data-cache")
RAW = os.path.join(CACHE, "raw", DATASET)
STAGE = os.path.join(CACHE, "stage", DATASET)
KEYS = os.path.join(CACHE, "entity_keys.json.gz")
FAA_AIRCRAFT = os.path.join(CACHE, "stage", "faa_registry", "aircraft.jsonl.gz")
ROOT = os.path.dirname(HERE)  # data/public
WEB_PATH = os.path.join(ROOT, "web", DATASET + ".json")
PROV_PATH = os.path.join(ROOT, "provenance", DATASET + ".json")
RAW_FILE = "award_data_no_abstract.csv"

AGENCY_SHORT = {
    "Department of Defense": "DOD",
    "National Aeronautics and Space Administration": "NASA",
    "Department of Transportation": "DOT",
    "Department of Homeland Security": "DHS",
    "Department of Energy": "DOE",
}
KEEP_AGENCIES = set(AGENCY_SHORT.values())
OTHER_SHORT = {
    "National Science Foundation": "NSF",
    "Department of Health and Human Services": "HHS",
    "Department of Agriculture": "USDA",
    "Department of Commerce": "DOC",
    "Environmental Protection Agency": "EPA",
    "Department of Education": "ED",
    "Nuclear Regulatory Commission": "NRC",
    "Department of the Interior": "DOI",
}

# Person columns and ownership-demographic flags: never copied (listed so the provenance can name them).
DROPPED_COLUMNS = ["Contact Name", "Contact Title", "Contact Phone", "Contact Email", "PI Name", "PI Title", "PI Phone",
                   "PI Email", "RI Name", "RI POC Name", "RI POC Phone", "HUBZone Owned",
                   "Socially and Economically Disadvantaged", "Woman Owned"]

STATES = {
    "ALABAMA": "AL", "ALASKA": "AK", "ARIZONA": "AZ", "ARKANSAS": "AR", "CALIFORNIA": "CA", "COLORADO": "CO",
    "CONNECTICUT": "CT", "DELAWARE": "DE", "DISTRICT OF COLUMBIA": "DC", "FLORIDA": "FL", "GEORGIA": "GA",
    "HAWAII": "HI", "IDAHO": "ID", "ILLINOIS": "IL", "INDIANA": "IN", "IOWA": "IA", "KANSAS": "KS",
    "KENTUCKY": "KY", "LOUISIANA": "LA", "MAINE": "ME", "MARYLAND": "MD", "MASSACHUSETTS": "MA", "MICHIGAN": "MI",
    "MINNESOTA": "MN", "MISSISSIPPI": "MS", "MISSOURI": "MO", "MONTANA": "MT", "NEBRASKA": "NE", "NEVADA": "NV",
    "NEW HAMPSHIRE": "NH", "NEW JERSEY": "NJ", "NEW MEXICO": "NM", "NEW YORK": "NY", "NORTH CAROLINA": "NC",
    "NORTH DAKOTA": "ND", "OHIO": "OH", "OKLAHOMA": "OK", "OREGON": "OR", "PENNSYLVANIA": "PA",
    "RHODE ISLAND": "RI", "SOUTH CAROLINA": "SC", "SOUTH DAKOTA": "SD", "TENNESSEE": "TN", "TEXAS": "TX",
    "UTAH": "UT", "VERMONT": "VT", "VIRGINIA": "VA", "WASHINGTON": "WA", "WEST VIRGINIA": "WV",
    "WISCONSIN": "WI", "WYOMING": "WY", "PUERTO RICO": "PR", "GUAM": "GU", "VIRGIN ISLANDS": "VI",
    "U.S. VIRGIN ISLANDS": "VI", "AMERICAN SAMOA": "AS", "NORTHERN MARIANA ISLANDS": "MP",
}
STATE_CODES = set(STATES.values())
REDACTED = re.compile(r"^(REDACTED|WITHHELD|N/?A|NONE|UNKNOWN|NULL|-+|\*+)$", re.I)

WEB_TOP_N = 1500
WEB_MIN_YEAR = 2015
WEB_COLS = ["name", "city", "state", "zip5", "agencies", "awards", "phase2_awards", "total_amount", "first_award_year",
            "latest_award_year", "number_employees", "number_employees_year"]


def log(msg):
    print("[sbir_awards] " + msg, file=sys.stderr, flush=True)


def download(dest, tries=3):
    """Stream URL to dest in 1 MB chunks; return (bytes, sha256, last_modified_iso)."""
    for attempt in range(1, tries + 1):
        try:
            h = hashlib.sha256()
            n = 0
            req = urllib.request.Request(URL, headers={"User-Agent": UA})
            with urllib.request.urlopen(req, timeout=300) as r, open(dest, "wb") as f:
                lm = r.headers.get("Last-Modified")
                expected = r.headers.get("Content-Length")
                while True:
                    chunk = r.read(1 << 20)
                    if not chunk:
                        break
                    h.update(chunk)
                    f.write(chunk)
                    n += len(chunk)
            if expected and int(expected) != n:
                raise IOError("short read %d of %s bytes" % (n, expected))
            asof = email.utils.parsedate_to_datetime(lm).date().isoformat() if lm else None
            return n, h.hexdigest(), asof
        except Exception as e:  # noqa: BLE001 - retry any network error
            log("download attempt %d failed: %s" % (attempt, e))
            if os.path.exists(dest):
                os.remove(dest)
            if attempt == tries:
                raise
            time.sleep(10 * attempt)


def s(v):
    if v is None:
        return None
    v = v.strip()
    return v or None


def to_int(v):
    v = s(v)
    if v is None:
        return None
    try:
        return int(float(v.replace(",", "")))
    except ValueError:
        return None


def to_amount(v):
    v = s(v)
    if v is None:
        return None
    try:
        x = float(v.replace(",", "").replace("$", ""))
    except ValueError:
        return None
    return int(x) if x.is_integer() else round(x, 2)


def iso_date(v):
    v = s(v)
    if v is None:
        return None
    m = re.match(r"^(\d{4})-(\d{2})-(\d{2})", v)
    if m:
        return "%s-%s-%s" % m.groups()
    m = re.match(r"^(\d{1,2})/(\d{1,2})/(\d{4})", v)
    if m:
        return "%s-%02d-%02d" % (m.group(3), int(m.group(1)), int(m.group(2)))
    return None


def zip5(v):
    v = s(v)
    if v is None:
        return None
    head = v.split("-")[0]
    d = re.sub(r"[^0-9]", "", head)
    if not d:
        return None
    if len(d) <= 5:
        return d.zfill(5) if len(d) >= 3 else None
    if len(d) == 9:
        return d[:5]
    if len(d) == 8:  # nine-digit ZIP stored as a number lost its leading zero
        return d.zfill(9)[:5]
    return None


def state2(v):
    v = s(v)
    if v is None:
        return None
    u = re.sub(r"\s+", " ", v.upper().strip(" ."))
    if u in STATE_CODES:
        return u
    return STATES.get(u)


def agency_short(agency):
    if not agency:
        return None
    return AGENCY_SHORT.get(agency) or OTHER_SHORT.get(agency)


def load_keys():
    with gzip.open(KEYS, "rt") as f:
        d = json.load(f)
    return {k: set(d[k]) for k in ("uei", "dot", "cage", "name_zip5", "name_state")}, d.get("built")


def entity_match(keys, uei, name_key, z5, st):
    if uei and uei in keys["uei"]:
        return "uei"
    if name_key and z5 and (name_key + "|" + z5) in keys["name_zip5"]:
        return "name_zip5"
    if name_key and st and (name_key + "|" + st) in keys["name_state"]:
        return "name_state"
    return None


def phase_rank(phase):
    p = (phase or "").upper()
    if "PHASE III" in p:
        return 3
    if "PHASE II" in p:
        return 2
    if "PHASE I" in p:
        return 1
    return 0


def parse(path, keys, given, surnames):
    counts = collections.Counter()
    agencies_all = collections.Counter()
    person_reasons = collections.Counter()
    match_counts = collections.Counter()
    kept = []
    unknown_states = collections.Counter()
    with open(path, "r", encoding="utf-8-sig", newline="") as f:
        rdr = csv.DictReader(f)
        header = rdr.fieldnames
        for row in rdr:
            counts["rows_source"] += 1
            agency = s(row.get("Agency"))
            agencies_all[agency] += 1
            ash = agency_short(agency)
            name = s(row.get("Company"))
            uei = s(row.get("UEI"))
            uei = uei.upper() if uei and re.fullmatch(r"[A-Za-z0-9]{12}", uei) else None
            z5 = zip5(row.get("Zip"))
            st = state2(row.get("State"))
            if s(row.get("State")) and not st:
                unknown_states[s(row.get("State"))] += 1
            name_key = resolve.nm(name) if name else None
            m = entity_match(keys, uei, name_key, z5, st)
            in_agency = ash in KEEP_AGENCIES
            if not (in_agency or m):
                continue
            counts["rows_filter_pass"] += 1
            if not name or REDACTED.match(name) or not name_key:
                counts["dropped_blank_or_redacted_name"] += 1
                continue
            basis = person_screen.person_name_basis(name, given, surnames)
            if basis:
                person_reasons[basis] += 1
                continue
            if m:
                match_counts[m] += 1
            else:
                match_counts["none"] += 1
            counts["kept_by_agency" if in_agency else "kept_by_entity_match_only"] += 1
            duns = s(row.get("Duns"))
            duns = re.sub(r"[^0-9]", "", duns) if duns else None
            duns = duns.zfill(9) if duns and 7 <= len(duns) <= 9 else None
            site = s(row.get("Company Website"))
            if site and ("@" in site or "." not in site):  # an email address or junk typed into the website field
                counts["website_values_dropped"] += 1
                site = None
            kept.append({
                "name": name,
                "name_key": name_key,
                "uei": uei,
                "duns": duns,
                "street": s(row.get("Address1")),
                "street2": s(row.get("Address2")),
                "city": s(row.get("City")),
                "state": st,
                "zip5": z5,
                "country": "US" if st else None,
                "website": site,
                "agency": agency,
                "agency_short": ash,
                "branch": s(row.get("Branch")),
                "program": s(row.get("Program")),
                "phase": s(row.get("Phase")),
                "award_title": s(row.get("Award Title")),
                "topic_code": s(row.get("Topic Code")),
                "contract": s(row.get("Contract")),
                "agency_tracking_number": s(row.get("Agency Tracking Number")),
                "solicitation_number": s(row.get("Solicitation Number")),
                "solicitation_year": to_int(row.get("Solicitation Year")),
                "proposal_award_date": iso_date(row.get("Proposal Award Date")),
                "contract_end_date": iso_date(row.get("Contract End Date")),
                "award_year": to_int(row.get("Award Year")),
                "award_amount": to_amount(row.get("Award Amount")),
                "number_employees": to_int(row.get("Number Employees")),
                "match": m,
            })
    counts["person_rows_dropped"] = sum(person_reasons.values())
    counts["rows_kept"] = len(kept)
    return header, kept, counts, agencies_all, person_reasons, match_counts, unknown_states


def firm_key(a):
    if a["uei"]:
        return "uei:" + a["uei"]
    return "nz:%s|%s" % (a["name_key"], a["zip5"] or "")


def rollup(kept):
    groups = collections.OrderedDict()
    for a in kept:
        groups.setdefault(firm_key(a), []).append(a)
    firms = []
    for k, rows in groups.items():
        rows.sort(key=lambda r: (r["award_year"] or 0, r["proposal_award_date"] or ""))
        last = rows[-1]
        emp = [r for r in rows if r["number_employees"] is not None]
        emp_last = emp[-1] if emp else None
        matches = [r["match"] for r in rows if r["match"]]
        order = ["uei", "dot", "cage", "name_zip5", "name_state"]
        firm_match = sorted(set(matches), key=order.index)[0] if matches else None
        years = [r["award_year"] for r in rows if r["award_year"]]
        firms.append({
            "firm_key": k,
            "name": last["name"],
            "name_key": last["name_key"],
            "uei": last["uei"],
            "duns": next((r["duns"] for r in reversed(rows) if r["duns"]), None),
            "street": last["street"],
            "city": last["city"],
            "state": last["state"],
            "zip5": last["zip5"],
            "country": last["country"],
            "website": next((r["website"] for r in reversed(rows) if r["website"]), None),
            "awards": len(rows),
            "phase2_awards": sum(1 for r in rows if phase_rank(r["phase"]) >= 2),
            "total_amount": round(sum(r["award_amount"] or 0 for r in rows), 2),
            "sector_agency_amount": round(sum(r["award_amount"] or 0 for r in rows
                                              if r["agency_short"] in KEEP_AGENCIES), 2),
            "agencies": sorted(set(r["agency_short"] or r["agency"] or "?" for r in rows)),
            "programs": sorted(set(r["program"] for r in rows if r["program"])),
            "first_award_year": min(years) if years else None,
            "latest_award_year": max(years) if years else None,
            "number_employees": emp_last["number_employees"] if emp_last else None,
            "number_employees_year": emp_last["award_year"] if emp_last else None,
            "match": firm_match,
        })
    return firms


def write_jsonl(path, rows):
    tmp = path + ".tmp"
    with gzip.open(tmp, "wt", encoding="utf-8") as g:
        for r in rows:
            g.write(json.dumps(r, separators=(",", ":"), ensure_ascii=False) + "\n")
    os.replace(tmp, path)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--retrieved", default=dt.date.today().isoformat())
    ap.add_argument("--keep-raw", action="store_true")
    args = ap.parse_args()
    os.makedirs(RAW, exist_ok=True)
    os.makedirs(STAGE, exist_ok=True)

    keys, keys_built = load_keys()
    given, surnames = person_screen.load_given_names(FAA_AIRCRAFT)
    log("entity keys: %s; given names %d, surnames %d" % ({k: len(v) for k, v in keys.items()}, len(given), len(surnames)))

    raw_path = os.path.join(RAW, RAW_FILE)
    log("downloading " + URL)
    nbytes, sha, asof = download(raw_path)
    log("downloaded %d bytes, sha256 %s, last-modified %s" % (nbytes, sha, asof))
    header, kept, counts, agencies_all, person_reasons, match_counts, unknown_states = parse(raw_path, keys, given,
                                                                                               surnames)
    if not args.keep_raw:
        os.remove(raw_path)
        log("raw file deleted")
    log("counts %s" % dict(counts))
    log("person reasons %s; match %s; unknown states %s" % (dict(person_reasons), dict(match_counts),
                                                            unknown_states.most_common(10)))

    firms = rollup(kept)
    firm_match = collections.Counter(f["match"] or "none" for f in firms)
    write_jsonl(os.path.join(STAGE, "awards.jsonl.gz"), kept)
    write_jsonl(os.path.join(STAGE, "firms.jsonl.gz"), firms)
    log("staged %d awards, %d firms; firm match %s" % (len(kept), len(firms), dict(firm_match)))

    # Web file: firms with an award in the five agencies, latest award year >= WEB_MIN_YEAR, top N by amount in
    # those agencies (ties: newer latest award first, then name). No identifiers (UEI, DUNS, contract numbers).
    cand = [f for f in firms if f["sector_agency_amount"] > 0 and (f["latest_award_year"] or 0) >= WEB_MIN_YEAR]
    cand.sort(key=lambda f: (-f["sector_agency_amount"], -(f["latest_award_year"] or 0), f["name"]))
    top = cand[:WEB_TOP_N]
    web_rows = []
    for f in top:
        r = dict(f)
        r["agencies"] = "/".join(a for a in f["agencies"] if a in KEEP_AGENCIES)
        r["total_amount"] = f["sector_agency_amount"]
        r["awards"] = None
        web_rows.append(r)
    # awards / phase2 counted within the five agencies only, to match the amount column
    by_key = collections.defaultdict(lambda: [0, 0])
    for a in kept:
        if a["agency_short"] in KEEP_AGENCIES:
            c = by_key[firm_key(a)]
            c[0] += 1
            c[1] += 1 if phase_rank(a["phase"]) >= 2 else 0
    for f, r in zip(top, web_rows):
        r["awards"], r["phase2_awards"] = by_key[f["firm_key"]]
    web = {
        "dataset": DATASET,
        "title": "SBIR/STTR awards to small firms: DOD, NASA, DOT, DHS and DOE",
        "source_url": URL,
        "retrieved": args.retrieved,
        "source_as_of": asof,
        "note": ("One row per firm (UEI, else name + ZIP5). Firms whose latest SBIR/STTR award year is %d or later, the "
                 "%d largest by total award amount from DOD, NASA, DOT, DHS and DOE (ties: newer latest award, then "
                 "name). awards, phase2_awards and total_amount (USD, as awarded) count those five agencies only. "
                 "number_employees is the headcount the firm reported on its latest award that gives one "
                 "(number_employees_year); it is as of the award application and can be stale. Names that read as a "
                 "person's name are not included. source_as_of is the file's Last-Modified date."
                 % (WEB_MIN_YEAR, WEB_TOP_N)),
        "cols": WEB_COLS,
        "rows": [[r[c] for c in WEB_COLS] for r in web_rows],
    }
    with open(WEB_PATH, "w") as f:
        json.dump(web, f, separators=(",", ":"), ensure_ascii=False)
    log("web rows %d, %d bytes" % (len(web_rows), os.path.getsize(WEB_PATH)))

    by_agency_kept = collections.Counter(a["agency_short"] or a["agency"] for a in kept)
    prov = {
        "dataset": DATASET,
        "title": "SBIR/STTR award data (no-abstract file): DOD, NASA, DOT, DHS, DOE and firms already in the layer",
        "publisher": "U.S. Small Business Administration, SBIR/STTR program (sbir.gov)",
        "source_url": URL,
        "sources": [{"url": URL, "file": RAW_FILE, "retrieved": args.retrieved, "bytes": nbytes, "sha256": sha,
                     "source_as_of": asof, "source_as_of_note": "HTTP Last-Modified date of the file",
                     "rows_source": counts["rows_source"], "rows_kept": counts["rows_kept"]}],
        "licence": ("U.S. federal government data published by SBA on sbir.gov (data resources: " + LANDING + "); no "
                    "licence restriction or terms of use limiting reuse were found; no key or login."),
        "refresh": "Roughly monthly (file Last-Modified %s). Re-run the script to re-pull the whole file." % asof,
        "filters": ("All %d rows of the CSV were read. A row was kept when Agency is Department of Defense, National "
                    "Aeronautics and Space Administration, Department of Transportation, Department of Homeland "
                    "Security or Department of Energy, or when the firm matches an entity key of the layer (UEI; else "
                    "resolve.nm(name)|zip5; else resolve.nm(name)|state; entity keys built %s). SBIR has no NAICS "
                    "field, so the sector NAICS rule cannot be applied. Then rows with a blank or redacted firm name "
                    "(%d) and rows whose firm name reads as a person's name (%d, see person_rule) were dropped. "
                    "Columns never copied: %s."
                    % (counts["rows_source"], keys_built, counts["dropped_blank_or_redacted_name"],
                       counts["person_rows_dropped"], ", ".join(DROPPED_COLUMNS))),
        "person_rule": ("The source has no individual / sole-proprietor flag (SBIR awardees must be small business "
                        "concerns). A row is treated as a person and not staged when the Company name fails the shared "
                        "screen sam_fpds_entities.person_name_basis (letters only, 2 to 4 words, no business word, and "
                        "a middle initial or common given names / surnames counted from the FAA registry's individual "
                        "registrants), as in 'FIRST M LAST'. Only counts are kept, never names."),
        "person_rows_dropped": counts["person_rows_dropped"],
        "person_rows_dropped_by_reason": dict(person_reasons),
        "counts": {
            "rows_source": counts["rows_source"],
            "rows_pass_agency_or_entity_filter": counts["rows_filter_pass"],
            "rows_dropped_blank_or_redacted_name": counts["dropped_blank_or_redacted_name"],
            "rows_dropped_person_name": counts["person_rows_dropped"],
            "rows_kept": counts["rows_kept"],
            "rows_kept_by_agency": counts["kept_by_agency"],
            "rows_kept_by_entity_match_only": counts["kept_by_entity_match_only"],
            "website_values_dropped_email_or_junk": counts["website_values_dropped"],
            "rows_source_by_agency": dict(agencies_all.most_common()),
            "rows_kept_by_agency_short": dict(by_agency_kept.most_common()),
            "kept_award_rows_matching_entity_key": dict(match_counts),
            "firms": len(firms),
            "firms_matching_entity_key": dict(firm_match),
            "web_rows": len(web_rows),
        },
        "tables": {
            "awards": {
                "rows_source": counts["rows_source"], "rows_kept": len(kept),
                "fields": {
                    "name": "Company (firm name as published)",
                    "name_key": "resolve.nm(name): normalised matching name (derived)",
                    "uei": "UEI (SAM Unique Entity ID, 12 characters; null when blank or malformed)",
                    "duns": "Duns (9 digits, zero-padded from 7-8 digits; null when blank or shorter); older awards",
                    "street": "Address1", "street2": "Address2", "city": "City",
                    "state": "State, converted from the full state name to the 2-letter code (null if unknown)",
                    "zip5": "Zip, first five digits", "country": "US when the state is a US state or territory",
                    "website": "Company Website (as published; null when the value holds an email address or no dot)",
                    "agency": "Agency (full name as published)",
                    "agency_short": "derived short code: DOD, NASA, DOT, DHS, DOE, NSF, HHS, USDA, DOC, EPA, ED, NRC, DOI",
                    "branch": "Branch (sub-agency, e.g. Navy, Air Force, DARPA, MDA)",
                    "program": "Program: SBIR or STTR", "phase": "Phase as published (Phase I, Phase II, ...)",
                    "award_title": "Award Title (project title)", "topic_code": "Topic Code",
                    "contract": "Contract (award / contract number; local only, never in the web file)",
                    "agency_tracking_number": "Agency Tracking Number (local only)",
                    "solicitation_number": "Solicitation Number", "solicitation_year": "Solicitation Year (int)",
                    "proposal_award_date": "Proposal Award Date (ISO date)",
                    "contract_end_date": "Contract End Date (ISO date)",
                    "award_year": "Award Year (int); the year the award figures refer to",
                    "award_amount": "Award Amount, USD as awarded",
                    "number_employees": "Number Employees reported by the firm on this award (as of the award)",
                    "match": "first layer entity key this row matches: uei, name_zip5, name_state, or null",
                },
            },
            "firms": {
                "rows_source": len(kept), "rows_kept": len(firms),
                "fields": {
                    "firm_key": "grouping key: 'uei:<UEI>' when the award has a UEI, else 'nz:<name_key>|<zip5>'",
                    "name": "name on the firm's latest award", "name_key": "resolve.nm(name)",
                    "uei": "UEI", "duns": "latest DUNS given on any of its awards",
                    "street": "address on the latest award", "city": "city on the latest award",
                    "state": "2-letter state on the latest award", "zip5": "ZIP5 on the latest award",
                    "country": "US when the state is known", "website": "latest Company Website given",
                    "awards": "number of kept awards", "phase2_awards": "kept awards in Phase II or later",
                    "total_amount": "sum of award_amount over kept awards (USD)",
                    "sector_agency_amount": "sum of award_amount over awards from DOD, NASA, DOT, DHS, DOE (USD)",
                    "agencies": "agency short codes of its kept awards", "programs": "SBIR and/or STTR",
                    "first_award_year": "earliest award_year", "latest_award_year": "latest award_year",
                    "number_employees": "Number Employees on the latest award that reports one",
                    "number_employees_year": "award_year of that award (the year the headcount refers to)",
                    "match": "best layer entity key any of its awards matches (uei, name_zip5, name_state) or null",
                },
            },
        },
        "keys": ["uei", "duns", "name", "name_key", "street", "city", "state", "zip5", "website"],
        "gaps": [
            "No NAICS in the source, so awards cannot be filtered to the sector NAICS list; the agency rule is used.",
            "Number Employees is self-reported at award time and can be years old; firms with only old awards "
            "carry an old headcount (see number_employees_year).",
            "Older awards often have no UEI (UEI replaced DUNS in 2022); those firms roll up on name + ZIP5, so a firm "
            "that moved or renamed can appear as more than one row.",
            "Ownership-demographic flags (HUBZone, socially and economically disadvantaged, woman-owned) and all "
            "contact, principal-investigator and research-institution person columns are deliberately not kept.",
            "Award abstracts are only in the larger award_data.csv (with abstracts, no UEI); not used.",
        ],
        "script": "data/public/fetch/sbir_awards.py",
    }
    with open(PROV_PATH, "w") as f:
        json.dump(prov, f, indent=1, ensure_ascii=False)
        f.write("\n")
    log("provenance written")
    if header:
        log("header columns: %d" % len(header))


if __name__ == "__main__":
    main()
