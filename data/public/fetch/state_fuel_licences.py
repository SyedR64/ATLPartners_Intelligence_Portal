#!/usr/bin/env python3
"""state_fuel_licences: state fuel-tax licence holders (Texas, Washington, Missouri), with an aviation-fuel flag.

Source
    Four open Socrata CSV exports, fetched whole with no key or app token (each is small):
      TX  Licensed Fuels Taxpayers (Texas Comptroller of Public Accounts)
          https://data.texas.gov/api/views/3fc3-wv7y/rows.csv?accessType=DOWNLOAD
          columns: Taxpayer ID, Name, City, Zip, License Type
      WA  Active, Revoked, or Canceled Fuel Tax Licenses (Washington State Department of Licensing)
          https://data.wa.gov/api/views/hkzi-c5cu/rows.csv?accessType=DOWNLOAD
          columns: Business Name, Alternate Business Name, License Number, License Type, License Status, Cease Date, State
      WA  Aircraft Fuel Users Certified by Department of Licensing (Washington State Department of Licensing)
          https://data.wa.gov/api/views/4fmy-f43r/rows.csv?accessType=DOWNLOAD
          columns: Business Name, Alternate Business Name, City, State, Business Location (WKT point)
      MO  Motor Fuel Licensee List (Missouri Department of Revenue)
          https://data.mo.gov/api/views/kf27-upwz/rows.csv?accessType=DOWNLOAD
          columns: DBA Company Name, Status, License Number, Activity Type(s), Eligible Purchaser, Pool Bond,
                   Permissive Supplier, Mailing Address, City, State, Zip Code
    Dataset metadata (licence, rowsUpdatedAt, stated period) comes from https://<domain>/api/views/<id>.json.

Rows kept (table licences, one row per licence as published)
    * every row that carries a published licence type (TX typed rows, all WA licences, all WA aircraft fuel users,
      all MO licensees): these are the fueling sector's licence holders;
    * TX rows with a blank License Type (the file lists them as fuels-tax licence holders but does not say which
      licence) only when the name matches a company the layer already resolved (entity_keys.json.gz, on
      resolve.nm(name)|zip5, else resolve.nm(name)|state_est);
    * exact duplicate source rows (same values in every column) are kept once.
    Dropped before anything is staged: rows whose name is blank or redacted. Sole proprietors and individual
    licence holders are kept as published and flagged: individual = 1 when the name reads as a person (shared screen
    sam_fpds_entities.person_name_basis, plus the local rules in person_basis, e.g. 'initials' for names such as
    'F M LAST'), with the reason in individual_basis. The scope rule above (blank-type TX rows need a match) applies
    to them exactly as to every other row.
    The Texas Taxpayer ID is never staged: it is a taxpayer identification number (for many holders it embeds the
    federal EIN), so it is used in memory only to spot duplicate rows.

Aviation rule (aviation = true when the licence type as published covers aviation fuel)
    TX  License Type contains the word AVIATION (AVIATION FUEL DEALER, DIESEL FUEL DISTRIBUTOR-AVIATION DEALER,
        GASOLINE DISTRIBUTOR-AVIATION DEALER);
    WA  License Type 'Aircraft Fuel Distributor'; every row of the Aircraft Fuel Users file (certified to use
        aviation or jet fuel);
    MO  never: the Missouri activity codes (S Supplier, P Permissive Supplier, D Distributor, C Transporter,
        T Terminal Operator) are motor-fuel classes and none names aviation fuel.

Outputs
    stage  <cache>/stage/state_fuel_licences/licences.jsonl.gz   one row per kept licence
           <cache>/stage/state_fuel_licences/holders.jsonl.gz    one row per name_key + zip5 (zip5 null: + state)
    web    data/public/web/state_fuel_licences.json               current aviation-fuel holders, plus current holders
                                                                    matched to a resolved company (with an individual
                                                                    column)
    prov   data/public/provenance/state_fuel_licences.json
    Raw CSVs go to <cache>/raw/state_fuel_licences/ and are deleted after staging unless --keep-raw is given.

Usage
    python3 data/public/fetch/state_fuel_licences.py [--retrieved YYYY-MM-DD] [--keep-raw] [--reuse-raw]
"""
import argparse
import collections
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
import urllib.error
import urllib.request

FETCH_DIR = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, FETCH_DIR)
import resolve  # noqa: E402  (imports build_db; used for resolve.nm)
import sam_fpds_entities as samf  # noqa: E402  (shared person-name screen)

DS = "state_fuel_licences"
UA = "ATL-public-data/1.0"
ROOT = os.path.dirname(FETCH_DIR)  # data/public
CACHE = os.path.expanduser("~/ATL/public-data-cache")
RAW = os.path.join(CACHE, "raw", DS)
STAGE = os.path.join(CACHE, "stage", DS)
REG_AIRCRAFT = os.path.join(CACHE, "stage", "faa_registry", "aircraft.jsonl.gz")
ENTITY_KEYS = os.path.join(CACHE, "entity_keys.json.gz")
WEB_PATH = os.path.join(ROOT, "web", DS + ".json")
PROV_PATH = os.path.join(ROOT, "provenance", DS + ".json")
MIN_GAP_S = 1.0
REDACTED = re.compile(r"^(N/?A|NONE|NULL|\\N|REDACTED|WITHHELD|UNKNOWN|CONFIDENTIAL|-+|\*+|X+)$", re.I)

