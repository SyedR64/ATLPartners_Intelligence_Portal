#!/usr/bin/env python3
"""census_business_patterns: market-size context for the ATL sectors from three official aggregate sources.

Sources (all keyless, U.S. government works, no company or person rows)
    1. Census County Business Patterns (CBP) 2023, county file
       https://www2.census.gov/programs-surveys/cbp/datasets/2023/cbp23co.zip  (one member, cbp23co.txt)
       county x NAICS: establishments, mid-March employment, Q1 and annual payroll, establishments by size class.
    2. Census Statistics of U.S. Businesses (SUSB) 2021
       a) https://www2.census.gov/programs-surveys/susb/datasets/2021/us_state_naics_detailedsizes_2021.txt
          U.S. x NAICS (2-6 digit) by detailed enterprise employment size (25 classes); states only at sector level.
       b) https://www2.census.gov/programs-surveys/susb/datasets/2021/us_state_6digitnaics_2021.txt
          U.S. and states x NAICS (2-6 digit) by 9 broader enterprise size classes. Added because file (a) has no
          state rows below the 2-digit sector, so it cannot give state x sector-NAICS figures on its own.
    3. BLS Quarterly Census of Employment and Wages (QCEW) 2025 annual averages, by-industry zip
       https://data.bls.gov/cew/data/files/2025/csv/2025_annual_by_industry.zip  (one CSV per industry code)
       Only the members for the kept NAICS codes are opened and streamed; the rest of the zip is never read.

Filter (market context only, so the entity-key filter does not apply: there are no company rows)
    A NAICS code is kept when it is a sector code or a 4-digit parent of one:
      prefixes 3364, 4811, 4812, 4881, 484, 4885, 4931, 492, 48832, 48833 (the prefix code itself and every
      code below it); exact codes 336992, 332992, 332993, 332994, 334511, 334220, 333924, 811310, 811219,
      424710, 424720, 454310, 447190, 457110, 457120, 457210, 532411, 522220, 532490, 541330, 541715, 541712,
      561210; and the 4-digit parents of those exact codes and of the 5-digit prefixes (e.g. 3329, 3345, 4247,
      4571, 4572, 4543, 4471, 5324, 5413, 5417, 5612, 4883). Intermediate 5-digit parents are not kept.
      Also kept: 811210, the NAICS 2022 code that absorbed 811219 (QCEW uses NAICS 2022; CBP 2023 and
      SUSB 2021 still use NAICS 2017).
    CBP: every county row with a kept NAICS. SUSB: U.S. and state rows with a kept NAICS, all size classes.
    QCEW: rows for the U.S. (US000) and the states/DC/PR/VI (SS000), private ownership (own_code 5), all sizes.

Suppression
    CBP 2023 publishes noise flags (G/H/J) and 'N' (not available) for size-class counts: 'N' -> null.
    SUSB flags D/S mean the value was withheld and set to 0: employment / payroll -> null (never 0).
    QCEW disclosure_code 'N' means not disclosed (values set to 0): employment, wages and pay -> null; the
    establishment count is kept because BLS publishes it. Location quotient and over-the-year values follow
    their own disclosure codes the same way.

Outputs
    stage  <stage-dir>/cbp_county.jsonl.gz, susb_state.jsonl.gz, qcew.jsonl.gz, fetch_meta.json
    web    data/public/web/census_business_patterns.json  (national totals per kept NAICS)
    prov   data/public/provenance/census_business_patterns.json
    Raw files go to <raw-dir>, are hashed while downloading and deleted after their stage table is written.

Usage
    python3 data/public/fetch/census_business_patterns.py [--raw-dir DIR] [--stage-dir DIR] [--retrieved YYYY-MM-DD]
                                                          [--keep-raw]
"""
import argparse
import csv
import datetime as dt
import email.utils
import gzip
import hashlib
import io
import json
import os
import re
import sys
import time
import urllib.request
import zipfile

