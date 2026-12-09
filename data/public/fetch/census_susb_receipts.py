#!/usr/bin/env python3
"""census_susb_receipts: Census Statistics of U.S. Businesses (SUSB) 2022 with receipts, by NAICS and enterprise size.
Ratio table for diligence (receipts per employee by industry and size class); no company rows.

Sources (keyless, U.S. Census Bureau, public domain)
    1. https://www2.census.gov/programs-surveys/susb/tables/2022/us_state_naics_detailedsizes_2022.txt
       U.S. and states x NAICS by detailed enterprise employment size (about 27 classes incl. subtotals). State rows in
       this file stop at the 2-digit sector, so only its U.S. rows are kept (every NAICS level, 2-6 digits).
    2. https://www2.census.gov/programs-surveys/susb/tables/2022/us_state_6digitnaics_2022.txt
       U.S. and states x NAICS (2-6 digit) by 9 broader enterprise size classes; its state rows are kept for the
       NAICS list below.
    2022 is an Economic Census year, so SUSB carries receipts (RCPT, $1,000) as well as firms, establishments,
    employment (mid-March) and annual payroll ($1,000). The next receipts year is 2027.

NAICS list (state rows)
    Codes starting 3364, 336992, 3329, 3327, 3328, 481, 4881, 484, 4885, 4931, 4247, 3241, 5413 (the prefix code
    itself and every code under it; NAICS 2017 as used by SUSB 2022).

Noise and withholding
    2022 SUSB uses noise infusion: EMPLFL_N / PAYRFL_N / RCPTFL_N are G (low, <2%), H (moderate, 2-5%), J (high, 5%+).
    A D, S or N flag (withheld / not available) would set the value to null; none occur in the 2022 files read.

Outputs
    stage  <cache>/stage/census_susb_receipts/receipts.jsonl.gz
    web    data/public/web/census_susb_receipts.json   U.S. receipts per employee by NAICS x size class (NAICS list)
    prov   data/public/provenance/census_susb_receipts.json

Usage
    python3 data/public/fetch/census_susb_receipts.py [--raw-dir DIR] [--stage-dir DIR] [--retrieved YYYY-MM-DD]
                                                      [--keep-raw]
"""
import argparse
import csv
import datetime as dt
import gzip
import hashlib
import json
import os
import re
import sys
import time
import urllib.request

