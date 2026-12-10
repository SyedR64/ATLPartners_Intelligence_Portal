#!/usr/bin/env python3
"""treasury_psp: U.S. Treasury Payroll Support Program (PSP1, PSP2, PSP3) recipient files for air carriers and
aviation contractors.

Source
    U.S. Department of the Treasury, Office of Capital Access. One public page per round, each with one CSV link
    and a "data current as of" stamp:
      PSP1 (CARES Act)            https://home.treasury.gov/policy-issues/coronavirus/assisting-american-industry/payroll-support-program-payments
      PSP2 (Consolidated Approp.) https://home.treasury.gov/policy-issues/coronavirus/assisting-american-industry/payroll-support-program-extension-payments
      PSP3 (American Rescue Plan) https://home.treasury.gov/policy-issues/coronavirus/assistance-for-american-industry/payroll-support-program/psp3
    The script reads each page, takes the /system/files/136/PSP<n>-*.csv link and the as-of stamp, and downloads the
    CSV. The PSP1 guidelines PDF (award sizing rule) is downloaded and hashed as a documentation source.
    No key, login or token. Licence: U.S. Government work (public domain).

Filters
    Every row of the three files is read. Kept: every recipient or applicant row, whatever the award, including
    individuals and sole proprietors as published. Dropped:
      * the PSP3 placeholder row whose name and city read TEST (not a business);
      * rows whose name is blank.
    Each row carries individual (0/1) and individual_basis: individual = 1 when the name (before any D/B/A) reads as a
    person's name under the shared screen sam_fpds_entities.person_name_basis (given names and surnames counted from
    the FAA registry stage table). Filter individual = 0 for organisations only.
    No sector filter: every row is an aviation carrier or aviation contractor (the programme's own eligibility).

Outputs
    stage  <stage-dir>/recipients.jsonl.gz   one row per programme x participant (fields in provenance)
    stage  <stage-dir>/companies.jsonl.gz    one row per name_key + state with PSP1/PSP2/PSP3 award totals
    web    data/public/web/treasury_psp.json all companies, largest total payroll support first, with individual
    prov   data/public/provenance/treasury_psp.json
    Raw files go to <raw-dir> (CSV and HTML pages gzip-compressed as written, <file>.gz; sha256 and bytes in
    provenance are of the uncompressed bytes served) and are deleted after staging unless --keep-raw is given.

Usage
    python3 data/public/fetch/treasury_psp.py [--raw-dir DIR] [--stage-dir DIR] [--retrieved YYYY-MM-DD] [--keep-raw]
"""
import argparse
import collections
import csv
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
import urllib.request

DATASET = "treasury_psp"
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
BASE = "https://home.treasury.gov"
PAGES = {
    "PSP1": BASE + "/policy-issues/coronavirus/assisting-american-industry/payroll-support-program-payments",
    "PSP2": BASE + "/policy-issues/coronavirus/assisting-american-industry/payroll-support-program-extension-payments",
    "PSP3": BASE + "/policy-issues/coronavirus/assistance-for-american-industry/payroll-support-program/psp3",
}
LAW = {"PSP1": "CARES Act (2020), Division A, Title IV, Subtitle B",
       "PSP2": "Consolidated Appropriations Act, 2021 (PSP Extension Law)",
       "PSP3": "American Rescue Plan Act of 2021"}
DOC_URL = BASE + "/system/files/136/Payroll-Support-Procedures-Form-FINAL.pdf"
PROGRAMS_PAGE = BASE + "/policy-issues/coronavirus/assistance-for-american-industry/airline-and-national-security-relief-programs"
MIN_GAP_S = 1.0
TYPE_MAP = {"PASSENGER CARRIERS": "passenger_air_carrier", "PASSENGER CARRIER": "passenger_air_carrier",
            "CARGO CARRIERS": "cargo_air_carrier", "CARGO CARRIER": "cargo_air_carrier",
            "CONTRACTORS": "contractor", "CONTRACTOR": "contractor"}
TYPE_LABEL = {"passenger_air_carrier": "Passenger air carrier", "cargo_air_carrier": "Cargo air carrier",
              "contractor": "Contractor"}
DBA_RE = re.compile(r"\s+(?:D\s*/\s*B\s*/\s*A|DBA|D\.B\.A\.?)\s+", re.I)

