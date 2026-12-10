#!/usr/bin/env python3
"""epa_echo_facilities: EPA ECHO facility list, metal-finishing / machining / aerospace / metals NAICS (weekly snapshot).

Source (US EPA, Enforcement and Compliance History Online; no key, no login, User-Agent "public-data-fetch/1.0")
    ECHO Exporter, one zip holding ECHO_EXPORTER.csv (about 3.2 million facilities, 133 columns, refreshed weekly):
        https://echo.epa.gov/files/echodownloads/echo_exporter.zip
    Column descriptions: https://echo.epa.gov/tools/data-downloads/echo-exporter-summary (data-downloads page:
    https://echo.epa.gov/tools/data-downloads). The zip (about 450 MB) is streamed to disk and the CSV is read row by
    row from inside the zip; nothing is held in memory but the kept rows.

Filters
    * Kept: facilities with at least one NAICS code (FAC_NAICS_CODES, plus the CAA/CWA/RCRA program NAICS lists) in
      the target list: 3327xx machine shops / turned products / screws (incl. 332710), 332811-332813 heat treating,
      coating and plating, 3329xx other fabricated metal, 3364xx aerospace products and parts, 336992 military
      vehicles, 3344xx electronic components, 3345xx instruments, 331xxx primary metals (mills, foundries),
      3399xx other miscellaneous manufacturing, 488190 other support activities for air transport (aircraft MRO),
      481xxx air transportation. 4- and 5-digit codes count when every 6-digit code under them is a target
      (e.g. 33271, 3328, 48819); see naics_target().
    * Every matched facility is staged with its name and street as published (owner decision 2026-12-09), sole
      proprietors and individual registrants included. individual = 1 when the person test (screen_name / person_flag)
      reads the registrant as a person: the whole name reads as a person's name, or the owner part of 'OWNER DBA TRADE
      NAME' does; a person-like name that recurs at 3+ sites or in 2+ states is read as a company (individual = 0).
      trade_name holds the part after DBA. Only rows with a blank name are left out. The ECHO report URL, demographic
      fields and federal case ids are not staged.
    * facilities_diligence (compliance history) leaves out individual = 1 rows: individuals stay out of compliance and
      enforcement tables.

Outputs
    stage  <cache>/stage/epa_echo_facilities/facilities.jsonl.gz            one row per kept facility (no compliance data)
    stage  <cache>/stage/epa_echo_facilities/facilities_diligence.jsonl.gz  FLAGGED: inspection / action / penalty /
                                                                            compliance-status counts and dates
    stage  <cache>/stage/epa_echo_facilities/portfolio_sites.jsonl.gz       portfolio companies' own plants (any NAICS)
    web    data/public/web/epa_echo_facilities.json   account map (no compliance data), at most 3,000 rows
    prov   data/public/provenance/epa_echo_facilities.json
    The raw zip goes to <cache>/raw/epa_echo_facilities/ and is deleted after staging unless --keep-raw. With
    --keep-raw a zip already on disk whose size matches the server's Content-Length is reused (no download).

Usage
    python3 data/public/fetch/epa_echo_facilities.py [--raw-dir DIR] [--stage-dir DIR] [--keep-raw]
                                                     [--retrieved YYYY-MM-DD]
"""
import argparse
import collections
import csv
import datetime as dt
import email.utils
import gzip
import hashlib
import io
import json
import os
import re
import shutil
import sys
import time
import urllib.error
import urllib.request
import zipfile

DATASET = "epa_echo_facilities"
UA = "public-data-fetch/1.0"
HOME = os.path.expanduser("~")
FETCH_DIR = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.abspath(os.path.join(FETCH_DIR, "..", "..", ".."))
CACHE = os.path.join(HOME, "ATL", "public-data-cache")
DEFAULT_RAW = os.path.join(CACHE, "raw", DATASET)
DEFAULT_STAGE = os.path.join(CACHE, "stage", DATASET)
FAA_AIRCRAFT = os.path.join(CACHE, "stage", "faa_registry", "aircraft.jsonl.gz")
WEB_PATH = os.path.join(REPO, "data", "public", "web", DATASET + ".json")
PROV_PATH = os.path.join(REPO, "data", "public", "provenance", DATASET + ".json")

URL = "https://echo.epa.gov/files/echodownloads/echo_exporter.zip"
MEMBER = "ECHO_EXPORTER.csv"
DOC_URL = "https://echo.epa.gov/tools/data-downloads/echo-exporter-summary"
LANDING_URL = "https://echo.epa.gov/tools/data-downloads"
WEB_MAX = 3000

# ---- target NAICS (shared with epa_rcra_generators and epa_tri_facilities)
NAICS_PREFIXES = ("3327", "33281", "3329", "3364", "336992", "3345", "3344", "331", "3399", "488190", "481")
NAICS_COARSE_OK = {"3328", "48819"}  # coarser codes whose every 6-digit child is a target
WEB_GROUPS = ("3364", "33271", "3328")  # aerospace, machine shops (332710), coating/plating/heat treating
NAICS_GROUPS = [  # label for the web file and research note, first match wins
    ("3327", "Machine shops, turned products, screws"), ("3328", "Coating, engraving, heat treating, plating"),
    ("3329", "Other fabricated metal products"), ("3364", "Aerospace products and parts"),
    ("336992", "Military armored vehicles"), ("3344", "Electronic components"), ("3345", "Instruments"),
    ("331", "Primary metals (mills, foundries)"), ("3399", "Other miscellaneous manufacturing"),
    ("48819", "Aircraft support and MRO (488190)"), ("481", "Air transportation"),
]

sys.path.insert(0, FETCH_DIR)
import resolve  # noqa: E402  (imports build_db; standard library only)
import sam_fpds_entities as sfe  # noqa: E402
from exim_authorizations import person_basis  # noqa: E402  (shared screen + two-word supplement)


def log(msg, ds=DATASET):
    print("[%s] %s" % (ds, msg), file=sys.stderr, flush=True)


# ----------------------------------------------------------------------------------------------- shared helpers

def naics_target(code):
    """True when a published NAICS code (2017/2022 or older, 4-6 digits) falls inside the target list."""
    c = re.sub(r"\D", "", code or "")
    if len(c) < 4:
        return False
    return c.startswith(NAICS_PREFIXES) or c in NAICS_COARSE_OK


