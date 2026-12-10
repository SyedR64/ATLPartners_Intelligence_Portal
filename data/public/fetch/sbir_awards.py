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
    resolve.nm(name)|state). Rows are then dropped when the firm name is blank or redacted. A firm name that reads
    as a person's name under the shared screen (sam_fpds_entities.person_name_basis) is kept as published and
    flagged: every award and firm row carries individual (0/1) and individual_basis (owner decision 2026-12-09).
    SBIR has no NAICS field, so the sector NAICS filter does not apply here.

Columns never read into the stage files
    Contact Name/Title/Phone/Email, PI Name/Title/Phone/Email, RI Name, RI POC Name/Phone (named staff of the firm
    or research institution, not the awardee record) and the ownership-demographic flags (HUBZone Owned, Socially
    and Economically Disadvantaged, Woman Owned), for every row alike.

Outputs
    stage  <cache>/stage/sbir_awards/awards.jsonl.gz   one row per kept award
    stage  <cache>/stage/sbir_awards/firms.jsonl.gz    rollup per UEI, else per name_key + zip5
    web    data/public/web/sbir_awards.json            firms (no identifiers) with individual, rule in its note
    prov   data/public/provenance/sbir_awards.json
    The raw CSV is streamed gzip-compressed to <cache>/raw/sbir_awards/award_data_no_abstract.csv.gz (sha256 and
    byte count are of the file as published, recorded with the HTTP headers in a .meta.json sidecar), parsed, and
    deleted unless --keep-raw. --from-raw parses a kept copy instead of downloading.

Usage
    python3 data/public/fetch/sbir_awards.py [--retrieved YYYY-MM-DD] [--keep-raw | --from-raw]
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
UA = "public-data-fetch/1.0"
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
            "latest_award_year", "number_employees", "number_employees_year", "individual"]


def log(msg):
    print("[sbir_awards] " + msg, file=sys.stderr, flush=True)


