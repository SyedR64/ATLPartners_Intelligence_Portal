#!/usr/bin/env python3
"""uk_hmrc_traders: UK importers and exporters of aircraft, aircraft parts and gas turbines (HMRC monthly trader files).

A reference list of UK firms, kept apart from the US company table: nothing here is matched to US companies and no
`match` column is written.

Source (HMRC via www.uktradeinfo.com, no key, no login, User-Agent "ATL-public-data/1.0", <= 1 request per second)
    The "Latest bulk data sets" page https://www.uktradeinfo.com/trade-data/latest-bulk-data-sets/ links, under
    "Importer and exporter details", one zip of importers and one of exporters for the latest trade month, e.g.
    /media/abnk2thi/importers2609.zip and /media/r1ibub35/exporters2609.zip. The folder names change every month, so
    the script reads the links from the page and takes the newest importersYYMM / exportersYYMM pair. Each zip holds
    one tab-separated text file, no header, 59 columns: month (YYYYMM), line number (a trader with more than 50 codes
    continues on lines 2, 3, ...), trader name, five address lines, postcode, then up to 50 commodity codes (CN8,
    8 digits; a few entries are 2-digit chapter numbers). The page says the files list UK importers and exporters
    that trade with non-EU countries and GB importers and exporters trading with EU countries. No values, volumes,
    counterparties or company numbers are published.
    The uktradeinfo OData interface is not used: the two bulk files are enough.

Filters
    * Kept: traders with at least one code in HS chapter 88 (aircraft, spacecraft and parts: 8801 to 8807) or HS
      heading 8411 (turbojets, turbopropellers and other gas turbines, and their parts), including the 2-digit entry
      "88" (chapter only, as published). No logistics filter: the files list goods codes only, nothing marks a
      forwarder or carrier.
    * Not staged: placeholder names (GBNONEU).
    * Individuals are kept as published and flagged: individual = 1 when the name reads as a person's name (sole
      traders appear under their own names) under the shared screen sam_fpds_entities.person_name_basis (given/surname
      lists counted from the FAA registry, as fmc_oti.py loads them), or this dataset's supplements 'given_any' and
      'joint_names' (see person_basis()); individual_basis gives the reason. A guard leaves names whose letters carry a
      legal form broken by HMRC's fixed-width wrapping ('LIMITE D') at individual = 0.
    * Address: the five address lines (joined as published) and the full postcode are staged, plus the town (one
      address line, chosen by rule) and the postcode district (outward code, e.g. 'RG14').

Outputs
    stage  <cache>/stage/uk_hmrc_traders/traders.jsonl.gz   one row per trader per direction (import or export)
    web    data/public/web/uk_hmrc_traders.json             <= 1,000 traders, one row per trader, both directions
    prov   data/public/provenance/uk_hmrc_traders.json
    Raw zips go to <cache>/raw/uk_hmrc_traders/ and are deleted after staging unless --keep-raw.

Usage
    python3 data/public/fetch/uk_hmrc_traders.py [--raw-dir DIR] [--stage-dir DIR] [--keep-raw]
"""
import argparse
import collections
import datetime as dt
import gzip
import hashlib
import html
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

DATASET = "uk_hmrc_traders"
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

SITE = "https://www.uktradeinfo.com"
LANDING = SITE + "/trade-data/latest-bulk-data-sets/"
LICENCE_URL = "https://www.nationalarchives.gov.uk/doc/open-government-licence/version/3/"
ATTRIBUTION = "Contains public sector information licensed under the Open Government Licence v3.0."
WEB_MAX = 1000
MIN_GAP_S = 1.0

sys.path.insert(0, FETCH_DIR)
import sam_fpds_entities as sfe  # noqa: E402

_last = [0.0]


def log(msg):
    print("[%s] %s" % (DATASET, msg), file=sys.stderr, flush=True)


def http_get(url, tries=4, timeout=180):
    """GET with the plain client name, <= 1 request per second. Returns (status, bytes, headers).
    A 4xx answer is returned at once (no retry: it is the host's decision, not a network fault)."""
    for i in range(tries):
        wait = MIN_GAP_S - (time.time() - _last[0])
        if wait > 0:
            time.sleep(wait)
        _last[0] = time.time()
        try:
            req = urllib.request.Request(url, headers={"User-Agent": UA})
            with urllib.request.urlopen(req, timeout=timeout) as r:
                return r.status, r.read(), dict(r.headers)
        except urllib.error.HTTPError as e:
            if 400 <= e.code < 500:
                return e.code, b"", dict(e.headers or {})
            log("HTTP %s (%d/%d) %s" % (e.code, i + 1, tries, url))
        except Exception as e:  # noqa: BLE001
            log("GET failed (%d/%d) %s: %s" % (i + 1, tries, url, e))
        if i == tries - 1:
            raise RuntimeError("giving up on " + url)
        time.sleep(5 * (i + 1))


def sha256(b):
    return hashlib.sha256(b).hexdigest()


