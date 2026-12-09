#!/usr/bin/env python3
"""sba_ppp: SBA Paycheck Protection Program (PPP) loan-level FOIA files, filtered to the five ATL sectors and to
companies the public-data layer already resolved.

Source
    U.S. Small Business Administration, dataset "Paycheck Protection Program (PPP) FOIA" (identifier SBA-OCA-2022-07-001),
    https://data.sba.gov/dataset/ppp-foia. Thirteen plain CSV files: public_150k_plus_<YYMMDD>.csv (loans of $150,000 and
    more) and public_up_to_150k_<n>_<YYMMDD>.csv (n = 1..12, smaller loans), plus ppp-data-dictionary.xlsx.
    The YYMMDD stamp (240930 = 2024-09-30) is the data as-of date. Licence: U.S. Government Works. No key or login.
    The script scrapes the dataset page for the current links (it aborts if fewer than 13 CSVs are listed).

Filters (every row of every file is read)
    A row is a candidate when
      * its NAICSCode is a sector NAICS (prefixes 3364, 4811, 4812, 4881, 484, 4885, 4931, 492, 48832, 48833 or one of
        the exact codes in SECTOR_EXACT), or
      * resolve.nm(BorrowerName) + ZIP5 or + state is a key of an entity the layer already resolved
        (<cache>/entity_keys.json.gz: name_zip5, name_state; PPP has no UEI, CAGE or DOT number).
    Every candidate with a borrower name is staged as published (name, street, business type). A candidate whose
    borrower name is blank or redacted is counted and not staged. Each staged row carries individual (0/1) and
    individual_basis (the reason, else null); individual is 1 when the borrower is a person or sole proprietor:
      * BusinessType is Sole Proprietorship, Self-Employed Individuals, Independent Contractors or
        Qualified Joint-Venture (spouses)  (individual_basis 'business_type');
      * or the borrower name (whole, or the part before a 'dba') reads as a person's name under the shared screen
        sam_fpds_entities.person_name_basis (this is how a Single Member LLC is read)  ('name_...');
      * or the name reads as a person's name under a second screen built in the same pass from the 5.1 million
        PPP borrowers SBA types as individuals (word counts only, see ppp_person_basis)  ('ppp_...').
    Lists can be narrowed to organisations with individual = 0.
    Race, Ethnicity, Gender and Veteran columns are never read into the output.

Outputs
    stage  <cache>/stage/sba_ppp/loans.jsonl.gz      one object per kept loan
    stage  <cache>/stage/sba_ppp/borrowers.jsonl.gz  rollup per name_key + zip5
    stage  <cache>/stage/sba_ppp/fetch_meta.json     per-file bytes, sha256 and counts
    stage  <cache>/stage/sba_ppp/name_words.json     word counts for the second name screen (words only, no names)
    web    data/public/web/sba_ppp.json              largest staged borrowers by jobs reported, with individual
    prov   data/public/provenance/sba_ppp.json
    Raw CSVs are downloaded one at a time to <cache>/raw/sba_ppp/<file>.csv.gz (gzip of the exact bytes served; the
    sha256 in fetch_meta.json is of the uncompressed bytes), hashed, parsed into a per-file part and deleted unless
    --keep-raw. A raw file already on disk whose uncompressed sha256 matches fetch_meta.json is parsed instead of
    downloaded again.
    --only-merge re-flags loans.jsonl.gz with name_words.json and rebuilds borrowers, web and provenance.

Usage
    python3 data/public/fetch/sba_ppp.py [--retrieved YYYY-MM-DD] [--keep-raw] [--only-merge]
"""
import argparse
import collections
import csv
import datetime as dt
import email.utils
import gzip
import hashlib
import html
import json
import os
import re
import sys
import time
import urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import resolve  # noqa: E402  (imports build_db; only nm() is used)
import sam_fpds_entities as person_screen  # noqa: E402

DATASET = "sba_ppp"
PAGE_URL = "https://data.sba.gov/dataset/ppp-foia"
UA = "public-data-fetch/1.0"
CACHE = os.path.expanduser(os.path.join("~", "ATL", "public-data-cache"))
RAW = os.path.join(CACHE, "raw", DATASET)
STAGE = os.path.join(CACHE, "stage", DATASET)
PARTS = os.path.join(STAGE, "parts")
ENTITY_KEYS = os.path.join(CACHE, "entity_keys.json.gz")
FAA_AIRCRAFT = os.path.join(CACHE, "stage", "faa_registry", "aircraft.jsonl.gz")
REPO = os.path.abspath(os.path.join(HERE, "..", "..", ".."))
WEB_PATH = os.path.join(REPO, "data", "public", "web", DATASET + ".json")
PROV_PATH = os.path.join(REPO, "data", "public", "provenance", DATASET + ".json")

SECTOR_PREFIX = ("3364", "4811", "4812", "4881", "484", "4885", "4931", "492", "48832", "48833")
SECTOR_EXACT = {"336992", "332992", "332993", "332994", "334511", "334220", "333924", "811310", "811219", "424710",
                "424720", "454310", "447190", "457110", "457120", "457210", "532411", "522220", "532490", "541330",
                "541715", "541712", "561210"}
INDIVIDUAL_TYPES = {"SOLE PROPRIETORSHIP", "SELF-EMPLOYED INDIVIDUALS", "INDEPENDENT CONTRACTORS",
                    "QUALIFIED JOINT-VENTURE (SPOUSES)"}
REDACTED = re.compile(r"^(?:N/?A|NONE|NULL|REDACTED|UNKNOWN|WITHHELD|X+|\*+|-+|\.+)$")
DBA_SPLIT = re.compile(r"\s+(?:D\s*/?\s*B\s*/?\s*A|DBA|F\s*/?\s*K\s*/?\s*A|A\s*/?\s*K\s*/?\s*A|T\s*/\s*A)\s+", re.I)
WEB_TOP_N = 3000
WEB_COLS = ["name", "city", "state", "zip5", "naics", "business_type", "jobs_reported_max", "loans",
            "loan_amount_total", "forgiveness_amount_total", "first_approval", "last_approval", "draws", "in_layer",
            "individual"]