SOURCES = [
    {"key": "tx", "state": "TX", "domain": "data.texas.gov", "id": "3fc3-wv7y",
     "title": "Licensed Fuels Taxpayers", "publisher": "Texas Comptroller of Public Accounts",
     "header": ["Taxpayer ID", "Name", "City", "Zip", "License Type"],
     "refresh": "portal rowsUpdatedAt moves daily to weekly; no posting frequency stated on the dataset"},
    {"key": "wa_lic", "state": "WA", "domain": "data.wa.gov", "id": "hkzi-c5cu",
     "title": "Active, Revoked, or Canceled Fuel Tax Licenses by Department of Licensing",
     "publisher": "Washington State Department of Licensing (Research and Analysis Office)",
     "header": ["Business Name", "Alternate Business Name", "License Number", "License Type", "License Status",
                "Cease Date", "State"],
     "refresh": "monthly (dataset 'Posting Frequency'); status as of the end of the prior month, no status history"},
    {"key": "wa_users", "state": "WA", "domain": "data.wa.gov", "id": "4fmy-f43r",
     "title": "Aircraft Fuel Users Certified by Department of Licensing",
     "publisher": "Washington State Department of Licensing (Research and Analysis Office)",
     "header": ["Business Name", "Alternate Business Name", "City", "State", "Business Location"],
     "refresh": "monthly (dataset 'Posting Frequency')"},
    {"key": "mo", "state": "MO", "domain": "data.mo.gov", "id": "kf27-upwz",
     "title": "Motor Fuel Licensee List", "publisher": "Missouri Department of Revenue",
     "header": ["DBA Company Name", "Status", "License Number", "Activity Type(s)", "Eligible Purchaser", "Pool Bond",
                "Permissive Supplier", "Mailing Address", "City", "State", "Zip Code"],
     "refresh": "irregular; the Department of Revenue page and the portal both say last updated 2026-10-22"},
]

MO_CODES = {"S": "Supplier", "P": "Permissive Supplier", "D": "Distributor", "C": "Transporter", "T": "Terminal Operator"}
MO_CODE_ORDER = "SPDCT"

US_STATES = set("""AL AK AZ AR CA CO CT DE DC FL GA HI ID IL IN IA KS KY LA ME MD MA MI MN MS MO MT NE NV NH NJ NM NY NC ND
OH OK OR PA RI SC SD TN TX UT VT VA WA WV WI WY PR VI GU AS MP AA AE AP""".split())

# USPS ZIP3 prefix ranges -> state, used only to derive state_est for the Texas file (which publishes no state).
ZIP3_RANGES = [
    (5, 5, "NY"), (6, 7, "PR"), (8, 8, "VI"), (9, 9, "PR"), (10, 27, "MA"), (28, 29, "RI"), (30, 38, "NH"),
    (39, 49, "ME"), (50, 54, "VT"), (55, 55, "MA"), (56, 59, "VT"), (60, 69, "CT"), (70, 89, "NJ"),
    (100, 149, "NY"), (150, 196, "PA"), (197, 199, "DE"), (200, 200, "DC"), (201, 201, "VA"), (202, 205, "DC"),
    (206, 219, "MD"), (220, 246, "VA"), (247, 268, "WV"), (270, 289, "NC"), (290, 299, "SC"), (300, 319, "GA"),
    (320, 339, "FL"), (341, 349, "FL"), (350, 369, "AL"), (370, 385, "TN"), (386, 397, "MS"), (398, 399, "GA"),
    (400, 427, "KY"), (430, 459, "OH"), (460, 479, "IN"), (480, 499, "MI"), (500, 528, "IA"), (530, 549, "WI"),
    (550, 567, "MN"), (569, 569, "DC"), (570, 577, "SD"), (580, 588, "ND"), (590, 599, "MT"), (600, 629, "IL"),
    (630, 658, "MO"), (660, 679, "KS"), (680, 693, "NE"), (700, 714, "LA"), (716, 729, "AR"), (730, 731, "OK"),
    (733, 733, "TX"), (734, 749, "OK"), (750, 799, "TX"), (800, 816, "CO"), (820, 831, "WY"), (832, 838, "ID"),
    (840, 847, "UT"), (850, 865, "AZ"), (870, 884, "NM"), (885, 885, "TX"), (889, 898, "NV"), (900, 961, "CA"),
    (967, 968, "HI"), (969, 969, "GU"), (970, 979, "OR"), (980, 994, "WA"), (995, 999, "AK"),
]

_last_call = [0.0]


def log(msg):
    print("[%s] %s" % (DS, msg), file=sys.stderr, flush=True)


def http_get(url, tries=5):
    for attempt in range(1, tries + 1):
        wait = MIN_GAP_S - (time.time() - _last_call[0])
        if wait > 0:
            time.sleep(wait)
        _last_call[0] = time.time()
        try:
            req = urllib.request.Request(url, headers={"User-Agent": UA})
            with urllib.request.urlopen(req, timeout=300) as r:
                return r.read()
        except urllib.error.HTTPError as e:
            if e.code in (429, 500, 502, 503, 504) and attempt < tries:
                log("HTTP %s, retry %d in %ds" % (e.code, attempt, 10 * attempt))
                time.sleep(10 * attempt)
                continue
            raise
        except (urllib.error.URLError, TimeoutError, ConnectionError, OSError) as e:
            if attempt < tries:
                log("network error %s, retry %d in %ds" % (e, attempt, 10 * attempt))
                time.sleep(10 * attempt)
                continue
            raise


def csv_url(src):
    return "https://%s/api/views/%s/rows.csv?accessType=DOWNLOAD" % (src["domain"], src["id"])


def meta_url(src):
    return "https://%s/api/views/%s.json" % (src["domain"], src["id"])


# ------------------------------------------------------------------------------------------------ normalisers
def s(v):
    if v is None:
        return None
    v = re.sub(r"\s+", " ", str(v)).strip()
    return v or None


def clean_name(v):
    v = s(v)
    if not v or REDACTED.match(v):
        return None
    return v


ZERO_ZIP_STATES = {"CT", "MA", "ME", "NH", "NJ", "RI", "VT", "PR", "VI"}


def zip5(v, state=None):
    """First five digits of a US ZIP. A 4-digit value for a state whose ZIPs begin with 0 gets its lost leading zero
    back (the MO file stores ZIPs as numbers for a few New England / New Jersey addresses)."""
    v = s(v)
    if not v:
        return None
    if state and state.upper() in ZERO_ZIP_STATES and re.match(r"^\d{4}$", v):
        v = "0" + v
    m = re.match(r"^(\d{5})(?:-?\d{4})?$", v)
    return m.group(1) if m else None


def state_from_zip(z):
    if not z:
        return None
    p = int(z[:3])
    for lo, hi, st in ZIP3_RANGES:
        if lo <= p <= hi:
            return st
    return None