DATASET = "census_business_patterns"
UA = "ATL-public-data/1.0"
HOME = os.path.expanduser("~")
REPO = os.path.abspath(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", ".."))
DEFAULT_RAW = os.path.join(HOME, "ATL", "public-data-cache", "raw", DATASET)
DEFAULT_STAGE = os.path.join(HOME, "ATL", "public-data-cache", "stage", DATASET)
WEB_PATH = os.path.join(REPO, "data", "public", "web", DATASET + ".json")
PROV_PATH = os.path.join(REPO, "data", "public", "provenance", DATASET + ".json")

CBP_YEAR = 2023
SUSB_YEAR = 2021
QCEW_YEAR = 2025
CBP_URL = "https://www2.census.gov/programs-surveys/cbp/datasets/%d/cbp%02dco.zip" % (CBP_YEAR, CBP_YEAR % 100)
SUSB_DETAIL_URL = ("https://www2.census.gov/programs-surveys/susb/datasets/%d/us_state_naics_detailedsizes_%d.txt"
                   % (SUSB_YEAR, SUSB_YEAR))
SUSB_6DIGIT_URL = ("https://www2.census.gov/programs-surveys/susb/datasets/%d/us_state_6digitnaics_%d.txt"
                   % (SUSB_YEAR, SUSB_YEAR))
QCEW_URL = "https://data.bls.gov/cew/data/files/%d/csv/%d_annual_by_industry.zip" % (QCEW_YEAR, QCEW_YEAR)

PREFIXES = ["3364", "4811", "4812", "4881", "484", "4885", "4931", "492", "48832", "48833"]
EXACT = ["336992", "332992", "332993", "332994", "334511", "334220", "333924", "811310", "811219", "424710",
         "424720", "454310", "447190", "457110", "457120", "457210", "532411", "522220", "532490", "541330",
         "541715", "541712", "561210"]
# NAICS 2022 successor of a sector code that NAICS 2022 retired: 811211-811219 were merged into 811210, so
# QCEW (NAICS 2022) has no 811219. 811210 is broader (it also holds consumer electronics repair).
SUCCESSORS_2022 = {"811210": "811219"}
PARENTS4 = sorted({c[:4] for c in EXACT} | {p[:4] for p in PREFIXES if len(p) > 4})
EXACT_SET = set(EXACT) | set(SUCCESSORS_2022)
PARENTS4_SET = set(PARENTS4)

STATE_FIPS = {
    "01": "AL", "02": "AK", "04": "AZ", "05": "AR", "06": "CA", "08": "CO", "09": "CT", "10": "DE", "11": "DC",
    "12": "FL", "13": "GA", "15": "HI", "16": "ID", "17": "IL", "18": "IN", "19": "IA", "20": "KS", "21": "KY",
    "22": "LA", "23": "ME", "24": "MD", "25": "MA", "26": "MI", "27": "MN", "28": "MS", "29": "MO", "30": "MT",
    "31": "NE", "32": "NV", "33": "NH", "34": "NJ", "35": "NM", "36": "NY", "37": "NC", "38": "ND", "39": "OH",
    "40": "OK", "41": "OR", "42": "PA", "44": "RI", "45": "SC", "46": "SD", "47": "TN", "48": "TX", "49": "UT",
    "50": "VT", "51": "VA", "53": "WA", "54": "WV", "55": "WI", "56": "WY", "72": "PR", "78": "VI",
}

CBP_SIZE_COLS = [("n<5", "est_lt5"), ("n5_9", "est_5_9"), ("n10_19", "est_10_19"), ("n20_49", "est_20_49"),
                 ("n50_99", "est_50_99"), ("n100_249", "est_100_249"), ("n250_499", "est_250_499"),
                 ("n500_999", "est_500_999"), ("n1000", "est_1000_plus"), ("n1000_1", "est_1000_1499"),
                 ("n1000_2", "est_1500_2499"), ("n1000_3", "est_2500_4999"), ("n1000_4", "est_5000_plus")]


def log(msg):
    print("[%s] %s" % (DATASET, msg), file=sys.stderr, flush=True)


def keep_naics(code):
    """True when a digits-only NAICS code is a sector code (or below a sector prefix) or a 4-digit parent."""
    if not code or not code.isdigit():
        return False
    if code in EXACT_SET or code in PARENTS4_SET:
        return True
    return any(code.startswith(p) for p in PREFIXES)


def http_get(url, timeout=300):
    req = urllib.request.Request(url, headers={"User-Agent": UA})
    return urllib.request.urlopen(req, timeout=timeout)


def download(url, dest, tries=3):
    """Stream url to dest; return dict(bytes, sha256, last_modified ISO date or None)."""
    for attempt in range(1, tries + 1):
        try:
            h = hashlib.sha256()
            n = 0
            with http_get(url) as r, open(dest, "wb") as f:
                ctype = r.headers.get("Content-Type", "")
                if "html" in ctype.lower():
                    raise IOError("got HTML instead of data (%s)" % ctype)
                lm = r.headers.get("Last-Modified")
                expected = r.headers.get("Content-Length")
                while True:
                    chunk = r.read(1 << 20)
                    if not chunk:
                        break
                    h.update(chunk)
                    f.write(chunk)
                    n += len(chunk)
            if expected and int(expected) != n:
                raise IOError("short read %d of %s bytes" % (n, expected))
            lm_iso = None
            if lm:
                try:
                    lm_iso = email.utils.parsedate_to_datetime(lm).date().isoformat()
                except Exception:  # noqa: BLE001
                    lm_iso = None
            log("downloaded %s (%d bytes)" % (os.path.basename(dest), n))
            return {"bytes": n, "sha256": h.hexdigest(), "last_modified": lm_iso}
        except Exception as e:  # noqa: BLE001 - retry any network error
            log("download attempt %d failed for %s: %s" % (attempt, url, e))
            if os.path.exists(dest):
                os.remove(dest)
            if attempt == tries:
                raise
            time.sleep(10 * attempt)


def to_int(v):
    v = (v or "").strip().replace(",", "")
    if not v:
        return None
    try:
        return int(v)
    except ValueError:
        try:
            return int(round(float(v)))
        except ValueError:
            return None


def to_float(v):
    v = (v or "").strip().replace(",", "")
    if not v:
        return None
    try:
        return float(v)
    except ValueError:
        return None


class Writer:
    def __init__(self, path):
        self.path = path
        self.tmp = path + ".tmp"
        self.f = gzip.open(self.tmp, "wt", encoding="utf-8")
        self.n = 0

    def write(self, obj):
        self.f.write(json.dumps(obj, separators=(",", ":"), sort_keys=False) + "\n")
        self.n += 1

    def close(self):
        self.f.close()
        os.replace(self.tmp, self.path)


# ------------------------------------------------------------------------------------------------- CBP
def build_cbp(zpath, stage_dir):
    w = Writer(os.path.join(stage_dir, "cbp_county.jsonl.gz"))
    n_src = 0
    codes = set()
    counties = set()
    with zipfile.ZipFile(zpath) as z:
        members = [m for m in z.namelist() if m.lower().endswith(".txt")]
        if len(members) != 1:
            raise SystemExit("CBP zip: expected one .txt member, found %s" % members)
        with z.open(members[0]) as raw:
            rd = csv.reader(io.TextIOWrapper(raw, encoding="latin-1", newline=""))
            head = [h.strip().lower() for h in next(rd)]
            need = {"fipstate", "fipscty", "naics", "emp", "emp_nf", "qp1", "qp1_nf", "ap", "ap_nf", "est"}
            missing = need - set(head)
            if missing:
                raise SystemExit("CBP header changed, missing %s" % sorted(missing))
            for row in rd:
                n_src += 1
                d = dict(zip(head, row))
                code = d["naics"].replace("/", "").replace("-", "")
                if not keep_naics(code):
                    continue
                st = d["fipstate"].zfill(2)
                cty = d["fipscty"].zfill(3)
                ap = to_int(d["ap"])
                qp1 = to_int(d["qp1"])
                rec = {
                    "year": CBP_YEAR,
                    "state": STATE_FIPS.get(st),
                    "state_fips": st,
                    "county_fips": st + cty,
                    "naics": code,
                    "naics_level": len(code),
                    "establishments": to_int(d["est"]),
                    "employment": to_int(d["emp"]),
                    "employment_noise_flag": d["emp_nf"] or None,
                    "q1_payroll_usd": qp1 * 1000 if qp1 is not None else None,
                    "q1_payroll_noise_flag": d["qp1_nf"] or None,
                    "annual_payroll_usd": ap * 1000 if ap is not None else None,
                    "annual_payroll_noise_flag": d["ap_nf"] or None,
                }
                for src, dst in CBP_SIZE_COLS:
                    v = d.get(src, "")
                    rec[dst] = to_int(v) if v and v.strip().upper() != "N" else None
                rec["as_of"] = "%d-12-31" % CBP_YEAR
                w.write(rec)
                codes.add(code)
                counties.add(st + cty)
    w.close()
    log("cbp_county: %d of %d rows kept (%d NAICS codes, %d counties)" % (w.n, n_src, len(codes), len(counties)))
    return {"rows_source": n_src, "rows_kept": w.n, "naics_codes": sorted(codes), "counties": len(counties)}


# ------------------------------------------------------------------------------------------------- SUSB
def susb_rows(path, source_file):
    with open(path, encoding="latin-1", newline="") as f:
        rd = csv.DictReader(f)
        need = {"STATE", "NAICS", "ENTRSIZE", "FIRM", "ESTB", "EMPL", "EMPLFL_N", "PAYR", "PAYRFL_N", "NAICSDSCR",
                "ENTRSIZEDSCR"}
        missing = need - set(rd.fieldnames or [])
        if missing:
            raise SystemExit("SUSB header changed in %s, missing %s" % (source_file, sorted(missing)))
        for d in rd:
            yield d


def susb_record(d, source_file):
    st = d["STATE"].strip().zfill(2)
    code = d["NAICS"].strip()
    ef = (d["EMPLFL_N"] or "").strip() or None
    pf = (d["PAYRFL_N"] or "").strip() or None
    withheld_e = ef in ("D", "S")
    withheld_p = pf in ("D", "S")
    payr = to_int(d["PAYR"])
    size_desc = (d["ENTRSIZEDSCR"] or "").strip()
    size_class = re.sub(r"^\d+:\s*", "", size_desc)
    return {
        "year": SUSB_YEAR,
        "geo_level": "us" if st == "00" else "state",
        "state": None if st == "00" else STATE_FIPS.get(st),
        "state_fips": st,
        "naics": code,
        "naics_level": len(code),
        "naics_title": (d["NAICSDSCR"] or "").strip() or None,
        "size_code": d["ENTRSIZE"].strip(),
        "size_class": size_class or None,
        "firms": to_int(d["FIRM"]),
        "establishments": to_int(d["ESTB"]),
        "employment": None if withheld_e else to_int(d["EMPL"]),
        "employment_flag": ef,
        "annual_payroll_usd": None if (withheld_p or payr is None) else payr * 1000,
        "payroll_flag": pf,
        "source_file": source_file,
        "as_of": "%d-12-31" % SUSB_YEAR,
    }


def build_susb(detail_path, six_path, stage_dir):
    w = Writer(os.path.join(stage_dir, "susb_state.jsonl.gz"))
    seen = {}
    stats = {"detail_rows_source": 0, "detail_rows_kept": 0, "sixdigit_rows_source": 0, "sixdigit_rows_kept": 0,
             "sixdigit_duplicates_skipped": 0, "duplicate_value_mismatches": 0, "withheld_values_nulled": 0}
    f_detail = os.path.basename(detail_path)
    f_six = os.path.basename(six_path)
    for path, fname, tag in ((detail_path, f_detail, "detail"), (six_path, f_six, "sixdigit")):
        for d in susb_rows(path, fname):
            stats[tag + "_rows_source"] += 1
            code = d["NAICS"].strip()
            if not keep_naics(code):
                continue
            rec = susb_record(d, fname)
            key = (rec["state_fips"], code, rec["size_code"])
            if key in seen:
                # the U.S. rows of the 6-digit file repeat size classes the detailed file already has
                stats["sixdigit_duplicates_skipped"] += 1
                prev = seen[key]
                if (prev["firms"], prev["establishments"], prev["employment"]) != \
                        (rec["firms"], rec["establishments"], rec["employment"]):
                    stats["duplicate_value_mismatches"] += 1
                continue
            seen[key] = {"firms": rec["firms"], "establishments": rec["establishments"],
                         "employment": rec["employment"]}
            if rec["employment_flag"] in ("D", "S") or rec["payroll_flag"] in ("D", "S"):
                stats["withheld_values_nulled"] += 1
            w.write(rec)
            stats[tag + "_rows_kept"] += 1
    w.close()
    stats["rows_kept"] = w.n
    stats["rows_source"] = stats["detail_rows_source"] + stats["sixdigit_rows_source"]
    log("susb_state: %d rows kept (%s)" % (w.n, stats))
    return stats


# ------------------------------------------------------------------------------------------------- QCEW
MEMBER_RE = re.compile(r"/%d\.annual (\S+) NAICS (\S+) (.*)\.csv$" % QCEW_YEAR)


def build_qcew(zpath, stage_dir):
    w = Writer(os.path.join(stage_dir, "qcew.jsonl.gz"))
    stats = {"members_in_zip": 0, "members_read": 0, "rows_source": 0, "not_disclosed_rows": 0}
    codes = set()
    with zipfile.ZipFile(zpath) as z:
        names = [n for n in z.namelist() if n.lower().endswith(".csv")]
        stats["members_in_zip"] = len(names)
        wanted = []
        for n in names:
            m = MEMBER_RE.search(n)
            if m and keep_naics(m.group(1)):
                wanted.append((m.group(1), n))
        wanted.sort()
        for code, name in wanted:
            stats["members_read"] += 1
            with z.open(name) as raw:
                rd = csv.DictReader(io.TextIOWrapper(raw, encoding="utf-8", newline=""))
                for d in rd:
                    stats["rows_source"] += 1
                    if d.get("own_code") != "5" or d.get("size_code", "0") != "0":
                        continue
                    if (d.get("industry_code") or "").strip() != code:
                        continue
                    af = d.get("area_fips", "")
                    if af == "US000":
                        geo, st = "us", None
                    elif len(af) == 5 and af.endswith("000") and af[:2] in STATE_FIPS:
                        geo, st = "state", STATE_FIPS[af[:2]]
                    else:
                        continue
                    nd = (d.get("disclosure_code") or "").strip() == "N"
                    lq_nd = (d.get("lq_disclosure_code") or "").strip() == "N"
                    oty_nd = (d.get("oty_disclosure_code") or "").strip() == "N"
                    if nd:
                        stats["not_disclosed_rows"] += 1
                    title = (d.get("industry_title") or "").strip()
                    title = re.sub(r"^NAICS\s+\S+\s+", "", title) or None
                    rec = {
                        "year": int(d["year"]) if (d.get("year") or "").isdigit() else QCEW_YEAR,
                        "geo_level": geo,
                        "area_fips": af,
                        "state": st,
                        "naics": code,
                        "naics_level": len(code),
                        "industry_title": title,
                        "ownership": "private",
                        "disclosed": not nd,
                        "establishments": to_int(d.get("annual_avg_estabs_count")),
                        "employment": None if nd else to_int(d.get("annual_avg_emplvl")),
                        "total_wages_usd": None if nd else to_int(d.get("total_annual_wages")),
                        "avg_annual_pay_usd": None if nd else to_int(d.get("avg_annual_pay")),
                        "avg_weekly_wage_usd": None if nd else to_int(d.get("annual_avg_wkly_wage")),
                        "employment_lq": None if (nd or lq_nd) else to_float(d.get("lq_annual_avg_emplvl")),
                        "employment_yoy_pct": None if (nd or oty_nd) else
                        to_float(d.get("oty_annual_avg_emplvl_pct_chg")),
                        "as_of": "%d-12-31" % QCEW_YEAR,
                    }
                    w.write(rec)
                    codes.add(code)
    w.close()
    stats["rows_kept"] = w.n
    stats["naics_codes"] = sorted(codes)
    log("qcew: %d rows kept from %d members (%s rows read)" % (w.n, stats["members_read"], stats["rows_source"]))
    return stats


# ------------------------------------------------------------------------------------------------- web
def read_stage(path):
    with gzip.open(path, "rt", encoding="utf-8") as f:
        for line in f:
            yield json.loads(line)


def build_web(stage_dir, retrieved, qcew_last_modified):
    qcew_us = {}
    for r in read_stage(os.path.join(stage_dir, "qcew.jsonl.gz")):
        if r["geo_level"] == "us":
            qcew_us[r["naics"]] = r
    susb_tot, susb_lt20 = {}, {}
    for r in read_stage(os.path.join(stage_dir, "susb_state.jsonl.gz")):
        if r["geo_level"] != "us":
            continue
        if r["size_code"] == "01":
            susb_tot[r["naics"]] = r
        elif r["size_code"] == "33":
            susb_lt20[r["naics"]] = r
    rows = []
    n_qcew = n_susb = 0
    for code in sorted(set(qcew_us) | set(susb_tot)):
        q = qcew_us.get(code)
        s = susb_tot.get(code)
        title = (q or {}).get("industry_title") or (s or {}).get("naics_title")
        if q and q["employment"] is not None:
            src, year = "BLS QCEW (private)", q["year"]
            est, emp, pay = q["establishments"], q["employment"], q["avg_annual_pay_usd"]
            yoy = q["employment_yoy_pct"]
            n_qcew += 1
        elif s:
            src, year = "Census SUSB", s["year"]
            est, emp = s["establishments"], s["employment"]
            pay = int(round(s["annual_payroll_usd"] / emp)) if (emp and s["annual_payroll_usd"] is not None) else None
            yoy = None
            n_susb += 1
        else:
            continue
        firms = s["firms"] if s else None
        lt20 = susb_lt20.get(code)
        lt20_pct = round(100.0 * lt20["firms"] / firms, 1) if (lt20 and firms and lt20["firms"] is not None) else None
        rows.append([code, title, len(code), src, year, est, emp, pay, yoy,
                     SUSB_YEAR if s else None, firms, lt20_pct])
    note = ("National totals per kept NAICS code (the ATL sector codes, every code below a sector prefix, and the "
            "4-digit parents), one row per code, sorted by NAICS. establishments, employment (annual average) and "
            "avg_annual_pay_usd come from BLS QCEW %d annual averages, private ownership, U.S. total, when BLS "
            "discloses them (source 'BLS QCEW (private)', year %d). Codes QCEW does not publish (2017-NAICS codes "
            "retired in NAICS 2022: 4471, 447190, 4543, 454310, 811219; or undisclosed cells) fall back to Census SUSB %d "
            "U.S. totals (source 'Census SUSB', year %d; avg_annual_pay_usd = SUSB annual payroll / employment, "
            "derived here; SUSB counts employer firms' establishments, mid-March employment, all ownerships). "
            "employment_yoy_pct is QCEW's over-the-year change. firms and firms_lt20_pct (share of firms with "
            "fewer than 20 employees, enterprise size) are from SUSB %d U.S. rows and use NAICS 2017; QCEW uses "
            "NAICS 2022 (its 811210 replaces 811211-811219 and is broader than 811219; 457110/457120/457210 replace "
            "447110/447190/454310). Parent and child codes overlap (e.g. 4885 = 48851 = 488510): do not add rows. "
            "source_as_of is the end of the oldest reference year shown (SUSB %d); QCEW figures are for %d (BLS file "
            "last modified %s). Aggregates only: no company is named."
            % (QCEW_YEAR, QCEW_YEAR, SUSB_YEAR, SUSB_YEAR, SUSB_YEAR, SUSB_YEAR, QCEW_YEAR, qcew_last_modified))
    web = {
        "dataset": DATASET,
        "title": "Sector market size: U.S. establishments, employment and pay by NAICS (BLS QCEW %d, Census SUSB %d)"
                 % (QCEW_YEAR, SUSB_YEAR),
        "source_url": "https://www.bls.gov/cew/downloadable-data-files.htm",
        "retrieved": retrieved,
        "source_as_of": "%d-12-31" % SUSB_YEAR,
        "note": note,
        "cols": ["naics", "industry", "naics_level", "source", "year", "establishments", "employment",
                 "avg_annual_pay_usd", "employment_yoy_pct", "firms_year", "firms", "firms_lt20_pct"],
        "rows": rows,
    }
    with open(WEB_PATH, "w", encoding="utf-8") as f:
        json.dump(web, f, separators=(",", ":"))
        f.write("\n")
    log("web: %d rows (%d from QCEW, %d from SUSB), %d bytes" % (len(rows), n_qcew, n_susb, os.path.getsize(WEB_PATH)))
    return {"rows": len(rows), "from_qcew": n_qcew, "from_susb": n_susb}


# ------------------------------------------------------------------------------------------------- provenance
def build_prov(meta, retrieved):
    src = meta["sources"]
    cbp, susb, qcew, web = meta["cbp"], meta["susb"], meta["qcew"], meta["web"]

    def s_entry(key, url, fname, as_of, note):
        e = src[key]
        return {"url": url, "file": fname, "retrieved": retrieved, "bytes": e["bytes"], "sha256": e["sha256"],
                "file_last_modified": e["last_modified"], "source_as_of": as_of, "source_as_of_note": note}

    cbp_codes_missing = sorted(set(EXACT) - set(cbp["naics_codes"]))
    q_codes_missing = sorted(set(EXACT) - set(qcew["naics_codes"]))
    # CBP switched NAICS vintage later than QCEW: detect it from the codes present
    cbp_vintage = "2022" if any(c.startswith("457") for c in cbp["naics_codes"]) else "2017"
    prov = {
        "dataset": DATASET,
        "title": "Sector market size: Census County Business Patterns %d, Statistics of U.S. Businesses %d, "
                 "BLS QCEW %d annual averages" % (CBP_YEAR, SUSB_YEAR, QCEW_YEAR),
        "publisher": "U.S. Census Bureau (CBP, SUSB); U.S. Bureau of Labor Statistics (QCEW)",
        "sources": [
            s_entry("cbp", CBP_URL, os.path.basename(CBP_URL), "%d-12-31" % CBP_YEAR,
                    "Reference year %d (employment is the pay period including March 12; payroll is calendar %d). "
                    "Census gives a year, not a date: the last day of the year is used. File last modified %s."
                    % (CBP_YEAR, CBP_YEAR, src["cbp"]["last_modified"])),
            s_entry("susb_detail", SUSB_DETAIL_URL, os.path.basename(SUSB_DETAIL_URL), "%d-12-31" % SUSB_YEAR,
                    "Reference year %d (March employment, calendar-year payroll); last day of the year used. File "
                    "last modified %s. The %d detailed-size state file returned 404 on %s, so %d is the latest."
                    % (SUSB_YEAR, src["susb_detail"]["last_modified"], SUSB_YEAR + 1, retrieved, SUSB_YEAR)),
            s_entry("susb_6digit", SUSB_6DIGIT_URL, os.path.basename(SUSB_6DIGIT_URL), "%d-12-31" % SUSB_YEAR,
                    "Reference year %d; last day of the year used. File last modified %s."
                    % (SUSB_YEAR, src["susb_6digit"]["last_modified"])),
            s_entry("qcew", QCEW_URL, os.path.basename(QCEW_URL), "%d-12-31" % QCEW_YEAR,
                    "Annual averages for calendar %d; last day of the year used. File last modified %s."
                    % (QCEW_YEAR, src["qcew"]["last_modified"])),
        ],
        "licence": "U.S. government works, public domain. Census: 'Data and statistics published by the Census "
                   "Bureau are in the public domain' (https://www.census.gov/about/policies/open-gov/open-data.html). "
                   "BLS: 'BLS data are in the public domain' and may be reused with attribution "
                   "(https://www.bls.gov/opub/copyright-information.htm).",
        "refresh": "CBP: annual, about 18 months after the reference year (2024 county file not yet posted on %s: "
                   "the cbp24co.zip URL returns an HTML page). SUSB: annual, about two years after the reference "
                   "year. QCEW: quarterly; annual averages about eight months after the year ends (%d annual file "
                   "last modified %s). Re-run this script after each release (update the *_YEAR constants)."
                   % (retrieved, QCEW_YEAR, src["qcew"]["last_modified"]),
        "filters": "Market context only: no company, facility or person rows, so the entity-key filter does not "
                   "apply. Kept NAICS: the sector prefixes %s (the prefix code and every code below it), the exact "
                   "codes %s, the NAICS 2022 code 811210 (it absorbed 811219; QCEW has no 811219), and the 4-digit "
                   "parents %s. Intermediate 5-digit parents of exact codes are not kept. "
                   "CBP: every county row (all states and DC; county 999 = statewide, county not identified) with a "
                   "kept NAICS; NAICS codes in the file are padded with '/' and '-' (e.g. '4841//'), which are "
                   "stripped. SUSB: from the detailed-size file, every row with a kept NAICS (only U.S. rows exist "
                   "below the 2-digit sector, so this gives U.S. x NAICS x 25 detailed size classes); from the "
                   "6-digit file, every U.S. and state row with a kept NAICS (9 broader size classes). U.S. rows "
                   "whose (NAICS, size code) the detailed file already gave are skipped in the 6-digit file. QCEW: "
                   "only the zip members whose industry code is kept are opened; rows kept are own_code 5 (private), "
                   "size_code 0 (all sizes), area US000 (U.S.) or SS000 (50 states, DC, PR, VI). Federal, state and "
                   "local government rows and county/MSA rows are dropped. Suppressed or withheld values are null, "
                   "never 0 or a guess (see each table's fields)."
                   % (", ".join(PREFIXES), ", ".join(EXACT), ", ".join(PARENTS4)),
        "tables": {
            "cbp_county": {
                "rows_source": cbp["rows_source"], "rows_kept": cbp["rows_kept"],
                "level": "county x NAICS (market aggregate)",
                "fields": {
                    "year": "reference year (int)",
                    "state": "2-letter state code from fipstate",
                    "state_fips": "fipstate, 2 digits",
                    "county_fips": "fipstate + fipscty, 5 digits (county 999 = statewide, not county-specific)",
                    "naics": "NAICS %s code (detected from the codes present), padding '/' and '-' stripped (2-6 "
                             "digits)" % cbp_vintage,
                    "naics_level": "number of digits in naics",
                    "establishments": "est: number of establishments",
                    "employment": "emp: mid-March employees, with noise infusion",
                    "employment_noise_flag": "emp_nf: G = under 2% noise, H = 2 to under 5%, J = 5% or more",
                    "q1_payroll_usd": "qp1 x 1000: first-quarter payroll, dollars, with noise",
                    "q1_payroll_noise_flag": "qp1_nf (G/H/J as above)",
                    "annual_payroll_usd": "ap x 1000: annual payroll, dollars, with noise",
                    "annual_payroll_noise_flag": "ap_nf (G/H/J as above)",
                    "est_lt5": "n<5: establishments with under 5 employees; null where Census shows N (not available)",
                    "est_5_9": "n5_9 (null where N)", "est_10_19": "n10_19 (null where N)",
                    "est_20_49": "n20_49 (null where N)", "est_50_99": "n50_99 (null where N)",
                    "est_100_249": "n100_249 (null where N)", "est_250_499": "n250_499 (null where N)",
                    "est_500_999": "n500_999 (null where N)", "est_1000_plus": "n1000: 1,000 or more (null where N)",
                    "est_1000_1499": "n1000_1 (null where N)", "est_1500_2499": "n1000_2 (null where N)",
                    "est_2500_4999": "n1000_3 (null where N)", "est_5000_plus": "n1000_4 (null where N)",
                    "as_of": "last day of the reference year (ISO date)",
                },
                "naics_codes_found": len(cbp["naics_codes"]),
                "counties": cbp["counties"],
            },
            "susb_state": {
                "rows_source": susb["rows_source"], "rows_kept": susb["rows_kept"],
                "rows_source_note": "detailed-size file %d rows read, %d kept; 6-digit file %d rows read, %d kept, "
                                    "%d U.S. duplicates of detailed-file rows skipped (%d of them with different "
                                    "values); %d kept rows had a withheld (D/S) value set to null."
                                    % (susb["detail_rows_source"], susb["detail_rows_kept"],
                                       susb["sixdigit_rows_source"], susb["sixdigit_rows_kept"],
                                       susb["sixdigit_duplicates_skipped"], susb["duplicate_value_mismatches"],
                                       susb["withheld_values_nulled"]),
                "level": "U.S. or state x NAICS x enterprise employment size class (market aggregate)",
                "fields": {
                    "year": "reference year (int)",
                    "geo_level": "'us' (STATE 00) or 'state'",
                    "state": "2-letter state code (null for the U.S. rows)",
                    "state_fips": "STATE, 2 digits ('00' = United States)",
                    "naics": "NAICS 2017 code (2-6 digits)",
                    "naics_level": "number of digits in naics",
                    "naics_title": "NAICSDSCR",
                    "size_code": "ENTRSIZE: enterprise employment size code (01 = total, 02 = <5, 33 = <20, "
                                 "37 = <500 ...; same codes in both files)",
                    "size_class": "ENTRSIZEDSCR without its leading sort number, e.g. '<5', '20-99', '5,000+'",
                    "firms": "FIRM: number of firms (enterprises) in the size class",
                    "establishments": "ESTB: establishments of those firms",
                    "employment": "EMPL: mid-March employment with noise; null when EMPLFL_N is D or S (withheld)",
                    "employment_flag": "EMPLFL_N: G/H/J noise level, D/S withheld",
                    "annual_payroll_usd": "PAYR x 1000: annual payroll, dollars; null when PAYRFL_N is D or S",
                    "payroll_flag": "PAYRFL_N (as employment_flag)",
                    "source_file": "which SUSB file the row came from",
                    "as_of": "last day of the reference year (ISO date)",
                },
            },
            "qcew": {
                "rows_source": qcew["rows_source"], "rows_kept": qcew["rows_kept"],
                "rows_source_note": "rows read in the %d zip members opened (of %d CSV members in the zip; the "
                                    "others are other industries and were not read). %d kept rows are not "
                                    "disclosed (employment, wages and pay null)."
                                    % (qcew["members_read"], qcew["members_in_zip"], qcew["not_disclosed_rows"]),
                "level": "U.S. or state x NAICS, private ownership (market aggregate)",
                "fields": {
                    "year": "year (int)",
                    "geo_level": "'us' or 'state'",
                    "area_fips": "area_fips: US000 or SS000",
                    "state": "2-letter state code (null for the U.S.)",
                    "naics": "industry_code, NAICS 2022 (3-6 digits)",
                    "naics_level": "number of digits in naics",
                    "industry_title": "industry_title without the 'NAICS <code>' prefix",
                    "ownership": "'private' (own_code 5)",
                    "disclosed": "false when disclosure_code is N (BLS withheld employment and wages)",
                    "establishments": "annual_avg_estabs_count: annual average number of establishments "
                                      "(published even when other values are withheld)",
                    "employment": "annual_avg_emplvl: annual average employment (null when not disclosed)",
                    "total_wages_usd": "total_annual_wages, dollars (null when not disclosed)",
                    "avg_annual_pay_usd": "avg_annual_pay, dollars (null when not disclosed)",
                    "avg_weekly_wage_usd": "annual_avg_wkly_wage, dollars (null when not disclosed)",
                    "employment_lq": "lq_annual_avg_emplvl: employment location quotient vs the U.S. "
                                     "(null when lq_disclosure_code is N)",
                    "employment_yoy_pct": "oty_annual_avg_emplvl_pct_chg: over-the-year employment change, percent "
                                          "(null when oty_disclosure_code is N)",
                    "as_of": "last day of the year (ISO date)",
                },
                "naics_codes_found": len(qcew["naics_codes"]),
            },
        },
        "keys": ["naics (6-digit and parent codes; join to company naics by prefix)", "state (2-letter)",
                 "county_fips (cbp_county)", "no company identifiers: aggregate tables"],
        "gaps": [
            "No company, facility or person rows: these are aggregates, so no entity key (UEI, DOT, CAGE, name) "
            "can match; the match rate is 0 by construction.",
            "CBP %d is the latest county file: cbp%02dco.zip answered with an HTML page on %s."
            % (CBP_YEAR, (CBP_YEAR + 1) % 100, retrieved),
            "SUSB %d is the latest state file: us_state_naics_detailedsizes_%d.txt returned HTTP 404 on %s."
            % (SUSB_YEAR, SUSB_YEAR + 1, retrieved),
            "The SUSB detailed-size file has state rows only for 2-digit sectors, which are not kept; state x "
            "sector-NAICS figures come from the 6-digit SUSB file with 9 broader size classes instead.",
            "Sector codes not present in CBP %d (NAICS %s): %s. Not present in QCEW %d (NAICS 2022): %s. "
            "541712 is a NAICS 2012 code (split into 541713/541714/541715 in 2017); 457110/457120/457210 are "
            "NAICS 2022 codes (successors of 447110/447190/454310); 811219 was merged into 811210 in NAICS 2022 "
            "(811210 is kept); a code missing for another reason has no published row in that file (CBP omits "
            "county cells it does not publish)." % (CBP_YEAR, cbp_vintage, ", ".join(cbp_codes_missing) or "none",
                                                     QCEW_YEAR, ", ".join(q_codes_missing) or "none"),
            "NAICS vintages differ: SUSB %d uses NAICS 2017, CBP %d uses NAICS %s, QCEW %d uses NAICS 2022. Gasoline "
            "stations and fuel dealers are 4471/447190/4543/454310 in CBP and SUSB but 4571/457110/457120/"
            "4572/457210 in QCEW; electronic and precision equipment repair is 811219 in CBP/SUSB and 811210 in "
            "QCEW." % (SUSB_YEAR, CBP_YEAR, cbp_vintage, QCEW_YEAR),
            "QCEW county and MSA rows were not kept (task scope: U.S. and states); CBP gives the county view.",
        ],
        "script": "data/public/fetch/%s.py" % DATASET,
        "person_rule": "Not applicable: the sources publish only aggregate counts by area, industry and size class; "
                       "there are no company, person or facility rows, names, identifiers or contact fields.",
        "person_rows_dropped": 0,
        "web": {"rows": web["rows"], "rows_from_qcew": web["from_qcew"], "rows_from_susb": web["from_susb"],
                "rule": "one row per kept NAICS code with U.S. totals; QCEW %d private when disclosed, else SUSB %d"
                        % (QCEW_YEAR, SUSB_YEAR)},
    }
    with open(PROV_PATH, "w", encoding="utf-8") as f:
        json.dump(prov, f, indent=1)
        f.write("\n")
    log("provenance written")


# ------------------------------------------------------------------------------------------------- main
def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--raw-dir", default=DEFAULT_RAW)
    ap.add_argument("--stage-dir", default=DEFAULT_STAGE)
    ap.add_argument("--retrieved", default=dt.date.today().isoformat())
    ap.add_argument("--keep-raw", action="store_true")
    args = ap.parse_args()
    os.makedirs(args.raw_dir, exist_ok=True)
    os.makedirs(args.stage_dir, exist_ok=True)

    meta = {"sources": {}}

    def fetch(key, url):
        dest = os.path.join(args.raw_dir, os.path.basename(url))
        meta["sources"][key] = download(url, dest)
        return dest

    def drop(path):
        if not args.keep_raw and os.path.exists(path):
            os.remove(path)

    p = fetch("cbp", CBP_URL)
    meta["cbp"] = build_cbp(p, args.stage_dir)
    drop(p)

    p1 = fetch("susb_detail", SUSB_DETAIL_URL)
    p2 = fetch("susb_6digit", SUSB_6DIGIT_URL)
    meta["susb"] = build_susb(p1, p2, args.stage_dir)
    drop(p1)
    drop(p2)

    p = fetch("qcew", QCEW_URL)
    meta["qcew"] = build_qcew(p, args.stage_dir)
    drop(p)

    meta["web"] = build_web(args.stage_dir, args.retrieved, meta["sources"]["qcew"]["last_modified"])
    meta["retrieved"] = args.retrieved
    with open(os.path.join(args.stage_dir, "fetch_meta.json"), "w", encoding="utf-8") as f:
        json.dump(meta, f, indent=1)
    build_prov(meta, args.retrieved)
    log("done")


if __name__ == "__main__":
    main()
