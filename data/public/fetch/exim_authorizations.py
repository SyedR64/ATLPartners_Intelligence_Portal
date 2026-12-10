#!/usr/bin/env python3
"""exim_authorizations: Export-Import Bank of the United States authorizations, US exporters (FY2007 to date).

Source (Export-Import Bank of the United States, no key, no login, generic User-Agent "public-data-fetch/1.0",
        <= 1 request/s)
    The bank's "Authorizations" dataset on data.gov, one CSV of every authorization since 1 October 2006:
        https://img.exim.gov/s3fs-public/dataset/vbhv-d8am/data-gov_fyYY-qN.csv
    The file name changes every quarter. The script reads the data.gov catalog page
        https://catalog.data.gov/dataset/authorizations-from-10-01-2006-thru-06-30-2025
    (the slug is old; the page title carries the current end date) and takes the newest data-gov_fyYY-qN.csv it links,
    then probes the next two quarter names on the bank's host (a missing name answers 403) in case the catalog lags.
    If the catalog page cannot be read it probes forward from FALLBACK_URL (the FY2026 Q3 file).
    Columns used: Fiscal Year, Decision, Decision Date, Deal Cancelled, Country, Program, Policy Type, Term,
    Primary Export Product NAICS/SIC code, Product Description, Primary Exporter, Primary Exporter City,
    Primary Exporter State Code, Approved/Declined Amount, Disbursed/Shipped Amount, Small Business Authorized Amount.
    Never staged: Unique Identifier, Deal Number (used in memory only to count distinct deals), Primary Applicant,
    Primary Lender, Primary Borrower, Primary Source of Repayment (foreign buyers and banks), exposure, woman/minority
    owned amounts, loan interest rate.

Filters
    * Kept: rows with a named US primary exporter (not 'N/A' or 'Multiple - Exporters', state code a US state or
      territory). Exporters named as individuals or sole proprietors are kept as published and flagged:
      individual = 1 when the exporter name reads as a person's name (person_basis); individual_basis gives the
      reason. Filter individual = 0 for organisations only.
    * aircraft_related = NAICS/SIC code starts with 3364 (aerospace product and parts manufacturing) or the product
      description mentions aircraft, aviation, helicopter, engine, airframe or avionics.

Outputs
    stage  <cache>/stage/exim_authorizations/authorizations.jsonl.gz  one row per authorization (US exporter)
    stage  <cache>/stage/exim_authorizations/exporters.jsonl.gz       one row per exporter name + state
    web    data/public/web/exim_authorizations.json   aircraft-related exporters ranked by aircraft-related approvals,
                                                       with individual
    prov   data/public/provenance/exim_authorizations.json
    The raw CSV goes to <cache>/raw/exim_authorizations/<file>.csv.gz (gzip of the exact bytes served; sha256 in
    provenance is of the uncompressed bytes) and is deleted after staging unless --keep-raw.

Usage
    python3 data/public/fetch/exim_authorizations.py [--raw-dir DIR] [--stage-dir DIR] [--keep-raw]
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
import shutil
import sys
import time
import urllib.error
import urllib.request

DATASET = "exim_authorizations"
UA = "public-data-fetch/1.0"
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

CATALOG_URL = "https://catalog.data.gov/dataset/authorizations-from-10-01-2006-thru-06-30-2025"
FILE_BASE = "https://img.exim.gov/s3fs-public/dataset/vbhv-d8am/"
FILE_RX = re.compile(r"https://img\.exim\.gov/s3fs-public/dataset/vbhv-d8am/data-gov_fy(\d{2})-q([1-4])\.csv")
FALLBACK_URL = FILE_BASE + "data-gov_fy26-q3.csv"
DICTIONARY_URL = FILE_BASE + "EXIM_Data.gov_Report_Data_Dictionary.pdf"
WEB_MAX = 500
MIN_GAP_S = 1.0
NOT_EXPORTER = {"", "N/A", "MULTIPLE - EXPORTERS"}
AIRCRAFT_RX = re.compile(r"\b(aircraft|aviation|helicopters?|engines?|airframes?|avionics)\b", re.I)

sys.path.insert(0, FETCH_DIR)
import resolve  # noqa: E402  (imports build_db; standard library only)
import sam_fpds_entities as sfe  # noqa: E402

_last = [0.0]


def log(msg):
    print("[%s] %s" % (DATASET, msg), file=sys.stderr, flush=True)


def http_get(url, tries=4, timeout=300, headers=None):
    """GET with the plain client name, <= 1 request per second. Returns (status, bytes). A 4xx answer is returned at
    once (S3 answers 403 for a file name that does not exist); 5xx and network errors are retried."""
    for i in range(tries):
        wait = MIN_GAP_S - (time.time() - _last[0])
        if wait > 0:
            time.sleep(wait)
        _last[0] = time.time()
        try:
            h = {"User-Agent": UA}
            h.update(headers or {})
            req = urllib.request.Request(url, headers=h)
            with urllib.request.urlopen(req, timeout=timeout) as r:
                return r.status, r.read()
        except urllib.error.HTTPError as e:
            if 400 <= e.code < 500:
                return e.code, b""
            log("HTTP %s (%d/%d) %s" % (e.code, i + 1, tries, url))
        except Exception as e:  # noqa: BLE001
            log("GET failed (%d/%d) %s: %s" % (i + 1, tries, url, e))
        if i == tries - 1:
            raise RuntimeError("giving up on " + url)
        time.sleep(5 * (i + 1))


def sha256(b):
    return hashlib.sha256(b).hexdigest()


def file_url(fy, q):
    return FILE_BASE + "data-gov_fy%02d-q%d.csv" % (fy, q)


def next_q(fy, q):
    return (fy + 1, 1) if q == 4 else (fy, q + 1)


def find_current_file():
    """Returns (url, notes). Newest file linked from the data.gov catalog page, then probe the next two quarters."""
    notes = {"catalog_url": CATALOG_URL}
    status, body = http_get(CATALOG_URL)
    notes["catalog_http_status"] = status
    found = []
    if status == 200:
        page = body.decode("utf-8", "replace")
        found = sorted({(int(m.group(1)), int(m.group(2))) for m in FILE_RX.finditer(page)})
        t = re.search(r"<title>([^<]*)</title>", page)
        notes["catalog_title"] = t.group(1).strip() if t else None
    if found:
        fy, q = found[-1]
        notes["catalog_file"] = file_url(fy, q)
    else:
        m = FILE_RX.match(FALLBACK_URL)
        fy, q = int(m.group(1)), int(m.group(2))
        notes["catalog_file"] = None
    probes = []
    cur = (fy, q)
    nxt = next_q(fy, q)
    for _ in range(2):
        u = file_url(*nxt)
        st, _b = http_get(u, headers={"Range": "bytes=0-0"})
        probes.append({"url": u, "http_status": st})
        if st in (200, 206):
            cur = nxt
        nxt = next_q(*nxt)
    notes["probes"] = probes
    return file_url(*cur), notes


# ----------------------------------------------------------------------------------------------- helpers

def person_basis(name, given, surnames):
    """Shared screen sam_fpds_entities.person_name_basis first (as fmc_oti does); then this layer's narrow supplement
    for two-word names with no business word: 'surname_comma_given' ('Surname, Given' where either word is a common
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


def name_key(name):
    """resolve.nm after moving a trailing ', The' (the bank writes 'Boeing Company, The')."""
    return resolve.nm(re.sub(r",\s*the\s*$", "", (name or "").strip(), flags=re.I))


def iso_date(v):
    m = re.match(r"^\s*(\d{1,2})/(\d{1,2})/(\d{4})\s*$", v or "")
    if not m:
        return None
    try:
        return dt.date(int(m.group(3)), int(m.group(1)), int(m.group(2))).isoformat()
    except ValueError:
        return None


def money(v):
    v = (v or "").replace(",", "").replace("$", "").strip()
    if not v or v.upper() == "N/A":
        return None
    try:
        f = float(v)
    except ValueError:
        return None
    return int(round(f)) if abs(f - round(f)) < 1e-9 else round(f, 2)


def dollars(x):
    """Sums are rounded to whole dollars."""
    return int(round(x or 0))


def na(v):
    v = (v or "").strip()
    return None if not v or v.upper() == "N/A" else v


def load_keys():
    with gzip.open(ENTITY_KEYS, "rt") as f:
        d = json.load(f)
    return {"built": d.get("built"), "name_state": set(d.get("name_state") or [])}


def match_keys(keys, nk, st):
    if nk and st and (nk + "|" + st) in keys["name_state"]:
        return "name_state", nk + "|" + st
    return None, None


def write_jsonl(path, rows):
    with gzip.open(path, "wt", encoding="utf-8") as g:
        for r in rows:
            g.write(json.dumps(r, ensure_ascii=False, separators=(",", ":")) + "\n")


# ----------------------------------------------------------------------------------------------- main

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
    log("entity keys built %s: %d name_state" % (keys["built"], len(keys["name_state"])))

    url, notes = find_current_file()
    log("file: %s" % url)
    status, body = http_get(url)
    gaps = []
    if status != 200 or not body:
        if url != FALLBACK_URL:
            gaps.append("The current file %s answered HTTP %s; the fallback %s was used." % (url, status, FALLBACK_URL))
            url = FALLBACK_URL
            status, body = http_get(url)
        if status != 200 or not body:
            raise SystemExit("could not download %s (HTTP %s)" % (url, status))
    fn = url.rsplit("/", 1)[1]
    with gzip.open(os.path.join(a.raw_dir, fn + ".gz"), "wb") as f:
        f.write(body)
    log("downloaded %d bytes" % len(body))
    try:
        text = body.decode("utf-8-sig")
        encoding = "utf-8"
    except UnicodeDecodeError:
        text = body.decode("cp1252", "replace")
        encoding = "cp1252"

    rd = csv.DictReader(io.StringIO(text, newline=""))
    rd.fieldnames = [h.strip() for h in rd.fieldnames]
    need = ["Fiscal Year", "Decision", "Decision Date", "Country", "Program", "Primary Export Product NAICS/SIC code",
            "Product Description", "Primary Exporter", "Primary Exporter City", "Primary Exporter State Code",
            "Approved/Declined Amount", "Disbursed/Shipped Amount", "Small Business Authorized Amount"]
    missing = [h for h in need if h not in rd.fieldnames]
    if missing:
        raise SystemExit("missing columns: %s" % missing)

    stats = collections.Counter()
    person_reasons = collections.Counter()
    rows = []
    deal_of = []  # deal number per kept row, in memory only (never staged)
    max_decision = None
    for rec in rd:
        stats["rows_source"] += 1
        d = iso_date(rec.get("Decision Date"))
        if d and (max_decision is None or d > max_decision):
            max_decision = d
        exporter = (rec.get("Primary Exporter") or "").strip()
        st = (rec.get("Primary Exporter State Code") or "").strip().upper()
        if exporter.upper() in NOT_EXPORTER:
            stats["no_named_exporter"] += 1
            continue
        if st not in resolve.US_STATES:
            stats["exporter_not_us"] += 1
            continue
        basis = person_basis(exporter, given, surnames)
        if basis:
            stats["individual"] += 1
            person_reasons[basis] += 1
        code = na(rec.get("Primary Export Product NAICS/SIC code"))
        desc = na(rec.get("Product Description"))
        by_code = bool(code and code.startswith("3364"))
        by_desc = bool(desc and AIRCRAFT_RX.search(desc))
        fy = (rec.get("Fiscal Year") or "").strip()
        rows.append({
            "fiscal_year": int(fy) if fy.isdigit() else None,
            "decision_date": d,
            "decision": (na(rec.get("Decision")) or "").lower() or None,
            "deal_cancelled": (rec.get("Deal Cancelled") or "").strip().lower() == "yes",
            "buyer_country": na(rec.get("Country")),
            "program": na(rec.get("Program")),
            "policy_type": na(rec.get("Policy Type")),
            "term": na(rec.get("Term")),
            "naics_sic": code,
            "code_system": ("NAICS" if code and len(code) >= 5 else ("SIC" if code and len(code) == 4 else None)),
            "product_description": desc,
            "exporter": exporter,
            "exporter_city": na(rec.get("Primary Exporter City")),
            "exporter_state": st,
            "approved_usd": money(rec.get("Approved/Declined Amount")),
            "disbursed_shipped_usd": money(rec.get("Disbursed/Shipped Amount")),
            "small_business_usd": money(rec.get("Small Business Authorized Amount")),
            "aircraft_related": by_code or by_desc,
            "aircraft_basis": "naics_3364" if by_code else ("description" if by_desc else None),
            "exporter_name_key": name_key(exporter),
            "individual": 1 if basis else 0,
            "individual_basis": basis,
        })
        deal_of.append((rec.get("Deal Number") or "").strip() or None)
    log("authorizations: %d kept of %d (no named exporter %d, not US %d; individual %d kept and flagged)"
        % (len(rows), stats["rows_source"], stats["no_named_exporter"], stats["exporter_not_us"],
           stats["individual"]))

    # ---- exporters: one row per exporter name_key + state
    grp = collections.OrderedDict()
    for r, deal in zip(rows, deal_of):
        k = (r["exporter_name_key"], r["exporter_state"])
        g = grp.get(k)
        if g is None:
            g = grp[k] = {"names": [], "cities": [], "deals": set(), "air_deals": set(), "n": 0, "air_n": 0,
                          "approved": 0, "air_approved": 0, "disbursed": 0, "small": 0, "cancelled": 0,
                          "declined": 0, "dates": [], "air_dates": [], "fys": set(), "programs": collections.Counter(),
                          "countries": collections.Counter(), "products": collections.Counter(),
                          "air_products": collections.Counter(), "codes": collections.Counter(),
                          "ind_basis": None}
        live = r["decision"] == "approved" and not r["deal_cancelled"]
        dkey = deal or ("row", id(r))
        g["n"] += 1
        g["deals"].add(dkey)
        if r["individual"] and not g["ind_basis"]:
            g["ind_basis"] = r["individual_basis"]
        g["names"].append((r["decision_date"] or "", r["exporter"]))
        if r["exporter_city"]:
            g["cities"].append((r["decision_date"] or "", r["exporter_city"]))
        if r["decision_date"]:
            g["dates"].append(r["decision_date"])
        if r["fiscal_year"]:
            g["fys"].add(r["fiscal_year"])
        g["cancelled"] += r["deal_cancelled"]
        g["declined"] += r["decision"] == "declined"
        if live:
            g["approved"] += r["approved_usd"] or 0
            g["disbursed"] += r["disbursed_shipped_usd"] or 0
            g["small"] += r["small_business_usd"] or 0
        if r["program"]:
            g["programs"][r["program"]] += 1
        if r["buyer_country"]:
            g["countries"][r["buyer_country"]] += 1
        if r["product_description"]:
            g["products"][r["product_description"]] += 1
        if r["naics_sic"]:
            g["codes"][r["naics_sic"]] += 1
        if r["aircraft_related"]:
            g["air_n"] += 1
            g["air_deals"].add(dkey)
            if r["decision_date"]:
                g["air_dates"].append(r["decision_date"])
            if live:
                g["air_approved"] += r["approved_usd"] or 0
            if r["product_description"]:
                g["air_products"][r["product_description"]] += 1

    def top(counter, n=None):
        return [k for k, _ in sorted(counter.items(), key=lambda kv: (-kv[1], kv[0]))][:n]

    exporters = []
    for (nk, st), g in grp.items():
        name = max(g["names"])[1]
        city = max(g["cities"])[1] if g["cities"] else None
        basis, mkey = match_keys(keys, nk, st)
        exporters.append({
            "name": name, "name_key": nk, "city": city, "state": st,
            "deals": len(g["deals"]), "authorizations": g["n"],
            "approved_usd": dollars(g["approved"]), "disbursed_shipped_usd": dollars(g["disbursed"]),
            "small_business_usd": dollars(g["small"]),
            "aircraft_deals": len(g["air_deals"]), "aircraft_authorizations": g["air_n"],
            "aircraft_approved_usd": dollars(g["air_approved"]),
            "cancelled_authorizations": g["cancelled"], "declined_authorizations": g["declined"],
            "first_decision": min(g["dates"]) if g["dates"] else None,
            "latest_decision": max(g["dates"]) if g["dates"] else None,
            "latest_aircraft_decision": max(g["air_dates"]) if g["air_dates"] else None,
            "first_fiscal_year": min(g["fys"]) if g["fys"] else None,
            "last_fiscal_year": max(g["fys"]) if g["fys"] else None,
            "programs": top(g["programs"]), "buyer_countries": len(g["countries"]),
            "top_buyer_countries": top(g["countries"], 5),
            "products": top(g["products"], 3), "aircraft_products": top(g["air_products"], 3),
            "naics_sic": top(g["codes"], 3),
            "source_as_of": max_decision,
            "match": basis, "match_key": mkey,
            "individual": 1 if g["ind_basis"] else 0,
            "individual_basis": g["ind_basis"],
        })
    exporters.sort(key=lambda r: (-r["approved_usd"], r["name_key"] or "", r["state"]))
    match_counts = collections.Counter(r["match"] or "none" for r in exporters)
    air = [r for r in exporters if r["aircraft_authorizations"] > 0]
    air_match = collections.Counter(r["match"] or "none" for r in air)
    log("exporters: %d (%d aircraft-related); matches %s" % (len(exporters), len(air), dict(match_counts)))

    write_jsonl(os.path.join(a.stage_dir, "authorizations.jsonl.gz"), rows)
    write_jsonl(os.path.join(a.stage_dir, "exporters.jsonl.gz"), exporters)

    # ---- web file: aircraft-related exporters, ranked by approved amount on aircraft-related authorizations
    pick = sorted(air, key=lambda r: (-r["aircraft_approved_usd"], -r["approved_usd"], r["name_key"] or ""))[:WEB_MAX]
    first_fy = min(r["fiscal_year"] for r in rows if r["fiscal_year"])
    web = {
        "dataset": DATASET,
        "title": "EXIM Bank authorizations: US exporters of aircraft and aerospace products",
        "source_url": CATALOG_URL,
        "retrieved": today,
        "source_as_of": max_decision,
        "note": ("US exporters named as primary exporter on Export-Import Bank of the US authorizations with an "
                 "aircraft-related product (NAICS 3364 aerospace products and parts, or a product description "
                 "mentioning aircraft, aviation, helicopters, engines, airframes or avionics), fiscal %d to "
                 "decisions of %s. Rule: ranked by the approved amount on aircraft-related authorizations, at most "
                 "%d rows (%d listed, of %d such exporters). approved_usd and aircraft_approved_usd sum approved "
                 "authorizations that were not cancelled; deals counts the exporter's distinct deals of any product. "
                 "Covers only exports the bank financed, insured or guaranteed, not all US exports. Products are "
                 "the most frequent aircraft-related product descriptions. Exporters named as individuals or sole "
                 "proprietors are included as published and marked individual = 1 (filter individual = 0 for "
                 "organisations only)." % (first_fy, max_decision, WEB_MAX, len(pick), len(air))),
        "cols": ["name", "city", "state", "deals", "approved_usd", "aircraft_deals", "aircraft_approved_usd",
                 "latest_decision", "products", "individual"],
        "rows": [[r["name"], r["city"], r["state"], r["deals"], r["approved_usd"], r["aircraft_deals"],
                  r["aircraft_approved_usd"], r["latest_decision"], "; ".join(r["aircraft_products"]),
                  r["individual"]] for r in pick],
    }
    with open(WEB_PATH, "w", encoding="utf-8") as f:
        json.dump(web, f, ensure_ascii=False, separators=(",", ":"))
    log("web: %d rows, %d bytes" % (len(pick), os.path.getsize(WEB_PATH)))

    # ---- provenance
    air_rows = [r for r in rows if r["aircraft_related"]]
    n_ind_exp = sum(r["individual"] for r in exporters)
    basis_counts = collections.Counter(r["aircraft_basis"] for r in air_rows)
    engine_only = sum(1 for r in air_rows if r["aircraft_basis"] == "description"
                      and not re.search(r"\b(aircraft|aviation|helicopters?|airframes?|avionics)\b",
                                        r["product_description"] or "", re.I))
    prov = {
        "dataset": DATASET,
        "title": "Export-Import Bank of the United States authorizations (FY2007 to date): US primary exporters",
        "publisher": "Export-Import Bank of the United States",
        "sources": [{"url": url, "file": fn, "retrieved": today, "bytes": len(body), "sha256": sha256(body),
                     "encoding": encoding, "rows": stats["rows_source"], "source_as_of": max_decision}],
        "file_discovery": notes,
        "data_dictionary": DICTIONARY_URL,
        "source_as_of": max_decision,
        "source_as_of_note": "Latest decision date in the file (%s); the file covers fiscal %d (from 1 October 2006) "
                             "to that date." % (max_decision, first_fy),
        "licence": "U.S. Government work: works of the U.S. Government are not subject to copyright (17 U.S.C. 105). "
                   "Published on data.gov by the bank as open data; no key, login or registration was used.",
        "refresh": "Quarterly: the bank replaces the CSV each quarter under a new name (data-gov_fyYY-qN.csv). "
                   "Re-running the script finds the newest name from the data.gov catalog page and by probing the "
                   "next quarter names (4 to 5 requests, about 20 MB).",
        "filters": ("Kept: rows with a named US primary exporter, individuals included (%d rows whose exporter name "
                    "reads as a person's name are kept and flagged individual = 1). Not staged: %d rows with no named "
                    "exporter ('N/A' or 'Multiple - Exporters'), %d rows whose exporter is outside the US. Lender, "
                    "applicant, borrower (foreign buyer), source of repayment, deal number and unique identifier "
                    "columns are never staged."
                    % (stats["individual"], stats["no_named_exporter"], stats["exporter_not_us"])),
        "tables": {
            "authorizations": {
                "rows_source": stats["rows_source"], "rows_kept": len(rows), "individual_rows": stats["individual"],
                "level": "one row per authorization with a named US primary exporter",
                "fields": {
                    "fiscal_year": "US federal fiscal year of the authorization (Fiscal Year)",
                    "decision_date": "ISO date of the bank's decision",
                    "decision": "'approved' or 'declined' (Decision)",
                    "deal_cancelled": "true when the bank marks the deal cancelled",
                    "buyer_country": "country of the foreign buyer as published (Country); 'Multiple - Countries' "
                                     "for multi-buyer insurance policies",
                    "program": "Insurance, Working Capital, Guarantee or Loan",
                    "policy_type": "insurance policy type code as published (e.g. ENB, ESC), else null",
                    "term": "Short Term, Medium Term or Long Term",
                    "naics_sic": "primary export product code as published: NAICS (5-6 digits) or SIC (4 digits)",
                    "code_system": "'NAICS' or 'SIC' by code length",
                    "product_description": "product description as published",
                    "exporter": "primary exporter name as published",
                    "exporter_city": "primary exporter city",
                    "exporter_state": "primary exporter 2-letter state",
                    "approved_usd": "approved (or declined) amount, US dollars",
                    "disbursed_shipped_usd": "disbursed or shipped amount, US dollars",
                    "small_business_usd": "amount the bank counts as small-business authorized, US dollars",
                    "aircraft_related": "true when naics_sic starts with 3364 or the description mentions "
                                        "aircraft, aviation, helicopter(s), engine(s), airframe(s) or avionics",
                    "aircraft_basis": "'naics_3364' or 'description' (null when not aircraft-related)",
                    "exporter_name_key": "resolve.nm(exporter) after moving a trailing ', The'",
                    "individual": "1 when the exporter name reads as a person's name (person_rule), else 0; the row is kept as published",
                    "individual_basis": "reason individual is 1 (initial, given_name, given_first, surname_comma_given, two_name_words); null otherwise",
                },
            },
            "exporters": {
                "rows_source": len(grp), "rows_kept": len(exporters), "individual_rows": n_ind_exp,
                "level": "one row per exporter name_key + state",
                "fields": {
                    "name": "exporter name as published on its latest decision",
                    "name_key": "resolve.nm(name) after moving a trailing ', The'",
                    "city": "city on the latest decision that gives one", "state": "2-letter state",
                    "deals": "distinct deals (deal numbers counted in memory, never stored)",
                    "authorizations": "authorization rows",
                    "approved_usd": "sum of approved amounts, approved and not cancelled, whole dollars",
                    "disbursed_shipped_usd": "sum of disbursed/shipped amounts, same rule",
                    "small_business_usd": "sum of small-business authorized amounts, same rule",
                    "aircraft_deals": "distinct deals with an aircraft-related authorization",
                    "aircraft_authorizations": "aircraft-related authorization rows",
                    "aircraft_approved_usd": "approved amount on aircraft-related authorizations, approved and not "
                                             "cancelled",
                    "cancelled_authorizations": "rows marked cancelled",
                    "declined_authorizations": "rows with decision 'declined'",
                    "first_decision": "earliest decision date", "latest_decision": "latest decision date",
                    "latest_aircraft_decision": "latest decision date of an aircraft-related authorization",
                    "first_fiscal_year": "earliest fiscal year", "last_fiscal_year": "latest fiscal year",
                    "programs": "programs used, most frequent first",
                    "buyer_countries": "number of distinct buyer-country values",
                    "top_buyer_countries": "up to 5 most frequent buyer-country values",
                    "products": "up to 3 most frequent product descriptions",
                    "aircraft_products": "up to 3 most frequent aircraft-related product descriptions",
                    "naics_sic": "up to 3 most frequent product codes",
                    "source_as_of": "latest decision date in the file",
                    "match": "'name_state' when name_key|state is an entity key in entity_keys.json.gz, else null",
                    "match_key": "the matched entity key (name_key|state), else null",
                    "individual": "1 when its authorizations are individual = 1, else 0",
                    "individual_basis": "individual_basis of those authorizations; null otherwise",
                },
            },
        },
        "keys": ["name", "name_key", "city", "state"],
        "match_counts": {"exporters": dict(match_counts), "aircraft_exporters": dict(air_match),
                         "entity_keys_built": keys["built"]},
        "aircraft_rule": {"rows": len(air_rows), "by_basis": dict(basis_counts),
                          "description_engine_only": engine_only,
                          "note": "rows flagged only because the description mentions an engine include non-aircraft "
                                  "engines (e.g. 'Other Engine Equipment Manufacturing'); aircraft_basis tells them "
                                  "apart from NAICS 3364 rows"},
        "person_rule": ("Rows are kept and flagged, never dropped or blanked: individual = 1 when the exporter name "
                        "reads as a person's name under the shared screen sam_fpds_entities.person_name_basis (letters "
                        "only, 2-4 words, no business word, and a middle initial or a common given name/surname counted "
                        "from the FAA registry's individual registrants), applied as in fmc_oti, plus this layer's "
                        "narrow supplement for two-word names with no business word ('surname_comma_given', "
                        "'two_name_words'); individual_basis gives the reason. Name, city and state are staged as "
                        "published. The screen also flags a few businesses named after their founder."),
        "person_rows_dropped": 0,
        "individual_rows": {"authorizations": stats["individual"], "exporters": n_ind_exp,
                            "web": sum(r["individual"] for r in pick)},
        "individual_basis_counts": dict(person_reasons),
        "rows_dropped": {"no_named_exporter": stats["no_named_exporter"], "exporter_not_us": stats["exporter_not_us"]},
        "raw": ("kept under raw/%s/%s.gz (gzip of the CSV as served)" % (DATASET, fn)) if a.keep_raw
               else "deleted after staging (run with --keep-raw to keep)",
        "summary": {"authorizations_kept": len(rows), "aircraft_related_rows": len(air_rows),
                    "exporters": len(exporters), "aircraft_exporters": len(air), "web_rows": len(pick)},
        "gaps": gaps + [
            "Includes sole proprietors and individual registrants as published: exporters named as a person are "
            "staged with name, city and state as the bank released them and flagged individual = 1 (%d authorizations, "
            "%d exporters). Filter individual = 0 for organisations only." % (stats["individual"], n_ind_exp),
            "Covers only exports the bank financed, insured or guaranteed, not all US exports; most US aerospace "
            "exports never pass through the bank.",
            "The file name changes every quarter (data-gov_fyYY-qN.csv); the script finds it from the data.gov "
            "catalog page and by probing, and falls back to the FY2026 Q3 file.",
            "%d authorizations name no single exporter ('Multiple - Exporters' on multi-buyer insurance policies, "
            "or 'N/A' on bank-to-bank and some guarantee lines), so those volumes are not attributed to any company."
            % stats["no_named_exporter"],
            "Amounts are authorization amounts at decision, not shipments: approved_usd for multi-buyer insurance is "
            "a policy limit, and disbursed/shipped amounts are as of the file date.",
            "No exporter identifier (UEI, EIN) is published, so exporters join the company table only by "
            "name + state. Case, punctuation, legal forms and a trailing ', The' are normalised, but other spelling "
            "variants (e.g. 'GE' and 'General Electric') stay separate, and a company published with several states "
            "(The Boeing Company: WA, IL, SC) has one row per state.",
            "The product code is NAICS for most rows and SIC for older ones; the aircraft flag uses NAICS 3364 plus "
            "description words, so an aircraft product filed under a broad wholesale code and a vague description "
            "is missed, and non-aircraft engines are included (see aircraft_rule).",
        ],
        "script": "data/public/fetch/%s.py" % DATASET,
    }
    with open(PROV_PATH, "w", encoding="utf-8") as f:
        json.dump(prov, f, ensure_ascii=False, indent=1)
        f.write("\n")

    if not a.keep_raw:
        shutil.rmtree(a.raw_dir, ignore_errors=True)
        log("raw folder deleted")
    print(json.dumps({"authorizations": len(rows), "rows_source": stats["rows_source"],
                      "individual": stats["individual"], "exporters": len(exporters),
                      "aircraft_exporters": len(air), "match": dict(match_counts), "air_match": dict(air_match),
                      "web_rows": len(pick), "source_as_of": max_decision, "file": url}))


if __name__ == "__main__":
    main()
