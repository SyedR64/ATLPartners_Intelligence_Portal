#!/usr/bin/env python3
"""fmc_oti: Federal Maritime Commission ocean transportation intermediaries (NVOCCs and ocean freight forwarders).

Sources (Federal Maritime Commission, no key, no login, User-Agent "ATL-public-data/1.0", <= 1 request per second)
    A. The licensed and registered OTI list, https://www2.fmc.gov/OTI/reports/OTI_List.xlsx (about 2 MB). On every run
       the script asks for it once with the project client name. On 2026-12-09 the host (an Azure Application Gateway in
       front of www2.fmc.gov) answered HTTP 403 to that client name, so part A was not built; the result is recorded in
       provenance gaps. If the host ever answers 200, parse_oti_list() reads the workbook with zipfile + xml.etree and
       writes the table `otis` (see the provenance file for the planned fields). That code path was tested only on a
       small synthetic workbook with the published column names, never on the live file.
    B. The FMC's weekly "Ocean Transportation Intermediary License Applicants" notices on www.fmc.gov (WordPress post
       type oti-update), read through the site's public JSON interface:
       https://www.fmc.gov/wp-json/wp/v2/oti-update?per_page=100&page=N&_fields=id,date,modified,slug,link,title,content
       Each notice lists, per applicant, the company name (with its d/b/a trade names and the OTI type it applies for,
       NVO and/or OFF), its business address, its officers and the application type. Officer lines are not part of the
       applicant record and are not parsed into the stage table; the free-text application type is reduced to fixed
       categories and is not stored as text (the raw pages, kept with --keep-raw, hold both as published).

Filters (part B)
    * Every applicant block of every notice is read (all notices are logistics: NAICS 488510, freight transportation
      arrangement, so no sector filter is needed; the stage table carries naics_est = "488510").
    * Not staged: blocks whose legal name (before any d/b/a) is blank.
    * Individuals are kept as published and flagged: individual = 1 when the legal name (before any d/b/a) reads as a
      person's name under the shared screen sam_fpds_entities.person_name_basis or this dataset's 'no_business_word'
      supplement (person_basis()); individual_basis gives the reason. Trade names and renamed_to stay as published.
    * One row per company: blocks are grouped on resolve.nm(name) + zip5 (or + country text when there is no US ZIP);
      the address, trade names and OTI type come from the latest notice; dates and application kinds span all notices.

Outputs
    stage  <cache>/stage/fmc_oti/oti_applicants.jsonl.gz   (and otis.jsonl.gz only if part A downloads)
    web    data/public/web/fmc_oti.json        US applicants: the 1,500 with the most recent notice, listed by state then name
    prov   data/public/provenance/fmc_oti.json
    Raw JSON pages go to <cache>/raw/fmc_oti/ gzip-compressed (oti_update_pageN.json.gz) and are deleted after
    staging unless --keep-raw.

Usage
    python3 data/public/fetch/fmc_oti.py [--raw-dir DIR] [--stage-dir DIR] [--keep-raw]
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
import xml.etree.ElementTree as ET
import zipfile

DATASET = "fmc_oti"
UA = "ATL-public-data/1.0"
HOME = os.path.expanduser("~")
FETCH_DIR = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.abspath(os.path.join(FETCH_DIR, "..", "..", ".."))
CACHE = os.path.join(HOME, "ATL", "public-data-cache")
DEFAULT_RAW = os.path.join(CACHE, "raw", DATASET)
DEFAULT_STAGE = os.path.join(CACHE, "stage", DATASET)
ENTITY_KEYS = os.path.join(CACHE, "entity_keys.json.gz")
FAA_AIRCRAFT = os.path.join(CACHE, "stage", "faa_registry", "aircraft.jsonl.gz")
WEB_PATH = os.path.join(REPO, "data", "public", "web", DATASET + ".json")
PROV_PATH = os.path.join(REPO, "data", "public", "provenance", DATASET + ".json")

OTI_LIST_URL = "https://www2.fmc.gov/OTI/reports/OTI_List.xlsx"
OTI_LANDING = "https://www2.fmc.gov/oti/"
NOTICES_API = "https://www.fmc.gov/wp-json/wp/v2/oti-update"
NOTICES_FIELDS = "id,date,modified,slug,link,title,content"
NOTICES_PAGE = ("https://www.fmc.gov/licensing-and-certification/"
                "ocean-transportation-intermediary-license-status-changes/")
FMC_DATA_JSON = "https://www.fmc.gov/data.json"
NAICS_EST = "488510"
WEB_MAX = 1500
MIN_GAP_S = 1.0

sys.path.insert(0, FETCH_DIR)
import resolve  # noqa: E402  (imports build_db; standard library only)
import sam_fpds_entities as sfe  # noqa: E402

_last = [0.0]


def log(msg):
    print("[fmc_oti] " + msg, file=sys.stderr, flush=True)


def http_get(url, tries=4, timeout=120, ok_codes=(200,)):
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


# ----------------------------------------------------------------------------------------------- shared helpers

US_STATES = resolve.US_STATES
STATE_NAMES = {"FLORIDA": "FL", "CALIFORNIA": "CA", "TEXAS": "TX", "NEW YORK": "NY", "NEW JERSEY": "NJ",
               "ILLINOIS": "IL", "GEORGIA": "GA", "WASHINGTON": "WA"}
DBA_RE = resolve.DBA_SPLIT
MONTHS = {m: i for i, m in enumerate(["january", "february", "march", "april", "may", "june", "july", "august",
                                       "september", "october", "november", "december"], 1)}


def clean(s):
    s = html.unescape(re.sub(r"<[^>]+>", "", s or "")).replace("\xa0", " ")
    return re.sub(r"\s+", " ", s).strip()


def split_dba(name):
    """'X LLC dba Y dba Z' -> ('X LLC', ['Y', 'Z'])."""
    parts = [p.strip(" ,;") for p in DBA_RE.split(name or "")]
    parts = [p for p in parts if p]
    if not parts:
        return None, []
    return parts[0], parts[1:]


OTI_WORDS = set("""SHIPPING SHIPPERS CARGO CARGOS TRADING TRADE TRADERS BROKERAGE BROKERS BROKER CUSTOMHOUSE CUSTOMS
SOLUTION SOLUTIONS FLEET EXPEDITING EXPEDITORS CORPERATION OCEAN OCEANIC FREIGHT FORWARDING FORWARDERS FORWARDER
LOGISTICS LOGISTIC EXPRESS LINE LINES MARINE MARITIME EXPORT EXPORTS IMPORT IMPORTS SERVICES SERVICE GLOBAL
WORLDWIDE INTERNATIONAL TRANSPORT TRANSPORTATION MOVING MOVERS CONTAINER CONTAINERS SEA SEAS AIR SUPPLY CHAIN
AGENCY AGENCIES GROUP NETWORK DISTRIBUTION WAREHOUSE WAREHOUSING VAN VANS""".split())


def person_basis(name, given, surnames):
    """Shared screen first; then this dataset's supplement 'no_business_word': letters only, 2 to 4 words once
    suffixes like JR are dropped, and no business word (the shared list, dotted legal forms, or OTI_WORDS). An FMC
    licence applicant named without any entity or trade word is an individual applying in their own name."""
    basis = sfe.person_name_basis(name, given, surnames)
    if basis:
        return basis
    up = (name or "").upper()
    if not up or re.search(r"[0-9&@/]", up):
        return None
    toks = [t for t in re.split(r"[^\w]+", up.replace(".", "").replace("'", "")) if t]
    if not toks or not all(t.isalpha() and t.isascii() for t in toks):
        return None
    if set(toks) & (sfe.BUSINESS_WORDS | sfe.LEGAL_FORM_ABBREV | OTI_WORDS):
        return None
    toks = [t for t in toks if t not in sfe.NAME_SUFFIXES]
    return "no_business_word" if 2 <= len(toks) <= 4 else None


def is_blank_or_redacted(name):
    n = (name or "").strip().upper()
    return (not n or not re.search(r"[A-Z0-9]", n) or "REDACTED" in n or "WITHHELD" in n
            or re.fullmatch(r"[X*#\-\s.]+", n) is not None)


COUNTRIES = ["United Kingdom", "South Korea", "Korea, South", "Republic of Korea", "Korea", "Hong Kong", "China",
             "Taiwan", "Japan", "Singapore", "Canada", "Mexico", "Germany", "Netherlands", "Denmark", "Belgium",
             "France", "Italy", "Spain", "Switzerland", "India", "Pakistan", "Bangladesh", "Vietnam", "Thailand",
             "Malaysia", "Indonesia", "Philippines", "Australia", "New Zealand", "Brazil", "Chile", "Peru",
             "Colombia", "Panama", "Dominican Republic", "Ukraine", "Poland", "Turkey", "Israel",
             "United Arab Emirates", "Sri Lanka", "Guatemala", "Costa Rica", "Ecuador", "Argentina", "Sweden",
             "Norway", "Finland", "Greece", "Portugal", "Ireland", "Aruba", "Jamaica", "Puerto Rico"]
_CTRY_RX = re.compile(r"(?:^|[\s,])(%s)\s*$" % "|".join(re.escape(c) for c in COUNTRIES), re.I)


def parse_locality(line):
    """Last address line -> (city, state, zip5, country). US lines read 'City, ST 12345[-6789]' (comma, dot, spacing
    and a malformed ZIP vary; zip5 is set only when five digits are present). A line naming a known country at its end
    is foreign (country as published). Anything else gives (city, None, None, None): nothing is guessed."""
    s = (line or "").strip().rstrip(".")
    m = re.match(r"^(?P<city>.+?)[,\s]+(?P<st>[A-Za-z]{2})\.?,?\s*(?P<zip>\d{5})(?:\s*-\s*\d{4})?"
                 r"(?:\s*,?\s*(?:United States(?: of America)?|USA|U\.S\.A\.?|US))?$", s)
    if m and m.group("st").upper() in US_STATES:
        return m.group("city").strip(" ,"), m.group("st").upper(), m.group("zip"), "US"
    m = re.match(r"^(?P<city>.+?),\s*(?P<st>[A-Z]{2})(?P<rest>[a-z]*\.?\s*[-\d\s]*)$", s)
    if m and m.group("st") in US_STATES:
        z = re.search(r"\d{5}", m.group("rest"))
        return m.group("city").strip(" ,"), m.group("st"), z.group(0) if z else None, "US"
    m = re.match(r"^(?P<city>.+?),\s*(?P<stn>[A-Za-z ]+?)\s+(?P<zip>\d{5})$", s)
    if m and m.group("stn").upper() in STATE_NAMES:
        return m.group("city").strip(" ,"), STATE_NAMES[m.group("stn").upper()], m.group("zip"), "US"
    mc = _CTRY_RX.search(s)
    if mc:
        country = next(c for c in COUNTRIES if c.lower() == mc.group(1).lower())
        country = "South Korea" if country in ("Korea, South", "Republic of Korea") else country
        head = s[:mc.start()].strip(" ,")
        city = re.split(r",|\s(?=[A-Z]{0,2}\d)", head)[0].strip(" ,") if head else None
        city = re.sub(r"^[\w-]*\d[\w-]*\s+", "", city or "").strip() or None
        return city, None, None, country
    parts = [p.strip() for p in s.split(",") if p.strip()]
    return (parts[0] if len(parts) > 1 else None), None, None, None


# ----------------------------------------------------------------------------------------------- part A: OTI list

LIST_COLS = {  # normalised header -> stage field (phone, fax, bond numbers and QI name/title columns are never read)
    "organization number": "fmc_org_number", "name": "name", "street 1": "street1", "street 2": "street2",
    "city": "city", "state": "state", "zip": "zip", "nation": "country", "nvocc": "nvocc", "ff": "ff",
    "license number": "fmc_license_number", "renewal date": "renewal_date",
    "nvocc bond amount": "nvocc_bond_amount", "nvocc bond effective date": "nvocc_bond_effective_date",
    "ff bond amount": "ff_bond_amount", "ff bond effective date": "ff_bond_effective_date",
    "nvocc dba name 1": "nvocc_dba_1", "nvocc dba name 2": "nvocc_dba_2",
    "ff dba name 1": "ff_dba_1", "ff dba name 2": "ff_dba_2",
}
NS = {"m": "http://schemas.openxmlformats.org/spreadsheetml/2006/main"}


def _col_index(ref):
    letters = re.match(r"[A-Z]+", ref).group(0)
    n = 0
    for ch in letters:
        n = n * 26 + ord(ch) - 64
    return n - 1


def xlsx_rows(data):
    """Yield each row of the first worksheet as a list of strings (shared strings, inline strings and numbers)."""
    z = zipfile.ZipFile(io.BytesIO(data))
    shared = []
    if "xl/sharedStrings.xml" in z.namelist():
        for si in ET.fromstring(z.read("xl/sharedStrings.xml")).findall("m:si", NS):
            shared.append("".join(t.text or "" for t in si.iter("{%s}t" % NS["m"])))
    sheets = sorted(n for n in z.namelist() if re.match(r"xl/worksheets/sheet\d+\.xml$", n))
    with z.open(sheets[0]) as f:
        for _ev, el in ET.iterparse(f):
            if el.tag != "{%s}row" % NS["m"]:
                continue
            row = {}
            for c in el.findall("m:c", NS):
                t, v = c.get("t"), c.find("m:v", NS)
                if t == "s" and v is not None:
                    val = shared[int(v.text)]
                elif t == "inlineStr":
                    val = "".join(x.text or "" for x in c.iter("{%s}t" % NS["m"]))
                else:
                    val = v.text if v is not None else ""
                row[_col_index(c.get("r"))] = (val or "").strip()
            el.clear()
            yield [row.get(i, "") for i in range(max(row) + 1)] if row else []


def excel_date(v):
    v = (v or "").strip()
    if re.fullmatch(r"\d+(\.0+)?", v) and 20000 < float(v) < 80000:
        return (dt.date(1899, 12, 30) + dt.timedelta(days=int(float(v)))).isoformat()
    m = re.match(r"^(\d{4})-(\d{2})-(\d{2})", v)
    if m:
        return m.group(0)
    m = re.match(r"^(\d{1,2})/(\d{1,2})/(\d{4})$", v)
    return "%s-%02d-%02d" % (m.group(3), int(m.group(1)), int(m.group(2))) if m else None


def money(v):
    v = re.sub(r"[$,\s]", "", v or "")
    try:
        return round(float(v), 2) if v else None
    except ValueError:
        return None


def yes(v):
    return (v or "").strip().upper() in ("Y", "YES", "X", "TRUE", "1")


def parse_oti_list(data, given, surnames, keys):
    """Return (rows, stats, as_of) for the OTI_List.xlsx workbook. Untested on the live file (see module doc)."""
    stats = collections.Counter()
    header, as_of, rows = None, None, []
    for r in xlsx_rows(data):
        cells = [c for c in r if c]
        if header is None:
            joined = " ".join(cells)
            m = re.search(r"as of:?\s*(\d{4}-\d{2}-\d{2}|\d{1,2}/\d{1,2}/\d{4})", joined, re.I)
            if m:
                as_of = excel_date(m.group(1))
            norm = [re.sub(r"\s+", " ", c.strip().lower().replace("#", "number")) for c in r]
            if "name" in norm and "organization number" in norm:
                header = {i: LIST_COLS[h] for i, h in enumerate(norm) if h in LIST_COLS}
            continue
        if not cells:
            continue
        stats["rows_source"] += 1
        d = {f: (r[i] if i < len(r) else "") for i, f in header.items()}
        name = d.get("name") or ""
        if is_blank_or_redacted(name):
            stats["blank_name"] += 1
            continue
        legal, dbas = split_dba(name)
        basis = person_basis(legal, given, surnames)
        if basis:
            stats["individual"] += 1
            stats["individual_" + basis] += 1
        country = (d.get("country") or "").strip() or None
        us = (country or "").upper() in ("", "US", "USA", "UNITED STATES", "UNITED STATES OF AMERICA")
        st = (d.get("state") or "").strip().upper()
        zip5 = (re.match(r"\d{5}", (d.get("zip") or "").strip()) or [None])[0] if us else None
        nv, ff = yes(d.get("nvocc")), yes(d.get("ff"))
        dba = next((x for x in [d.get("nvocc_dba_1"), d.get("ff_dba_1")] + dbas if x), None)
        row = {
            "name": name, "dba": dba,
            "street": ", ".join(x for x in [d.get("street1"), d.get("street2")] if x) or None,
            "city": d.get("city") or None, "state": st if (us and st in US_STATES) else None,
            "zip5": zip5, "country": "US" if us else country,
            "naics": None, "naics_est": NAICS_EST,
            "fmc_org_number": d.get("fmc_org_number") or None,
            "fmc_license_number": d.get("fmc_license_number") or None,
            "oti_type": "NVOCC & OFF" if (nv and ff) else ("NVOCC" if nv else ("OFF" if ff else None)),
            "nvocc": nv, "off": ff,
            "licensed": bool(d.get("fmc_license_number")),
            "renewal_date": excel_date(d.get("renewal_date")),
            "nvocc_bond_amount": money(d.get("nvocc_bond_amount")),
            "nvocc_bond_effective_date": excel_date(d.get("nvocc_bond_effective_date")),
            "ff_bond_amount": money(d.get("ff_bond_amount")),
            "ff_bond_effective_date": excel_date(d.get("ff_bond_effective_date")),
            "as_of": as_of,
            "individual": 1 if basis else 0, "individual_basis": basis,
        }
        row["name_key"] = resolve.nm(legal)
        row["match"] = match_keys(keys, row["name_key"], row["zip5"], row["state"])
        rows.append(row)
    stats["rows_kept"] = len(rows)
    return rows, stats, as_of


# ----------------------------------------------------------------------------------------------- part B: notices

KIND_RULES = [  # (category, regex on the application-type text); the text itself is never stored
    ("new_license", re.compile(r"\bnew\b(?!\s+qi)|^\s*(nvo|nvocc|off)\b.*\blicen[cs]e\b", re.I)),
    ("qi_change", re.compile(r"\bqi\s+change\b", re.I)),
    ("additional_qi", re.compile(r"\b(additional|adding|add)\s+qi\b", re.I)),
    ("adding_services", re.compile(r"\badding\s+(nvo|nvocc|off)\b", re.I)),
    ("name_change", re.compile(r"\bname\s+change\b|\band\s+(a\s+)?name\b", re.I)),
    ("business_structure_change", re.compile(r"\bbusiness\s+structure\b", re.I)),
    ("license_transfer", re.compile(r"\blicen[cs]e\s+transfer\b", re.I)),
    ("trade_name_change", re.compile(r"\btrade\s+names?\b", re.I)),
]
TYPE_TAIL = re.compile(r"\(\s*((?:NVO|NVOCC|OFF)(?:\s*(?:&|and|/|,)\s*(?:NVO|NVOCC|OFF))*)\s*\)\s*$", re.I)
LABEL = re.compile(r"^(officers?|application type)\s*:", re.I)


def app_kinds(text):
    kinds = [k for k, rx in KIND_RULES if rx.search(text or "")]
    return kinds or ["other"]


def renamed_to(text):
    """The new company name quoted after 'Name Change to' or 'Transfer to', else None."""
    m = re.search(r"(?:name\s+change|transfer)\s+to\s+[“\"](.+)[”\"]", text or "", re.I)
    return m.group(1).strip(" ,") if m else None


def notice_date(title, posted):
    t = clean(title)
    m = re.match(r"^([A-Za-z]+)\s+(\d{1,2}),\s*(\d{4})", t)
    if m and m.group(1).lower() in MONTHS:
        try:
            return dt.date(int(m.group(3)), MONTHS[m.group(1).lower()], int(m.group(2))).isoformat()
        except ValueError:
            pass
    return posted


def notice_blocks(content):
    """Yield (heading_text, [paragraph lines]) for each applicant in one notice's HTML."""
    parts = re.split(r"(<h[2-4][^>]*>.*?</h[2-4]>)", content or "", flags=re.S)
    head = None
    for part in parts:
        if re.match(r"<h[2-4]", part):
            if head is not None:
                yield head, []
            head = clean(part)
            continue
        if head is None:
            continue
        lines = [clean(x) for x in re.split(r"<br\s*/?>|</p>|<p[^>]*>|</li>|<li[^>]*>", part)]
        yield head, [x for x in lines if x]
        head = None
    if head is not None:
        yield head, []


