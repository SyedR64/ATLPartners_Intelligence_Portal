#!/usr/bin/env python3
"""eia_company_level_imports: EIA company-level petroleum imports (Form EIA-814), last 12 published months.

Source (U.S. Energy Information Administration, no key, no login, User-Agent "ATL-public-data/1.0", <= 1 request/s)
    One XLSX per month: https://www.eia.gov/petroleum/imports/companylevel/archive/YYYY/YYYY_MM/data/import.xlsx
    Landing page: https://www.eia.gov/petroleum/imports/companylevel/
    The newest month is found by probing the archive path downward from the current calendar month (a month not yet
    published answers 404); then the 12 months ending with it are fetched. The host sometimes answers 503 to the first
    request; the script waits 5 s and retries.
    Columns (one row per importer x product x port of entry x origin country x receiving site): RPT_PERIOD (Excel date
    serial of the month end), R_S_NAME (importer of record), LINE_NUM, PROD_CODE, PROD_NAME, PORT_CODE, PORT_CITY,
    PORT_STATE, PORT_PADD, GCTRY_CODE, CNTRY_NAME, QUANTITY (thousand barrels), SULFUR, APIGRAVITY, PCOMP_RNAM
    (receiving company, mostly crude oil going to refineries), PCOMP_SITEID, PCOMP_SNAM (receiving site), PCOMP_STAT,
    STATE_NAME, PCOMP_PADD. Strings are shared strings; the workbook is read with zipfile + xml.etree.

Filters
    * Every row of every month is staged (all products). Importer and receiving-company names that read as a person's
      name are kept as published and flagged: individual / individual_basis (importer) and receiver_individual /
      receiver_individual_basis on each row; individual / individual_basis on each company row.
    * LINE_NUM, PCOMP_SITEID and GCTRY_CODE are not staged (internal numbers).
    * jet_fuel = PROD_NAME contains 'Jet Fuel' (EIA lists 'Jet Fuel, Kerosene-Type' and '... (Bonded)').

Outputs
    stage  <cache>/stage/eia_company_level_imports/imports.jsonl.gz    one row per published row
    stage  <cache>/stage/eia_company_level_imports/companies.jsonl.gz  one row per distinct company name (importer
                                                                        and/or receiver), 12-month totals and match
    web    data/public/web/eia_company_level_imports.json   jet-fuel importers and receivers ranked by jet-fuel barrels
    prov   data/public/provenance/eia_company_level_imports.json
    Raw workbooks go to <cache>/raw/eia_company_level_imports/ and are deleted after staging unless --keep-raw.

Usage
    python3 data/public/fetch/eia_company_level_imports.py [--raw-dir DIR] [--stage-dir DIR] [--keep-raw]
"""
import argparse
import collections
import datetime as dt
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
import xml.etree.ElementTree as ET
import zipfile

DATASET = "eia_company_level_imports"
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

LANDING = "https://www.eia.gov/petroleum/imports/companylevel/"
MONTH_URL = "https://www.eia.gov/petroleum/imports/companylevel/archive/{y}/{y}_{m:02d}/data/import.xlsx"
MONTHS_WANTED = 12
PROBE_MAX = 8
WEB_MAX = 500
MIN_GAP_S = 1.0

sys.path.insert(0, FETCH_DIR)
import resolve  # noqa: E402  (imports build_db; standard library only)
import sam_fpds_entities as sfe  # noqa: E402

_last = [0.0]


def log(msg):
    print("[%s] %s" % (DATASET, msg), file=sys.stderr, flush=True)


def http_get(url, tries=5, timeout=120):
    """GET with the plain client name, <= 1 request per second. Returns (status, bytes). 404 is returned at once
    (month not published); 503 and network errors are retried after 5 s, 10 s, ..."""
    for i in range(tries):
        wait = MIN_GAP_S - (time.time() - _last[0])
        if wait > 0:
            time.sleep(wait)
        _last[0] = time.time()
        try:
            req = urllib.request.Request(url, headers={"User-Agent": UA})
            with urllib.request.urlopen(req, timeout=timeout) as r:
                return r.status, r.read()
        except urllib.error.HTTPError as e:
            if e.code in (403, 404, 410):
                return e.code, b""
            log("HTTP %s (%d/%d) %s" % (e.code, i + 1, tries, url))
        except Exception as e:  # noqa: BLE001
            log("GET failed (%d/%d) %s: %s" % (i + 1, tries, url, e))
        if i == tries - 1:
            raise RuntimeError("giving up on " + url)
        time.sleep(5 * (i + 1))


