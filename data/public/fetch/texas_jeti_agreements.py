#!/usr/bin/env python3
"""texas_jeti_agreements: Texas JETI (Jobs, Energy, Technology and Innovation Act, Gov't Code ch. 403 subch. T)
applications and executed school-district value-limitation agreements, one row per application number.

Sources (Texas Comptroller of Public Accounts, no key, no login, User-Agent "ATL-public-data/1.0", 3 requests)
    1. Current agreements page (HTML table: Application #, Applicant, School District, Project Type, Proposed
       Investment, Limitation Percentage, Minimum Required Jobs; executed agreements only, no dates):
           https://comptroller.texas.gov/economy/development/prop-tax/jeti/current-agreements.php
    2. The Comptroller's open-data JSON behind the JETI applications page
       (https://comptroller.texas.gov/economy/development/prop-tax/jeti/applications.php): every application with its
       school district and district number, the negative-recommendation flag and the posted documents with posted dates
       (application, recommendation, agreement, amendments, biennial reports):
           https://api.comptroller.texas.gov/open-data/v1/tables/jeti
    3. U.S. Census Bureau 2020 county codes for Texas, to name the county of the school district (the first three
       digits of the Texas county-district number are the Texas county number, 1-254 in alphabetical order):
           https://www2.census.gov/geo/docs/reference/codes2020/cou/st48_tx_cou2020.txt
    robots.txt allows /economy/ on comptroller.texas.gov; the API host has no robots file. The Comptroller's privacy
    and security policy says information on its sites is public domain and may be copied and used as permitted by law.
    The posted PDFs (applications, agreements) are not downloaded or parsed.
    With --keep-raw the three downloads are kept, gzip-compressed, under <cache>/raw/texas_jeti_agreements/.

Applicants
    Every application is staged as published. individual = 1 (reason in individual_basis) when the applicant name
    reads as a person's name under the shared sam_fpds_entities.person_name_basis; the row and name are kept.

Outputs
    stage  <cache>/stage/texas_jeti_agreements/agreements.jsonl.gz   one row per application number
    web    data/public/web/texas_jeti_agreements.json                every row
    prov   data/public/provenance/texas_jeti_agreements.json

Usage
    python3 data/public/fetch/texas_jeti_agreements.py [--raw-dir DIR] [--stage-dir DIR] [--retrieved YYYY-MM-DD]
                                                       [--keep-raw]
"""
import argparse
import collections
import datetime as dt
import gzip
import hashlib
import html
import json
import os
import re
import shutil
import sys
import time
import urllib.error
import urllib.request

DATASET = "texas_jeti_agreements"
TITLE = "Texas JETI (Jobs, Energy, Technology and Innovation Act) applications and executed agreements"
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

PAGE_URL = "https://comptroller.texas.gov/economy/development/prop-tax/jeti/current-agreements.php"
APPS_PAGE = "https://comptroller.texas.gov/economy/development/prop-tax/jeti/applications.php"
API_URL = "https://api.comptroller.texas.gov/open-data/v1/tables/jeti"
COUNTY_URL = "https://www2.census.gov/geo/docs/reference/codes2020/cou/st48_tx_cou2020.txt"
DOCS_BASE = "https://assets.comptroller.texas.gov/open-data/jeti/"
POLICY_URL = "https://comptroller.texas.gov/about/policies/privacy.php"
MIN_GAP_S = 2.0

sys.path.insert(0, FETCH_DIR)
import sam_fpds_entities as sfe  # noqa: E402  (shared person screen; standard library only)

_last = [0.0]


def log(msg):
    print("[%s] %s" % (DATASET, msg), file=sys.stderr, flush=True)


