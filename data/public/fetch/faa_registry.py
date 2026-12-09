#!/usr/bin/env python3
"""FAA Releasable Aircraft Registry -> ATL public-data layer (dataset id: faa_registry).

Source
    Federal Aviation Administration, Releasable Aircraft Database download.
    Landing page: https://www.faa.gov/licenses_certificates/aircraft_certification/aircraft_registry/releasable_aircraft_download
    File:         https://registry.faa.gov/database/ReleasableAircraft.zip   (GET only; HEAD returns 503)
    Dictionary:   https://registry.faa.gov/database/ardata.pdf
    Refreshed by the FAA daily at 11:30 pm US Central. No key, no login.

What it reads
    MASTER.txt (one row per N-number on the register), ACFTREF.txt (make/model/type by MFR MDL CODE) and
    ENGINE.txt (engine make/model by ENG MFR MDL), streamed straight out of the ZIP (never extracted).
    DEREG, DEALER, DOCINDEX and RESERVED are not read (DEREG alone is ~278 MB of history the tools do not show).

Filters
    aircraft  : every MASTER row is kept (all status codes) with every published value (name, street, street2,
                other names) as the FAA releases it. Each row carries individual (0/1): 1 when person_basis()
                says the registrant is a private person or sole proprietor (type 1 unless the name has a
                legal-entity word such as INC/LLC/CORP/AIRLINES; co-owned or partnership names with no business
                word; persons acting as trustee). is_person and person_basis stay for code that reads them.
    owners    : status V (valid registration) rows with a published name (blank names excluded), people
                included and flagged individual, grouped by (normalised name, state) with counts by class and
                the registrant-type mix.
    models    : counts by (mfr, model) over status V rows (and over all rows), with class and family.
    web file  : top 300 owners ranked by jets + turboprops (status V, people included, individual column),
                plus US-registered status-V counts for commercial jet/turboprop families (A320, 737, E-Jets, CRJ,
                ATR, Dash 8, A220).

Outputs
    <stage-dir>/aircraft.jsonl.gz, owners.jsonl.gz, models.jsonl.gz   (default ~/ATL/public-data-cache/stage/faa_registry)
    data/public/provenance/faa_registry.json
    data/public/web/faa_registry.json   (<= 2 MB)
    The raw ZIP in <raw-dir> (default ~/ATL/public-data-cache/raw/faa_registry) is deleted at the end unless
    --keep-raw is given. The sample/ folder next to it is left alone.

Usage
    python3 data/public/fetch/faa_registry.py [--raw-dir DIR] [--stage-dir DIR] [--no-download] [--keep-raw]

Python 3.9, standard library only.
"""

import argparse
import collections
import csv
import datetime
import gzip
import hashlib
import io
import json
import os
import re
import sys
import urllib.request
import zipfile

DATASET = "faa_registry"
TITLE = "FAA Releasable Aircraft Registry"
PUBLISHER = "Federal Aviation Administration"
LANDING_URL = ("https://www.faa.gov/licenses_certificates/aircraft_certification/"
               "aircraft_registry/releasable_aircraft_download")
ZIP_URL = "https://registry.faa.gov/database/ReleasableAircraft.zip"
DICT_URL = "https://registry.faa.gov/database/ardata.pdf"
ZIP_NAME = "ReleasableAircraft.zip"
USER_AGENT = "public-data-fetch/1.0"

HERE = os.path.dirname(os.path.abspath(__file__))
REPO_ROOT = os.path.abspath(os.path.join(HERE, "..", "..", ".."))
DEFAULT_RAW = os.path.expanduser("~/ATL/public-data-cache/raw/" + DATASET)
DEFAULT_STAGE = os.path.expanduser("~/ATL/public-data-cache/stage/" + DATASET)
PROV_PATH = os.path.join(REPO_ROOT, "data", "public", "provenance", DATASET + ".json")
WEB_PATH = os.path.join(REPO_ROOT, "data", "public", "web", DATASET + ".json")

WEB_TOP_N = 300
WEB_MAX_BYTES = 2 * 1024 * 1024

# --- code tables (ardata.pdf) -------------------------------------------------------------------
TYPE_AIRCRAFT = {"1": "Glider", "2": "Balloon", "3": "Blimp/Dirigible", "4": "Fixed wing single engine",
                 "5": "Fixed wing multi engine", "6": "Rotorcraft", "7": "Weight-shift-control",
                 "8": "Powered parachute", "9": "Gyroplane", "H": "Hybrid lift", "O": "Other"}
TYPE_ENGINE = {"0": "None", "1": "Reciprocating", "2": "Turbo-prop", "3": "Turbo-shaft", "4": "Turbo-jet",
               "5": "Turbo-fan", "6": "Ramjet", "7": "2 Cycle", "8": "4 Cycle", "9": "Unknown",
               "10": "Electric", "11": "Rotary"}
REGISTRANT_TYPE = {"1": "Individual", "2": "Partnership", "3": "Corporation", "4": "Co-owned",
                   "5": "Government", "7": "LLC", "8": "Non-citizen corporation", "9": "Non-citizen co-owned"}

# Commercial family rules: regex on ACFTREF MODEL (case-insensitive), class jet/turboprop only.
FAMILIES = [
    ("A320 family", re.compile(r"^A3(18|19|20|21)-", re.I), None),
    ("737 family", re.compile(r"^737-", re.I), "BOEING"),
    ("E-Jets", re.compile(r"^((ERJ ?|EMB-?)1(70|75|90|95)-|E1(70|75|90|95))", re.I), None),
    ("CRJ", re.compile(r"^CL-600-2(B19|C10|C11|D15|D24|E25)", re.I), None),
    ("ATR", re.compile(r"^ATR", re.I), None),
    ("Dash 8", re.compile(r"^DHC-?8", re.I), None),
    ("A220", re.compile(r"^BD-500-", re.I), None),
]
# Sub-variants for the fleet view (derived from the model string only).
NEO_RE = re.compile(r"^A3(19|20|21)-2\d\dN[XY]?$", re.I)      # e.g. A320-251N, A321-253NX
MAX_RE = re.compile(r"^737-(7|8|9|10|8200)$", re.I)           # 737 MAX series designations

