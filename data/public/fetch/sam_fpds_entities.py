#!/usr/bin/env python3
"""sam_fpds_entities: federal contractor entity identifiers (UEI, CAGE, names, addresses, NAICS, business types).

Sources (all keyless):
  1. SAM.gov public Entity Registration monthly extract (SAM_PUBLIC_UTF-8_MONTHLY_V2_<date>.ZIP), downloaded from the
     SAM.gov "Data Services" page route (no API key, no login; the documented api.sam.gov route needs a key).
  2. FPDS-NG ATOM feed (www.fpds.gov/ezsearch/FEEDS/ATOM), one request per top USAspending recipient, to cross-check
     CAGE and read the ultimate-parent UEI. Retirement of this feed was announced for "later in FY 2026".
  3. Stage table usaspending_awards/recipients (built by fetch/usaspending_awards.py) for the recipient list and parent UEIs.

Python 3.9 standard library only. Re-runnable. Never reads, prints or stores an API key.

Outputs (per data/public/CONTRACT.md):
  stage  <stage-dir>/entities.jsonl.gz      one row per UEI (SAM public record, or USAspending recipient with no SAM record)
  stage  <stage-dir>/fpds_xcheck.jsonl.gz   FPDS ATOM CAGE / ultimate-parent cross-check for the top-N recipients
  data/public/provenance/sam_fpds_entities.json and data/public/web/sam_fpds_entities.json
The raw monthly zip (about 150 MB, already compressed) is deleted after the stage files are written unless --keep-raw
is given.
Individuals and sole proprietors are kept as published (owner decision 2026-12-09): every entity row carries
individual (0/1) and individual_basis, from the same person test as is_person / is_person_basis (kept for code that
reads them); no name, DBA, street, city, ZIP or URL is blanked, and the web counts and top list include them.

Usage: python3 sam_fpds_entities.py [--raw-dir DIR] [--stage-dir DIR] [--recipients PATH] [--fpds-n 150]
                                    [--keep-raw] [--skip-download]
  --skip-download reuses a zip already in --raw-dir (it must be the newest listed file).
"""
import argparse, collections, datetime, gzip, hashlib, io, json, os, re, sys, time, zipfile
import urllib.request, urllib.parse
import xml.etree.ElementTree as ET

UA = "public-data-fetch/1.0"
DS = "sam_fpds_entities"
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))  # data/public
CACHE = os.path.expanduser("~/ATL/public-data-cache")
RAW = os.path.join(CACHE, "raw", DS)
STAGE = os.path.join(CACHE, "stage", DS)
RECIP = os.path.join(CACHE, "stage", "usaspending_awards", "recipients.jsonl.gz")
FAA_AIRCRAFT = os.path.join(CACHE, "stage", "faa_registry", "aircraft.jsonl.gz")  # word lists for the person-name screen only

LIST_URL = "https://sam.gov/api/prod/fileextractservices/v1/api/listfiles?domain=Entity%20Registration/Public%20V2"
DL_URL = "https://sam.gov/api/prod/fileextractservices/v1/api/download/Entity%20Registration/Public%20V2/{f}?privacy=Public"
LAYOUT_URL = "https://open.gsa.gov/api/sam-entity-extracts-api/v1/SAM%20Master%20Extract%20Mapping%20v6.0%20Public%20File%20V2%20Layout.xlsx"
ATOM = "https://www.fpds.gov/ezsearch/FEEDS/ATOM?FEEDNAME=PUBLIC&q="

# NAICS the Trident tool and the usaspending_awards dataset use; 541330/541715 are only taken when primary NAICS
CORE_NAICS = {"336411", "336412", "336413", "336414", "336415", "336419", "334511", "334220", "488190", "811310"}
PRIMARY_ONLY_NAICS = {"541330", "541715"}

# Business type codes as published in the extract layout workbook, sheet "STRING Clarification" (Bus Type String).
BUSINESS_TYPES = {
    "2R": "U.S Federal Government", "2F": "U.S. State Government", "12": "U.S. Local Government", "3I": "Tribal Government",
    "CY": "Foreign Government", "A7": "AbilityOne Non Profit Agency", "20": "Foreign Owned", "1D": "Small Agricultural Cooperative",
    "LJ": "Limited Liability Company", "XS": "Subchapter S Corporation", "MF": "Manufacturer of Goods", "2X": "For Profit Organization",
    "A8": "Non-Profit Organization", "2U": "Other Not For Profit Organization", "HK": "Community Development Corporation Owned Firm",
    "A3": "Labor Surplus Area Firm", "A5": "Veteran Owned Business", "QF": "Service Disabled Veteran Owned Business",
    "A2": "Woman Owned Business", "23": "Minority Owned Business", "FR": "Asian-Pacific American Owned",
    "QZ": "Subcontinent Asian (Asian-Indian) American Owned", "OY": "Black American Owned", "PI": "Hispanic American Owned",
    "NB": "Native American Owned", "8W": "Woman Owned Small Business", "27": "Self Certified Small Disadvantaged Business",
    "8E": "Economically Disadvantaged Women Small Owned Business", "8C": "Joint Venture Women Owned Small Business",
    "8D": "Joint Venture Economically Disadvantaged Women Small Owned Business", "NG": "Federal Agency",
    "QW": "Federally Funded Research and Development Center", "C8": "City", "C7": "County", "ZR": "Inter-municipal",
    "MG": "Local Government Owned", "C6": "Municipality", "H6": "School District", "TW": "Transit Authority",
    "UD": "Council of Governments", "8B": "Housing Authorities Public/Tribal", "86": "Interstate Entity", "KM": "Planning Commission",
    "T4": "Port Authority", "H2": "Community Development Corporation", "6D": "Domestic Shelter", "M8": "Educational Institution",
    "G6": "1862 Land Grant College", "G7": "1890 Land Grant College", "G8": "1994 Land Grant College",
    "HB": "Historically Black College or University", "1A": "Minority Institution", "1R": "Private University or College",
    "ZW": "School of Forestry", "GW": "Hispanic Servicing Institution", "OH": "State Controlled Institution of Higher Learning",
    "HS": "Tribal College", "QU": "Veterinary College", "G3": "Alaskan Native Servicing Institution",
    "G5": "Native Hawaiian Servicing Institution", "BZ": "Foundation", "80": "Hospital", "FY": "Veterinary Hospital",
    "HQ": "DOT Certified DBE", "05": "Alaskan Native Corporation Owned Firm", "OW": "American Indian Owned",
    "XY": "Indian Tribe (Federally Recognized)", "8U": "Native Hawaiian Organization Owned Firm", "1B": "Tribally Owned Firm",
    "FO": "Township", "TR": "Airport Authority", "G9": "Other Than One of the Proceeding", "JX": "Self-Certified HUBZone Joint Venture",
    "1E": "Indian Economic Enterprise", "1S": "Indian Small Business Economic Enterprise",
}
# SBA business types (certifications "as provided to SAM by SBA"): only these two are described in the layout workbook
SBA_TYPES = {"A6": "SBA Certified 8(a) Program Participant", "XX": "SBA Certified HUBZone Firm"}
STRUCTURES = {"2J": "Sole Proprietorship", "2K": "Partnership or Limited Liability Partnership", "2L": "Corporate Entity (Not Tax Exempt)",
              "8H": "Corporate Entity (Tax Exempt)", "2A": "U.S. Government Entity", "CY": "Country - Foreign Government",
              "X6": "International Organization", "ZZ": "Other"}