MATCH_ORDER = ("uei", "dot", "cage", "name_zip5", "name_state")


def log(msg):
    print("[sba_ppp %s] %s" % (time.strftime("%H:%M:%S"), msg), file=sys.stderr, flush=True)


def http_get(url, timeout=120, headers=None):
    h = {"User-Agent": UA}
    h.update(headers or {})
    return urllib.request.urlopen(urllib.request.Request(url, headers=h), timeout=timeout)


def discover():
    page = http_get(PAGE_URL).read().decode("utf-8", "replace")
    hrefs = sorted(set(re.findall(r'href="([^"]+)"', page)))
    csvs = [h for h in hrefs if re.search(r"/public_(150k_plus|up_to_150k_\d+)_\d{6}\.csv$", h)]
    dicts = [h for h in hrefs if h.lower().endswith(".xlsx") and "dictionary" in h.lower()]
    if len(csvs) < 13:
        raise SystemExit("Expected 13 PPP CSV links on %s, found %d" % (PAGE_URL, len(csvs)))

    def order(u):
        m = re.search(r"up_to_150k_(\d+)_", u)
        return int(m.group(1)) if m else 0
    csvs.sort(key=order)
    return csvs, (dicts[0] if dicts else None)


def asof_from_name(fname):
    m = re.search(r"_(\d{2})(\d{2})(\d{2})\.csv$", fname)
    return "20%s-%s-%s" % m.groups() if m else None


def download(url, dest, tries=5):
    """Stream url to dest, gzip-compressed when dest ends .gz (resuming with a Range request after a dropped
    connection). Returns (bytes, sha256, last_modified) of the uncompressed bytes served."""
    h = hashlib.sha256()
    n = 0
    total = None
    last_mod = None
    tmp = dest + ".part"
    with (gzip.open(tmp, "wb", compresslevel=6) if dest.endswith(".gz") else open(tmp, "wb")) as f:
        for attempt in range(1, tries + 1):
            try:
                hdr = {"Range": "bytes=%d-" % n} if n else {}
                with http_get(url, timeout=180, headers=hdr) as r:
                    if n and r.status != 206:
                        raise IOError("server ignored Range (status %s)" % r.status)
                    if total is None:
                        cl = r.headers.get("Content-Length")
                        total = int(cl) if cl else None
                        last_mod = r.headers.get("Last-Modified")
                    while True:
                        chunk = r.read(1 << 20)
                        if not chunk:
                            break
                        h.update(chunk)
                        f.write(chunk)
                        n += len(chunk)
                if total is not None and n != total:
                    raise IOError("short read %d of %d bytes" % (n, total))
                break
            except Exception as e:  # noqa: BLE001 - retry any network error
                log("download attempt %d failed at byte %d for %s: %s" % (attempt, n, url, e))
                if attempt == tries:
                    raise
                time.sleep(10 * attempt)
    os.replace(tmp, dest)
    return n, h.hexdigest(), last_mod


def sha_of(path):
    """(bytes, sha256) of the uncompressed content of a raw file (.gz or plain)."""
    h = hashlib.sha256()
    n = 0
    with (gzip.open(path, "rb") if path.endswith(".gz") else open(path, "rb")) as f:
        while True:
            chunk = f.read(1 << 20)
            if not chunk:
                break
            h.update(chunk)
            n += len(chunk)
    return n, h.hexdigest()


def s(v):
    """Strip; the files are single-byte (Latin-1) text in which a lost dash or apostrophe was written as 0xBF and some
    spaces as 0xA0: a 0xBF between spaces becomes ' - ', any other 0xBF an apostrophe, 0xA0 a space."""
    v = (v or "").replace("\xa0", " ")
    if "\xbf" in v:
        v = v.replace(" \xbf ", " - ").replace("\xbf", "'")
    if "&" in v and ";" in v:
        v = html.unescape(v)                  # '&AMP;' -> '&'
    v = v.strip()
    return v or None


NULLISH = {"N/A", "NA", "NONE", "NULL", "UNKNOWN", "UNANSWERED", "-", "."}


def addr(v):
    v = s(v)
    return None if v is None or v.upper() in NULLISH else v


def num(v):
    v = s(v)
    if v is None:
        return None
    try:
        x = float(v.replace(",", "").replace("$", ""))
    except ValueError:
        return None
    return int(x) if x.is_integer() else round(x, 2)


def iso_date(v):
    v = s(v)
    if v is None:
        return None
    m = re.match(r"^(\d{1,2})/(\d{1,2})/(\d{4})", v)
    if m:
        return "%s-%02d-%02d" % (m.group(3), int(m.group(1)), int(m.group(2)))
    if re.match(r"^\d{4}-\d{2}-\d{2}", v):
        return v[:10]
    return None


def zip5(v):
    d = re.sub(r"[^0-9]", "", v or "")
    if not d:
        return None
    return d[:5].zfill(5) if len(d) <= 5 else d[:5]


US_STATES = set("""AL AK AZ AR CA CO CT DE DC FL GA HI ID IL IN IA KS KY LA ME MD MA MI MN MS MO MT NE NV NH NJ NM NY NC ND OH OK
OR PA RI SC SD TN TX UT VT VA WA WV WI WY PR GU VI AS MP FM MH PW AE AP AA""".split())


def state2(v):
    v = (v or "").strip().upper()
    return v if v in US_STATES else None


def in_sector(naics):
    return bool(naics) and (naics in SECTOR_EXACT or naics.startswith(SECTOR_PREFIX))


def load_keys():
    d = json.load(gzip.open(ENTITY_KEYS, "rt"))
    return {k: set(d.get(k) or []) for k in MATCH_ORDER}, d.get("built")


