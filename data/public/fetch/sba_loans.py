#!/usr/bin/env python3
"""sba_loans: SBA 7(a) and 504 loan approvals (FOIA) for aerospace, MRO and logistics NAICS codes.

Source
    U.S. Small Business Administration, dataset "7(a) & 504 FOIA", https://data.sba.gov/dataset/7a-504-foia
    Six plain CSV files (four 7(a) files by decade, two 504 files by period) plus a data dictionary xlsx.
    File names carry an as-of stamp (e.g. FOIA_7a_FY2020_Present_asof_260930.csv = data as of 2026-09-30)
    and change every quarter, so this script scrapes the dataset page for the current links and aborts
    if fewer than six FOIA CSVs are listed. Licence: U.S. Government Works. No key or login.

Filters
    Every row of every file is read. A row is kept when its 6-digit NaicsCode is in NAICS_KEEP:
    336411-336419 (aircraft, engines, parts, other aircraft parts, guided missiles/space vehicles),
    481111, 481112, 481211, 481212, 481219 (scheduled and nonscheduled air transport),
    484110, 484121, 484122, 484210, 484220, 484230 (truck transportation),
    488111, 488119, 488190 (airport operations, other air transport support), 488510 (freight arrangement),
    493110, 493120, 493130, 493190 (warehousing and storage),
    811310 (commercial and industrial machinery repair), 811219 (other electronic and precision equipment repair).
    Any approval year. Rows with a blank NAICS cannot be classified and are dropped.

Outputs
    stage  <stage-dir>/loans.jsonl.gz      one JSON object per kept loan (no de-duplication: the source has no loan id),
                                           plus derived fields: borrower_id, is_person_name, individual (0/1) and
                                           individual_basis
    stage  <stage-dir>/borrowers.jsonl.gz  rollup per borrower: normalised name + normalised street + ZIP5 (suffix,
                                           direction and unit spellings unified; see grouping_rule in provenance)
    stage  <stage-dir>/fetch_meta.json     source files, hashes and row counts (lets --from-stage rebuild)
    stage  <stage-dir>/name_tokens.json    word counts (given names, surnames, business words) from SBA INDIVIDUAL
                                           borrower names in all FOIA rows; words only, no names
    web    data/public/web/sba_loans.json  approval FY >= 2015, NAICS 488190/811310/336413/488510/484xxx,
                                           individuals included and flagged (individual column),
                                           the 1,000 largest by gross_approval (ties: newer approval first),
                                           listed newest approval first
    prov   data/public/provenance/sba_loans.json (person_rule, published_db_rule and grouping_rule state the rules)
    Raw CSVs are streamed to <raw-dir>, hashed, parsed, and deleted one at a time unless --keep-raw (the sample/
    folder is kept).

Individuals
    Rows are kept as published (name, street, business type) and flagged, never dropped or blanked here:
    individual is 1 (and is_person_name true) when the business type is INDIVIDUAL or the borrower name reads as a
    person's (person_rule); individual_basis says which. Lists can be narrowed to organisations with individual = 0.

Usage
    python3 data/public/fetch/sba_loans.py [--raw-dir DIR] [--stage-dir DIR] [--retrieved YYYY-MM-DD] [--keep-raw]
    python3 data/public/fetch/sba_loans.py --from-stage   # rebuild borrowers, flags, web and provenance only
"""
import argparse
import csv
import datetime as dt
import gzip
import hashlib
import io
import json
import os
import re
import sys
import time
import urllib.request