PURPOSE = {"Z1": "Federal Assistance Awards", "Z2": "All Awards", "Z3": "IGT-Only", "Z4": "Federal Assistance Awards & IGT",
           "Z5": "All Awards & IGT"}


def log(*a):
    print(*a, file=sys.stderr, flush=True)


# ---------------------------------------------------------------- person (sole proprietor) screen
# Words that mark a business, not a person. A name holding any of these is never treated as a person's name.
BUSINESS_WORDS = set("""
INC INCORPORATED LLC LLLP LLP LP LTD LIMITED CORP CORPORATION CO COMPANY COMPANIES PLLC PC PA PLC GMBH AG SA NV BV SRL
SPA AB AS OY KK PTY ULC LC LTDA SAS SARL TRUST TRUSTEE TRUSTEES FOUNDATION ASSOCIATION ASSOC ASSOCIATES ASSOCIATED
GROUP GRP HOLDINGS HOLDING PARTNERS PARTNERSHIP VENTURES VENTURE ENTERPRISES ENTERPRISE INDUSTRIES INDUSTRIAL
INTERNATIONAL INTL GLOBAL WORLDWIDE NATIONAL AMERICA AMERICAN AMERICAS USA US UNITED FEDERAL GOVERNMENT SERVICES SERVICE
SOLUTIONS SYSTEMS SYSTEM TECHNOLOGIES TECHNOLOGY TECH TECHNICAL ENGINEERING ENGINEERS ENGINEERED CONSULTING CONSULTANTS
CONSULTANT MANAGEMENT MANUFACTURING MANUFACTURERS PRODUCTS PRODUCT SUPPLY SUPPLIES SALES DISTRIBUTION DISTRIBUTORS
LOGISTICS TRANSPORT TRANSPORTATION TRUCKING FREIGHT EXPRESS AVIATION AVIONICS AERO AEROSPACE AERONAUTICS AIR AIRCRAFT
AIRLINES AIRWAYS JET JETS FLIGHT DEFENSE DEFENCE SECURITY ELECTRIC ELECTRICAL ELECTRONICS ELECTRONIC MECHANICAL
MACHINE MACHINING MACHINES TOOL TOOLS PRECISION METALS METAL STEEL FABRICATION FABRICATORS CONSTRUCTION CONTRACTORS
CONTRACTING BUILDERS DESIGN DESIGNS LABS LAB LABORATORY LABORATORIES RESEARCH SCIENCES SCIENCE SCIENTIFIC ANALYTICS
DATA SOFTWARE NETWORKS NETWORK COMMUNICATIONS MEDIA MARINE MARITIME ENERGY POWER OIL GAS FUEL FUELS MEDICAL HEALTH
HEALTHCARE CLINIC HOSPITAL UNIVERSITY COLLEGE INSTITUTE SCHOOL ACADEMY CENTER CENTRE CHURCH MINISTRIES COUNTY CITY
STATE DEPARTMENT AUTHORITY DISTRICT COMMISSION COUNCIL BOARD AGENCY OFFICE BUREAU COOPERATIVE COOP CLUB SOCIETY
LEAGUE INSTRUMENTS INSTRUMENT CONTROLS DYNAMICS OPTICS PHOTONICS ROBOTICS DEVICES COMPONENTS PARTS EQUIPMENT RENTAL
RENTALS LEASING CAPITAL FINANCIAL BANK INVESTMENTS REALTY PROPERTIES DEVELOPMENT RESOURCES SUPPORT OPERATIONS
STRATEGIES STRATEGIC ADVISORS ADVISORY ANALYSIS TRAINING EDUCATION LEARNING STUDIOS STUDIO PRODUCTIONS WORKS SHOP
FARM FARMS RANCH MOTORS MOTOR AUTO AUTOMOTIVE TIRE TRUCK TRUCKS TRAILER TRAILERS HELICOPTERS HELICOPTER ROTORCRAFT
SPACE SATELLITE MISSILE MUNITIONS ARMS ARMOR TACTICAL OUTFITTERS LOGISTIC CORPS PROJECT PROJECTS JV JOINT AND
CHARITIES CHARITY ARCHITECTS ARCHITECTURE OBSERVATORY PSC GCE
""".split())
# Name suffixes and honorifics that are dropped before the shape test.
NAME_SUFFIXES = {"JR", "SR", "II", "III", "IV", "MD", "DDS", "PHD", "DR", "MR", "MRS", "MS", "ESQ", "CPA", "PE"}


def load_given_names(faa_aircraft_path, min_first=25, min_last=3):
    """Common US given names and surnames, counted in memory from the FAA registry stage table's individual registrants
    (registrant type 1, published as 'SURNAME GIVEN MIDDLE'). Only the two word sets are returned; nothing is stored.
    Returns (set(), set()) when the FAA stage table is missing, which leaves only the initial-based shape test."""
    first, last = collections.Counter(), collections.Counter()
    if not faa_aircraft_path or not os.path.exists(faa_aircraft_path):
        return set(), set()
    with gzip.open(faa_aircraft_path, "rt") as g:
        for line in g:
            if '"registrant_type":"1"' not in line:
                continue
            d = json.loads(line)
            toks = [t for t in re.split(r"[^A-Z]+", (d.get("name") or "").upper()) if t]
            if len(toks) < 2 or set(toks) & BUSINESS_WORDS:
                continue
            last[toks[0]] += 1
            if len(toks[1]) > 1:
                first[toks[1]] += 1
    return ({k for k, v in first.items() if v >= min_first and k not in BUSINESS_WORDS},
            {k for k, v in last.items() if v >= min_last and k not in BUSINESS_WORDS})