DATASET = "census_susb_receipts"
TITLE = "Census SUSB 2022: firms, employment, payroll and receipts by NAICS and enterprise size"
UA = "ATL-public-data/1.0"
HOME = os.path.expanduser("~")
REPO = os.path.abspath(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", ".."))
DEFAULT_RAW = os.path.join(HOME, "ATL", "public-data-cache", "raw", DATASET)
DEFAULT_STAGE = os.path.join(HOME, "ATL", "public-data-cache", "stage", DATASET)
WEB_PATH = os.path.join(REPO, "data", "public", "web", DATASET + ".json")
PROV_PATH = os.path.join(REPO, "data", "public", "provenance", DATASET + ".json")

YEAR = 2022
BASE = "https://www2.census.gov/programs-surveys/susb/tables/%d/" % YEAR
DETAIL = "us_state_naics_detailedsizes_%d.txt" % YEAR
SIX = "us_state_6digitnaics_%d.txt" % YEAR
LANDING = "https://www.census.gov/data/tables/%d/econ/susb/%d-susb-annual.html" % (YEAR, YEAR)
PREFIXES = ("3364", "336992", "3329", "3327", "3328", "481", "4881", "484", "4885", "4931", "4247", "3241", "5413")
WITHHELD = {"D", "S", "N"}
STATES = {
    "01": "AL", "02": "AK", "04": "AZ", "05": "AR", "06": "CA", "08": "CO", "09": "CT", "10": "DE", "11": "DC",
    "12": "FL", "13": "GA", "15": "HI", "16": "ID", "17": "IL", "18": "IN", "19": "IA", "20": "KS", "21": "KY",
    "22": "LA", "23": "ME", "24": "MD", "25": "MA", "26": "MI", "27": "MN", "28": "MS", "29": "MO", "30": "MT",
    "31": "NE", "32": "NV", "33": "NH", "34": "NJ", "35": "NM", "36": "NY", "37": "NC", "38": "ND", "39": "OH",
    "40": "OK", "41": "OR", "42": "PA", "44": "RI", "45": "SC", "46": "SD", "47": "TN", "48": "TX", "49": "UT",
    "50": "VT", "51": "VA", "53": "WA", "54": "WV", "55": "WI", "56": "WY", "72": "PR",
}


def log(msg):
    print("[%s] %s" % (DATASET, msg), file=sys.stderr, flush=True)


def download(url, dest, tries=4):
    for attempt in range(1, tries + 1):
        try:
            h, n = hashlib.sha256(), 0
            req = urllib.request.Request(url, headers={"User-Agent": UA})
            with urllib.request.urlopen(req, timeout=300) as r, open(dest + ".part", "wb") as f:
                lm = r.headers.get("Last-Modified")
                while True:
                    chunk = r.read(1 << 20)
                    if not chunk:
                        break
                    h.update(chunk)
                    f.write(chunk)
                    n += len(chunk)
            os.replace(dest + ".part", dest)
            lm_iso = dt.datetime.strptime(lm, "%a, %d %b %Y %H:%M:%S %Z").date().isoformat() if lm else None
            return n, h.hexdigest(), lm_iso
        except Exception as e:  # noqa: BLE001
            log("download attempt %d failed for %s: %s" % (attempt, url, e))
            if os.path.exists(dest + ".part"):
                os.remove(dest + ".part")
            if attempt == tries:
                raise
            time.sleep(10 * attempt)


def size_bounds(label):
    """'02: <5' -> ('<5', 0, 4, True): (label_text, min, max, cumulative)."""
    t = re.sub(r"^\s*\d+:\s*", "", label or "").strip()
    u = t.replace(",", "")
    if u.lower() == "total":
        return t, None, None, False
    m = re.fullmatch(r"<\s*(\d+)", u)
    if m:
        return t, 0, int(m.group(1)) - 1, True
    m = re.fullmatch(r"(\d+)\s*-\s*(\d+)", u)
    if m:
        return t, int(m.group(1)), int(m.group(2)), False
    m = re.fullmatch(r"(\d+)\+", u)
    if m:
        return t, int(m.group(1)), None, False
    raise SystemExit("unknown size label %r" % label)


def val(v, flag, scale=1):
    if (flag or "").strip() in WITHHELD:
        return None
    v = (v or "").strip()
    if not v:
        return None
    return int(v) * scale


def rows_from(path, keep, file_tag):
    with open(path, newline="", encoding="latin-1") as f:
        for r in csv.DictReader(f):
            if not keep(r):
                continue
            label, lo, hi, cum = size_bounds(r["ENTRSIZEDSCR"])
            empl = val(r["EMPL"], r["EMPLFL_N"])
            rcpt = val(r["RCPT"], r["RCPTFL_N"], 1000)
            st = r["STATE"]
            naics = r["NAICS"].strip()
            yield {
                "year": YEAR,
                "geo": "US" if st == "00" else "state",
                "state": None if st == "00" else STATES.get(st, st),
                "state_fips": st,
                "naics": None if naics == "--" else naics,
                "naics_level": 0 if naics == "--" else len(naics),
                "naics_label": r["NAICSDSCR"].strip(),
                "size_code": r["ENTRSIZE"],
                "size_class": label,
                "size_min_employees": lo,
                "size_max_employees": hi,
                "size_cumulative": cum,
                "size_detail": file_tag,
                "firms": val(r["FIRM"], None),
                "establishments": val(r["ESTB"], None),
                "employment": empl,
                "payroll_usd": val(r["PAYR"], r["PAYRFL_N"], 1000),
                "receipts_usd": rcpt,
                "receipts_per_employee_calc": int(round(rcpt / empl)) if (rcpt is not None and empl) else None,
                "employment_noise_flag": r["EMPLFL_N"].strip() or None,
                "payroll_noise_flag": r["PAYRFL_N"].strip() or None,
                "receipts_noise_flag": r["RCPTFL_N"].strip() or None,
            }


def in_list(code):
    return bool(code) and code.startswith(PREFIXES)


def main():
    t0 = time.time()
    ap = argparse.ArgumentParser()
    ap.add_argument("--raw-dir", default=DEFAULT_RAW)
    ap.add_argument("--stage-dir", default=DEFAULT_STAGE)
    ap.add_argument("--retrieved", default=dt.date.today().isoformat())
    ap.add_argument("--keep-raw", action="store_true")
    a = ap.parse_args()
    os.makedirs(a.raw_dir, exist_ok=True)
    os.makedirs(a.stage_dir, exist_ok=True)

    sources, paths = [], {}
    for fn in (DETAIL, SIX):
        url = BASE + fn
        dest = os.path.join(a.raw_dir, fn)
        log("downloading " + url)
        n, sha, lm = download(url, dest)
        paths[fn] = dest
        sources.append({"url": url, "file": fn, "retrieved": a.retrieved, "bytes": n, "sha256": sha,
                        "source_as_of": "%d-12-31" % YEAR,
                        "source_as_of_note": "reference year %d (employment is mid-March, payroll and receipts the "
                                             "calendar year); the source gives a year only, so its last day is used. "
                                             "HTTP Last-Modified %s" % (YEAR, lm)})
        time.sleep(1)

    with open(paths[DETAIL], encoding="latin-1") as f:
        src_detail = sum(1 for _ in f) - 1
    with open(paths[SIX], encoding="latin-1") as f:
        src_six = sum(1 for _ in f) - 1
    us = list(rows_from(paths[DETAIL], lambda r: r["STATE"] == "00", "detailed"))
    st = list(rows_from(paths[SIX], lambda r: r["STATE"] != "00" and in_list(r["NAICS"].strip()), "broad"))
    rows = us + st
    rows.sort(key=lambda r: (r["geo"] != "US", r["state"] or "", r["naics"] or "", r["size_detail"], r["size_code"]))
    out = os.path.join(a.stage_dir, "receipts.jsonl.gz")
    with gzip.open(out + ".tmp", "wt", encoding="utf-8") as f:
        for r in rows:
            f.write(json.dumps(r, separators=(",", ":"), ensure_ascii=False) + "\n")
    os.replace(out + ".tmp", out)
    gz = os.path.getsize(out)
    log("receipts: %d U.S. rows, %d state rows, %d bytes gz" % (len(us), len(st), gz))

    # web: U.S., NAICS list, every size class in the detailed file
    web_rows = [[r["naics"], r["naics_label"], r["size_class"], r["size_min_employees"], r["size_max_employees"],
                 r["firms"], r["employment"], r["receipts_usd"], r["receipts_per_employee_calc"],
                 r["receipts_noise_flag"]]
                for r in us if in_list(r["naics"])]
    n_codes = len({x[0] for x in web_rows})
    cols = ["naics", "naics_label", "size_class", "size_min_employees", "size_max_employees", "firms", "employment",
            "receipts_usd", "receipts_per_employee_calc", "receipts_noise_flag"]
    note = ("Census SUSB %d (an Economic Census year, so receipts are published), U.S. rows, %d NAICS codes "
            "(2017 NAICS) under 3364, 336992, 3327, 3328, 3329, 481, 4881, 484, 4885, 4931, 4247, 3241 and 5413, "
            "by enterprise employment size class (classes starting '<' are subtotals). receipts_per_employee_calc "
            "is computed here as receipts / mid-March employment and is a ratio for estimates (est.), not a "
            "company figure. Small-cell ratios are noisy (noise flag J = 5%%+ noise) and can jump for tiny "
            "classes. Receipts are gross: for freight arrangement and brokerage (4885, e.g. 488510) they include "
            "the carrier pay-through, so they overstate a broker's net revenue. Reference year %d; published %s."
            % (YEAR, n_codes, YEAR, sources[0]["source_as_of_note"].split("Last-Modified ")[-1]))
    web = {"dataset": DATASET,
           "title": "Receipts per employee by industry and company size, U.S. (Census SUSB %d)" % YEAR,
           "source_url": LANDING, "retrieved": a.retrieved, "source_as_of": "%d-12-31" % YEAR, "note": note,
           "cols": cols, "rows": web_rows}
    with open(WEB_PATH, "w") as f:
        json.dump(web, f, separators=(",", ":"), ensure_ascii=False)
    log("web rows %d (%d bytes)" % (len(web_rows), os.path.getsize(WEB_PATH)))

    prov = {
        "dataset": DATASET,
        "title": TITLE,
        "publisher": "U.S. Census Bureau",
        "source_url": LANDING,
        "source_as_of": "%d-12-31" % YEAR,
        "source_as_of_note": "SUSB reference year %d; year only, so the last day of the year is used" % YEAR,
        "sources": sources,
        "licence": "U.S. government work, public domain (Census Bureau data products); " + LANDING,
        "refresh": "SUSB is annual (employment and payroll); receipts only in Economic Census years (2022, next "
                   "2027, published about 2.5 years later). Re-run when the 2027 tables appear.",
        "filters": ("U.S. rows (STATE 00) of %s at every NAICS level and every detailed size class; state rows of "
                    "%s (9 broader size classes) for NAICS codes starting %s. State rows of the detailed file "
                    "(2-digit sectors only) and all other state x NAICS rows are left out."
                    % (DETAIL, SIX, ", ".join(PREFIXES))),
        "tables": {"receipts": {
            "rows_source": src_detail + src_six, "rows_kept": len(rows), "rows_us": len(us), "rows_state": len(st),
            "gz_bytes": gz,
            "fields": {
                "year": "reference year", "geo": "'US' or 'state'", "state": "2-letter state (null for U.S.)",
                "state_fips": "STATE (00 = U.S.)",
                "naics": "NAICS 2017 code, 2-6 digits (null = all industries)", "naics_level": "digits in naics",
                "naics_label": "NAICSDSCR",
                "size_code": "ENTRSIZE (file-specific code; read with size_detail)",
                "size_class": "ENTRSIZEDSCR without its number, e.g. '<5', '20-24', '5,000+', 'Total'",
                "size_min_employees": "lower bound of the enterprise employment class (0 for '<N')",
                "size_max_employees": "upper bound (null for 'N+' and Total)",
                "size_cumulative": "true for '<N' subtotal classes (overlap the classes they sum)",
                "size_detail": "'detailed' (U.S. rows, detailed sizes file) or 'broad' (state rows, 6-digit file)",
                "firms": "FIRM, enterprises", "establishments": "ESTB",
                "employment": "EMPL, mid-March employees", "payroll_usd": "PAYR x 1,000, annual payroll USD",
                "receipts_usd": "RCPT x 1,000, receipts USD (gross)",
                "receipts_per_employee_calc": "computed here: receipts_usd / employment, USD, rounded",
                "employment_noise_flag": "EMPLFL_N (G low <2%, H moderate 2-5%, J high 5%+ noise)",
                "payroll_noise_flag": "PAYRFL_N", "receipts_noise_flag": "RCPTFL_N",
            }}},
        "web": {"file": "data/public/web/%s.json" % DATASET,
                "rule": "U.S. rows for the NAICS list, every detailed size class", "rows": len(web_rows)},
        "keys": ["naics", "state", "size_min_employees", "size_max_employees"],
        "gaps": [
            "Receipts are gross. For freight arrangement / brokerage (NAICS 4885, 488510) they include purchased "
            "transportation, so receipts per employee overstate a broker's net revenue (review caveat).",
            "2022 is the latest receipts year; employment-only SUSB years after 2022 carry no receipts.",
            "State rows use 9 broad size classes; detailed classes exist only for U.S. rows below the sector level.",
            "Ratios for small classes are noisy (noise flags) and swing widely (e.g. tiny airlines); use with est.",
            "SUSB uses NAICS 2017; codes revised in NAICS 2022 (e.g. retail 447/454) differ from QCEW.",
            "Size classes are enterprise (whole company) employment, not establishment size.",
        ],
        "person_rule": "Not applicable: statistical aggregates, no organisation or person rows.",
        "person_rows_dropped": 0,
        "runtime_s": round(time.time() - t0, 1),
        "script": "data/public/fetch/%s.py" % DATASET,
    }
    with open(PROV_PATH, "w") as f:
        json.dump(prov, f, indent=1, ensure_ascii=False)
        f.write("\n")
    if not a.keep_raw:
        for p in paths.values():
            os.remove(p)
    log("done in %.0fs" % (time.time() - t0))


if __name__ == "__main__":
    main()