def us_date(v):
    """'MM/DD/YY' or 'MM/DD/YYYY' (month/day may be one digit) -> ISO date; None when it does not parse."""
    v = s(v)
    if not v:
        return None
    m = re.match(r"^(\d{1,2})/(\d{1,2})/(\d{2}|\d{4})$", v)
    if not m:
        return None
    mo, d, y = int(m.group(1)), int(m.group(2)), m.group(3)
    if len(y) == 2:
        yy = int(y)
        y = 2000 + yy if yy <= dt.date.today().year % 100 else 1900 + yy
    else:
        y = int(y)
    try:
        return dt.date(y, mo, d).isoformat()
    except ValueError:
        return None


def split_dba(name, dba):
    """Published 'X DBA Y' names: keep name as published, fill dba from the part after the marker when dba is empty."""
    if dba or not name:
        return dba
    parts = resolve.DBA_SPLIT.split(name, maxsplit=1)
    return s(parts[1]) if len(parts) == 2 else None


CONNECTORS = {"OF", "AND", "THE", "FOR", "AT"}
NOT_PERSON_WORDS = {"BROS", "BROTHERS", "SONS", "AIRLINE", "AIRLINES", "AVIATION", "AIR", "AERO", "FUEL", "FUELS", "OIL",
                    "GAS", "PETRO", "PETROLEUM", "FARM", "FARMS", "RANCH", "RANCHES", "AIRPORT", "FLYING", "FLIGHT",
                    "FEEDLOT", "FEEDYARD", "GIN", "GRAIN", "ELEVATOR", "COOP", "EQUITY", "EXCHANGE", "TERMINAL",
                    "STORE", "STORES", "WHOLESALE", "DISTRIBUTING", "TRANSPORTS", "TRANSORT", "AMOCO", "SHELL", "OYJ"}
PARTICLES = {"DE", "DEL", "DA", "DI", "LA", "LE", "VAN", "VON", "DER", "MC", "MAC"}
ET_AL = re.compile(r"\s*,?\s+(ET\s*AL|ETAL|ET\s*UX|ET\s*VIR)\.?\s*$", re.I)
_COMMON = []


def common_words():
    """fetch/common_words.txt (the layer's English word list), upper case, loaded once."""
    if not _COMMON:
        with open(os.path.join(FETCH_DIR, "common_words.txt"), encoding="utf-8") as f:
            _COMMON.append({w.strip().upper() for w in f if w.strip()})
    return _COMMON[0]


def is_common(t):
    cw = common_words()
    return (t in cw or (t.endswith("S") and t[:-1] in cw) or (t.endswith("ES") and t[:-2] in cw)
            or (t.endswith("IES") and t[:-3] + "Y" in cw))


def _alpha_tokens(name):
    up = name.upper()
    if re.search(r"[0-9&@/]", up):
        return None
    toks = [t for t in re.split(r"[^\w]+", up.replace(".", "").replace("'", "")) if t]
    if not toks or not all(t.isalpha() and t.isascii() for t in toks):
        return None
    if set(toks) & (samf.BUSINESS_WORDS | samf.LEGAL_FORM_ABBREV | NOT_PERSON_WORDS | CONNECTORS):
        return None
    run = []  # trailing run of one-letter words spelling a legal form ('S A', 'C V', 'L L C')
    for t in reversed(toks):
        if len(t) != 1:
            break
        run.insert(0, t)
    if len(run) >= 2 and "".join(run) in (samf.BUSINESS_WORDS | samf.LEGAL_FORM_ABBREV):
        return None
    return [t for t in toks if t not in samf.NAME_SUFFIXES]


def person_basis(name, given, surnames, given_broad, surnames_all, strict=False):
    """Shared screen (sam_fpds_entities.person_name_basis) first, then local rules for shapes it leaves through. The
    local rules only look at names made of letters alone with no business word, no connector (OF, AND, THE, FOR, AT)
    and no fuel/aviation/farm word (NOT_PERSON_WORDS); such a name is never treated as a person by the local rules
    or the shared screen when it holds a connector (e.g. 'U-HAUL OF <STATE>').
      'dba_person'   the part before a DBA/FKA/AKA marker reads as a person by these rules (sole proprietor);
      'et_al'        the name ends in ET AL / ETAL / ET UX / ET VIR (co-owners listed by name);
      'initials'     two or more one-letter words beside at least one longer word (e.g. 'F M LAST');
      'ends_in_name' 2-4 words, two or more longer than one letter, the last a given name or surname from the FAA
                     registry's individual registrants (surnames seen 3+ times, given names seen 3+ times);
      'given_first_broad' 2-4 words, the first such a given name, and every word longer than one letter either such a
                     name or a word outside the layer's English word list (common_words.txt);
      'uncommon_words' 2-3 words, none of them (name particles DE, VAN, VON... aside) an English word, and at least one
                     a given name (3+) or any surname among the FAA registry's individual registrants;
      'surname_only' one word that is a surname among the FAA registry's individual registrants (any count) and not
                     an English word;
      'strict_no_company_word' only for the files that say they include individuals (TX fuels taxpayers, WA
                     aircraft fuel users): 1-3 words with no business, sector or connector word, and either a word
                     that is a given name (3+) or any surname from the FAA list, or no English word at all. This
                     drops a few real businesses (e.g. two-word brand names) in exchange for keeping people out."""
    up = name.upper()
    raw = [t for t in re.split(r"[^\w]+", up) if t]
    if set(raw) & CONNECTORS:
        return None
    b = samf.person_name_basis(name, given, surnames)
    if b:
        return b
    parts = resolve.DBA_SPLIT.split(name, maxsplit=1)
    if len(parts) == 2 and s(parts[0]):
        # 'FIRST LAST DBA <TRADE NAME>': a sole proprietor trading under a name
        if person_basis(parts[0], given, surnames, given_broad, surnames_all, strict):
            return "dba_person"
    toks = _alpha_tokens(ET_AL.sub("", name))
    if toks is None or not toks:
        return None
    if ET_AL.search(name):
        return "et_al"
    longw = [t for t in toks if len(t) > 1]
    names = given_broad | surnames
    if len(toks) == 1:
        t = toks[0]
        if len(t) > 2 and t in surnames_all and not is_common(t):
            return "surname_only"
    elif longw and len(toks) - len(longw) >= 2:
        return "initials"
    elif len(toks) <= 4 and len(longw) >= 2:
        if longw[-1] in names:
            return "ends_in_name"
        if toks[0] in given_broad and all(t in names or not is_common(t) for t in longw):
            return "given_first_broad"
        core = [t for t in longw if t not in PARTICLES]
        if len(toks) <= 3 and len(core) >= 2 and not any(is_common(t) for t in core) \
                and any(t in given_broad or t in surnames_all for t in core):
            return "uncommon_words"
    if strict and len(toks) <= 3 and (any(t in given_broad or t in surnames_all for t in toks)
                                      or not any(is_common(t) for t in toks if t not in PARTICLES)):
        return "strict_no_company_word"
    return None


