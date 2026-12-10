#!/usr/bin/env python3
"""faa_part135_operators: FAA-certificated Part 121/135 operators and each aircraft authorised on their certificate.

Source
    FAA Flight Standards page "FAA-certificated Aircraft Operators (Legal Part 135 holders)",
    https://www.faa.gov/about/officeorg/headquartersoffices/avs/faa-certificated-aircraft-operators-legal-part-135-holders
    which links one XLSX (same path + ".xlsx"): one sheet, header CFR, CHDO, DSGN, Name, Aircraft M/M/S,
    Registration No., Serial No.; one row per aircraft on an operator's certificate (rows with only CFR..Name are
    operators listed with no aircraft). The page says "Updated weekly" and shows a "Last updated" date; that page date is
    source_as_of. The file's own server Last-Modified and workbook modified dates are recorded as notes.
    Keyless plain GET; US federal government work. Parsed with zipfile + xml.etree (shared strings), no third-party code.

Joins (read-only, built earlier by other fetchers)
    <cache>/stage/faa_registry/aircraft.jsonl.gz   FAA Releasable Aircraft Registry: n_number (with leading N), class,
        mfr, model, serial, owner name (read in memory only to compare its resolve.nm() key with the operator's; owner
        names are not stored here), owner state/zip5, is_person. Also the source of the given-name/surname word lists
        for the shared person-name screen (sam_fpds_entities.load_given_names).
    <cache>/entity_keys.json.gz   entity keys the layer has already resolved (uei, dot, cage, name_zip5, name_state).
    The operator list carries no address. state_reg_calc / zip5_reg_calc are DERIVED: the most common owner state / ZIP5
    among registry aircraft whose owner name key equals the operator's name key (individual owners included). Only those derived
    values let an operator match name_zip5 / name_state keys.

Filters
    * Operators whose published name reads as an individual's (shared screen person_name_basis, plus comma_person) are
      kept with all their aircraft rows and flagged: individual = 1, individual_basis = the test that fired. Rows with
      a blank or redacted name are dropped.
    * Every remaining row is kept: all Part 121/135 certificate holders are air transportation operators, which is one of
      the layer's five sectors (NAICS 481), so no sector filter removes any row (naics is not published; left out).
    * No EIN, officer, contact, phone or email fields exist in the source.

Model-family rule (family_calc; derived, not published)
    Ordered regular expressions on the published Aircraft M/M/S text (upper-cased, spaces collapsed), first hit wins:
    uas (Matternet, or a FAA small-UAS registration "FA" + 8 chars), helicopter, jet, turboprop, piston; anything else
    is "unknown". The lists are MMS_RULES below (make/model families, e.g. BHT-/AS-350/EC135/R-44 helicopter;
    BD-700/CE-560/EMB-505/LR-/G-IV jet; CE-208/PC-12/BE-200/DHC-6/SA-227 turboprop; CE-172/PA-31-350/BE-58/SR-22 piston).
    Its agreement with the registry's own engine/aircraft-type class is measured and written to provenance.

Outputs
    stage  <cache>/stage/faa_part135_operators/aircraft.jsonl.gz    one row per aircraft authorisation
    stage  <cache>/stage/faa_part135_operators/operators.jsonl.gz   one row per operator designator (DSGN)
    web    data/public/web/faa_part135_operators.json                every operator, by fleet size, with individual
    prov   data/public/provenance/faa_part135_operators.json
    The raw xlsx and landing page in <cache>/raw/faa_part135_operators/ are deleted afterwards (unless --keep-raw).

Usage
    python3 data/public/fetch/faa_part135_operators.py [--keep-raw] [--skip-download]
"""
import argparse
import collections
import datetime as dt
import email.utils
import gzip
import hashlib
import html
import json
import os
import re
import sys
import urllib.request
import zipfile
import xml.etree.ElementTree as ET

FETCH_DIR = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, FETCH_DIR)
import resolve  # noqa: E402  (imports build_db; used for resolve.nm)
import sam_fpds_entities as samf  # noqa: E402  (shared person-name screen)

DS = "faa_part135_operators"
TITLE = "FAA-certificated Part 121/135 operators and the aircraft on their certificates"
PAGE_URL = ("https://www.faa.gov/about/officeorg/headquartersoffices/avs/"
            "faa-certificated-aircraft-operators-legal-part-135-holders")
XLSX_URL = PAGE_URL + ".xlsx"
UA = "ATL-public-data/1.0"
ROOT = os.path.dirname(FETCH_DIR)  # data/public
CACHE = os.path.expanduser("~/ATL/public-data-cache")
RAW = os.path.join(CACHE, "raw", DS)
STAGE = os.path.join(CACHE, "stage", DS)
REG_AIRCRAFT = os.path.join(CACHE, "stage", "faa_registry", "aircraft.jsonl.gz")
ENTITY_KEYS = os.path.join(CACHE, "entity_keys.json.gz")
WEB_PATH = os.path.join(ROOT, "web", DS + ".json")
PROV_PATH = os.path.join(ROOT, "provenance", DS + ".json")
XLSX_NAME = "part135_operators.xlsx"
PAGE_NAME = "landing_page.html"
NS = "{http://schemas.openxmlformats.org/spreadsheetml/2006/main}"
EXPECTED_HEADER = ["CFR", "CHDO", "DSGN", "Name", "Aircraft M/M/S", "Registration No.", "Serial No."]
REDACTED = re.compile(r"^(N/?A|NONE|REDACTED|WITHHELD|UNKNOWN|-+|\*+|X+)$", re.I)