# ----------------------------------------------------------------------------------------------- commodity codes

def is_aero(code):
    """HS chapter 88 (any code starting 88, including the 2-digit chapter entry) or heading 8411."""
    return code.startswith("88") or code.startswith("8411")


PRODUCT_LABELS = [  # (code prefix, short label); first match wins
    ("8801", "balloons, gliders"), ("8802", "aircraft"), ("8804", "parachutes"),
    ("8805", "launch gear, flight simulators"), ("8806", "unmanned aircraft"), ("8807", "aircraft parts"),
    ("84111", "turbojets"), ("84112", "turboprops"), ("84118", "other gas turbines"),
    ("841191", "turbojet and turboprop parts"), ("841199", "gas turbine parts"), ("88", "chapter 88 (code not given)"),
]


def product_labels(codes):
    out = []
    for c in sorted(codes):
        lab = next((lab for p, lab in PRODUCT_LABELS if c.startswith(p)), None)
        if lab and lab not in out:
            out.append(lab)
    return out


def core_aero(codes):
    """Aircraft (8802), aircraft parts (8807), heading 8411 or the bare chapter entry: the web file's population."""
    return any(c[:4] in ("8802", "8807", "8411") or c == "88" for c in codes)


# ----------------------------------------------------------------------------------------------- names

PLACEHOLDER_RE = re.compile(r"^GB(NON)?EU$|^(UNKNOWN|NOT KNOWN|N/?A)$")
# Letters-only forms of legal endings; HMRC's fixed-width wrapping splits them ('LIMITE D', 'LIMIT ED', 'LT D').
WRAPPED_FORM_RE = re.compile(r"(LIMITED|LIMITE|LTD|PLC|LLP|GMBH|INCORPORATED|CORPORATION|COMPANY|GONGSI|SPZOO)$")
FOREIGN_FORM_RE = re.compile(r"\bSP\.?\s*Z\s*O\.?\s*O\b|\bS\.?\s*R\.?\s*O\b|\bA/S\b|\bB\.V\b", re.I)
# Common given names absent from the FAA-derived list (it counts mostly US male registrants); used only by 'given_any'.
UK_GIVEN = set("""
ALISON AMANDA ANGELA ANNE BEVERLEY CAROL CAROLINE CATHERINE CLAIRE CLIVE DAWN DEBORAH ELAINE EMMA FIONA GARETH GERAINT
GILLIAN GLYN HAYLEY HELEN IAIN IAN JACQUELINE JANE JANET JOANNE JULIE KAREN KATE KATHRYN KIRSTY LESLEY LINDA LORRAINE
LOUISE LYNNE MANDY MARGARET MARIA NICOLA NIGEL RHYS SALLY SAMANTHA SARAH SHARON SIAN SIOBHAN SUSAN TRACEY TRACY
WENDY YVONNE ALISTAIR ALASDAIR ANGUS CALLUM DECLAN DERMOT EOIN FERGUS GRAEME HAMISH NEIL OWAIN RHODRI ROSS STUART
""".split())


def business_hint(name):
    """True when the name carries a legal form that the word-level screen cannot see (wrapped or foreign form)."""
    up = (name or "").upper()
    letters = re.sub(r"[^A-Z]", "", up)
    return bool(WRAPPED_FORM_RE.search(letters) or FOREIGN_FORM_RE.search(up))


def given_any(name, given, surnames):
    """This dataset's supplement: letters only, 2 to 4 words once suffixes are dropped, no business word, and at
    least one word a common given name (FAA-derived list or UK_GIVEN). HMRC often prints sole traders surname first
    ('SURNAME GIVEN MIDDLE'), which the shared rule 'given_first' does not see."""
    up = (name or "").upper()
    if not up or re.search(r"[0-9&@/]", up):
        return None
    toks = [t for t in re.split(r"[^\w]+", up.replace(".", "").replace("'", "")) if t]
    if not toks or not all(t.isalpha() and t.isascii() for t in toks):
        return None
    if set(toks) & (sfe.BUSINESS_WORDS | sfe.LEGAL_FORM_ABBREV):
        return None
    toks = [t for t in toks if t not in sfe.NAME_SUFFIXES]
    if not 2 <= len(toks) <= 4 or sum(1 for t in toks if len(t) > 1) < 2:
        return None
    return "given_any" if any(t in given or t in UK_GIVEN for t in toks) else None


def person_basis(name, given, surnames):
    """Shared screen first (sfe.person_name_basis), then 'given_any'. A sole trader 'X T/A Y' is screened on X."""
    if business_hint(name):
        return None
    owner = re.split(r"\s+(?:T/A|TA|TRADING AS)\s+", name or "", maxsplit=1, flags=re.I)[0]
    if owner != name and business_hint(owner):
        return None
    for n in ([owner, name] if owner != name else [name]):
        basis = sfe.person_name_basis(n, given, surnames) or given_any(n, given, surnames)
        if basis:
            return basis if n == name else "trading_as_" + basis
    # joint traders 'FIRST LAST & FIRST LAST' (partnerships of people): every part reads as a person's name
    parts = [p.strip() for p in re.split(r"\s*&\s*|\s+AND\s+", owner, flags=re.I) if p.strip()]
    if len(parts) >= 2 and all(sfe.person_name_basis(p, given, surnames) or given_any(p, given, surnames)
                               for p in parts):
        return "joint_names"
    return None