# ------------------------------------------------------------------------------------------------ entity keys
class Keys:
    def __init__(self, path):
        with gzip.open(path, "rt", encoding="utf-8") as f:
            d = json.load(f)
        self.built = d.get("built")
        self.name_zip5 = set(d.get("name_zip5") or [])
        self.name_state = set(d.get("name_state") or [])

    def match(self, name_keys, zip5_, state):
        """First entity key matched: name_zip5, then name_state; each tried on the name then the dba."""
        if zip5_:
            for k in name_keys:
                if k and ("%s|%s" % (k, zip5_)) in self.name_zip5:
                    return "name_zip5"
        if state:
            for k in name_keys:
                if k and ("%s|%s" % (k, state)) in self.name_state:
                    return "name_state"
        return None


# ------------------------------------------------------------------------------------------------ per-source rows
def rows_tx(text):
    for r in csv.DictReader(io.StringIO(text)):
        ltype = s(r.get("License Type"))
        z = zip5(r.get("Zip"))
        yield {
            "_dedupe": (s(r.get("Taxpayer ID")), s(r.get("Name")), s(r.get("City")), s(r.get("Zip")), ltype),
            "name": s(r.get("Name")), "dba": None, "street": None, "city": s(r.get("City")), "state": None,
            "state_est": state_from_zip(z), "zip5": z, "country": None, "lat": None, "lon": None,
            "licence_number": None, "licence_type": ltype, "licence_type_label": ltype,
            "aviation": bool(ltype and re.search(r"\bAVIATION\b", ltype)),
            "status": None, "status_published": None, "status_date": None, "cease_date": None,
            "listed_current": True, "typed": ltype is not None,
        }


def rows_wa_lic(text):
    for r in csv.DictReader(io.StringIO(text)):
        ltype = s(r.get("License Type"))
        st = s(r.get("State"))
        stat = s(r.get("License Status"))
        yield {
            "_dedupe": tuple(s(r.get(k)) for k in SOURCES[1]["header"]),
            "name": s(r.get("Business Name")), "dba": s(r.get("Alternate Business Name")), "street": None,
            "city": None, "state": st, "state_est": None, "zip5": None,
            "country": "US" if st and st.upper() in US_STATES else None, "lat": None, "lon": None,
            "licence_number": s(r.get("License Number")), "licence_type": ltype, "licence_type_label": ltype,
            "aviation": ltype == "Aircraft Fuel Distributor",
            "status": stat.lower().replace("canceled", "cancelled") if stat else None, "status_published": stat,
            "status_date": None, "cease_date": us_date(r.get("Cease Date")),
            "listed_current": (stat or "").lower() == "active", "typed": True,
        }


def rows_wa_users(text):
    for r in csv.DictReader(io.StringIO(text)):
        st = s(r.get("State"))
        lat = lon = None
        m = re.match(r"^POINT \(\s*(-?\d+(?:\.\d+)?)\s+(-?\d+(?:\.\d+)?)\s*\)$", s(r.get("Business Location")) or "")
        if m:
            lon, lat = float(m.group(1)), float(m.group(2))
        yield {
            "_dedupe": tuple(s(r.get(k)) for k in SOURCES[2]["header"]),
            "name": s(r.get("Business Name")), "dba": s(r.get("Alternate Business Name")), "street": None,
            "city": s(r.get("City")), "state": st, "state_est": None, "zip5": None,
            "country": "US" if st and st.upper() in US_STATES else None, "lat": lat, "lon": lon,
            "licence_number": None, "licence_type": "Aircraft Fuel User (certified)",
            "licence_type_label": "Aircraft Fuel User (certified)", "aviation": True,
            "status": "certified", "status_published": None, "status_date": None, "cease_date": None,
            "listed_current": True, "typed": True,
        }


def mo_status(v):
    """'ACTIVE 09/21/09' -> ('active', '2009-09-21'); spelling variants of CANCELLED folded."""
    v = s(v)
    if not v:
        return None, None
    m = re.match(r"^([A-Za-z/]+)\s*(.*)$", v)
    word, rest = (m.group(1).upper(), m.group(2)) if m else (v.upper(), "")
    if word.startswith("CANCEL"):
        word = "CANCELLED"
    if word in ("NA", "N/A"):
        word = None
    return (word.lower() if word else None), us_date(rest)


def yes_no(v):
    v = (s(v) or "").upper()
    return True if v == "YES" else False if v == "NO" else None


def rows_mo(text):
    for r in csv.DictReader(io.StringIO(text)):
        codes_pub = s(r.get("Activity Type(s)"))
        codes = [c for c in re.findall(r"[A-Za-z]", (codes_pub or "").upper()) if c in MO_CODES]
        codes = sorted(set(codes), key=MO_CODE_ORDER.index)
        stat, stat_date = mo_status(r.get("Status"))
        ep, ep_date = mo_status(r.get("Eligible Purchaser"))
        st = s(r.get("State"))
        yield {
            "_dedupe": tuple(s(r.get(k)) for k in SOURCES[3]["header"]),
            "name": s(r.get("DBA Company Name")), "dba": None, "street": s(r.get("Mailing Address")),
            "city": s(r.get("City")), "state": st, "state_est": None,
            "zip5": zip5(r.get("Zip Code"), st) if st and st.upper() in US_STATES else None,
            "country": "US" if st and st.upper() in US_STATES else None, "lat": None, "lon": None,
            "licence_number": s(r.get("License Number")), "licence_type": codes_pub,
            "licence_type_label": "; ".join(MO_CODES[c] for c in codes) or None, "aviation": False,
            "status": stat, "status_published": s(r.get("Status")), "status_date": stat_date,
            "cease_date": stat_date if stat in ("cancelled", "revoked") else None,
            "listed_current": stat in ("active", "reinstated"), "typed": True,
            "mo_activity_codes": codes, "mo_eligible_purchaser_status": ep, "mo_eligible_purchaser_date": ep_date,
            "mo_pool_bond": yes_no(r.get("Pool Bond")), "mo_permissive_supplier": yes_no(r.get("Permissive Supplier")),
        }