BUSINESS_WORDS = re.compile(
    r"\b(LLC|LC|INC|INCORPORATED|CORP|CORPORATION|CO|COMPANY|LTD|LIMITED|LP|LLP|PLLC|PC|PA|NA|"
    r"TRUST|TRUSTS|BANK|BANCORP|AIRLINES?|AIRWAYS|AIR|AVIATION|AVIATIONS|AERO|AEROSPACE|"
    r"AIRCRAFT|JET|JETS|LEASING|LEASE|CAPITAL|HOLDINGS?|GROUP|PARTNERS|PARTNERSHIP|ENTERPRISES?|"
    r"SERVICES?|SOLUTIONS|INDUSTRIES|INTERNATIONAL|FOUNDATION|ASSOCIATION|ASSN|CLUB|UNIVERSITY|UNIV|COLLEGE|"
    r"SCHOOL|CHURCH|MINISTRIES|COUNTY|CITY|STATE|DEPARTMENT|DEPT|AUTHORITY|BOARD|FUND|VENTURES|MANAGEMENT|"
    r"FLIGHT|FLYING|HELICOPTERS?|CHARTER|EXPRESS|CARGO|LOGISTICS|SYSTEMS|TECHNOLOGIES|LABS?|"
    r"INVESTMENTS?|PROPERTIES|FARMS?|RANCH|USA|AMERICA|AMERICAN|UNITED|NATIONAL|GMBH|SA|AG|BV|PLC)\b")
# Legal-entity words that make a type-1 (Individual) registration a company. They only count after the first
# word: FAA names read LAST FIRST, and Bank, Co and Na are also surnames.
COMPANY_FORM = re.compile(
    r"\b(LLC|INC|INCORPORATED|CORP|CORPORATION|CO|COMPANY|LTD|LIMITED|LP|LLP|PLLC|AIRLINES?|AIRWAYS|"
    r"AIR LINES|BANK|BANCORP|NA)\b")
# A trustee registration: 'LAST FIRST TRUSTEE', 'LAST FIRST CO-TRUSTEE', or a family/revocable/living trust.
TRUSTEE_RE = re.compile(r"\b(TRUSTEES?|TTEES?|COTRUSTEES?)\b")
FAMILY_TRUST_RE = re.compile(r"\b(FAMILY|REVOCABLE|IRREVOCABLE|LIVING)( LIVING)? TRUST\b")
TRUST_VOCAB_RE = re.compile(r"\b(COTRUSTEES?|TRUSTEES?|TTEES?|SUCCESSOR|DATED|DTD|UA|AGREEMENT|DECLARATION|OF|THE|"
                            r"AND|ETAL|ET AL|AS|JR|SR|II|III|IV)\b")
DBA_RE = re.compile(r"\bDBA\b")


def log(*a):
    print(*a, file=sys.stderr, flush=True)


# --- helpers ------------------------------------------------------------------------------------
def blank_to_none(v):
    v = (v or "").strip()
    return v or None


def to_int(v, zero_is_null=False):
    v = (v or "").strip()
    if not v:
        return None
    try:
        n = int(v)
    except ValueError:
        return None
    if zero_is_null and n == 0:
        return None
    return n


def to_iso_date(v):
    v = (v or "").strip()
    if len(v) != 8 or not v.isdigit():
        return None
    try:
        return datetime.date(int(v[:4]), int(v[4:6]), int(v[6:])).isoformat()
    except ValueError:
        return None


def zip5(v):
    d = re.sub(r"\D", "", v or "")
    return d[:5] if len(d) >= 5 else None


def name_key(name):
    """Aggregation key only (display keeps the published name)."""
    s = (name or "").upper().replace("&", " AND ")
    s = re.sub(r"[^A-Z0-9]+", " ", s).strip()
    s = re.sub(r"\bL L C\b", "LLC", s)
    s = re.sub(r"\bN A\b", "NA", s)
    toks = s.split()
    rep = {"CORPORATION": "CORP", "INCORPORATED": "INC", "COMPANY": "CO", "LIMITED": "LTD"}
    toks = [rep.get(t, t) for t in toks]
    # names are cut at 50 characters, so a trailing CORPORATION can appear as COR, CORPO, CORPORAT ...
    if len(toks) > 1 and len(toks[-1]) >= 3 and "CORPORATION".startswith(toks[-1]):
        toks[-1] = "CORP"
    if toks and toks[0] == "THE":
        toks = toks[1:]
    return " ".join(toks)


def person_norm(name, reg_type):
    """Upper-case, punctuation-free form of a registrant name for the person rules."""
    s = (name or "").upper().replace("&", " AND ")
    s = re.sub(r"\bCO-(?=TRUSTEE|OWNER)", "CO", s)                 # CO-TRUSTEE -> COTRUSTEE
    s = re.sub(r"[^A-Z0-9]+", " ", s).strip()
    for a, b in ((r"\bL L C\b", "LLC"), (r"\bL C\b", "LC"), (r"\bP A\b", "PA"), (r"\bN A\b", "NA"),
                 (r"\bD B A\b", "DBA")):
        s = re.sub(a, b, s)
    if reg_type not in ("3", "7", "8"):        # for a corporation or LLC, 'X CO TRUSTEE' is a company named X CO
        s = re.sub(r"\bCO (TRUSTEES?|OWNERS?)\b", r"CO\1", s)
    return s


def person_basis(reg_type, name):
    """Why a registrant is treated as a private person, or None for a business or government.

    individual  registrant type 1, unless the name carries a legal-entity word after its first word
                (INC, LLC, CORP, CO, LTD, LP, AIRLINES ...; e.g. 'UNITED AIRLINES INC' coded type 1 by the FAA).
                Sole proprietors ('X DBA Y') stay people.
    trustee     any type except 5 (government): a person acting as trustee ('LAST FIRST TRUSTEE',
                'LAST FIRST CO-TRUSTEE') or a family/revocable/living trust, when the name carries no business word,
                no digits and no further 'TRUST' (corporate trustees such as BANK OF UTAH TRUSTEE, WILMINGTON
                TRUST CO TRUSTEE, UMB BANK NA TRUSTEE and owner trusts such as AWAS 2570 TRUST stay businesses).
    co-owned    co-owned registrants (types 4, 9, blank) whose name carries no business word.
    partnership partnerships (type 2) whose name carries no business word (they are named after a partner).
    """
    s = person_norm(name, reg_type)
    if reg_type == "5":
        return None
    if not s:
        return "individual" if reg_type == "1" else ("co-owned" if reg_type in ("4", "9", "") else None)
    if TRUSTEE_RE.search(s) or FAMILY_TRUST_RE.search(s):
        rest = FAMILY_TRUST_RE.sub(" ", s)
        if re.search(r"\bTRUSTS?\b", rest):
            return None
        resid = TRUST_VOCAB_RE.sub(" ", rest)
        if not resid.strip() or re.search(r"\d", resid) or BUSINESS_WORDS.search(resid):
            return None
        return "trustee"
    if reg_type == "1":
        if DBA_RE.search(s):
            return "individual"
        if COMPANY_FORM.search(" ".join(s.split()[1:])):
            return None
        return "individual"
    if reg_type in ("4", "9", "") and not BUSINESS_WORDS.search(s):
        return "co-owned"
    if reg_type == "2" and not BUSINESS_WORDS.search(s):
        return "partnership"
    return None