# ----------------------------------------------------------------------------------------------- places

COUNTIES = set("""
BEDFORDSHIRE|BERKSHIRE|BUCKINGHAMSHIRE|CAMBRIDGESHIRE|CHESHIRE|CORNWALL|CUMBRIA|DERBYSHIRE|DEVON|DORSET|DURHAM|
COUNTY DURHAM|EAST RIDING OF YORKSHIRE|EAST YORKSHIRE|EAST SUSSEX|ESSEX|GLOUCESTERSHIRE|GREATER LONDON|
GREATER MANCHESTER|HAMPSHIRE|HEREFORDSHIRE|HERTFORDSHIRE|ISLE OF WIGHT|KENT|LANCASHIRE|LEICESTERSHIRE|LINCOLNSHIRE|
MERSEYSIDE|NORFOLK|NORTH YORKSHIRE|NORTHAMPTONSHIRE|NORTHUMBERLAND|NOTTINGHAMSHIRE|OXFORDSHIRE|RUTLAND|SHROPSHIRE|
SOMERSET|NORTH SOMERSET|SOUTH YORKSHIRE|STAFFORDSHIRE|SUFFOLK|SURREY|TYNE AND WEAR|TYNE & WEAR|WARWICKSHIRE|
WEST MIDLANDS|WEST SUSSEX|WEST YORKSHIRE|WILTSHIRE|WORCESTERSHIRE|MIDDLESEX|MIDDX|CLEVELAND|HUMBERSIDE|AVON|
SOUTH GLOUCESTERSHIRE|HERTS|HANTS|BERKS|BUCKS|OXON|WILTS|GLOS|LANCS|LEICS|LINCS|NOTTS|STAFFS|WORCS|CAMBS|BEDS|
NORTHANTS|YORKSHIRE|SUSSEX|N YORKSHIRE|W YORKSHIRE|S YORKSHIRE|E SUSSEX|W SUSSEX|W MIDLANDS|N YORKS|W YORKS|S YORKS|
ABERDEENSHIRE|ANGUS|ARGYLL|ARGYLL AND BUTE|AYRSHIRE|NORTH AYRSHIRE|SOUTH AYRSHIRE|EAST AYRSHIRE|CLACKMANNANSHIRE|
DUMFRIES AND GALLOWAY|DUMFRIESSHIRE|FIFE|HIGHLAND|HIGHLANDS|LANARKSHIRE|NORTH LANARKSHIRE|SOUTH LANARKSHIRE|
LOTHIAN|WEST LOTHIAN|EAST LOTHIAN|MIDLOTHIAN|MORAY|PERTH AND KINROSS|PERTHSHIRE|RENFREWSHIRE|EAST RENFREWSHIRE|
SCOTTISH BORDERS|STIRLINGSHIRE|WEST DUNBARTONSHIRE|EAST DUNBARTONSHIRE|ORKNEY|SHETLAND|ANGLESEY|ISLE OF ANGLESEY|
CARMARTHENSHIRE|CEREDIGION|CONWY|DENBIGHSHIRE|FLINTSHIRE|GWYNEDD|MONMOUTHSHIRE|PEMBROKESHIRE|POWYS|
VALE OF GLAMORGAN|GLAMORGAN|SOUTH GLAMORGAN|MID GLAMORGAN|WEST GLAMORGAN|GWENT|CLWYD|DYFED
""".replace("\n", "").split("|"))
COUNTRY_LINES = {"UNITED KINGDOM", "UK", "U.K.", "ENGLAND", "SCOTLAND", "WALES", "NORTHERN IRELAND", "GREAT BRITAIN",
                 "GB", "BRITAIN"}
STREET_RE = re.compile(r"\d|\b(ROAD|RD|STREET|LANE|AVENUE|AVE|DRIVE|CLOSE|CRESCENT|SQUARE|TERRACE|ESTATE|ESTAT|"
                       r"ESTA|EST|INDUSTRIAL|IND|HOUSE|BUILDING|BUILDIN|FLOOR|UNIT|SUITE|AIRPORT|WHARF|BOULEVARD|"
                       r"QUAY|MEWS|HANGAR|PO BOX|C/O)\b|\bPARK$|\bWAY$|\bPLACE$|\bCOURT$|\bCENTRE$", re.I)