def http_get(url, tries=4, timeout=120):
    """GET with the plain client name, one request per MIN_GAP_S; retries 429/403/5xx and network errors."""
    last = None
    for i in range(tries):
        wait = MIN_GAP_S - (time.time() - _last[0])
        if wait > 0:
            time.sleep(wait)
        _last[0] = time.time()
        try:
            req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept": "*/*"})
            with urllib.request.urlopen(req, timeout=timeout) as r:
                return r.status, r.read()
        except urllib.error.HTTPError as e:
            last = e.code
            log("HTTP %s (%d/%d) %s" % (e.code, i + 1, tries, url))
            if e.code not in (403, 429) and e.code < 500:
                return e.code, b""
        except Exception as e:  # noqa: BLE001
            log("GET failed (%d/%d) %s: %s" % (i + 1, tries, url, e))
        if i < tries - 1:
            time.sleep(10 * (i + 1))
    return last, b""


def text(cell):
    cell = re.sub(r"<sup>.*?</sup>", "", cell, flags=re.S)
    return re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", " ", cell))).strip()


def parse_table(page):
    """Rows of the 'Current JETI Agreements' table: dict keyed by application number."""
    m = re.search(r"<table[^>]*>\s*<caption>\s*Current JETI Agreements\s*</caption>(.*?)</table>", page, re.S | re.I)
    if not m:
        raise SystemExit("current agreements table not found on %s (page layout changed?)" % PAGE_URL)
    body = m.group(1)
    heads = [text(h) for h in re.findall(r"<th[^>]*scope=\"col\"[^>]*>(.*?)</th>", body, re.S)]
    want = ["Application #", "Applicant", "School District", "Project Type", "Proposed Investment",
            "Limitation Percentage", "Minimum Required Jobs"]
    if heads != want:
        raise SystemExit("unexpected table header %s" % heads)
    out = collections.OrderedDict()
    for tr in re.findall(r"<tr>(.*?)</tr>", body, re.S):
        th = re.search(r"<th[^>]*scope=\"row\"[^>]*>(.*?)</th>", tr, re.S)
        if not th:
            continue
        cells = [text(c) for c in re.findall(r"<td[^>]*>(.*?)</td>", tr, re.S)]
        raw_jobs = re.findall(r"<td[^>]*>(.*?)</td>", tr, re.S)[-1]
        app = text(th.group(1))
        out[app] = {"applicant": cells[0], "school_district": cells[1], "project_type": cells[2],
                    "investment_text": cells[3], "limitation_text": cells[4], "jobs_text": cells[5],
                    "jobs_footnote": "<sup>" in raw_jobs}
    return out


def money(t):
    """'$1.7 billion' -> 1700000000; '$429 million' -> 429000000."""
    m = re.match(r"^\$?\s*([\d,.]+)\s*(billion|million|thousand)?", (t or "").strip(), re.I)
    if not m:
        return None
    v = float(m.group(1).replace(",", ""))
    mult = {"billion": 1e9, "million": 1e6, "thousand": 1e3}.get((m.group(2) or "").lower(), 1)
    return int(round(v * mult))


def pct(t):
    m = re.match(r"^\s*(\d+(?:\.\d+)?)\s*%", t or "")
    return float(m.group(1)) if m else None


def intval(t):
    m = re.match(r"^\s*([\d,]+)\s*$", t or "")
    return int(m.group(1).replace(",", "")) if m else None


def mdy(t):
    m = re.match(r"^\s*(\d{1,2})/(\d{1,2})/(\d{4})", t or "")
    if not m:
        return None
    try:
        return dt.date(int(m.group(3)), int(m.group(1)), int(m.group(2))).isoformat()
    except ValueError:
        return None


def phase_docs(rec):
    """{phase: [(name, posted_date ISO)]} from the API record's 'files' list."""
    out = collections.defaultdict(list)
    for block in rec.get("files") or []:
        for phase, docs in (block or {}).items():
            for d in docs or []:
                out[phase].append((d.get("name") or "", mdy(d.get("posted_date"))))
    return out


def first_date(docs, prefix):
    ds = [d for n, d in docs if d and n.lower().startswith(prefix.lower())]
    return min(ds) if ds else None


def norm_app(a):
    m = re.match(r"^\s*J?0*(\d+)\s*$", a or "", re.I)
    return "J%04d" % int(m.group(1)) if m else (a or "").strip()


def write_jsonl(path, rows):
    with gzip.open(path, "wt", encoding="utf-8") as g:
        for r in rows:
            g.write(json.dumps(r, ensure_ascii=False, separators=(",", ":")) + "\n")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--raw-dir", default=DEFAULT_RAW)
    ap.add_argument("--stage-dir", default=DEFAULT_STAGE)
    ap.add_argument("--retrieved", default=dt.date.today().isoformat())
    ap.add_argument("--keep-raw", action="store_true")
    a = ap.parse_args()
    os.makedirs(a.raw_dir, exist_ok=True)
    os.makedirs(a.stage_dir, exist_ok=True)

    given, surnames = sfe.load_given_names(FAA_AIRCRAFT)
    sources = []

    def fetch(url, fn):
        st, body = http_get(url)
        if st != 200 or not body:
            raise SystemExit("HTTP %s from %s; stopping (no files written)" % (st, url))
        with gzip.open(os.path.join(a.raw_dir, fn + ".gz"), "wb") as f:
            f.write(body)
        sources.append({"url": url, "file": fn + ".gz", "retrieved": a.retrieved, "bytes": len(body),
                        "sha256": hashlib.sha256(body).hexdigest()})
        return body

    page = fetch(PAGE_URL, "current-agreements.html").decode("utf-8", "replace")
    table = parse_table(page)
    log("current agreements table: %d rows" % len(table))
    api = json.loads(fetch(API_URL, "jeti_open_data.json").decode("utf-8"))
    if not api.get("success") or not isinstance(api.get("data"), list):
        raise SystemExit("open-data API answered without data: %s" % str(api)[:200])
    log("open-data API: %d applications (count %s)" % (len(api["data"]), api.get("count")))
    county_rows = []
    for line in fetch(COUNTY_URL, "st48_tx_cou2020.txt").decode("utf-8", "replace").splitlines()[1:]:
        p = line.split("|")
        if len(p) >= 5 and p[2].isdigit():
            county_rows.append((int(p[2]), p[4].strip()))
    # Texas county numbers (TEA district numbers, Comptroller county codes) run 1..254 alphabetically with spaces
    # ignored ('La Salle' after 'Lampasas') and 'Mc' sorted as written ('McCulloch' after 'Maverick'); FIPS order
    # differs in the M range, so the number is derived by that sort, not from the FIPS code.
    county_rows.sort(key=lambda c: re.sub(r"\s+", "", re.sub(r"\s+County$", "", c[1])).lower())
    tx_county = {i + 1: c for i, c in enumerate(county_rows)}
    if len(tx_county) != 254 or tx_county[101][1] != "Harris County" or tx_county[158][1] != "Matagorda County":
        raise SystemExit("Texas county numbering check failed")

    stats = collections.Counter()
    reasons = collections.Counter()
    api_by = collections.OrderedDict((norm_app(r.get("id")), r) for r in api["data"])
    ids = list(api_by)
    for k in table:
        if norm_app(k) not in api_by:
            ids.append(norm_app(k))
            stats["table_only"] += 1
    rows = []
    for app_id in sorted(ids):
        rec = api_by.get(app_id) or {}
        tab = table.get(app_id) or {}
        name = (tab.get("applicant") or rec.get("applicant") or "").strip()
        basis = sfe.person_name_basis(name, given, surnames)
        if basis:
            stats["individual_rows"] += 1
            reasons[basis] += 1
        docs = phase_docs(rec)
        agreement_date = first_date(docs.get("Agreement Phase", []), "Agreement")
        application_date = first_date(docs.get("Application Phase", []), "Application")
        all_dates = [d for v in docs.values() for _n, d in v if d]
        cdn = rec.get("school_district_id")
        cdn = int(cdn) if isinstance(cdn, (int, float)) or (isinstance(cdn, str) and cdn.isdigit()) else None
        county_no = cdn // 1000 if cdn and cdn >= 1000 else None
        cty = tx_county.get(county_no) if county_no else None
        executed = bool(tab) or agreement_date is not None
        status = "agreement_executed" if executed else "application_posted"
        if tab and agreement_date is None:
            stats["executed_no_agreement_doc"] += 1
        rows.append({
            "application_number": app_id,
            "name": name or None,
            "applicant_api": (rec.get("applicant") or "").strip() or None,
            "state": "TX",
            "city": None,
            "school_district": tab.get("school_district") or rec.get("school_district"),
            "school_district_cdn": ("%06d" % cdn) if cdn and cdn >= 1000 else None,
            "district_county": cty[1] if cty else None,
            "district_county_fips": ("48%03d" % cty[0]) if cty else None,
            "project_type": tab.get("project_type"),
            "investment_usd": money(tab.get("investment_text")),
            "investment_text": tab.get("investment_text"),
            "limitation_pct": pct(tab.get("limitation_text")),
            "min_jobs": intval(tab.get("jobs_text")),
            "jobs_requirement_waived": bool(tab.get("jobs_footnote")),
            "status": status,
            "on_current_agreements_page": bool(tab),
            "negative_recommendation": bool(rec.get("negative")),
            "application_date": application_date,
            "agreement_date": agreement_date,
            "amended_agreements": sum(1 for n, _d in docs.get("Agreement Phase", []) if "amend" in n.lower()),
            "biennial_reports": sum(1 for v in docs.values() for n, _d in v if "biennial" in n.lower()),
            "latest_document_date": max(all_dates) if all_dates else None,
            "record_created_date": (rec.get("createdAt") or "")[:10] or None,
            "documents_url": APPS_PAGE,
            "individual": 1 if basis else 0,
            "individual_basis": basis,
        })
    source_as_of = max((r["latest_document_date"] for r in rows if r["latest_document_date"]), default=None)
    for s in sources:
        s["source_as_of"] = source_as_of if s["url"] != COUNTY_URL else "2020-01-01"
    status_counts = collections.Counter(r["status"] for r in rows)
    no_county = sum(1 for r in rows if not r["district_county"])
    log("rows %d %s; no county %d; individual %d; as of %s"
        % (len(rows), dict(status_counts), no_county, stats["individual_rows"], source_as_of))

    stage_path = os.path.join(a.stage_dir, "agreements.jsonl.gz")
    write_jsonl(stage_path, rows)
    gz_bytes = os.path.getsize(stage_path)

    web_rows = sorted(rows, key=lambda r: (r["agreement_date"] or r["application_date"] or "", r["application_number"]),
                      reverse=True)
    web_rows.sort(key=lambda r: r["status"] != "agreement_executed")  # stable: executed first, newest first
    cols = ["application_number", "name", "status", "school_district", "district_county", "project_type",
            "investment_usd", "min_jobs", "limitation_pct", "application_date", "agreement_date", "individual"]
    web = {
        "dataset": DATASET,
        "title": "Texas JETI value-limitation applications and agreements (Comptroller snapshot)",
        "source_url": PAGE_URL,
        "retrieved": a.retrieved,
        "source_as_of": source_as_of,
        "note": ("Every application under the Texas Jobs, Energy, Technology and Innovation Act listed by the "
                 "Comptroller (%d rows: %d with an executed agreement, %d applications without one yet), as of the "
                 "newest posted document date %s. Rule: executed agreements first, then applications; newest "
                 "agreement or application date first. Investment, minimum jobs and limitation percentage are given "
                 "only for executed agreements (Comptroller table); dates are the posted dates of the application and "
                 "agreement documents. district_county is the county of the school district (from its district "
                 "number), not a geocoded site; no city is published. Several rows can be phases of one project."
                 % (len(rows), status_counts.get("agreement_executed", 0),
                    status_counts.get("application_posted", 0), source_as_of)),
        "cols": cols,
        "rows": [[r[c] for c in cols] for r in web_rows],
    }
    with open(WEB_PATH, "w", encoding="utf-8") as f:
        json.dump(web, f, ensure_ascii=False, separators=(",", ":"))

    prov = {
        "dataset": DATASET,
        "title": TITLE,
        "publisher": "Texas Comptroller of Public Accounts (Economic Development and Community Investment Division)",
        "source_url": PAGE_URL,
        "sources": sources,
        "api_meta": {"count": api.get("count"), "lastUpdated_field": api.get("lastUpdated"),
                     "downloadLink": api.get("downloadLink"),
                     "note": "the API's lastUpdated field (2023) and its downloadLink CSV are stale (the CSV answered "
                             "403 when checked); per-record document posted dates are used instead"},
        "source_as_of": source_as_of,
        "source_as_of_note": "Newest posted date of any application, agreement or report document (%s); the agreements "
                             "page itself carries no date." % source_as_of,
        "licence": ("Texas Comptroller: 'Information on CPA's sites is public domain and may be copied and used as "
                    "permitted by law, with the exception of pictures, official symbols, and registered service marked "
                    "names and logos' (%s). robots.txt allows /economy/. No key, login or registration was used."
                    % POLICY_URL),
        "refresh": ("Irregular: rows are added as applications are filed and agreements executed (several a month in "
                    "2026). Re-running the script makes 3 requests (page, API, county codes) and rewrites every file; "
                    "diff on application_number to find new applications and new executed agreements."),
        "filters": ("All applications in the open-data API plus any application number on the current agreements "
                    "page (%d page-only rows). Applicants whose name reads as a person's name are kept and flagged "
                    "individual = 1 (%d)." % (stats["table_only"], stats["individual_rows"])),
        "tables": {
            "agreements": {
                "rows_source": len(ids), "rows_kept": len(rows), "gz_bytes": gz_bytes,
                "individual_rows": stats["individual_rows"],
                "level": "one row per JETI application number (several numbers can be phases of one project)",
                "fields": {
                    "application_number": "JETI application number, e.g. J0002",
                    "name": "applicant company as written on the current agreements page, else as in the API",
                    "applicant_api": "applicant as written in the open-data API (spelling can differ slightly)",
                    "state": "TX", "city": "null: no project city is published",
                    "school_district": "school district party to the agreement",
                    "school_district_cdn": "Texas county-district number of the school district (6 digits), from the "
                                           "API; null when the API gives an invalid number",
                    "district_county": "county named by the first three digits of the district number (Texas county "
                                       "number 1-254, alphabetical; names from Census 2020 county codes); the "
                                       "project site can lie in another county of a multi-county "
                                       "district",
                    "district_county_fips": "5-digit FIPS of district_county",
                    "project_type": "project type (NAICS industry title) from the agreements page",
                    "investment_usd": "proposed investment in US dollars parsed from the page text ('$1.7 billion')",
                    "investment_text": "proposed investment as written",
                    "limitation_pct": "percentage reduction of taxable value (50 or 75)",
                    "min_jobs": "minimum required jobs; null when 'N/A' (electric generation is exempt)",
                    "jobs_requirement_waived": "true when the page marks the jobs figure with its footnote (electric "
                                               "generation facility)",
                    "status": "'agreement_executed' (on the current agreements page or an agreement document is "
                              "posted) or 'application_posted'",
                    "on_current_agreements_page": "true when listed in the Current JETI Agreements table",
                    "negative_recommendation": "true when the Comptroller marks a negative recommendation",
                    "application_date": "posted date of the application document",
                    "agreement_date": "posted date of the (first) agreement document",
                    "amended_agreements": "number of amended-agreement documents posted",
                    "biennial_reports": "number of biennial compliance reports posted",
                    "latest_document_date": "newest posted date of any document for the application",
                    "record_created_date": "date the API record was created (UTC date of createdAt)",
                    "documents_url": "Comptroller page listing the posted documents",
                    "individual": "1 when the applicant name reads as a person's name under the shared screen "
                                  "sam_fpds_entities.person_name_basis, else 0; the row and name are kept either way",
                    "individual_basis": "reason for individual = 1 (e.g. initial, given_first), else null",
                },
            },
        },
        "keys": ["application_number", "name", "school_district", "district_county", "state"],
        "counts": {"status": dict(status_counts), "no_district_county": no_county,
                   "executed_without_agreement_document": stats["executed_no_agreement_doc"]},
        "person_rule": ("Rows are kept and flagged, never dropped or blanked, for being a person (owner decision "
                        "2026-12-09). The applicant name is tested with the shared sam_fpds_entities.person_name_basis "
                        "(given names and surnames counted from the FAA registry's individual registrants); "
                        "individual = 1 when it reads as a person's name (reason in individual_basis), and the row is "
                        "staged as published. %d flagged. Filter individual = 0 for organisations only. Contact names "
                        "and emails in the posted PDFs are never read (not fetched)." % stats["individual_rows"]),
        "person_rows_dropped": 0,
        "individual_rows": {"agreements": stats["individual_rows"]},
        "person_reasons": dict(reasons),
        "gaps": [
            "Includes sole proprietors and individual registrants as published: an applicant whose name reads as a "
            "person's name is kept and flagged individual = 1 (%d rows). The flag is a name-shape test, so it can "
            "miss individuals and flag a firm named after a person; filter individual = 0 for organisations."
            % stats["individual_rows"],
            "No project city or street is published in the table or API; the site address is only inside the posted "
            "application PDFs, which are not parsed. district_county stands in for location.",
            "Investment, limitation and jobs are published only for executed agreements; pending applications carry "
            "only applicant, district and dates.",
            "Dates are document posted dates, not signing dates.",
            "Texas only; the legacy Chapter 313 agreements (a PDF report) are not included.",
            "The API's own lastUpdated field reads 2023-09-15 and its CSV download link answered 403, so neither is "
            "used.",
        ],
        "script": "data/public/fetch/%s.py" % DATASET,
    }
    with open(PROV_PATH, "w", encoding="utf-8") as f:
        json.dump(prov, f, ensure_ascii=False, indent=1)
        f.write("\n")

    if not a.keep_raw:
        shutil.rmtree(a.raw_dir, ignore_errors=True)
    print(json.dumps({"rows": len(rows), "status": dict(status_counts), "individual_rows": stats["individual_rows"],
                      "gz_bytes": gz_bytes, "source_as_of": source_as_of, "web_bytes": os.path.getsize(WEB_PATH)}))


if __name__ == "__main__":
    main()