# ------------------------------------------------------------------------------------------- second name screen
# The shared screen (sam_fpds_entities.person_name_basis) knows only the given names and surnames common among FAA
# aircraft owners (a few hundred given names). PPP itself names about 5.1 million individuals (sole proprietors,
# self-employed, independent contractors), so a second screen counts words from those names in the same pass and
# drops a kept row whose name is two or three plain words with no business word, a known given name first and a
# known surname last (or 'SURNAME, GIVEN'); such a row is kept and flagged individual. Only word counts are held.
WORD_RE = re.compile(r"[A-Z]+")
PLAIN_NAME = re.compile(r"^[A-Za-z][A-Za-z.'\- ,]*$")
EXTRA_BUSINESS = set("""
TRUCKS HAULING HAULERS HAUL CARRIER CARRIERS MOVING MOVERS TOWING DELIVERY DELIVERIES COURIER COURIERS EXPEDITE
EXPEDITING EXPEDITED CARGO LINES LINE TRANSIT FLEET DIESEL REPAIR REPAIRS MAINTENANCE WAREHOUSE WAREHOUSING STORAGE
PETROLEUM PROPANE OILFIELD AIRPARK AIRPORT HANGAR AVIONIC ENGINE ENGINES DISPATCH SHIPPING TRANS TRANSPORTS XPRESS
""".split())
NOT_PERSON_WORDS = person_screen.BUSINESS_WORDS | person_screen.LEGAL_FORM_ABBREV | EXTRA_BUSINESS


def name_words(name):
    toks = WORD_RE.findall(name.upper().replace("'", ""))
    return [x for x in toks if x not in person_screen.NAME_SUFFIXES]


def harvest_words(tok, name, individual):
    """Count words: first and last word of names of rows SBA types as individuals (no business word), and every word
    of names that hold a business word."""
    w = name_words(name)
    if not w:
        return
    sw = set(w)
    if sw & NOT_PERSON_WORDS:
        tok["biz_any"].update(sw)
    elif individual and len(w) >= 2:
        tok["ind_first"][w[0]] += 1
        tok["ind_last"][w[-1]] += 1


def known_words(tok):
    """Screen context from harvested counts. A known given name starts an individual's name at least twice and at least
    as often as it appears in business names; a known surname likewise ends one (sur: at least twice, sur5: at least 5
    times)."""
    biz = tok["biz_any"]

    def pick(counter, n):
        return {k for k, v in counter.items() if v >= n and v >= biz.get(k, 0) and len(k) > 1}
    return {"given": pick(tok["ind_first"], 2), "sur": pick(tok["ind_last"], 2), "sur5": pick(tok["ind_last"], 5),
            "biz": biz}


def ppp_person_basis(name, ctx):
    """Reason when a kept name reads as a person's name under the PPP-built word lists, else None."""
    for part in dict.fromkeys([name, DBA_SPLIT.split(name)[0]]):
        if not PLAIN_NAME.match(part.strip()):
            continue
        w = name_words(part)
        if not 2 <= len(w) <= 3 or set(w) & NOT_PERSON_WORDS:
            continue
        if "," in part and w[0] in ctx["sur"] and w[1] in ctx["given"]:
            return "ppp_surname_comma_given"
        if (w[0] in ctx["given"] and w[-1] in ctx["sur"]
                and all(len(x) == 1 or x in ctx["given"] or x in ctx["sur"] for x in w[1:-1])):
            return "ppp_given_surname"
        if w[-1] in ctx["sur5"] and len(w[0]) >= 3 and ctx["biz"].get(w[0], 0) == 0:
            return "ppp_rare_given_common_surname"
    return None