def naics_group(code):
    c = code or ""
    for p, label in NAICS_GROUPS:
        if c.startswith(p) or (p == "3328" and c.startswith("3328")):
            return label
    return None


def split_codes(*vals):
    """Codes in published order across one or more space/comma separated fields, de-duplicated."""
    out = []
    for v in vals:
        for c in re.split(r"[\s,;]+", v or ""):
            c = re.sub(r"\D", "", c)
            if c and c not in out:
                out.append(c)
    return out


def pick_naics(codes):
    """'naics' = the first listed code when it is a target (the source's first/primary code), else the first target
    code in listed order. Returns None when no code is a target."""
    tg = [c for c in codes if naics_target(c)]
    if not tg:
        return None
    return codes[0] if codes and codes[0] == tg[0] else tg[0]


def web_pick(rows, tier, order, n):
    """Pick up to n rows for an account map. Rows are ranked by tier(r) (lower first: e.g. active before inactive);
    within a tier the preferred codes come first, taken in turn from aerospace (3364), machine shops (33271 = 332710)
    and coating/plating/heat treating (3328) so no one group fills the map, each group ordered by order(r); then the
    rest of the tier by order(r)."""
    out = []
    tiers = collections.defaultdict(list)
    for r in rows:
        tiers[tier(r)].append(r)
    for t in sorted(tiers):
        rs = sorted(tiers[t], key=order)
        groups = [[r for r in rs if (r["naics"] or "").startswith(p)] for p in WEB_GROUPS]
        rest = [r for r in rs if not (r["naics"] or "").startswith(WEB_GROUPS)]
        i = 0
        while any(i < len(g) for g in groups):
            for g in groups:
                if i < len(g):
                    out.append(g[i])
            i += 1
        out.extend(rest)
        if len(out) >= n:
            break
    return out[:n]


def iso_mdy(v):
    m = re.match(r"^\s*(\d{1,2})/(\d{1,2})/(\d{4})", v or "")
    if not m:
        return None
    try:
        return dt.date(int(m.group(3)), int(m.group(1)), int(m.group(2))).isoformat()
    except ValueError:
        return None


def num(v):
    v = (v or "").replace(",", "").replace("$", "").strip()
    if not v:
        return None
    try:
        f = float(v)
    except ValueError:
        return None
    return int(round(f)) if abs(f - round(f)) < 1e-9 else round(f, 2)


def coord(v, lo, hi):
    try:
        f = float((v or "").strip())
    except ValueError:
        return None
    return round(f, 5) if lo <= f <= hi and f != 0 else None


def zip5(v):
    m = re.match(r"^\s*(\d{5})", v or "")
    return m.group(1) if m and m.group(1) != "00000" else None


def clean(v):
    v = (v or "").strip()
    return v or None


# Industrial and trade words missing from the shared BUSINESS_WORDS list. A name holding one of them is a business
# ('K C JONES PLATING', 'CHESTER FOUNDRY', 'Y NOT USED TIRES'), so the person screen is not applied to it.
EXTRA_BUSINESS = set("""
PLATING PLATERS ELECTROPLATING ANODIZING POLISHING GALVANIZING GALVANIZERS FINISHING FINISHERS FINISHES COATING
COATINGS POWDER PAINT PAINTING PAINTERS BLASTING SANDBLASTING GRINDING HEAT TREATING TREATERS FOUNDRY FOUNDRIES
CASTING CASTINGS FORGE FORGING FORGINGS STAMPING STAMPINGS SPRINGS WIRE TUBE TUBES TUBING PIPE ALLOY ALLOYS BRASS
BRONZE ALUMINUM IRON IRONWORKS WELDING WELDERS MOLD MOLDS MOLDING PATTERN PATTERNS MACHINERY ABRASIVES CUTLERY KNIVES
FIREARMS GUNS AMMUNITION BATTERY BATTERIES LITHOGRAPHY PRINTING PRINTERS PHOTO SIGNS SIGN JEWELRY JEWELERS GUITARS
BOATS BOATWORKS WOODWORKING CABINETS FURNITURE MODELS TIRES TIRE WRECKING SALVAGE COLLISION BODY REPAIR GARAGE
CHEVROLET DATSUN HYUNDAI TOYOTA NISSAN HONDA BROTHERS BROS SONS FACTORY PLANT MILL MILLS STORE STORES DRUG MARKET
WASH CLEANERS BEAUTY TELEPHONE ELEM ELEMENTARY CORRECTIONAL PRISON AIRPORT HANGAR TRAVEL EXTERIORS CUSTOM CUSTOMS
DENTAL OPTICAL SPORTS SPORTING GOLF FISHING ARCHERY TOYS GAMES INSTRUMENT DISPLAYS LOT
SILVERSMITH SILVERSMITHS STORAGE MOBIL SAWMILL PETROLEUM AUTOBODY GRAPHICS RENT CAR RUBBER STAMP SOLDER WINDOW WINDOWS
MICRO PARK MAIN INTERCONNECTIONS ADVANCED ART STOP SITE COAST FIELD ARMS PRESS GLASS PLASTICS SCREW BOLT GEAR GEARS
MFG MFGR MFRS MFR MFG'S CIRCUIT CIRCUITS AIRMOTIVE BIOTECH EXTRUSION EXTRUSIONS EXTRUSTION MOTORSPORTS MINERALS TOWERS
LIGHTING ROD RODS ENGINE ENGINES MARKER MARKERS FLARE ORIGINALS BILLIARDS RADIATOR JEWELER LETTERS HAUL
""".split())


SPACED_FORM_RX = re.compile(r"\b(L\.?\s?L\.?\s?C|L\.?\s?L\.?\s?P|L\.?\s?P|I\.?\s?N\.?\s?C|C\.?\s?O\.?\s?R\.?\s?P)\.?$")


def org_person_basis(name, given, surnames):
    """Shared screen (exim_authorizations.person_basis), skipped when the name holds an industrial/trade word."""
    up = (name or "").upper().strip()
    toks = set(t for t in re.split(r"[^A-Z]+", up) if t)
    if toks & EXTRA_BUSINESS:
        return None
    if SPACED_FORM_RX.search(up):  # 'L P', 'L L C', 'I N C' written with spaces
        return None
    if "-" in up and not re.search(r"\s", up):  # one hyphenated token ('CURTISS-WRIGHT'): a company, not a person
        return None
    return person_basis(name, given, surnames)