sys.path.insert(0, FETCH_DIR)
import resolve  # noqa: E402  (imports build_db; standard library only)
import sam_fpds_entities as sfe  # noqa: E402

_last = [0.0]


def log(msg):
    print("[treasury_psp] " + msg, file=sys.stderr, flush=True)


def http_get(url, tries=4, timeout=120):
    """GET with the plain client name, <= 1 request per second, retries on network errors. Returns (bytes, headers)."""
    for i in range(tries):
        wait = MIN_GAP_S - (time.time() - _last[0])
        if wait > 0:
            time.sleep(wait)
        _last[0] = time.time()
        try:
            req = urllib.request.Request(url, headers={"User-Agent": UA})
            with urllib.request.urlopen(req, timeout=timeout) as r:
                return r.read(), dict(r.headers)
        except Exception as e:  # noqa: BLE001
            log("GET failed (%d/%d) %s: %s" % (i + 1, tries, url, e))
            if i == tries - 1:
                raise
            time.sleep(3 * (i + 1))


def page_text(raw_html):
    t = raw_html.decode("utf-8", "replace")
    m = re.search(r"<main.*?</main>", t, re.S)
    t = m.group(0) if m else t
    t = re.sub(r"<script.*?</script>|<style.*?</style>", " ", t, flags=re.S)
    return re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", " ", t))).strip()


def us_date(v):
    v = (v or "").strip()
    m = re.match(r"^(\d{1,2})/(\d{1,2})/(\d{4})$", v)
    return "%s-%02d-%02d" % (m.group(3), int(m.group(1)), int(m.group(2))) if m else None


def discover(prog, raw_dir):
    """Read the round's page: CSV link and 'data current as of' stamp. Saves the page to raw_dir."""
    body, _ = http_get(PAGES[prog])
    with gzip.open(os.path.join(raw_dir, prog + "_page.html.gz"), "wb") as f:
        f.write(body)
    t = body.decode("utf-8", "replace")
    links = sorted(set(re.findall(r'href="?(/system/files/136/(PSP%s[^"\s>]*\.csv))' % prog[-1], t)))
    if len(links) != 1:
        raise SystemExit("%s: expected one PSP CSV link on %s, found %s" % (prog, PAGES[prog], links))
    txt = page_text(body)
    m = re.search(r"(?i)data current as of\s*(\d{1,2}/\d{1,2}/\d{4})", txt)
    as_of = us_date(m.group(1)) if m else None
    return BASE + links[0][0], links[0][1], as_of, txt


def download(url, dest):
    """Fetch url to dest (gzip-compressed when dest ends .gz). Returns (bytes, sha256, Last-Modified date) of the
    uncompressed bytes served."""
    body, hdr = http_get(url, timeout=300)
    with (gzip.open(dest, "wb") if dest.endswith(".gz") else open(dest, "wb")) as f:
        f.write(body)
    lm = hdr.get("Last-Modified") or hdr.get("last-modified")
    posted = None
    if lm:
        try:
            posted = dt.datetime.strptime(lm, "%a, %d %b %Y %H:%M:%S GMT").date().isoformat()
        except ValueError:
            posted = None
    return len(body), hashlib.sha256(body).hexdigest(), posted


def decode(b):
    """PSP1 is UTF-8; PSP2/PSP3 carry Windows-1252 bytes (non-breaking spaces before footnote numbers, an en dash)."""
    for enc in ("utf-8-sig", "cp1252", "latin-1"):
        try:
            return b.decode(enc), enc
        except UnicodeDecodeError:
            continue
    return b.decode("latin-1", "replace"), "latin-1"


def clean_header(h):
    h = (h or "").replace("\xa0", " ").strip()
    h = re.sub(r"\s*\d+$", "", h)          # trailing footnote number
    return re.sub(r"\s+", " ", h).replace("/ ", "/")


def money(v):
    v = (v or "").strip().replace("$", "").replace(",", "").strip()
    if not v or v.upper() in ("N/A", "NA", "-"):
        return None
    try:
        x = float(v)
    except ValueError:
        return None
    return int(x) if x.is_integer() else round(x, 2)


def text(v):
    v = re.sub(r"\s+", " ", (v or "").replace("\xa0", " ")).strip()
    return v or None