# ------------------------------------------------------------------------------------------------ one file
def parse_file(path, fname, keys, given, surnames, tok):
    """Stream one PPP CSV (plain or .gz); write staged loans to parts/<fname>.jsonl.gz and return counts. Also adds
    word counts to tok (see harvest_words): words only, never whole names."""
    c = collections.Counter()
    btype_all = collections.Counter()
    btype_ind = collections.Counter()
    person_basis = collections.Counter()
    naics_kept = collections.Counter()
    match_kept = collections.Counter()
    as_of = asof_from_name(fname)
    part_tmp = os.path.join(PARTS, fname + ".jsonl.gz.tmp")
    opener = gzip.open if path.endswith(".gz") else open
    with opener(path, "rt", encoding="latin-1", newline="") as fh, \
            gzip.open(part_tmp, "wt", encoding="utf-8") as out:
        rd = csv.reader(fh)
        hdr = next(rd)
        ix = {k: i for i, k in enumerate(hdr)}
        need = ["LoanNumber", "DateApproved", "ProcessingMethod", "BorrowerName", "BorrowerAddress", "BorrowerCity",
                "BorrowerState", "BorrowerZip", "LoanStatus", "LoanStatusDate", "InitialApprovalAmount",
                "CurrentApprovalAmount", "ProjectState", "ProjectZip", "ProjectCity", "JobsReported", "NAICSCode",
                "BusinessType", "OriginatingLender", "ServicingLenderName", "ForgivenessAmount", "ForgivenessDate",
                "BusinessAgeDescription", "FranchiseName", "NonProfit", "PAYROLL_PROCEED", "Term",
                "RuralUrbanIndicator", "HubzoneIndicator", "LMIIndicator", "UndisbursedAmount"]
        missing = [k for k in need if k not in ix]
        if missing:
            raise SystemExit("%s: missing columns %s" % (fname, missing))
        nh = len(hdr)
        for row in rd:
            c["rows_source"] += 1
            if len(row) < nh:
                row = row + [""] * (nh - len(row))
            g = lambda k: row[ix[k]]  # noqa: E731
            btype = s(g("BusinessType"))
            btype_all[btype or "(blank)"] += 1
            naics = s(g("NAICSCode"))
            naics = naics if naics and re.fullmatch(r"\d{6}", naics) else None
            name = s(g("BorrowerName"))
            name_key = resolve.nm(name) if name else None
            if name:
                harvest_words(tok, name, (btype or "").upper() in INDIVIDUAL_TYPES)
            z5 = zip5(g("BorrowerZip")) or zip5(g("ProjectZip"))
            st = state2(g("BorrowerState")) or state2(g("ProjectState"))
            match = None
            if name_key:
                if z5 and (name_key + "|" + z5) in keys["name_zip5"]:
                    match = "name_zip5"
                elif st and (name_key + "|" + st) in keys["name_state"]:
                    match = "name_state"
            sector = in_sector(naics)
            if not sector and not match:
                continue
            c["rows_candidate"] += 1
            c["rows_candidate_sector"] += sector
            # ---- blank or redacted names are counted, never staged; people are staged and flagged
            if not name or REDACTED.match(name.upper()) or not name_key:
                c["dropped_blank_or_redacted_name"] += 1
                continue
            if (btype or "").upper() in INDIVIDUAL_TYPES:
                ind_basis = "business_type"
            else:
                basis = person_screen.person_name_basis(name, given, surnames)
                if not basis:
                    head = DBA_SPLIT.split(name)[0]
                    if head != name:
                        basis = person_screen.person_name_basis(head, given, surnames)
                        basis = ("dba_head_" + basis) if basis else None
                ind_basis = ("name_" + basis) if basis else None
            if ind_basis:
                c["individual_first_screens"] += 1
                person_basis[ind_basis] += 1
                btype_ind[btype or "(blank)"] += 1
            date_ap = iso_date(g("DateApproved"))
            pm = (s(g("ProcessingMethod")) or "").upper()
            rec = {
                "loan_number": s(g("LoanNumber")),
                "name": name,
                "name_key": name_key,
                "street": addr(g("BorrowerAddress")),
                "city": addr(g("BorrowerCity")) or addr(g("ProjectCity")),
                "state": st,
                "zip5": z5,
                "country": "US",
                "naics": naics,
                "in_sector": sector,
                "match": match,
                "business_type": btype,
                "business_age": s(g("BusinessAgeDescription")),
                "nonprofit": (s(g("NonProfit")) or "").upper() == "Y" or (s(g("NonProfit")) or "").upper() == "YES",
                "franchise_name": s(g("FranchiseName")),
                "date_approved": date_ap,
                "year": int(date_ap[:4]) if date_ap else None,
                "draw": "first" if pm == "PPP" else ("second" if pm == "PPS" else None),
                "processing_method": pm or None,
                "initial_approval_amount": num(g("InitialApprovalAmount")),
                "loan_amount": num(g("CurrentApprovalAmount")),
                "undisbursed_amount": num(g("UndisbursedAmount")),
                "payroll_proceed": num(g("PAYROLL_PROCEED")),
                "term_months": num(g("Term")),
                "jobs_reported": num(g("JobsReported")),
                "loan_status": s(g("LoanStatus")),
                "loan_status_date": iso_date(g("LoanStatusDate")),
                "forgiveness_amount": num(g("ForgivenessAmount")),
                "forgiveness_date": iso_date(g("ForgivenessDate")),
                "lender_name": s(g("OriginatingLender")),
                "servicing_lender_name": s(g("ServicingLenderName")),
                "project_state": state2(g("ProjectState")),
                "project_zip5": zip5(g("ProjectZip")),
                "rural_urban": s(g("RuralUrbanIndicator")),
                "hubzone": s(g("HubzoneIndicator")),
                "lmi": s(g("LMIIndicator")),
                "individual": 1 if ind_basis else 0,
                "individual_basis": ind_basis,
                "as_of": as_of,
                "source_file": fname,
            }
            out.write(json.dumps(rec, separators=(",", ":")) + "\n")
            c["rows_kept"] += 1
            c["rows_kept_sector"] += sector
            c["rows_kept_match_only"] += (not sector)
            if naics:
                naics_kept[naics] += 1
            match_kept[match or "none"] += 1
    os.replace(part_tmp, os.path.join(PARTS, fname + ".jsonl.gz"))
    return {"counts": dict(c), "business_type_all_rows": dict(btype_all),
            "business_type_of_individuals_first_screens": dict(btype_ind),
            "individual_basis_first_screens": dict(person_basis),
            "naics_kept": dict(naics_kept), "match_kept": dict(match_kept)}