DBA_RX = re.compile(r"\s+(?:D\s*/\s*B\s*/\s*A|DBA|D\.B\.A\.?)\s+", re.I)
CO_RX = re.compile(r"\s+(?:C/O|ATTN:?|ATTENTION)\s+.*$", re.I)


PERSON_RULE = (
    "Rows are kept and flagged, never dropped, blanked or renamed (owner decision 2026-12-09): the name, trade name "
    "and street are staged as published, sole proprietors and individual registrants included, and individual = 1 "
    "marks a registrant the person test reads as a person. The test is the shared person-name screen (sam_fpds_entities."
    "person_name_basis, given names and surnames counted from the FAA registry's individual registrants, plus the "
    "two-word supplement in exim_authorizations.person_basis), skipped for names holding an industrial or trade word "
    "(EXTRA_BUSINESS in epa_echo_facilities: plating, foundry, machinery, mfg ...), a legal form written with spaces at "
    "the end ('L P') or a single hyphenated token ('CURTISS-WRIGHT'); 'C/O' and 'ATTN' tails are ignored for the test "
    "only. individual = 1 when the whole name reads as a person's name, or when the owner part of 'OWNER DBA TRADE "
    "NAME' does (a sole proprietor trading under a name); individual_basis gives the screen's reason. A whole name that "
    "reads as a person but recurs at 3+ sites or in 2+ states is read as a company (individual = 0, "
    "name_restored_recurring = true). Compliance and enforcement tables (*_diligence) leave individual = 1 rows out.")


def person_flag(name, given, surnames):
    """The person test behind the individual flag. Returns (basis or None, whole_name): basis is the screen's reason
    when the registrant reads as a person ('blank' for an empty name); whole_name is True when the whole published
    name (not only the owner part of 'OWNER DBA TRADE NAME') reads as a person, the case the recurrence rule may
    overturn. 'OWNER DBA TRADE' whose trade part alone reads as a person is an organisation (basis None)."""
    kept, basis, trade_only = screen_name(name, given, surnames)
    if basis == "blank":
        return "blank", True
    if kept is None:
        return basis, True
    if trade_only and basis and basis.startswith("dba_owner_"):
        return basis, False
    return None, False


def trade_name_of(name):
    """The part after DBA in 'OWNER DBA TRADE NAME' (C/O and ATTN tails cut), else None."""
    n = CO_RX.sub("", (name or "").strip()).strip(" ,;-")
    parts = DBA_RX.split(n, maxsplit=1)
    return (parts[1].strip(" ,;-") or None) if len(parts) == 2 else None


def screen_name(name, given, surnames):
    """Organisation-only screen. Returns (name_to_keep or None, basis or None, trade_name_only flag).
    'C/O ...' and 'ATTN ...' tails are cut. A whole name that reads as a person (shared screen) is dropped. For
    'OWNER DBA TRADE NAME' whose owner part reads as a person, only the trade name is kept."""
    n = CO_RX.sub("", (name or "").strip()).strip(" ,;-")
    if not n:
        return None, "blank", False
    parts = DBA_RX.split(n, maxsplit=1)
    if len(parts) == 2:
        owner, trade = parts[0].strip(" ,;-"), parts[1].strip(" ,;-")
        b_owner = org_person_basis(owner, given, surnames)
        if b_owner:
            if trade and not org_person_basis(trade, given, surnames):
                return trade, "dba_owner_" + b_owner, True
            return None, "dba_" + b_owner, False
        b_trade = org_person_basis(trade, given, surnames) if trade else None
        if b_trade:
            return owner, "dba_trade_" + b_trade, True
        return n, None, False
    b = org_person_basis(n, given, surnames)
    return (None, b, False) if b else (n, None, False)


def load_screen():
    given, surnames = sfe.load_given_names(FAA_AIRCRAFT)
    return given, surnames


def http_head(url, ds=DATASET):
    for i in range(4):
        try:
            req = urllib.request.Request(url, method="HEAD", headers={"User-Agent": UA})
            with urllib.request.urlopen(req, timeout=60) as r:
                return r.status, dict(r.headers)
        except urllib.error.HTTPError as e:
            if 400 <= e.code < 500 and e.code not in (403, 429):
                return e.code, {}
            log("HEAD HTTP %s (%d/4)" % (e.code, i + 1), ds)
        except Exception as e:  # noqa: BLE001
            log("HEAD failed (%d/4): %s" % (i + 1, e), ds)
        time.sleep(5 * (i + 1))
    return None, {}


def download(url, dest, ds=DATASET, expect_bytes=None):
    """Stream url to dest (no whole-file read), retrying 403/429/5xx with backoff. Reuses dest when it already has the
    expected size. Returns (bytes, sha256)."""
    if expect_bytes and os.path.exists(dest) and os.path.getsize(dest) == expect_bytes:
        log("raw present: %s" % os.path.basename(dest), ds)
    else:
        time.sleep(10)  # echo.epa.gov robots.txt asks for Crawl-delay: 10 (the HEAD came just before)
        for i in range(5):
            try:
                req = urllib.request.Request(url, headers={"User-Agent": UA})
                with urllib.request.urlopen(req, timeout=300) as r, open(dest + ".part", "wb") as out:
                    shutil.copyfileobj(r, out, 1 << 20)
                os.replace(dest + ".part", dest)
                break
            except urllib.error.HTTPError as e:
                if 400 <= e.code < 500 and e.code not in (403, 429):
                    raise SystemExit("HTTP %s for %s" % (e.code, url))
                log("GET HTTP %s (%d/5) %s" % (e.code, i + 1, url), ds)
            except Exception as e:  # noqa: BLE001
                log("GET failed (%d/5) %s: %s" % (i + 1, url, e), ds)
            if i == 4:
                raise SystemExit("giving up on " + url)
            time.sleep(10 * (i + 1))
    h = hashlib.sha256()
    with open(dest, "rb") as f:
        for b in iter(lambda: f.read(1 << 20), b""):
            h.update(b)
    return os.path.getsize(dest), h.hexdigest()