LEGAL_FORM_ABBREV = {"BV", "NV", "SA", "SC", "KK", "GK", "YK", "EV", "PA", "LC", "LP", "PC", "SL", "SPA", "SRL", "SAS", "SMPC",
                     "SHPK", "CA", "AE", "CSP", "OOO", "ZAO", "PT", "TBK", "SDN", "BHD", "AS", "APS", "OU", "SIA", "UAB", "KFT",
                     "DOO", "SRO", "AD", "EOOD", "OOD", "SE", "SCA", "SCS", "SNC", "CV", "VOF", "LDA", "SPRL", "BVBA"}


def person_name_basis(name, given=frozenset(), surnames=frozenset(), country=None):
    """Return a short reason when a published name looks like an individual's name and has no business word, else None.
    Only US (or blank-country) records are tested. Dotted legal forms (P.A., B.V., L.C.) count as business words.
    Shape rules (letters only, 2 to 4 words once suffixes like JR are dropped, no business word):
      * 'initial': a one-letter word (middle initial) beside at least two longer words, e.g. 'FIRST M LAST';
      * 'given_name': at least one word is a common given name and every longer word is a common given name or surname;
      * 'given_first': two or three words, the first a common given name (e.g. 'FIRST LAST').
    Common given names and surnames are counted from the FAA registry's individual registrants (load_given_names)."""
    if not name or (country or "USA") not in ("USA", "US"):
        return None
    up = name.upper()
    if re.search(r"[0-9&@/]", up):
        return None
    toks = [t for t in re.split(r"[^\w]+", up.replace(".", "").replace("'", "")) if t]
    if not all(t.isalpha() and t.isascii() for t in toks):
        return None
    if set(toks) & (BUSINESS_WORDS | LEGAL_FORM_ABBREV):
        return None
    toks = [t for t in toks if t not in NAME_SUFFIXES]
    if not 2 <= len(toks) <= 4:
        return None
    longw = [t for t in toks if len(t) > 1]
    if len(longw) < 2:
        return None
    if len(longw) < len(toks):
        return "initial"
    if given and any(t in given for t in longw) and all(t in given or t in surnames for t in longw):
        return "given_name"
    if given and len(toks) <= 3 and toks[0] in given:
        return "given_first"
    return None


def person_basis(name, structure=None, usaspending_types=None, given=frozenset(), surnames=frozenset(), country=None):
    """Why a record is treated as an individual (is_person), or None. Order: SAM entity structure 2J, USAspending
    business categories (sole proprietorship / individual), then the name shape test."""
    if structure == "2J":
        return "sam_sole_proprietorship"
    for b in usaspending_types or []:
        b = str(b).lower()
        if "sole_proprietor" in b or "sole proprietor" in b or b in ("individual", "individuals"):
            return "usaspending_sole_proprietorship"
    nb = person_name_basis(name, given, surnames, country)
    return ("person_name_" + nb) if nb else None


def http(url, tries=4, binary=False, timeout=60):
    for i in range(tries):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": UA})
            with urllib.request.urlopen(req, timeout=timeout) as r:
                b = r.read()
            return b if binary else b.decode("utf-8", "replace")
        except Exception as e:  # noqa
            if i == tries - 1:
                raise
            time.sleep(2 * (i + 1))


def iso(d):
    d = (d or "").strip()
    return "%s-%s-%s" % (d[:4], d[4:6], d[6:8]) if re.fullmatch(r"\d{8}", d) else None


def clean(s):
    s = (s or "").strip()
    return s or None


def latest_extract():
    d = json.loads(http(LIST_URL))
    files = [x for x in d["_embedded"]["customS3ObjectSummaryList"] if "UTF-8_MONTHLY" in x["displayKey"] and x["displayKey"].upper().endswith(".ZIP")]
    files.sort(key=lambda x: x["displayKey"])
    return files[-1]["displayKey"], files[-1]["dateModified"]


def download(fname, dest):
    if os.path.exists(dest) and os.path.getsize(dest) > 1000000:
        log("raw present", dest)
        return
    # the download endpoint answers 303 to a short-lived presigned S3 URL; urllib follows it
    req = urllib.request.Request(DL_URL.format(f=fname), headers={"User-Agent": UA})
    with urllib.request.urlopen(req, timeout=120) as r, open(dest + ".part", "wb") as out:
        total = int(r.headers.get("Content-Length") or 0)
        got = 0
        while True:
            b = r.read(1 << 20)
            if not b:
                break
            out.write(b)
            got += len(b)
        if total and got != total:
            raise RuntimeError("short download %d of %d" % (got, total))
    os.replace(dest + ".part", dest)


def load_recipients():
    rec = {}
    with gzip.open(RECIP, "rt") as g:
        for l in g:
            d = json.loads(l)
            if d.get("uei"):
                rec[d["uei"]] = d
    return rec


def parse_naics(s):
    out = []
    for x in (s or "").split("~"):
        x = x.strip()
        if len(x) >= 6:
            out.append((x[:6], x[6:7] or None))
    return out


def iter_sam(zpath):
    outer = zipfile.ZipFile(zpath)
    ent = outer.infolist()[0]
    data = outer.read(ent)
    try:  # the monthly file is a zip inside the zip
        inner = zipfile.ZipFile(io.BytesIO(data))
        f = inner.open(inner.namelist()[0])
    except zipfile.BadZipFile:
        f = io.BytesIO(data)
    hdr = None
    for raw in f:
        line = raw.decode("utf-8", "replace").rstrip("\r\n")
        if line.startswith("BOF "):
            hdr = line
            yield "hdr", line
            continue
        if line.startswith("EOF "):
            yield "eof", line
            continue
        p = line.split("|")
        if len(p) >= 130:
            yield "row", p