# ------------------------------------------------------------------------------------------------ merge
def merge(meta, ctx):
    """Concatenate parts into loans.jsonl.gz, flagging individual (business type, shared name screen, second name
    screen), then build borrowers.jsonl.gz. Returns (loan count, borrower rows, final-table stats)."""
    loans_path = os.path.join(STAGE, "loans.jsonl.gz")
    parts = [os.path.join(PARTS, f["file"] + ".jsonl.gz") for f in meta["files"]]
    if all(os.path.exists(p) for p in parts):
        sources = parts
    elif os.path.exists(loans_path):
        sources = [loans_path]
    else:
        raise SystemExit("neither complete parts nor loans.jsonl.gz to merge")
    fin = {"individual_by_basis": collections.Counter(), "individual_by_business_type": collections.Counter(),
           "individual": 0,
           "by_match": collections.Counter(), "by_naics": collections.Counter(), "by_file": collections.Counter(),
           "sector": 0, "match_only": 0}
    tmp = loans_path + ".tmp"
    with gzip.open(tmp, "wt", encoding="utf-8") as out:
        for p in sources:
            with gzip.open(p, "rt", encoding="utf-8") as fh:
                for line in fh:
                    d = json.loads(line)
                    basis = d.get("individual_basis")
                    if not basis and (d["business_type"] or "").upper() in INDIVIDUAL_TYPES:
                        basis = "business_type"
                    if not basis or basis.startswith("ppp_"):
                        basis = ppp_person_basis(d["name"], ctx)
                    d["individual"] = 1 if basis else 0
                    d["individual_basis"] = basis
                    if basis:
                        fin["individual"] += 1
                        fin["individual_by_basis"][basis] += 1
                        fin["individual_by_business_type"][d["business_type"] or "(blank)"] += 1
                    out.write(json.dumps(d, separators=(",", ":")) + "\n")
                    fin["by_match"][d["match"] or "none"] += 1
                    fin["by_file"][d["source_file"]] += 1
                    if d["naics"]:
                        fin["by_naics"][d["naics"]] += 1
                    if d["in_sector"]:
                        fin["sector"] += 1
                    else:
                        fin["match_only"] += 1
    os.replace(tmp, loans_path)
    if sources is parts:
        for p in parts:
            os.remove(p)
    groups = {}
    n = 0
    with gzip.open(loans_path, "rt", encoding="utf-8") as fh:
        for line in fh:
            n += 1
            d = json.loads(line)
            k = (d["name_key"], d["zip5"])
            b = groups.get(k)
            if b is None:
                b = groups[k] = {"loans": 0, "amt": 0.0, "forg": 0.0, "jobs": None, "jobs1": None,
                                 "jobs2": None, "first": None, "last": None, "draws": set(), "sector": False,
                                 "match": None, "best": None, "latest": None, "naics": collections.Counter(),
                                 "ind": collections.Counter()}
            b["loans"] += 1
            b["amt"] += d["loan_amount"] or 0
            b["forg"] += d["forgiveness_amount"] or 0
            j = d["jobs_reported"]
            if j is not None:
                b["jobs"] = j if b["jobs"] is None else max(b["jobs"], j)
                if d["draw"] == "first":
                    b["jobs1"] = j if b["jobs1"] is None else max(b["jobs1"], j)
                elif d["draw"] == "second":
                    b["jobs2"] = j if b["jobs2"] is None else max(b["jobs2"], j)
            da = d["date_approved"]
            if da:
                b["first"] = da if b["first"] is None else min(b["first"], da)
                b["last"] = da if b["last"] is None else max(b["last"], da)
            if d["draw"]:
                b["draws"].add(d["draw"])
            b["sector"] = b["sector"] or d["in_sector"]
            if d["match"] and (b["match"] is None or MATCH_ORDER.index(d["match"]) < MATCH_ORDER.index(b["match"])):
                b["match"] = d["match"]
            if d["naics"]:
                b["naics"][d["naics"]] += 1
            if d.get("individual"):
                b["ind"][d["individual_basis"]] += 1
            rank = (j if j is not None else -1, da or "")
            if b["best"] is None or rank > b["best"][0]:
                b["best"] = (rank, d["name"], d["business_type"])
            if b["latest"] is None or (da or "") >= b["latest"][0]:
                b["latest"] = (da or "", d["street"], d["city"], d["state"], d["naics"])
    bpath = os.path.join(STAGE, "borrowers.jsonl.gz")
    rows = []
    with gzip.open(bpath + ".tmp", "wt", encoding="utf-8") as out:
        for (nk, z5), b in groups.items():
            latest = b["latest"]
            naics = latest[4] or (b["naics"].most_common(1)[0][0] if b["naics"] else None)
            r = {
                "name_key": nk, "zip5": z5, "name": b["best"][1], "street": latest[1], "city": latest[2],
                "state": latest[3], "country": "US", "naics": naics,
                "naics_all": sorted(b["naics"]) if len(b["naics"]) > 1 else None,
                "business_type": b["best"][2], "in_sector": b["sector"], "match": b["match"],
                "jobs_reported_max": b["jobs"], "jobs_reported_first_draw": b["jobs1"],
                "jobs_reported_second_draw": b["jobs2"], "loans": b["loans"],
                "loan_amount_total": round(b["amt"], 2), "forgiveness_amount_total": round(b["forg"], 2),
                "first_approval": b["first"], "last_approval": b["last"],
                "draws": "+".join(x for x in ("first", "second") if x in b["draws"]) or None,
                "individual": 1 if b["ind"] else 0,
                "individual_basis": b["ind"].most_common(1)[0][0] if b["ind"] else None,
                "year": int(b["last"][:4]) if b["last"] else None, "as_of": meta["source_as_of"],
            }
            out.write(json.dumps(r, separators=(",", ":")) + "\n")
            rows.append(r)
    os.replace(bpath + ".tmp", bpath)
    return n, rows, fin


def fmt_money(x):
    return int(round(x)) if x is not None else None


def write_web(rows, meta, retrieved):
    ranked = sorted((r for r in rows if r["in_sector"] and r["jobs_reported_max"] is not None),
                    key=lambda r: (-r["jobs_reported_max"], -r["loan_amount_total"], r["name"]))
    top = ranked[:WEB_TOP_N]
    out_rows = [[r["name"], r["city"], r["state"], r["zip5"], r["naics"], r["business_type"], r["jobs_reported_max"],
                 r["loans"], fmt_money(r["loan_amount_total"]), fmt_money(r["forgiveness_amount_total"]),
                 r["first_approval"], r["last_approval"], r["draws"], "yes" if r["match"] else "no",
                 r["individual"]] for r in top]
    n_ind = sum(1 for r in top if r["individual"])
    note = ("SBA Paycheck Protection Program (PPP) loans, 2020-2021, from SBA's PPP FOIA files (data as of %s). "
            "One row per borrower (normalised name + ZIP5). Rule: borrowers with a loan in the five ATL sectors by NAICS "
            "(aerospace manufacturing and parts, air transport and airport services, trucking, couriers, warehousing, "
            "freight arrangement, fuel wholesale and dealers, MRO and machinery repair, aircraft and equipment leasing, "
            "engineering and R&D), the %d with the most jobs reported (ties: larger total loan amount), of %d such "
            "borrowers with a jobs figure. jobs_reported_max is the largest number of employees the borrower reported "
            "on a PPP application in 2020 or 2021: a 2020-21 headcount, not a current one. PPP generally limited "
            "borrowers to 500 employees and no kept loan reports more than 500, so 500 is a ceiling. Amounts are US dollars (current approval amount "
            "and forgiveness paid, summed over the borrower's loans). draws: first (first-draw loan, 2020-21), second "
            "(second-draw loan, 2021). in_layer: yes when the name and ZIP5 or state match a company the layer "
            "already resolved. individual: 1 when the borrower is a person or sole proprietor (SBA business type Sole "
            "Proprietorship, Self-Employed Individuals, Independent Contractors or Qualified Joint-Venture (spouses), "
            "or a name that reads as a person's; rule in the provenance file), else 0; %d of these rows are 1. "
            "Names are as SBA published them; filter individual = 0 for organisations only." %
            (meta["source_as_of"], len(top), len(ranked), n_ind))
    web = {"dataset": DATASET, "title": "SBA Paycheck Protection Program loans (2020-21 headcount and loan size)",
           "source_url": PAGE_URL, "retrieved": retrieved, "source_as_of": meta["source_as_of"], "note": note,
           "cols": WEB_COLS, "rows": out_rows}
    with open(WEB_PATH, "w") as f:
        json.dump(web, f, separators=(",", ":"))
    return len(top), len(ranked), n_ind