def http_date(v):
    try:
        return email.utils.parsedate_to_datetime(v).date().isoformat()
    except Exception:  # noqa: BLE001
        return None


def write_jsonl(path, rows):
    with gzip.open(path, "wt", encoding="utf-8") as g:
        for r in rows:
            g.write(json.dumps(r, ensure_ascii=False, separators=(",", ":")) + "\n")


def gz_size(path):
    return os.path.getsize(path) if os.path.exists(path) else None


# ----------------------------------------------------------------------------------------------- portfolio plants

# (company, regex on the published facility name, state or None, basis). Valence add-on names and the Precise
# platform's acquired company come from data/firm.json (ATL press releases); state constraints keep look-alikes out.
PORTFOLIO_RULES = [
    ("Valence Surface Technologies", r"\bVAL[AE]NCE SURFACE\b", None, "name contains VALENCE SURFACE"),
    ("Valence Surface Technologies", r"\bDBA VALENCE\b", None, "name 'DBA VALENCE'"),
    ("Valence Surface Technologies", r"^VALENCE EVERETT\b", "WA", "name 'VALENCE EVERETT' (Valence Everett site)"),
    ("Valence Surface Technologies", r"\bCAMETOID\b", None, "name contains CAMETOID (add-on 2026)"),
    ("Valence Surface Technologies", r"\bFOUNTAIN PLATING\b", "MA", "add-on Fountain Plating (2020), Massachusetts"),
    ("Valence Surface Technologies", r"\bH ?& ?W GLOBAL\b", "PA", "add-on H&W Global Industries (2021), Pennsylvania"),
    ("Valence Surface Technologies", r"\bB ?& ?M PAINTING CO\b", "AR", "add-on B&M Painting (2022), Camden AR"),
    ("Valence Surface Technologies", r"\bC\.?I\.?L\.? (METAL FINISHING|ELECTROPLATING)\b", None,
     "add-on C.I.L. Metal Finishing / Electroplating (2025)"),
    ("Valence Surface Technologies", r"\bFORESIGHT FINISHING\b", "AZ", "add-on Foresight Finishing (2025), Arizona"),
    ("Precise Aerospace & Defense", r"\bPRECISE METAL PRODUCTS\b", "AZ",
     "platform acquisition Precise Metal Products (2026), Phoenix AZ"),
]
PORTFOLIO_RX = [(c, re.compile(rx), st, basis) for c, rx, st, basis in PORTFOLIO_RULES]
# the brief's own search terms for Precise; hits are recorded in provenance and judged, not staged automatically
PRECISE_TERMS_RX = re.compile(r"\bPRECISE (AEROSPACE|MACHINING)\b")


def portfolio_match(name, state):
    up = (name or "").upper()
    for c, rx, st, basis in PORTFOLIO_RX:
        if rx.search(up) and (st is None or st == state):
            return c, basis
    return None, None


# ----------------------------------------------------------------------------------------------- diligence columns

# (stage field, source column, kind) kind: int | usd | date | text
DILIGENCE_COLS = [
    ("inspection_count", "FAC_INSPECTION_COUNT", "int"),
    ("last_inspection_date", "FAC_DATE_LAST_INSPECTION", "date"),
    ("last_inspection_epa_date", "FAC_DATE_LAST_INSPECTION_EPA", "date"),
    ("last_inspection_state_date", "FAC_DATE_LAST_INSPECTION_STATE", "date"),
    ("informal_action_count", "FAC_INFORMAL_COUNT", "int"),
    ("last_informal_action_date", "FAC_DATE_LAST_INFORMAL_ACTION", "date"),
    ("formal_action_count", "FAC_FORMAL_ACTION_COUNT", "int"),
    ("last_formal_action_date", "FAC_DATE_LAST_FORMAL_ACTION", "date"),
    ("penalty_count", "FAC_PENALTY_COUNT", "int"),
    ("total_penalties_usd", "FAC_TOTAL_PENALTIES", "usd"),
    ("last_penalty_date", "FAC_DATE_LAST_PENALTY", "date"),
    ("last_penalty_usd", "FAC_LAST_PENALTY_AMT", "usd"),
    ("quarters_with_noncompliance", "FAC_QTRS_WITH_NC", "int"),
    ("programs_with_snc", "FAC_PROGRAMS_WITH_SNC", "int"),
    ("compliance_status", "FAC_COMPLIANCE_STATUS", "text"),
    ("snc_flag", "FAC_SNC_FLG", "text"),
    ("compliance_history_12q", "FAC_3YR_COMPLIANCE_HISTORY", "text"),
    ("caa_evaluation_count", "CAA_EVALUATION_COUNT", "int"),
    ("caa_informal_action_count", "CAA_INFORMAL_COUNT", "int"),
    ("caa_formal_action_count", "CAA_FORMAL_ACTION_COUNT", "int"),
    ("caa_last_formal_action_date", "CAA_DATE_LAST_FORMAL_ACTION", "date"),
    ("caa_penalties_usd", "CAA_PENALTIES", "usd"),
    ("caa_last_penalty_date", "CAA_LAST_PENALTY_DATE", "date"),
    ("caa_last_penalty_usd", "CAA_LAST_PENALTY_AMT", "usd"),
    ("caa_quarters_with_noncompliance", "CAA_QTRS_WITH_NC", "int"),
    ("caa_compliance_status", "CAA_COMPLIANCE_STATUS", "text"),
    ("caa_hpv_flag", "CAA_HPV_FLAG", "text"),
    ("cwa_inspection_count", "CWA_INSPECTION_COUNT", "int"),
    ("cwa_informal_action_count", "CWA_INFORMAL_COUNT", "int"),
    ("cwa_formal_action_count", "CWA_FORMAL_ACTION_COUNT", "int"),
    ("cwa_last_formal_action_date", "CWA_DATE_LAST_FORMAL_ACTION", "date"),
    ("cwa_penalties_usd", "CWA_PENALTIES", "usd"),
    ("cwa_last_penalty_date", "CWA_LAST_PENALTY_DATE", "date"),
    ("cwa_last_penalty_usd", "CWA_LAST_PENALTY_AMT", "usd"),
    ("cwa_quarters_with_noncompliance", "CWA_QTRS_WITH_NC", "int"),
    ("cwa_compliance_status", "CWA_COMPLIANCE_STATUS", "text"),
    ("cwa_snc_flag", "CWA_SNC_FLAG", "text"),
    ("rcra_inspection_count", "RCRA_INSPECTION_COUNT", "int"),
    ("rcra_informal_action_count", "RCRA_INFORMAL_COUNT", "int"),
    ("rcra_formal_action_count", "RCRA_FORMAL_ACTION_COUNT", "int"),
    ("rcra_last_formal_action_date", "RCRA_DATE_LAST_FORMAL_ACTION", "date"),
    ("rcra_penalties_usd", "RCRA_PENALTIES", "usd"),
    ("rcra_last_penalty_date", "RCRA_LAST_PENALTY_DATE", "date"),
    ("rcra_last_penalty_usd", "RCRA_LAST_PENALTY_AMT", "usd"),
    ("rcra_quarters_with_noncompliance", "RCRA_QTRS_WITH_NC", "int"),
    ("rcra_compliance_status", "RCRA_COMPLIANCE_STATUS", "text"),
    ("rcra_snc_flag", "RCRA_SNC_FLAG", "text"),
    ("sdwa_informal_action_count", "SDWA_INFORMAL_COUNT", "int"),
    ("sdwa_formal_action_count", "SDWA_FORMAL_ACTION_COUNT", "int"),
    ("sdwa_compliance_status", "SDWA_COMPLIANCE_STATUS", "text"),
    ("sdwa_snc_flag", "SDWA_SNC_FLAG", "text"),
    ("federal_case_count", "FEC_NUMBER_OF_CASES", "int"),
    ("federal_case_last_date", "FEC_LAST_CASE_DATE", "date"),
    ("federal_case_penalties_usd", "FEC_TOTAL_PENALTIES", "usd"),
]