# --------------------------------------------------------------------------------------------- model-family rule
# Ordered; first match wins. Patterns run on the normalised M/M/S string (upper case, single spaces, stripped).
MMS_RULES = [
    ("uas", r"^MATTERNET"),
    # helicopters: Bell, Airbus/Eurocopter, MBB/Kawasaki, Leonardo/Agusta, Robinson, Sikorsky, MD/Hughes, Boeing Vertol,
    # Schweizer, Enstrom, Bolkow
    ("helicopter", r"^(BHT|BELL)[- ]"),
    ("helicopter", r"^AS-?3(32|50|55|65)"),
    ("helicopter", r"^EC-?(120|130|135|155|225)"),
    ("helicopter", r"^ECD-"),
    ("helicopter", r"^(MBB-|BK-?117)"),
    ("helicopter", r"^H1(25|30|35|45|55|60|75)"),
    ("helicopter", r"^(AGUSTA|LEONARDO)[- ]"),
    ("helicopter", r"^R-?(22|44|66)\b"),
    ("helicopter", r"^SK-"),
    ("helicopter", r"^(HU|MD)-(369|500|520|530|600|900)"),
    ("helicopter", r"^MDHS-"),
    ("helicopter", r"^(VERTOL|SCWZER|ENSTRM)-"),
    ("helicopter", r"^BO-?105"),
    # jets: Bombardier Challenger/Global, Citation jets, Embraer business and regional jets, Learjet, Gulfstream, Hawker,
    # HondaJet, Beechjet/Premier, Falcon (Dassault / AMD), Astra/Galaxy, Vision Jet, Eclipse, Pilatus PC-24, Boeing, 328JET
    ("jet", r"^BD-(100|700)"),
    ("jet", r"^CL-?60[0-5]|^CL600"),
    ("jet", r"^CE-(500|501|510|525|550|560|650|680|750)(?![0-9])"),
    ("jet", r"^CESSNA-(700|750)"),
    ("jet", r"^EMB-(135|145|500|505|545|550)(?![0-9])|^ERJ-"),
    ("jet", r"^LR-"),
    ("jet", r"^GA?-?(IV|V|VI|VII|VIII)\b"),
    ("jet", r"^G-?(100|150|200|280|300|400|450|500|550|600|650|700|800)\b"),
    ("jet", r"^GA-(100|150|200|1159)\b"),
    ("jet", r"^HA-420|^HAWKER|^(HS|BAE)-125|^BEECH-HAWKER|^RAYTHN-(HAWKER|390)|^RA-390"),
    ("jet", r"^BE-400|^MU-300"),
    ("jet", r"^DAS(SAULT|ALT)|^AMD-"),
    ("jet", r"^IA-(ASTRA|1125|1126)"),
    ("jet", r"^CIRRUS-SF50|^EA-500|^PC-24|^B-7[0-9]7|^DO-328"),
    # turboprops
    ("turboprop", r"^CE-(208|406|408|425|441)(?![0-9])"),
    ("turboprop", r"^PC-?12"),
    ("turboprop", r"^BE-(90|99|100|200|300|350|1900)(?![0-9])|^BE-65-A?90$|^C90"),
    ("turboprop", r"^DHC-(6|7|8)-|^DHC-3-3T|^DHC-2-MKIII"),
    ("turboprop", r"^SA-22[67]|^BA-JETSTM"),
    ("turboprop", r"^EMB-1(10|20)(?![0-9])"),
    ("turboprop", r"^SD-3|^SC7"),
    ("turboprop", r"^(SF|SAAB)-(340|2000)|^ATR-"),
    ("turboprop", r"^C-212|^CN-235|^DO-228"),
    ("turboprop", r"^KODIAK|^TBM-|^MU-2|^E1000|^P-180|^AP68TP"),
    ("turboprop", r"^(GA|AC)-(681|690|695)"),
    ("turboprop", r"^PA-31-?T|^PA-42|^PA-46-(500|600|701)TP"),
    ("turboprop", r"^DC-3-(TP|STCDC3TP)$|^BN-2-T$"),
    # pistons: remaining Cessna, Piper, Beech, Cirrus, Diamond, Maule, Champion, Aviat, Stinson, Mooney, Navion, Grumman,
    # Noorduyn, Aero Commander, Tecnam, Gippsland, Vulcanair P-68, Found, Christen, Helio, de Havilland Canada piston
    # types, Convair 340, Britten-Norman Islander/Trislander, DC-3, Stearman, Gulfstream/Aero Commander 500 series
    ("piston", r"^(CE|PA|BE|SR|DA|TECNAM|GIPPS|ACMNDR|CHAMP|BBAVIA|AVIAT|STNSON|MOONEY|NAVION|GRUMAV|UC|FBA|CHRIS)-"),
    ("piston", r"^M-[5-7]-|^P-68|^H-295|^DHC-[234]-|^CV-|^BN-2|^DC-3|^B-75|^GA-(500|8)\b"),
]
MMS_RULES_C = [(cls, re.compile(p)) for cls, p in MMS_RULES]
FAMILY_ORDER = ["jet", "turboprop", "helicopter", "piston", "uas", "unknown"]
REG_CLASS_MAP = {"jet": "jet", "turboprop": "turboprop", "rotorcraft": "helicopter", "piston": "piston"}


def log(msg):
    print("[%s] %s" % (DS, msg), file=sys.stderr, flush=True)


def http_get(url, path, timeout=120):
    req = urllib.request.Request(url, headers={"User-Agent": UA})
    with urllib.request.urlopen(req, timeout=timeout) as r, open(path, "wb") as f:
        while True:
            b = r.read(1 << 16)
            if not b:
                break
            f.write(b)
        return dict(r.headers.items())