FIELD_DOC = {
    "loan_number": "SBA loan number (LoanNumber), unique per loan",
    "name": "borrower name as published (BorrowerName)",
    "name_key": "resolve.nm(name): ASCII, upper case, & -> AND, punctuation out, leading THE and trailing legal forms out",
    "street": "borrower street address (BorrowerAddress)",
    "city": "borrower city (BorrowerCity; ProjectCity when blank)",
    "state": "borrower state, 2 letters (BorrowerState; ProjectState when blank)",
    "zip5": "first five digits of BorrowerZip (ProjectZip when blank)",
    "country": "always US (a US federal programme)",
    "naics": "6-digit NAICS code the borrower gave (NAICSCode); null when blank or not 6 digits",
    "in_sector": "true when naics is a sector NAICS (see filters)",
    "match": "first entity key the row matches: name_zip5 or name_state (PPP has no UEI, DOT or CAGE); null when kept by sector only",
    "business_type": "SBA business type description (BusinessType), e.g. Corporation, Limited  Liability Company(LLC), Subchapter S Corporation, Non-Profit Organization",
    "business_age": "BusinessAgeDescription, e.g. 'Existing or more than 2 years old'",
    "nonprofit": "true when NonProfit is Y (business type is a non-profit or 501(c))",
    "franchise_name": "FranchiseName, when the borrower is a franchise outlet",
    "date_approved": "loan approval (funded) date, ISO (DateApproved)",
    "year": "calendar year of date_approved",
    "draw": "first (ProcessingMethod PPP, first-draw loan) or second (PPS, second-draw loan)",
    "processing_method": "ProcessingMethod as published (PPP or PPS)",
    "initial_approval_amount": "approved amount at origination, US dollars (InitialApprovalAmount)",
    "loan_amount": "current approved amount, US dollars (CurrentApprovalAmount)",
    "undisbursed_amount": "approved but not disbursed, US dollars (UndisbursedAmount)",
    "payroll_proceed": "amount the lender recorded for payroll use at origination, US dollars (PAYROLL_PROCEED)",
    "term_months": "loan maturity in months (Term)",
    "jobs_reported": "number of employees the borrower reported on the application (JobsReported): a 2020-21 headcount, self-reported",
    "loan_status": "LoanStatus as published: Paid in Full, Charged Off, or 'Exemption 4' (disbursed, status withheld under FOIA exemption 4)",
    "loan_status_date": "date of loan_status, ISO (LoanStatusDate); blank when the status is withheld",
    "forgiveness_amount": "forgiveness paid, US dollars (ForgivenessAmount)",
    "forgiveness_date": "forgiveness paid date, ISO (ForgivenessDate)",
    "lender_name": "originating lender name (OriginatingLender)",
    "servicing_lender_name": "servicing lender name (ServicingLenderName)",
    "project_state": "ProjectState (state of the project, 2 letters)",
    "project_zip5": "first five digits of ProjectZip",
    "rural_urban": "RuralUrbanIndicator (R or U)",
    "hubzone": "HubzoneIndicator (Y or N)",
    "lmi": "LMIIndicator, low-and-moderate-income area (Y or N)",
    "individual": "1 when the borrower is a person or sole proprietor (person_rule), else 0; derived, not in the source",
    "individual_basis": "why individual is 1: business_type, name_<shared screen reason>, name_dba_head_<reason> or ppp_<second screen reason>; null when 0",
    "as_of": "data as-of date of the release, from the file name stamp (240930 = 2024-09-30)",
    "source_file": "the PPP FOIA CSV the row came from",
}
BORROWER_DOC = {
    "name_key": "resolve.nm(name); with zip5 the grouping key",
    "zip5": "borrower ZIP5; with name_key the grouping key",
    "name": "published name on the loan with the most jobs reported (ties: latest approval)",
    "street": "street on the latest loan", "city": "city on the latest loan", "state": "state on the latest loan",
    "country": "always US",
    "naics": "NAICS on the latest loan (most frequent when the latest has none)",
    "naics_all": "all distinct NAICS codes on the borrower's loans when more than one, else null",
    "business_type": "business type on the loan with the most jobs reported",
    "in_sector": "true when any loan carries a sector NAICS",
    "match": "best entity key any loan matches (name_zip5 before name_state), else null",
    "jobs_reported_max": "largest JobsReported on any of the borrower's loans: a 2020-21 headcount",
    "jobs_reported_first_draw": "largest JobsReported on a first-draw loan",
    "jobs_reported_second_draw": "largest JobsReported on a second-draw loan",
    "loans": "number of kept loans", "loan_amount_total": "sum of loan_amount (current approval), US dollars",
    "forgiveness_amount_total": "sum of forgiveness_amount, US dollars",
    "first_approval": "earliest date_approved, ISO", "last_approval": "latest date_approved, ISO",
    "draws": "first, second or first+second", "year": "calendar year of last_approval",
    "individual": "1 when any of the borrower's loans has individual 1, else 0",
    "individual_basis": "most frequent individual_basis among the borrower's flagged loans; null when individual is 0",
    "as_of": "data as-of date of the release",
}


def http_date_iso(v):
    """'Fri, 26 Jun 2026 21:39:45 GMT' -> '2026-06-26' (None when absent or unparseable)."""
    try:
        return email.utils.parsedate_to_datetime(v).date().isoformat() if v else None
    except (TypeError, ValueError):
        return None


