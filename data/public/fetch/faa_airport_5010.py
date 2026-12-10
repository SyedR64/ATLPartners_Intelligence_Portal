#!/usr/bin/env python3
"""FAA ADIP 5010 airport master records -> ATL public-data layer (dataset id: faa_airport_5010).

Source (Federal Aviation Administration, Airport Data and Information Portal, free public download, no key or login)
    https://adip.faa.gov/publishedAirports/all-airport-data.xlsx  (about 17 MB; landing https://adip.faa.gov/agis/public/)
    One workbook with four sheets: Airports, Runways, Airport Remarks, Airport Schedules. Only the Airports sheet
    (one row per landing facility, 106 columns) is read; it is found by name through xl/workbook.xml and its rels.
    The workbook is parsed with zipfile + xml.etree (iterparse), never extracted. Dates are Excel serial numbers
    (1900 date system) and are converted to ISO dates.

What is staged (table airports, one row per facility)
    Identity and place: site_no / site_id, faa_id (Loc Id), icao_id, name, facility_type, city, county, state,
    faa_region, ado, lat, lon, elevation_ft, land_area_acres, distance/direction from the city centre.
    Status: ownership (PU/PR/MA/MN/MR/CG), use (PU/PR), status (O/CI/CP), activation_date, effective date (as_of),
    last 5010 inspection date, FAR 139 certification class and month, NPIAS hub and role, federal agreements code.
    Services: fuel_types (list), jet_grades, sells_jet_fuel, fuel_available flag, airframe and powerplant repair,
    bottled and bulk oxygen, transient storage, other services (codes), tower (ATCT), customs, military joint use,
    medical use, landing fee.
    Based aircraft and annual operations columns (single, multi, jet, helicopters, gliders, military, ultralights;
    commercial, commuter, air taxi, GA local, GA itinerant, military; operations date) are read and staged, but
    the current workbook leaves every one of them blank (the FAA stopped publishing them in NASR as well). The
    script counts populated values per column and writes the counts to provenance.

Staged owner text
    owner = the Owner column as published (the registered owner's name, including individuals). Owner Address, Owner
    City/State/Zip, Owner Phone, Manager, Manager Address, Manager City/State/Zip, Manager Phone, FSS phone numbers
    and radio frequencies are not read into the stage table (for any facility).

Scope filters (non-person)
    1. Name blank or redacted -> dropped.
    2. Facilities outside the US (no State Id and no US-territory code) -> dropped.
    Every facility type (airport, heliport, seaplane base, gliderport, ultralight, balloonport) and every status
    (operational, closed indefinitely, closed permanently) is kept.

Individual flag (rows are kept and flagged, never dropped or blanked)
    individual = 1 and individual_basis = the reason when either test below says the registrant is a person:
    a. Private-use facilities (Use = PR) that are privately owned (Ownership = PR) whose owner text carries no
       organisation word (shared BUSINESS_WORDS + legal forms + a short list of public-body and institution words
       below), or a personal-trust/estate word without a legal form: owner blank, owner reads as a person's name
       (shared screen sam_fpds_entities.person_name_basis), personal trust/estate, or no organisation word at all.
    b. Facility name screen: the shared person_name_basis test on the name of a privately owned facility
       (Ownership PR), except names that carry an aviation-facility or geographic word (MUNI, FLD, MEML, RGNL, INTL,
       AIRPORT, LAKE, ISLAND ...), which are place names. Facilities owned by a public body or the military are not
       screened (individual = 0).
    The owner test is applied first; its reason wins when both fire.

Filter to the sectors
    Every facility is an aviation landing facility (airport operations, NAICS 4881 in the layer's sector list), so
    every US facility is kept. The source gives no NAICS code and none is stored.

Matching
    name_key = resolve.nm(facility name); match = 'name_state' when "<name_key>|<state>" is in the layer's entity
    keys, else null. The facility has no UEI, DOT, CAGE or ZIP, so no other key type can match.
    Join to faa_airports_fuel on faa_id (= NASR ARPT_ID) or site_no (= NASR SITE_NO).

Web file
    Public-use (Use = PU), operational (status O) US facilities whose fuel types list a jet grade (A, A+, A++, A++10,
    A1, A1+, B, B+, J), ranked by FAA TAF annual operations taken from the faa_airports_fuel stage table (joined on
    faa_id), because the 5010 operations columns are empty; facilities with no TAF row follow, ordered by state then
    name. Top 1,000. No owner/manager data; carries the individual flag.

Outputs
    <stage-dir>/airports.jsonl.gz   (default ~/ATL/public-data-cache/stage/faa_airport_5010)
    data/public/provenance/faa_airport_5010.json
    data/public/web/faa_airport_5010.json   (<= 1 MB)
    Raw download to <raw-dir> (default ~/ATL/public-data-cache/raw/faa_airport_5010), deleted at the end unless
    --keep-raw is given. The workbook is an xlsx (already zip-compressed), so it is kept as downloaded.

Usage
    python3 data/public/fetch/faa_airport_5010.py [--raw-dir DIR] [--stage-dir DIR] [--no-download] [--keep-raw]
                                                  [--retrieved YYYY-MM-DD]

Python 3.9, standard library only.
"""

import argparse
import collections
import datetime
import gzip
import hashlib
import json
import os
import re
import shutil
import sys
import time
import urllib.request
import zipfile
import xml.etree.ElementTree as ET