def sha256(b):
    return hashlib.sha256(b).hexdigest()


# ----------------------------------------------------------------------------------------------- XLSX reader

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


def excel_month(v):
    """Excel date serial (month end) -> 'YYYY-MM'; None when not a serial."""
    v = (v or "").strip()
    if re.fullmatch(r"\d+(\.0+)?", v) and 20000 < float(v) < 80000:
        d = dt.date(1899, 12, 30) + dt.timedelta(days=int(float(v)))
        return "%04d-%02d" % (d.year, d.month)
    m = re.match(r"(\d{4})-(\d{2})", v)
    return "%s-%s" % (m.group(1), m.group(2)) if m else None


def num(v):
    v = (v or "").replace(",", "").strip()
    try:
        f = float(v)
    except ValueError:
        return None
    return int(f) if f == int(f) else f


# ----------------------------------------------------------------------------------------------- person screen

def person_basis(name, given, surnames):
    """Shared screen sam_fpds_entities.person_name_basis first (as fmc_oti does); then this layer's narrow supplement
    for two-word names with no business word: 'surname_comma_given' ('SURNAME, GIVEN' where either word is a common
    given name) and 'two_name_words' (both words are common given names or surnames)."""
    basis = sfe.person_name_basis(name, given, surnames)
    if basis:
        return basis
    up = (name or "").upper()
    if not up or re.search(r"[0-9&@/]", up):
        return None
    toks = [t for t in re.split(r"[^\w]+", up.replace(".", "").replace("'", "")) if t]
    if not toks or not all(t.isalpha() and t.isascii() for t in toks):
        return None
    if set(toks) & (sfe.BUSINESS_WORDS | sfe.LEGAL_FORM_ABBREV):
        return None
    toks = [t for t in toks if t not in sfe.NAME_SUFFIXES]
    if len(toks) != 2:
        return None
    if "," in name and (toks[0] in given or toks[1] in given):
        return "surname_comma_given"
    if all(t in given or t in surnames for t in toks):
        return "two_name_words"
    return None


def _name_tokens(name):
    return tuple(t for t in re.split(r"[^\w]+", (name or "").upper().replace(".", "").replace("'", "")) if t)


def business_prefixes(names):
    """Leading word sequences (2+ words) of every published company name that carries a business word or legal form.
    A screened name equal to one of them (e.g. 'KINDER MORGAN' beside 'KINDER MORGAN ENERGY PRTNR LP') is the short
    form of a business, not a person's name."""
    out = set()
    words = sfe.BUSINESS_WORDS | sfe.LEGAL_FORM_ABBREV
    for n in names:
        toks = _name_tokens(n)
        if set(toks) & words:
            for k in range(2, len(toks)):
                out.add(toks[:k])
    return out


# ----------------------------------------------------------------------------------------------- matching

def load_keys():
    with gzip.open(ENTITY_KEYS, "rt") as f:
        d = json.load(f)
    keys = {"built": d.get("built"), "name_zip5": set(d.get("name_zip5") or []),
            "name_state": set(d.get("name_state") or [])}
    by_name = collections.defaultdict(list)
    for k in keys["name_state"]:
        by_name[k.rsplit("|", 1)[0]].append(k)
    keys["by_name"] = by_name
    return keys


def name_specific(nk):
    """A name-only match needs a specific name: two or more words, or one word of 5+ letters that is not a generic
    business word (so 'GLOBAL CO LLC' -> 'GLOBAL' is never matched on its name alone)."""
    toks = (nk or "").split()
    return len(toks) >= 2 or (len(toks) == 1 and len(toks[0]) >= 5 and toks[0] not in sfe.BUSINESS_WORDS)


PLACEHOLDER_RX = re.compile(r"^UNKNOWN\b", re.I)


def match_company(keys, nk, states, allow_name_only):
    """(basis, key): name_state (name_key|state, tried for each state the company is published with), then, only when
    allowed (importers: no address), name_unique (the name_key appears in exactly one name_state entity key)."""
    if not nk:
        return None, None
    for st in states:
        k = nk + "|" + st
        if st and k in keys["name_state"]:
            return "name_state", k
    if allow_name_only and name_specific(nk):
        hits = keys["by_name"].get(nk) or []
        if len(hits) == 1:
            return "name_unique", hits[0]
    return None, None


# ----------------------------------------------------------------------------------------------- main

def write_jsonl(path, rows):
    with gzip.open(path, "wt", encoding="utf-8") as g:
        for r in rows:
            g.write(json.dumps(r, ensure_ascii=False, separators=(",", ":")) + "\n")