def download(dest, tries=3):
    """Stream URL in 1 MB chunks into dest (gzip-compressed when dest ends in .gz); write a dest.meta.json sidecar.
    Return (bytes, sha256, last_modified_iso), both counted on the uncompressed bytes as published."""
    for attempt in range(1, tries + 1):
        try:
            h = hashlib.sha256()
            n = 0
            req = urllib.request.Request(URL, headers={"User-Agent": UA})
            opener = (lambda p: gzip.open(p, "wb", compresslevel=6)) if dest.endswith(".gz") else (lambda p: open(p, "wb"))
            with urllib.request.urlopen(req, timeout=300) as r, opener(dest + ".part") as f:
                lm = r.headers.get("Last-Modified")
                expected = r.headers.get("Content-Length")
                headers = {k.lower(): v for k, v in r.headers.items()}
                while True:
                    chunk = r.read(1 << 20)
                    if not chunk:
                        break
                    h.update(chunk)
                    f.write(chunk)
                    n += len(chunk)
            if expected and int(expected) != n:
                raise IOError("short read %d of %s bytes" % (n, expected))
            os.replace(dest + ".part", dest)
            asof = email.utils.parsedate_to_datetime(lm).date().isoformat() if lm else None
            with open(dest + ".meta.json", "w") as f:
                json.dump({"url": URL, "file": RAW_FILE, "bytes": n, "sha256": h.hexdigest(), "source_as_of": asof,
                           "headers": headers, "stored_bytes": os.path.getsize(dest)}, f, indent=1)
            return n, h.hexdigest(), asof
        except Exception as e:  # noqa: BLE001 - retry any network error
            log("download attempt %d failed: %s" % (attempt, e))
            for x in (dest + ".part", dest):
                if os.path.exists(x):
                    os.remove(x)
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
    opener = gzip.open if path.endswith(".gz") else open
    with opener(path, "rt", encoding="utf-8-sig", newline="") as f:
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
                "individual": 1 if basis else 0,
                "individual_basis": basis,
            })
    counts["person_rows_dropped"] = 0
    counts["individual_rows"] = sum(person_reasons.values())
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
            # the firm row shows the name on the latest award, so its flag is that award's flag
            "individual": last["individual"],
            "individual_basis": last["individual_basis"],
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
    ap.add_argument("--keep-raw", action="store_true", help="keep the gzip-compressed raw CSV after parsing")
    ap.add_argument("--from-raw", action="store_true", help="parse the raw CSV kept by an earlier --keep-raw run")
    args = ap.parse_args()
    os.makedirs(RAW, exist_ok=True)
    os.makedirs(STAGE, exist_ok=True)

    keys, keys_built = load_keys()
    given, surnames = person_screen.load_given_names(FAA_AIRCRAFT)
    log("entity keys: %s; given names %d, surnames %d" % ({k: len(v) for k, v in keys.items()}, len(given), len(surnames)))

    raw_path = os.path.join(RAW, RAW_FILE + ".gz")
    if args.from_raw:
        rm = json.load(open(raw_path + ".meta.json"))
        nbytes, sha, asof = rm["bytes"], rm["sha256"], rm["source_as_of"]
        h = hashlib.sha256()
        with gzip.open(raw_path, "rb") as f:
            for b in iter(lambda: f.read(1 << 20), b""):
                h.update(b)
        if h.hexdigest() != sha:
            raise SystemExit("--from-raw: %s does not match its sidecar sha256" % raw_path)
        log("reading kept raw %s (%d bytes as published, last-modified %s)" % (raw_path, nbytes, asof))
    else:
        log("downloading " + URL)
        nbytes, sha, asof = download(raw_path)
        log("downloaded %d bytes (%d stored gzip), sha256 %s, last-modified %s"
            % (nbytes, os.path.getsize(raw_path), sha, asof))
    header, kept, counts, agencies_all, person_reasons, match_counts, unknown_states = parse(raw_path, keys, given,
                                                                                               surnames)
    if not (args.keep_raw or args.from_raw):
        os.remove(raw_path)
        os.remove(raw_path + ".meta.json")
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
                 "(number_employees_year); it is as of the award application and can be stale. Firms are listed as "
                 "published; individual is 1 when the firm name reads as a person's name (a sole proprietor or "
                 "individual awardee), else 0. source_as_of is the file's Last-Modified date."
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
                    "(%d) were dropped. Rows whose firm name reads as a person's name are kept and flagged "
                    "individual=1 (%d, see person_rule). Columns never copied, for any row: %s."
                    % (counts["rows_source"], keys_built, counts["dropped_blank_or_redacted_name"],
                       counts["individual_rows"], ", ".join(DROPPED_COLUMNS))),
        "person_rule": ("Rows are kept as published and flagged, never dropped or blanked (owner decision "
                        "2026-12-09). The source has no individual / sole-proprietor flag (SBIR awardees must be small "
                        "business concerns), so individual = 1 when the Company name reads as a person's name under the "
                        "shared screen sam_fpds_entities.person_name_basis (letters only, 2 to 4 words, no business "
                        "word, and a middle initial or common given names / surnames counted from the FAA registry's "
                        "individual registrants), as in 'FIRST M LAST'; individual_basis gives the reason. A firm row "
                        "carries the flag of its latest award (whose name it shows)."),
        "person_rows_dropped": 0,
        "individual_rows": {"awards": sum(a["individual"] for a in kept), "firms": sum(f["individual"] for f in firms),
                            "web": sum(r["individual"] for r in web_rows)},
        "individual_basis_counts": dict(person_reasons),
        "counts": {
            "rows_source": counts["rows_source"],
            "rows_pass_agency_or_entity_filter": counts["rows_filter_pass"],
            "rows_dropped_blank_or_redacted_name": counts["dropped_blank_or_redacted_name"],
            "rows_dropped_person_name": 0,
            "rows_individual": counts["individual_rows"],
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
                    "individual": "1 when the Company name reads as a person's name (see person_rule), else 0; the row "
                                  "is kept as published either way",
                    "individual_basis": "initial, given_name or given_first (sam_fpds_entities.person_name_basis); "
                                        "null when individual is 0",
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
                    "individual": "individual flag of the firm's latest award (the award whose name the row shows)",
                    "individual_basis": "individual_basis of that award",
                },
            },
        },
        "keys": ["uei", "duns", "name", "name_key", "street", "city", "state", "zip5", "website"],
        "gaps": [
            "Includes sole proprietors and individual registrants as published: awards to a firm whose name reads as a "
            "person's name are staged with that name, address and website, and the firm is listed in the web file, "
            "flagged individual=1 (owner decision 2026-12-09). The source has no business-type field, so the flag rests "
            "on the name screen alone: an individual trading under a name the screen does not read as a person stays "
            "individual=0. Filter individual=0 for organisations only.",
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