POSTCODE_RE = re.compile(r"^([A-Z]{1,2}\d[A-Z\d]?)\s*(\d[A-Z]{2})$")
POSTCODE_AREAS = {  # Royal Mail postcode areas: letters -> area name (London's eight areas share one name)
    "AB": "Aberdeen", "AL": "St Albans", "B": "Birmingham", "BA": "Bath", "BB": "Blackburn", "BD": "Bradford",
    "BH": "Bournemouth", "BL": "Bolton", "BN": "Brighton", "BR": "Bromley", "BS": "Bristol", "BT": "Belfast",
    "CA": "Carlisle", "CB": "Cambridge", "CF": "Cardiff", "CH": "Chester", "CM": "Chelmsford", "CO": "Colchester",
    "CR": "Croydon", "CT": "Canterbury", "CV": "Coventry", "CW": "Crewe", "DA": "Dartford", "DD": "Dundee",
    "DE": "Derby", "DG": "Dumfries and Galloway", "DH": "Durham", "DL": "Darlington", "DN": "Doncaster",
    "DT": "Dorchester", "DY": "Dudley", "E": "London", "EC": "London", "EH": "Edinburgh", "EN": "Enfield",
    "EX": "Exeter", "FK": "Falkirk", "FY": "Blackpool", "G": "Glasgow", "GL": "Gloucester", "GU": "Guildford",
    "GY": "Guernsey", "HA": "Harrow", "HD": "Huddersfield", "HG": "Harrogate", "HP": "Hemel Hempstead",
    "HR": "Hereford", "HS": "Outer Hebrides", "HU": "Hull", "HX": "Halifax", "IG": "Ilford", "IM": "Isle of Man",
    "IP": "Ipswich", "IV": "Inverness", "JE": "Jersey", "KA": "Kilmarnock", "KT": "Kingston upon Thames",
    "KW": "Kirkwall", "KY": "Kirkcaldy", "L": "Liverpool", "LA": "Lancaster", "LD": "Llandrindod Wells",
    "LE": "Leicester", "LL": "Llandudno", "LN": "Lincoln", "LS": "Leeds", "LU": "Luton", "M": "Manchester",
    "ME": "Rochester", "MK": "Milton Keynes", "ML": "Motherwell", "N": "London", "NE": "Newcastle upon Tyne",
    "NG": "Nottingham", "NN": "Northampton", "NP": "Newport", "NR": "Norwich", "NW": "London", "OL": "Oldham",
    "OX": "Oxford", "PA": "Paisley", "PE": "Peterborough", "PH": "Perth", "PL": "Plymouth", "PO": "Portsmouth",
    "PR": "Preston", "RG": "Reading", "RH": "Redhill", "RM": "Romford", "S": "Sheffield", "SA": "Swansea",
    "SE": "London", "SG": "Stevenage", "SK": "Stockport", "SL": "Slough", "SM": "Sutton", "SN": "Swindon",
    "SO": "Southampton", "SP": "Salisbury", "SR": "Sunderland", "SS": "Southend-on-Sea", "ST": "Stoke-on-Trent",
    "SW": "London", "SY": "Shrewsbury", "TA": "Taunton", "TD": "Galashiels", "TF": "Telford", "TN": "Tonbridge",
    "TQ": "Torquay", "TR": "Truro", "TS": "Cleveland", "TW": "Twickenham", "UB": "Southall", "W": "London",
    "WA": "Warrington", "WC": "London", "WD": "Watford", "WF": "Wakefield", "WN": "Wigan", "WR": "Worcester",
    "WS": "Walsall", "WV": "Wolverhampton", "YO": "York", "ZE": "Shetland",
}


def is_county(s):
    s = s.upper().strip(" .,")
    return (s in COUNTIES or s.endswith("SHIRE") or re.match(r"^(CO\.?|COUNTY)\s+[A-Z]", s) is not None
            or s.startswith("CITY OF "))


COUNTY_SUFFIXES = sorted((c for c in COUNTIES if " " in c or len(c) > 5), key=len, reverse=True)


def town_of(addr_lines):
    """Town from the five address lines: going up from the lowest part (lines split at ',' and '/'), skip countries,
    counties and street-like parts (digits, ROAD, ESTATE, AIRPORT ...); the first other part is the town, with a
    trailing county dropped ('CRAWLEY WEST SUSSEX' gives 'Crawley'). Parts with digits stop the search, and the first
    part of the first address line (usually a building or street) is never taken. None when nothing qualifies."""
    parts = []
    for i, ln in enumerate(addr_lines):
        for j, p in enumerate(re.split(r"[,/]", ln or "")):
            p = re.sub(r"\s+", " ", p).strip(" .-")
            if p:
                parts.append((i == 0 and j == 0, p))
    for first, p in reversed(parts):
        up = p.upper()
        if up in COUNTRY_LINES or is_county(up):
            continue
        if re.search(r"\d", up) or first:
            return None
        if STREET_RE.search(up) or len(up) < 3:
            continue
        for c in COUNTY_SUFFIXES:
            if up.endswith(" " + c) and len(up) > len(c) + 3:
                p = p[:len(p) - len(c) - 1].strip(" ,")
                break
        return smart_title(p)
    return None