def build_entity(p, rec):
    """Map one 142-field SAM public record (0-based index = layout column - 1). Points of contact are never read."""
    uei = p[0].strip()
    country = clean(p[21])
    structure = clean(p[27])
    sole = structure == "2J"
    naics = parse_naics(p[34])
    prim = clean(p[32])
    prim_flag = next((f for c, f in naics if c == prim), None)
    sba = []
    for x in (p[117] or "").split("~"):
        x = x.strip()
        if len(x) >= 2:
            sba.append(x[:2] + (":" + iso(x[2:10]) if iso(x[2:10]) else ""))
    r = rec.get(uei)
    e = {
        "uei": uei,
        "cage": clean(p[3]),
        "cages": [clean(p[3])] if clean(p[3]) else [],
        "_eft": clean(p[2]),  # EFT indicator (col 3): set on extra rows an entity has for other sites / payment locations
        "name": clean(p[11]),
        "dba": clean(p[12]),
        "parent_uei": r.get("parent_uei") if r else None,
        "parent_name": r.get("parent_name") if r else None,
        "street": clean(" ".join(x for x in (p[15].strip(), p[16].strip()) if x)),
        "city": clean(p[17]),
        "state": clean(p[18]) if country == "USA" else None,
        "zip5": p[19].strip()[:5] if country == "USA" and re.match(r"\d{5}", p[19].strip()) else None,
        "country": country,
        "url": clean(p[26]),
        "entity_structure": structure,
        "sole_proprietor": sole,
        "purpose_of_registration": clean(p[6]),
        "sam_status": clean(p[5]),
        "registered_initial": iso(p[7]),
        "registered_expires": iso(p[8]),
        "registered_updated": iso(p[9]),
        "entity_start_date": iso(p[24]),
        "business_types": [x for x in p[31].split("~") if x],
        "sba_certifications": sba,
        "primary_naics": prim,
        "primary_naics_small": prim_flag,
        "naics": [c for c, _ in naics],
        "evs_source": clean(p[121]),
        "in_usaspending": r is not None,
        "obligated_fy_total": r.get("obligated_fy_total") if r else None,
        "business_types_usaspending": r.get("business_types") if r else None,
        "source": "sam_public_extract",
    }
    core = {c for c, _ in naics} & CORE_NAICS
    e["industry_match"] = bool(
        e["sam_status"] == "A" and e["purpose_of_registration"] in ("Z2", "Z5")
        and (core or prim in PRIMARY_ONLY_NAICS or prim in CORE_NAICS))
    return e


def recipient_only(r):
    """A USAspending recipient with no SAM public record (opted out, expired >6 months, or foreign/legacy)."""
    return {
        "uei": r["uei"], "cage": None, "cages": [], "name": r.get("name"), "dba": None,
        "parent_uei": r.get("parent_uei"), "parent_name": r.get("parent_name"),
        "street": r.get("street"), "city": r.get("city"), "state": r.get("state"), "zip5": r.get("zip5"),
        "country": r.get("country"), "url": None, "entity_structure": None, "sole_proprietor": None,
        "purpose_of_registration": None, "sam_status": None, "registered_initial": None, "registered_expires": None,
        "registered_updated": None, "entity_start_date": None, "business_types": [], "sba_certifications": [],
        "primary_naics": r.get("top_naics"), "primary_naics_small": None, "naics": r.get("naics_list") or [],
        "evs_source": None, "in_usaspending": True, "obligated_fy_total": r.get("obligated_fy_total"),
        "business_types_usaspending": r.get("business_types"), "source": "usaspending_recipient_only",
        "industry_match": False,
    }


def fpds_lookup(uei, since="2025/10/01"):
    """Newest FPDS ATOM entry (by its <modified> stamp, last-modified window since FY2026) for a vendor UEI that carries a CAGE:
    CAGE, legal name and ultimate parent. The feed lists oldest actions first and pre-UEI actions have no CAGE, hence the window."""
    q = "VENDOR_UEI:%s LAST_MOD_DATE:[%s,%s]" % (uei, since, datetime.date.today().strftime("%Y/%m/%d"))
    xml = http(ATOM + urllib.parse.quote(q, safe=":[],/"), timeout=90)
    root = ET.fromstring(xml)

    def first(local, scope):
        for el in scope.iter():
            if el.tag.split("}")[-1] == local and (el.text or "").strip():
                return el.text.strip()
        return None
    best = None
    for entry in root:
        if entry.tag.split("}")[-1] != "entry":
            continue
        mod = None
        for ch in entry:
            if ch.tag.split("}")[-1] == "modified":
                mod = (ch.text or "").strip()
        cage = first("cageCode", entry)
        key = (1 if cage else 0, mod or "")
        if best is None or key > best[0]:
            best = (key, entry, mod)
    if best is None:
        return None
    entry = best[1]
    return {"uei": uei, "cage_fpds": first("cageCode", entry), "vendor_name_fpds": first("UEILegalBusinessName", entry),
            "ultimate_parent_uei_fpds": first("ultimateParentUEI", entry), "ultimate_parent_name_fpds": first("ultimateParentUEIName", entry),
            "signed_date_fpds": (first("signedDate", entry) or "")[:10] or None, "modified_fpds": best[2]}


def write_jsonl(path, rows):
    n = 0
    with gzip.open(path, "wt") as g:
        for r in rows:
            g.write(json.dumps(r, separators=(",", ":")) + "\n")
            n += 1
    return n


def refresh_entities(ents, rec, xcheck, given, surnames):
    """Bring parent, obligations and USAspending business types up to date from the usaspending_awards recipients table,
    keep the FPDS ATOM ultimate parent where USAspending has none, then flag individuals (individual / is_person).
    The record is kept as published: nothing is blanked for an individual."""
    fpds = {x["uei"]: (x["ultimate_parent_uei_fpds"], x["ultimate_parent_name_fpds"]) for x in xcheck if x.get("ultimate_parent_uei_fpds")}
    for e in ents:
        r = rec.get(e["uei"])
        if r:
            e["in_usaspending"] = True
            e["obligated_fy_total"] = r.get("obligated_fy_total")
            e["business_types_usaspending"] = r.get("business_types")
        e["parent_uei"], e["parent_name"], e["parent_source"] = None, None, None
        if r and r.get("parent_uei"):
            e["parent_uei"], e["parent_name"] = r["parent_uei"], r.get("parent_name")
            e["parent_source"] = "usaspending_recipient_profile" if r.get("parent_source") in (None, "usaspending_recipient_profile") else r["parent_source"]
        elif e["uei"] in fpds:
            e["parent_uei"], e["parent_name"] = fpds[e["uei"]]
            e["parent_source"] = "fpds_atom_ultimate_parent"
        basis = person_basis(e.get("name"), e.get("entity_structure"), e.get("business_types_usaspending"), given, surnames, e.get("country"))
        e["is_person"] = bool(basis)
        e["is_person_basis"] = basis
        e["individual"] = 1 if basis else 0
        e["individual_basis"] = basis