def is_person(reg_type, name):
    return person_basis(reg_type, name) is not None


# The first-pass rule (before the 2026-12-08 fixes), kept only to count how many rows the current rule moved.
LEGACY_BUSINESS_WORDS = re.compile(
    r"\b(LLC|L L C|INC|INCORPORATED|CORP|CORPORATION|CO|COMPANY|LTD|LIMITED|LP|LLP|PLLC|PC|PA|NA|N A|"
    r"TRUST|TRUSTEE|TRUSTEES|BANK|BANCORP|AIRLINES?|AIRWAYS|AIR|AVIATION|AVIATIONS|AERO|AEROSPACE|"
    r"AIRCRAFT|JET|JETS|LEASING|LEASE|CAPITAL|HOLDINGS?|GROUP|PARTNERS|PARTNERSHIP|ENTERPRISES?|"
    r"SERVICES?|SOLUTIONS|INDUSTRIES|INTERNATIONAL|FOUNDATION|ASSOCIATION|ASSN|CLUB|UNIVERSITY|COLLEGE|"
    r"SCHOOL|CHURCH|MINISTRIES|COUNTY|CITY|STATE|DEPARTMENT|DEPT|AUTHORITY|FUND|VENTURES|MANAGEMENT|"
    r"FLIGHT|FLYING|HELICOPTERS?|CHARTER|EXPRESS|CARGO|LOGISTICS|SYSTEMS|TECHNOLOGIES|LABS?|"
    r"INVESTMENTS?|PROPERTIES|FARMS?|RANCH|USA|AMERICA|AMERICAN|UNITED|NATIONAL|GMBH|SA|AG|BV|PLC)\b")


def legacy_is_person(reg_type, name):
    if reg_type == "1":
        return True
    if reg_type in ("4", "9", ""):
        return not LEGACY_BUSINESS_WORDS.search((name or "").upper())
    return False


def type_mix(counter):
    """'Co-owned 142, LLC 106' from a Counter of registrant type codes (most common first)."""
    return ", ".join("%s %d" % (REGISTRANT_TYPE.get(code, "Not stated"), n)
                     for code, n in sorted(counter.items(), key=lambda kv: (-kv[1], kv[0])))


def classify(acft_type, eng_type):
    if acft_type == "6":
        return "rotorcraft"
    if acft_type in ("4", "5"):
        if eng_type in ("4", "5"):
            return "jet"
        if eng_type == "2":
            return "turboprop"
        if eng_type in ("1", "7", "8", "11"):
            return "piston"
    return "other"


def family_of(mfr, model, cls):
    if cls not in ("jet", "turboprop") or not model:
        return None
    for fam, rx, mfr_need in FAMILIES:
        if rx.search(model) and (mfr_need is None or mfr_need in (mfr or "").upper()):
            return fam
    return None


def read_member(z, member):
    """Yield dict rows from a zip member: BOM-safe, values stripped, empty trailing column dropped."""
    with z.open(member) as fh:
        text = io.TextIOWrapper(fh, encoding="utf-8-sig", newline="")
        reader = csv.reader(text)
        header = [h.strip().lstrip("﻿") for h in next(reader)]
        while header and header[-1] == "":
            header.pop()
        n = len(header)
        for row in reader:
            if not row:
                continue
            yield {header[i]: (row[i].strip() if i < len(row) else "") for i in range(n)}


def write_jsonl_gz(path, rows):
    tmp = path + ".tmp"
    n = 0
    with gzip.open(tmp, "wt", encoding="utf-8", compresslevel=6) as out:
        for r in rows:
            out.write(json.dumps(r, ensure_ascii=False, separators=(",", ":")))
            out.write("\n")
            n += 1
    os.replace(tmp, path)
    return n


def write_json(path, obj, compact=False):
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        if compact:
            json.dump(obj, f, ensure_ascii=False, separators=(",", ":"))
        else:
            json.dump(obj, f, ensure_ascii=False, indent=2)
        f.write("\n")
    os.replace(tmp, path)


def download(url, dest):
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    tmp = dest + ".part"
    with urllib.request.urlopen(req, timeout=120) as resp, open(tmp, "wb") as out:
        while True:
            chunk = resp.read(1 << 20)
            if not chunk:
                break
            out.write(chunk)
    os.replace(tmp, dest)