PARSERS = {"tx": rows_tx, "wa_lic": rows_wa_lic, "wa_users": rows_wa_users, "mo": rows_mo}

LIC_FIELDS = ["state_of_licence", "source", "licence_type", "licence_type_label", "aviation", "licence_number",
              "name", "dba", "name_key", "individual", "individual_basis", "street", "city", "state", "state_est",
              "zip5", "country", "lat", "lon",
              "status", "status_published", "status_date", "cease_date", "listed_current", "as_of", "match",
              "mo_activity_codes", "mo_eligible_purchaser_status", "mo_eligible_purchaser_date", "mo_pool_bond",
              "mo_permissive_supplier"]


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--retrieved", default=dt.date.today().isoformat())
    ap.add_argument("--keep-raw", action="store_true")
    ap.add_argument("--reuse-raw", action="store_true", help="use CSVs already in the raw folder instead of re-fetching")
    a = ap.parse_args()
    os.makedirs(RAW, exist_ok=True)
    os.makedirs(STAGE, exist_ok=True)

    given, surnames = samf.load_given_names(REG_AIRCRAFT)
    given_broad, surnames_all = samf.load_given_names(REG_AIRCRAFT, min_first=3, min_last=1)
    log("person screen: %d given names, %d surnames from the FAA registry stage" % (len(given), len(surnames)))
    keys = Keys(ENTITY_KEYS)
    log("entity keys built %s: %d name_zip5, %d name_state" % (keys.built, len(keys.name_zip5), len(keys.name_state)))

    prov_sources, stats, licences = [], {}, []
    as_of_by_src = {}
    for src in SOURCES:
        meta = json.loads(http_get(meta_url(src)).decode("utf-8"))
        rows_upd = meta.get("rowsUpdatedAt")
        rows_upd = dt.datetime.utcfromtimestamp(rows_upd).strftime("%Y-%m-%d") if rows_upd else None
        period = (((meta.get("metadata") or {}).get("custom_fields") or {}).get("Temporal") or {}).get("Period of Time")
        lic = meta.get("license") or {}
        # WA states the period as a month ("as of November 2026"): use the last day of that month (contract rule).
        as_of, as_of_note = rows_upd, "portal rowsUpdatedAt"
        if period:
            m = re.search(r"as of (January|February|March|April|May|June|July|August|September|October|November|"
                          r"December) (\d{4})", period)
            if m:
                mo = dt.datetime.strptime(m.group(1), "%B").month
                y = int(m.group(2))
                nxt = dt.date(y + (mo == 12), mo % 12 + 1, 1)
                as_of = (nxt - dt.timedelta(days=1)).isoformat()
                as_of_note = ("publisher states '%s'; last day of that month used (portal rowsUpdatedAt %s)"
                              % (m.group(0), rows_upd))
        as_of_by_src[src["key"]] = as_of

        fn = os.path.join(RAW, src["id"] + ".csv")
        if a.reuse_raw and os.path.exists(fn):
            with open(fn, "rb") as f:
                body = f.read()
        else:
            body = http_get(csv_url(src))
            with open(fn + ".part", "wb") as f:
                f.write(body)
            os.replace(fn + ".part", fn)
        text = body.decode("utf-8-sig")
        header = next(csv.reader(io.StringIO(text)))
        if header != src["header"]:
            raise SystemExit("%s: unexpected header %r" % (src["id"], header))
        log("%s: %d bytes, rowsUpdatedAt %s, as_of %s" % (src["id"], len(body), rows_upd, as_of))
        prov_sources.append({
            "url": csv_url(src), "file": src["id"] + ".csv", "retrieved": a.retrieved, "bytes": len(body),
            "sha256": hashlib.sha256(body).hexdigest(), "source_as_of": as_of, "source_as_of_note": as_of_note,
            "title": src["title"], "publisher": src["publisher"], "metadata_url": meta_url(src),
            "landing_url": "https://%s/d/%s" % (src["domain"], src["id"]),
            "licence": ("%s%s (portal licence field)" % (lic.get("name"), (", " + lic["termsLink"]) if lic.get("termsLink") else ""))
                       if lic.get("name") else "no licence stated in the portal metadata",
            "refresh": src["refresh"],
        })

        st = collections.Counter()
        seen = set()
        for r in PARSERS[src["key"]](text):
            st["rows_source"] += 1
            if r["typed"]:
                st["rows_typed"] += 1
            d = r.pop("_dedupe")
            if d in seen:
                st["dropped_exact_duplicate"] += 1
                continue
            seen.add(d)
            r["name"] = clean_name(r["name"])
            if not r["name"]:
                st["dropped_blank_or_redacted_name"] += 1
                continue
            r["dba"] = split_dba(r["name"], clean_name(r["dba"]))
            # person test: flags the row (individual = 1, reason in individual_basis); it never drops the row
            basis = person_basis(r["name"], given, surnames, given_broad, surnames_all, strict=src["key"] in ("tx", "wa_users"))
            r["individual"] = 1 if basis else 0
            r["individual_basis"] = basis
            r["name_key"] = resolve.nm(r["name"])
            if not r["name_key"]:
                st["dropped_blank_or_redacted_name"] += 1
                continue
            nks = [r["name_key"]] + ([resolve.nm(r["dba"])] if r["dba"] else [])
            r["match"] = keys.match(nks, r["zip5"], r["state"] or r["state_est"])
            if not r["typed"] and not r["match"]:
                st["untyped_unmatched_not_kept"] += 1
                if basis:
                    st["individual_untyped_unmatched_not_kept"] += 1
                continue
            if basis:
                st["individual_rows"] += 1
                st["individual_rows_" + ("typed" if r["typed"] else "untyped_matched")] += 1
                st["individual_basis_" + basis] += 1
            r.pop("typed")
            r["state_of_licence"] = src["state"]
            r["source"] = src["id"]
            r["as_of"] = as_of
            st["rows_kept"] += 1
            licences.append(r)
        stats[src["key"]] = dict(st)
        log("%s: %s" % (src["id"], dict(st)))

    # ---------- stage: licences ----------
    lic_fn = os.path.join(STAGE, "licences.jsonl.gz")
    with gzip.open(lic_fn + ".tmp", "wt", encoding="utf-8") as out:
        for r in licences:
            out.write(json.dumps({k: r.get(k) for k in LIC_FIELDS if k in r or not k.startswith("mo_")},
                                 ensure_ascii=False, separators=(",", ":")) + "\n")
    os.replace(lic_fn + ".tmp", lic_fn)
    log("stage licences: %d rows" % len(licences))

    # ---------- holders: one per name_key + zip5 (zip5 null: name_key + state, else state_est, else licence state) ----------
    groups = collections.OrderedDict()
    for r in licences:
        loc = r["state"] or r["state_est"] or r["state_of_licence"]
        hk = (r["name_key"], r["zip5"]) if r["zip5"] else (r["name_key"], None, loc)
        groups.setdefault(hk, []).append(r)
    holders = []
    for hk, rs in groups.items():
        names = collections.Counter(r["name"] for r in rs)
        dbas = collections.Counter(r["dba"] for r in rs if r["dba"])
        types = sorted({"%s %s" % (r["state_of_licence"], r["licence_type_label"] or "type not published") for r in rs})
        cur = [r for r in rs if r["listed_current"]]
        first = lambda f: next((r[f] for r in rs if r.get(f)), None)  # noqa: E731
        holders.append({
            "name_key": hk[0], "zip5": hk[1], "name": names.most_common(1)[0][0],
            "dba": dbas.most_common(1)[0][0] if dbas else None,
            "street": first("street"), "city": first("city"), "state": first("state"), "state_est": first("state_est"),
            "country": first("country"),
            "states_of_licence": sorted({r["state_of_licence"] for r in rs}),
            "licence_types": types,
            "current_licence_types": sorted({"%s %s" % (r["state_of_licence"], r["licence_type_label"] or "type not published")
                                             for r in cur}),
            "n_licences": len(rs), "n_current": len(cur),
            "aviation": any(r["aviation"] for r in rs), "aviation_current": any(r["aviation"] for r in cur),
            "match": next((r["match"] for r in rs if r["match"]), None),
            "individual": 1 if any(r["individual"] for r in rs) else 0,
            "individual_basis": first("individual_basis"),
            "as_of": min(r["as_of"] for r in rs if r["as_of"]),
        })
    hold_fn = os.path.join(STAGE, "holders.jsonl.gz")
    with gzip.open(hold_fn + ".tmp", "wt", encoding="utf-8") as out:
        for h in holders:
            out.write(json.dumps(h, ensure_ascii=False, separators=(",", ":")) + "\n")
    os.replace(hold_fn + ".tmp", hold_fn)
    log("stage holders: %d rows" % len(holders))

    # ---------- match-rate and summary counts ----------
    match_lic = collections.Counter(r["match"] or "none" for r in licences)
    match_typed = collections.Counter(r["match"] or "none" for r in licences
                                      if not (r["state_of_licence"] == "TX" and r["licence_type"] is None))
    match_aviation = collections.Counter(r["match"] or "none" for r in licences if r["aviation"])
    match_hold = collections.Counter(h["match"] or "none" for h in holders)
    by_type = collections.Counter((r["state_of_licence"], r["licence_type_label"] or "type not published", r["aviation"])
                                  for r in licences)
    indiv_lic = sum(1 for r in licences if r["individual"])
    indiv_hold = sum(1 for h in holders if h["individual"])
    indiv_out_of_scope = sum(v.get("individual_untyped_unmatched_not_kept", 0) for v in stats.values())

    # ---------- web ----------
    web_rows = []
    for h in holders:
        if h["n_current"] == 0 or not (h["aviation_current"] or h["match"]):
            continue
        web_rows.append([h["name"], h["dba"], h["city"], h["state"] or h["state_est"], h["zip5"],
                         ", ".join(h["states_of_licence"]), "; ".join(h["current_licence_types"]),
                         h["aviation_current"], h["match"] is not None, h["individual"], h["as_of"]])
    web_rows.sort(key=lambda x: (not x[7], x[3] or "~", x[0]))
    srcs_as_of = sorted(set(as_of_by_src.values()))
    web = {
        "dataset": DS,
        "title": "Fuel licence holders (Texas, Washington, Missouri): aviation fuel dealers and resolved companies",
        "source_url": "; ".join("https://%s/d/%s" % (x["domain"], x["id"]) for x in SOURCES),
        "retrieved": a.retrieved,
        "source_as_of": srcs_as_of[0],
        "note": ("One row per licence holder (same normalised name and ZIP; holders without a ZIP, which is all of the "
                 "Washington fuel-tax licence file, are grouped on name and state). Rows shown: every holder with a "
                 "current aviation-fuel licence (TX licence types containing AVIATION, WA Aircraft Fuel Distributor, WA "
                 "certified aircraft fuel users), then every other holder with a current licence whose name matches a "
                 "company the portal already resolved; sorted aviation first, then by state and name. 'Current' = listed "
                 "in the Texas and Washington aircraft-fuel-user files, Active in the Washington licence file, ACTIVE or "
                 "REINSTATED in the Missouri file. State is the published address state; for Texas, which publishes only "
                 "city and ZIP, it is derived from the ZIP prefix. Licence types are prefixed by the licensing state. "
                 "Source dates: TX %s (portal update), WA %s (publisher: as of November 2026, month end used), "
                 "MO %s (publisher's last update). Sole proprietors and individual licence holders are listed as "
                 "published; individual = 1 marks a holder whose name reads as a person, so the list can be narrowed to "
                 "organisations. Licence and taxpayer numbers are not shown." % (as_of_by_src["tx"], as_of_by_src["wa_lic"], as_of_by_src["mo"])),
        "cols": ["name", "dba", "city", "state", "zip5", "licensed_in", "current_licence_types", "aviation_fuel",
                 "matched_to_resolved_company", "individual", "as_of"],
        "rows": web_rows,
    }
    with open(WEB_PATH, "w", encoding="utf-8") as f:
        json.dump(web, f, ensure_ascii=False, separators=(",", ":"))
    log("web: %d rows, %d bytes" % (len(web_rows), os.path.getsize(WEB_PATH)))

    # ---------- provenance ----------
    n_src = sum(v["rows_source"] for v in stats.values())
    prov = {
        "dataset": DS,
        "title": "State fuel-tax licence holders (Texas, Washington, Missouri) with an aviation-fuel flag",
        "publisher": "Texas Comptroller of Public Accounts; Washington State Department of Licensing; Missouri Department of Revenue",
        "sources": prov_sources,
        "licence": ("TX 3fc3-wv7y: Public Domain (portal licence field). WA hkzi-c5cu and 4fmy-f43r: Open Data Commons "
                    "Open Database License 1.0 (http://opendatacommons.org/licenses/odbl/1.0/), attribution and "
                    "share-alike on derived databases that are redistributed. MO kf27-upwz: no licence stated in the "
                    "portal metadata or on the Department of Revenue licensee page; reuse terms unconfirmed."),
        "refresh": "; ".join("%s %s" % (x["id"], x["refresh"]) for x in SOURCES),
        "filters": ("All four files are read whole. Kept as licences: every row with a published licence type (all TX "
                    "rows with a License Type, all WA licence rows of every status, all WA certified aircraft fuel users, "
                    "all MO licensees of every status), because every one is a fuel licence holder (the fueling sector). "
                    "TX rows with a blank License Type are kept only when the name (or the part after DBA) matches a "
                    "company the layer already resolved (entity_keys.json.gz built %s): resolve.nm(name)|zip5, else "
                    "resolve.nm(name)|state_est. Exact duplicate source rows are kept once. Dropped before staging: blank "
                    "or redacted names only; rows that read as a person are kept and flagged (person_rule) and pass "
                    "through the same scope rule as every other row. The Texas Taxpayer ID is read only "
                    "to detect duplicate rows and is never staged. Aviation flag: TX License Type contains the word "
                    "AVIATION (AVIATION FUEL DEALER, DIESEL FUEL DISTRIBUTOR-AVIATION DEALER, GASOLINE "
                    "DISTRIBUTOR-AVIATION DEALER); WA License Type 'Aircraft Fuel Distributor' and every row of the WA "
                    "Aircraft Fuel Users file (certified to use aviation or jet fuel); MO never (activity codes S "
                    "Supplier, P Permissive Supplier, D Distributor, C Transporter, T Terminal Operator are motor-fuel "
                    "classes and none names aviation fuel)." % keys.built),
        "person_rule": ("Rows are kept as published and flagged, never dropped, blanked or masked for reading as a person. "
                        "individual = 1 when sam_fpds_entities.person_name_basis(name, given, surnames) returns a reason "
                        "(no business word and the shape of an individual's name: middle initial, common given "
                        "names/surnames counted from the FAA registry's individual registrants, or a common given name "
                        "first), or when one of the local rules in person_basis fires ('initials': 2 to 4 alphabetic words, "
                        "no business word, two or more one-letter words, e.g. 'F M LAST'; also dba_person, et_al, "
                        "ends_in_name, given_first_broad, uncommon_words, surname_only, strict_no_company_word); the "
                        "reason is in individual_basis. None of the sources marks rows as individuals or sole proprietors, "
                        "so the flag is name-based. Flagged rows meet the same scope rule as all rows: Texas rows with a "
                        "blank License Type are kept only when they match a resolved company."),
        "person_rows_dropped": 0,
        "individual_rows": {"licences": indiv_lic, "holders": indiv_hold, "web": sum(1 for x in web_rows if x[9])},
        "individual_rows_detail": {
            "tx_blank_type_individual_rows_out_of_scope": indiv_out_of_scope,
            "by_source": {k: {x: v[x] for x in v if x.startswith("individual_")} for k, v in stats.items()},
        },
        "tables": {
            "licences": {
                "rows_source": n_src,
                "rows_kept": len(licences),
                "individual_rows": indiv_lic,
                "rows_source_note": "rows_source = data rows across the four CSVs; by_source gives each file's counts "
                                    "(rows_typed = rows with a published licence type).",
                "by_source": stats,
                "by_type": [{"state_of_licence": k[0], "licence_type": k[1], "aviation": k[2], "rows": v}
                            for k, v in sorted(by_type.items())],
                "match": dict(match_lic),
                "match_rows_with_published_type": dict(match_typed),
                "match_aviation_rows": dict(match_aviation),
                "fields": {
                    "state_of_licence": "state that issued the licence or certification (TX, WA, MO)",
                    "source": "Socrata dataset id the row comes from (3fc3-wv7y TX, hkzi-c5cu WA licences, 4fmy-f43r WA aircraft fuel users, kf27-upwz MO)",
                    "licence_type": "licence type as published: TX License Type (null when blank), WA License Type, 'Aircraft Fuel User (certified)' for the WA users file (the file is the certification list itself), MO Activity Type(s) codes as published (e.g. 'S,P,D')",
                    "licence_type_label": "readable type: same as licence_type for TX and WA; MO codes decoded (S Supplier, P Permissive Supplier, D Distributor, C Transporter, T Terminal Operator) and joined with '; '",
                    "aviation": "true when the licence type covers aviation fuel (rule in filters)",
                    "licence_number": "WA License Number or MO License Number as published; null for TX (no licence number published) and WA aircraft fuel users",
                    "name": "licensee name as published (TX Name, WA Business Name, MO 'DBA Company Name')",
                    "dba": "WA Alternate Business Name; otherwise the part of the name after a DBA/FKA/AKA marker; null when none",
                    "name_key": "resolve.nm(name): normalised matching name",
                    "individual": "1 when the name reads as a person or sole proprietor (person_rule), else 0",
                    "individual_basis": "which person rule fired (e.g. initial, given_name, given_first, initials, et_al, dba_person, strict_no_company_word); null when individual = 0",
                    "street": "MO Mailing Address only (the only source with a street line); null elsewhere",
                    "city": "TX City, WA users City, MO City; null for WA licences (no city published)",
                    "state": "published address state: WA licence 'State' (licensee's home state), WA users State, MO State; null for TX (not published)",
                    "state_est": "TX only: state derived from the first three digits of the published ZIP (USPS ZIP3 ranges in the script); null elsewhere",
                    "zip5": "first five digits of the published ZIP (TX Zip, MO Zip Code for US addresses; MO values published as 4 digits for CT, MA and NJ addresses get their lost leading zero back); null for WA (not published) and non-US addresses",
                    "country": "'US' when the published state is a US state or territory code; null otherwise (MO lists a few Canadian addresses) and for TX",
                    "lat": "WA aircraft fuel users only: latitude from the Business Location point", "lon": "WA aircraft fuel users only: longitude from the Business Location point",
                    "status": "licence status, lower case: WA License Status (active, cancelled), MO status word (active, cancelled, revoked, reinstated; spelling variants of cancelled folded), 'certified' for WA aircraft fuel users, null for TX (no status published)",
                    "status_published": "status text as published (WA License Status, MO Status incl. its date); null for TX and WA users",
                    "status_date": "MO only: ISO date printed after the status word (date the published status took effect; 2-digit years read as 20YY up to the current year, else 19YY)",
                    "cease_date": "WA Cease Date (ISO); for MO the status_date of CANCELLED or REVOKED rows; null otherwise",
                    "listed_current": "true when the source lists the licence as current: every TX row and WA aircraft fuel user (current-holder files), WA status Active, MO status ACTIVE or REINSTATED",
                    "as_of": "source_as_of of the row's file (ISO date)",
                    "match": "first entity key the row matches in entity_keys.json.gz: 'name_zip5' (name_key or dba key + zip5), else 'name_state' (+ state, or state_est for TX); null when none. uei, dot and cage are not published by these sources",
                    "mo_activity_codes": "MO only: list of activity codes parsed from Activity Type(s)",
                    "mo_eligible_purchaser_status": "MO only: Eligible Purchaser status word (active, cancelled, revoked, reinstated; null when NA); eligible purchaser = distributor authorised to buy motor fuel tax-deferred",
                    "mo_eligible_purchaser_date": "MO only: ISO date printed after the Eligible Purchaser status",
                    "mo_pool_bond": "MO only: Pool Bond YES/NO as boolean (null for other values)",
                    "mo_permissive_supplier": "MO only: Permissive Supplier YES/NO as boolean (null for other values)",
                }},
            "holders": {
                "rows_source": len(licences),
                "rows_kept": len(holders),
                "individual_rows": indiv_hold,
                "rows_source_note": "built from the licences table (rows_source = kept licences)",
                "match": dict(match_hold),
                "fields": {
                    "name_key": "resolve.nm(name)", "zip5": "zip5 shared by the grouped licences; null for holders grouped on name_key + state (no ZIP published)",
                    "name": "most frequent published name among the holder's licences", "dba": "most frequent dba, if any",
                    "street": "first non-null street (MO only)", "city": "first non-null city", "state": "first non-null published state",
                    "state_est": "first non-null ZIP-derived state (TX)", "country": "first non-null country",
                    "states_of_licence": "states whose licences the holder appears in",
                    "licence_types": "'<state> <licence_type_label>' for every licence of the holder ('type not published' for TX blank types)",
                    "current_licence_types": "same, for licences with listed_current true",
                    "n_licences": "licence rows grouped into the holder", "n_current": "of which listed_current",
                    "aviation": "any of the holder's licences has aviation true", "aviation_current": "any current licence has aviation true",
                    "match": "first non-null match of the holder's licences", "as_of": "oldest as_of among the holder's licences",
                    "individual": "1 when any of the holder's licences has individual = 1 (same name, so in practice all or none)",
                    "individual_basis": "first non-null individual_basis among the holder's licences",
                },
                "grouping": "name_key + zip5; licences with no zip5 group on name_key + (state, else state_est, else state_of_licence)",
            },
        },
        "keys": ["name", "dba", "name_key", "city", "state", "state_est (TX, ZIP-derived)", "zip5", "street (MO)",
                 "lat/lon (WA aircraft fuel users)", "licence_number (WA, MO; per state)"],
        "gaps": [
            "The Texas Taxpayer ID is not staged: it is a taxpayer identification number and, for many holders, contains the federal EIN, which this layer never stores. Texas rows therefore join on name + ZIP (or name + ZIP-derived state), not on the taxpayer number the Texas franchise registry uses.",
            "Texas publishes no street, no state and no licence status or dates; state_est is derived from the ZIP prefix. Most Texas rows (blank License Type) do not say which fuels licence they hold; those rows are kept only when they match a resolved company.",
            "Washington's fuel-tax licence file has no address, city or ZIP, so it can only match on name + licensee home state. Washington publishes no issue dates; only a Cease Date.",
            "No source publishes licence issue or expiry dates. Missouri's status date is the date the current status took effect, not necessarily the original issue date.",
            "Missouri's licence classes are motor-fuel classes; airlines and airport fuel companies appear there as suppliers, but the licence does not name aviation fuel, so aviation is false for every Missouri row. No volumes, gallons or tax amounts are published by any of the three states.",
            "A licence does not prove the holder sells fuel to third parties: Texas aviation fuel dealers include airlines and operators fuelling their own aircraft as well as FBOs.",
            "Missouri's terms of reuse are not stated (no licence in the portal metadata); Washington's files are ODbL, which requires share-alike if a derived database is redistributed.",
            "Includes sole proprietors and individual registrants as published (name, city, ZIP and, for Missouri, the mailing address). individual = 1 marks rows whose name reads as a person; the test is name-based only (no source flags individuals), so it can miss individuals with uncommon names and flag a few businesses that read like a person's name. Filter on individual = 0 for organisations only.",
        ],
        "script": "data/public/fetch/%s.py" % DS,
    }
    with open(PROV_PATH, "w", encoding="utf-8") as f:
        json.dump(prov, f, ensure_ascii=False, indent=1)
    log("provenance -> %s" % PROV_PATH)
    summary = {"licences": len(licences), "holders": len(holders), "match_licences": dict(match_lic),
               "match_typed": dict(match_typed), "match_aviation": dict(match_aviation),
               "match_holders": dict(match_hold), "person_rows_dropped": 0,
               "individual_rows": {"licences": indiv_lic, "holders": indiv_hold},
               "individual_out_of_scope_tx_blank_type": indiv_out_of_scope, "web_rows": len(web_rows)}
    print(json.dumps(summary))

    if not a.keep_raw:
        for src in SOURCES:
            fn = os.path.join(RAW, src["id"] + ".csv")
            if os.path.exists(fn):
                os.remove(fn)
        log("raw CSVs deleted")


if __name__ == "__main__":
    main()