def finish(ents, xcheck, cnt, rec, fname, zbytes, zsha, hdr, extract_retrieved, fpds_n, fpds_rows_source):
    """Refresh derived fields, write the stage tables, the web file and the provenance file."""
    today = datetime.date.today().isoformat()
    given, surnames = load_given_names(FAA_AIRCRAFT)
    log("name lists: %d given names, %d surnames" % (len(given), len(surnames)))
    refresh_entities(ents, rec, xcheck, given, surnames)
    ind_by_uei = {e["uei"]: e["individual"] for e in ents}
    for x in xcheck:
        x["individual"] = ind_by_uei.get(x["uei"], 0)
    n_rec = len(rec)
    n_ent = write_jsonl(os.path.join(STAGE, "entities.jsonl.gz"), ents)
    n_x = write_jsonl(os.path.join(STAGE, "fpds_xcheck.jsonl.gz"), xcheck)

    # ---- web file: counts by business type, SBA certification and state, plus the top recipients
    def pop_rows(name, rows):
        out = []
        bt, st, sba, struct = collections.Counter(), collections.Counter(), collections.Counter(), collections.Counter()
        for e in rows:
            for b in e["business_types"]:
                bt[b] += 1
            for s in e["sba_certifications"]:
                sba[s[:2]] += 1
            if e["state"]:
                st[e["state"]] += 1
            if e["entity_structure"]:
                struct[e["entity_structure"]] += 1
        out.append([name, "total", "all", "Entities (individuals and sole proprietors included)", len(rows)])
        out.append([name, "individual", "1", "Individuals and sole proprietors (individual=1)",
                    sum(e["individual"] for e in rows)])
        for k, v in sorted(bt.items(), key=lambda x: -x[1]):
            out.append([name, "business_type", k, BUSINESS_TYPES.get(k), v])
        for k, v in sorted(sba.items(), key=lambda x: -x[1]):
            out.append([name, "sba_certification", k, SBA_TYPES.get(k), v])
        for k, v in sorted(struct.items(), key=lambda x: -x[1]):
            out.append([name, "entity_structure", k, STRUCTURES.get(k), v])
        for k, v in sorted(st.items(), key=lambda x: -x[1]):
            out.append([name, "state", k, None, v])
        return out
    ind = [e for e in ents if e["industry_match"]]
    rcp = [e for e in ents if e["in_usaspending"] and e["source"] == "sam_public_extract"]
    rows = pop_rows("aero_defense_registrants", ind) + pop_rows("usaspending_recipients", rcp)
    topr = sorted([e for e in rcp if e["evs_source"] != "D&B"], key=lambda e: -(e["obligated_fy_total"] or 0))[:300]
    web = {
        "dataset": DS, "title": "Federal contractor registrations (SAM.gov public extract) in aerospace and defense NAICS, and USAspending recipients",
        "source_url": "https://sam.gov/data-services/Entity%20Registration/Public%20V2", "retrieved": extract_retrieved,
        "source_as_of": iso(re.search(r"(\d{8})\.ZIP$", fname, re.I).group(1)),
        "note": ("aero_defense_registrants = active SAM registrations for all awards with any of NAICS 336411-336415, 336419, 334511, 334220, 488190, 811310, "
                 "or primary NAICS 541330 / 541715. usaspending_recipients = recipients in usaspending_awards that have a SAM public record. "
                 "Individuals and sole proprietors are included in the counts and in top_recipients as published; individual = 1 marks them (SAM structure 2J, USAspending sole-proprietorship category, or a person-shaped name), and the 'individual' rows give their count. "
                 "parent_uei/parent_name = ultimate parent from USAspending's recipient profile or FPDS (the SAM extract has no hierarchy); blank = none listed or not fetched. Business type codes decoded only where the extract layout defines them. "
                 "top_recipients = the 300 recipients with the largest FY2024-FY2027 obligations; records whose name and address come from D&B are left out."),
        "cols": ["population", "dimension", "key", "label", "entities"], "rows": rows,
        "top_recipients": {"cols": ["uei", "cage", "name", "parent_uei", "parent_name", "city", "state", "primary_naics", "business_types", "obligated_fy_total",
                                    "individual"],
                           "rows": [[e["uei"], e["cage"], e["name"], e["parent_uei"], e["parent_name"], e["city"], e["state"], e["primary_naics"],
                                     e["business_types"], e["obligated_fy_total"], e["individual"]] for e in topr]},
    }
    wpath = os.path.join(ROOT, "web", DS + ".json")
    with open(wpath, "w") as f:
        json.dump(web, f, separators=(",", ":"))
    log("web bytes", os.path.getsize(wpath))

    counts = {
        "sam_records_in_extract": cnt["rows_source"], "sam_status_active": cnt["status_A"], "sam_status_expired": cnt["status_E"],
        "extra_eft_rows_merged": cnt["extra_eft_rows_merged"],
        "entities_with_several_cages": sum(1 for e in ents if len(e["cages"]) > 1), "usaspending_recipients": n_rec,
        "usaspending_recipients_with_sam_record": sum(1 for e in ents if e["in_usaspending"] and e["source"] == "sam_public_extract"), "usaspending_recipient_only": sum(1 for e in ents if e["source"] == "usaspending_recipient_only"),
        "industry_match": sum(1 for e in ents if e["industry_match"]),
        "industry_match_and_recipient": sum(1 for e in ents if e["industry_match"] and e["in_usaspending"]),
        "with_cage": sum(1 for e in ents if e["cage"]), "cage_from_fpds": sum(1 for e in ents if e.get("cage_source") == "fpds_atom"),
        "with_parent_uei": sum(1 for e in ents if e["parent_uei"]),
        "with_parent_uei_by_source": dict(collections.Counter(e.get("parent_source") for e in ents if e["parent_uei"])),
        "sole_proprietors": sum(1 for e in ents if e["sole_proprietor"]),
        "is_person": sum(1 for e in ents if e["is_person"]),
        "is_person_by_basis": dict(collections.Counter(e["is_person_basis"] for e in ents if e["is_person"])),
        "individual_rows": sum(e["individual"] for e in ents),
        "evs_source_dnb": sum(1 for e in ents if e["evs_source"] == "D&B"),
        "fpds_cage_compared": sum(1 for x in xcheck if x["cage_match"] is not None), "fpds_cage_agree": sum(1 for x in xcheck if x["cage_match"]), "fpds_cage_in_sam_cages": sum(1 for x in xcheck if x["cage_in_sam_cages"]),
    }
    log("counts", counts)
    prov = {
        "dataset": DS,
        "title": "Federal contractor entity identifiers: SAM.gov public entity registrations, FPDS cross-check, USAspending recipients",
        "publisher": "General Services Administration (SAM.gov Entity Registration; FPDS-NG); U.S. Treasury (USAspending.gov)",
        "sources": [
            {"url": "https://sam.gov/data-services/Entity%20Registration/Public%20V2", "file": fname, "retrieved": extract_retrieved, "bytes": zbytes,
             "sha256": zsha, "source_as_of": web["source_as_of"],
             "hash_note": "monthly public extract (zip containing a zip containing one pipe-delimited .dat); header says: " + (hdr or "")},
            {"url": "https://open.gsa.gov/api/sam-entity-extracts-api/v1/SAM%20Master%20Extract%20Mapping%20v6.0%20Public%20File%20V2%20Layout.xlsx",
             "file": "SAM Master Extract Mapping v6.0 Public File V2 Layout.xlsx", "retrieved": today, "bytes": None, "sha256": None, "source_as_of": None},
            {"url": "https://www.fpds.gov/ezsearch/FEEDS/ATOM?FEEDNAME=PUBLIC&q=VENDOR_UEI:<uei>", "file": "GET one page per top-%d recipient" % fpds_n,
             "retrieved": extract_retrieved, "bytes": None, "sha256": None, "source_as_of": None},
            {"url": "stage/usaspending_awards/recipients.jsonl.gz", "file": "recipient list, parent UEIs, obligations", "retrieved": today,
             "bytes": None, "sha256": None, "source_as_of": None},
        ],
        "licence": ("SAM.gov public entity data is released as public information available under FOIA (extract documentation, https://open.gsa.gov/api/sam-entity-extracts-api/). "
                    "Records whose EVS source is D&B (last updated before 2022-04-04) carry Dun & Bradstreet's limited licence: written attribution to D&B and no bulk use "
                    "of D&B Open Data (legal name and address) as a substitute for D&B's product; such records are flagged evs_source=D&B and kept out of the web file. "
                    "FPDS-NG and USAspending are US federal data with no key and no stated attribution requirement (USAspending repository licence CC0-1.0)."),
        "refresh": "SAM public monthly extract is produced on the first Sunday of each month (file dated that day; this one 20261206 was posted on a Monday Dec 7). Rebuild monthly. FPDS ATOM is near real time but announced for retirement in FY 2026.",
        "filters": ("Kept: (a) every SAM public record whose UEI is a recipient in usaspending_awards (any status, active or expired in the last 6 months); "
                    "(b) every active (SAM extract code A) registration for all awards (purpose Z2 or Z5) with any NAICS in %s or primary NAICS in %s. "
                    "USAspending recipients with no SAM public record are kept with source=usaspending_recipient_only. "
                    "Individuals and sole proprietors are kept as published with every field (name, DBA, street, city, ZIP, URL), flagged individual=1 (entity structure 2J, USAspending sole-proprietorship category, or a person-shaped name with no business word). "
                    "Points of contact, mailing address, fiscal-year-end, credit-card flag, EFT indicator, debt and exclusion flags are never read." %
                    (sorted(CORE_NAICS), sorted(PRIMARY_ONLY_NAICS))),
        "tables": {
            "entities": {"rows_source": cnt["rows_source"], "rows_kept": n_ent, "counts": counts, "fields": {
                "uei": "Unique Entity ID (extract column 1)", "cage": "CAGE code (col 4) of the main row (else the first CAGE on the UEI's extra EFT-indicator rows); from FPDS ATOM when cage_source=fpds_atom",
                "cages": "every CAGE published for the UEI across its main and EFT-indicator rows (col 4), in file order",
                "name": "legal business name (col 12)", "dba": "DBA name (col 13)", "parent_uei": "ultimate parent UEI from the USAspending recipient profile (usaspending_awards recipients; top 1000 recipients and every recipient with at least 1 million USD obligated) or the FPDS ATOM cross-check; null when none is listed or not fetched (SAM's own hierarchy is FOUO and not in the public extract)",
                "parent_source": "usaspending_recipient_profile or fpds_atom_ultimate_parent; null when parent_uei is null",
                "parent_name": "parent legal name, same source", "street": "physical address lines 1 and 2 (cols 16-17)", "city": "col 18", "state": "col 19, US only",
                "zip5": "col 20 first five digits, US only", "country": "col 22 (ISO-3 code)", "url": "entity website (col 27)",
                "entity_structure": "col 28: 2J sole proprietorship, 2K partnership, 2L corporate not tax exempt, 8H corporate tax exempt, 2A US government, CY foreign government, X6 international organization, ZZ other",
                "sole_proprietor": "true when entity_structure is 2J",
                "is_person": ("derived: true when the entity is an individual or sole proprietor: SAM entity structure 2J, USAspending business categories "
                              "sole proprietorship/individual, or a person-shaped legal name with no business word (US records; person_name_basis in the script: "
                              "a middle initial beside two longer words, or words that are common given names/surnames counted from the FAA registry's individual "
                              "registrants). Kept for code that reads it; same test as individual. Rows are kept as published"),
                "individual": "1 when is_person is true (individual or sole proprietor), else 0; the row keeps every published field either way",
                "individual_basis": "same as is_person_basis",
                "is_person_basis": "which rule set is_person: sam_sole_proprietorship, usaspending_sole_proprietorship, person_name_initial, person_name_given_name or person_name_given_first; null otherwise", "purpose_of_registration": "col 7: Z1 federal assistance, Z2 all awards, Z3 IGT only, Z4, Z5",
                "sam_status": "col 6: A active, E expired (kept 6 months)", "registered_initial": "col 8", "registered_expires": "col 9", "registered_updated": "col 10",
                "entity_start_date": "col 25", "business_types": "col 32 codes, ~ separated (decode via BUSINESS_TYPES in the script; examples 8W woman-owned small, QF SDVOSB, MF manufacturer)",
                "sba_certifications": "col 118 codes with SBA expiry date as CODE:YYYY-MM-DD; A6 = 8(a) participant, XX = HUBZone",
                "primary_naics": "col 33", "primary_naics_small": "small-business flag (Y/N/E) the entity gave for its primary NAICS (col 35)",
                "naics": "all NAICS codes registered (col 35, six digits)", "evs_source": "col 122: E&Y, D&B or null", "in_usaspending": "UEI is a recipient in usaspending_awards",
                "obligated_fy_total": "USD obligated to this recipient FY2024 to date, from usaspending_awards recipients", "business_types_usaspending": "USAspending business category names",
                "source": "sam_public_extract or usaspending_recipient_only", "industry_match": "meets filter (b)", "cage_source": "present only when cage came from FPDS ATOM"}},
            "fpds_xcheck": {"rows_source": fpds_rows_source, "rows_kept": n_x, "fields": {
                "uei": "recipient UEI", "cage_fpds": "cageCode in the newest FPDS ATOM entry (modified since 2025-10-01) for that vendor UEI", "cage_sam": "CAGE in SAM public extract",
                "cage_match": "true/false when both present (FPDS CAGE equals the SAM main-row CAGE)", "cage_in_sam_cages": "true/false: FPDS CAGE is any of the UEI's SAM CAGEs", "ultimate_parent_uei_fpds": "ultimateParentUEI of that award", "ultimate_parent_name_fpds": "its name",
                "vendor_name_fpds": "UEILegalBusinessName", "signed_date_fpds": "signed date of that action",
                "name_usaspending": "recipient name in usaspending_awards",
                "individual": "individual flag of the entity row with this UEI (0 when there is none)", "parent_uei_usaspending": "parent UEI in usaspending_awards when the cross-check ran (then filled for the top 1000 recipients only)", "modified_fpds": "FPDS last-modified stamp of the entry used (newest entry with a CAGE, modified since 2025-10-01)"}}},
        "keys": ["uei", "cage", "cages", "name", "dba", "parent_uei", "street", "city", "state", "zip5", "naics"],
        "person_rule": ("Rows are kept as published and flagged, never dropped or blanked (owner decision 2026-12-09). "
                        "individual = 1 (and is_person true, kept for code that reads it) when SAM entity structure is "
                        "2J (sole proprietorship), the USAspending business categories say sole proprietorship or "
                        "individual, or the legal name reads as a person's name under person_name_basis (US records, no "
                        "business word; a middle initial, or common given names / surnames counted from the FAA "
                        "registry's individual registrants); individual_basis gives the reason. Points of contact are "
                        "never read for any record."),
        "person_rows_dropped": 0,
        "individual_rows": {"entities": counts["individual_rows"], "fpds_xcheck": sum(x["individual"] for x in xcheck),
                            "web_top_recipients": sum(e["individual"] for e in topr)},
        "individual_basis_counts": counts["is_person_by_basis"],
        "gaps": [
            ("Includes sole proprietors and individual registrants as published: their legal name, DBA, physical street, "
             "city, ZIP and website are staged as SAM releases them and they are counted and listed in the web file, "
             "flagged individual=1 (owner decision 2026-12-09). usaspending_recipient_only rows carry the address the "
             "usaspending_awards stage gives, which that fetcher may still mask for individuals. Filter individual=0 for "
             "organisations only."),
            ("The SAM public monthly extract used here needs no key and no login: it is fetched through the public download endpoint behind the "
             "SAM.gov Data Services page (sam.gov/data-services, Entity Registration > Public V2). What does need a key (a SAM.gov Public API Key, "
             "free with a SAM.gov account): the Entity Management API (api.sam.gov/entity-information/v1..v4), the documented Entity Extracts "
             "Download API (api.sam.gov/data-services/v1/extracts), the Get Opportunities API and the Contract Awards API (published limits, "
             "open.gsa.gov/api/entity-api: 10 requests/day for a personal key with no SAM role; 1,000/day with a role or a non-federal system "
             "account). None of these is used: the public extract carries the same public entity fields."),
            ("SAM entity hierarchy (parent/child), points of contact (emails, phones) and other FOUO fields need a federal system account and are "
             "not in the public extract. parent_uei is taken from usaspending_awards (USAspending recipient profiles: top 1000 recipients and every "
             "recipient with at least 1 million USD obligated) and the FPDS ATOM cross-check: %d of %d entities have one."
             % (counts["with_parent_uei"], len(ents))),
            ("individual / is_person use SAM entity structure 2J, USAspending business categories (only where a recipient profile was fetched) and a "
             "name-shape test; an individual registered under a name with a business word, or a name outside the common given-name/surname lists, "
             "can still be missed. %d entities are flagged (%s)." % (counts["is_person"], counts["is_person_by_basis"])),
            "SAM.gov Contract Awards API (api.sam.gov/contract-awards/v1/search, replaces the FPDS ATOM feed) needs a key; FPDS ATOM was still answering on 2026-12-08 but is announced for retirement.",
            "Opted-out (no public display) entities are not in the public extract; registrations expired more than 6 months are dropped from it.",
            "Business type codes JS and JV (about 24k records) and SBA codes A9, A0 and JT are not described in the layout workbook, so they are carried as raw codes without a label.",
            "DUNS numbers are not in the extract (retired); exclusion/debarment flag deliberately not carried.",
            "The extract repeats a UEI on extra rows, one per EFT indicator (other sites / payment locations), each with its own CAGE or none. The build keeps one row per UEI (the main row with a blank EFT indicator) and merges every CAGE into cages (counts: extra_eft_rows_merged, entities_with_several_cages).",
            "A few SAM records carry a state that contradicts their ZIP code and city (e.g. a Virginia ZIP with state DC); they are copied as published, so name+city+state joins can miss or mis-join them.",
            "The download route used (the SAM.gov Data Services page's public download endpoint) is not the documented API route; if SAM.gov closes it, the documented route needs a SAM.gov Public API Key (api.sam.gov/data-services/v1/extracts)."],
        "script": "data/public/fetch/sam_fpds_entities.py",
    }
    with open(os.path.join(ROOT, "provenance", DS + ".json"), "w") as f:
        json.dump(prov, f, indent=1)