def month_back(y, m, k=1):
    i = y * 12 + (m - 1) - k
    return i // 12, i % 12 + 1


def port_state_code(port_city, port_state_name):
    m = re.search(r",\s*([A-Z]{2})\s*$", port_city or "")
    if m and m.group(1) in resolve.US_STATES:
        return m.group(1)
    return STATE_BY_NAME.get((port_state_name or "").strip().upper())


STATE_BY_NAME = {
    "ALABAMA": "AL", "ALASKA": "AK", "ARIZONA": "AZ", "ARKANSAS": "AR", "CALIFORNIA": "CA", "COLORADO": "CO",
    "CONNECTICUT": "CT", "DELAWARE": "DE", "DISTRICT OF COLUMBIA": "DC", "FLORIDA": "FL", "GEORGIA": "GA",
    "HAWAII": "HI", "IDAHO": "ID", "ILLINOIS": "IL", "INDIANA": "IN", "IOWA": "IA", "KANSAS": "KS", "KENTUCKY": "KY",
    "LOUISIANA": "LA", "MAINE": "ME", "MARYLAND": "MD", "MASSACHUSETTS": "MA", "MICHIGAN": "MI", "MINNESOTA": "MN",
    "MISSISSIPPI": "MS", "MISSOURI": "MO", "MONTANA": "MT", "NEBRASKA": "NE", "NEVADA": "NV", "NEW HAMPSHIRE": "NH",
    "NEW JERSEY": "NJ", "NEW MEXICO": "NM", "NEW YORK": "NY", "NORTH CAROLINA": "NC", "NORTH DAKOTA": "ND",
    "OHIO": "OH", "OKLAHOMA": "OK", "OREGON": "OR", "PENNSYLVANIA": "PA", "RHODE ISLAND": "RI",
    "SOUTH CAROLINA": "SC", "SOUTH DAKOTA": "SD", "TENNESSEE": "TN", "TEXAS": "TX", "UTAH": "UT", "VERMONT": "VT",
    "VIRGINIA": "VA", "WASHINGTON": "WA", "WEST VIRGINIA": "WV", "WISCONSIN": "WI", "WYOMING": "WY",
    "PUERTO RICO": "PR", "VIRGIN ISLANDS": "VI", "GUAM": "GU"}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--raw-dir", default=DEFAULT_RAW)
    ap.add_argument("--stage-dir", default=DEFAULT_STAGE)
    ap.add_argument("--keep-raw", action="store_true")
    a = ap.parse_args()
    os.makedirs(a.raw_dir, exist_ok=True)
    os.makedirs(a.stage_dir, exist_ok=True)
    today = dt.date.today()

    given, surnames = sfe.load_given_names(FAA_AIRCRAFT)
    log("person screen: %d given names, %d surnames" % (len(given), len(surnames)))
    keys = load_keys()
    log("entity keys built %s: %d name_state, %d distinct names" % (keys["built"], len(keys["name_state"]),
                                                                    len(keys["by_name"])))

    # ---- find the newest published month
    y, m = today.year, today.month
    newest, probes = None, []
    for _ in range(PROBE_MAX):
        url = MONTH_URL.format(y=y, m=m)
        status, body = http_get(url)
        probes.append({"month": "%04d-%02d" % (y, m), "http_status": status})
        if status == 200 and body[:2] == b"PK":
            newest = (y, m, body)
            break
        y, m = month_back(y, m)
    if not newest:
        raise SystemExit("no published month found in the last %d months" % PROBE_MAX)
    log("newest month %04d-%02d" % (newest[0], newest[1]))

    # ---- fetch the 12 months ending with it
    wanted = [month_back(newest[0], newest[1], k) for k in range(MONTHS_WANTED)]
    sources, gaps, files = [], [], []
    for (yy, mm) in wanted:
        url = MONTH_URL.format(y=yy, m=mm)
        if (yy, mm) == newest[:2]:
            status, body = 200, newest[2]
        else:
            status, body = http_get(url)
        label = "%04d-%02d" % (yy, mm)
        if status != 200 or body[:2] != b"PK":
            gaps.append("Month %s could not be fetched (HTTP %s at %s)." % (label, status, url))
            log("month %s: HTTP %s" % (label, status))
            continue
        fn = "import_%04d_%02d.xlsx" % (yy, mm)
        with open(os.path.join(a.raw_dir, fn), "wb") as f:
            f.write(body)
        files.append((label, url, fn, body))
        log("month %s: %d bytes" % (label, len(body)))

    # ---- parse
    stats = collections.Counter()
    person_reasons = collections.Counter()
    rows = []
    hdr_seen = None
    period_mismatch = collections.Counter()
    all_names = set()
    for label, url, fn, body in files:
        it = xlsx_rows(body)
        hdr = [h.strip().upper() for h in next(it)]
        cols = [hdr.index(h) for h in ("R_S_NAME", "PCOMP_RNAM") if h in hdr]
        for raw in it:
            all_names.update(raw[i].strip() for i in cols if i < len(raw) and raw[i].strip())
    biz_prefix = business_prefixes(all_names)
    screen_cache = {}

    def screen(name):
        if name not in screen_cache:
            b = person_basis(name, given, surnames)
            if b and _name_tokens(name) in biz_prefix:
                stats["names_kept_as_business_short_form"] += 1
                b = None
            screen_cache[name] = b
        return screen_cache[name]

    for label, url, fn, body in sorted(files):
        it = xlsx_rows(body)
        hdr = [h.strip().upper() for h in next(it)]
        hdr_seen = hdr_seen or hdr
        ix = {h: i for i, h in enumerate(hdr)}
        need = ["RPT_PERIOD", "R_S_NAME", "PROD_NAME", "PORT_CITY", "CNTRY_NAME", "QUANTITY"]
        missing = [h for h in need if h not in ix]
        if missing:
            raise SystemExit("%s: missing columns %s" % (fn, missing))
        n_file = 0
        for raw in it:
            if not raw or not any(raw):
                continue

            def g(h):
                i = ix.get(h)
                return (raw[i] if i is not None and i < len(raw) else "").strip()
            importer = g("R_S_NAME")
            if not importer:
                continue
            if PLACEHOLDER_RX.match(g("PCOMP_RNAM")):
                stats["receiver_placeholder"] += 1
            n_file += 1
            stats["rows_source"] += 1
            period = excel_month(g("RPT_PERIOD")) or label
            if period != label:
                period_mismatch[label] += 1
            basis = screen(importer)
            if basis:
                stats["importer_individual_rows"] += 1
                person_reasons[basis] += 1
            receiver, site = g("PCOMP_RNAM") or None, g("PCOMP_SNAM") or None
            rbasis = screen(receiver) if receiver else None
            if rbasis:
                stats["receiver_individual_rows"] += 1
                person_reasons[rbasis] += 1
            prod = g("PROD_NAME")
            port_city = g("PORT_CITY")
            rows.append({
                "period": period,
                "importer": importer,
                "importer_name_key": resolve.nm(importer),
                "product_code": g("PROD_CODE") or None,
                "product": prod,
                "jet_fuel": "jet fuel" in prod.lower(),
                "port_code": g("PORT_CODE") or None,
                "port": port_city or None,
                "port_state": port_state_code(port_city, g("PORT_STATE")),
                "port_padd": num(g("PORT_PADD")),
                "origin_country": g("CNTRY_NAME") or None,
                "quantity_kbbl": num(g("QUANTITY")),
                "sulfur_pct": num(g("SULFUR")),
                "api_gravity": num(g("APIGRAVITY")),
                "receiver": receiver,
                "receiver_name_key": (resolve.nm(receiver) if receiver and not PLACEHOLDER_RX.match(receiver)
                                      else None),
                "receiver_site": site,
                "receiver_state": (g("PCOMP_STAT") or None) if receiver or site else None,
                "receiver_padd": num(g("PCOMP_PADD")) if (receiver or site) else None,
                "individual": 1 if basis else 0,
                "individual_basis": basis,
                "receiver_individual": 1 if rbasis else 0,
                "receiver_individual_basis": rbasis,
            })
        stats["rows_" + label] = n_file
    rows.sort(key=lambda r: (r["period"], r["importer_name_key"] or "", r["product"], r["port"] or ""))
    periods = sorted({r["period"] for r in rows})
    newest_label = "%04d-%02d" % (newest[0], newest[1])
    log("imports: %d rows kept of %d (%d with an individual importer, %d with an individual receiver)"
        % (len(rows), stats["rows_source"], stats["importer_individual_rows"], stats["receiver_individual_rows"]))

    # ---- companies: one row per distinct normalised name; each published row counts once per company
    comp = {}

    def cget(nk, name):
        c = comp.get(nk)
        if c is None:
            c = comp[nk] = {"names": collections.Counter(), "roles": set(), "jet": 0, "all": 0, "imp_jet": 0,
                            "imp_all": 0, "rcv_jet": 0, "rcv_all": 0, "ports": collections.Counter(),
                            "jet_ports": collections.Counter(), "products": collections.Counter(),
                            "origins": collections.Counter(), "jet_origins": collections.Counter(),
                            "sites": collections.Counter(), "rcv_states": collections.Counter(),
                            "periods": set(), "jet_periods": set(), "rows": 0}
        c["names"][name] += 1
        return c

    for r in rows:
        q = r["quantity_kbbl"] or 0
        touched = {}
        if r["importer_name_key"]:
            c = cget(r["importer_name_key"], r["importer"])
            c["roles"].add("importer")
            c["imp_all"] += q
            if r["jet_fuel"]:
                c["imp_jet"] += q
            touched[r["importer_name_key"]] = c
        if r["receiver_name_key"]:
            c = cget(r["receiver_name_key"], r["receiver"])
            c["roles"].add("receiver")
            c["rcv_all"] += q
            if r["jet_fuel"]:
                c["rcv_jet"] += q
            if r["receiver_site"]:
                c["sites"][r["receiver_site"]] += q
            if r["receiver_state"]:
                c["rcv_states"][r["receiver_state"]] += q
            touched[r["receiver_name_key"]] = c
        for c in touched.values():
            c["rows"] += 1
            c["all"] += q
            c["periods"].add(r["period"])
            if r["port"]:
                c["ports"][r["port"]] += q
            c["products"][r["product"]] += q
            if r["origin_country"]:
                c["origins"][r["origin_country"]] += q
            if r["jet_fuel"]:
                c["jet"] += q
                c["jet_periods"].add(r["period"])
                if r["port"]:
                    c["jet_ports"][r["port"]] += q
                if r["origin_country"]:
                    c["jet_origins"][r["origin_country"]] += q

    def top(counter, n=None):
        return [k for k, _ in sorted(counter.items(), key=lambda kv: (-kv[1], kv[0]))][:n]

    companies = []
    for nk, c in comp.items():
        roles = c["roles"]
        role = "importer and receiver" if len(roles) == 2 else next(iter(roles))
        name = sorted(c["names"].items(), key=lambda kv: (-kv[1], kv[0]))[0][0]
        states = top(c["rcv_states"])
        basis, mkey = match_company(keys, nk, states, allow_name_only="importer" in roles)
        companies.append({
            "name": name, "name_key": nk, "role": role,
            "jet_fuel_kbbl_12m": c["jet"], "all_products_kbbl_12m": c["all"],
            "importer_jet_fuel_kbbl_12m": c["imp_jet"], "importer_all_products_kbbl_12m": c["imp_all"],
            "receiver_jet_fuel_kbbl_12m": c["rcv_jet"], "receiver_all_products_kbbl_12m": c["rcv_all"],
            "rows": c["rows"], "months_active": len(c["periods"]), "jet_fuel_months": len(c["jet_periods"]),
            "ports": top(c["ports"]), "jet_fuel_ports": top(c["jet_ports"]),
            "products": top(c["products"]), "origin_countries": top(c["origins"]),
            "jet_fuel_origin_countries": top(c["jet_origins"]),
            "receiving_sites": top(c["sites"]), "receiving_states": states,
            "first_period": min(c["periods"]), "last_period": max(c["periods"]),
            "latest_jet_fuel_period": max(c["jet_periods"]) if c["jet_periods"] else None,
            "source_as_of": newest_label,
            "match": basis, "match_key": mkey,
            "individual": 1 if screen(name) else 0,
            "individual_basis": screen(name),
        })
    companies.sort(key=lambda r: (-r["jet_fuel_kbbl_12m"], -r["all_products_kbbl_12m"], r["name_key"]))
    match_counts = collections.Counter(r["match"] or "none" for r in companies)
    jet_cos = [r for r in companies if r["jet_fuel_kbbl_12m"] > 0]
    jet_match = collections.Counter(r["match"] or "none" for r in jet_cos)
    log("companies: %d (%d with jet fuel); matches %s" % (len(companies), len(jet_cos), dict(match_counts)))

    write_jsonl(os.path.join(a.stage_dir, "imports.jsonl.gz"), rows)
    write_jsonl(os.path.join(a.stage_dir, "companies.jsonl.gz"), companies)

    # ---- web file: jet-fuel importers and receivers, ranked by jet-fuel barrels
    pick = jet_cos[:WEB_MAX]
    oldest_label = periods[0] if periods else None
    month_name = dt.date(newest[0], newest[1], 1).strftime("%B %Y")
    jet_rows = [r for r in rows if r["jet_fuel"]]
    jet_total = sum(r["quantity_kbbl"] or 0 for r in jet_rows)
    web = {
        "dataset": DATASET,
        "title": "EIA company-level imports: jet fuel importers and receivers, last 12 months",
        "source_url": LANDING,
        "retrieved": today.isoformat(),
        "source_as_of": newest_label,
        "note": ("Companies that imported or received kerosene-type jet fuel (including bonded jet fuel) in EIA's "
                 "company-level imports (Form EIA-814), %s to %s (latest release: %s). Rule: every company with jet "
                 "fuel in the 12 months, ranked by jet-fuel volume, at most %d rows (%d listed). Volumes are thousand "
                 "barrels; a row's volume counts for both the importer of record and the receiving company when they "
                 "differ. Role covers all products (a refiner that receives crude oil shows as receiver too). Ports and origin countries are those of the jet-fuel cargoes, largest first. EIA leaves out "
                 "estimated volumes, so totals do not add to EIA's national import figures (jet fuel total listed in "
                 "these files: %s thousand barrels). Names that read as a person's name are listed as published and "
                 "flagged individual = 1 (%d rows here); filter individual = 0 for organisations only."
                 % (oldest_label, newest_label, month_name, WEB_MAX, len(pick), format(jet_total, ","),
                    sum(r["individual"] for r in pick))),
        "cols": ["name", "role", "jet_fuel_kbbl_12m", "all_products_kbbl_12m", "ports", "origin_countries",
                 "latest_month", "individual"],
        "rows": [[r["name"], r["role"], r["jet_fuel_kbbl_12m"], r["all_products_kbbl_12m"],
                  "; ".join(r["jet_fuel_ports"][:5]),
                  "; ".join(r["jet_fuel_origin_countries"][:5]), r["latest_jet_fuel_period"], r["individual"]]
                 for r in pick],
    }
    with open(WEB_PATH, "w", encoding="utf-8") as f:
        json.dump(web, f, ensure_ascii=False, separators=(",", ":"))
    log("web: %d rows, %d bytes" % (len(pick), os.path.getsize(WEB_PATH)))

    # ---- provenance
    for label, url, fn, body in sorted(files):
        sources.append({"url": url, "file": fn, "retrieved": today.isoformat(), "bytes": len(body),
                        "sha256": sha256(body), "period": label, "rows": stats["rows_" + label]})
    if period_mismatch:
        gaps.append("RPT_PERIOD differs from the archive month in %s." % dict(period_mismatch))
    no_receiver = sum(1 for r in rows if not r["receiver"])
    prov = {
        "dataset": DATASET,
        "title": "EIA company-level imports (Form EIA-814): petroleum imports by importer, product, port, origin "
                 "country and receiving site, last 12 published months",
        "publisher": "U.S. Energy Information Administration",
        "landing": LANDING,
        "sources": sources,
        "source_as_of": newest_label,
        "source_as_of_note": "Data month of the newest file (%s, %s); the files cover %s to %s. The newest month was "
                             "found by probing the archive path downward from the current month: %s."
                             % (newest_label, month_name, oldest_label, newest_label,
                                ", ".join("%s HTTP %s" % (p["month"], p["http_status"]) for p in probes)),
        "licence": "EIA content is in the public domain and may be reused freely "
                   "(https://www.eia.gov/about/copyrights_reuse.php). No key, login or registration was used.",
        "refresh": "Monthly: EIA posts each month's file about two months after the data month (September 2026 data "
                   "was released 30 November 2026). Re-running the script finds the newest month and refetches the "
                   "12-month window (13 to 20 requests, under a minute).",
        "filters": ("Every published row of the %d monthly files is staged (all products); importer and "
                    "receiving-company names that read as a person's name are kept and flagged (person_rule: %d rows "
                    "with an individual importer, %d with an individual receiver). LINE_NUM, PCOMP_SITEID and GCTRY_CODE "
                    "are not staged. jet_fuel = PROD_NAME contains 'Jet Fuel'. %d rows name EIA's placeholder "
                    "receiver 'UNKNOWN PROCESSOR-<state>': kept as published, but they get no name key and no "
                    "company row."
                    % (len(files), stats["importer_individual_rows"], stats["receiver_individual_rows"],
                       stats["receiver_placeholder"])),
        "tables": {
            "imports": {
                "rows_source": stats["rows_source"], "rows_kept": len(rows),
                "individual_rows": sum(r["individual"] for r in rows),
                "receiver_individual_rows": sum(r["receiver_individual"] for r in rows),
                "level": "one row per published row: importer x product x port of entry x origin country x "
                         "receiving site, per month",
                "fields": {
                    "period": "data month, 'YYYY-MM' (from RPT_PERIOD, an Excel month-end date)",
                    "importer": "importer of record as published (R_S_NAME)",
                    "importer_name_key": "resolve.nm(importer)",
                    "product_code": "EIA product code (PROD_CODE)",
                    "product": "EIA product name (PROD_NAME)",
                    "jet_fuel": "true when product contains 'Jet Fuel' (kerosene-type, including bonded)",
                    "port_code": "port of entry code as published by EIA (PORT_CODE)",
                    "port": "port of entry as published, 'CITY, ST' (PORT_CITY)",
                    "port_state": "2-letter state of the port of entry",
                    "port_padd": "PADD (Petroleum Administration for Defense District) of the port",
                    "origin_country": "country of origin as published (CNTRY_NAME)",
                    "quantity_kbbl": "quantity imported, thousand barrels (QUANTITY)",
                    "sulfur_pct": "sulfur content, percent (SULFUR; 0 when not reported)",
                    "api_gravity": "API gravity (APIGRAVITY; 0 when not reported)",
                    "receiver": "receiving company (PCOMP_RNAM) as published, mostly published for crude oil; null "
                                "when blank",
                    "receiver_name_key": "resolve.nm(receiver); null for EIA's placeholder receivers 'UNKNOWN "
                                         "PROCESSOR-<state>' (kept as published in receiver, no company row)",
                    "receiver_site": "receiving site name (PCOMP_SNAM), e.g. a refinery",
                    "receiver_state": "2-letter state of the receiving site (PCOMP_STAT)",
                    "receiver_padd": "PADD of the receiving site (PCOMP_PADD)",
                    "individual": "1 when the importer name reads as a person's name (person_rule), else 0; "
                                  "derived, not in the source",
                    "individual_basis": "why individual is 1: the shared screen's reason, 'surname_comma_given' or "
                                        "'two_name_words'; null when 0",
                    "receiver_individual": "1 when the receiver name reads as a person's name (person_rule), else 0",
                    "receiver_individual_basis": "why receiver_individual is 1; null when 0",
                },
            },
            "companies": {
                "rows_source": len(comp), "rows_kept": len(companies),
                "individual_rows": sum(r["individual"] for r in companies),
                "level": "one row per distinct normalised company name (resolve.nm) appearing as importer of record "
                         "and/or receiving company in the 12 months",
                "fields": {
                    "name": "most frequent published spelling",
                    "name_key": "resolve.nm(name)",
                    "role": "'importer', 'receiver' or 'importer and receiver'",
                    "jet_fuel_kbbl_12m": "jet fuel, thousand barrels, over the rows where the company is importer "
                                         "or receiver (a row counts once even when it is both)",
                    "all_products_kbbl_12m": "all products, thousand barrels, same rule",
                    "importer_jet_fuel_kbbl_12m": "jet fuel as importer of record",
                    "importer_all_products_kbbl_12m": "all products as importer of record",
                    "receiver_jet_fuel_kbbl_12m": "jet fuel as receiving company",
                    "receiver_all_products_kbbl_12m": "all products as receiving company",
                    "rows": "published rows naming the company",
                    "months_active": "months (of 12) with any row", "jet_fuel_months": "months with jet fuel",
                    "ports": "ports of entry, largest volume first", "jet_fuel_ports": "ports of the jet-fuel rows",
                    "products": "products, largest volume first",
                    "origin_countries": "origin countries, largest first",
                    "jet_fuel_origin_countries": "origin countries of the jet-fuel rows",
                    "receiving_sites": "receiving site names (receivers only)",
                    "receiving_states": "receiving site states, largest first (receivers only)",
                    "first_period": "first month with a row", "last_period": "last month with a row",
                    "latest_jet_fuel_period": "last month with jet fuel, else null",
                    "source_as_of": "data month of the newest file",
                    "match": "basis of the first entity key matched in entity_keys.json.gz: 'name_state' "
                             "(name_key|state for each receiving-site state) or, for importers only (the file "
                             "gives no importer address), 'name_unique' (the name_key appears in exactly one "
                             "name_state key); null if none",
                    "match_key": "the matched entity key (name_key|state), null if none",
                    "individual": "1 when name reads as a person's name (person_rule), else 0; derived, not in "
                                  "the source",
                    "individual_basis": "why individual is 1; null when 0",
                },
            },
        },
        "keys": ["name", "name_key", "receiving_states"],
        "match_counts": {"companies": dict(match_counts), "jet_fuel_companies": dict(jet_match),
                         "entity_keys_built": keys["built"]},
        "person_rule": ("Rows are kept and flagged, never dropped or blanked for being a person. An importer or "
                        "receiving-company name is flagged as a person's name under the shared "
                        "screen sam_fpds_entities.person_name_basis (letters only, 2-4 words, no business word, and "
                        "a middle initial or a common given name/surname counted from the FAA registry's individual "
                        "registrants), applied as in fmc_oti, plus this layer's narrow supplement for two-word names "
                        "with no business word ('surname_comma_given', 'two_name_words'). A flagged name is kept when it is "
                        "the leading words of another name in the files that carries a business word (the short form "
                        "of a business, e.g. 'KINDER MORGAN' beside 'KINDER MORGAN ENERGY PRTNR LP'; %d names) and "
                        "left at 0. imports rows carry individual / individual_basis for the importer and "
                        "receiver_individual / receiver_individual_basis for the receiver; companies rows carry "
                        "individual / individual_basis. Names stay as published. Filter individual = 0 to narrow a "
                        "list to organisations. Receiving-site names (PCOMP_SNAM) are plant locations such as 'PORT ARTHUR' or 'LAKE "
                        "CHARLES' and are not screened (the shared screen reads several place names as a person's "
                        "name)." % stats["names_kept_as_business_short_form"]),
        "person_rows_dropped": 0,
        "individual_rows": {"imports": sum(r["individual"] for r in rows),
                            "imports_receiver": sum(r["receiver_individual"] for r in rows),
                            "companies": sum(r["individual"] for r in companies)},
        "individual_reasons": dict(person_reasons),
        "names_kept_as_business_short_form": stats["names_kept_as_business_short_form"],
        "summary": {"months": periods, "jet_fuel_rows": len(jet_rows), "jet_fuel_kbbl_12m": jet_total,
                    "all_products_kbbl_12m": sum(r["quantity_kbbl"] or 0 for r in rows),
                    "rows_without_receiver": no_receiver, "companies": len(companies),
                    "jet_fuel_companies": len(jet_cos), "web_rows": len(pick)},
        "gaps": gaps + [
            "Includes sole proprietors and individual registrants as published: importer and receiver names that "
            "read as a person's name are staged as EIA released them, flagged individual = 1 (imports: %d rows with "
            "an individual importer, %d with an individual receiver; companies: %d of %d). Filter individual = 0 for "
            "organisations only." % (sum(r["individual"] for r in rows), sum(r["receiver_individual"] for r in rows),
                                     sum(r["individual"] for r in companies), len(companies)),
            "EIA publishes company-level imports without estimated volumes and with some data withheld, so the "
            "totals here do not add to EIA's national petroleum import aggregates.",
            "Petroleum only (crude oil and petroleum products, including jet fuel). Sustainable aviation fuel and "
            "other renewable fuels are not shown separately.",
            "Imports only: domestic refinery output, pipeline movements and exports are not in this source.",
            "The receiving company and site are published mainly for crude oil; %d of %d rows have no receiver, "
            "including %d of the %d jet-fuel rows, so for jet fuel the importer of record is in practice the only "
            "company named." % (no_receiver, len(rows), sum(1 for r in jet_rows if not r["receiver"]), len(jet_rows)),
            "Importer rows give no address: importers match the company table only when their normalised name maps "
            "to exactly one entity key ('name_unique'), which can pick the wrong company when a different firm with "
            "the same name is the only one in the table.",
            "A 12-month window only (%s to %s); earlier years are in the EIA archive but were not fetched."
            % (oldest_label, newest_label),
        ],
        "script": "data/public/fetch/%s.py" % DATASET,
    }
    with open(PROV_PATH, "w", encoding="utf-8") as f:
        json.dump(prov, f, ensure_ascii=False, indent=1)
        f.write("\n")

    if not a.keep_raw:
        shutil.rmtree(a.raw_dir, ignore_errors=True)
        log("raw folder deleted")
    print(json.dumps({"imports": len(rows), "rows_source": stats["rows_source"],
                      "individual_rows": sum(r["individual"] for r in rows), "companies": len(companies),
                      "individual_companies": sum(r["individual"] for r in companies),
                      "jet_companies": len(jet_cos), "match": dict(match_counts), "jet_match": dict(jet_match),
                      "web_rows": len(pick), "months": periods}))


if __name__ == "__main__":
    main()