DATASET = "faa_airport_5010"
TITLE = "FAA 5010 airport master records (ADIP all-airport workbook)"
PUBLISHER = "Federal Aviation Administration, Office of Airports (ADIP)"
USER_AGENT = "ATL-public-data/1.0"
SOURCE_URL = "https://adip.faa.gov/publishedAirports/all-airport-data.xlsx"
LANDING_URL = "https://adip.faa.gov/agis/public/"
TERMS_URL = "https://www.faa.gov/web_policies"
SHEET_NAME = "Airports"

HERE = os.path.dirname(os.path.abspath(__file__))
REPO_ROOT = os.path.abspath(os.path.join(HERE, "..", "..", ".."))
CACHE = os.path.expanduser("~/ATL/public-data-cache")
DEFAULT_RAW = os.path.join(CACHE, "raw", DATASET)
DEFAULT_STAGE = os.path.join(CACHE, "stage", DATASET)
ENTITY_KEYS = os.path.join(CACHE, "entity_keys.json.gz")
FAA_REGISTRY_STAGE = os.path.join(CACHE, "stage", "faa_registry", "aircraft.jsonl.gz")
FUEL_STAGE = os.path.join(CACHE, "stage", "faa_airports_fuel", "airports.jsonl.gz")
PROV_PATH = os.path.join(REPO_ROOT, "data", "public", "provenance", DATASET + ".json")
WEB_PATH = os.path.join(REPO_ROOT, "data", "public", "web", DATASET + ".json")
WEB_MAX_BYTES = 1024 * 1024
WEB_TOP_N = 1000

sys.path.insert(0, HERE)
import sam_fpds_entities as shared  # noqa: E402  (shared person-name screen)
import resolve  # noqa: E402  (resolve.nm: normalised matching name)

JET_GRADES = ["A", "A+", "A++", "A++10", "A1", "A1+", "B", "B+", "J"]
MILITARY_JET_GRADES = ["J4", "J5", "J8", "J8+10"]
US_TERRITORY_CODES = {"PR", "VI", "GU", "AS", "MP"}

OWNERSHIP = {"PU": "public", "PR": "private", "MA": "US Air Force", "MN": "US Navy", "MR": "US Army",
             "CG": "US Coast Guard"}
USE = {"PU": "public use", "PR": "private use"}
STATUS = {"O": "operational", "CI": "closed indefinitely", "CP": "closed permanently"}
OTHER_SERVICES = {"AFRT": "air freight", "AGRI": "crop dusting", "AMB": "air ambulance", "AVNCS": "avionics",
                  "BCHGR": "beaching gear", "CARGO": "cargo handling", "CHTR": "charter", "GLD": "glider service",
                  "INSTR": "pilot instruction", "PAJA": "parachute jump activity", "RNTL": "aircraft rental",
                  "SALES": "aircraft sales", "SURV": "annual surveying", "TOW": "glider towing"}

# Owner words that mark a public body or institution, on top of the shared BUSINESS_WORDS and legal forms.
OWNER_ORG_EXTRA = set("""
TOWN TOWNSHIP VILLAGE BOROUGH PARISH PORT PORTS AIRPORT AIRPORTS AIRPARK SHERIFF POLICE FIRE RESCUE EMS DEPT
COMMONWEALTH TRIBE TRIBAL NATION NATIONS RESERVATION PARK PARKS FOREST WILDLIFE REFUGE MUSEUM CAMP RESORT LODGE
HOTEL CASINO MEDICINE CHILDRENS REGIONAL MEMORIAL HOMEOWNERS OWNERS POA HOA ESTATES UTILITY UTILITIES PIPELINE
RAILROAD RAILWAY MINING MINES LUMBER TIMBER PAPER CHEMICAL CHEMICALS PETROLEUM REFINING EXPLORATION PRODUCTION
TELEVISION BROADCASTING NEWS RADIO STATION HOSPITALS MEDICAL CTR HOSP UNIV ASSN CORP INC LLC CO LTD
""".split())
# Words that, without a legal form, mark a personal trust or estate (an individual's holding).
PERSONAL_WORDS = {"LIVING", "REVOCABLE", "IRREVOCABLE", "FAMILY", "ESTATE", "TRUSTEE", "TRUSTEES", "TTEE", "ETAL",
                  "ETUX", "HEIRS"}
LEGAL_FORMS = {"INC", "INCORPORATED", "LLC", "LLLP", "LLP", "LP", "LTD", "LIMITED", "CORP", "CORPORATION", "CO",
               "COMPANY", "PLLC", "PC", "PA", "LC"}
# Facility-name words that make a name a place name rather than a person's name.
FACILITY_WORDS = set("""
AIRPORT ARPT AIRPORTS FLD FIELD MUNI MUNICIPAL MEML MEMORIAL RGNL REGIONAL INTL INTERNATIONAL AIRPARK AIRSTRIP STRIP
AIRFIELD HELIPORT HELIPAD HELISTOP HELIPORTS SEAPLANE SPB BASE LANDING STOL AFB AAF NAS ANGB ARB AHP CO COUNTY CNTY
EXEC EXECUTIVE TRANSPORT FLYING AERODROME GLIDERPORT BALLOONPORT ULTRALIGHT FLIGHTPARK
LAKE LAKES ISLAND ISLANDS BAY RIVER CREEK MOUNTAIN MOUNTAINS MTN VALLEY PARK LAGOON HARBOR HARBOUR SPRINGS SPRING
PORT POINT PT CAPE SOUND INLET BEACH HILL HILLS RIDGE MESA CANYON FALLS PRAIRIE MEADOWS MEADOW FOREST WOODS GROVE
ST SAN SANTA FORT FT MOUNT MT NORTH SOUTH EAST WEST NEW CITY TOWN VILLAGE JUNCTION CROSSING
""".split())
REDACTED_RE = re.compile(r"^(REDACTED|WITHHELD|PRIVATE|N/?A|NONE|UNKNOWN|\*+|-+|X+)$", re.I)