def restage(a):
    """--from-stage: rebuild derived fields and outputs from the stage tables; source facts come from the last provenance."""
    with open(os.path.join(ROOT, "provenance", DS + ".json")) as f:
        prov = json.load(f)
    s0 = prov["sources"][0]
    hdr = (s0.get("hash_note") or "").split("header says: ", 1)[-1] or None
    c = prov["tables"]["entities"]["counts"]
    cnt = collections.Counter({"rows_source": prov["tables"]["entities"]["rows_source"], "status_A": c["sam_status_active"],
                               "status_E": c["sam_status_expired"], "extra_eft_rows_merged": c["extra_eft_rows_merged"]})
    m = re.search(r"top-(\d+)", prov["sources"][2]["file"])
    ents = []
    with gzip.open(os.path.join(STAGE, "entities.jsonl.gz"), "rt") as g:
        for l in g:
            ents.append(json.loads(l))
    xcheck = []
    with gzip.open(os.path.join(STAGE, "fpds_xcheck.jsonl.gz"), "rt") as g:
        for l in g:
            xcheck.append(json.loads(l))
    rec = load_recipients()
    for x in xcheck:
        r = rec.get(x["uei"]) or {}
        x["parent_uei_usaspending"] = r.get("parent_uei")
    log("restage from stage: entities", len(ents), "xcheck", len(xcheck), "recipients", len(rec))
    finish(ents, xcheck, cnt, rec, s0["file"], s0["bytes"], s0["sha256"], hdr, s0["retrieved"],
           int(m.group(1)) if m else len(xcheck), prov["tables"]["fpds_xcheck"]["rows_source"])
    log("done (from stage)")