def write_prov(meta, retrieved, n_loans, borrowers, web_n, web_pool, web_ind, keys_built, fin):
    tot = collections.Counter()
    btype_all = collections.Counter()
    for f in meta["files"]:
        st = f["stats"]
        tot.update(st["counts"])
        btype_all.update(st["business_type_all_rows"])
    b_ind = sum(1 for r in borrowers if r["individual"])
    b_match = collections.Counter(r["match"] or "none" for r in borrowers)
    b_sector = sum(1 for r in borrowers if r["in_sector"])
    sources = [{"url": f["url"], "file": f["file"], "retrieved": f["retrieved"], "bytes": f["bytes"], "sha256": f["sha256"],
                "source_as_of": f["source_as_of"], "last_modified": http_date_iso(f.get("last_modified")),
                "rows_source": f["stats"]["counts"].get("rows_source", 0),
                "rows_kept": fin["by_file"].get(f["file"], 0)} for f in meta["files"]]
    if meta.get("dictionary"):
        sources.append(meta["dictionary"])
    prov = {
        "dataset": DATASET,
        "title": "SBA Paycheck Protection Program (PPP) loan-level FOIA data: sector and resolved-company loans",
        "publisher": "U.S. Small Business Administration",
        "source_url": PAGE_URL,
        "sources": sources,
        "licence": "U.S. Government Works: the dataset page states 'License: U.S. Government Works' (" + PAGE_URL + "). No key or login.",
        "refresh": "Static. The programme closed in 2021; the dataset page says 'Frequency: Irregular' and 'Last modified October 21, 2024'. "
                   "This release is the files stamped 240930 (data as of 2024-09-30). Re-run the script if SBA posts a new stamp.",
        "filters": "Every row of all 13 CSV files is read. A row is a candidate when its NAICS is a sector NAICS (prefixes "
                   + ", ".join(SECTOR_PREFIX) + "; exact codes " + ", ".join(sorted(SECTOR_EXACT)) + ") or when resolve.nm("
                   "BorrowerName) with the ZIP5 (name_zip5) or the 2-letter state (name_state) is a key of an entity the layer "
                   "already resolved (<cache>/entity_keys.json.gz built " + str(keys_built) + "). BorrowerState/BorrowerZip "
                   "fall back to ProjectState/ProjectZip when blank. Every candidate with a borrower name is staged as "
                   "published, sole proprietors and individuals included, and flagged individual (person_rule); candidates "
                   "whose name is blank or redacted are counted and not staged. Race, Ethnicity, Gender and Veteran columns are never "
                   "read into the output, and neither are proceeds other than payroll.",
        "person_rule": "Rows are kept and flagged, never dropped or blanked: every staged loan and borrower carries "
                       "individual (0/1) and individual_basis (the reason). A row is individual 1 when (1) BusinessType is Sole Proprietorship, "
                       "Self-Employed Individuals, Independent Contractors or Qualified Joint-Venture (spouses); or (2) the "
                       "borrower name, or its part before a 'dba'/'aka'/'fka'/'t/a', reads as a person's name under the shared "
                       "screen sam_fpds_entities.person_name_basis (letters only, 2-4 words, no business word or legal form, "
                       "and a middle initial or common given names counted from FAA registry individual registrants); this is "
                       "how Single Member LLC and every other business type is screened; or (3) a second screen built from PPP "
                       "itself: the name (or its part before a 'dba') is two or three plain words with no business word "
                       "(shared list plus trade words such as HAULING, TOWING, REPAIR, CARGO), and either the first a known given name and "
                       "the last a known surname, or written 'SURNAME, GIVEN', or the last a surname seen at least 5 times "
                       "and the first (3+ letters) a word that never appears in a business name. Known given names and "
                       "surnames are words that start (end) the names of PPP borrowers typed as individuals (the four types "
                       "above) at least twice and at least as often as they appear anywhere in names holding a business "
                       "word (%d given names, %d surnames this run; the word lists hold counts only, "
                       "<cache>/stage/sba_ppp/name_words.json). individual_basis is business_type, name_<reason> or "
                       "name_dba_head_<reason> (shared screen), or ppp_<reason> (second screen). A borrower is individual 1 "
                       "when any of its loans is. Name, street, city, ZIP and business type stay as published; narrow a "
                       "list to organisations with individual = 0." % (meta["second_screen_words"]["given"],
                                                                         meta["second_screen_words"]["surnames"]),
        "person_rows_dropped": 0,
        "individual_rows_by_basis": dict(sorted(fin["individual_by_basis"].items())),
        "individual_rows_by_business_type": dict(fin["individual_by_business_type"].most_common()),
        "blank_or_redacted_name_rows_dropped": tot.get("dropped_blank_or_redacted_name", 0),
        "tables": {
            "loans": {
                "rows_source": tot.get("rows_source", 0),
                "rows_candidate": tot.get("rows_candidate", 0),
                "rows_candidate_sector": tot.get("rows_candidate_sector", 0),
                "rows_kept": n_loans,
                "rows_kept_sector": fin["sector"],
                "rows_kept_match_only": fin["match_only"],
                "individual_rows": fin["individual"],
                "rows_kept_by_match": dict(fin["by_match"]),
                "rows_kept_by_naics": dict(sorted(fin["by_naics"].items())),
                "business_type_all_source_rows": dict(btype_all.most_common()),
                "fields": FIELD_DOC,
            },
            "borrowers": {
                "rows_source": n_loans,
                "rows_kept": len(borrowers),
                "rows_in_sector": b_sector,
                "individual_rows": b_ind,
                "rows_by_match": dict(b_match),
                "grouping_rule": "one row per (name_key, zip5) over kept loans; a renamed company or a different ZIP stays separate",
                "fields": BORROWER_DOC,
            },
        },
        "web": {"rows": web_n, "pool": web_pool, "individual_rows": web_ind,
                "rule": "in-sector borrowers with a jobs figure, individuals included, top %d by jobs_reported_max "
                "(ties: larger loan_amount_total, then name); no identifiers beyond name, city, state, ZIP5; in_layer "
                "says whether the borrower matches a resolved company; individual flags persons and sole proprietors"
                % WEB_TOP_N},
        "keys": ["name", "name_key", "street", "city", "state", "zip5", "naics", "match (name_zip5 / name_state)"],
        "gaps": [
            "Includes sole proprietors and individual registrants as published: names, streets, cities and ZIPs of "
            "people who borrowed (sole proprietors, self-employed, independent contractors, spouses' joint ventures, "
            "and owner-named borrowers of other business types) are staged and shown as SBA released them, flagged "
            "individual = 1 (%d loans, %d borrowers, %d web rows). Filter individual = 0 for organisations only."
            % (fin["individual"], b_ind, web_ind),
            "No EIN, UEI, CAGE, DUNS or DOT number in the public file: joins are by normalised name + ZIP5 or + state only.",
            "Kept loans were approved 2020-04-03 to 2021-07-19; firms formed later are absent and jobs_reported is a 2020-21 "
            "self-reported headcount (the borrower's employees on the application), not current size.",
            "jobs_reported is self-reported and unverified; some borrowers reported 0 or left it blank.",
            "LoanStatus 'Exemption 4' means the loan is disbursed but its status is withheld under FOIA exemption 4.",
            "The person-name screen is a rule, not a register: a company with a bare two- or three-word name made of common "
            "given names and surnames can be flagged individual, and an individual with an unusual name filed as a "
            "corporation or LLC can be left unflagged.",
            "Name keys that are generic (e.g. a bare place or trade word) can match a resolved entity in the same ZIP or "
            "state by coincidence; match is a candidate key, not a confirmed link.",
            "Borrower grouping cannot join a company's loans filed under different names or ZIPs.",
            "The up_to_150k files hold most individuals; only their sector or resolved-company candidates are staged.",
            "A person's name followed by a legal form (FIRST LAST LLC, FIRST LAST INC) is treated as a business, as the "
            "shared screen does: individual is 0 for such borrowers.",
            "Rows kept only because they match a resolved company (not a sector NAICS) are staged for entity joins but "
            "left out of the web file.",
        ],
        "script": "data/public/fetch/sba_ppp.py",
    }
    with open(PROV_PATH, "w") as f:
        json.dump(prov, f, indent=1)
    return prov


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--retrieved", default=dt.date.today().isoformat())
    ap.add_argument("--only-merge", action="store_true",
                    help="skip downloads; re-flag loans.jsonl.gz and rebuild borrowers, web and provenance")
    ap.add_argument("--keep-raw", action="store_true",
                    help="keep the raw CSVs (gzip) under <cache>/raw/sba_ppp/ after parsing")
    a = ap.parse_args()
    for d in (RAW, STAGE, PARTS):
        os.makedirs(d, exist_ok=True)
    meta_path = os.path.join(STAGE, "fetch_meta.json")
    words_path = os.path.join(STAGE, "name_words.json")
    keys, keys_built = load_keys()
    log("entity keys loaded: " + ", ".join("%s=%d" % (k, len(v)) for k, v in keys.items()))
    if a.only_merge:
        meta = json.load(open(meta_path))
        tok = {k: collections.Counter(v) for k, v in json.load(open(words_path)).items()}
    else:
        csvs, dict_url = discover()
        log("%d CSV links found" % len(csvs))
        given, surnames = person_screen.load_given_names(FAA_AIRCRAFT)
        log("shared name screen: %d given names, %d surnames" % (len(given), len(surnames)))
        tok = {"ind_first": collections.Counter(), "ind_last": collections.Counter(), "biz_any": collections.Counter()}
        files = []
        prev = {}
        if os.path.exists(meta_path):
            prev = {f["file"]: f for f in json.load(open(meta_path)).get("files", [])}
        for url in csvs:
            fname = url.rsplit("/", 1)[1]
            raw = os.path.join(RAW, fname + ".gz")
            t0 = time.time()
            old = prev.get(fname)
            reuse = False
            if old and os.path.exists(raw):
                nbytes, sha = sha_of(raw)
                reuse = (nbytes, sha) == (old["bytes"], old["sha256"])
                log("raw on disk for %s: %s" % (fname, "sha256 matches, reused" if reuse else "sha256 differs, re-download"))
            if reuse:
                lm = old.get("last_modified")
            else:
                nbytes, sha, lm = download(url, raw)
                log("downloaded %s: %d bytes in %.0fs" % (fname, nbytes, time.time() - t0))
            t0 = time.time()
            try:
                stats = parse_file(raw, fname, keys, given, surnames, tok)
            finally:
                if not a.keep_raw:
                    os.remove(raw)
            log("parsed %s in %.0fs: %s" % (fname, time.time() - t0, json.dumps(stats["counts"])))
            files.append({"url": url, "file": fname, "retrieved": a.retrieved, "bytes": nbytes, "sha256": sha,
                          "source_as_of": asof_from_name(fname), "last_modified": lm, "stats": stats})
        dictionary = None
        if dict_url:
            b = http_get(dict_url).read()
            dictionary = {"url": dict_url, "file": dict_url.rsplit("/", 1)[1], "retrieved": a.retrieved, "bytes": len(b),
                          "sha256": hashlib.sha256(b).hexdigest(), "source_as_of": None}
        asofs = sorted(set(f["source_as_of"] for f in files if f["source_as_of"]))
        meta = {"files": files, "dictionary": dictionary, "source_as_of": asofs[0] if asofs else None,
                "retrieved": a.retrieved}
        with open(meta_path, "w") as f:
            json.dump(meta, f, indent=1)
        # word counts only (no names)
        with open(words_path, "w") as f:
            json.dump({k: dict(v) for k, v in tok.items()}, f)
    ctx = known_words(tok)
    meta["second_screen_words"] = {"given": len(ctx["given"]), "surnames": len(ctx["sur"]), "surnames_5": len(ctx["sur5"])}
    log("second name screen: %s" % json.dumps(meta["second_screen_words"]))
    n_loans, borrowers, fin = merge(meta, ctx)
    for k in ("second_screen_dropped_by_basis", "second_screen_dropped_by_business_type"):
        meta.pop(k, None)
    with open(meta_path, "w") as f:
        json.dump(meta, f, indent=1)
    log("merged %d loans into %d borrowers; individual loans %d, borrowers %d" % (
        n_loans, len(borrowers), fin["individual"], sum(1 for r in borrowers if r["individual"])))
    web_n, pool, web_ind = write_web(borrowers, meta, meta.get("retrieved", a.retrieved))
    write_prov(meta, meta.get("retrieved", a.retrieved), n_loans, borrowers, web_n, pool, web_ind, keys_built, fin)
    if os.path.isdir(PARTS) and not os.listdir(PARTS):
        os.rmdir(PARTS)
    log("web rows %d of %d (%d individual); done" % (web_n, pool, web_ind))


if __name__ == "__main__":
    main()