# --- small helpers -------------------------------------------------------------------------------
def log(msg):
    print("[%s] %s" % (DATASET, msg), flush=True)


def s(v):
    if v is None:
        return None
    v = str(v).strip()
    return v or None


def num(v):
    v = s(v)
    if v is None:
        return None
    try:
        f = float(v.replace(",", ""))
    except ValueError:
        return None
    return int(f) if f == int(f) else f


def excel_date(v):
    """Excel serial (1900 system, as written by Apache POI) -> ISO date; None when blank or unparsable."""
    n = num(v)
    if n is None:
        return None
    if isinstance(n, (int, float)) and 1 < n < 80000:
        return (datetime.date(1899, 12, 30) + datetime.timedelta(days=int(n))).isoformat()
    return None


def code_list(v):
    v = s(v)
    if not v:
        return []
    return [t for t in re.split(r"[\s,]+", v) if t]


def yn(v):
    v = s(v)
    if v is None:
        return None
    v = v.upper()
    if v.startswith("Y"):
        return True
    if v.startswith("N"):
        return False
    return None


def none_if_none(v):
    """'NONE' is a published value (no service) and is kept; blank -> None."""
    return s(v)


def toks(text):
    return set(t for t in re.split(r"[^\w]+", (text or "").upper().replace(".", "").replace("'", "")) if t)