def strip_footnote(name):
    """'ALASKA AIRLINES INC.8' -> 'ALASKA AIRLINES INC.': a single footnote digit glued to the last word.
    Only applied when the digit follows a period or a letter directly (no space)."""
    m = re.match(r"^(.*[A-Za-z.])([1-9])$", name or "")
    return (m.group(1), True) if m else (name, False)


def split_dba(name):
    parts = DBA_RE.split(name or "", maxsplit=1)
    if len(parts) == 2:
        return parts[0].strip(" ,"), parts[1].strip(" ,") or None
    return name, None


def is_test_row(name, city):
    return bool(re.fullmatch(r"(?:\s*TEST\s*)+", city or "", re.I)) or bool(re.search(r"\bTEST TEST\b", name or "", re.I))


def parse(prog, path, as_of):
    with (gzip.open(path, "rb") if path.endswith(".gz") else open(path, "rb")) as f:
        raw = f.read()
    t, enc = decode(raw)
    rows = list(csv.reader(io.StringIO(t)))
    hdr = [clean_header(h) for h in rows[0]]
    idx = {h: i for i, h in enumerate(hdr) if h}

    def col(r, *names):
        for n in names:
            if n in idx and idx[n] < len(r):
                return r[idx[n]]
        return None

    out = []
    for r in rows[1:]:
        if not any(x.strip() for x in r):
            continue
        out.append({
            "type_src": text(col(r, "Participant Type", "Applicant/Participant Type")),
            "name_src": text(col(r, "Participant", "Applicant/Participant", "Applicant/ Participant")),
            "city": text(col(r, "City")),
            "state": text(col(r, "State")),
            "application_date": us_date(col(r, "Application Date")),
            "agreement_date": us_date(col(r, "Agreement Date")),
            "award_usd": money(col(r, "Total Payroll Support", "Payroll Support")),
            "note_principal_usd": money(col(r, "Total Note Principal Amount", "Anticipated Note Principal")),
            "warrants": money(col(r, "Total Number of Warrants", "Anticipated Number of Warrant Shares")),
            "warrant_exercise_price_usd": money(col(r, "Warrant Exercise Price")),
        })
    return out, hdr, enc, len(rows) - 1


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--raw-dir", default=DEFAULT_RAW)
    ap.add_argument("--stage-dir", default=DEFAULT_STAGE)
    ap.add_argument("--retrieved", default=dt.date.today().isoformat())
    ap.add_argument("--keep-raw", action="store_true")
    a = ap.parse_args()
    os.makedirs(a.raw_dir, exist_ok=True)
    os.makedirs(a.stage_dir, exist_ok=True)

    keys = json.load(gzip.open(ENTITY_KEYS)) if os.path.exists(ENTITY_KEYS) else {}
    name_state = set(keys.get("name_state", []))
    keys_built = keys.get("built")
    given, surnames = sfe.load_given_names(FAA_AIRCRAFT)
    log("entity name_state keys: %d; given names %d, surnames %d" % (len(name_state), len(given), len(surnames)))

    sources, recs, per_prog = [], [], {}
    drops = collections.Counter()
    person_reasons = collections.Counter()
    footnote_fixed = 0
    page_texts = {}
    for prog in ("PSP1", "PSP2", "PSP3"):
        url, fname, as_of, ptxt = discover(prog, a.raw_dir)
        page_texts[prog] = ptxt
        dest = os.path.join(a.raw_dir, fname + ".gz")
        nbytes, sha, posted = download(url, dest)
        rows, hdr, enc, n_src = parse(prog, dest, as_of)
        log("%s: %s %d bytes, %d rows, encoding %s, data current as of %s" % (prog, fname, nbytes, n_src, enc, as_of))
        sources.append({"url": url, "file": fname, "retrieved": a.retrieved, "bytes": nbytes, "sha256": sha,
                        "source_as_of": as_of, "page": PAGES[prog], "file_posted": posted, "encoding": enc,
                        "columns": [h for h in hdr if h]})
        kept = 0
        n_ind = 0
        types = collections.Counter()
        for r in rows:
            name_pub = r["name_src"]
            if not name_pub or re.fullmatch(r"[\W_]*(REDACTED|WITHHELD|N/?A)?[\W_]*", name_pub, re.I):
                drops["blank_or_redacted_name"] += 1
                continue
            if is_test_row(name_pub, r["city"]):
                drops["test_placeholder_row"] += 1
                continue
            name_pub, fixed = strip_footnote(name_pub)
            footnote_fixed += fixed
            legal, dba = split_dba(name_pub)
            basis = sfe.person_name_basis(legal, given, surnames)
            if basis:
                person_reasons[basis] += 1
                n_ind += 1
            rtype = TYPE_MAP.get((r["type_src"] or "").upper())
            types[rtype] += 1
            nk = resolve.nm(legal)
            st = (r["state"] or "").upper() or None
            match = None
            if nk and st and (nk + "|" + st) in name_state:
                match = "name_state"
            elif dba and st and resolve.nm(dba) and (resolve.nm(dba) + "|" + st) in name_state:
                match = "name_state"
            agreed = r["agreement_date"] is not None
            recs.append({
                "program": prog,
                "name": legal,
                "dba": dba,
                "name_published": name_pub,
                "name_key": nk,
                "city": r["city"],
                "state": st,
                "country": "US",
                "recipient_type": rtype,
                "recipient_type_source": r["type_src"],
                "status": "agreement" if agreed else "applicant_no_agreement",
                "application_date": r["application_date"],
                "agreement_date": r["agreement_date"],
                "year": int(r["agreement_date"][:4]) if agreed else None,
                "award_usd": r["award_usd"],
                "note_principal_usd": r["note_principal_usd"],
                "note_principal_basis": ("anticipated" if prog == "PSP3" else "total") if r["note_principal_usd"] is not None else None,
                "warrants": r["warrants"],
                "warrant_exercise_price_usd": r["warrant_exercise_price_usd"],
                "as_of": as_of,
                "match": match,
                "source_file": fname,
                "individual": 1 if basis else 0,
                "individual_basis": ("name_" + basis) if basis else None,
            })
            kept += 1
        per_prog[prog] = {"rows_source": n_src, "rows_kept": kept, "individual_rows": n_ind, "by_type": dict(types)}

    # documentation source: PSP1 guidelines (award sizing rule)
    doc_dest = os.path.join(a.raw_dir, os.path.basename(DOC_URL))
    dbytes, dsha, dposted = download(DOC_URL, doc_dest)
    sources.append({"url": DOC_URL, "file": os.path.basename(DOC_URL), "retrieved": a.retrieved, "bytes": dbytes,
                    "sha256": dsha, "source_as_of": "2020-03-30", "page": PROGRAMS_PAGE, "file_posted": dposted,
                    "note": "PSP1 Guidelines and Application Procedures (3/30/20); documentation only, no rows. "
                            "source_as_of is the date Treasury lists for this document."})

    # sanity check on the page text the sizing note relies on
    if "April 1, 2019" not in " ".join(page_texts.values()):
        log("note: round pages do not repeat the 2019 sizing period; it is quoted from the guidelines PDF")

    # ---------------------------------------------------------------- companies rollup (name_key + state)
    comp = collections.OrderedDict()
    for r in sorted(recs, key=lambda x: (x["name_key"] or "", x["state"] or "", x["program"])):
        k = (r["name_key"], r["state"])
        c = comp.get(k)
        if c is None:
            c = comp[k] = {"name": r["name"], "dba": r["dba"], "name_key": r["name_key"], "city": r["city"],
                           "state": r["state"], "country": "US", "recipient_types": [],
                           "psp1_usd": None, "psp2_usd": None, "psp3_usd": None, "total_usd": 0,
                           "programs": [], "first_agreement_date": None, "as_of": None, "match": None,
                           "individual": 0, "individual_basis": None}
        if r["recipient_type"] and r["recipient_type"] not in c["recipient_types"]:
            c["recipient_types"].append(r["recipient_type"])
        f = r["program"].lower() + "_usd"
        if r["award_usd"] is not None:
            c[f] = (c[f] or 0) + r["award_usd"]
            c["total_usd"] += r["award_usd"]
        if r["program"] not in c["programs"]:
            c["programs"].append(r["program"])
        if r["agreement_date"] and (c["first_agreement_date"] is None or r["agreement_date"] < c["first_agreement_date"]):
            c["first_agreement_date"] = r["agreement_date"]
        if r["as_of"] and (c["as_of"] is None or r["as_of"] > c["as_of"]):
            c["as_of"] = r["as_of"]
        if r["program"] == "PSP3" or c["city"] is None:
            c["city"] = r["city"] or c["city"]       # latest round's published city
            c["name"], c["dba"] = r["name"], r["dba"]
        c["match"] = c["match"] or r["match"]
        if r["individual"]:
            c["individual"] = 1
            c["individual_basis"] = c["individual_basis"] or r["individual_basis"]
    companies = list(comp.values())

    # ---------------------------------------------------------------- write stage
    def write_jsonl(name, rows):
        p = os.path.join(a.stage_dir, name)
        with gzip.open(p, "wt", encoding="utf-8") as g:
            for row in rows:
                g.write(json.dumps(row, ensure_ascii=False, separators=(",", ":")) + "\n")
        return p

    write_jsonl("recipients.jsonl.gz", recs)
    write_jsonl("companies.jsonl.gz", companies)
    log("staged %d recipient rows, %d companies" % (len(recs), len(companies)))

    match_rec = collections.Counter(r["match"] for r in recs)
    match_comp = collections.Counter(c["match"] for c in companies)

    # ---------------------------------------------------------------- web file
    as_ofs = sorted(s["source_as_of"] for s in sources[:3] if s["source_as_of"])
    web_cols = ["name", "city", "state", "recipient_type", "psp1_usd", "psp2_usd", "psp3_usd", "total_usd",
                "first_agreement_date", "individual"]
    web_rows = []
    for c in sorted(companies, key=lambda x: (-(x["total_usd"] or 0), x["name"] or "")):
        web_rows.append([c["name"], c["city"], c["state"],
                         ", ".join(TYPE_LABEL.get(t, t) for t in c["recipient_types"]),
                         c["psp1_usd"], c["psp2_usd"], c["psp3_usd"], c["total_usd"], c["first_agreement_date"],
                         c["individual"]])
    web = {
        "dataset": DATASET,
        "title": "Treasury Payroll Support Program awards (PSP1, PSP2, PSP3) to air carriers and aviation contractors",
        "source_url": PAGES["PSP1"],
        "retrieved": a.retrieved,
        "source_as_of": as_ofs[0] if as_ofs else None,
        "note": ("Every PSP company in Treasury's three recipient files (one placeholder row removed), one row per "
                 "company name and state, largest total payroll support first. Participants named as individuals or "
                 "sole proprietors are included as published and marked individual = 1 (filter individual = 0 for "
                 "organisations only). Amounts are "
                 "payroll support in USD as published (notes and warrants not included). PSP1 awards were sized from "
                 "April-September 2019 employee pay and benefits (Treasury PSP1 guidelines); PSP2 and PSP3 mostly "
                 "repeat or scale the PSP1 amount. Awards could be cut pro rata, and Treasury sometimes lists one "
                 "parent or affiliate for a group. Blank = not in that round or no award. Data current as of: "
                 + ", ".join("%s %s" % (s["file"].split("-")[0], s["source_as_of"]) for s in sources[:3]) + "."),
        "cols": web_cols,
        "rows": web_rows,
    }
    os.makedirs(os.path.dirname(WEB_PATH), exist_ok=True)
    with open(WEB_PATH, "w", encoding="utf-8") as f:
        json.dump(web, f, ensure_ascii=False, separators=(",", ":"))
    log("web: %d rows, %d bytes" % (len(web_rows), os.path.getsize(WEB_PATH)))

    # ---------------------------------------------------------------- provenance
    n_src_total = sum(v["rows_source"] for v in per_prog.values())
    n_ind_recs = sum(r["individual"] for r in recs)
    n_ind_comp = sum(c["individual"] for c in companies)
    prov = {
        "dataset": DATASET,
        "title": "U.S. Treasury Payroll Support Program (PSP1, PSP2, PSP3) recipients",
        "publisher": "U.S. Department of the Treasury",
        "sources": sources,
        "licence": ("U.S. Government work: works of the U.S. Government are not subject to copyright (17 U.S.C. 105). "
                    "Treasury's site policies page (https://home.treasury.gov/subfooter/site-policies-and-notices) sets "
                    "no reuse restriction on these files. No key, login or registration."),
        "refresh": ("Static: the programme is closed (Treasury reports closeout as of May 2024). PSP1 data current as of "
                    "2023-08-17, PSP2 and PSP3 as of 2022-07-27; Treasury re-posted the CSV files in August 2026 "
                    "(file_posted). Re-run on demand to pick up any re-posting."),
        "filters": ("All rows of the three CSV files are read. Dropped: one PSP3 placeholder row whose name and city read "
                    "TEST; rows with a blank name. Rows whose name reads as a person's name are kept and flagged "
                    "individual = 1 (person_rule). No sector or "
                    "entity-key filter: every PSP participant is an air carrier or an aviation contractor under the "
                    "programme's own eligibility rules, so all are kept. Applicants listed without an agreement date "
                    "(no approved award) are kept with status applicant_no_agreement. A single footnote digit glued to a "
                    "name (e.g. 'INC.8') is removed (%d names). Names published as 'X D/B/A Y' are split into name and "
                    "dba." % footnote_fixed),
        "award_sizing": {
            "PSP1": ("Treasury PSP1 guidelines (3/30/20), 'Awardable Amounts': payroll support is awardable 'in an amount "
                     "equal to the compensation paid by the applicant to its employees ... for the period from April 1, "
                     "2019 through September 30, 2019'. Carriers that report to DOT under 14 CFR part 241 were sized on "
                     "those reported salaries and benefits; other carriers and contractors on certified wages, "
                     "salaries, benefits and other compensation for the same six months. Treasury could reduce awards "
                     "pro rata within each category, and some contractor awards were increased in February-March 2021 "
                     "from remaining funds (PSP1 page footnote)."),
            "PSP2": ("PSP2 guidelines (12/29/20): a PSP1 recipient's PSP2 awardable amount is generally its PSP1 approved "
                     "amount (before pro rata cuts; +15% for carriers not reporting under part 241), or, for new "
                     "applicants or on request, pay and benefits for October 1, 2019 - March 31, 2020; pro rata cuts apply."),
            "PSP3": ("PSP3 guidelines: passenger carriers receive $14 billion x (PSP2 amount / $15 billion); contractors "
                     "receive the amount received in PSP2; pro rata cuts possible for administrative expenses."),
            "use": ("award_usd is a payroll-scale signal (roughly six months of 2019 pay and benefits for PSP1). No "
                    "employee count is derived here; any employee estimate is built downstream and marked est."),
        },
        "tables": {
            "recipients": {
                "rows_source": n_src_total, "rows_kept": len(recs), "individual_rows": n_ind_recs,
                "by_program": per_prog,
                "level": "programme x participant",
                "fields": {
                    "program": "PSP1, PSP2 or PSP3 (file the row came from)",
                    "name": "participant name as published, with any 'D/B/A ...' part moved to dba and a glued footnote digit removed",
                    "dba": "trade name after D/B/A in the published name, else null",
                    "name_published": "participant name exactly as in the CSV (footnote digit removed)",
                    "name_key": "resolve.nm(name): normalised matching name",
                    "city": "City column (address the participant gave in its application)",
                    "state": "State column, 2-letter (includes PR, VI, MP)",
                    "country": "US (all rows are U.S. participants)",
                    "recipient_type": "passenger_air_carrier, cargo_air_carrier or contractor, from Participant Type",
                    "recipient_type_source": "Participant Type / Applicant/Participant Type as published",
                    "status": "agreement (Agreement Date present) or applicant_no_agreement (listed applicant, no agreement date, no award)",
                    "application_date": "PSP2 only: Application Date (date the PSP2 application was completed), ISO",
                    "agreement_date": "date the PSP agreement was fully executed, ISO; null if none",
                    "year": "calendar year of agreement_date",
                    "award_usd": "Total Payroll Support (PSP1, PSP2) / Payroll Support (PSP3), USD as published; null if blank",
                    "note_principal_usd": "Total Note Principal Amount (PSP1, PSP2) or Anticipated Note Principal (PSP3), USD; null when N/A",
                    "note_principal_basis": "total (PSP1, PSP2) or anticipated (PSP3); null when no note",
                    "warrants": "Total Number of Warrants / Anticipated Number of Warrant Shares; null when N/A",
                    "warrant_exercise_price_usd": "Warrant Exercise Price, USD; null when N/A",
                    "as_of": "'data current as of' date on the round's Treasury page, ISO",
                    "match": "first entity key the row matches: name_state (name_key|state in entity_keys.json.gz, tried on name then dba) or null",
                    "source_file": "CSV file name",
                    "individual": "1 when the name (before any D/B/A) reads as a person's name (person_rule), else 0; the row is kept as published",
                    "individual_basis": "reason individual is 1 (name_initial, name_given_name, name_given_first); null otherwise",
                },
            },
            "companies": {
                "rows_source": len(recs), "rows_kept": len(companies), "individual_rows": n_ind_comp,
                "level": "company (name_key + state)",
                "fields": {
                    "name": "name from the latest round the company appears in",
                    "dba": "dba from that round",
                    "name_key": "resolve.nm(name)",
                    "city": "city from the latest round",
                    "state": "2-letter state",
                    "country": "US",
                    "recipient_types": "list of recipient_type values seen across rounds",
                    "psp1_usd": "sum of PSP1 award_usd (null if not in PSP1 or no award)",
                    "psp2_usd": "sum of PSP2 award_usd",
                    "psp3_usd": "sum of PSP3 award_usd",
                    "total_usd": "psp1_usd + psp2_usd + psp3_usd (blank treated as 0)",
                    "programs": "rounds the company appears in",
                    "first_agreement_date": "earliest agreement_date, ISO",
                    "as_of": "latest round as_of among its rows, ISO",
                    "match": "name_state if any of its rows matched, else null",
                    "individual": "1 when any of its rows is individual = 1, else 0",
                    "individual_basis": "individual_basis of the first such row; null otherwise",
                },
            },
        },
        "keys": ["name", "name_key", "dba", "city", "state"],
        "match_counts": {"recipients": {str(k): v for k, v in match_rec.items()},
                         "companies": {str(k): v for k, v in match_comp.items()},
                         "entity_keys_built": keys_built},
        "person_rule": ("Rows are kept and flagged, never dropped or blanked: individual = 1 when the name (before any "
                        "D/B/A) reads as an individual's name under the shared screen sam_fpds_entities.person_name_basis "
                        "(letters only, 2-4 words, no business word, and a middle initial or common given name/surname "
                        "counted from the FAA registry's individual registrants); individual_basis gives the reason. The "
                        "source has no individual / sole-proprietor flag. Name, dba, city and state are staged as "
                        "published."),
        "person_rows_dropped": 0,
        "individual_rows": {"recipients": n_ind_recs, "companies": n_ind_comp, "web": n_ind_comp},
        "individual_basis_counts": {("name_" + k): v for k, v in person_reasons.items()},
        "rows_dropped": dict(drops),
        "raw": ("kept under raw/%s/ (CSV and page HTML as .gz, guidelines PDF)" % DATASET) if a.keep_raw
               else "deleted after staging (run with --keep-raw to keep)",
        "gaps": [
            "Includes sole proprietors and individual registrants as published: participants listed under a person's "
            "name are staged with name, dba, city and state as Treasury released them and flagged individual = 1 "
            "(%d recipient rows, %d companies). Filter individual = 0 for organisations only." % (n_ind_recs, n_ind_comp),
            "No UEI, EIN, ZIP or street in the files: matching is by name + state only (name_zip5, uei, cage, dot not possible).",
            "Treasury lists only one parent or affiliate for some affiliated groups, so subsidiaries' awards can sit under the parent's name.",
            "City/state is the address the participant gave in its application, not every operating location.",
            "No per-recipient breakdown of how an award was computed (part 241 report vs certified payroll, pro rata cuts, "
            "the 2021 PSP1 contractor top-ups), so award_usd is a payroll-scale signal, not a payroll figure.",
            "No employee counts are published in these files; USAspending (CFDA 21.018) carries the same awards as assistance records.",
        ],
        "script": "data/public/fetch/treasury_psp.py",
    }
    with open(PROV_PATH, "w", encoding="utf-8") as f:
        json.dump(prov, f, ensure_ascii=False, indent=1)
        f.write("\n")

    if not a.keep_raw:
        shutil.rmtree(a.raw_dir, ignore_errors=True)
        log("raw files deleted")
    log("done: kept %d of %d rows (individual %d recipients, %d companies); dropped %s; match recipients %s; companies %s"
        % (len(recs), n_src_total, n_ind_recs, n_ind_comp, dict(drops), dict(match_rec), dict(match_comp)))


if __name__ == "__main__":
    main()