def parse_block(head, lines):
    """-> dict with name, trade names, OTI flags, address, application kinds and renamed_to; officers never read."""
    name_full = head
    if not TYPE_TAIL.search(name_full) and lines and TYPE_TAIL.search(lines[0]):
        name_full = name_full + " " + lines[0]   # heading split across the heading and the first line
        lines = lines[1:]
    m = TYPE_TAIL.search(name_full)
    tdesc = m.group(1).upper() if m else ""
    name = name_full[:m.start()].strip(" ,") if m else name_full.strip(" ,")
    adr, app_text = [], None
    in_officers = False
    for ln in lines:
        lab = LABEL.match(ln)
        if lab:
            if lab.group(1).lower().startswith("officer"):
                in_officers = True
                continue
            app_text = ln.split(":", 1)[1].strip()
            in_officers = False
            continue
        if not in_officers and app_text is None:
            adr.append(ln)
    city = st = zip5 = country = None
    street = None
    if adr:
        locality = adr[-1]
        if len(adr) >= 2 and not re.search(r"\d", locality) and "," not in locality:
            # last line is a bare country name: locality is the line before it
            city, st, zip5, _c = parse_locality(adr[-2])
            country = locality
            street = ", ".join(adr[:-2]) or None
            if _c == "US" and locality.upper() not in ("USA", "US", "UNITED STATES", "UNITED STATES OF AMERICA"):
                st, zip5 = None, None
        else:
            city, st, zip5, country = parse_locality(locality)
            street = ", ".join(adr[:-1]) or None
            if len(adr) == 1 and country != "US":
                street, city, country = locality, None, None
        if country and country.upper() in ("USA", "US", "UNITED STATES", "UNITED STATES OF AMERICA"):
            country = "US"
    legal, dbas = split_dba(name)
    return {"name": legal, "trade_names": dbas, "nvocc": "NVO" in tdesc, "off": "OFF" in tdesc,
            "street": street, "city": city, "state": st, "zip5": zip5, "country": country,
            "kinds": app_kinds(app_text) if app_text is not None else ["unstated"],
            "renamed_to": renamed_to(app_text)}