def sha256_file(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def clean(v):
    if v is None:
        return None
    v = re.sub(r"\s+", " ", str(v)).strip()
    return v or None


def norm_mms(v):
    v = clean(v)
    return v.upper() if v else None


def family_of(mms, reg_kind):
    if reg_kind == "uas":
        return "uas", "uas_registration"
    if not mms:
        return "unknown", None
    for cls, rx in MMS_RULES_C:
        if rx.search(mms):
            return cls, rx.pattern
    return "unknown", None


def norm_reg(raw):
    """(n_number with leading N as in the faa_registry stage, kind). kind: us, us_no_prefix (published without the N),
    uas (FAA small-UAS registration), pending, foreign_or_other, blank."""
    r = clean(raw)
    if not r:
        return None, "blank"
    # keep only the mark itself: drop a trailing "/USA" (UAS marks) or a remark after a space ("N123AB Exclusive Use")
    r = re.split(r"[/\s]", r.upper())[0].replace("-", "")
    if r == "PENDING":
        return None, "pending"
    if re.fullmatch(r"N[1-9][0-9A-Z]{0,4}", r):
        return r, "us"
    if re.fullmatch(r"[1-9][0-9A-Z]{0,4}", r):
        return "N" + r, "us_no_prefix"
    if re.fullmatch(r"FA[0-9A-Z]{8}", r):
        return None, "uas"
    return None, "foreign_or_other"


BUSINESS_OR_FORM = samf.BUSINESS_WORDS | samf.LEGAL_FORM_ABBREV


def comma_person(name):
    """Supplementary person test for the 'SURNAME, GIVEN [GIVEN|INITIAL] [& GIVEN]' form, which the shared screen misses
    when the given names are uncommon or two people are joined with '&': exactly one word before the first comma, only
    letters (plus '&' / AND) after it, and no business word or legal form anywhere. Returns 'comma_name' or None."""
    up = (name or "").upper().strip()
    if "," not in up or re.search(r"[0-9@/]", up):
        return None
    head, tail = up.split(",", 1)
    htoks = [t for t in re.split(r"[^A-Z'\-]+", head) if t]
    ttoks = [t for t in re.split(r"[^A-Z&'\-]+", tail.replace(".", " ")) if t]
    if len(htoks) != 1 or not ttoks:
        return None
    toks = [t.strip("'-") for t in htoks + ttoks if t not in ("&", "AND")]
    if set(toks) & BUSINESS_OR_FORM or not all(t.isalpha() for t in toks):
        return None
    return "comma_name"


def norm_serial(v):
    v = clean(v)
    return re.sub(r"[^0-9A-Z]", "", v.upper()) if v else ""


def serial_match(published, registry_norm):
    """True when the published serial and the registry serial agree after keeping only upper-case alphanumerics:
    equal, or one ends with the other and the shorter has at least 4 characters (the list often prefixes the model,
    e.g. a published 'C208B0123' against a registry '208B0123'). Leading zeros are ignored."""
    a, b = norm_serial(published).lstrip("0"), (registry_norm or "").lstrip("0")
    if not a or not b:
        return None
    if a == b:
        return True
    short, long_ = sorted((a, b), key=len)
    return len(short) >= 4 and long_.endswith(short)


# --------------------------------------------------------------------------------------------- xlsx reader
def read_xlsx(path):
    """Yield the first sheet's rows as lists of 7 cell strings (shared strings resolved, None for empty)."""
    z = zipfile.ZipFile(path)
    names = set(z.namelist())
    ss = []
    if "xl/sharedStrings.xml" in names:
        for _, el in ET.iterparse(z.open("xl/sharedStrings.xml")):
            if el.tag == NS + "si":
                ss.append("".join(t.text or "" for t in el.iter(NS + "t")))
                el.clear()
    sheet = "xl/worksheets/sheet1.xml"
    if sheet not in names:
        sheet = sorted(n for n in names if n.startswith("xl/worksheets/sheet"))[0]
    letters = "ABCDEFG"
    for _, el in ET.iterparse(z.open(sheet)):
        if el.tag != NS + "row":
            continue
        out = [None] * len(letters)
        for c in el.findall(NS + "c"):
            col = re.match(r"[A-Z]+", c.get("r") or "").group(0)
            if col not in letters:
                continue
            t = c.get("t")
            v = c.find(NS + "v")
            if t == "s" and v is not None:
                val = ss[int(v.text)]
            elif t == "inlineStr":
                val = "".join(x.text or "" for x in c.iter(NS + "t"))
            else:
                val = v.text if v is not None else None
            out[letters.index(col)] = val
        el.clear()
        yield out


def page_last_updated(page_path):
    t = open(page_path, encoding="utf-8", errors="replace").read()
    txt = html.unescape(re.sub(r"<[^>]+>", " ", t))
    m = re.search(r"Last updated:\s*\w+,\s*([A-Z][a-z]+ \d{1,2}, \d{4})", txt)
    if not m:
        return None
    return dt.datetime.strptime(m.group(1), "%B %d, %Y").date().isoformat()


def workbook_modified(path):
    """dcterms:modified of the workbook as an ISO date (only the date; no other core property is read)."""
    try:
        x = zipfile.ZipFile(path).read("docProps/core.xml").decode("utf-8", "replace")
    except KeyError:
        return None
    m = re.search(r"<dcterms:modified[^>]*>(\d{4}-\d{2}-\d{2})", x)
    return m.group(1) if m else None


# --------------------------------------------------------------------------------------------- main
def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--keep-raw", action="store_true")
    ap.add_argument("--skip-download", action="store_true", help="reuse the xlsx and page already in the raw folder")
    args = ap.parse_args()
    os.makedirs(RAW, exist_ok=True)
    os.makedirs(STAGE, exist_ok=True)
    xlsx = os.path.join(RAW, XLSX_NAME)
    page = os.path.join(RAW, PAGE_NAME)
    retrieved = dt.date.today().isoformat()
    hdrs = {}
    if not args.skip_download or not (os.path.exists(xlsx) and os.path.exists(page)):
        log("GET " + XLSX_URL)
        hdrs = http_get(XLSX_URL, xlsx)
        log("GET " + PAGE_URL)
        http_get(PAGE_URL, page)
    last_mod = None
    lm = hdrs.get("Last-Modified") or hdrs.get("last-modified")
    if lm:
        last_mod = email.utils.parsedate_to_datetime(lm).date().isoformat()
    page_date = page_last_updated(page)
    wb_date = workbook_modified(xlsx)
    xbytes, xsha = os.path.getsize(xlsx), sha256_file(xlsx)
    log("xlsx %d bytes; page 'Last updated' %s; server Last-Modified %s; workbook modified %s"
        % (xbytes, page_date, last_mod, wb_date))

    # ---- person screen word lists and entity keys
    given, surnames = samf.load_given_names(REG_AIRCRAFT)
    log("person screen: %d given names, %d surnames" % (len(given), len(surnames)))
    ek = json.load(gzip.open(ENTITY_KEYS, "rt"))
    keysets = {k: set(ek.get(k) or []) for k in ("uei", "dot", "cage", "name_zip5", "name_state")}
    name_known = {k.rsplit("|", 1)[0] for k in keysets["name_state"]} | {k.rsplit("|", 1)[0] for k in keysets["name_zip5"]}

    # ---- read the sheet
    it = read_xlsx(xlsx)
    header = [clean(h) for h in next(it)]
    if header != EXPECTED_HEADER:
        raise SystemExit("unexpected header %r" % header)
    stats = collections.Counter()
    ops = collections.OrderedDict()   # dsgn -> operator dict
    person_ops = {}                    # dsgn -> basis, for operators flagged individual (kept, not dropped)
    aircraft = []
    for row in it:
        if not any(clean(x) for x in row):
            continue
        stats["rows_source"] += 1
        cfr, chdo, dsgn, name, mms_raw, reg_raw, serial_raw = [clean(x) for x in row]
        if not name or REDACTED.match(name):
            stats["dropped_blank_or_redacted_name"] += 1
            continue
        if dsgn not in ops:
            basis = samf.person_name_basis(name, given, surnames) or comma_person(name)
            if basis:
                person_ops[dsgn] = basis
                stats["person_basis_" + basis] += 1
            ops[dsgn] = {"designator": dsgn, "name": name, "name_key": resolve.nm(name), "cfr": cfr, "chdo": chdo,
                         "rows": 0, "individual": 1 if basis else 0, "individual_basis": basis}
        op = ops[dsgn]
        if op["individual"]:
            stats["individual_source_rows"] += 1
        op["rows"] += 1
        if (cfr, chdo, name) != (op["cfr"], op["chdo"], op["name"]):
            stats["designator_inconsistent_rows"] += 1
        if not (mms_raw or reg_raw or serial_raw):
            stats["operator_only_rows"] += 1  # operator listed with no aircraft
            continue
        n_number, kind = norm_reg(reg_raw)
        stats["reg_kind_" + kind] += 1
        mms = norm_mms(mms_raw)
        fam, rule = family_of(mms, kind)
        aircraft.append({"designator": dsgn, "name": name, "name_key": op["name_key"], "cfr": cfr, "chdo": chdo,
                         "make_model_series": clean(mms_raw), "registration_raw": clean(reg_raw),
                         "n_number": n_number, "n_number_bare": n_number[1:] if n_number else None,
                         "reg_kind": kind, "serial": clean(serial_raw), "family_calc": fam, "family_rule": rule,
                         "individual": op["individual"], "individual_basis": op["individual_basis"]})
    log("rows %d, operators kept %d (individual %d, %d source rows), aircraft rows %d"
        % (stats["rows_source"], len(ops), len(person_ops), stats["individual_source_rows"], len(aircraft)))

    # ---- duplicates of an N-number across certificates
    ncount = collections.Counter(a["n_number"] for a in aircraft if a["n_number"])
    for a in aircraft:
        a["n_on_certs"] = ncount[a["n_number"]] if a["n_number"] else None

    # ---- registry join (one streaming pass): aircraft on certificates + owner address for operator name keys
    want_n = set(ncount)
    op_keys = {o["name_key"] for o in ops.values() if o["name_key"]}
    reg = {}
    owner_geo = collections.defaultdict(lambda: [collections.Counter(), collections.Counter(), 0])
    with gzip.open(REG_AIRCRAFT, "rt") as g:
        for line in g:
            d = json.loads(line)
            stats["registry_rows_read"] += 1
            nk = resolve.nm(d.get("name")) if d.get("name") else None
            if d["n_number"] in want_n:
                reg[d["n_number"]] = {"class": d.get("class"), "mfr": d.get("mfr"), "model": d.get("model"),
                                      "serial": norm_serial(d.get("serial")), "owner_key": nk,
                                      "year_mfr": d.get("year_mfr"), "seats": d.get("seats"),
                                      "owner_is_person": bool(d.get("is_person")), "state": d.get("state"),
                                      "zip5": d.get("zip5")}
            if nk in op_keys:
                gz = owner_geo[nk]
                if d.get("state"):
                    gz[0][d["state"]] += 1
                if d.get("zip5"):
                    gz[1][(d.get("state"), d["zip5"])] += 1
                gz[2] += 1
    log("registry rows read %d; certificate N-numbers found %d of %d"
        % (stats["registry_rows_read"], len(reg), len(want_n)))

    agree = collections.Counter()
    confusion = collections.Counter()
    for a in aircraft:
        r = reg.get(a["n_number"]) if a["n_number"] else None
        a["in_registry"] = bool(r)
        a["registry_class"] = REG_CLASS_MAP.get(r["class"], r["class"]) if r else None
        a["registry_mfr"] = r["mfr"] if r else None
        a["registry_model"] = r["model"] if r else None
        a["registry_year_mfr"] = r["year_mfr"] if r else None
        a["registry_seats"] = r["seats"] if r else None
        a["registry_serial_match"] = serial_match(a["serial"], r["serial"]) if (r and a["serial"]) else None
        a["owner_is_operator"] = bool(r and r["owner_key"] and r["owner_key"] == a["name_key"])
        if r and a["registry_class"] in ("jet", "turboprop", "helicopter", "piston"):
            agree["compared"] += 1
            if a["family_calc"] == a["registry_class"]:
                agree["agree"] += 1
            else:
                confusion["%s->registry %s" % (a["family_calc"], a["registry_class"])] += 1

    # ---- operator aggregates, derived address, entity match
    by_op = collections.defaultdict(list)
    for a in aircraft:
        by_op[a["designator"]].append(a)
    operators = []
    match_counts = collections.Counter()
    weak_counts = collections.Counter()
    for dsgn, o in ops.items():
        acs = by_op.get(dsgn, [])
        fam = collections.Counter(a["family_calc"] for a in acs)
        types = collections.Counter(norm_mms(a["make_model_series"]) for a in acs if a["make_model_series"])
        geo = owner_geo.get(o["name_key"])
        nk = o["name_key"]
        # tier 1: owner address of this certificate's own aircraft registered under the operator's name key
        own = [reg[a["n_number"]] for a in acs if a["owner_is_operator"]]
        st_c = collections.Counter(r["state"] for r in own if r["state"])
        z_c = collections.Counter((r["state"], r["zip5"]) for r in own if r["zip5"])
        basis = "certificate_aircraft" if (st_c or z_c) else None
        if not basis and geo and (geo[0] or geo[1]):
            # tier 2: any registry aircraft owned under the same name key (may be a different, same-named firm)
            st_c, z_c, basis = geo[0], geo[1], "registry_name_only"
        st = st_c.most_common(1)[0][0] if st_c else None
        z5 = z_c.most_common(1)[0][0][1] if z_c else None
        if z_c and not st:
            st = z_c.most_common(1)[0][0][0]
        key_hit = None
        if nk and z5 and ("%s|%s" % (nk, z5)) in keysets["name_zip5"]:
            key_hit = "name_zip5"
        elif nk and st and ("%s|%s" % (nk, st)) in keysets["name_state"]:
            key_hit = "name_state"
        match = key_hit if basis == "certificate_aircraft" else None
        match_weak = key_hit if basis == "registry_name_only" else None
        match_counts[match or "none"] += 1
        weak_counts[match_weak or "none"] += 1
        operators.append({
            "designator": dsgn, "name": o["name"], "name_key": nk,
            "individual": o["individual"], "individual_basis": o["individual_basis"],
            "cfr": o["cfr"], "cfr_class": "both" if o["cfr"] == "121/135" else o["cfr"], "chdo": o["chdo"],
            "aircraft": len(acs), "aircraft_us_n": sum(1 for a in acs if a["n_number"]),
            "distinct_types": len(types),
            "jets": fam["jet"], "turboprops": fam["turboprop"], "helicopters": fam["helicopter"],
            "pistons": fam["piston"], "uas": fam["uas"], "unknown_type": fam["unknown"],
            "n_in_registry": sum(1 for a in acs if a["in_registry"]),
            "n_owned_by_operator": sum(1 for a in acs if a["owner_is_operator"]),
            "n_shared_with_other_certs": sum(1 for a in acs if (a["n_on_certs"] or 0) > 1),
            "top_types": [[k, v] for k, v in sorted(types.items(), key=lambda kv: (-kv[1], kv[0]))[:5]],
            "registry_owned_aircraft_calc": geo[2] if geo else 0,
            "state_reg_calc": st, "zip5_reg_calc": z5, "geo_basis_calc": basis,
            "name_key_in_layer": bool(nk and nk in name_known),
            "match": match, "match_weak": match_weak, "as_of": page_date,
        })
    opmatch = {o["designator"]: o["match"] for o in operators}
    for a in aircraft:
        a["match"] = opmatch[a["designator"]]
        a["as_of"] = page_date

    # ---- stage
    def write_jsonl(name, rows):
        p = os.path.join(STAGE, name + ".jsonl.gz")
        with gzip.open(p, "wt") as f:
            for r in rows:
                f.write(json.dumps(r, separators=(",", ":"), ensure_ascii=False) + "\n")
        return p
    write_jsonl("aircraft", aircraft)
    write_jsonl("operators", operators)
    log("stage written: %d aircraft, %d operators" % (len(aircraft), len(operators)))

    # ---- web
    web_ops = sorted(operators, key=lambda o: (-o["aircraft"], o["name"].upper()))
    cols = ["name", "cfr", "chdo", "aircraft", "distinct_types", "jets", "turboprops", "helicopters", "pistons",
            "other_or_unknown", "in_registry", "owned_by_operator_in_registry", "state_reg_calc", "top_types",
            "individual"]
    rows = []
    for o in web_ops:
        rows.append([o["name"], o["cfr"], o["chdo"], o["aircraft"], o["distinct_types"], o["jets"], o["turboprops"],
                     o["helicopters"], o["pistons"], o["uas"] + o["unknown_type"], o["n_in_registry"],
                     o["n_owned_by_operator"],
                     o["state_reg_calc"] if o["geo_basis_calc"] == "certificate_aircraft" else None,
                     "; ".join("%s (%d)" % (k, v) for k, v in o["top_types"][:3]), o["individual"]])
    web = {"dataset": DS, "title": TITLE, "source_url": PAGE_URL, "retrieved": retrieved, "source_as_of": page_date,
           "note": ("Every Part 121/135 certificate holder in the FAA list, including %d whose name reads as an "
                    "individual's (individual = 1; filter individual = 0 for organisations only), sorted by aircraft on the certificate (descending), then name. Aircraft classes come from a model-"
                    "family rule on the FAA make/model/series text (see provenance), not from the FAA. in_registry = "
                    "aircraft whose N-number is in the FAA aircraft registry; owned_by_operator_in_registry = of those, "
                    "registered to an owner whose normalised name equals the operator's. state_reg_calc is derived: the "
                    "most common registry owner state of the operator's own certificate aircraft registered under its "
                    "name (blank when there are none; the FAA list has no address). source_as_of is the FAA page's 'Last updated' date; the file itself was last modified "
                    "on %s." % (len(person_ops), last_mod or wb_date)),
           "cols": cols, "rows": rows}
    with open(WEB_PATH, "w") as f:
        json.dump(web, f, ensure_ascii=False, separators=(",", ":"))
    log("web %d rows, %d bytes" % (len(rows), os.path.getsize(WEB_PATH)))

    # ---- provenance
    fam_totals = collections.Counter(a["family_calc"] for a in aircraft)
    unknown_types = collections.Counter(a["make_model_series"] for a in aircraft if a["family_calc"] == "unknown")
    a_match = collections.Counter(a["match"] or "none" for a in aircraft)
    prov = {
        "dataset": DS, "title": TITLE,
        "publisher": "Federal Aviation Administration, Flight Standards Service (AVS)",
        "sources": [
            {"url": XLSX_URL, "landing_url": PAGE_URL, "file": XLSX_NAME, "retrieved": retrieved, "bytes": xbytes,
             "sha256": xsha, "source_as_of": page_date,
             "source_as_of_note": ("the landing page's 'Last updated' date. The xlsx itself is newer: server "
                                   "Last-Modified %s, workbook modified %s; the page says the list is 'Updated weekly' "
                                   "and that it is being merged with the AVInfo Air Operator search."
                                   % (last_mod or "not recorded (re-used download)", wb_date)),
             "note": "one sheet; header CFR, CHDO, DSGN, Name, Aircraft M/M/S, Registration No., Serial No.; parsed with "
                     "zipfile + xml.etree (shared strings). Only the workbook's modified date is read from its "
                     "document properties."},
            {"url": "derived: <cache>/stage/faa_registry/aircraft.jsonl.gz (see provenance/faa_registry.json)",
             "file": "aircraft.jsonl.gz", "retrieved": retrieved, "bytes": os.path.getsize(REG_AIRCRAFT),
             "sha256": sha256_file(REG_AIRCRAFT), "source_as_of": "2026-12-07",
             "note": "FAA Releasable Aircraft Registry stage table built by faa_registry.py; read for the N-number join, "
                     "owner-name key comparison (owner names are not stored), derived owner state/ZIP5, and the "
                     "person-screen word lists."},
        ],
        "licence": ("No explicit licence published; US federal government work (public domain, 17 U.S.C. 105); see "
                    "https://www.faa.gov/web_policies"),
        "refresh": "FAA page says 'Updated weekly'; whole-list snapshot, re-run the script weekly or monthly.",
        "filters": ("All %d data rows read. %d rows with a blank or redacted operator name dropped. %d operators (%d rows) "
                    "whose name reads as an individual's are kept and flagged individual = 1 (person_rule). %d operator-only rows "
                    "(an operator listed with no aircraft) give operators but no aircraft rows. No sector filter is "
                    "needed: every Part 121/135 certificate holder is an air transportation operator (NAICS 481, one of "
                    "the layer's five sectors), so every remaining row is kept."
                    % (stats["rows_source"], stats["dropped_blank_or_redacted_name"], len(person_ops),
                       stats["individual_source_rows"], stats["operator_only_rows"])),
        "person_rule": ("Rows are kept and flagged, never dropped or blanked. Operator name tested with the shared "
                        "screen sam_fpds_entities.person_name_basis (no business "
                        "word or legal form, 2-4 letter-only words, and a middle initial or common given name / surname "
                        "drawn from the FAA registry's individual registrants), plus a supplementary 'comma_name' test for the "
                        "'SURNAME, GIVEN [GIVEN|INITIAL] [& GIVEN]' form with no business word (comma_person in the "
                        "script; it caught names with uncommon given names that the shared screen passes). A matching "
                        "operator is kept with all of its aircraft rows, name as published, and every one of those rows "
                        "carries individual = 1 and individual_basis (given_name, initial, given_first or comma_name). "
                        "Registry aircraft owned by individuals now count toward owner_is_operator geography "
                        "(state_reg_calc / zip5_reg_calc). The FAA list has no individual / sole proprietor field of "
                        "its own."),
        "person_rows_dropped": 0,
        "person_operators_dropped": 0,
        "individual_operators": len(person_ops),
        "individual_basis_counts": {k[len("person_basis_"):]: v for k, v in stats.items() if k.startswith("person_basis_")},
        "family_rule": ("family_calc: ordered regular expressions on the upper-cased Aircraft M/M/S text, first hit wins; "
                        "a small-UAS registration ('FA' + 8 chars) or Matternet -> uas; helicopter families (Bell, Airbus/"
                        "Eurocopter, MBB/BK117, Leonardo/Agusta, Robinson, Sikorsky, MD/Hughes, Vertol, Schweizer, "
                        "Enstrom, Bo105) -> helicopter; business and regional jet families (Challenger/Global, Citation "
                        "jets, Embraer Phenom/Praetor/ERJ, Learjet, Gulfstream, Hawker, HondaJet, Beechjet/Premier, "
                        "Falcon, Astra, Vision Jet, Eclipse, PC-24, Boeing, 328JET) -> jet; turbine single/twin families "
                        "(Caravan, SkyCourier, Conquest, PC-12, King Air, Beech 99/1900, Twin Otter, Dash 8, turbine "
                        "Otter/Beaver, Metro, Jetstream, Bandeirante/Brasilia, Shorts, Saab, ATR, CASA, Do 228, Kodiak, "
                        "TBM, MU-2, Epic, Avanti, Turbo Commander, Cheyenne, Meridian/M700, turbine DC-3/Islander) -> "
                        "turboprop; the remaining piston makes (Cessna, Piper, Beech, Cirrus SR, Diamond, Maule and "
                        "others) -> piston; else unknown. The exact patterns are MMS_RULES in the script."),
        "family_rule_check": {"aircraft_compared_with_registry_class": agree["compared"],
                              "agree": agree["agree"],
                              "agree_share": round(agree["agree"] / agree["compared"], 4) if agree["compared"] else None,
                              "disagreements": dict(confusion.most_common())},
        "tables": {
            "aircraft": {
                "rows_source": stats["rows_source"] - stats["operator_only_rows"],
                "rows_kept": len(aircraft),
                "individual_rows": sum(a["individual"] for a in aircraft),
                "stage_path": "<cache>/stage/%s/aircraft.jsonl.gz" % DS,
                "family_calc_counts": {k: fam_totals[k] for k in FAMILY_ORDER},
                "unknown_family_types": dict(unknown_types.most_common()),
                "reg_kind_counts": {k[len("reg_kind_"):]: v for k, v in stats.items() if k.startswith("reg_kind_")},
                "in_registry": sum(1 for a in aircraft if a["in_registry"]),
                "owner_is_operator": sum(1 for a in aircraft if a["owner_is_operator"]),
                "n_numbers_on_more_than_one_certificate": sum(1 for v in ncount.values() if v > 1),
                "match_counts": dict(a_match),
                "fields": {
                    "designator": "FAA operator designator (4 chars), source DSGN; joins operators.designator; also the "
                                  "operator designator used in other FAA Flight Standards data",
                    "name": "operator (certificate holder) name as published, source Name",
                    "individual": "1 when the operator name reads as an individual's (person_rule), else 0; copied "
                                  "from operators.individual",
                    "individual_basis": "the test that set individual (given_name, initial, given_first, comma_name), "
                                        "null when individual = 0",
                    "name_key": "resolve.nm(name): ASCII upper case, punctuation and trailing legal forms removed",
                    "cfr": "source CFR as published: '135' or '121/135'",
                    "chdo": "source CHDO: FAA certificate-holding district office code (e.g. GL07)",
                    "make_model_series": "source Aircraft M/M/S as published (FAA make-model-series code, e.g. CE-208-B)",
                    "registration_raw": "source Registration No. as published",
                    "n_number": "US registration mark normalised to the faa_registry stage form: upper case, no spaces or "
                                "dashes, WITH the leading N (the registry stage stores 'N' + MASTER N-NUMBER); marks "
                                "published without the N get it added; null for UAS, foreign, 'Pending' or blank",
                    "n_number_bare": "n_number without the leading N (the FAA MASTER.txt N-NUMBER form)",
                    "reg_kind": "us | us_no_prefix (published without N) | uas (FAA small-UAS registration) | pending | "
                                "foreign_or_other | blank",
                    "serial": "source Serial No. as published",
                    "family_calc": "derived aircraft class by family_rule: jet | turboprop | helicopter | piston | uas | "
                                   "unknown",
                    "family_rule": "the MMS_RULES pattern that set family_calc (or 'uas_registration'), null if none",
                    "n_on_certs": "how many rows (certificates) in this list carry the same n_number",
                    "in_registry": "true when n_number is in the FAA aircraft registry stage table",
                    "registry_class": "the registry's class for that N-number (jet, turboprop, helicopter for rotorcraft, "
                                      "piston, other)",
                    "registry_mfr": "registry manufacturer name (ACFTREF MFR)",
                    "registry_model": "registry model name (ACFTREF MODEL)",
                    "registry_year_mfr": "registry year of manufacture",
                    "registry_seats": "registry seat count (ACFTREF NO-SEATS)",
                    "registry_serial_match": "true when the published serial and the registry serial agree "
                                             "(alphanumerics only, upper case, leading zeros ignored; equal, or one ends "
                                             "with the other of at least 4 characters); null when either is missing",
                    "owner_is_operator": "true when the registry owner's resolve.nm() name key equals the operator's "
                                         "name_key (the owner name itself is not stored)",
                    "match": "the operator's entity-key match (copied from operators.match)",
                    "as_of": "source_as_of of the FAA list (ISO date)"}},
            "operators": {
                "rows_source": len(ops),
                "rows_kept": len(operators),
                "individual_rows": sum(o["individual"] for o in operators),
                "stage_path": "<cache>/stage/%s/operators.jsonl.gz" % DS,
                "cfr_counts": dict(collections.Counter(o["cfr_class"] for o in operators)),
                "operators_with_no_aircraft": sum(1 for o in operators if o["aircraft"] == 0),
                "match_counts": dict(match_counts),
                "match_weak_counts": dict(weak_counts),
                "geo_basis_counts": dict(collections.Counter(o["geo_basis_calc"] or "none" for o in operators)),
                "name_key_in_layer": sum(1 for o in operators if o["name_key_in_layer"]),
                "with_state_reg_calc": sum(1 for o in operators if o["state_reg_calc"]),
                "with_zip5_reg_calc": sum(1 for o in operators if o["zip5_reg_calc"]),
                "fields": {
                    "designator": "FAA operator designator (source DSGN); one row per designator",
                    "name": "operator name as published", "name_key": "resolve.nm(name)",
                    "individual": "1 when the operator name reads as an individual's or sole proprietor's "
                                  "(person_rule), else 0",
                    "individual_basis": "the test that set individual (given_name, initial, given_first, comma_name), "
                                        "null when individual = 0",
                    "cfr": "source CFR as published ('135' or '121/135')",
                    "cfr_class": "'135' or 'both' (published '121/135')",
                    "chdo": "certificate-holding district office code",
                    "aircraft": "count of aircraft rows on the certificate (fleet authorised for Part 121/135 use)",
                    "aircraft_us_n": "of those, rows with a US N-number",
                    "distinct_types": "count of distinct Aircraft M/M/S values",
                    "jets": "aircraft with family_calc jet", "turboprops": "family_calc turboprop",
                    "helicopters": "family_calc helicopter", "pistons": "family_calc piston",
                    "uas": "family_calc uas (small unmanned aircraft)", "unknown_type": "family_calc unknown",
                    "n_in_registry": "aircraft whose N-number is in the FAA registry stage",
                    "n_owned_by_operator": "aircraft whose registry owner name key equals the operator's name_key",
                    "n_shared_with_other_certs": "aircraft whose N-number also appears on another certificate here",
                    "top_types": "up to 5 [make_model_series (upper case), count] pairs, most common first",
                    "registry_owned_aircraft_calc": "derived: all registry aircraft (any, not only those on this "
                                                    "certificate) whose owner name key equals name_key (individual "
                                                    "owners included)",
                    "state_reg_calc": "derived: most common owner state of (tier 1) this certificate's aircraft "
                                      "registered to an owner whose name key equals name_key, else (tier 2) any "
                                      "registry aircraft owned under name_key (individual owners included); null if none",
                    "zip5_reg_calc": "derived: most common owner ZIP5, same tiers as state_reg_calc",
                    "geo_basis_calc": "'certificate_aircraft' (tier 1), 'registry_name_only' (tier 2) or null",
                    "name_key_in_layer": "derived: name_key appears in the layer's name_state or name_zip5 keys in any "
                                         "state (a name-only signal, weaker than match)",
                    "match": "first entity key matched: 'name_zip5' (name_key|zip5_reg_calc) or 'name_state' "
                             "(name_key|state_reg_calc), set only when geo_basis_calc is 'certificate_aircraft' (the "
                             "operator owns aircraft on its own certificate at that address); null otherwise. The list "
                             "carries no UEI, DOT or CAGE.",
                    "match_weak": "the same key test when geo_basis_calc is 'registry_name_only': the address comes "
                                  "from registry aircraft owned under the same name but not on this certificate, so it "
                                  "may be a different firm with the same name; a candidate for review, not a match",
                    "as_of": "source_as_of of the FAA list (ISO date)"}},
        },
        "keys": ["designator (FAA DSGN)", "name / name_key", "n_number (join to faa_registry.aircraft.n_number)",
                 "state_reg_calc / zip5_reg_calc (derived from the registry, for name_state / name_zip5)"],
        "gaps": [
            "Includes sole proprietors and individual registrants as published: %d operators (%d aircraft rows) hold "
            "their certificate in a person's name and carry individual = 1. Filter individual = 0 for organisations "
            "only; the flag is a name-shape test and can miss or over-flag." % (
                len(person_ops), sum(a["individual"] for a in aircraft)),
            "The FAA list publishes no address, NAICS, UEI, DOT or CAGE for operators; joins are by name (resolve.nm) and "
            "by N-number to the FAA registry. Operator state/ZIP are derived from registry aircraft owned under the "
            "operator's exact name key (preferring the aircraft on its own certificate), so operators whose aircraft are owned "
            "by trusts, lessors or affiliates get none, and a tier-2 address may belong to a different same-named firm "
            "(match_weak, not match).",
            "No DBA names in the list; the AVInfo Air Operator search (which has DBAs) is a separate dashboard not used here.",
            "The landing page's 'Last updated' date (source_as_of) is older than the file's own modified date; the FAA "
            "says the list is being merged into AVInfo, so the URL may move or be withdrawn. Cache each pull.",
            "Aircraft class is a model-family rule on the M/M/S text, not an FAA field; see family_rule_check.",
        ],
        "script": "data/public/fetch/%s.py" % DS,
    }
    with open(PROV_PATH, "w") as f:
        json.dump(prov, f, indent=2, ensure_ascii=False)
        f.write("\n")
    log("provenance written")
    summary = {"rows_source": stats["rows_source"], "operators": len(operators), "aircraft": len(aircraft),
               "individual_ops": len(person_ops), "individual_rows": stats["individual_source_rows"],
               "match_ops": dict(match_counts), "weak_ops": dict(weak_counts), "match_aircraft": dict(a_match), "family": dict(fam_totals),
               "agree": dict(agree), "confusion": dict(confusion.most_common(20)),
               "unknown": dict(unknown_types.most_common(20)), "stats": dict(stats)}
    print(json.dumps(summary, indent=1))

    if not args.keep_raw:
        for p in (xlsx, page, os.path.join(RAW, "headers.txt"), os.path.join(RAW, "part135.xlsx"),
                  os.path.join(RAW, "page.html")):
            if os.path.exists(p):
                os.remove(p)
        log("raw files deleted")


if __name__ == "__main__":
    main()