def conv(v, kind):
    if kind == "int":
        n = num(v)
        return int(n) if n is not None else None
    if kind == "usd":
        return num(v)
    if kind == "date":
        return iso_mdy(v)
    return clean(v)


# ----------------------------------------------------------------------------------------------- main

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--raw-dir", default=DEFAULT_RAW)
    ap.add_argument("--stage-dir", default=DEFAULT_STAGE)
    ap.add_argument("--keep-raw", action="store_true")
    ap.add_argument("--retrieved", default=dt.date.today().isoformat())
    a = ap.parse_args()
    os.makedirs(a.raw_dir, exist_ok=True)
    os.makedirs(a.stage_dir, exist_ok=True)

    given, surnames = load_screen()
    log("person screen: %d given names, %d surnames" % (len(given), len(surnames)))

    st, hdr = http_head(URL)
    if st != 200:
        raise SystemExit("ECHO exporter answered HTTP %s; nothing written" % st)
    expect = int(hdr.get("Content-Length") or 0) or None
    file_date = http_date(hdr.get("Last-Modified"))
    dest = os.path.join(a.raw_dir, "echo_exporter.zip")
    nbytes, digest = download(URL, dest, expect_bytes=expect)
    log("zip: %d bytes, last-modified %s" % (nbytes, file_date))

    z = zipfile.ZipFile(dest)
    info = z.getinfo(MEMBER)
    member_date = dt.date(*info.date_time[:3]).isoformat()
    cap = max(x for x in (file_date, member_date) if x)  # dates beyond the file date are data errors
    f = io.TextIOWrapper(z.open(MEMBER), encoding="latin-1", newline="")
    rd = csv.DictReader(f)
    need = ["REGISTRY_ID", "FAC_NAME", "FAC_STREET", "FAC_CITY", "FAC_STATE", "FAC_ZIP", "FAC_COUNTY", "FAC_LAT", "FAC_LONG",
            "FAC_ACTIVE_FLAG", "FAC_NAICS_CODES", "FAC_SIC_CODES", "CAA_NAICS", "CWA_NAICS", "RCRA_NAICS",
            "AIR_FLAG", "NPDES_FLAG", "RCRA_FLAG", "TRI_FLAG", "GHG_FLAG", "RCRA_IDS", "TRI_IDS", "FAC_FEDERAL_FLG",
            "FAC_MAJOR_FLAG"] + [c for _, c, _ in DILIGENCE_COLS]
    missing = [h for h in need if h not in rd.fieldnames]
    if missing:
        raise SystemExit("missing columns: %s" % missing)
    date_cols = [c for _, c, k in DILIGENCE_COLS if k == "date"]

    stats = collections.Counter()
    person_reasons = collections.Counter()
    facilities, diligence, sites, precise_term_hits = [], [], [], []
    max_date = None
    group_counts = collections.Counter()

    def add(rec, name, basis, codes, naics):
        nonlocal max_date
        state = (rec["FAC_STATE"] or "").strip().upper() or None
        for c in date_cols:
            d = iso_mdy(rec[c])
            if d and d <= cap and (max_date is None or d > max_date):
                max_date = d
        rid = rec["REGISTRY_ID"].strip()
        group_counts[naics_group(naics)] += 1
        facilities.append({
            "registry_id": rid, "name": name, "name_key": resolve.nm(name), "trade_name": trade_name_of(name),
            "individual": 1 if basis else 0, "individual_basis": basis,
            "street": clean(rec["FAC_STREET"]), "city": clean(rec["FAC_CITY"]), "county": clean(rec["FAC_COUNTY"]), "state": state,
            "zip5": zip5(rec["FAC_ZIP"]), "lat": coord(rec["FAC_LAT"], -90, 90),
            "lon": coord(rec["FAC_LONG"], -180, 180),
            "naics": naics, "naics_list": codes, "naics_group": naics_group(naics),
            "sic": (split_codes(rec["FAC_SIC_CODES"]) or [None])[0], "sic_list": split_codes(rec["FAC_SIC_CODES"]),
            "active": rec["FAC_ACTIVE_FLAG"].strip().upper() == "Y",
            "federal_facility": rec["FAC_FEDERAL_FLG"].strip().upper() == "Y",
            "major_flag": rec["FAC_MAJOR_FLAG"].strip().upper() == "Y",
            "air_program": rec["AIR_FLAG"].strip().upper() == "Y",
            "water_program": rec["NPDES_FLAG"].strip().upper() == "Y",
            "rcra_program": rec["RCRA_FLAG"].strip().upper() == "Y",
            "tri_reporter": rec["TRI_FLAG"].strip().upper() == "Y",
            "ghg_reporter": rec["GHG_FLAG"].strip().upper() == "Y",
            "rcra_ids": split_codes_raw(rec["RCRA_IDS"]), "tri_ids": split_codes_raw(rec["TRI_IDS"]),
            "name_restored_recurring": False,  # set below
            "source_as_of": None,  # filled below
        })
        d = {"registry_id": rid, "name": name, "state": state, "individual": 0}
        for fld, col, kind in DILIGENCE_COLS:
            v = conv(rec[col], kind)
            if kind == "date" and v and v > cap:
                v = None
            d[fld] = v
        diligence.append(d)

    name_rows, name_states, whole_name_person = collections.Counter(), collections.defaultdict(set), []

    for rec in rd:
        stats["rows_source"] += 1
        state = (rec["FAC_STATE"] or "").strip().upper() or None
        raw_name = (rec["FAC_NAME"] or "").strip()
        # ---- portfolio plants: any NAICS, whole file
        comp, basis = portfolio_match(raw_name, state)
        if PRECISE_TERMS_RX.search(raw_name.upper()):
            precise_term_hits.append({"name": raw_name, "city": clean(rec["FAC_CITY"]), "state": state,
                                      "naics": split_codes(rec["FAC_NAICS_CODES"])})
        if comp:
            sb, _ = person_flag(raw_name, given, surnames)
            sites.append({"company": comp, "name": raw_name, "individual": 1 if sb and sb != "blank" else 0,
                          "street": clean(rec["FAC_STREET"]), "city": clean(rec["FAC_CITY"]), "state": state,
                          "zip5": zip5(rec["FAC_ZIP"]), "lat": coord(rec["FAC_LAT"], -90, 90),
                          "lon": coord(rec["FAC_LONG"], -180, 180), "registry_id": rec["REGISTRY_ID"].strip(),
                          "naics_list": split_codes(rec["FAC_NAICS_CODES"]),
                          "active": rec["FAC_ACTIVE_FLAG"].strip().upper() == "Y", "match_basis": basis})
        # ---- NAICS filter
        codes = split_codes(rec["FAC_NAICS_CODES"], rec["CAA_NAICS"], rec["CWA_NAICS"], rec["RCRA_NAICS"])
        naics = pick_naics(codes)
        if not naics:
            continue
        stats["naics_match"] += 1
        pbasis, whole = person_flag(raw_name, given, surnames)
        if pbasis == "blank":  # a placeholder with no name: not a registrant record
            stats["blank_name"] += 1
            continue
        nk = raw_name.upper()
        name_rows[nk] += 1
        name_states[nk].add(state)
        if trade_name_of(raw_name):
            stats["dba_rows"] += 1
        if pbasis and whole:
            whole_name_person.append((len(facilities), nk))
        add(rec, raw_name, pbasis, codes, naics)
    # a whole name that reads as a person but recurs at 3+ facilities or in 2+ states is a company (e.g. ROCKWELL
    # COLLINS): individual = 0
    for i, nk in whole_name_person:
        if name_rows[nk] >= 3 or len(name_states[nk]) >= 2:
            r = facilities[i]
            r["individual"], r["individual_basis"], r["name_restored_recurring"] = 0, None, True
            stats["restored_recurring_name"] += 1
    whole_name_person.clear()
    for r in facilities:
        if r["individual"]:
            person_reasons[r["individual_basis"]] += 1
    stats["individual"] = sum(r["individual"] for r in facilities)
    stats["dba_owner_individual"] = sum(1 for r in facilities if r["individual"]
                                        and (r["individual_basis"] or "").startswith("dba_owner_"))
    # compliance history: individuals stay out (owner rule); every other kept facility has a row
    diligence = [d for d, r in zip(diligence, facilities) if not r["individual"]]
    z.close()
    source_as_of = min(max_date or cap, cap)
    for r in facilities:
        r["source_as_of"] = source_as_of
    for r in diligence:
        r["source_as_of"] = source_as_of
    log("facilities: %d kept of %d (NAICS match %d, blank name %d, individual %d, DBA rows %d, recurring person-like "
        "names read as companies %d); diligence %d; as-of %s"
        % (len(facilities), stats["rows_source"], stats["naics_match"], stats["blank_name"], stats["individual"],
           stats["dba_rows"], stats["restored_recurring_name"], len(diligence), source_as_of))
    sites.sort(key=lambda r: (r["company"], r["state"] or "", r["city"] or "", r["name"]))
    log("portfolio sites: %d" % len(sites))

    p_fac = os.path.join(a.stage_dir, "facilities.jsonl.gz")
    p_dil = os.path.join(a.stage_dir, "facilities_diligence.jsonl.gz")
    p_sites = os.path.join(a.stage_dir, "portfolio_sites.jsonl.gz")
    write_jsonl(p_fac, facilities)
    write_jsonl(p_dil, diligence)
    write_jsonl(p_sites, sites)

    # ---- web: account map only, no compliance fields
    mapped = [r for r in facilities if r["lat"] is not None and r["lon"] is not None]

    def web_order(r):
        programs = sum((r["air_program"], r["water_program"], r["rcra_program"], r["tri_reporter"], r["ghg_reporter"]))
        return (-programs, not r["major_flag"], r["name_key"] or "", r["registry_id"])
    pick = web_pick(mapped, lambda r: not r["active"], web_order, WEB_MAX)
    web = {
        "dataset": DATASET,
        "title": "Metal-finishing and aerospace manufacturing facilities (EPA ECHO, snapshot)",
        "source_url": LANDING_URL,
        "retrieved": a.retrieved,
        "source_as_of": source_as_of,
        "note": ("Account map of facilities in EPA's ECHO facility register whose NAICS codes include machine shops "
                 "(3327), coating, plating and heat treating (33281), other fabricated metal (3329), aerospace "
                 "products and parts (3364), military vehicles (336992), electronic components (3344), instruments "
                 "(3345), primary metals (331), other miscellaneous manufacturing (3399), aircraft support/MRO "
                 "(488190) or air transportation (481). Snapshot of the weekly ECHO export of %s (newest date in the "
                 "rows: %s). Rule: active facilities with coordinates first; within them aerospace (3364xx), machine-shop "
                 "(332710) and coating/plating (3328xx) codes first, taken in turn, then the other codes; within "
                 "each group facilities in more EPA programs first; at most %d rows "
                 "(%d listed of %d kept facilities, %d with coordinates). naics is the facility's first listed code "
                 "when it is in the list, else its first code that is. Location is city/ZIP level with ECHO's "
                 "coordinates (the street is in the stage table). Includes sole proprietors and individual "
                 "registrants as published; individual = 1 marks a name that reads as a person or sole proprietor."
                 % (file_date or member_date, source_as_of, WEB_MAX, len(pick), len(facilities), len(mapped))),
        "cols": ["name", "city", "state", "zip5", "naics", "lat", "lon", "individual"],
        "rows": [[r["name"], r["city"], r["state"], r["zip5"], r["naics"], r["lat"], r["lon"], r["individual"]]
                 for r in pick],
    }
    with open(WEB_PATH, "w", encoding="utf-8") as fh:
        json.dump(web, fh, ensure_ascii=False, separators=(",", ":"))
    log("web: %d rows, %d bytes" % (len(pick), os.path.getsize(WEB_PATH)))

    # ---- provenance
    act = sum(1 for r in facilities if r["active"])
    prov = {
        "dataset": DATASET,
        "title": "EPA ECHO facility register (ECHO Exporter): metal-finishing, machining, aerospace and metals NAICS",
        "publisher": "US Environmental Protection Agency, Enforcement and Compliance History Online (ECHO)",
        "source_url": LANDING_URL,
        "sources": [{"url": URL, "file": "echo_exporter.zip", "member": MEMBER, "retrieved": a.retrieved,
                     "bytes": nbytes, "sha256": digest, "member_bytes": info.file_size, "last_modified": file_date,
                     "rows": stats["rows_source"], "source_as_of": source_as_of}],
        "data_dictionary": DOC_URL,
        "source_as_of": source_as_of,
        "source_as_of_note": ("Newest inspection/action/penalty date among the kept facilities (%s), not later than "
                              "the export's own date (%s, HTTP Last-Modified; zip member dated %s). ECHO refreshes "
                              "the export weekly." % (source_as_of, file_date, member_date)),
        "licence": "US Government work, not subject to copyright in the US (17 U.S.C. 105); ECHO downloads are public "
                   "with no key or registration (https://echo.epa.gov/tools/data-downloads).",
        "refresh": "Weekly (ECHO rebuilds the exporter each weekend). Re-running the script downloads the zip "
                   "(about 450 MB, one request plus a HEAD), streams the CSV and rewrites all outputs; a scheduled "
                   "weekly run after Monday picks up the new file.",
        "filters": ("Kept: facilities with at least one NAICS code (FAC_NAICS_CODES plus the CAA, CWA and RCRA program "
                    "NAICS lists) in the target list (prefixes %s; also the coarse codes %s). %d of %d rows matched; "
                    "%d with a blank name were left out. Every other matched row is staged with its name and street "
                    "as published: %d carry individual = 1 (%d of them 'OWNER DBA TRADE NAME' rows whose owner reads "
                    "as a person; %d rows carry a DBA and its trade_name); %d names that read as a person but recur at "
                    "3 or more facilities or in 2 or more states are read as companies (individual = 0). "
                    "facilities_diligence leaves the %d individual = 1 rows out. County FIPS, census block, "
                    "demographic fields, the ECHO report URL and federal case ids are not staged."
                    % (", ".join(NAICS_PREFIXES), ", ".join(sorted(NAICS_COARSE_OK)), stats["naics_match"],
                       stats["rows_source"], stats["blank_name"], stats["individual"], stats["dba_owner_individual"],
                       stats["dba_rows"], stats["restored_recurring_name"], stats["individual"])),
        "tables": {
            "facilities": {
                "rows_source": stats["rows_source"], "rows_kept": len(facilities), "gz_bytes": gz_size(p_fac),
                "individual_rows": stats["individual"],
                "level": "one row per ECHO facility (REGISTRY_ID) in the target NAICS list; no compliance data",
                "fields": {
                    "registry_id": "EPA Facility Registry Service id (REGISTRY_ID); joins TRI 'FRS ID'",
                    "name": "FAC_NAME as published (the whole 'OWNER DBA TRADE NAME' when it has one)",
                    "name_key": "resolve.nm(name)",
                    "trade_name": "the part of FAC_NAME after DBA / D/B/A, else null",
                    "individual": "1 when the person test reads the registrant as a person or sole proprietor (see "
                                  "person_rule), else 0",
                    "individual_basis": "the person screen's reason when individual = 1 (e.g. given_first, initial, "
                                        "dba_owner_given_name), else null",
                    "street": "FAC_STREET as published",
                    "city": "FAC_CITY", "county": "FAC_COUNTY", "state": "FAC_STATE (2-letter)",
                    "zip5": "first 5 digits of FAC_ZIP", "lat": "FAC_LAT, decimal degrees (5 dp)",
                    "lon": "FAC_LONG, decimal degrees (5 dp)",
                    "naics": "first listed NAICS when it is a target code, else the first target code in listed "
                             "order (ECHO does not mark a primary code; 4-5 digit codes are kept as published)",
                    "naics_list": "all NAICS codes, FAC_NAICS_CODES first then CAA/CWA/RCRA program codes, de-duplicated",
                    "naics_group": "plain-English group of naics",
                    "sic": "first listed SIC (FAC_SIC_CODES)", "sic_list": "all SIC codes",
                    "active": "FAC_ACTIVE_FLAG = Y", "federal_facility": "FAC_FEDERAL_FLG = Y",
                    "major_flag": "FAC_MAJOR_FLAG = Y (major permitted source in any program)",
                    "air_program": "AIR_FLAG", "water_program": "NPDES_FLAG", "rcra_program": "RCRA_FLAG",
                    "tri_reporter": "TRI_FLAG", "ghg_reporter": "GHG_FLAG",
                    "rcra_ids": "RCRAInfo handler ids (join epa_rcra_generators.handlers.handler_id)",
                    "tri_ids": "TRI facility ids (join epa_tri_facilities.facilities.trifd)",
                    "name_restored_recurring": "true when the name reads as a person's but recurs at 3+ facilities or "
                                               "in 2+ states, so it is read as a company (individual = 0)",
                    "source_as_of": "dataset as-of date",
                },
            },
            "facilities_diligence": {
                "rows_kept": len(diligence), "gz_bytes": gz_size(p_dil), "flagged": "diligence", "sensitive": True,
                "individual_rows": 0, "individual_rows_left_out": stats["individual"],
                "level": "one row per facility in 'facilities' with individual = 0 (individuals stay out of "
                         "compliance tables): EPA inspection, informal/formal action, penalty and "
                         "compliance-status counts and dates, all programs and per program (CAA air, CWA water, "
                         "RCRA waste, SDWA drinking water) plus federal case counts; no narrative, no case ids. "
                         "Never used in web files, titles or notes.",
                "fields": dict([("registry_id", "REGISTRY_ID"), ("name", "as in facilities"), ("state", "FAC_STATE"),
                                ("individual", "always 0 (individual = 1 facilities are left out)")]
                               + [(fld, "%s (%s)" % (col, {"int": "count", "usd": "US dollars", "date": "ISO date",
                                                            "text": "code/status as published"}[k]))
                                  for fld, col, k in DILIGENCE_COLS]
                               + [("source_as_of", "dataset as-of date")]),
            },
            "portfolio_sites": {
                "rows_kept": len(sites), "gz_bytes": gz_size(p_sites),
                "individual_rows": sum(r["individual"] for r in sites),
                "level": "portfolio companies' own plants found by name in the whole ECHO register (any NAICS); "
                         "the centre list for 'within driving distance'",
                "fields": {"company": "portfolio company", "name": "facility name as published",
                           "individual": "1 when the name reads as a person (person_rule), else 0",
                           "street": "FAC_STREET", "city": "FAC_CITY",
                           "state": "FAC_STATE", "zip5": "FAC_ZIP first 5", "lat": "FAC_LAT", "lon": "FAC_LONG",
                           "registry_id": "REGISTRY_ID", "naics_list": "FAC_NAICS_CODES",
                           "active": "FAC_ACTIVE_FLAG = Y", "match_basis": "which name rule matched"},
                "rules": [{"company": c, "name_regex": rx, "state": st, "basis": b} for c, rx, st, b in PORTFOLIO_RULES],
                "precise_brief_term_hits": precise_term_hits,
                "precise_note": ("The search terms PRECISE AEROSPACE and PRECISE MACHINING match only other companies "
                                 "(listed in precise_brief_term_hits: aerospace plastics in Yorba Linda/Corona CA, an "
                                 "aerospace machine shop in Tulsa OK, an etching shop in Cedar Park TX); ATL's "
                                 "announcement links none of them to Precise Aerospace & Defense, so none is staged. "
                                 "The platform was formed by acquiring Precise Metal Products (Phoenix AZ), which "
                                 "ECHO lists by that name; those rows are staged."),
            },
        },
        "naics_groups_kept": {k or "other": v for k, v in group_counts.most_common()},
        "keys": ["registry_id", "name", "name_key", "city", "state", "zip5", "lat", "lon", "naics", "rcra_ids",
                 "tri_ids"],
        "summary": {"facilities": len(facilities), "active": act, "with_coordinates": len(mapped),
                    "web_rows": len(pick), "web_individual_rows": sum(r["individual"] for r in pick),
                    "portfolio_sites": len(sites)},
        "person_rule": PERSON_RULE,
        "person_rows_dropped": 0,
        "individual_rows": {"facilities": stats["individual"], "facilities_diligence": 0,
                            "portfolio_sites": sum(r["individual"] for r in sites)},
        "individual_reasons": {k: v for k, v in person_reasons.items() if k},
        "blank_name_rows_dropped": stats["blank_name"],
        "gaps": [
            "Includes sole proprietors and individual registrants as published (name, trade name and street); "
            "individual = 1 marks them (%d facilities) so lists can be narrowed to organisations. The flag comes "
            "from a name screen and can misread a few names either way. facilities_diligence leaves them out."
            % stats["individual"],
            "ECHO lists regulated facilities, so plants outside every EPA program are missing; NAICS codes are "
            "self-reported or program-assigned, often missing (many facilities carry SIC only) and sometimes stale.",
            "ECHO does not mark a primary NAICS code; 'naics' is the first listed code when it is a target, else the "
            "first target code (see fields).",
            "Facility names often differ from the legal entity and there is no parent-company field (TRI has one); "
            "matching is by name + city/state or by registry_id.",
            "Inactive facilities are kept (active = false) because ECHO's flag lags closures and openings.",
            "3399xx (other miscellaneous manufacturing) is broad: it includes jewelry, signs, sporting goods and "
            "medical supplies, not only aerospace suppliers.",
            "Compliance, inspection and penalty fields are only in facilities_diligence (flagged), never in the web "
            "file; they describe EPA records, not findings about a company.",
        ],
        "script": "data/public/fetch/%s.py" % DATASET,
    }
    with open(PROV_PATH, "w", encoding="utf-8") as fh:
        json.dump(prov, fh, ensure_ascii=False, indent=1)
        fh.write("\n")

    if not a.keep_raw:
        shutil.rmtree(a.raw_dir, ignore_errors=True)
        log("raw folder deleted")
    print(json.dumps({"facilities": len(facilities), "diligence": len(diligence), "portfolio_sites": len(sites),
                      "web_rows": len(pick), "source_as_of": source_as_of, "file_date": file_date,
                      "person_dropped": 0, "individual": stats["individual"], "gz": {"facilities": gz_size(p_fac),
                      "facilities_diligence": gz_size(p_dil), "portfolio_sites": gz_size(p_sites)}}))


def split_codes_raw(v):
    """Ids as published (space/comma separated), de-duplicated, order kept."""
    out = []
    for c in re.split(r"[\s,;]+", v or ""):
        c = c.strip()
        if c and c not in out:
            out.append(c)
    return out


if __name__ == "__main__":
    main()