def fetch_notices(raw_dir):
    """Download every oti-update post through the WordPress JSON interface. Returns (posts, source records)."""
    posts, sources, page, total_pages = [], [], 1, None
    while total_pages is None or page <= total_pages:
        url = "%s?per_page=100&page=%d&_fields=%s" % (NOTICES_API, page, NOTICES_FIELDS)
        status, body, hdr = http_get(url)
        if status != 200:
            raise RuntimeError("notices page %d answered HTTP %s" % (page, status))
        hl = {k.lower(): v for k, v in hdr.items()}
        total_pages = int(hl.get("x-wp-totalpages") or 1)
        fn = "oti_update_page%d.json.gz" % page
        with gzip.open(os.path.join(raw_dir, fn), "wb") as f:
            f.write(body)
        batch = json.loads(body.decode("utf-8"))
        posts.extend(batch)
        sources.append({"url": url, "file": fn, "retrieved": dt.date.today().isoformat(), "bytes": len(body),
                        "sha256": sha256(body), "source_as_of": None, "posts": len(batch),
                        "x_wp_total": int(hl.get("x-wp-total") or 0)})
        log("notices page %d/%d: %d posts, %d bytes" % (page, total_pages, len(batch), len(body)))
        page += 1
    return posts, sources


# ----------------------------------------------------------------------------------------------- matching