def sha_of(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return os.path.getsize(path), h.hexdigest()


def download(url, dest):
    tmp = dest + ".part"
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    with urllib.request.urlopen(req, timeout=300) as r, open(tmp, "wb") as f:
        last_mod = r.headers.get("Last-Modified")
        while True:
            chunk = r.read(1 << 20)
            if not chunk:
                break
            f.write(chunk)
    os.replace(tmp, dest)
    time.sleep(0.5)
    return last_mod


# --- XLSX streaming reader (stdlib) -------------------------------------------------------------
def _local(tag):
    return tag.rsplit("}", 1)[-1] if "}" in tag else tag.split(":")[-1]


def _col_index(ref):
    letters = re.match(r"[A-Z]+", ref).group(0)
    n = 0
    for ch in letters:
        n = n * 26 + (ord(ch) - 64)
    return n - 1


def sheet_member(z, sheet_name):
    """Map a sheet name to its zip member via xl/workbook.xml and xl/_rels/workbook.xml.rels."""
    wb = ET.fromstring(z.read("xl/workbook.xml"))
    rid = None
    for el in wb.iter():
        if _local(el.tag) == "sheet" and el.get("name") == sheet_name:
            rid = next((v for k, v in el.attrib.items() if _local(k) == "id"), None)
    if rid is None:
        raise SystemExit("sheet %r not found in workbook" % sheet_name)
    rels = ET.fromstring(z.read("xl/_rels/workbook.xml.rels"))
    for el in rels.iter():
        if _local(el.tag) == "Relationship" and el.get("Id") == rid:
            target = el.get("Target").lstrip("/")
            return target if target.startswith("xl/") else "xl/" + target
    raise SystemExit("relationship %s not found" % rid)


def xlsx_rows(path, sheet_name):
    with zipfile.ZipFile(path) as z:
        names = z.namelist()
        shared_str = []
        if "xl/sharedStrings.xml" in names:
            with z.open("xl/sharedStrings.xml") as f:
                for _, el in ET.iterparse(f, events=("end",)):
                    if _local(el.tag) == "si":
                        shared_str.append("".join(t.text or "" for t in el.iter() if _local(t.tag) == "t"))
                        el.clear()
        member = sheet_member(z, sheet_name)
        with z.open(member) as f:
            row = {}
            for _, el in ET.iterparse(f, events=("end",)):
                tag = _local(el.tag)
                if tag == "c":
                    ref, t, val = el.get("r"), el.get("t"), None
                    if t == "inlineStr":
                        val = "".join(x.text or "" for x in el.iter() if _local(x.tag) == "t")
                    else:
                        for ch in el:
                            if _local(ch.tag) == "v":
                                val = ch.text
                        if t == "s" and val is not None:
                            val = shared_str[int(val)]
                    if ref is not None:
                        row[_col_index(ref)] = val
                    el.clear()
                elif tag == "row":
                    yield [row.get(i) for i in range(max(row) + 1)] if row else []
                    row = {}
                    el.clear()


def xlsx_records(path, sheet_name):
    header = None
    for r in xlsx_rows(path, sheet_name):
        if header is None:
            header = [re.sub(r"\s+", " ", c or "").strip() for c in r]
            continue
        yield {h: (r[i] if i < len(r) else None) for i, h in enumerate(header) if h}, header


# --- person / organisation rules -----------------------------------------------------------------
def owner_reason(owner, given, surnames):
    """For a private-use, privately owned facility: None when the owner is an organisation, else the drop reason."""
    owner = s(owner)
    if not owner or REDACTED_RE.match(owner):
        return "private_use_owner_blank"
    t = toks(owner)
    legal = t & LEGAL_FORMS
    if not legal and t & PERSONAL_WORDS:
        return "private_use_owner_personal_trust_or_estate"
    if shared.person_name_basis(owner, given, surnames):
        return "private_use_owner_person_name"
    if t & (shared.BUSINESS_WORDS | shared.LEGAL_FORM_ABBREV | OWNER_ORG_EXTRA):
        return None
    return "private_use_owner_no_organisation_word"


def facility_name_reason(name, given, surnames):
    if toks(name) & FACILITY_WORDS:
        return None
    b = shared.person_name_basis(name, given, surnames)
    return ("facility_name_" + b) if b else None


# --- build ---------------------------------------------------------------------------------------
COUNT_COLS = {
    "based_single": "Single Engine Aircraft", "based_multi": "Multi Engine Aircraft", "based_jet": "Jet Engine Aircraft",
    "based_helo": "Helicopters", "based_gliders": "Gliders Operational", "based_military": "Military Operational",
    "based_ultralights": "Ultralights", "ops_commercial": "Commercial Operations",
    "ops_commuter": "Commuter Operations", "ops_air_taxi": "Air Taxi Operations",
    "ops_ga_local": "GA Local Operations", "ops_ga_itinerant": "GA Itin Operations",
    "ops_military": "Military Operations",
}


def far139(v):
    """'I B S 05/1973' -> ('I B S', '1973-05')."""
    v = s(v)
    if not v:
        return None, None
    m = re.match(r"^(.*?)\s*(\d{2})/(\d{4})$", v)
    if not m:
        return v, None
    return (m.group(1).strip() or None), "%s-%s" % (m.group(3), m.group(2))


def build_row(rec, keys, basis=None):
    jet = [g for g in code_list(rec.get("Fuel Types")) if g in JET_GRADES]
    fuels = code_list(rec.get("Fuel Types"))
    cls, cls_month = far139(rec.get("Certification Type Date"))
    st = s(rec.get("State Id")) or (s(rec.get("County State")) if s(rec.get("County State")) in US_TERRITORY_CODES
                                    else None)
    name = s(rec.get("Name"))
    name_key = resolve.nm(name)
    match = "name_state" if name_key and st and ("%s|%s" % (name_key, st)) in keys["name_state"] else None
    site_id = s(rec.get("Site Id"))
    ops_date = excel_date(rec.get("Operations Date"))
    lat = num(rec.get("ARP Latitude DD"))
    lon = num(rec.get("ARP Longitude DD"))
    row = {
        "site_no": site_id.split("*")[0] if site_id else None,
        "site_id": site_id,
        "faa_id": s(rec.get("Loc Id")),
        "icao_id": s(rec.get("ICAO Id")),
        "name": name,
        "name_key": name_key,
        "match": match,
        "owner": s(rec.get("Owner")),
        "individual": 1 if basis else 0,
        "individual_basis": basis,
        "facility_type": s(rec.get("Facility Type")),
        "city": s(rec.get("City")),
        "county": s(rec.get("County")),
        "state": st,
        "country": "US",
        "faa_region": s(rec.get("Region")),
        "ado": s(rec.get("ADO")),
        "lat": round(lat, 7) if isinstance(lat, (int, float)) else None,
        "lon": round(lon, 7) if isinstance(lon, (int, float)) else None,
        "elevation_ft": num(rec.get("Elevation")),
        "land_area_acres": num(rec.get("Land Area")),
        "cbd_distance_nm": num(rec.get("Distance From CBD")),
        "cbd_direction": s(rec.get("Direction From CBD")),
        "ownership": s(rec.get("Ownership")),
        "use": s(rec.get("Use")),
        "status": s(rec.get("Airport Status Code")),
        "activation_date": excel_date(rec.get("Activation Date")),
        "last_inspection_date": excel_date(rec.get("Last Inspection Date")),
        "inspection_method": s(rec.get("Inspection Method")),
        "far139_class": cls,
        "far139_month": cls_month,
        "npias_hub": s(rec.get("NPIAS Hub")),
        "npias_role": s(rec.get("NPIAS Role")),
        "federal_agreements": s(rec.get("Federal Agreements")),
        "fuel_types": fuels,
        "jet_grades": jet,
        "sells_jet_fuel": bool(jet),
        "military_jet_grades": [g for g in fuels if g in MILITARY_JET_GRADES],
        "fuel_available": yn(rec.get("Fuel Available")),
        "airframe_repair": none_if_none(rec.get("Airframe Repair")),
        "powerplant_repair": none_if_none(rec.get("Power Plant Repair")),
        "bottled_oxygen": none_if_none(rec.get("Bottled Oxygen Type")),
        "bulk_oxygen": none_if_none(rec.get("Bulk Oxygen Type")),
        "transient_storage": code_list(rec.get("Transient Storage")),
        "other_services": code_list(rec.get("Other Services")),
        "atct": yn(rec.get("ATCT")),
        "customs_airport_of_entry": yn(rec.get("Customs Airport Of Entry")),
        "customs_landing_rights": yn(rec.get("Customs Landing Rights")),
        "military_joint_use": yn(rec.get("Military Joint Use")),
        "military_landing_rights": yn(rec.get("Military Landing Rights")),
        "medical_use": yn(rec.get("Medical Use")),
        "landing_fee": yn(rec.get("Non Commercial Landing Fee")),
    }
    for k, col in COUNT_COLS.items():
        row[k] = num(rec.get(col))
    row["ops_date"] = ops_date
    row["ops_year"] = int(ops_date[:4]) if ops_date else None
    row["as_of"] = excel_date(rec.get("Effective Date"))
    return row


def load_fuel_stage():
    out = {}
    if not os.path.exists(FUEL_STAGE):
        return out
    with gzip.open(FUEL_STAGE, "rt") as g:
        for line in g:
            d = json.loads(line)
            if d.get("faa_id"):
                out[d["faa_id"]] = d
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--raw-dir", default=DEFAULT_RAW)
    ap.add_argument("--stage-dir", default=DEFAULT_STAGE)
    ap.add_argument("--no-download", action="store_true")
    ap.add_argument("--keep-raw", action="store_true")
    ap.add_argument("--retrieved", default=datetime.date.today().isoformat())
    a = ap.parse_args()
    os.makedirs(a.raw_dir, exist_ok=True)
    os.makedirs(a.stage_dir, exist_ok=True)

    raw = os.path.join(a.raw_dir, "all-airport-data.xlsx")
    last_mod = None
    if not a.no_download or not os.path.exists(raw):
        log("downloading " + SOURCE_URL)
        last_mod = download(SOURCE_URL, raw)
    nbytes, sha = sha_of(raw)
    with zipfile.ZipFile(raw) as z:
        member = sheet_member(z, SHEET_NAME)
        member_date = datetime.date(*z.getinfo(member).date_time[:3]).isoformat()
        sheet_names = [el.get("name") for el in ET.fromstring(z.read("xl/workbook.xml")).iter()
                       if _local(el.tag) == "sheet"]
    last_mod_iso = None
    if last_mod:
        try:
            last_mod_iso = datetime.datetime.strptime(last_mod, "%a, %d %b %Y %H:%M:%S %Z").date().isoformat()
        except ValueError:
            last_mod_iso = None
    log("%d bytes, sheets %s, reading %s" % (nbytes, sheet_names, member))

    given, surnames = shared.load_given_names(FAA_REGISTRY_STAGE)
    with gzip.open(ENTITY_KEYS, "rt") as g:
        ek = json.load(g)
    keys = {"name_state": set(ek.get("name_state", []))}
    owner_org_keys = 0

    counts = collections.Counter()
    drops = collections.Counter()
    flags = collections.Counter()
    populated = collections.Counter()
    eff_dates = collections.Counter()
    header = None
    rows = []
    for rec, hdr in xlsx_records(raw, SHEET_NAME):
        header = hdr
        counts["rows_source"] += 1
        for k, col in COUNT_COLS.items():
            if s(rec.get(col)) is not None:
                populated[k] += 1
        if s(rec.get("Operations Date")) is not None:
            populated["ops_date"] += 1
        name = s(rec.get("Name"))
        if not name or REDACTED_RE.match(name):
            drops["name_blank_or_redacted"] += 1
            continue
        st = s(rec.get("State Id"))
        if not st and s(rec.get("County State")) not in US_TERRITORY_CODES:
            counts["non_us_dropped"] += 1
            continue
        basis = None
        if s(rec.get("Use")) == "PR" and s(rec.get("Ownership")) == "PR":
            basis = owner_reason(rec.get("Owner"), given, surnames)
        # Name screen only for privately owned facilities: a facility owned by a public body or the military
        # cannot be an individual's record, and its name (often a memorial such as an airport named for a
        # public figure) is a published place name.
        if not basis and s(rec.get("Ownership")) == "PR":
            basis = facility_name_reason(name, given, surnames)
        if basis:
            flags[basis] += 1  # kept and flagged individual, never dropped
        # owner organisation name vs entity keys (informational count)
        onk = resolve.nm(s(rec.get("Owner")))
        st2 = st or s(rec.get("County State"))
        if onk and ("%s|%s" % (onk, st2)) in keys["name_state"] and not shared.person_name_basis(
                rec.get("Owner"), given, surnames):
            owner_org_keys += 1
        row = build_row(rec, keys, basis)
        eff_dates[row["as_of"]] += 1
        rows.append(row)

    rows.sort(key=lambda r: (r["state"] or "", r["faa_id"] or ""))
    stage_path = os.path.join(a.stage_dir, "airports.jsonl.gz")
    with gzip.open(stage_path + ".part", "wt") as g:
        for r in rows:
            g.write(json.dumps(r, separators=(",", ":")) + "\n")
    os.replace(stage_path + ".part", stage_path)
    n_individual = sum(r["individual"] for r in rows)
    log("rows source %d kept %d, individual %d, blank %d, non-US %d" % (
        counts["rows_source"], len(rows), n_individual, drops["name_blank_or_redacted"], counts["non_us_dropped"]))
    source_as_of = min(d for d in eff_dates if d) if any(eff_dates) else None

    # --- web file ------------------------------------------------------------------------------
    fuel = load_fuel_stage()
    web_pool = [r for r in rows if r["use"] == "PU" and r["status"] == "O" and r["sells_jet_fuel"]]
    with_ops, without = [], []
    for r in web_pool:
        f = fuel.get(r["faa_id"])
        ops = f.get("ops_total") if f else None
        (with_ops if ops is not None else without).append((r, f, ops))
    with_ops.sort(key=lambda x: (-x[2], x[0]["state"] or "", x[0]["name"] or ""))
    without.sort(key=lambda x: (x[0]["state"] or "", x[0]["name"] or ""))
    ranked = (with_ops + without)[:WEB_TOP_N]
    cols = ["faa_id", "icao", "name", "city", "state", "facility_type", "ownership", "ops_total_taf", "ops_year_taf",
            "ops_est", "based_total_taf", "jet_grades", "other_fuel", "airframe_repair", "powerplant_repair",
            "bottled_oxygen", "bulk_oxygen", "transient_storage", "other_services", "npias_hub", "npias_role", "atct",
            "customs_entry", "lat", "lon", "individual"]
    web_rows = []
    for r, f, ops in ranked:
        web_rows.append([
            r["faa_id"], r["icao_id"], r["name"], r["city"], r["state"], r["facility_type"],
            OWNERSHIP.get(r["ownership"], r["ownership"]), ops, (f or {}).get("ops_year") if ops is not None else None,
            (f or {}).get("ops_est") if ops is not None else None, (f or {}).get("based_total"),
            ",".join(r["jet_grades"]) or None,
            ",".join(g for g in r["fuel_types"] if g not in JET_GRADES) or None,
            r["airframe_repair"], r["powerplant_repair"], r["bottled_oxygen"], r["bulk_oxygen"],
            ",".join(r["transient_storage"]) or None, ",".join(r["other_services"]) or None, r["npias_hub"], r["npias_role"],
            r["atct"], r["customs_airport_of_entry"],
            round(r["lat"], 5) if r["lat"] is not None else None, round(r["lon"], 5) if r["lon"] is not None else None,
            r["individual"],
        ])
    fuel_note = ("TAF operations joined from the faa_airports_fuel stage table on faa_id"
                 if fuel else "faa_airports_fuel stage table not found: no TAF operations joined")
    note = (
        "Rule: FAA 5010 (ADIP all-airport workbook, Airports sheet, effective %s) facilities that are public use "
        "(Use PU), operational (status O), in the US, and whose Fuel Types list a jet grade (A, A+, A++, A++10, A1, "
        "A1+, B, B+ or J; military JP grades alone do not count): %d facilities, of which the top %d are listed. "
        "Ranked by FAA Terminal Area Forecast total annual operations (ops_total_taf, %s; ops_year_taf is the TAF "
        "fiscal year; ops_est true = non-towered airport where the TAF figure is an FAA estimate), most first; the "
        "%d facilities with no TAF row follow, ordered by state then name. The 5010 workbook's own based-aircraft and "
        "annual-operations columns are empty for every facility in this release, which is why TAF figures are used. "
        "The 5010 record has no FBO or fuel-seller company names, no fuel prices and no fuel volumes (gallons); "
        "fuel grades are what the FAA lists as available. No owner or manager names or contact details are "
        "included; individual = 1 when the facility's registrant reads as a person (see provenance person_rule). "
        "npias_hub / npias_role = FAA NPIAS classification. repair = airframe / powerplant repair (MAJOR, MINOR, NONE); oxygen = HIGH, LOW, HIGH/LOW or NONE; "
        "storage = HGR hangar, TIE tie-down, BUOY; services = FAA codes (AFRT air freight, AGRI crop dusting, AMB air "
        "ambulance, AVNCS avionics, CARGO, CHTR charter, INSTR instruction, RNTL rental, SALES aircraft sales, SURV "
        "surveying, PAJA parachute jumping, GLD/TOW gliders, BCHGR beaching gear)."
    ) % (source_as_of, len(web_pool), len(ranked), fuel_note, len(without))
    web = {"dataset": DATASET, "title": TITLE, "source_url": SOURCE_URL, "retrieved": a.retrieved,
           "source_as_of": source_as_of, "note": note, "cols": cols, "rows": web_rows}
    blob = json.dumps(web, separators=(",", ":"), ensure_ascii=False)
    if len(blob.encode("utf-8")) > WEB_MAX_BYTES:
        raise SystemExit("web file too large: %d bytes" % len(blob.encode("utf-8")))
    with open(WEB_PATH, "w", encoding="utf-8") as f:
        f.write(blob + "\n")

    # --- provenance -----------------------------------------------------------------------------
    match_counts = collections.Counter(r["match"] for r in rows if r["match"])
    in_fuel = sum(1 for r in rows if r["faa_id"] in fuel)
    fields = {
        "site_no": "NASR site number (Site Id without the '*<type>' suffix); joins faa_airports_fuel.site_no",
        "site_id": "ADIP Site Id as published, e.g. '00103.*A' (suffix = facility type letter)",
        "faa_id": "FAA location identifier (Loc Id); joins faa_airports_fuel.faa_id",
        "icao_id": "ICAO identifier (ICAO Id), null when none",
        "name": "facility name as published (Name)",
        "name_key": "resolve.nm(name), the layer's normalised matching name",
        "match": "first entity key the row matches: 'name_state' or null (no UEI/DOT/CAGE/ZIP in the source)",
        "owner": "facility owner as published (Owner), including individuals; null when blank",
        "individual": "1 when the registrant reads as a person or sole proprietor (person_rule), else 0",
        "individual_basis": "the test that set individual: private_use_owner_person_name, "
                            "private_use_owner_personal_trust_or_estate, private_use_owner_no_organisation_word, "
                            "private_use_owner_blank, facility_name_initial, facility_name_given_name, "
                            "facility_name_given_first; null when individual = 0",
        "facility_type": "AIRPORT, HELIPORT, SEAPLANE BASE, ULTRALIGHT, GLIDERPORT, BALLOONPORT (Facility Type)",
        "city": "associated city (City)", "county": "county (County)",
        "state": "2-letter state (State Id); US territory code from County State when State Id is blank",
        "country": "always US (non-US facilities are dropped)",
        "faa_region": "FAA region code (Region)", "ado": "FAA Airports District Office code (ADO)",
        "lat": "airport reference point latitude, decimal degrees (ARP Latitude DD)",
        "lon": "airport reference point longitude, decimal degrees (ARP Longitude DD)",
        "elevation_ft": "field elevation, feet MSL (Elevation)", "land_area_acres": "land area, acres (Land Area)",
        "cbd_distance_nm": "distance from the city's central business district, nautical miles (Distance From CBD)",
        "cbd_direction": "direction from the central business district (Direction From CBD)",
        "ownership": "PU public, PR private, MA US Air Force, MN US Navy, MR US Army, CG US Coast Guard (Ownership)",
        "use": "PU open to the public, PR private use (Use)",
        "status": "O operational, CI closed indefinitely, CP closed permanently (Airport Status Code)",
        "activation_date": "date the facility was activated, ISO (Activation Date, Excel serial converted)",
        "last_inspection_date": "last FAA 5010 physical inspection, ISO (Last Inspection Date)",
        "inspection_method": "5010 inspection method code (Inspection Method)",
        "far139_class": "14 CFR Part 139 certification class and type text, e.g. 'I B S' (Certification Type Date)",
        "far139_month": "month of that certification, YYYY-MM (Certification Type Date)",
        "npias_hub": "NPIAS hub class (Large, Medium, Small, Non-Hub, N/A) (NPIAS Hub)",
        "npias_role": "NPIAS role (National, Regional, Local, Basic, Unclassified) (NPIAS Role)",
        "federal_agreements": "FAA federal agreements code string (Federal Agreements)",
        "fuel_types": "list of fuel grade codes available (Fuel Types), e.g. 100LL, A, A+, MOGAS, UL94",
        "jet_grades": "subset of fuel_types that are civil jet grades (A, A+, A++, A++10, A1, A1+, B, B+, J)",
        "sells_jet_fuel": "true when jet_grades is not empty",
        "military_jet_grades": "subset of fuel_types that are military JP grades (J4, J5, J8, J8+10)",
        "fuel_available": "FAA 'Fuel Available' Y/N flag as boolean; populated for very few facilities",
        "airframe_repair": "MAJOR, MINOR, NONE or null (Airframe Repair)",
        "powerplant_repair": "MAJOR, MINOR, NONE or null (Power Plant Repair)",
        "bottled_oxygen": "HIGH, LOW, HIGH/LOW, NONE or null (Bottled Oxygen Type)",
        "bulk_oxygen": "HIGH, LOW, HIGH/LOW, NONE or null (Bulk Oxygen Type)",
        "transient_storage": "list: HGR hangar, TIE tie-down, BUOY (Transient Storage)",
        "other_services": "list of FAA service codes (Other Services): " + ", ".join(
            "%s %s" % kv for kv in sorted(OTHER_SERVICES.items())),
        "atct": "airport traffic control tower on field (ATCT Y/N)",
        "customs_airport_of_entry": "US Customs airport of entry (Y/N)",
        "customs_landing_rights": "US Customs landing rights airport (Y/N)",
        "military_joint_use": "civil/military joint use (Y/N)",
        "military_landing_rights": "military landing rights (Y/N)",
        "medical_use": "medical use facility (Y)",
        "landing_fee": "landing fee charged for non-commercial users (Non Commercial Landing Fee Y/N)",
        "ops_date": "date the operations counts refer to, ISO (Operations Date); empty in this release",
        "ops_year": "year of ops_date (int); empty in this release",
        "as_of": "5010 data effective date, ISO (Effective Date)",
    }
    for k, col in COUNT_COLS.items():
        fields[k] = "%s (count, integer); populated for %d of %d source rows in this release" % (
            col, populated[k], counts["rows_source"])
    prov = {
        "dataset": DATASET,
        "title": TITLE,
        "publisher": PUBLISHER,
        "sources": [{
            "url": SOURCE_URL, "file": "all-airport-data.xlsx", "retrieved": a.retrieved, "bytes": nbytes,
            "sha256": sha, "source_as_of": source_as_of,
            "source_as_of_note": ("5010 Effective Date in the workbook (the 28-day NASR cycle date; every row carries "
                                  "it); HTTP Last-Modified %s; Airports sheet member dated %s; sheets: %s; only the "
                                  "'%s' sheet is read") % (last_mod_iso, member_date, ", ".join(sheet_names), SHEET_NAME),
        }, {
            "url": LANDING_URL, "file": None, "retrieved": a.retrieved, "bytes": None, "sha256": None,
            "source_as_of": None, "role": "ADIP public portal; the workbook link is fixed, so the page is not parsed",
        }],
        "licence_short": "US federal government work (public domain, 17 U.S.C. 105); no named open licence",
        "licence": ("No licence text on the ADIP public portal or with the workbook; US federal government work "
                    "(17 U.S.C. 105), free public download with no key or registration; FAA web policies at "
                    + TERMS_URL + ". robots.txt at adip.faa.gov disallows only /myAccess."),
        "refresh": "ADIP republishes the workbook with each 28-day NASR cycle (this build: effective %s)" % source_as_of,
        "filters": (
            "Airports sheet only, one row per facility. Kept: every US facility (state or US territory) of every "
            "facility type and status, including facilities registered to individuals (flagged individual = 1, see "
            "person_rule). Dropped: blank or redacted names; %d facilities outside the US (Canada, Bahamas, Marshall "
            "Islands, Micronesia, Palau and others listed by the FAA). All facilities are aviation landing "
            "facilities (airport operations, NAICS 4881 in the layer's sector list), so no further sector filter "
            "applies. The Owner name is staged as published; owner address and phone, manager, FSS phone and radio "
            "columns are not staged for any facility." % counts["non_us_dropped"]),
        "person_rule": (
            "Rows are kept and flagged, never dropped or blanked: individual = 1 (with individual_basis) when the "
            "registrant reads as a person or sole proprietor. (1) Private-use facilities (Use PR) that are privately "
            "owned (Ownership PR) are flagged unless the Owner text carries an organisation word (shared "
            "BUSINESS_WORDS, legal forms, or public-body/institution words such as TOWN, PARISH, PORT, AIRPORT, "
            "SHERIFF, TRIBE, MEDICAL, HOSP): owners that are blank, read as a person's name under the shared screen "
            "(sam_fpds_entities.person_name_basis with FAA-registry given names and surnames), are a personal trust or "
            "estate (LIVING, REVOCABLE, FAMILY, ESTATE, TRUSTEE ... with no legal form) or carry no organisation word "
            "are flagged as an individual's private landing strip or helipad. (2) Otherwise the shared name screen "
            "runs on the name of every privately owned facility (Ownership PR, public or private use); names with an "
            "aviation-facility or geographic word (MUNI, FLD, MEML, RGNL, INTL, AIRPORT, LAKE, ISLAND, PORT ...) count "
            "as place names; other hits are flagged. Facilities owned by a public body or the military (Ownership PU, "
            "MA, MN, MR, CG) are never flagged. The Owner name is staged as published in owner."),
        "person_rows_dropped": 0,
        "individual_basis_counts": dict(sorted(flags.items())),
        "tables": {"airports": {
            "rows_source": counts["rows_source"], "rows_kept": len(rows),
            "rows_dropped": {"non_us": counts["non_us_dropped"], "name_blank_or_redacted": drops["name_blank_or_redacted"],
                             "person_rows": 0},
            "individual_rows": n_individual,
            "rows_by_facility_type": dict(collections.Counter(r["facility_type"] for r in rows).most_common()),
            "rows_by_use": dict(collections.Counter(r["use"] for r in rows).most_common()),
            "rows_public_use_jet_fuel_operational": len(web_pool),
            "rows_in_faa_airports_fuel": in_fuel,
            "fields": fields,
        }},
        "match_counts": {"name_state": match_counts.get("name_state", 0), "uei": 0, "dot": 0, "cage": 0,
                         "name_zip5": 0},
        "match_note": ("Facility names matched against the layer's name_state keys. Informational only (not staged): "
                       "%d kept facilities have an Owner text that is an organisation name whose resolve.nm plus "
                       "state is a name_state entity key." % owner_org_keys),
        "keys": ["faa_id (FAA location id; joins faa_airports_fuel.faa_id, NASR ARPT_ID, TAF locid)",
                 "site_no (NASR SITE_NO; joins faa_airports_fuel.site_no)", "icao_id",
                 "name + state (name_key|state against entity_keys name_state)", "lat/lon"],
        "joins": ("faa_airports_fuel (stage <cache>/stage/faa_airports_fuel/airports.jsonl.gz) covers public-use "
                  "operational US airports with fuel or TAF operations; join on faa_id (or site_no). %d of the %d "
                  "kept 5010 facilities have a faa_airports_fuel row. 5010 adds heliports, seaplane bases, "
                  "private-use facilities (organisations and individuals), closed facilities, oxygen, transient storage, NPIAS "
                  "role/hub, FAR 139 class, medical use and military joint use." % (in_fuel, len(rows))),
        "gaps": [
            "Includes sole proprietors and individual registrants as published: %d facilities (mostly private-use "
            "strips and helipads) are registered to a person and carry individual = 1, with the owner name as the FAA "
            "publishes it. Filter individual = 0 for organisations only; the flag is a name-shape test and can miss "
            "or over-flag." % n_individual,
            "Based aircraft (single, multi, jet, helicopter, glider, military, ultralight) and annual operations "
            "(commercial, commuter, air taxi, GA local, GA itinerant, military) and Operations Date are blank for "
            "every facility in this workbook (populated counts are in the field notes); use the FAA Terminal Area "
            "Forecast figures in faa_airports_fuel instead (the web file does so).",
            "No FBO or fuel-seller company names, no fuel prices and no fuel volumes (gallons) anywhere in the 5010 "
            "record; fuel grades only say what is available.",
            "The Owner name is staged (owner) but owner address and phone and the Manager columns are not; owner is "
            "not used for entity matching here.",
            "Fuel Available is populated for very few facilities (see source); Other Services and Transient Storage "
            "are FAA code lists, not free text.",
            "No NAICS, UEI, CAGE, DOT or ZIP for facilities, so name_state is the only entity key that can match.",
            "Runways, Airport Remarks and Airport Schedules sheets are not read (runway length is already in "
            "faa_airports_fuel; remarks are free text).",
        ],
        "script": "data/public/fetch/" + DATASET + ".py",
    }
    with open(PROV_PATH, "w", encoding="utf-8") as f:
        json.dump(prov, f, indent=1, ensure_ascii=False)
        f.write("\n")
    log("stage %s, web %d rows (%d bytes), match %s" % (stage_path, len(web_rows), len(blob), dict(match_counts)))
    log("owner-org name_state matches (not staged): %d" % owner_org_keys)
    log("populated count columns: %s" % dict(populated))
    log("drops: %s; individual flags: %s" % (dict(drops), dict(flags)))

    if not a.keep_raw:
        shutil.rmtree(a.raw_dir, ignore_errors=True)
        log("raw folder deleted")


if __name__ == "__main__":
    main()