def sha256_of(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


# --- main ---------------------------------------------------------------------------------------
def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--raw-dir", default=DEFAULT_RAW)
    ap.add_argument("--stage-dir", default=DEFAULT_STAGE)
    ap.add_argument("--no-download", action="store_true", help="use the ZIP already in --raw-dir")
    ap.add_argument("--keep-raw", action="store_true", help="do not delete the raw ZIP at the end")
    ap.add_argument("--retrieved", default=None, help="retrieval date to record (default: file mtime date)")
    args = ap.parse_args()

    os.makedirs(args.raw_dir, exist_ok=True)
    os.makedirs(args.stage_dir, exist_ok=True)
    zpath = os.path.join(args.raw_dir, ZIP_NAME)

    if args.no_download and os.path.exists(zpath):
        log("using existing", zpath)
    else:
        log("downloading", ZIP_URL)
        download(ZIP_URL, zpath)
    zbytes = os.path.getsize(zpath)
    zsha = sha256_of(zpath)
    retrieved = args.retrieved or datetime.date.fromtimestamp(os.path.getmtime(zpath)).isoformat()
    log("zip bytes", zbytes, "sha256", zsha, "retrieved", retrieved)

    z = zipfile.ZipFile(zpath)
    members = {i.filename: i for i in z.infolist()}
    for need in ("MASTER.txt", "ACFTREF.txt", "ENGINE.txt"):
        if need not in members:
            raise SystemExit("missing member %s in zip" % need)
    mdt = members["MASTER.txt"].date_time
    source_as_of = datetime.date(mdt[0], mdt[1], mdt[2]).isoformat()
    member_dates = {k: "%04d-%02d-%02d %02d:%02d" % members[k].date_time[:5]
                    for k in ("MASTER.txt", "ACFTREF.txt", "ENGINE.txt")}
    log("member timestamps", member_dates)

    # reference tables
    acft = {}
    n_acftref = 0
    for r in read_member(z, "ACFTREF.txt"):
        n_acftref += 1
        acft[r["CODE"]] = r
    eng = {}
    n_engine = 0
    for r in read_member(z, "ENGINE.txt"):
        n_engine += 1
        eng[r["CODE"]] = r
    log("ACFTREF rows", n_acftref, "ENGINE rows", n_engine)

    # pass over MASTER
    stats = collections.Counter()
    owners = {}
    models = {}
    person_names = set()
    type_mismatch = 0
    fam_models = collections.defaultdict(collections.Counter)
    fam_owners = collections.defaultdict(collections.Counter)
    owner_display = {}
    moved_to_company_names = collections.Counter()
    type1_company_names = collections.Counter()
    moved_to_person_basis = collections.Counter()
    seen_n = set()

    def aircraft_rows():
        nonlocal type_mismatch
        for r in read_member(z, "MASTER.txt"):
            stats["master_rows"] += 1
            nnum = r.get("N-NUMBER", "")
            if not nnum:
                stats["blank_n_number"] += 1
            n_number = "N" + nnum if nnum else None
            if n_number in seen_n:
                stats["dup_n_number"] += 1
            seen_n.add(n_number)

            code = r.get("MFR MDL CODE", "")
            ref = acft.get(code)
            if ref is None:
                stats["acftref_miss"] += 1
                ref = {}
            ecode = r.get("ENG MFR MDL", "")
            eref = None
            if ecode:
                eref = eng.get(ecode)
                if eref is None:
                    stats["engine_miss"] += 1
            else:
                stats["engine_blank"] += 1

            t_acft = ref.get("TYPE-ACFT") or r.get("TYPE AIRCRAFT", "")
            t_eng = ref.get("TYPE-ENG") or r.get("TYPE ENGINE", "")
            if ref and r.get("TYPE AIRCRAFT", "") and ref.get("TYPE-ACFT") != r.get("TYPE AIRCRAFT"):
                type_mismatch += 1
            cls = classify(t_acft, t_eng)
            mfr = blank_to_none(ref.get("MFR"))
            model = blank_to_none(ref.get("MODEL"))
            fam = family_of(mfr, model, cls)

            reg_type = r.get("TYPE REGISTRANT", "")
            name = blank_to_none(r.get("NAME"))
            basis = person_basis(reg_type, name)
            person = basis is not None
            v = (blank_to_none(r.get("STATUS CODE")) == "V")
            was = legacy_is_person(reg_type, name)
            if was != person:
                stats["moved_to_%s_%s" % ("person" if person else "company", "v" if v else "other")] += 1
                if v and not person:
                    moved_to_company_names[name] += 1
                if v and person:
                    moved_to_person_basis[basis] += 1
            if basis:
                stats["person_" + basis] += 1
            if reg_type == "1" and not person:
                stats["type1_company"] += 1
                if v:
                    stats["type1_company_v"] += 1
                    type1_company_names[name] += 1
            status = blank_to_none(r.get("STATUS CODE"))
            state = blank_to_none(r.get("STATE"))
            city = blank_to_none(r.get("CITY"))
            if person and name:
                person_names.add(name_key(name))

            others = [r.get("OTHER NAMES(%d)" % i, "") for i in range(1, 6)]
            others = [o for o in others if o]

            row = {
                "n_number": n_number,
                "serial": blank_to_none(r.get("SERIAL NUMBER")),
                "mfr_mdl_code": blank_to_none(code),
                "mfr": mfr,
                "model": model,
                "type_aircraft": blank_to_none(t_acft),
                "type_engine": blank_to_none(t_eng),
                "class": cls,
                "family": fam,
                "engine_mfr": blank_to_none(eref.get("MFR")) if eref else None,
                "engine_model": blank_to_none(eref.get("MODEL")) if eref else None,
                "engine_hp": to_int(eref.get("HORSEPOWER"), zero_is_null=True) if eref else None,
                "engine_thrust_lbf": to_int(eref.get("THRUST"), zero_is_null=True) if eref else None,
                "engines": to_int(ref.get("NO-ENG"), zero_is_null=True),
                "seats": to_int(ref.get("NO-SEATS"), zero_is_null=True),
                "weight_class": blank_to_none(ref.get("AC-WEIGHT")),
                "year_mfr": to_int(r.get("YEAR MFR"), zero_is_null=True),
                "registrant_type": blank_to_none(reg_type),
                "is_person": person,
                "person_basis": basis,
                "individual": 1 if person else 0,
                "name": name,
                "street": blank_to_none(r.get("STREET")),
                "street2": blank_to_none(r.get("STREET2")),
                "city": city,
                "state": state,
                "zip5": zip5(r.get("ZIP CODE")),
                "country": blank_to_none(r.get("COUNTRY")),
                "region": blank_to_none(r.get("REGION")),
                "status_code": status,
                "certification": blank_to_none(r.get("CERTIFICATION")),
                "cert_issue_date": to_iso_date(r.get("CERT ISSUE DATE")),
                "last_action_date": to_iso_date(r.get("LAST ACTION DATE")),
                "airworthiness_date": to_iso_date(r.get("AIR WORTH DATE")),
                "expiration_date": to_iso_date(r.get("EXPIRATION DATE")),
                "mode_s_hex": blank_to_none(r.get("MODE S CODE HEX")),
                "fractional": (r.get("FRACT OWNER", "") == "Y"),
                "other_names": others or None,
                "kit_mfr": blank_to_none(r.get("KIT MFR")),
                "kit_model": blank_to_none(r.get("KIT MODEL")),
            }
            stats["class_" + cls] += 1
            stats["status_" + (status or "blank")] += 1
            if person:
                stats["person_rows"] += 1

            # models aggregate
            mk = (mfr, model)
            m = models.get(mk)
            if m is None:
                m = models[mk] = {"mfr": mfr, "model": model, "class": cls, "family": fam,
                                  "type_aircraft": blank_to_none(t_acft), "type_engine": blank_to_none(t_eng),
                                  "aircraft_all": 0, "aircraft_v": 0}
            m["aircraft_all"] += 1

            if status == "V":
                m["aircraft_v"] += 1
                if fam:
                    fam_models[fam][(mfr, model)] += 1
                if name:
                    key = (name_key(name), state)
                    o = owners.get(key)
                    if o is None:
                        o = owners[key] = {"names": collections.Counter(), "types": collections.Counter(),
                                           "bases": collections.Counter(),
                                           "cities": collections.Counter(), "zips": collections.Counter(),
                                           "country": collections.Counter(), "models": collections.Counter(),
                                           "jet": 0, "turboprop": 0, "piston": 0, "rotorcraft": 0, "other": 0,
                                           "aircraft": 0, "fractional": 0}
                    o["names"][name] += 1
                    o["types"][reg_type] += 1
                    if basis:
                        o["bases"][basis] += 1
                    if city:
                        o["cities"][city] += 1
                    if row["zip5"]:
                        o["zips"][row["zip5"]] += 1
                    if row["country"]:
                        o["country"][row["country"]] += 1
                    if model and cls in ("jet", "turboprop"):
                        o["models"][model] += 1
                    o[cls] += 1
                    o["aircraft"] += 1
                    if row["fractional"]:
                        o["fractional"] += 1
                    if fam:
                        fam_owners[fam][key] += 1
                elif name is None:
                    stats["v_blank_name"] += 1
            yield row

    aircraft_path = os.path.join(args.stage_dir, "aircraft.jsonl.gz")
    n_aircraft = write_jsonl_gz(aircraft_path, aircraft_rows())
    log("aircraft staged", n_aircraft, dict(stats))
    log("ACFTREF vs MASTER type-aircraft mismatches", type_mismatch)

    # owners table
    owner_rows = []
    for (nk, state), o in owners.items():
        disp = o["names"].most_common(1)[0][0]
        owner_display[(nk, state)] = disp
        owner_rows.append({
            "name": disp,
            "name_variants": sorted(o["names"]) if len(o["names"]) > 1 else None,
            "name_key": nk,
            "state": state,
            "city": o["cities"].most_common(1)[0][0] if o["cities"] else None,
            "zip5": o["zips"].most_common(1)[0][0] if o["zips"] else None,
            "country": o["country"].most_common(1)[0][0] if o["country"] else None,
            "registrant_type": o["types"].most_common(1)[0][0] or None,
            "registrant_types": type_mix(o["types"]),
            "aircraft": o["aircraft"],
            "jets": o["jet"],
            "turboprops": o["turboprop"],
            "pistons": o["piston"],
            "rotorcraft": o["rotorcraft"],
            "other": o["other"],
            "fractional": o["fractional"],
            "top_models": [[mdl, c] for mdl, c in o["models"].most_common(5)] or None,
            "individual": 1 if o["bases"] else 0,
            "person_basis": o["bases"].most_common(1)[0][0] if o["bases"] else None,
        })
    owner_rows.sort(key=lambda x: (-(x["jets"] + x["turboprops"]), -x["aircraft"], x["name"]))
    n_owners = write_jsonl_gz(os.path.join(args.stage_dir, "owners.jsonl.gz"), owner_rows)
    owners_individual_rows = sum(o["individual"] for o in owner_rows)
    log("owners staged", n_owners, "individual", owners_individual_rows)

    model_rows = sorted(models.values(), key=lambda x: (-x["aircraft_v"], x["mfr"] or "", x["model"] or ""))
    n_models = write_jsonl_gz(os.path.join(args.stage_dir, "models.jsonl.gz"), model_rows)
    log("models staged", n_models)

    # --- web file -------------------------------------------------------------------------------
    cols = ["name", "state", "city", "registrant_types", "individual", "aircraft", "jets", "turboprops",
            "pistons", "rotorcraft", "top_models"]
    top = [o for o in owner_rows if (o["jets"] + o["turboprops"]) > 0][:WEB_TOP_N]
    web_rows = []
    for o in top:
        tm = "; ".join("%s x %d" % (m, c) for m, c in (o["top_models"] or [])[:3]) or None
        web_rows.append([o["name"], o["state"], o["city"], o["registrant_types"], o["individual"], o["aircraft"],
                         o["jets"], o["turboprops"], o["pistons"], o["rotorcraft"], tm])

    families = []
    for fam, _, _ in FAMILIES:
        mc = fam_models.get(fam, collections.Counter())
        total = sum(mc.values())
        entry = {"family": fam, "total": total,
                 "models": [{"mfr": k[0], "model": k[1], "count": c} for k, c in mc.most_common()]}
        if fam == "A320 family":
            entry["neo"] = sum(c for k, c in mc.items() if NEO_RE.search(k[1] or ""))
        if fam == "737 family":
            entry["max"] = sum(c for k, c in mc.items() if MAX_RE.search(k[1] or ""))
        entry["top_registrants"] = [
            {"name": owner_display[k], "state": k[1], "count": c, "individual": 1 if owners[k]["bases"] else 0}
            for k, c in fam_owners.get(fam, collections.Counter()).most_common(10)]
        families.append(entry)
        log("family %-12s %5d  models: %s" % (fam, total, ", ".join(
            "%s|%s=%d" % (k[0], k[1], c) for k, c in mc.most_common())))

    note = ("Rows: the top %d registrants (published name + state) ranked by jets plus turboprops on the US "
            "N-register with status V (valid). Names are grouped on a normalised key (case, punctuation, "
            "CORP/CORPORATION, INC/INCORPORATED, CO/COMPANY, LLC/L L C) and shown in their most common "
            "published form. Includes sole proprietors and individual registrants as published; rows with no "
            "published name are left out. individual is 1 when any of the owner's aircraft reads as a private "
            "person: a registrant of type 1 (Individual); a co-owned or partnership registrant whose name carries "
            "no business word; or a person acting as trustee (a name read as 'LAST FIRST TRUSTEE', or a family, "
            "revocable or living trust). Corporate trustees (e.g. BANK OF UTAH TRUSTEE, WILMINGTON TRUST CO) read "
            "as organisations (individual 0); filter individual = 0 for organisations only. The FAA "
            "codes some companies as type 1; %s status-V aircraft whose type-1 name carries a legal-entity word "
            "after the first word (INC, LLC, CORP, CO, LTD, LP, AIRLINES ...; e.g. UNITED AIRLINES INC) are "
            "counted as companies (individual 0). registrant_types gives the mix of FAA registrant types across each owner's "
            "aircraft (e.g. 'Co-owned 142, LLC 106'). The registrant is the registered owner, not the operator: "
            "trust companies (e.g. Bank of Utah, Wilmington Trust, UMB Bank, TVPX) hold title as trustees for "
            "lessors, financiers and operators they do not name. Owners that opted out under 49 U.S.C. 44114(b) "
            "are absent. 'families' gives US-registered status-V counts by model for commercial jet and "
            "turboprop families (model regex on the FAA aircraft reference file); they are US-register counts "
            "only, not world fleet counts. 'neo' = A319/A320/A321 models ending N/NX/NY; 'max' = "
            "737-7/8/9/10/8200. Class follows the FAA aircraft reference engine-type code as published (it codes "
            "the Cessna T182T, a turbocharged piston, as turboprop)." % (
                len(web_rows), "{:,}".format(stats["type1_company_v"])))
    web = {
        "dataset": DATASET,
        "title": TITLE,
        "source_url": ZIP_URL,
        "retrieved": retrieved,
        "source_as_of": source_as_of,
        "note": note,
        "cols": cols,
        "rows": web_rows,
        "families": families,
        "families_note": "US-registered aircraft with status V, by FAA model designation; not world fleet.",
    }
    write_json(WEB_PATH, web, compact=True)
    web_bytes = os.path.getsize(WEB_PATH)
    log("web file", WEB_PATH, web_bytes, "bytes,", len(web_rows), "rows")

    # --- checks ---------------------------------------------------------------------------------
    problems = []
    if stats["acftref_miss"]:
        problems.append("ACFTREF join misses: %d" % stats["acftref_miss"])
    if stats["engine_miss"]:
        problems.append("ENGINE join misses (non-blank codes): %d" % stats["engine_miss"])
    if stats["dup_n_number"]:
        problems.append("duplicate N-numbers: %d" % stats["dup_n_number"])
    if stats["blank_n_number"]:
        problems.append("blank N-numbers: %d" % stats["blank_n_number"])
    if n_aircraft != stats["master_rows"]:
        problems.append("aircraft rows %d != MASTER rows %d" % (n_aircraft, stats["master_rows"]))
    if web_bytes > WEB_MAX_BYTES:
        problems.append("web file too large: %d bytes" % web_bytes)
    # People are published and flagged. Consistency guard: a web name flagged individual 0 that also appears on
    # a person-coded row (in another state) and carries no business word is logged for review.
    web_names = ([r[0] for r in web_rows if not r[4]] +
                 [t["name"] for f in families for t in f["top_registrants"] if not t["individual"]])
    shared = sorted({n for n in web_names if name_key(n) in person_names})
    leaked = [n for n in shared if not BUSINESS_WORDS.search(n.upper())]
    if shared:
        log("web names flagged individual 0 also seen on person-coded rows elsewhere:", shared)
    coowned = [(o["name"], o["registrant_types"]) for o in top if o["registrant_type"] in ("4", "9", None)]
    log("co-owned / blank-type registrants in web rows (eyeball):", coowned)
    if leaked:
        log("web names flagged individual 0 that read as a person's name (review):", leaked[:10])
    # Guard: an owner flagged individual 0 must not read as a person with the group's most common type.
    trustee_like = [o["name"] for o in owner_rows
                    if not o["individual"] and person_basis(o["registrant_type"] or "", o["name"])]
    if trustee_like:
        problems.append("owners flagged individual 0 whose name reads as a person: %s" % trustee_like[:10])
    log("type-1 (Individual) status-V rows counted as companies:", stats["type1_company_v"],
        type1_company_names.most_common(15))
    log("rows moved vs the first-pass rule:", {k: v for k, v in stats.items() if k.startswith("moved_")},
        "to person by basis (status V):", dict(moved_to_person_basis))
    ua = [o for o in owner_rows if o["name_key"] == "UNITED AIRLINES INC" and o["state"] == "IL"]
    log("UNITED AIRLINES INC (IL):", [(o["aircraft"], o["jets"], o["registrant_types"]) for o in ua])
    fedex = [o for o in owner_rows if o["name_key"].startswith("FEDERAL EXPRESS") and o["state"] == "TN"]
    log("FedEx (TN) owner groups:", [(o["name"], o["name_variants"], o["aircraft"]) for o in fedex])
    fx = [o for o in fedex if o["name_key"] == "FEDERAL EXPRESS CORP"]
    if len(fx) != 1 or len(fx[0]["name_variants"] or []) < 2:
        problems.append("FedEx CORP/CORPORATION variants did not merge into one group")
    for p in problems:
        log("CHECK FAILED:", p)

    # --- provenance -----------------------------------------------------------------------------
    aircraft_fields = {
        "n_number": "Registration mark with leading N (MASTER N-NUMBER, which omits the N)",
        "serial": "Manufacturer serial number (MASTER SERIAL NUMBER)",
        "mfr_mdl_code": "FAA aircraft make/model/series code (MASTER MFR MDL CODE = ACFTREF CODE)",
        "mfr": "Aircraft manufacturer as published (ACFTREF MFR); spellings vary for one maker",
        "model": "Aircraft model designation (ACFTREF MODEL)",
        "type_aircraft": "Aircraft type code (ACFTREF TYPE-ACFT, falling back to MASTER TYPE AIRCRAFT): " +
                         ", ".join("%s %s" % kv for kv in TYPE_AIRCRAFT.items()),
        "type_engine": "Engine type code (ACFTREF TYPE-ENG, falling back to MASTER TYPE ENGINE): " +
                       ", ".join("%s %s" % kv for kv in TYPE_ENGINE.items()),
        "class": "Derived from ACFTREF types: rotorcraft if type_aircraft 6; for fixed wing (type_aircraft 4/5): "
                 "jet if engine type 4/5, turboprop if engine type 2, piston if engine type 1/7/8/11; everything "
                 "else (gliders, balloons, gyroplanes, weight-shift, powered parachutes, electric, turboshaft "
                 "fixed wing, unknown) is other",
        "family": "Derived commercial family from the model regexes listed under filters, jets/turboprops only; null otherwise",
        "engine_mfr": "Engine manufacturer (ENGINE MFR via MASTER ENG MFR MDL); null when the engine code is blank",
        "engine_model": "Engine model (ENGINE MODEL)",
        "engine_hp": "Engine horsepower (ENGINE HORSEPOWER); null when 0 or blank",
        "engine_thrust_lbf": "Engine thrust in pounds (ENGINE THRUST); null when 0 or blank",
        "engines": "Number of engines (ACFTREF NO-ENG); null when 0",
        "seats": "Number of seats (ACFTREF NO-SEATS); null when 0",
        "weight_class": "Maximum take-off weight class as published (ACFTREF AC-WEIGHT: CLASS 1 up to 12,499 lb, "
                        "CLASS 2 12,500-19,999 lb, CLASS 3 20,000 lb and over, CLASS 4 UAV up to 55 lb)",
        "year_mfr": "Year manufactured (MASTER YEAR MFR); null when blank",
        "registrant_type": "MASTER TYPE REGISTRANT: " + ", ".join("%s %s" % kv for kv in REGISTRANT_TYPE.items()),
        "is_person": "Derived: true when person_basis is set (a private person or sole proprietor); same value as "
                     "individual, kept for code that reads it",
        "person_basis": "Derived reason a row is treated as a private person: individual (registrant type 1 unless "
                        "the name has a legal-entity word such as INC, LLC, CORP, CO, LTD, LP, AIRLINES after its "
                        "first word; 'X DBA Y' stays a person), trustee (a person acting as trustee or a family, "
                        "revocable or living trust, any type except 5, when the name has no business word, no digits "
                        "and no further TRUST), co-owned (types 4/9/blank with no business word), partnership (type 2 "
                        "with no business word); null for businesses and government",
        "individual": "1 when the registrant is a private person or sole proprietor (person_basis set), else 0. "
                      "Rows are kept and published as released; filter individual = 0 for organisations only",
        "name": "Registrant name as published (MASTER NAME)",
        "street": "Mailing street as published (MASTER STREET)",
        "street2": "Mailing street line 2 as published (MASTER STREET2)",
        "city": "Mailing city (MASTER CITY)",
        "state": "Mailing state, 2-letter (MASTER STATE)",
        "zip5": "First 5 digits of MASTER ZIP CODE",
        "country": "Mailing country code as published (MASTER COUNTRY)",
        "region": "FAA region code (MASTER REGION)",
        "status_code": "Registration status (MASTER STATUS CODE); V = valid, other codes per ardata.pdf",
        "certification": "Airworthiness classification codes as published (MASTER CERTIFICATION)",
        "cert_issue_date": "Registration certificate issue date, ISO (MASTER CERT ISSUE DATE)",
        "last_action_date": "Last action date, ISO (MASTER LAST ACTION DATE)",
        "airworthiness_date": "Airworthiness date, ISO (MASTER AIR WORTH DATE)",
        "expiration_date": "Registration expiration date, ISO (MASTER EXPIRATION DATE)",
        "mode_s_hex": "Mode S transponder code, hex (MASTER MODE S CODE HEX)",
        "fractional": "True when MASTER FRACT OWNER is Y",
        "other_names": "Co-owner names as published (MASTER OTHER NAMES 1-5)",
        "kit_mfr": "Kit manufacturer (MASTER KIT MFR)",
        "kit_model": "Kit model (MASTER KIT MODEL)",
    }
    owner_fields = {
        "name": "Most common published form of the registrant name in the group",
        "name_variants": "All published spellings merged into the group (null when only one)",
        "name_key": "Normalised grouping key (uppercase, punctuation removed, CORP/INC/CO/LTD/LLC suffix forms unified)",
        "state": "Mailing state of the registrant",
        "city": "Most common mailing city in the group",
        "zip5": "Most common zip5 in the group",
        "country": "Most common country code in the group",
        "registrant_type": "Most common registrant type code in the group (one code; see registrant_types for the mix)",
        "registrant_types": "Mix of FAA registrant types across the group's aircraft, most common first, e.g. "
                            "'Co-owned 142, LLC 106'",
        "aircraft": "Status-V aircraft registered to the group",
        "jets": "Of which class jet",
        "turboprops": "Of which class turboprop",
        "pistons": "Of which class piston",
        "rotorcraft": "Of which class rotorcraft",
        "other": "Of which class other (gliders, balloons, turboshaft fixed wing, unknown engine, etc.)",
        "fractional": "Of which flagged fractional ownership",
        "top_models": "Up to 5 [model, count] pairs among the group's jets and turboprops",
        "individual": "1 when any of the group's aircraft rows reads as a private person or sole proprietor "
                      "(aircraft.individual), else 0",
        "person_basis": "Most common aircraft.person_basis among the group's person rows; null when individual is 0",
    }
    model_fields = {
        "mfr": "ACFTREF MFR", "model": "ACFTREF MODEL", "class": "Derived class (see aircraft.class)",
        "family": "Derived family (see aircraft.family)", "type_aircraft": "ACFTREF TYPE-ACFT",
        "type_engine": "ACFTREF TYPE-ENG", "aircraft_all": "MASTER rows with this mfr/model, all status codes",
        "aircraft_v": "MASTER rows with this mfr/model and status V",
    }
    status_v = stats["status_V"]
    prov = {
        "dataset": DATASET,
        "title": TITLE,
        "publisher": PUBLISHER,
        "sources": [{
            "url": ZIP_URL,
            "file": ZIP_NAME,
            "retrieved": retrieved,
            "bytes": zbytes,
            "sha256": zsha,
            "source_as_of": source_as_of,
            "source_as_of_basis": "ZIP member timestamp of MASTER.txt (%s); the FAA states no separate release "
                                  "date. Member times: %s" % (member_dates["MASTER.txt"], member_dates),
            "landing_page": LANDING_URL,
            "data_dictionary": DICT_URL,
            "members_read": {"MASTER.txt": stats["master_rows"], "ACFTREF.txt": n_acftref, "ENGINE.txt": n_engine},
        }],
        "licence": ("No licence stated by the FAA on the download page or in the data dictionary. US federal "
                    "public record, free download without key or login. The page notes that under 49 U.S.C. "
                    "44114(b) private owners can ask for names and addresses to be withheld from public display. "
                    "Terms: " + LANDING_URL + " ; https://www.faa.gov/web_policies"),
        "refresh": "Daily at 11:30 pm US Central (FAA download page). Weekly or monthly rebuild is enough for the portal.",
        "filters": (
            "aircraft: all %d MASTER rows kept (all status codes; %d are status V) with every published value. "
            "Private persons (%d rows: %d individual, %d trustee, %d co-owned, %d partnership; see person_basis) "
            "are kept as published and flagged individual = 1. A person is a "
            "registrant of type 1 (Individual), a co-owned (4/9/blank) or partnership (2) registrant whose name "
            "carries no business word, or a person acting as trustee ('LAST FIRST TRUSTEE', 'LAST FIRST "
            "CO-TRUSTEE', a family/revocable/living trust) of any type except 5; corporate trustees (BANK OF UTAH "
            "TRUSTEE, WILMINGTON TRUST CO, UMB BANK NA) and owner trusts stay businesses. Type-1 rows whose name "
            "carries a legal-entity word after its first word (INC, LLC, CORP, CO, LTD, LP, AIRLINES, AIR LINES "
            "...) are companies the FAA coded as individuals: %d rows (%d status V). Against the first-pass rule "
            "this moved %d rows to companies (%d status V) and %d rows to persons (%d status V: %s). "
            "owners: status V rows with a published name, people included and flagged individual, grouped by "
            "normalised name + state. models: counts by (mfr, model). web: top %d owners by jets + turboprops "
            "(status V, people included, individual column), plus family "
            "counts. Family regexes on ACFTREF MODEL, jets/turboprops, status V: A320 family ^A3(18|19|20|21)-; "
            "737 family ^737- with MFR containing BOEING; E-Jets ^(ERJ ?|EMB-?)1(70|75|90|95)- or ^E1(70|75|90|95); "
            "CRJ ^CL-600-2(B19|C10|C11|D15|D24|E25) (CRJ100/200, CRJ700, CRJ550, CRJ705/900, CRJ1000; CL-600-2B16 is the Challenger business jet and is excluded); "
            "ATR ^ATR; Dash 8 ^DHC-?8; A220 ^BD-500-. Models matched per family are listed in the web file. "
            "Not read: DEREG, DEALER, DOCINDEX, RESERVED." % (
                stats["master_rows"], status_v, stats["person_rows"], stats["person_individual"],
                stats["person_trustee"], stats["person_co-owned"], stats["person_partnership"],
                stats["type1_company"], stats["type1_company_v"],
                stats["moved_to_company_v"] + stats["moved_to_company_other"], stats["moved_to_company_v"],
                stats["moved_to_person_v"] + stats["moved_to_person_other"], stats["moved_to_person_v"],
                ", ".join("%s %d" % kv for kv in sorted(moved_to_person_basis.items())), WEB_TOP_N)),
        "tables": {
            "aircraft": {"rows_source": stats["master_rows"], "rows_kept": n_aircraft,
                         "individual_rows": stats["person_rows"], "fields": aircraft_fields},
            "owners": {"rows_source": status_v - stats["v_blank_name"], "rows_kept": n_owners,
                       "individual_rows": owners_individual_rows,
                       "rows_source_basis": "status-V MASTER rows with a published name (grouped; people included "
                                            "and flagged)",
                       "fields": owner_fields},
            "models": {"rows_source": stats["master_rows"], "rows_kept": n_models, "individual_rows": 0,
                       "rows_source_basis": "MASTER rows aggregated by (mfr, model)", "fields": model_fields},
        },
        "web": {"path": "data/public/web/faa_registry.json", "rows": len(web_rows), "bytes": web_bytes,
                "individual_rows": sum(1 for r in web_rows if r[4]),
                "rule": "top %d owners by jets + turboprops, status V, people included and flagged individual; "
                        "plus families block" % WEB_TOP_N},
        "person_rows_dropped": 0,
        "person_rule": ("Rows are kept and published as the FAA releases them, people included: no row, name, "
                        "street, street2 or co-owner name is dropped, blanked or masked because the registrant "
                        "reads as a person. Every aircraft row carries individual (0/1), set from person_basis "
                        "(%d aircraft rows flagged); owners carry individual = 1 when any of the group's aircraft "
                        "is flagged (%d owner rows); the web file carries the same column (%d of %d rows). "
                        "is_person is kept with the same value as individual." % (
                            stats["person_rows"], owners_individual_rows, sum(1 for r in web_rows if r[4]),
                            len(web_rows))),
        "checks": {
            "acftref_join_misses": stats["acftref_miss"],
            "engine_join_misses_nonblank": stats["engine_miss"],
            "engine_code_blank_rows": stats["engine_blank"],
            "duplicate_n_numbers": stats["dup_n_number"],
            "type_aircraft_master_vs_acftref_mismatches": type_mismatch,
            "status_v_rows_with_blank_name": stats["v_blank_name"],
            "class_counts_all_status": {k[6:]: v for k, v in stats.items() if k.startswith("class_")},
            "web_org_names_reading_as_person": len(leaked),
            "owners_flagged_0_reading_as_person": len(trustee_like),
            "person_rows_by_basis": {b: stats["person_" + b] for b in ("individual", "trustee", "co-owned",
                                                                        "partnership")},
            "type1_rows_counted_as_companies": {"all_status": stats["type1_company"], "status_v": stats["type1_company_v"],
                                                "status_v_names_2plus": [[n, c] for n, c in type1_company_names.most_common() if c >= 2]},
            "moved_vs_first_pass_rule": {"to_company_all": stats["moved_to_company_v"] + stats["moved_to_company_other"],
                                         "to_company_status_v": stats["moved_to_company_v"],
                                         "to_person_all": stats["moved_to_person_v"] + stats["moved_to_person_other"],
                                         "to_person_status_v": stats["moved_to_person_v"],
                                         "to_person_status_v_by_basis": dict(moved_to_person_basis)},
            "problems": problems,
        },
        "keys": ["n_number", "serial", "mode_s_hex", "name", "city", "state", "zip5", "country"],
        "gaps": [
            "Includes sole proprietors and individual registrants as published (name, mailing street, city, state, "
            "ZIP, co-owner names); they are flagged individual = 1, not removed. Filter individual = 0 for "
            "organisations only.",
            "No repair-station or air-agency certificate numbers (faa_cert) in this dataset; the registry covers aircraft, not Part 145 stations.",
            "Registrants that are trustees (Bank of Utah, Wilmington Trust, UMB Bank, TVPX and others) hide the beneficial lessor or operator; no source here maps trustee to lessor.",
            "Registrant is the registered owner, not the operator; no operator field is published.",
            "Deregistered history (DEREG.txt, ~278 MB) is not staged.",
            "US N-register only, not world fleet; foreign-registered aircraft operated by or leased to US airlines are absent.",
            "Owners that opted out of publication under 49 U.S.C. 44114(b) are absent or redacted.",
            "The individual flag reads the published name and registrant type. A personal name registered under a "
            "corporation or LLC code (types 3/7/8) with no trustee wording cannot be told apart from a company and "
            "is flagged individual 0; a co-owned or partnership name that happens to contain a business word (e.g. a "
            "surname such as City or State) is flagged individual 0.",
            "FAA engine-type codes contain errors that this build does not correct: ACFTREF codes the Cessna T182T "
            "(a turbocharged piston, ~850 valid aircraft) as Turbo-prop, and some ENGINE records code the PT6A turboprop "
            "as Reciprocating. class follows ACFTREF as published, so turboprop counts include those T182T aircraft.",
        ],
        "script": "data/public/fetch/faa_registry.py",
    }
    write_json(PROV_PATH, prov)
    log("provenance", PROV_PATH)

    z.close()
    if not args.keep_raw:
        os.remove(zpath)
        log("deleted raw", zpath)
    if problems:
        sys.exit(1)


if __name__ == "__main__":
    main()
