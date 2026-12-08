#!/usr/bin/env python3
"""sba_loans: SBA 7(a) and 504 loan approvals (FOIA) for aerospace, MRO and logistics NAICS codes.

Source
    U.S. Small Business Administration, dataset "7(a) & 504 FOIA", https://data.sba.gov/dataset/7a-504-foia
    Six plain CSV files (four 7(a) files by decade, two 504 files by period) plus a data dictionary xlsx.
    File names carry an as-of stamp (e.g. FOIA_7a_FY2020_Present_asof_260930.csv = data as of 2026-09-30)
    and change every quarter, so this script scrapes the dataset page for the current links and aborts
    if fewer than six FOIA CSVs are listed. Licence: U.S. Government Works. No key or login.

Filters
    Every row of every file is read. A row is kept when its 6-digit NaicsCode is in NAICS_KEEP:
    336411-336419 (aircraft, engines, parts, other aircraft parts, guided missiles/space vehicles),
    481111, 481112, 481211, 481212, 481219 (scheduled and nonscheduled air transport),
    484110, 484121, 484122, 484210, 484220, 484230 (truck transportation),
    488111, 488119, 488190 (airport operations, other air transport support), 488510 (freight arrangement),
    493110, 493120, 493130, 493190 (warehousing and storage),
    811310 (commercial and industrial machinery repair), 811219 (other electronic and precision equipment repair).
    Any approval year. Rows with a blank NAICS cannot be classified and are dropped.

Outputs
    stage  <stage-dir>/loans.jsonl.gz      one JSON object per kept loan (no de-duplication: the source has no loan id)
    stage  <stage-dir>/borrowers.jsonl.gz  rollup per normalised (name, street, city, state, zip5)
    web    data/public/web/sba_loans.json  approval FY >= 2015, NAICS 488190/811310/336413/488510/484xxx,
                                           business_type != INDIVIDUAL, the 1,000 largest by gross_approval
                                           (ties: newer approval first), listed newest approval first
    prov   data/public/provenance/sba_loans.json
    Raw CSVs are streamed to <raw-dir>, hashed, parsed, and deleted one at a time (the sample/ folder is kept).

Usage
    python3 data/public/fetch/sba_loans.py [--raw-dir DIR] [--stage-dir DIR] [--retrieved YYYY-MM-DD] [--keep-raw]
"""
import argparse
import csv
import datetime as dt
import gzip
import hashlib
import io
import json
import os
import re
import sys
import time
import urllib.request