def load_keys():
    with gzip.open(ENTITY_KEYS, "rt") as f:
        d = json.load(f)
    return {"built": d.get("built"), "name_zip5": set(d.get("name_zip5") or []),
            "name_state": set(d.get("name_state") or [])}


def match_keys(keys, nk, zip5, st):
    if not nk:
        return None
    if zip5 and (nk + "|" + zip5) in keys["name_zip5"]:
        return "name_zip5"
    if st and (nk + "|" + st) in keys["name_state"]:
        return "name_state"
    return None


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
    log("person screen: %d given names, %d surnames" % (len(given), len(surnames)))
    keys = load_keys()
    log("entity keys built %s: %d name_zip5, %d name_state" % (keys["built"], len(keys["name_zip5"]),
                                                               len(keys["name_state"])))
    gaps = []
    sources = []
    tables = {}

    # ---- part A: the OTI list workbook
    status, body, hdr = http_get(OTI_LIST_URL)
    hl = {k.lower(): v for k, v in hdr.items()}
    list_result = {"url": OTI_LIST_URL, "checked": today, "http_status": status,
                   "server": hl.get("server")}
    list_rows, list_stats, list_as_of = [], collections.Counter(), None
    if status == 200 and body[:2] == b"PK":
        fn = "OTI_List.xlsx"
        with open(os.path.join(a.raw_dir, fn), "wb") as f:
            f.write(body)
        list_rows, list_stats, list_as_of = parse_oti_list(body, given, surnames, keys)
        sources.append({"url": OTI_LIST_URL, "file": fn, "retrieved": today, "bytes": len(body),
                        "sha256": sha256(body), "source_as_of": list_as_of})
        write_jsonl(os.path.join(a.stage_dir, "otis.jsonl.gz"), list_rows)
        log("OTI list: %d rows kept of %d" % (len(list_rows), list_stats["rows_source"]))
    else:
        log("OTI list not available to this client: HTTP %s (%s)" % (status, hl.get("server")))
        gaps.append("The licensed and registered OTI list (%s, about 2 MB, the table the lead asked for, with FMC "
                    "organisation and licence numbers, NVOCC/OFF flags, licensed vs registered, renewal and bond "
                    "fields) answered HTTP %s to the client name '%s' on %s (server: %s). The same host blocks the "
                    "landing page %s, the NVOCC.aspx and FF.aspx list pages and the tariff-location reports, and "
                    "every OTI distribution in the FMC's data.json (%s) points at that host. The research note "
                    "says a browser-style User-Agent receives the file; this layer sends only its own client name, "
                    "so part A was skipped. Table 'otis' was not built. To add it, the FMC would have to allow "
                    "the client name (or publish the file on www.fmc.gov or data.gov); the parser in the script is "
                    "ready but has been tested only on a synthetic workbook."
                    % (OTI_LIST_URL, status, UA, today, hl.get("server") or "unknown", OTI_LANDING, FMC_DATA_JSON))

    # ---- part B: licence-applicant notices
    posts, nsources = fetch_notices(a.raw_dir)
    latest_post = max((p.get("date") or "")[:10] for p in posts) if posts else None
    oldest_post = min((p.get("date") or "")[:10] for p in posts) if posts else None
    for s in nsources:
        s["source_as_of"] = latest_post
    sources.extend(nsources)

    stats = collections.Counter()
    person_reasons = collections.Counter()
    blocks = []
    for p in posts:
        posted = (p.get("date") or "")[:10]
        nd = notice_date((p.get("title") or {}).get("rendered"), posted)
        for head, lines in notice_blocks((p.get("content") or {}).get("rendered")):
            stats["blocks"] += 1
            b = parse_block(head, lines)
            if is_blank_or_redacted(b["name"]):
                stats["blank_name"] += 1
                continue
            if b["renamed_to"] and is_blank_or_redacted(b["renamed_to"]):
                b["renamed_to"] = None
                stats["renamed_to_blank"] += 1
            b["notice_date"] = nd
            b["posted"] = posted
            b["notice_url"] = p.get("link")
            b["name_key"] = resolve.nm(b["name"])
            blocks.append(b)
    log("notices: %d posts, %d applicant blocks, %d kept, %d blank"
        % (len(posts), stats["blocks"], len(blocks), stats["blank_name"]))

    groups = collections.OrderedDict()
    for b in sorted(blocks, key=lambda x: (x["notice_date"], x["posted"])):
        k = (b["name_key"], b["zip5"] or (b["country"] or "").upper())
        groups.setdefault(k, []).append(b)

    rows = []
    for (_nk, _loc), bs in groups.items():
        last = bs[-1]
        nv = any(b["nvocc"] for b in bs)
        off = any(b["off"] for b in bs)
        kinds = sorted({k for b in bs for k in b["kinds"]})
        newdates = [b["notice_date"] for b in bs if "new_license" in b["kinds"]]
        trade = []
        for b in reversed(bs):
            for t in b["trade_names"]:
                if t not in trade:
                    trade.append(t)
        ren = next((b["renamed_to"] for b in reversed(bs) if b["renamed_to"]), None)
        basis = person_basis(last["name"], given, surnames)
        if basis:
            person_reasons[basis] += 1
        row = {
            "name": last["name"], "dba": trade[0] if trade else None, "trade_names": trade,
            "street": last["street"], "city": last["city"], "state": last["state"], "zip5": last["zip5"],
            "country": last["country"],
            "naics": None, "naics_est": NAICS_EST,
            "oti_type": "NVOCC & OFF" if (nv and off) else ("NVOCC" if nv else ("OFF" if off else None)),
            "nvocc": nv, "off": off,
            "application_kinds": kinds,
            "latest_application_kinds": last["kinds"],
            "new_license_notice_date": min(newdates) if newdates else None,
            "first_notice_date": bs[0]["notice_date"], "last_notice_date": last["notice_date"],
            "n_notices": len(bs), "renamed_to": ren,
            "notice_url": last["notice_url"],
            "as_of": last["notice_date"], "year": int(last["notice_date"][:4]),
            "name_key": last["name_key"],
            "individual": 1 if basis else 0, "individual_basis": basis,
        }
        row["match"] = match_keys(keys, row["name_key"], row["zip5"], row["state"])
        row["match_on"] = "name" if row["match"] else None
        if not row["match"]:
            for t in trade:
                mk = match_keys(keys, resolve.nm(t), row["zip5"], row["state"])
                if mk:
                    row["match"], row["match_on"] = mk, "dba"
                    break
        rows.append(row)
    rows.sort(key=lambda r: (r["state"] or "~", r["name_key"] or "", r["zip5"] or ""))
    write_jsonl(os.path.join(a.stage_dir, "oti_applicants.jsonl.gz"), rows)
    match_counts = collections.Counter(r["match"] or "none" for r in rows)
    match_on = collections.Counter(r["match_on"] for r in rows if r["match"])
    n_ind = sum(r["individual"] for r in rows)
    log("oti_applicants: %d companies (%d individual); matches %s" % (len(rows), n_ind, dict(match_counts)))

    # ---- web file: US applicants, the WEB_MAX with the most recent notice, listed by state then name
    us = [r for r in rows if r["country"] == "US" and r["state"]]
    pick = sorted(us, key=lambda r: (r["last_notice_date"], r["name"]), reverse=True)[:WEB_MAX]
    pick.sort(key=lambda r: (r["state"], (r["name"] or "").upper()))
    kind_label = {"new_license": "New licence", "qi_change": "QI change", "additional_qi": "Added QI",
                  "adding_services": "Added services", "name_change": "Name change",
                  "business_structure_change": "Structure change", "license_transfer": "Licence transfer",
                  "trade_name_change": "Trade name change", "other": "Other", "unstated": "Not stated"}
    web = {
        "dataset": DATASET,
        "title": "FMC ocean transportation intermediary licence applicants (NVOCCs and ocean freight forwarders)",
        "source_url": NOTICES_PAGE,
        "retrieved": today,
        "source_as_of": latest_post,
        "note": ("US-based companies named in the FMC's weekly OTI licence-applicant notices, %s to %s. Rule: of %d "
                 "US applicants, the %d with the most recent notice, listed by state then name. Type is the OTI "
                 "service applied for (NVOCC = non-vessel-operating common carrier, OFF = ocean freight forwarder). "
                 "A notice is an application, not proof the licence was issued. The FMC's licensed-OTI list itself "
                 "could not be fetched (the host refuses this layer's client), so companies licensed before mid-2021 "
                 "with no later filing are missing. Individual applicants are listed as published and flagged "
                 "individual = 1 (%d rows here); filter individual = 0 for organisations only."
                 % (oldest_post, latest_post, len(us), len(pick), sum(r["individual"] for r in pick))),
        "cols": ["name", "dba", "city", "state", "type", "first_notice", "latest_notice", "latest_application",
                 "individual"],
        "rows": [[r["name"], r["dba"], r["city"], r["state"], r["oti_type"], r["first_notice_date"],
                  r["last_notice_date"], "; ".join(kind_label.get(k, k) for k in r["latest_application_kinds"]),
                  r["individual"]]
                 for r in pick],
    }
    with open(WEB_PATH, "w", encoding="utf-8") as f:
        json.dump(web, f, ensure_ascii=False, separators=(",", ":"))
    log("web: %d rows, %d bytes" % (len(pick), os.path.getsize(WEB_PATH)))

    # ---- provenance
    tables["oti_applicants"] = {
        "rows_source": stats["blocks"], "rows_kept": len(rows),
        "level": "company (one row per company: applicant blocks grouped on name_key + zip5, or + country text "
                 "when there is no US ZIP)",
        "notice_blocks_kept": len(blocks),
        "fields": {
            "name": "legal name as published in the notice heading, before any d/b/a (latest notice)",
            "dba": "first d/b/a trade name in the latest notice that lists one, else null",
            "trade_names": "all d/b/a trade names across the company's notices, latest first",
            "street": "street lines of the business address as published (all address lines except the last)",
            "city": "city from the last address line",
            "state": "2-letter US state from the last address line; null outside the US",
            "zip5": "5-digit ZIP from the last address line; null when absent or outside the US",
            "country": "'US' for US addresses; otherwise the last comma-separated part of the address as published "
                       "(digits removed), e.g. 'Canada'",
            "naics": "null: the FMC publishes no NAICS code",
            "naics_est": "'488510' (freight transportation arrangement) assigned to every row because every OTI "
                         "arranges ocean freight; an assignment, not a published code",
            "oti_type": "'NVOCC', 'OFF' or 'NVOCC & OFF': the OTI services applied for across the company's notices "
                        "(from the '(NVO)', '(OFF)' or '(NVO & OFF)' tag after the name)",
            "nvocc": "true when any notice tags the company NVO (non-vessel-operating common carrier)",
            "off": "true when any notice tags the company OFF (ocean freight forwarder)",
            "application_kinds": "sorted set of application categories across the company's notices: new_license, "
                                 "qi_change, additional_qi, adding_services, name_change, business_structure_change, "
                                 "license_transfer, trade_name_change, other, unstated. Derived from the notice's "
                                 "'Application Type' line by keyword; the line itself is not stored (it can quote "
                                 "a person's name)",
            "latest_application_kinds": "the categories of the latest notice",
            "new_license_notice_date": "ISO date of the earliest notice whose application is for a new licence, "
                                       "else null (a proxy for when the company entered the OTI business)",
            "first_notice_date": "ISO date of the company's earliest notice (the date in the notice title)",
            "last_notice_date": "ISO date of the company's latest notice",
            "n_notices": "number of notices naming the company",
            "renamed_to": "the new company name quoted in a 'Name Change to' or 'License Transfer to' application, "
                          "as published; else null",
            "notice_url": "public URL of the latest notice",
            "as_of": "ISO date of the latest notice (= last_notice_date)",
            "year": "year of the latest notice",
            "name_key": "resolve.nm(name)",
            "match": "first entity key the row matches: name_zip5 (name_key|zip5) then name_state (name_key|state) in "
                     "entity_keys.json.gz, tried on the legal name and then each trade name; null if none",
            "match_on": "'name' or 'dba': which name produced the match",
            "individual": "1 when the legal name reads as a person's name (person_rule), else 0; derived, not in "
                          "the source",
            "individual_basis": "why individual is 1: the shared screen's reason (initial, given_name, given_first, "
                                "...) or 'no_business_word'; null when 0",
        },
        "individual_rows": n_ind,
    }
    if list_rows:
        tables["otis"] = {"rows_source": list_stats["rows_source"], "rows_kept": len(list_rows),
                          "individual_rows": list_stats["individual"],
                          "fields": {k: "see parse_oti_list() in the script" for k in list_rows[0]}}
    prov = {
        "dataset": DATASET,
        "title": "Federal Maritime Commission ocean transportation intermediaries (NVOCCs and ocean freight "
                 "forwarders): licence-applicant notices",
        "publisher": "Federal Maritime Commission",
        "sources": sources,
        "source_as_of_note": "source_as_of of the notice pages is the publication date of the newest notice (%s); "
                             "the notices run from %s." % (latest_post, oldest_post),
        "licence": "U.S. Government work: works of the U.S. Government are not subject to copyright (17 U.S.C. 105). "
                   "www.fmc.gov robots.txt ('User-agent: * / Disallow:' with nothing disallowed) allows the pages "
                   "and the public JSON interface; no key, login or registration was used.",
        "refresh": "Weekly: the FMC posts an applicant notice most weeks (page: %s). The OTI list workbook is "
                   "dated daily by the FMC but could not be fetched." % NOTICES_PAGE,
        "filters": ("Part A (OTI_List.xlsx): not fetched, see gaps. Part B: every applicant block of every "
                    "oti-update notice (%d notices, %d blocks) is read; no sector filter because every OTI is a "
                    "logistics company (NAICS 488510). Not staged: %d blocks with a blank name. Individual applicants "
                    "are kept and flagged (person_rule). Officer lines are not parsed into the stage table. Kept "
                    "blocks are grouped to one row per company on name_key + zip5 (or + country text)."
                    % (len(posts), stats["blocks"], stats["blank_name"])),
        "tables": tables,
        "keys": ["name", "name_key", "dba", "street", "city", "state", "zip5", "country"],
        "match_counts": {"oti_applicants": dict(match_counts), "match_on": dict(match_on),
                         "entity_keys_built": keys["built"]},
        "part_a_check": list_result,
        "person_rule": ("Rows are kept and flagged, never dropped or blanked for being a person: every row carries "
                        "individual (0/1) and individual_basis. individual = 1 when the legal name (before any d/b/a) "
                        "reads as an individual's name under the shared screen sam_fpds_entities.person_name_basis "
                        "(letters only, 2-4 words, no business word, and a middle initial or a common given "
                        "name/surname counted from the FAA registry's individual registrants), or under this "
                        "dataset's supplement 'no_business_word' (letters only, 2-4 words and no business word from "
                        "the shared list, dotted legal forms or fmc_oti.OTI_WORDS: an applicant named without any "
                        "entity or trade word is an individual applying in their own name; %d rows flagged only by "
                        "this supplement). Name, trade names, street and renamed_to stay as published. Filter "
                        "individual = 0 to narrow a list to organisations. Officer and qualifying-individual names "
                        "are not applicant fields and are not parsed into the stage table."
                        % person_reasons.get("no_business_word", 0)),
        "person_rows_dropped": 0,
        "individual_rows": {"oti_applicants": n_ind},
        "individual_reasons": dict(person_reasons),
        "rows_dropped": {"blank_name": stats["blank_name"]},
        "gaps": gaps + [
            "Includes sole proprietors and individual registrants as published: applicants whose legal name reads "
            "as a person's name are staged with their name, trade names, street, city, state and ZIP as the FMC "
            "published them, flagged individual = 1 (%d of %d rows; %d web rows). Filter individual = 0 for "
            "organisations only." % (n_ind, len(rows), sum(r["individual"] for r in pick)),
            "Part B is not the licensed population: a notice records an application (new licence, QI change, "
            "added services, name change, transfer). It does not say whether the licence was granted, and OTIs "
            "licensed before the first notice (%s) that filed nothing since are absent. Registered foreign NVOCCs "
            "do not appear in these notices." % oldest_post,
            "No FMC organisation number or licence number is published in the notices, so rows join only by "
            "name + ZIP or name + state.",
            "No phone, bond amount, surety or renewal date in the notices (those are in the OTI list workbook).",
            "Addresses are parsed from free text: %d of %d rows have no zip5 (%d outside the US, %d US lines without "
            "a readable ZIP, %d with no recognisable locality), and a foreign city whose region looks like a US "
            "state code (one Panama City address ends ', PA') is read as US."
            % (sum(1 for r in rows if not r["zip5"]), len(rows),
               sum(1 for r in rows if r["country"] and r["country"] != "US"),
               sum(1 for r in rows if r["country"] == "US" and not r["zip5"]),
               sum(1 for r in rows if not r["country"])),
            "Grouping is by name_key + zip5: a company that moved ZIP between notices appears twice; a renamed "
            "company appears under both names (renamed_to links the old row to the new name when quoted).",
            "The FMC's monthly licence revocation and surrender lists and the non-compliant NVOCC list were not "
            "used; this layer lists current licensees only.",
        ],
        "script": "data/public/fetch/%s.py" % DATASET,
    }
    with open(PROV_PATH, "w", encoding="utf-8") as f:
        json.dump(prov, f, ensure_ascii=False, indent=1)
        f.write("\n")

    if not a.keep_raw:
        shutil.rmtree(a.raw_dir, ignore_errors=True)
        log("raw folder deleted")
    print(json.dumps({"oti_applicants": len(rows), "blocks": stats["blocks"], "individual": n_ind,
                      "blank": stats["blank_name"], "match": dict(match_counts), "match_on": dict(match_on),
                      "web_rows": len(pick), "list_status": status, "us_rows": len(us)}))


if __name__ == "__main__":
    main()