def smart_title(s):
    out = []
    for w in re.split(r"(\s+|-)", s.lower()):
        out.append(w if w in ("on", "upon", "le", "in", "the", "of", "and", "under", "by") else w.capitalize())
    s = "".join(out)
    s = re.sub(r"\bSt\b\.?", "St", s)
    return s[:1].upper() + s[1:]


def postcode_parts(pc):
    """(district, area letters) from a UK postcode; (None, None) when it does not read as one."""
    p = re.sub(r"\s+", " ", (pc or "").upper()).strip()
    m = POSTCODE_RE.match(p) or re.match(r"^([A-Z]{1,2}\d[A-Z\d]?)\s", p + " ")  # malformed inward part: keep outward
    if not m:
        return None, None
    district = m.group(1)
    area = re.match(r"^[A-Z]+", district).group(0)
    return district, area if area in POSTCODE_AREAS else None


# ----------------------------------------------------------------------------------------------- parse

def discover(page_html):
    """{'import': (url, 'YYMM'), 'export': (url, 'YYMM')}: the newest importers/exporters zips linked on the page."""
    found = {}
    for href in re.findall(r'href="([^"]+)"', page_html):
        href = html.unescape(href)
        m = re.search(r"/(importers|exporters)(\d{4})\.zip$", href, re.I)
        if not m:
            continue
        kind = "import" if m.group(1).lower() == "importers" else "export"
        url = href if href.startswith("http") else SITE + href
        if kind not in found or m.group(2) > found[kind][1]:
            found[kind] = (url, m.group(2))
    return found


def read_traders(zbytes):
    """Yield one dict per trader (continuation lines merged): name, address lines, postcode, codes, month."""
    z = zipfile.ZipFile(io.BytesIO(zbytes))
    txt = [n for n in z.namelist() if n.lower().endswith(".txt")]
    if len(txt) != 1:
        raise RuntimeError("expected one .txt in the zip, found %s" % z.namelist())
    raw = z.read(txt[0])
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError:
        text = raw.decode("cp1252", "replace")
    traders = collections.OrderedDict()
    stats = collections.Counter()
    for line in text.splitlines():
        if not line.strip():
            continue
        p = line.split("\t")
        if len(p) < 10:
            stats["short_lines"] += 1
            continue
        stats["lines"] += 1
        month, name, addr, pc = p[0].strip(), p[2].strip(), [x.strip() for x in p[3:8]], p[8].strip()
        key = (month, name, tuple(addr), pc)
        t = traders.get(key)
        if t is None:
            t = traders[key] = {"month": month, "name": name, "addr": addr, "postcode": pc, "codes": []}
        for c in p[9:]:
            c = c.strip()
            if c and c not in t["codes"]:
                t["codes"].append(c)
    stats["traders"] = len(traders)
    return list(traders.values()), stats, txt[0]


# ----------------------------------------------------------------------------------------------- main