DATASET = "sba_loans"
PAGE_URL = "https://data.sba.gov/dataset/7a-504-foia"
UA = "ATL-public-data/1.0"
HOME = os.path.expanduser("~")
REPO = os.path.abspath(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", ".."))
DEFAULT_RAW = os.path.join(HOME, "ATL", "public-data-cache", "raw", DATASET)
DEFAULT_STAGE = os.path.join(HOME, "ATL", "public-data-cache", "stage", DATASET)
WEB_PATH = os.path.join(REPO, "data", "public", "web", DATASET + ".json")
PROV_PATH = os.path.join(REPO, "data", "public", "provenance", DATASET + ".json")

NAICS_KEEP = sorted([
    "336411", "336412", "336413", "336414", "336415", "336419",
    "481111", "481112", "481211", "481212", "481219",
    "484110", "484121", "484122", "484210", "484220", "484230",
    "488111", "488119", "488190", "488510",
    "493110", "493120", "493130", "493190",
    "811219", "811310",
])
NAICS_SET = set(NAICS_KEEP)
WEB_NAICS_EXACT = {"488190", "811310", "336413", "488510"}
WEB_MIN_FY = 2015
WEB_TOP_N = 1000
WEB_COLS = ["program", "name", "city", "state", "zip5", "naics", "approval_date", "gross_approval",
            "sba_guaranteed", "jobs_supported", "loan_status", "chargeoff_amount", "franchise",
            "business_type", "lender_name"]


def log(msg):
    print("[sba_loans] " + msg, file=sys.stderr, flush=True)


def http_get(url, timeout=120):
    req = urllib.request.Request(url, headers={"User-Agent": UA})
    return urllib.request.urlopen(req, timeout=timeout)


def discover():
    """Scrape the dataset page for the current FOIA CSV links and the data dictionary."""
    html = http_get(PAGE_URL).read().decode("utf-8", "replace")
    hrefs = sorted(set(re.findall(r'href="([^"]+)"', html)))
    csvs = [h for h in hrefs if re.search(r"/FOIA_(7a|504)_[^/]*\.csv$", h)]
    dicts = [h for h in hrefs if h.lower().endswith(".xlsx") and "dictionary" in h.lower()]
    if len(csvs) < 6:
        raise SystemExit("Expected 6 FOIA CSV links on %s, found %d: %s" % (PAGE_URL, len(csvs), csvs))
    return csvs, (dicts[0] if dicts else None)


def asof_from_name(fname):
    m = re.search(r"asof_(\d{2})(\d{2})(\d{2})", fname)
    return "20%s-%s-%s" % m.groups() if m else None


def download(url, dest, tries=3):
    """Stream url to dest, return (bytes, sha256)."""
    for attempt in range(1, tries + 1):
        try:
            h = hashlib.sha256()
            n = 0
            with http_get(url, timeout=300) as r, open(dest, "wb") as f:
                while True:
                    chunk = r.read(1 << 20)
                    if not chunk:
                        break
                    h.update(chunk)
                    f.write(chunk)
                    n += len(chunk)
                expected = r.headers.get("Content-Length")
            if expected and int(expected) != n:
                raise IOError("short read %d of %s bytes" % (n, expected))
            return n, h.hexdigest()
        except Exception as e:  # noqa: BLE001 - retry any network error
            log("download attempt %d failed for %s: %s" % (attempt, url, e))
            if os.path.exists(dest):
                os.remove(dest)
            if attempt == tries:
                raise
            time.sleep(10 * attempt)


def s(v):
    if v is None:
        return None
    v = v.strip()
    return v or None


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
    if re.match(r"^\d{4}-\d{2}-\d{2}", v):
        return v[:10]
    m = re.match(r"^(\d{1,2})/(\d{1,2})/(\d{4})", v)
    if m:
        return "%s-%02d-%02d" % (m.group(3), int(m.group(1)), int(m.group(2)))
    return v


def zip5(v):
    v = s(v)
    if v is None:
        return None
    d = re.sub(r"[^0-9]", "", v)
    if not d:
        return None
    return d[:5].zfill(5) if len(d) <= 5 else d[:5]


def status(v):
    v = s(v)
    if v is None:
        return None
    v = v.upper()
    return "PIF" if v.replace(" ", "") == "PIF" else v


def normalise(row, source_file):
    program = (s(row.get("Program")) or "").upper()
    is504 = program == "504"
    fy = s(row.get("ApprovalFY"))
    return {
        "program": "504" if is504 else ("7a" if program == "7A" else program.lower() or None),
        "name": s(row.get("BorrName")),
        "street": s(row.get("BorrStreet")),
        "city": s(row.get("BorrCity")),
        "state": s(row.get("BorrState")),
        "zip5": zip5(row.get("BorrZip")),
        "naics": s(row.get("NaicsCode")),
        "naics_desc": s(row.get("NaicsDescription")),
        "approval_date": iso_date(row.get("ApprovalDate")),
        "approval_fy": int(fy) if fy and fy.isdigit() else None,
        "gross_approval": num(row.get("GrossApproval")),
        "sba_guaranteed": None if is504 else num(row.get("SBAGuaranteedApproval")),
        "third_party_dollars": num(row.get("ThirdPartyDollars")) if is504 else None,
        "jobs_supported": num(row.get("JobsSupported")),
        "loan_status": status(row.get("LoanStatus")),
        "chargeoff_amount": num(row.get("GrossChargeOffAmount")),
        "chargeoff_date": iso_date(row.get("ChargeOffDate")),
        "paid_in_full_date": iso_date(row.get("PaidInFullDate")),
        "first_disbursement_date": iso_date(row.get("FirstDisbursementDate")),
        "franchise": s(row.get("FranchiseName")),
        "franchise_code": s(row.get("FranchiseCode")),
        "business_type": s(row.get("BusinessType")),
        "business_age": s(row.get("BusinessAge")),
        "lender_name": s(row.get("CDC_Name")) if is504 else s(row.get("BankName")),
        "lender_city": s(row.get("CDC_City")) if is504 else s(row.get("BankCity")),
        "lender_state": s(row.get("CDC_State")) if is504 else s(row.get("BankState")),
        "third_party_lender": s(row.get("ThirdPartyLender_Name")) if is504 else None,
        "lender_location_id": s(row.get("LocationID")),
        "term_months": num(row.get("TermInMonths")),
        "processing_method": s(row.get("ProcessingMethod")),
        "project_county": s(row.get("ProjectCounty")),
        "project_state": s(row.get("ProjectState")),
        "congressional_district": s(row.get("CongressionalDistrict")),
        "sba_district_office": s(row.get("SBADistrictOffice")),
        "source_as_of": iso_date(row.get("AsOfDate")),
        "source_file": source_file,
    }


def norm_key(v):
    return re.sub(r"[^A-Z0-9]+", " ", (v or "").upper()).strip()


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--raw-dir", default=DEFAULT_RAW)
    ap.add_argument("--stage-dir", default=DEFAULT_STAGE)
    ap.add_argument("--retrieved", default=dt.date.today().isoformat())
    ap.add_argument("--keep-raw", action="store_true", help="do not delete raw CSVs after parsing")
    args = ap.parse_args()
    os.makedirs(args.raw_dir, exist_ok=True)
    os.makedirs(args.stage_dir, exist_ok=True)

    csv_urls, dict_url = discover()
    log("found %d CSVs; dictionary: %s" % (len(csv_urls), dict_url))

    sources, per_file = [], {}
    rows_source = rows_kept = 0
    by_naics, by_program = {}, {}
    web_candidates = []
    borrowers = {}
    loans_tmp = os.path.join(args.stage_dir, "loans.jsonl.gz.tmp")
    with gzip.open(loans_tmp, "wt", encoding="utf-8") as out:
        for url in csv_urls:
            fname = url.rsplit("/", 1)[-1]
            dest = os.path.join(args.raw_dir, fname)
            log("downloading " + fname)
            nbytes, sha = download(url, dest)
            n_src = n_kept = n_blank = 0
            with open(dest, "r", encoding="utf-8", errors="replace", newline="") as fh:
                for row in csv.DictReader(fh):
                    n_src += 1
                    naics = (row.get("NaicsCode") or "").strip()
                    if not naics:
                        n_blank += 1
                        continue
                    if naics not in NAICS_SET:
                        continue
                    rec = normalise(row, fname)
                    n_kept += 1
                    out.write(json.dumps(rec, ensure_ascii=False, separators=(",", ":")) + "\n")
                    by_naics[naics] = by_naics.get(naics, 0) + 1
                    by_program[rec["program"]] = by_program.get(rec["program"], 0) + 1
                    if ((rec["approval_fy"] or 0) >= WEB_MIN_FY
                            and (naics in WEB_NAICS_EXACT or naics.startswith("484"))
                            and (rec["business_type"] or "").upper() != "INDIVIDUAL"
                            and rec["gross_approval"] is not None):
                        web_candidates.append([rec[c] for c in WEB_COLS])
                    k = (norm_key(rec["name"]), norm_key(rec["street"]), norm_key(rec["city"]),
                         (rec["state"] or "").upper(), rec["zip5"] or "")
                    b = borrowers.get(k)
                    if b is None:
                        b = borrowers[k] = {"name": rec["name"], "street": rec["street"], "city": rec["city"],
                                            "state": rec["state"], "zip5": rec["zip5"], "business_type": rec["business_type"],
                                            "loans": 0, "gross_approval_sum": 0, "first_approval": None,
                                            "last_approval": None, "naics": set(), "programs": set(),
                                            "chargeoffs": 0}
                    b["loans"] += 1
                    b["gross_approval_sum"] += rec["gross_approval"] or 0
                    d = rec["approval_date"]
                    if d:
                        if b["first_approval"] is None or d < b["first_approval"]:
                            b["first_approval"] = d
                        if b["last_approval"] is None or d > b["last_approval"]:
                            b["last_approval"] = d
                            b["name"], b["street"], b["city"] = rec["name"], rec["street"], rec["city"]
                    b["naics"].add(naics)
                    b["programs"].add(rec["program"])
                    if rec["loan_status"] == "CHGOFF":
                        b["chargeoffs"] += 1
            if not args.keep_raw:
                os.remove(dest)
            log("%s: %d rows, %d kept, %d blank NAICS, %d bytes" % (fname, n_src, n_kept, n_blank, nbytes))
            rows_source += n_src
            rows_kept += n_kept
            per_file[fname] = {"rows_source": n_src, "rows_kept": n_kept, "rows_blank_naics": n_blank}
            sources.append({"url": url, "file": fname, "retrieved": args.retrieved, "bytes": nbytes,
                            "sha256": sha, "source_as_of": asof_from_name(fname),
                            "rows_source": n_src, "rows_kept": n_kept, "rows_blank_naics": n_blank})
    os.replace(loans_tmp, os.path.join(args.stage_dir, "loans.jsonl.gz"))

    # Data dictionary: recorded for provenance (hash and size only), not parsed.
    if dict_url:
        try:
            with http_get(dict_url) as r:
                data = r.read()
            sources.append({"url": dict_url, "file": dict_url.rsplit("/", 1)[-1], "retrieved": args.retrieved,
                            "bytes": len(data), "sha256": hashlib.sha256(data).hexdigest(), "source_as_of": None,
                            "note": "data dictionary (field definitions), not parsed"})
        except Exception as e:  # noqa: BLE001
            log("dictionary fetch failed: %s" % e)

    btmp = os.path.join(args.stage_dir, "borrowers.jsonl.gz.tmp")
    with gzip.open(btmp, "wt", encoding="utf-8") as out:
        for b in borrowers.values():
            b["naics"] = sorted(b["naics"])
            b["programs"] = sorted(b["programs"])
            if isinstance(b["gross_approval_sum"], float):
                b["gross_approval_sum"] = round(b["gross_approval_sum"], 2)
            out.write(json.dumps(b, ensure_ascii=False, separators=(",", ":")) + "\n")
    os.replace(btmp, os.path.join(args.stage_dir, "borrowers.jsonl.gz"))

    as_of_dates = sorted({x["source_as_of"] for x in sources if x.get("source_as_of")})
    source_as_of = as_of_dates[-1] if as_of_dates else None

    # Web file: top N by gross approval (ties: newer first), then listed newest first.
    ia, ig = WEB_COLS.index("approval_date"), WEB_COLS.index("gross_approval")
    top = sorted(web_candidates, key=lambda r: (r[ig], r[ia] or ""), reverse=True)[:WEB_TOP_N]
    top.sort(key=lambda r: (r[ia] or "", r[ig]), reverse=True)
    web = {
        "dataset": DATASET,
        "title": "SBA 7(a) and 504 loan approvals: MRO, aircraft parts, trucking and freight brokerage",
        "source_url": PAGE_URL,
        "retrieved": args.retrieved,
        "source_as_of": source_as_of,
        "note": ("SBA-backed loan approvals from the SBA 7(a) & 504 FOIA files. Rule: approval fiscal year %d or later; "
                 "NAICS 488190, 811310, 336413 (MRO and aircraft parts) or 484xxx, 488510 (trucking and brokerage); "
                 "sole proprietors (business type INDIVIDUAL) left out; the %d largest by gross approval "
                 "(of %d qualifying loans), listed newest approval first. Amounts in US dollars. For 504 loans "
                 "gross_approval is the SBA/CDC debenture only (the bank's share is not included) and "
                 "sba_guaranteed is null. jobs_supported is lender-reported. 811310 is general machinery repair, "
                 "not aviation-specific. loan_status codes: PIF paid in full, CHGOFF charged off, CANCLD cancelled, "
                 "EXEMPT disbursed and status withheld under FOIA, COMMIT/NOT FUNDED not yet disbursed.")
                % (WEB_MIN_FY, WEB_TOP_N, len(web_candidates)),
        "cols": WEB_COLS,
        "rows": top,
    }
    with open(WEB_PATH, "w", encoding="utf-8") as f:
        json.dump(web, f, ensure_ascii=False, separators=(",", ":"))
        f.write("\n")

    fields = {
        "program": "7a or 504 (Program, leading space stripped)",
        "name": "borrower name as published (BorrName)",
        "street": "borrower street (BorrStreet)",
        "city": "borrower city (BorrCity)",
        "state": "borrower state, 2-letter (BorrState)",
        "zip5": "borrower ZIP, first 5 digits (BorrZip)",
        "naics": "6-digit NAICS code (NaicsCode)",
        "naics_desc": "NAICS description (NaicsDescription)",
        "approval_date": "loan approval date, ISO (ApprovalDate)",
        "approval_fy": "federal fiscal year of approval, Oct-Sep (ApprovalFY)",
        "gross_approval": "US dollars approved (GrossApproval); 7(a) total loan, 504 SBA/CDC debenture only",
        "sba_guaranteed": "US dollars guaranteed by SBA (SBAGuaranteedApproval); 7(a) only, null for 504",
        "third_party_dollars": "US dollars of the third-party (bank) loan (ThirdPartyDollars); 504 only",
        "jobs_supported": "jobs created plus retained, lender-reported, not verified by SBA (JobsSupported)",
        "loan_status": "PIF, CHGOFF, CANCLD, EXEMPT, COMMIT, CLOSED, NOT FUNDED (LoanStatus; 'P I F' normalised to PIF)",
        "chargeoff_amount": "US dollars charged off, 0 when none (GrossChargeOffAmount)",
        "chargeoff_date": "charge-off date, ISO (ChargeOffDate)",
        "paid_in_full_date": "paid-in-full date, ISO (PaidInFullDate)",
        "first_disbursement_date": "first disbursement date, ISO (FirstDisbursementDate)",
        "franchise": "franchise name, blank for most (FranchiseName)",
        "franchise_code": "SBA franchise code (FranchiseCode)",
        "business_type": "CORPORATION, PARTNERSHIP or INDIVIDUAL (BusinessType)",
        "business_age": "business age band as reported (BusinessAge)",
        "lender_name": "7(a): lender (BankName); 504: certified development company (CDC_Name)",
        "lender_city": "BankCity (7a) or CDC_City (504)",
        "lender_state": "BankState (7a) or CDC_State (504)",
        "third_party_lender": "504 only: bank making the first-lien loan (ThirdPartyLender_Name)",
        "lender_location_id": "SBA lender location code (LocationID); NOT a loan id",
        "term_months": "loan term in months (TermInMonths)",
        "processing_method": "SBA processing method (ProcessingMethod)",
        "project_county": "project county (ProjectCounty)",
        "project_state": "project state (ProjectState)",
        "congressional_district": "CongressionalDistrict",
        "sba_district_office": "SBADistrictOffice",
        "source_as_of": "AsOfDate of the release",
        "source_file": "the FOIA CSV the row came from",
    }
    prov = {
        "dataset": DATASET,
        "title": "SBA 7(a) & 504 FOIA loan data (aerospace, MRO and logistics NAICS)",
        "publisher": "U.S. Small Business Administration",
        "sources": sources,
        "licence": "'License: U.S. Government Works' (public domain in the US), as stated on the dataset page "
                   "https://data.sba.gov/dataset/7a-504-foia. No key or login.",
        "refresh": "Quarterly. Dataset page: the FOIA data 'are updated quarterly' and 'typically available one month "
                   "after the quarter has ended'. This release is as of %s; the next is expected about end of January 2027. "
                   "File names change each release, so re-run the script (it scrapes the page) and re-pull whole files." % source_as_of,
        "filters": ("All rows of all %d FOIA CSV files were read (any approval year). A row was kept when its NaicsCode is one of "
                    "these %d codes: %s. Rows with a blank NAICS were dropped (cannot be classified). No de-duplication "
                    "(the source has no loan id). Web file: approval FY >= %d; NAICS 488190, 811310, 336413, 488510 or 484xxx; "
                    "business_type not INDIVIDUAL; the %d largest by gross_approval (ties: newer first), listed newest approval first."
                    % (len(csv_urls), len(NAICS_KEEP), ", ".join(NAICS_KEEP), WEB_MIN_FY, WEB_TOP_N)),
        "tables": {
            "loans": {"rows_source": rows_source, "rows_kept": rows_kept,
                      "rows_kept_by_program": by_program,
                      "rows_kept_by_naics": dict(sorted(by_naics.items())),
                      "per_file": per_file, "fields": fields},
            "borrowers": {"rows_source": rows_kept, "rows_kept": len(borrowers),
                          "fields": {
                              "name": "borrower name from the latest loan", "street": "street from the latest loan",
                              "city": "city from the latest loan", "state": "state", "zip5": "ZIP5",
                              "business_type": "BusinessType from the first loan seen",
                              "loans": "count of kept loans grouped on upper-cased, punctuation-stripped (name, street, city) plus state and zip5",
                              "gross_approval_sum": "sum of gross_approval in US dollars (mixes 7(a) totals and 504 debentures)",
                              "first_approval": "earliest approval_date", "last_approval": "latest approval_date",
                              "naics": "NAICS codes seen", "programs": "programs seen",
                              "chargeoffs": "count of loans with status CHGOFF"}},
            "web": {"rows_source": len(web_candidates), "rows_kept": len(top)},
        },
        "keys": ["name", "street", "city", "state", "zip5", "naics"],
        "gaps": [
            "No UEI, CAGE, DUNS, EIN, FAA certificate or DOT number in the source: entity matching is by name and address only.",
            "No loan id (LocationID is the lender location), so loans are not de-duplicated; the same borrower can have several loans on one day.",
            "NAICS is blank for most 7(a) rows before FY2000 and many 504 rows before FY2010; those rows are dropped, so counts for older years are undercounts (see per_file rows_blank_naics).",
            "504 gross_approval is the SBA/CDC debenture only and excludes the bank's share (third_party_dollars); 504 has no SBA guarantee amount.",
            "NAICS 811310 is general commercial and industrial machinery repair, not aviation-specific; it is a 'possible MRO' signal until matched to the FAA repair-station list.",
            "jobs_supported and business_age are lender-reported and not verified by SBA; EXEMPT status hides whether a disbursed loan is performing.",
            "Sole proprietors (business_type INDIVIDUAL) are kept in stage for matching only and are left out of the web file.",
            "The dataset page's 'Last modified' date is stale; the as-of date comes from the file names and the AsOfDate column.",
        ],
        "script": "data/public/fetch/sba_loans.py",
    }
    with open(PROV_PATH, "w", encoding="utf-8") as f:
        json.dump(prov, f, ensure_ascii=False, indent=2)
        f.write("\n")
    log("done: %d source rows, %d kept, %d borrowers, %d web candidates, %d web rows"
        % (rows_source, rows_kept, len(borrowers), len(web_candidates), len(top)))


if __name__ == "__main__":
    main()