def main():
    global RAW, STAGE, RECIP
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--raw-dir", default=RAW, help="where the monthly zip is downloaded (default %(default)s)")
    ap.add_argument("--stage-dir", default=STAGE, help="where the stage tables are written (default %(default)s)")
    ap.add_argument("--recipients", default=RECIP, help="usaspending_awards recipients stage table (default %(default)s)")
    ap.add_argument("--fpds-n", type=int, default=150, help="top-N recipients to cross-check in the FPDS ATOM feed (0 skips)")
    ap.add_argument("--keep-raw", action="store_true", help="keep the raw zip after the build")
    ap.add_argument("--skip-download", action="store_true", help="reuse the zip already in --raw-dir")
    ap.add_argument("--from-stage", action="store_true",
                    help="no download: re-derive parents, obligations, is_person, the web file and provenance from the stage "
                         "tables already built from the current extract (and the current usaspending_awards recipients)")
    a = ap.parse_args()
    RAW, STAGE, RECIP = a.raw_dir, a.stage_dir, a.recipients
    for d in (RAW, STAGE, os.path.join(ROOT, "web"), os.path.join(ROOT, "provenance")):
        os.makedirs(d, exist_ok=True)
    today = datetime.date.today().isoformat()
    if a.from_stage:
        return restage(a)

    fname, modified = latest_extract()
    zpath = os.path.join(RAW, fname)
    if not a.skip_download:
        log("downloading", fname)
        download(fname, zpath)
    h = hashlib.sha256()
    with open(zpath, "rb") as f:
        for b in iter(lambda: f.read(1 << 20), b""):
            h.update(b)
    zbytes = os.path.getsize(zpath)

    rec = load_recipients()
    log("recipients", len(rec))
    kept, hdr = {}, None
    cnt = collections.Counter()
    for kind, p in iter_sam(zpath):
        if kind == "hdr":
            hdr = p
            continue
        if kind == "eof":
            continue
        cnt["rows_source"] += 1
        e = build_entity(p, rec)
        cnt["status_" + str(e["sam_status"])] += 1
        if e["uei"] in rec or e["industry_match"]:
            old = kept.get(e["uei"])
            if old is not None:
                # The extract carries extra rows for one UEI, one per EFT indicator (other sites / payment locations), each with
                # its own CAGE or none. Keep the main row (blank EFT indicator; else the most recently updated) and merge all CAGEs.
                cnt["extra_eft_rows_merged"] += 1
                old_main = old["_eft"] is None
                new_main = e["_eft"] is None
                take_new = (new_main and not old_main) or (new_main == old_main and (e["registered_updated"] or "") > (old["registered_updated"] or ""))
                base, other = (e, old) if take_new else (old, e)
                base["cages"] = list(dict.fromkeys(base["cages"] + other["cages"]))
                base["cage"] = base["cage"] or (base["cages"][0] if base["cages"] else None)
                e = base
            kept[e["uei"]] = e
    ents = list(kept.values())
    for e in ents:
        e.pop("_eft", None)
    matched = sum(1 for e in ents if e["in_usaspending"])
    for u, r in rec.items():
        if u not in kept:
            ents.append(recipient_only(r))
    log("entities kept", len(ents), "recipients matched in SAM", matched)

    # FPDS ATOM cross-check for the top-N recipients by obligations
    top = sorted(rec.values(), key=lambda r: -(r.get("obligated_fy_total") or 0))[: a.fpds_n]
    by_uei = {e["uei"]: e for e in ents}
    xcheck = []
    for r in top:
        try:
            x = fpds_lookup(r["uei"])
        except Exception as ex:  # noqa
            x = None
            log("fpds fail", r["uei"], type(ex).__name__)
        time.sleep(0.6)
        if not x:
            continue
        e = by_uei.get(r["uei"], {})
        x["cage_sam"] = e.get("cage")
        x["cage_match"] = (x["cage_fpds"] == e.get("cage")) if (x["cage_fpds"] and e.get("cage")) else None
        x["cage_in_sam_cages"] = (x["cage_fpds"] in (e.get("cages") or [])) if (x["cage_fpds"] and e.get("cages")) else None
        x["name_usaspending"] = r.get("name")
        x["parent_uei_usaspending"] = r.get("parent_uei")
        xcheck.append(x)
        if e and not e.get("cage") and x["cage_fpds"]:
            e["cage"] = x["cage_fpds"]
            e["cage_source"] = "fpds_atom"
        if e and not e.get("parent_uei") and x["ultimate_parent_uei_fpds"]:
            e["parent_uei"], e["parent_name"] = x["ultimate_parent_uei_fpds"], x["ultimate_parent_name_fpds"]
    log("fpds rows", len(xcheck))

    finish(ents, xcheck, cnt, rec, fname, zbytes, h.hexdigest(), hdr, today, a.fpds_n, len(top))
    if not a.keep_raw:
        os.remove(zpath)
        log("deleted raw", zpath)
    log("done", dict(cnt))


if __name__ == "__main__":
    main()