DATASET = "sba_loans"
PAGE_URL = "https://data.sba.gov/dataset/7a-504-foia"
UA = "public-data-fetch/1.0"
HOME = os.path.expanduser("~")
REPO = os.path.abspath(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", ".."))
DEFAULT_RAW = os.path.join(HOME, "ATL", "public-data-cache", "raw", DATASET)
DEFAULT_STAGE = os.path.join(HOME, "ATL", "public-data-cache", "stage", DATASET)
WEB_PATH = os.path.join(REPO, "data", "public", "web", DATASET + ".json")
PROV_PATH = os.path.join(REPO, "data", "public", "provenance", DATASET + ".json")

NAICS_KEEP = sorted([
    "336411", "336412", "336413", "336414", "336415", "336419",
    "481111", "481112", "481211", "481212", "481219",
    "484110", "484121", "484122", "484210", "484220", "484230",
    "488111", "488119", "488190", "488510",
    "493110", "493120", "493130", "493190",
    "811219", "811310",
])
NAICS_SET = set(NAICS_KEEP)
WEB_NAICS_EXACT = {"488190", "811310", "336413", "488510"}
WEB_MIN_FY = 2015
WEB_TOP_N = 1000
WEB_COLS = ["program", "name", "city", "state", "zip5", "naics", "approval_date", "gross_approval",
            "sba_guaranteed", "jobs_supported", "loan_status", "chargeoff_amount", "franchise",
            "business_type", "lender_name", "individual"]


def log(msg):
    print("[sba_loans] " + msg, file=sys.stderr, flush=True)


def http_get(url, timeout=120):
    req = urllib.request.Request(url, headers={"User-Agent": UA})
    return urllib.request.urlopen(req, timeout=timeout)


def discover():
    """Scrape the dataset page for the current FOIA CSV links and the data dictionary."""
    html = http_get(PAGE_URL).read().decode("utf-8", "replace")
    hrefs = sorted(set(re.findall(r'href="([^"]+)"', html)))
    csvs = [h for h in hrefs if re.search(r"/FOIA_(7a|504)_[^/]*\.csv$", h)]
    dicts = [h for h in hrefs if h.lower().endswith(".xlsx") and "dictionary" in h.lower()]
    if len(csvs) < 6:
        raise SystemExit("Expected 6 FOIA CSV links on %s, found %d: %s" % (PAGE_URL, len(csvs), csvs))
    return csvs, (dicts[0] if dicts else None)


def asof_from_name(fname):
    m = re.search(r"asof_(\d{2})(\d{2})(\d{2})", fname)
    return "20%s-%s-%s" % m.groups() if m else None


def download(url, dest, tries=3):
    """Stream url to dest, return (bytes, sha256)."""
    for attempt in range(1, tries + 1):
        try:
            h = hashlib.sha256()
            n = 0
            with http_get(url, timeout=300) as r, open(dest, "wb") as f:
                while True:
                    chunk = r.read(1 << 20)
                    if not chunk:
                        break
                    h.update(chunk)
                    f.write(chunk)
                    n += len(chunk)
                expected = r.headers.get("Content-Length")
            if expected and int(expected) != n:
                raise IOError("short read %d of %s bytes" % (n, expected))
            return n, h.hexdigest()
        except Exception as e:  # noqa: BLE001 - retry any network error
            log("download attempt %d failed for %s: %s" % (attempt, url, e))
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


def num(v):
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
    if re.match(r"^\d{4}-\d{2}-\d{2}", v):
        return v[:10]
    m = re.match(r"^(\d{1,2})/(\d{1,2})/(\d{4})", v)
    if m:
        return "%s-%02d-%02d" % (m.group(3), int(m.group(1)), int(m.group(2)))
    return v


def zip5(v):
    v = s(v)
    if v is None:
        return None
    d = re.sub(r"[^0-9]", "", v)
    if not d:
        return None
    return d[:5].zfill(5) if len(d) <= 5 else d[:5]


def status(v):
    v = s(v)
    if v is None:
        return None
    v = v.upper()
    return "PIF" if v.replace(" ", "") == "PIF" else v


def normalise(row, source_file):
    program = (s(row.get("Program")) or "").upper()
    is504 = program == "504"
    fy = s(row.get("ApprovalFY"))
    return {
        "program": "504" if is504 else ("7a" if program == "7A" else program.lower() or None),
        "name": s(row.get("BorrName")),
        "street": s(row.get("BorrStreet")),
        "city": s(row.get("BorrCity")),
        "state": s(row.get("BorrState")),
        "zip5": zip5(row.get("BorrZip")),
        "naics": s(row.get("NaicsCode")),
        "naics_desc": s(row.get("NaicsDescription")),
        "approval_date": iso_date(row.get("ApprovalDate")),
        "approval_fy": int(fy) if fy and fy.isdigit() else None,
        "gross_approval": num(row.get("GrossApproval")),
        "sba_guaranteed": None if is504 else num(row.get("SBAGuaranteedApproval")),
        "third_party_dollars": num(row.get("ThirdPartyDollars")) if is504 else None,
        "jobs_supported": num(row.get("JobsSupported")),
        "loan_status": status(row.get("LoanStatus")),
        "chargeoff_amount": num(row.get("GrossChargeOffAmount")),
        "chargeoff_date": iso_date(row.get("ChargeOffDate")),
        "paid_in_full_date": iso_date(row.get("PaidInFullDate")),
        "first_disbursement_date": iso_date(row.get("FirstDisbursementDate")),
        "franchise": s(row.get("FranchiseName")),
        "franchise_code": s(row.get("FranchiseCode")),
        "business_type": s(row.get("BusinessType")),
        "business_age": s(row.get("BusinessAge")),
        "lender_name": s(row.get("CDC_Name")) if is504 else s(row.get("BankName")),
        "lender_city": s(row.get("CDC_City")) if is504 else s(row.get("BankCity")),
        "lender_state": s(row.get("CDC_State")) if is504 else s(row.get("BankState")),
        "third_party_lender": s(row.get("ThirdPartyLender_Name")) if is504 else None,
        "lender_location_id": s(row.get("LocationID")),
        "term_months": num(row.get("TermInMonths")),
        "processing_method": s(row.get("ProcessingMethod")),
        "project_county": s(row.get("ProjectCounty")),
        "project_state": s(row.get("ProjectState")),
        "congressional_district": s(row.get("CongressionalDistrict")),
        "sba_district_office": s(row.get("SBADistrictOffice")),
        "source_as_of": iso_date(row.get("AsOfDate")),
        "source_file": source_file,
    }


def norm_key(v):
    return re.sub(r"[^A-Z0-9]+", " ", (v or "").upper()).strip()


# ---------------------------------------------------------------------------------------- borrower grouping
LEGAL_FORMS = {"INC", "CORP", "CO", "LLC", "LTD", "LP", "LLP", "LLLP", "PLLC", "PC", "PA", "LC"}
_NAME_REP = {"INCORPORATED": "INC", "CORPORATION": "CORP", "COMPANY": "CO", "LIMITED": "LTD", "AND": "AND"}
_NAME_JOIN = [(r"\bL L C\b", "LLC"), (r"\bL L P\b", "LLP"), (r"\bL P\b", "LP"), (r"\bL C\b", "LC"),
              (r"\bP L L C\b", "PLLC"), (r"\bP C\b", "PC"), (r"\bP A\b", "PA")]


def name_parts(name):
    """(core, legal_form): upper-case, '&' -> AND, punctuation dropped, legal-form spellings unified
    (INCORPORATED/INC., CORPORATION/CORP, COMPANY/CO, LIMITED/LTD, L.L.C./LLC ...), leading THE dropped.
    A truncated last word that starts a legal form (SBA cuts names at 30 characters: 'INCORPORATE', 'CORPORATI')
    counts as that form. The legal form is returned separately so that 'X' and 'X INC' can share a group while
    'X LLC' and 'X INC' do not."""
    v = (name or "").upper().replace("&", " AND ")
    v = re.sub(r"[^A-Z0-9]+", " ", v).strip()
    for pat, rep in _NAME_JOIN:
        v = re.sub(pat, rep, v)
    toks = [_NAME_REP.get(t, t) for t in v.split()]
    if len(toks) > 1 and len(toks[-1]) >= 4:
        if "INCORPORATED".startswith(toks[-1]):
            toks[-1] = "INC"
        elif "CORPORATION".startswith(toks[-1]):
            toks[-1] = "CORP"
    if toks and toks[0] == "THE":
        toks = toks[1:]
    form = []
    while len(toks) > 1 and toks[-1] in LEGAL_FORMS:
        form.insert(0, toks.pop())
    return " ".join(toks), " ".join(form)


STREET_SUFFIX = {
    "STREET": "ST", "STR": "ST", "AVENUE": "AVE", "AV": "AVE", "AVEN": "AVE", "ROAD": "RD", "DRIVE": "DR", "DRV": "DR",
    "COURT": "CT", "CRT": "CT", "LANE": "LN", "BOULEVARD": "BLVD", "BOUL": "BLVD", "BLV": "BLVD", "HIGHWAY": "HWY",
    "HIGHWY": "HWY", "HWAY": "HWY", "PARKWAY": "PKWY", "PKY": "PKWY", "PARKWY": "PKWY", "PLACE": "PL",
    "CIRCLE": "CIR", "CIRCL": "CIR", "TERRACE": "TER", "TERR": "TER", "TRAIL": "TRL", "TR": "TRL", "SQUARE": "SQ",
    "EXPRESSWAY": "EXPY", "FREEWAY": "FWY", "TURNPIKE": "TPKE", "CENTER": "CTR", "CENTRE": "CTR", "CNTR": "CTR",
    "PLAZA": "PLZ", "POINT": "PT", "CROSSING": "XING", "ROUTE": "RTE", "RT": "RTE", "STATE ROUTE": "SR",
    "MOUNT": "MT", "FORT": "FT", "SAINT": "ST", "LOOP": "LOOP", "ALLEY": "ALY", "COVE": "CV", "CREEK": "CRK",
    "HEIGHTS": "HTS", "JUNCTION": "JCT", "MEADOWS": "MDWS", "RIDGE": "RDG", "VALLEY": "VLY", "VIEW": "VW",
    "VILLAGE": "VLG", "STATION": "STA", "SPRINGS": "SPGS", "ISLAND": "IS", "GROVE": "GRV", "HARBOR": "HBR",
    "LAKE": "LK", "TRACE": "TRCE", "PIKE": "PIKE", "BRANCH": "BR", "BYPASS": "BYP", "CAUSEWAY": "CSWY",
    "EXTENSION": "EXT", "INDUSTRIAL": "IND", "INTERNATIONAL": "INTL", "AIRPORT": "ARPT",
}
STREET_DIR = {"NORTH": "N", "SOUTH": "S", "EAST": "E", "WEST": "W", "NORTHEAST": "NE", "NORTHWEST": "NW",
              "SOUTHEAST": "SE", "SOUTHWEST": "SW", "NO": "N", "SO": "S"}
STREET_ORD = {"FIRST": "1ST", "SECOND": "2ND", "THIRD": "3RD", "FOURTH": "4TH", "FIFTH": "5TH", "SIXTH": "6TH",
              "SEVENTH": "7TH", "EIGHTH": "8TH", "NINTH": "9TH", "TENTH": "10TH"}
UNIT_WORDS = {"STE", "SUITE", "SUIT", "STES", "UNIT", "UNITS", "APT", "APARTMENT", "BLDG", "BUILDING", "BLD", "FL",
              "FLR", "FLOOR", "RM", "ROOM", "SPC", "SPACE", "LOT", "DEPT", "HANGAR", "HNGR", "HANGER", "BAY", "DOCK",
              "TRLR", "PMB", "OFC", "OFFICE", "NO", "NUM", "NUMBER"}
UNIT_ALWAYS = {"STE", "SUITE", "STES", "APT", "PMB"}
KEEP_NUMBER_AFTER = {"HWY", "RTE", "SR", "PIKE", "EXPY", "FWY", "TPKE", "LOOP", "RD", "CTR"}
SUFFIX_VALUES = set(STREET_SUFFIX.values())


def street_key(street):
    """Street for grouping: upper-case, punctuation dropped, USPS suffix/direction/ordinal spellings unified
    (COURT/CT, STREET/ST, AVENUE/AVE, ROAD/RD, NORTH/N ...), P.O. BOX unified, and unit parts removed
    (SUITE/STE/UNIT/APT/BLDG/FLOOR/ROOM/HANGAR or '#' followed by a number or letter, and anything after them;
    a lone number right after a street suffix)."""
    v = (street or "").upper()
    if not v.strip():
        return ""
    v = re.sub(r"#\s*[A-Z0-9-]*", " ", v)                      # '#12', '# B-4'
    v = re.sub(r"\bP\s*\.?\s*O\s*\.?\s*BOX\b", " POBOX ", v)
    v = re.sub(r"\bPOST\s+OFFICE\s+BOX\b", " POBOX ", v)
    v = re.sub(r"[^A-Z0-9]+", " ", v).strip()
    toks, out, skip = v.split(), [], 0
    for i, t in enumerate(toks):
        if skip:
            skip -= 1
            continue
        nxt = toks[i + 1] if i + 1 < len(toks) else None
        if t in UNIT_WORDS:
            unitish = nxt is not None and re.match(r"^[0-9]|^[A-Z]$|^[A-Z][0-9]", nxt)
            if not out and unitish and t in UNIT_ALWAYS:
                skip = 1                  # leading 'SUITE 100, 5 ELM DR'
                continue
            if out and (unitish or (nxt is None and t in UNIT_ALWAYS)):
                break                     # 'STE 200', 'HANGAR 5', 'BLDG A', 'NO 7', trailing 'SUITE'
        t = STREET_ORD.get(t, t)
        t = STREET_DIR.get(t, t)
        t = STREET_SUFFIX.get(t, t)
        out.append(t)
    if (len(out) >= 3 and re.match(r"^[0-9]+[A-Z]?$", out[-1]) and out[-2] in SUFFIX_VALUES
            and out[-2] not in KEEP_NUMBER_AFTER):
        out = out[:-1]                    # '123 MAIN ST 200'
    return " ".join(out)


# ----------------------------------------------------------------------------------------- person names
# A borrower name is treated as an individual's name (is_person_name) when the SBA business type is INDIVIDUAL,
# or when the name (the part before any 'dba') has no business word and reads like 'FIRST [M] LAST',
# 'LAST, FIRST [M]' or 'FIRST [M] LAST and FIRST [M] LAST', with supporting evidence (see person_evidence).
BUSINESS_WORDS = re.compile(
    r"\b(LLC|L ?L ?C|INC|INCORPORATED|CORP|CORPORATION|CO|COMPANY|COMPANIES|LTD|LIMITED|LP|L P|LLP|LLLP|PLLC|PC|"
    r"PA|PLC|LC|L C|TRUST|TRUSTEE|BANK|GROUP|PARTNERS|PARTNERSHIP|ENTERPRISES?|SERVICES?|SVCS?|SOLUTIONS|"
    r"INDUSTRIES|INDUSTRIAL|INTERNATIONAL|INTL|HOLDINGS?|VENTURES?|MANAGEMENT|MGMT|ASSOCIATES|ASSOC|ASSOCIATION|"
    r"BROTHERS|BROS|SONS|DAUGHTERS|FAMILY|GLOBAL|NATIONAL|AMERICA|AMERICAN|USA|US|U S|UNITED|WORLDWIDE|"
    r"NATIONWIDE|REGIONAL|INTERSTATE|AIR|AIRLINES?|AIRWAYS|AVIATION|AIRCRAFT|JETS?|FLIGHT|FLYING|HELICOPTERS?|"
    r"CHARTER|AIRPORT|HANGAR|EXPRESS|XPRESS|CARGO|FREIGHT|LOGISTICS|TRANSPORT|TRANS|TRANSPORTATION|TRUCKING|"
    r"TRUCKS?|TRUCKLINES?|HAULING|HAULERS?|CARRIERS?|LINES?|MOVING|MOVERS|DELIVERY|DELIVERIES|COURIER|SHIPPING|"
    r"DISPATCH|TRANSIT|TOWING|TANKERS?|FLEET|MOTORS?|WAREHOUSE|WAREHOUSING|STORAGE|DISTRIBUTION|DISTRIBUTORS?|"
    r"SUPPLY|SUPPLIES|REPAIRS?|MACHINE|MACHINING|MACHINERY|EQUIPMENT|ENGINES?|ENGINEERING|MANUFACTURING|MFG|"
    r"FABRICATION|FABRICATORS?|WELDING|TECH|TECHNOLOGY|TECHNOLOGIES|SYSTEMS|ELECTRONICS?|ELECTRIC|PRECISION|"
    r"PRODUCTS|COMPONENTS|PARTS|TOOLS?|TOOLING|MECHANICAL|CONSTRUCTION|CONTRACTORS?|CONTRACTING|BUILDERS|FARMS?|"
    r"FARMING|RANCH|RANCHES|CENTER|CENTRE|CENTERS|SHOP|STORE|MARKET|MARKETING|DEPOT|YARD|WORKS|LABS?|STUDIO|"
    r"CAPITAL|INVESTMENTS?|PROPERTIES|REALTY|LEASING|RENTALS?|SALES|INN|MIX|READY|PLUS|CUSTOM|UNLIMITED|"
    r"SPECIALIZED|SPECIALTIES|SPECIALTY|CERTIFIED|PROFESSIONAL|QUALITY|PREMIER|ELITE|SUPREME|PRO|NORTHERN|"
    r"SOUTHERN|WESTERN|EASTERN|CENTRAL|PACIFIC|ATLANTIC|MIDWEST|COASTAL|COAST|VALLEY|MOUNTAIN|OF|THE|"
    r"DBA|D B A)\b")
BUSINESS_STEMS = ("AERO", "AVIA", "TRUCK", "TRANSP", "FREIGHT", "LOGIST", "EXPRESS", "XPRESS", "HAUL", "CARGO",
                  "TECH", "MACHIN", "INDUSTR", "ENTERPR", "SERVIC", "SOLUTION", "SYSTEM", "ENGINEER", "MANUFACT",
                  "ELECTR", "HYDRAUL", "WAREHOUS", "REFRIG", "DIESEL", "EXPEDIT", "FORWARD", "INTERMODAL",
                  "BROKER", "PROPELL", "CONTRACT", "CONSTRUCT", "DISTRIB", "RECYCL", "SANITAT", "INSTALL",
                  "EXCAVAT", "PAVING", "MAINTEN", "CONSULT", "INTERNATION", "CORPORA", "INCORPOR", "MECHANI",
                  "EQUIP", "RENTAL", "STORAGE", "SUPPL", "MOTOR", "DELIVER", "SPECIAL")
DBA_SPLIT = re.compile(r"\b(?:D\s*/\s*B\s*/\s*A|D\s+B\s+A|DBA|T\s*/\s*A|A\s*/\s*K\s*/\s*A|AKA|C\s*/\s*O)\b")
PERSON_SEP = re.compile(r"\s+AND\s+|\s*&\s*|\s*/\s*")
NAME_TOKEN = re.compile(r"^[A-Z][A-Z'\-]*$")


def person_shape(head):
    """Segments if `head` (upper-case, no dba part) is shaped like one or more personal names and has no
    business word, else None. Returns ('comma', last_tokens, [first_segments]) or ('plain', [segments])."""
    v = head.replace(".", " ").strip(" ,;")
    v = re.sub(r"\s+", " ", v)
    if not v or re.search(r"[0-9]", v) or BUSINESS_WORDS.search(v.replace("&", " AND ")):
        return None
    if re.search(r"[^A-Z'\-,&/ ]", v):
        return None
    if any(t.startswith(BUSINESS_STEMS) for t in re.findall(r"[A-Z]+", v)):
        return None

    def seg_ok(seg):
        t = seg.split()
        return 1 <= len(t) <= 4 and all(NAME_TOKEN.match(x) for x in t)

    if "," in v:
        if v.count(",") != 1:
            return None
        last, first = [x.strip() for x in v.split(",")]
        segs = [x for x in PERSON_SEP.split(first) if x.strip()]
        if not (1 <= len(last.split()) <= 2 and seg_ok(last) and segs and all(seg_ok(x) for x in segs)):
            return None
        return ("comma", last.split(), [x.split() for x in segs])
    segs = [x for x in PERSON_SEP.split(v) if x.strip()]
    if not segs or len(segs) > 3 or not all(seg_ok(x) for x in segs):
        return None
    if not any(len(x.split()) >= 2 for x in segs):
        return None
    return ("plain", [x.split() for x in segs])


def name_head(name):
    """The part of a borrower name before 'dba' / 't/a' / 'aka' / 'c/o', upper-cased."""
    return DBA_SPLIT.split((name or "").upper())[0]


def person_evidence(shape, given, surnames):
    """True when a person-shaped name also has evidence of being a person: a known given name first (or after the
    comma), a known surname after the first word (or before the comma), a middle initial ('FIRST M LAST'), or two or more full names
    joined by AND/& ('FIRST LAST and FIRST LAST'). Known given names and surnames come from SBA's own INDIVIDUAL
    (sole proprietor) borrower names (see harvest_tokens)."""
    if shape[0] == "comma":
        _, last, segs = shape
        if last[-1] in surnames:
            return True
        for t in segs:
            if t[0] in given or (len(t) >= 2 and len(t[1]) == 1):
                return True
        return False
    segs = shape[1]
    if len(segs) >= 2 and all(len(t) >= 2 for t in segs):
        return True
    for t in segs:
        if t[0] in given:
            return True
        if len(t) >= 3 and len(t[1]) == 1:
            return True
        if len(t) >= 2 and any(x in surnames for x in t[1:]):
            return True
    return False


def is_person_name(name, business_type, franchise, given, surnames):
    if (business_type or "").strip().upper() == "INDIVIDUAL":
        return True
    if not name:
        return False
    if franchise:
        ftoks = set(re.findall(r"[A-Z]{3,}", franchise.upper()))
        if ftoks & set(re.findall(r"[A-Z]{3,}", name.upper())):
            return False           # a franchise outlet named after the brand
    shape = person_shape(name_head(name))
    return bool(shape) and person_evidence(shape, given, surnames)


class TokenHarvest:
    """Counts given names and surnames on SBA INDIVIDUAL (sole proprietor) borrower names in every row of every
    FOIA file (all industries), and how often the same words start or appear in clearly business names
    (names with a business word). Only word counts are kept, never names."""

    def __init__(self):
        import collections
        self.g, self.s = collections.Counter(), collections.Counter()
        self.bfirst, self.bany = collections.Counter(), collections.Counter()

    def add(self, name, business_type):
        if not name:
            return
        up = name.upper()
        if (business_type or "").strip().upper() == "INDIVIDUAL":
            shape = person_shape(name_head(up))
            if not shape:
                return
            if shape[0] == "comma":
                self.s[shape[1][-1]] += 1
                for t in shape[2]:
                    self.g[t[0]] += 1
            else:
                for t in shape[1]:
                    self.g[t[0]] += 1
                    if len(t) >= 2:
                        self.s[t[-1]] += 1
        elif BUSINESS_WORDS.search(up.replace("&", " AND ")):
            toks = re.findall(r"[A-Z][A-Z'\-]*", up)
            if toks:
                self.bfirst[toks[0]] += 1
                for t in set(toks):
                    self.bany[t] += 1

    def counts(self, floor=2):
        keep = lambda c: {t: n for t, n in c.items() if n >= floor and len(t) > 1}
        return {"given": keep(self.g), "surnames": keep(self.s), "business_first": keep(self.bfirst),
                "business_any": keep(self.bany)}


def token_sets(counts, min_n=3, ratio=1.0):
    """Known given names and surnames from harvested word counts. A word counts as a given name when it starts an
    INDIVIDUAL name at least min_n times and at least ratio times as often as it starts a business name; as a
    surname when it ends an INDIVIDUAL name at least min_n times and at least ratio times as often as it appears
    anywhere in a business name."""
    bf, ba = counts["business_first"], counts["business_any"]
    given = {t for t, n in counts["given"].items() if n >= min_n and n >= ratio * bf.get(t, 0)}
    surn = {t for t, n in counts["surnames"].items() if n >= min_n and n >= ratio * ba.get(t, 0)}
    rule = ("words from SBA INDIVIDUAL (sole proprietor) borrower names in %s: a word is a known given name when "
            "it starts such a name at least %d times and %s often as it starts a business name (a name with a "
            "business word); a known surname when it ends such a name at least %d times and %s often as it "
            "appears anywhere in a business name" % ("%s", min_n, "at least as" if ratio == 1 else
                                                     "at least %g times as" % ratio, min_n,
                                                     "at least as" if ratio == 1 else "at least %g times as" % ratio))
    return given, surn, rule


# ---------------------------------------------------------------------------------------------- fetch
def fetch(args):
    """Download, filter and stage the loans; write stage fetch_meta.json and name_tokens.json."""
    csv_urls, dict_url = discover()
    log("found %d CSVs; dictionary: %s" % (len(csv_urls), dict_url))
    sources, per_file = [], {}
    rows_source = 0
    harvest = TokenHarvest()
    loans_tmp = os.path.join(args.stage_dir, "loans.jsonl.gz.tmp")
    with gzip.open(loans_tmp, "wt", encoding="utf-8") as out:
        for url in csv_urls:
            fname = url.rsplit("/", 1)[-1]
            dest = os.path.join(args.raw_dir, fname)
            log("downloading " + fname)
            nbytes, sha = download(url, dest)
            n_src = n_kept = n_blank = 0
            with open(dest, "r", encoding="utf-8", errors="replace", newline="") as fh:
                for row in csv.DictReader(fh):
                    n_src += 1
                    harvest.add(s(row.get("BorrName")), s(row.get("BusinessType")))
                    naics = (row.get("NaicsCode") or "").strip()
                    if not naics:
                        n_blank += 1
                        continue
                    if naics not in NAICS_SET:
                        continue
                    n_kept += 1
                    out.write(json.dumps(normalise(row, fname), ensure_ascii=False, separators=(",", ":")) + "\n")
            if not args.keep_raw:
                os.remove(dest)
            log("%s: %d rows, %d kept, %d blank NAICS, %d bytes" % (fname, n_src, n_kept, n_blank, nbytes))
            rows_source += n_src
            per_file[fname] = {"rows_source": n_src, "rows_kept": n_kept, "rows_blank_naics": n_blank}
            sources.append({"url": url, "file": fname, "retrieved": args.retrieved, "bytes": nbytes,
                            "sha256": sha, "source_as_of": asof_from_name(fname),
                            "rows_source": n_src, "rows_kept": n_kept, "rows_blank_naics": n_blank})
    os.replace(loans_tmp, os.path.join(args.stage_dir, "loans.jsonl.gz"))
    if dict_url:
        try:
            with http_get(dict_url) as r:
                data = r.read()
            sources.append({"url": dict_url, "file": dict_url.rsplit("/", 1)[-1], "retrieved": args.retrieved,
                            "bytes": len(data), "sha256": hashlib.sha256(data).hexdigest(), "source_as_of": None,
                            "note": "data dictionary (field definitions), not parsed"})
        except Exception as e:  # noqa: BLE001
            log("dictionary fetch failed: %s" % e)
    with open(os.path.join(args.stage_dir, "fetch_meta.json"), "w", encoding="utf-8") as f:
        json.dump({"sources": sources, "per_file": per_file, "rows_source": rows_source,
                   "n_csv": len(csv_urls)}, f, indent=1)
    with open(os.path.join(args.stage_dir, "name_tokens.json"), "w", encoding="utf-8") as f:
        json.dump(harvest.counts(), f, ensure_ascii=False, separators=(",", ":"))


def load_meta(args):
    p = os.path.join(args.stage_dir, "fetch_meta.json")
    if os.path.exists(p):
        with open(p, encoding="utf-8") as f:
            return json.load(f)
    # first --from-stage run after an older fetch: take the file list from the last provenance
    with open(PROV_PATH, encoding="utf-8") as f:
        prov = json.load(f)
    lt = prov["tables"]["loans"]
    return {"sources": prov["sources"], "per_file": lt["per_file"], "rows_source": lt["rows_source"],
            "n_csv": sum(1 for x in prov["sources"] if x["file"].lower().endswith(".csv"))}


def load_tokens(args, loans):
    p = os.path.join(args.stage_dir, "name_tokens.json")
    if os.path.exists(p):
        with open(p, encoding="utf-8") as f:
            counts = json.load(f)
        given, surn, rule = token_sets(counts)
        return given, surn, rule % "every row of every FOIA file (all industries)"
    log("name_tokens.json missing: harvesting from the staged (kept-NAICS) loans only")
    h = TokenHarvest()
    for r in loans:
        h.add(r["name"], r["business_type"])
    given, surn, rule = token_sets(h.counts(), min_n=2)
    return given, surn, rule % "the kept loans only"


# --------------------------------------------------------------------------------------------- derive
def source_order(x):
    """Newest-period files first (the source list's first entry is what roll-ups show), dictionary last."""
    f = x["file"]
    m = re.search(r"FOIA_(7a|504)_FY(\d{4})", f)
    if not m:
        return (2, 0, f)
    return (0 if m.group(1) == "7a" else 1, -int(m.group(2)), f)


def derive(args):
    meta = load_meta(args)
    loans_path = os.path.join(args.stage_dir, "loans.jsonl.gz")
    with gzip.open(loans_path, "rt", encoding="utf-8") as f:
        loans = [json.loads(line) for line in f]
    given, surnames, token_rule = load_tokens(args, loans)
    log("%d loans; %d given names, %d surnames known" % (len(loans), len(given), len(surnames)))

    # 1. person flag and grouping keys per loan
    for r in loans:
        r["_ind"] = (r["business_type"] or "").strip().upper() == "INDIVIDUAL"
        r["_pname"] = is_person_name(r["name"], None, r["franchise"], given, surnames)
        core, form = name_parts(r["name"])
        place = r["zip5"] or ("%s|%s" % (norm_key(r["city"]), (r["state"] or "").upper()))
        r["_core"], r["_form"], r["_st"], r["_place"] = core, form, street_key(r["street"]), place

    # 2. legal forms seen per (core name, street, place): 'X' and 'X INC' share a group when INC is the only form
    forms = {}
    for r in loans:
        forms.setdefault((r["_core"], r["_st"], r["_place"]), set()).add(r["_form"])
    for r in loans:
        fs = {x for x in forms[(r["_core"], r["_st"], r["_place"])] if x}
        r["_gform"] = r["_form"] if (r["_form"] or len(fs) != 1) else next(iter(fs))
    # 3. a loan with no street joins the one group with the same name and place, if there is exactly one
    streets = {}
    for r in loans:
        if r["_st"]:
            streets.setdefault((r["_core"], r["_gform"], r["_place"]), set()).add(r["_st"])
    for r in loans:
        if not r["_st"]:
            st = streets.get((r["_core"], r["_gform"], r["_place"]))
            if st and len(st) == 1:
                r["_st"] = next(iter(st))

    # 4. borrowers
    borrowers = {}
    by_naics, by_program = {}, {}
    for r in loans:
        key = "|".join((r["_core"], r["_gform"], r["_st"], r["_place"]))
        bid = "sba_b_" + hashlib.sha1(key.encode("utf-8")).hexdigest()[:14]
        r["borrower_id"] = bid
        by_naics[r["naics"]] = by_naics.get(r["naics"], 0) + 1
        by_program[r["program"]] = by_program.get(r["program"], 0) + 1
        b = borrowers.get(bid)
        if b is None:
            b = borrowers[bid] = {"borrower_id": bid, "name": r["name"], "street": r["street"], "city": r["city"],
                                  "state": r["state"], "zip5": r["zip5"], "business_type": r["business_type"],
                                  "is_person_name": False, "loans": 0, "gross_approval_sum": 0,
                                  "first_approval": None, "last_approval": None, "naics": set(), "programs": set(),
                                  "business_types": set(), "name_variants": set(), "street_variants": set(),
                                  "chargeoffs": 0, "_latest": None}
        b["loans"] += 1
        b["gross_approval_sum"] += r["gross_approval"] or 0
        b["is_person_name"] = b["is_person_name"] or r["_ind"] or r["_pname"]
        b["_pname"] = b.get("_pname", False) or r["_pname"]
        b["_ind"] = b.get("_ind", False) or r["_ind"]
        d = r["approval_date"]
        if d:
            if b["first_approval"] is None or d < b["first_approval"]:
                b["first_approval"] = d
            if b["last_approval"] is None or d > b["last_approval"]:
                b["last_approval"] = d
        if b["_latest"] is None or (d or "") >= b["_latest"]:
            b["_latest"] = d or ""
            for c in ("name", "street", "city", "state", "zip5", "business_type"):
                b[c] = r[c]
        b["naics"].add(r["naics"])
        b["programs"].add(r["program"])
        if r["business_type"]:
            b["business_types"].add(r["business_type"])
        if r["name"]:
            b["name_variants"].add(r["name"])
        if r["street"]:
            b["street_variants"].add(r["street"])
        if r["loan_status"] == "CHGOFF":
            b["chargeoffs"] += 1
    # a loan is person-named when it is INDIVIDUAL or any loan of its borrower has a person-shaped name;
    # a borrower is person-named when any of its loans is
    for r in loans:
        r["is_person_name"] = r["_ind"] or borrowers[r["borrower_id"]]["_pname"]
        r["individual"] = 1 if r["is_person_name"] else 0
        r["individual_basis"] = ("business_type" if r["_ind"] else "name") if r["is_person_name"] else None

    tmp = loans_path + ".tmp"
    with gzip.open(tmp, "wt", encoding="utf-8") as out:
        for r in loans:
            rec = {k: v for k, v in r.items() if not k.startswith("_")}
            out.write(json.dumps(rec, ensure_ascii=False, separators=(",", ":")) + "\n")
    os.replace(tmp, loans_path)
    btmp = os.path.join(args.stage_dir, "borrowers.jsonl.gz.tmp")
    multi = 0
    with gzip.open(btmp, "wt", encoding="utf-8") as out:
        for b in borrowers.values():
            b.pop("_latest")
            b["individual"] = 1 if b["is_person_name"] else 0
            b["individual_basis"] = ("name" if b["_pname"] else "business_type") if b["is_person_name"] else None
            b.pop("_pname", None)
            b.pop("_ind", None)
            for c in ("naics", "programs", "business_types", "name_variants", "street_variants"):
                b[c] = sorted(b[c])
            b["name_variants"] = len(b["name_variants"])
            b["street_variants"] = len(b["street_variants"])
            multi += b["street_variants"] > 1 or b["name_variants"] > 1
            if isinstance(b["gross_approval_sum"], float):
                b["gross_approval_sum"] = round(b["gross_approval_sum"], 2)
            out.write(json.dumps(b, ensure_ascii=False, separators=(",", ":")) + "\n")
    os.replace(btmp, os.path.join(args.stage_dir, "borrowers.jsonl.gz"))
    n_person_loans = sum(1 for r in loans if r["is_person_name"])
    n_person_ind = sum(1 for r in loans if (r["business_type"] or "").upper() == "INDIVIDUAL")
    n_person_b = sum(1 for b in borrowers.values() if b["is_person_name"])
    log("%d borrowers (%d with spelling variants merged); person-named: %d borrowers, %d loans (%d INDIVIDUAL)"
        % (len(borrowers), multi, n_person_b, n_person_loans, n_person_ind))

    sources = sorted(meta["sources"], key=source_order)
    as_of_dates = sorted({x["source_as_of"] for x in sources if x.get("source_as_of")})
    source_as_of = as_of_dates[-1] if as_of_dates else None
    retrieved = max((x.get("retrieved") or "") for x in sources) or args.retrieved

    # 5. web file: top N by gross approval (ties: newer first), then listed newest first
    web_candidates = []
    for r in loans:
        if ((r["approval_fy"] or 0) >= WEB_MIN_FY
                and (r["naics"] in WEB_NAICS_EXACT or r["naics"].startswith("484"))
                and r["gross_approval"] is not None):
            web_candidates.append([r[c] for c in WEB_COLS])
    ia, ig = WEB_COLS.index("approval_date"), WEB_COLS.index("gross_approval")
    top = sorted(web_candidates, key=lambda x: (x[ig], x[ia] or ""), reverse=True)[:WEB_TOP_N]
    top.sort(key=lambda x: (x[ia] or "", x[ig]), reverse=True)
    ii = WEB_COLS.index("individual")
    n_ind_web = sum(1 for x in top if x[ii])
    n_ind_pool = sum(1 for x in web_candidates if x[ii])
    web = {
        "dataset": DATASET,
        "title": "SBA 7(a) and 504 loan approvals: MRO, aircraft parts, trucking and freight brokerage",
        "source_url": PAGE_URL,
        "retrieved": retrieved,
        "source_as_of": source_as_of,
        "note": ("SBA-backed loan approvals from the SBA 7(a) & 504 FOIA files. Rule: approval fiscal year %d or later; "
                 "NAICS 488190, 811310, 336413 (MRO and aircraft parts) or 484xxx, 488510 (trucking and brokerage); "
                 "loans to individuals included as published and flagged: individual is 1 when the business type is "
                 "INDIVIDUAL or the borrower name reads as a person's name (rule in the provenance file), else 0 "
                 "(%d of these rows are 1); the %d largest by gross approval (of %d qualifying "
                 "loans), listed newest approval first. Filter individual = 0 for organisations only. Amounts in US dollars. For 504 loans gross_approval is the "
                 "SBA/CDC debenture only (the bank's share is not included) and sba_guaranteed is null. "
                 "jobs_supported is lender-reported. 811310 is general machinery repair, not aviation-specific. "
                 "loan_status codes: PIF paid in full, CHGOFF charged off, CANCLD cancelled, EXEMPT disbursed and "
                 "status withheld under FOIA, COMMIT/NOT FUNDED not yet disbursed.")
                % (WEB_MIN_FY, n_ind_web, len(top), len(web_candidates)),
        "cols": WEB_COLS,
        "rows": top,
    }
    with open(WEB_PATH, "w", encoding="utf-8") as f:
        json.dump(web, f, ensure_ascii=False, separators=(",", ":"))
        f.write("\n")

    person_rule = (
        "Rows are kept and flagged, never dropped or blanked: every loan and borrower carries individual (0/1), "
        "individual_basis (business_type or name) and is_person_name (the same flag as true/false). "
        "is_person_name and individual (derived, not in the source) are set when SBA's BusinessType is INDIVIDUAL, or when the "
        "borrower name, taken before any 'dba', 't/a' or 'aka', has no business word (LLC, INC, CORP, CO, TRUCKING, "
        "LOGISTICS, AVIATION, SERVICES, GROUP ... and stems such as AERO, TRANSP, TECH), no digits, and reads like "
        "'FIRST [M] LAST', 'LAST, FIRST [M]' or up to three such names joined by AND/&, with evidence: a middle "
        "initial, two or more full names joined by AND/&, a known given name first (or after the comma), or a known surname after the first word (or before the comma). Known "
        "given names and surnames are " + token_rule + ". SBA codes many owner-named loans as CORPORATION, so the "
        "business type alone misses them. A franchise outlet whose name contains the franchise brand is not "
        "flagged. A borrower is flagged when any of its loans is; a person-shaped name flags every loan of that "
        "borrower, while an INDIVIDUAL business type flags only that loan. Name, street, city, ZIP and business "
        "type stay as published; narrow a list to organisations with individual = 0.")
    published_rule = (
        "This script stages every kept row in both tables, and lists it in the web file when it meets the web rule, "
        "with name and street as published; rows with individual = 1 are flagged, not dropped, blanked or left out "
        "of the web file. The database build reads individual / is_person_name (see build_db.py).")
    group_rule = (
        "Loans are grouped into borrowers on normalised name + street + ZIP5 (city and state when the ZIP is "
        "blank). Name: upper-case, '&' as AND, punctuation dropped, legal-form spellings unified (INCORPORATED/INC, "
        "CORPORATION/CORP, COMPANY/CO, LIMITED/LTD, L.L.C./LLC, truncated forms such as 'INCORPORATE'), leading THE "
        "dropped; a name without a legal form joins the same name with one when only one form is seen at that "
        "street and ZIP, but different forms (LLC vs INC) stay separate. Street: upper-case, punctuation dropped, "
        "USPS suffix, direction and ordinal spellings unified (COURT/CT, STREET/ST, AVENUE/AVE, ROAD/RD, DRIVE/DR, "
        "NORTH/N, FIRST/1ST ...), P.O. BOX unified, and unit parts dropped (SUITE/STE, UNIT, APT, BLDG, FLOOR, ROOM, "
        "HANGAR, '#' and the number after them, or a lone trailing number). A loan with no street joins the one "
        "group with the same name and ZIP when there is exactly one. Every loan carries its borrower_id.")

    fields = {
        "program": "7a or 504 (Program, leading space stripped)",
        "name": "borrower name as published (BorrName)",
        "street": "borrower street (BorrStreet)",
        "city": "borrower city (BorrCity)",
        "state": "borrower state, 2-letter (BorrState)",
        "zip5": "borrower ZIP, first 5 digits (BorrZip)",
        "naics": "6-digit NAICS code (NaicsCode)",
        "naics_desc": "NAICS description (NaicsDescription)",
        "approval_date": "loan approval date, ISO (ApprovalDate)",
        "approval_fy": "federal fiscal year of approval, Oct-Sep (ApprovalFY)",
        "gross_approval": "US dollars approved (GrossApproval); 7(a) total loan, 504 SBA/CDC debenture only",
        "sba_guaranteed": "US dollars guaranteed by SBA (SBAGuaranteedApproval); 7(a) only, null for 504",
        "third_party_dollars": "US dollars of the third-party (bank) loan (ThirdPartyDollars); 504 only",
        "jobs_supported": "jobs created plus retained, lender-reported, not verified by SBA (JobsSupported)",
        "loan_status": "PIF, CHGOFF, CANCLD, EXEMPT, COMMIT, CLOSED, NOT FUNDED (LoanStatus; 'P I F' normalised to PIF)",
        "chargeoff_amount": "US dollars charged off, 0 when none (GrossChargeOffAmount)",
        "chargeoff_date": "charge-off date, ISO (ChargeOffDate)",
        "paid_in_full_date": "paid-in-full date, ISO (PaidInFullDate)",
        "first_disbursement_date": "first disbursement date, ISO (FirstDisbursementDate)",
        "franchise": "franchise name, blank for most (FranchiseName)",
        "franchise_code": "SBA franchise code (FranchiseCode)",
        "business_type": "CORPORATION, PARTNERSHIP or INDIVIDUAL (BusinessType)",
        "business_age": "business age band as reported (BusinessAge)",
        "lender_name": "7(a): lender (BankName); 504: certified development company (CDC_Name)",
        "lender_city": "BankCity (7a) or CDC_City (504)",
        "lender_state": "BankState (7a) or CDC_State (504)",
        "third_party_lender": "504 only: bank making the first-lien loan (ThirdPartyLender_Name)",
        "lender_location_id": "SBA lender location code (LocationID); NOT a loan id",
        "term_months": "loan term in months (TermInMonths)",
        "processing_method": "SBA processing method (ProcessingMethod)",
        "project_county": "project county (ProjectCounty)",
        "project_state": "project state (ProjectState)",
        "congressional_district": "CongressionalDistrict",
        "sba_district_office": "SBADistrictOffice",
        "source_as_of": "AsOfDate of the release",
        "source_file": "the FOIA CSV the row came from",
        "is_person_name": "derived flag (not in the source): the borrower is an individual; rule in person_rule",
        "individual": "1 when is_person_name is true, else 0 (derived; rule in person_rule)",
        "individual_basis": "why individual is 1: business_type (SBA BusinessType INDIVIDUAL) or name (a loan of the borrower has a person-shaped name); null when 0",
        "borrower_id": "derived key (not in the source): the borrowers row this loan belongs to; rule in grouping_rule",
    }
    prov = {
        "dataset": DATASET,
        "title": "SBA 7(a) & 504 FOIA loan data (aerospace, MRO and logistics NAICS)",
        "publisher": "U.S. Small Business Administration",
        "source_url": PAGE_URL,
        "sources": sources,
        "licence": "U.S. Government Works (public domain in the US): the dataset page states 'License: U.S. "
                   "Government Works' (https://data.sba.gov/dataset/7a-504-foia). No key or login.",
        "licence_short": "U.S. Government Works (public domain in the US)",
        "refresh": "Quarterly. Dataset page: the FOIA data 'are updated quarterly' and 'typically available one month "
                   "after the quarter has ended'. This release is as of %s; the next is expected about end of January 2027. "
                   "File names change each release, so re-run the script (it scrapes the page) and re-pull whole files." % source_as_of,
        "filters": ("All rows of all %d FOIA CSV files were read (any approval year). A row was kept when its NaicsCode is one of "
                    "these %d codes: %s. Rows with a blank NAICS were dropped (cannot be classified). No de-duplication "
                    "(the source has no loan id). Individuals are kept and flagged: see person_rule. Web file: approval "
                    "FY >= %d; NAICS 488190, 811310, 336413, 488510 or 484xxx; individuals included; the %d largest by "
                    "gross_approval (ties: newer first), listed newest approval first."
                    % (meta["n_csv"], len(NAICS_KEEP), ", ".join(NAICS_KEEP), WEB_MIN_FY, WEB_TOP_N)),
        "person_rule": person_rule,
        "person_rows_dropped": 0,
        "published_db_rule": published_rule,
        "grouping_rule": group_rule,
        "tables": {
            "loans": {"rows_source": meta["rows_source"], "rows_kept": len(loans),
                      "rows_kept_by_program": by_program,
                      "rows_kept_by_naics": dict(sorted(by_naics.items())),
                      "rows_is_person_name": n_person_loans,
                      "individual_rows": n_person_loans,
                      "rows_business_type_individual": n_person_ind,
                      "per_file": meta["per_file"], "fields": fields},
            "borrowers": {"rows_source": len(loans), "rows_kept": len(borrowers),
                          "rows_is_person_name": n_person_b,
                          "individual_rows": n_person_b,
                          "rows_with_spelling_variants": multi,
                          "fields": {
                              "borrower_id": "derived key (sba_b_ + hash of the grouping key); loans carry the same id",
                              "name": "borrower name from the latest loan", "street": "street from the latest loan",
                              "city": "city from the latest loan", "state": "state from the latest loan",
                              "zip5": "ZIP5 from the latest loan",
                              "business_type": "BusinessType of the latest loan",
                              "business_types": "every BusinessType seen on the borrower's loans",
                              "is_person_name": "derived: true when any of the borrower's loans is person-named (person_rule)",
                              "individual": "1 when is_person_name is true, else 0",
                              "individual_basis": "name when a loan has a person-shaped name, else business_type when a loan is INDIVIDUAL; null when 0",
                              "loans": "count of kept loans in the group (grouping_rule)",
                              "gross_approval_sum": "sum of gross_approval in US dollars (mixes 7(a) totals and 504 debentures)",
                              "first_approval": "earliest approval_date", "last_approval": "latest approval_date",
                              "naics": "NAICS codes seen", "programs": "programs seen",
                              "name_variants": "number of different published name spellings merged",
                              "street_variants": "number of different published street spellings merged",
                              "chargeoffs": "count of loans with status CHGOFF"}},
            "web": {"rows_source": len(web_candidates), "rows_kept": len(top),
                    "individual_rows": n_ind_web, "individual_rows_in_pool": n_ind_pool},
        },
        "keys": ["borrower_id", "name", "street", "city", "state", "zip5", "naics"],
        "gaps": [
            "Includes sole proprietors and individual registrants as published: names and streets of people who "
            "borrowed (business type INDIVIDUAL, and owner-named borrowers SBA codes as CORPORATION or PARTNERSHIP) "
            "are staged and shown as SBA released them, flagged individual = 1 (%d loans, %d borrowers, %d web rows). "
            "Filter individual = 0 for organisations only." % (n_person_loans, n_person_b, n_ind_web),
            "No UEI, CAGE, DUNS, EIN, FAA certificate or DOT number in the source: entity matching is by name and address only.",
            "No loan id (LocationID is the lender location), so loans are not de-duplicated; the same borrower can have several loans on one day.",
            "NAICS is blank for most 7(a) rows before FY2000 and many 504 rows before FY2010; those rows are dropped, so counts for older years are undercounts (see per_file rows_blank_naics).",
            "504 gross_approval is the SBA/CDC debenture only and excludes the bank's share (third_party_dollars); 504 has no SBA guarantee amount.",
            "NAICS 811310 is general commercial and industrial machinery repair, not aviation-specific; it is a 'possible MRO' signal until matched to the FAA repair-station list.",
            "jobs_supported and business_age are lender-reported and not verified by SBA; EXEMPT status hides whether a disbursed loan is performing.",
            "The person-name screen is a rule, not a register: a business with a plain two-word name that matches a common given name or surname can be flagged as a person (individual = 1), and an individual with an unusual name and no middle initial can be missed.",
            "Borrower grouping cannot join loans whose name differs in more than spelling and punctuation (a renamed company, a typo, or a different legal form), or whose ZIP differs.",
            "The dataset page's 'Last modified' date is stale; the as-of date comes from the file names and the AsOfDate column.",
        ],
        "script": "data/public/fetch/sba_loans.py",
    }
    with open(PROV_PATH, "w", encoding="utf-8") as f:
        json.dump(prov, f, ensure_ascii=False, indent=2)
        f.write("\n")
    log("done: %d source rows, %d kept, %d borrowers, %d web candidates, %d web rows (%d individual)"
        % (meta["rows_source"], len(loans), len(borrowers), len(web_candidates), len(top), n_ind_web))


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--raw-dir", default=DEFAULT_RAW)
    ap.add_argument("--stage-dir", default=DEFAULT_STAGE)
    ap.add_argument("--retrieved", default=dt.date.today().isoformat())
    ap.add_argument("--keep-raw", action="store_true", help="do not delete raw CSVs after parsing")
    ap.add_argument("--from-stage", action="store_true",
                    help="skip the download; rebuild borrowers, flags, web and provenance from stage loans")
    args = ap.parse_args()
    os.makedirs(args.raw_dir, exist_ok=True)
    os.makedirs(args.stage_dir, exist_ok=True)
    if not args.from_stage:
        fetch(args)
    derive(args)


if __name__ == "__main__":
    main()