def write_jsonl(path, rows):
    with gzip.open(path, "wt", encoding="utf-8") as g:
        for r in rows:
            g.write(json.dumps(r, ensure_ascii=False, separators=(",", ":")) + "\n")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--raw-dir", default=DEFAULT_RAW)
    ap.add_argument("--stage-dir", default=DEFAULT_STAGE)
    ap.add_argument("--keep-raw", action="store_true")
    a = ap.parse_args()
    os.makedirs(a.raw_dir, exist_ok=True)
    os.makedirs(a.stage_dir, exist_ok=True)
    today = dt.date.today().isoformat()

    given, surnames = sfe.load_given_names(FAA_AIRCRAFT)
    log("person screen: %d given names (+%d UK supplement), %d surnames" % (len(given), len(UK_GIVEN), len(surnames)))

    status, body, _h = http_get(LANDING)
    if status != 200:
        raise RuntimeError("landing page answered HTTP %s" % status)
    page = body.decode("utf-8", "replace")
    links = discover(page)
    if set(links) != {"import", "export"}:
        raise RuntimeError("could not find both trader zips on %s (found %s)" % (LANDING, links))
    licence_seen = "Open Government Licence v3.0" in page
    sources = [{"url": LANDING, "file": None, "retrieved": today, "bytes": len(body), "sha256": None,
                "source_as_of": None, "note": "landing page; the two zip links are read from it each run"}]

    stats = collections.Counter()
    person_reasons = collections.Counter()
    rows, months = [], set()
    per_dir = {}
    for direction in ("import", "export"):
        url, yymm = links[direction]
        status, zb, hdr = http_get(url)
        if status != 200 or zb[:2] != b"PK":
            raise RuntimeError("%s answered HTTP %s" % (url, status))
        fn = os.path.basename(url)
        with open(os.path.join(a.raw_dir, fn), "wb") as f:
            f.write(zb)
        traders, rstats, inner = read_traders(zb)
        tmonths = sorted({t["month"] for t in traders})
        months.update(tmonths)
        hl = {k.lower(): v for k, v in hdr.items()}
        sources.append({"url": url, "file": fn, "retrieved": today, "bytes": len(zb), "sha256": sha256(zb),
                        "last_modified": hl.get("last-modified"),
                        "source_as_of": "%s-%s" % (tmonths[-1][:4], tmonths[-1][4:6]) if tmonths else None,
                        "note": "%s file %s: %d lines, %d traders, trade month(s) %s"
                                % (direction, inner, rstats["lines"], rstats["traders"], ",".join(tmonths))})
        d = collections.Counter(lines=rstats["lines"], traders=rstats["traders"])
        for t in traders:
            aero = [c for c in t["codes"] if is_aero(c)]
            if not aero:
                continue
            d["aero_traders"] += 1
            if PLACEHOLDER_RE.match(t["name"].upper()):
                d["placeholder"] += 1
                continue
            basis = person_basis(t["name"], given, surnames)
            if basis:
                d["individual"] += 1
                person_reasons[basis] += 1
            district, area = postcode_parts(t["postcode"])
            codes8 = sorted({c for c in aero if len(c) == 8})
            n_all = len({c for c in t["codes"] if len(c) == 8})
            rows.append({
                "name": re.sub(r"\s+", " ", t["name"]).strip(),
                "address": ", ".join(x for x in t["addr"] if x) or None,
                "postcode": re.sub(r"\s+", " ", t["postcode"]).strip() or None,
                "town": town_of(t["addr"]),
                "postcode_district": district,
                "postcode_area": area,
                "region": POSTCODE_AREAS.get(area) if area else None,
                "direction": direction,
                "aero_codes": codes8,
                "aero_chapter_only_entry": "88" in aero,
                "products": product_labels(aero),
                "n_codes_month": n_all,
                "month": "%s-%s" % (t["month"][:4], t["month"][4:6]),
                "as_of": "%s-%s" % (t["month"][:4], t["month"][4:6]),
                "individual": 1 if basis else 0,
                "individual_basis": basis,
                "_pc": t["postcode"],  # in memory only (grouping for the web file); removed before writing
            })
            d["kept"] += 1
        per_dir[direction] = dict(d)
        stats.update({direction + "_" + k: v for k, v in d.items()})
        log("%s %s: %d traders, %d with aero codes, %d kept (%d individual), %d placeholders"
            % (direction, yymm, d["traders"], d["aero_traders"], d["kept"], d["individual"], d["placeholder"]))
    month = max(months)
    as_of = "%s-%s" % (month[:4], month[4:6])

    rows.sort(key=lambda r: (r["name"].upper(), r["postcode_district"] or "", r["direction"]))

    # ---- web file: one row per trader (name + full postcode, in memory), both directions combined
    groups = collections.OrderedDict()
    for r in rows:
        groups.setdefault((r["name"].upper(), r["_pc"].upper()), []).append(r)
    traders = []
    for _k, rs in groups.items():
        codes = sorted({c for r in rs for c in r["aero_codes"]} | ({"88"} if any(r["aero_chapter_only_entry"]
                                                                                    for r in rs) else set()))
        dirs = sorted({r["direction"] for r in rs})
        n_all = max(r["n_codes_month"] for r in rs)
        traders.append({"r": rs[0], "codes": codes, "dirs": dirs,
                        "share": len([c for c in codes if len(c) == 8]) / float(n_all) if n_all else 1.0})
    eligible = [t for t in traders if core_aero(t["codes"])]
    pick = sorted(eligible, key=lambda t: (-len(t["codes"]), -len(t["dirs"]), -t["share"], t["r"]["name"].upper()))
    pick = pick[:WEB_MAX]
    pick.sort(key=lambda t: (t["r"]["name"].upper(), t["r"]["postcode_district"] or ""))
    dir_label = {("import",): "import", ("export",): "export", ("export", "import"): "import & export"}
    web = {
        "dataset": DATASET,
        "title": "UK importers and exporters of aircraft, aircraft parts and gas turbines (HMRC trader lists)",
        "source_url": LANDING,
        "retrieved": today,
        "source_as_of": as_of,
        "note": ("A reference list of UK firms, not US targets: nothing here is matched to US companies. HMRC's "
                 "monthly importer and exporter lists for %s name each trader with the commodity codes it traded "
                 "that month (no values or volumes). Kept: traders with a code in HS chapter 88 or heading 8411. "
                 "Rule: of %d traders with an aircraft (8802), aircraft-part (8807) or turbine (8411) code, the %d "
                 "with the most such codes (ties: both directions first, then the larger share of their codes that "
                 "are aerospace), listed by name. Drones-only (8806), parachutes-only (8804) and other chapter-88-only "
                 "traders stay in the stage table. Town is one address line chosen by rule; district is the postcode's "
                 "outward code. Sole traders under their own names are listed as published and flagged "
                 "individual = 1 (%d rows here); filter individual = 0 for organisations only. %s"
                 % (as_of, len(eligible), len(pick), sum(t["r"]["individual"] for t in pick), ATTRIBUTION)),
        "cols": ["name", "town", "district", "region", "direction", "commodity_codes", "products", "month",
                 "individual"],
        "rows": [[t["r"]["name"], t["r"]["town"], t["r"]["postcode_district"], t["r"]["region"],
                  dir_label.get(tuple(t["dirs"]), "/".join(t["dirs"])), " ".join(t["codes"]),
                  "; ".join(product_labels(t["codes"])), t["r"]["month"], t["r"]["individual"]] for t in pick],
    }
    for r in rows:
        del r["_pc"]
    write_jsonl(os.path.join(a.stage_dir, "traders.jsonl.gz"), rows)
    log("stage traders: %d rows (%d import, %d export)"
        % (len(rows), sum(r["direction"] == "import" for r in rows), sum(r["direction"] == "export" for r in rows)))
    with open(WEB_PATH, "w", encoding="utf-8") as f:
        json.dump(web, f, ensure_ascii=False, separators=(",", ":"))
    log("web: %d rows of %d eligible traders, %d bytes" % (len(pick), len(eligible), os.path.getsize(WEB_PATH)))

    # ---- provenance
    n_ind = sum(r["individual"] for r in rows)
    no_town = sum(1 for r in rows if not r["town"])
    no_district = sum(1 for r in rows if not r["postcode_district"])
    prov = {
        "dataset": DATASET,
        "title": "UK importers and exporters of aircraft, aircraft parts and gas turbines (HMRC monthly trader "
                 "lists, HS chapter 88 and heading 8411)",
        "publisher": "HM Revenue & Customs (HMRC), published on www.uktradeinfo.com",
        "source_url": LANDING,
        "sources": sources,
        "source_as_of_note": "source_as_of is the trade month of the files (%s), not the publication or retrieval "
                             "date." % as_of,
        "refresh": "Monthly: HMRC publishes each month's trader lists about six weeks after the trade month. The zip "
                   "folder names change every month, so the script reads the links from %s on every run." % LANDING,
        "licence": "Open Government Licence v3.0 (%s), stated in the uktradeinfo.com footer ('All content is "
                   "available under the Open Government Licence v3.0, except where otherwise stated')%s. Required "
                   "attribution: '%s' No key, login or registration was used."
                   % (LICENCE_URL, "" if licence_seen else " (the footer text was not found on this run's page)",
                      ATTRIBUTION),
        "attribution": ATTRIBUTION,
        "filters": ("Both files of the newest month are read in full (%d import and %d export lines; a trader with "
                    "more than 50 codes continues on further lines, merged here). Kept: traders with at least one "
                    "code starting 88 (HS chapter 88, including the bare 2-digit entry '88') or 8411 (HS heading "
                    "8411): %d importers and %d exporters. Not staged: %d placeholder names (GBNONEU). Sole traders "
                    "are kept and flagged (person_rule). No logistics filter: the files carry goods codes only."
                    % (stats["import_lines"], stats["export_lines"], stats["import_aero_traders"],
                       stats["export_aero_traders"], stats["import_placeholder"] + stats["export_placeholder"])),
        "tables": {
            "traders": {
                "rows_source": stats["import_aero_traders"] + stats["export_aero_traders"],
                "rows_kept": len(rows),
                "individual_rows": n_ind,
                "level": "trader x direction: one row per trader (name + address + postcode in the source) per file "
                         "(import or export); a trader in both files has two rows",
                "fields": {
                    "name": "trader name as published (spaces collapsed); HMRC wraps long names at fixed width, so "
                            "some carry a stray space ('LIMITE D')",
                    "address": "the five address lines as published, blank lines left out, joined with ', '",
                    "postcode": "full postcode as published (spaces collapsed)",
                    "town": "one address part chosen by rule (town_of in the script): going up from the lowest "
                            "part (lines split at ',' and '/'), countries, counties (list in the script, '-SHIRE', "
                            "'CO X', 'CITY OF X') and street-like parts (ROAD, ESTATE, AIRPORT ...) are skipped; the "
                            "first other part is the town, a trailing county dropped; a part with digits or the first "
                            "part of the first line stops the search (null)",
                    "postcode_district": "outward code of the postcode (e.g. 'RG14')",
                    "postcode_area": "the district's letters (e.g. 'RG')",
                    "region": "Royal Mail postcode-area name for postcode_area (e.g. 'Reading'; the eight London "
                              "areas read 'London')",
                    "direction": "'import' (importers file) or 'export' (exporters file)",
                    "aero_codes": "sorted 8-digit CN8 codes of HS chapter 88 or heading 8411 the trader traded in "
                                  "the month",
                    "aero_chapter_only_entry": "true when the trader's line carries the bare 2-digit entry '88' "
                                               "(chapter 88 with no 8-digit code given)",
                    "products": "short labels for the aero codes (aircraft, aircraft parts, unmanned aircraft, "
                                "parachutes, turbojets, turboprops, other gas turbines, turbine parts ...)",
                    "n_codes_month": "number of distinct 8-digit codes (all chapters) the trader traded in the month "
                                     "in this direction: a breadth signal, not a size measure",
                    "month": "trade month, YYYY-MM",
                    "as_of": "trade month, YYYY-MM (= month)",
                    "individual": "1 when the name reads as a person's name (person_rule), else 0; derived, not in "
                                  "the source",
                    "individual_basis": "why individual is 1: the shared screen's reason, 'given_any', "
                                        "'trading_as_<reason>' or 'joint_names'; null when 0",
                },
            },
        },
        "web": {"file": "data/public/web/%s.json" % DATASET, "rows": len(pick), "eligible": len(eligible),
                "traders_staged": len(traders),
                "rule": "one row per trader (both directions combined); traders with an 8802, 8807 or 8411 code (or "
                        "the bare '88'); ranked by number of aero codes, then both directions first, then share of "
                        "the trader's codes that are aero, then name; first %d; listed by name" % WEB_MAX},
        "keys": ["name", "town", "postcode_district"],
        "person_rule": ("Rows are kept and flagged, never dropped or blanked for being a person: every row carries "
                        "individual (0/1) and individual_basis. individual = 1 when the trader's name reads as an "
                        "individual's name under the shared screen sam_fpds_entities.person_name_basis (letters only, 2-4 words, no business word, and a middle "
                        "initial or common given names/surnames counted from the FAA registry's individual "
                        "registrants, loaded as fmc_oti.py loads them), plus this dataset's supplement 'given_any' "
                        "(letters only, 2-4 words, no business word, and any word a common given name from the FAA "
                        "list or the script's UK_GIVEN list, because HMRC prints many sole traders surname first). "
                        "'X T/A Y' (trading as) is tested on X; 'joint_names' flags 'A & B' when every part reads "
                        "as a person's name. A guard leaves names whose letters end in a legal "
                        "form split by HMRC's fixed-width wrapping ('LIMITE D', 'LIMIT ED') or carry a foreign form "
                        "(sp. z o.o., A/S) at 0. %d rows flagged: %s. Name, address lines and postcode stay as "
                        "published. Filter individual = 0 to narrow a list to organisations."
                        % (n_ind, ", ".join("%s %d" % kv for kv in sorted(person_reasons.items())) or "none")),
        "person_rows_dropped": 0,
        "individual_rows": {"traders": n_ind},
        "individual_reasons": dict(person_reasons),
        "rows_dropped": {"placeholder": stats["import_placeholder"] + stats["export_placeholder"]},
        "per_file": per_dir,
        "match": "none: a reference list of UK firms; it is not matched to the US company table and has no match "
                 "column",
        "gaps": [
            "Includes sole proprietors and individual registrants as published: sole traders listed under their own "
            "names are staged with their name, address lines and postcode as HMRC released them, flagged "
            "individual = 1 (%d of %d rows; %d web rows). Filter individual = 0 for organisations only."
            % (n_ind, len(rows), sum(t["r"]["individual"] for t in pick)),
            "No values, quantities, counterparties or partner countries per trader: the lists say only that a "
            "trader traded a code in the month. Breadth of codes is not size.",
            "One month only (%s). A trader that imports or exports aerospace goods in other months but not this one "
            "is absent; run monthly (or add past months from the uktradeinfo archive) for a fuller population."
            % as_of,
            "No Companies House number or VAT/EORI number is published, so rows can be tied to UK registers only by "
            "name + postcode district.",
            "Town is chosen by rule from free-text address lines: %d of %d rows have no town (no part above the "
            "street lines reads as a town); a few towns are a locality or estate name rather than the post town; "
            "%d rows have no readable postcode district."
            % (no_town, len(rows), no_district),
            "Heading 8411 includes industrial gas turbines (841181/841182) and their parts, so power, oil and gas "
            "firms appear beside aerospace firms; products shows which.",
            "Chapter 88 includes consumer drones (8806) and parachutes (8804): retailers and sports clubs appear in "
            "the stage table; the web file lists only traders with an 8802, 8807 or 8411 code.",
            "Some names are foreign companies with a UK address (e.g. EU airlines, overseas sellers); they are kept "
            "as published.",
            "The 2-digit entries in the files (e.g. '88', '84') carry no 8-digit code; a bare '84' cannot be read as "
            "heading 8411 and is ignored.",
        ],
        "script": "data/public/fetch/%s.py" % DATASET,
    }
    with open(PROV_PATH, "w", encoding="utf-8") as f:
        json.dump(prov, f, ensure_ascii=False, indent=1)
        f.write("\n")

    if not a.keep_raw:
        shutil.rmtree(a.raw_dir, ignore_errors=True)
        log("raw folder deleted")
    print(json.dumps({"traders_rows": len(rows), "web_rows": len(pick), "eligible": len(eligible),
                      "individual": n_ind, "individual_reasons": dict(person_reasons),
                      "as_of": as_of, "no_town": no_town, "no_district": no_district}))


if __name__ == "__main__":
    main()
