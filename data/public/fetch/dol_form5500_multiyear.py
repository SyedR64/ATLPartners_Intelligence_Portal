#!/usr/bin/env python3
"""dol_form5500_multiyear: DOL Form 5500 / 5500-SF sponsors by plan year, 2019-2024, for a headcount trend per EIN.

Source
    U.S. Department of Labor, EBSA, Form 5500 FOIA datasets (keyless bulk files, no login):
    https://www.askebsa.dol.gov/FOIA%20Files/<year>/Latest/F_5500_<year>_Latest.zip     (Form 5500)
    https://www.askebsa.dol.gov/FOIA%20Files/<year>/Latest/F_5500_SF_<year>_Latest.zip  (Form 5500-SF, small plans)
    One CSV per zip, the latest filing per plan. Read for form years 2019-2024 by default: 2019-2022 are the years the
    one-year loader (dol_form_5500, years 2023-2024) does not cover; 2023 and 2024 are read again here so the trend
    runs on one consistent key (sponsor EIN), which the one-year loader does not keep.

What is kept
    A filing counts when its plan year begins in one of the chosen years (any folder; late filings for an older plan
    year sit in a later folder), it is a single-employer plan (Form 5500 TYPE_PLAN_ENTITY_CD 2, 5500-SF
    SF_PLAN_ENTITY_CD 1; multiemployer, multiple-employer, DFE and one-participant plans are left out because their
    participants are not one sponsor's staff), the sponsor name is present, and the sponsor business code
    (BUSINESS_CODE / SF_BUSINESS_CODE, the 6-digit NAICS-based IRS code) starts with one of
    3364 336992 3329 3327 3328 481 4881 484 4885 4931 4247 3241 5413 (or is the IRS rollup 336990, which holds 336992).
    The same plan (EIN + plan number) and plan year filed more than once keeps the latest received filing.
    Columns read: sponsor name, mailing city/state/ZIP (location address as fallback), EIN, plan number (in memory
    only, for the duplicate check), business code, active and total participant counts, pension feature codes,
    plan name (in memory only: a yes/no 'stock ownership' name test), date received. Nothing else is read.

ESOP flag
    Pension feature codes per the DOL Form 5500 instructions, 'List of Plan Characteristic Codes for Lines 8a and
    8b' (checked in the 2026 instructions; 2O and 2P are filed in every plan year read, 2019-2024):
    2O 'ESOP other than a leveraged ESOP', 2P 'Leveraged ESOP', 2Q 'The employer maintaining this ESOP is an
    S corporation'. esop = 2O or 2P on any of the sponsor's plans that year; esop_s_corp = 2Q; esop_standalone =
    an ESOP-coded plan without the 401(k) code 2J (a stand-alone ESOP, not an employer-stock fund in a 401(k)).

People
    Sponsors are staged as the publisher releases them, sole proprietors and individuals included: no row or name is
    dropped or blanked because it reads as a person. Every sponsor_years and trend row carries individual (0/1): 1 when
    the sponsor name shown reads as a person's name (shared screen sam_fpds_entities.person_name_basis plus the
    two-word supplement used by exim_authorizations), with the reason in individual_basis. The web file carries the
    flag too. No signer, preparer, administrator, phone, care-of or plan-name text is read into the stage (column
    selection, not a person rule).

Outputs
    stage  <cache>/stage/dol_form5500_multiyear/sponsor_years.jsonl.gz  one row per sponsor EIN x plan year
    stage  <cache>/stage/dol_form5500_multiyear/trend.jsonl.gz          one row per sponsor EIN
    web    data/public/web/dol_form5500_multiyear.json                  largest ESOP sponsors in the kept industries
    prov   data/public/provenance/dol_form5500_multiyear.json
    Raw zips are streamed to <cache>/raw/dol_form5500_multiyear/, hashed and read as a CSV stream; kept there with
    --keep-raw, else deleted. --reuse-raw reads a zip already in the raw folder (size checked against the server).

Usage
    python3 data/public/fetch/dol_form5500_multiyear.py [--years 2019,2020,2021,2022,2023,2024] [--raw-dir DIR]
        [--stage-dir DIR] [--retrieved YYYY-MM-DD] [--keep-raw] [--reuse-raw]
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
import sys
import time
import urllib.request
import zipfile

DATASET = "dol_form5500_multiyear"
TITLE = "DOL Form 5500 plan sponsors by plan year, 2019-2024 (participant trend per sponsor)"
UA = "ATL-public-data/1.0"
BASE = "https://www.askebsa.dol.gov/FOIA%20Files/{year}/Latest/{file}"
LANDING = "https://www.dol.gov/agencies/ebsa/about-ebsa/our-activities/public-disclosure/foia/form-5500-datasets"
INSTRUCTIONS = "https://beta.dol.gov/system/files/media/forms-posters/forms/ebsa-5500-instructions-2026.pdf"
HOME = os.path.expanduser("~")
FETCH_DIR = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.abspath(os.path.join(FETCH_DIR, "..", "..", ".."))
CACHE = os.path.join(HOME, "ATL", "public-data-cache")
DEFAULT_RAW = os.path.join(CACHE, "raw", DATASET)
DEFAULT_STAGE = os.path.join(CACHE, "stage", DATASET)
FAA_AIRCRAFT = os.path.join(CACHE, "stage", "faa_registry", "aircraft.jsonl.gz")
WEB_PATH = os.path.join(REPO, "data", "public", "web", DATASET + ".json")
PROV_PATH = os.path.join(REPO, "data", "public", "provenance", DATASET + ".json")
WEB_TOP_N = 300

sys.path.insert(0, FETCH_DIR)
import sam_fpds_entities as sfe  # noqa: E402

PREFIXES = ("3364", "336992", "3329", "3327", "3328", "481", "4881", "484", "4885", "4931", "4247", "3241", "5413")
ROLLUPS = {"336990"}   # IRS code 'other transportation equipment', which holds 336992 (military armored vehicles)
ESOP_CODES = ("2O", "2P")
ESOP_NAME = re.compile(r"STOCK\s+OWNERSHIP|\bESOP\b|\bK?SOP\b", re.I)
REDACTED = re.compile(r"^(?:REDACTED|WITHHELD|N/?A|NONE|UNKNOWN|NULL|X+|\*+|-+|\.+)$", re.I)

COLS = {
    "5500": dict(begin="FORM_PLAN_YEAR_BEGIN_DATE", end="FORM_TAX_PRD", entity="TYPE_PLAN_ENTITY_CD",
                 dfe="TYPE_DFE_PLAN_ENTITY_CD", name="SPONSOR_DFE_NAME", city="SPONS_DFE_MAIL_US_CITY",
                 state="SPONS_DFE_MAIL_US_STATE", zip="SPONS_DFE_MAIL_US_ZIP", lcity="SPONS_DFE_LOC_US_CITY",
                 lstate="SPONS_DFE_LOC_US_STATE", lzip="SPONS_DFE_LOC_US_ZIP", ein="SPONS_DFE_EIN",
                 pn="SPONS_DFE_PN", code="BUSINESS_CODE", act="TOT_ACTIVE_PARTCP_CNT",
                 tot="TOT_ACT_RTD_SEP_BENEF_CNT", tot_boy="TOT_PARTCP_BOY_CNT", pen="TYPE_PENSION_BNFT_CODE",
                 wel="TYPE_WELFARE_BNFT_CODE", plan_name="PLAN_NAME", received="DATE_RECEIVED",
                 single="2"),
    "5500sf": dict(begin="SF_PLAN_YEAR_BEGIN_DATE", end="SF_TAX_PRD", entity="SF_PLAN_ENTITY_CD", dfe=None,
                   name="SF_SPONSOR_NAME", city="SF_SPONS_US_CITY", state="SF_SPONS_US_STATE",
                   zip="SF_SPONS_US_ZIP", lcity="SF_SPONS_LOC_US_CITY", lstate="SF_SPONS_LOC_US_STATE",
                   lzip="SF_SPONS_LOC_US_ZIP", ein="SF_SPONS_EIN", pn="SF_PLAN_NUM", code="SF_BUSINESS_CODE",
                   act="SF_TOT_ACT_PARTCP_EOY_CNT", tot="SF_TOT_ACT_RTD_SEP_BENEF_CNT",
                   tot_boy="SF_TOT_PARTCP_BOY_CNT", pen="SF_TYPE_PENSION_BNFT_CODE",
                   wel="SF_TYPE_WELFARE_BNFT_CODE", plan_name="SF_PLAN_NAME", received="DATE_RECEIVED",
                   single="1"),
}


def log(msg):
    print("[%s] %s" % (DATASET, msg), file=sys.stderr, flush=True)


def download(url, dest, tries=4):
    """Stream url to dest; return (bytes, sha256, Last-Modified ISO date or None). Retries with backoff."""
    for attempt in range(1, tries + 1):
        try:
            h, n = hashlib.sha256(), 0
            req = urllib.request.Request(url, headers={"User-Agent": UA})
            with urllib.request.urlopen(req, timeout=300) as r, open(dest + ".part", "wb") as f:
                lm, expected = r.headers.get("Last-Modified"), r.headers.get("Content-Length")
                while True:
                    chunk = r.read(1 << 20)
                    if not chunk:
                        break
                    h.update(chunk)
                    f.write(chunk)
                    n += len(chunk)
            if expected and int(expected) != n:
                raise IOError("short read %d of %s bytes" % (n, expected))
            os.replace(dest + ".part", dest)
            lm_iso = None
            if lm:
                try:
                    lm_iso = dt.datetime.strptime(lm, "%a, %d %b %Y %H:%M:%S %Z").date().isoformat()
                except ValueError:
                    pass
            return n, h.hexdigest(), lm_iso
        except Exception as e:  # noqa: BLE001 - retry any network error
            log("download attempt %d failed for %s: %s" % (attempt, url, e))
            if os.path.exists(dest + ".part"):
                os.remove(dest + ".part")
            if attempt == tries:
                raise
            time.sleep(15 * attempt)


def s(v):
    v = (v or "").strip()
    return v or None


def num(v):
    v = s(v)
    if v is None:
        return None
    try:
        x = float(v.replace(",", ""))
    except ValueError:
        return None
    return int(x)


def iso(v):
    v = s(v)
    return v[:10] if v and re.match(r"^\d{4}-\d{2}-\d{2}", v) else None


def zip5(v):
    d = re.sub(r"[^0-9]", "", v or "")
    return d[:5] if len(d) >= 5 else None


def st2(v):
    v = s(v)
    return v.upper() if v and re.fullmatch(r"[A-Za-z]{2}", v) else None


def in_scope(code):
    return bool(code) and (code.startswith(PREFIXES) or code in ROLLUPS)


def person_basis(name, given, surnames):
    """Shared screen first, then the narrow two-word supplement exim_authorizations uses."""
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


def read_file(form, zpath, member, years, given, surnames, counts, best, person_reasons):
    """Stream one CSV; keep the latest-received filing per (ein, plan number, plan year) in best."""
    c = COLS[form]
    with zipfile.ZipFile(zpath) as z, z.open(member) as raw:
        f = io.TextIOWrapper(raw, encoding="utf-8", errors="replace", newline="")
        for row in csv.DictReader(f):
            counts["rows_source"] += 1
            begin = iso(row.get(c["begin"]))
            py = int(begin[:4]) if begin else None
            if py not in years:
                counts["other_plan_year"] += 1
                continue
            if s(row.get(c["entity"])) != c["single"] or (c["dfe"] and s(row.get(c["dfe"]))):
                counts["not_single_employer"] += 1
                continue
            code = s(row.get(c["code"]))
            code = code if code and re.fullmatch(r"\d{6}", code) else None
            if not in_scope(code):
                counts["out_of_scope_code"] += 1
                continue
            ein = re.sub(r"[^0-9]", "", row.get(c["ein"]) or "")
            if len(ein) != 9 or ein == "000000000":
                counts["no_ein"] += 1
                continue
            name = s(row.get(c["name"]))
            if not name or REDACTED.match(name) or not re.search(r"[A-Za-z]", name):
                counts["blank_or_redacted_name"] += 1
                continue
            # people are kept as published and flagged (owner decision 2026-12-09), never dropped or blanked
            pb = person_basis(name, given, surnames)
            if pb:
                person_reasons[pb] += 1
            pen = (s(row.get(c["pen"])) or "").upper()
            codes = set(re.findall(r"[1-9][A-Z]", pen))
            city, state, z5 = s(row.get(c["city"])), st2(row.get(c["state"])), zip5(row.get(c["zip"]))
            if not (city or state or z5):
                city, state, z5 = s(row.get(c["lcity"])), st2(row.get(c["lstate"])), zip5(row.get(c["lzip"]))
            rec = {
                "ein": ein, "plan_year": py, "form": form, "name": name, "city": city, "state": state, "zip5": z5,
                "naics": code, "act": num(row.get(c["act"])), "tot": num(row.get(c["tot"])),
                "tot_boy": num(row.get(c["tot_boy"])), "as_of": iso(row.get(c["end"])),
                "received": iso(row.get(c["received"])) or "",
                "esop": bool(codes & set(ESOP_CODES)), "esop_lev": "2P" in codes, "esop_s": "2Q" in codes,
                "esop_alone": bool(codes & set(ESOP_CODES)) and "2J" not in codes,
                "esop_name": bool(ESOP_NAME.search(row.get(c["plan_name"]) or "")),
                "pension": bool(pen), "welfare": bool(s(row.get(c["wel"]))),
                "individual": 1 if pb else 0, "individual_basis": pb,
            }
            key = (ein, s(row.get(c["pn"])) or "", py)   # in memory only, never written
            cur = best.get(key)
            if cur is None:
                best[key] = rec
                counts["rows_candidate"] += 1
            else:
                counts["duplicate_filings"] += 1
                if rec["received"] > cur["received"]:
                    best[key] = rec


def build_sponsor_years(plans):
    grp = collections.defaultdict(list)
    for p in plans:
        grp[(p["ein"], p["plan_year"])].append(p)
    out = []
    for (ein, py), ps in grp.items():
        lead = max(ps, key=lambda p: (p["act"] if p["act"] is not None else -1, p["received"]))

        def mx(f):
            v = [p[f] for p in ps if p[f] is not None]
            return max(v) if v else None
        codes = collections.Counter(p["naics"] for p in ps)
        out.append({
            "ein": ein,
            "name": lead["name"],
            "city": lead["city"],
            "state": lead["state"],
            "zip5": lead["zip5"],
            "naics": codes.most_common(1)[0][0],
            "plan_year": py,
            "as_of_date": max((p["as_of"] for p in ps if p["as_of"]), default=None),
            "active_participants": mx("act"),
            "total_participants": mx("tot"),
            "total_participants_boy": mx("tot_boy"),
            "n_plans": len(ps),
            "n_pension_plans": sum(1 for p in ps if p["pension"]),
            "n_welfare_plans": sum(1 for p in ps if p["welfare"]),
            "esop": any(p["esop"] for p in ps),
            "esop_leveraged": any(p["esop_lev"] for p in ps),
            "esop_s_corp": any(p["esop_s"] for p in ps),
            "esop_standalone": any(p["esop_alone"] for p in ps),
            "esop_plan_name": any(p["esop_name"] for p in ps),
            "forms": "+".join(sorted({p["form"] for p in ps})),
            "latest_received_date": max(p["received"] for p in ps) or None,
            "individual": lead["individual"],
            "individual_basis": lead["individual_basis"],
        })
    out.sort(key=lambda r: (r["ein"], r["plan_year"]))
    return out


def build_trend(sy):
    grp = collections.defaultdict(list)
    for r in sy:
        grp[r["ein"]].append(r)
    out = []
    for ein, rs in grp.items():
        rs.sort(key=lambda r: r["plan_year"])
        first, last = rs[0], rs[-1]
        a0, a1 = first["active_participants"], last["active_participants"]
        chg = round(100.0 * (a1 - a0) / a0, 1) + 0.0 if (a0 and a1 is not None and len(rs) > 1) else None
        out.append({
            "ein": ein,
            "name": last["name"], "city": last["city"], "state": last["state"], "zip5": last["zip5"],
            "naics": last["naics"],
            "first_year": first["plan_year"], "last_year": last["plan_year"],
            "active_participants_first": a0, "active_participants_last": a1,
            "total_participants_first": first["total_participants"],
            "total_participants_last": last["total_participants"],
            "change_pct_calc": chg,
            "years_present": len(rs),
            "years_list": ",".join(str(r["plan_year"]) for r in rs),
            "esop_any": any(r["esop"] for r in rs),
            "esop_last": last["esop"],
            "esop_standalone_any": any(r["esop_standalone"] for r in rs),
            "esop_plan_name_any": any(r["esop_plan_name"] for r in rs),
            "individual": last["individual"],
            "individual_basis": last["individual_basis"],
        })
    out.sort(key=lambda r: (-(r["active_participants_last"] or -1), r["ein"]))
    return out


def build_web(sy, years, newest_received, source_as_of, retrieved):
    """Largest ESOP sponsors (latest ESOP plan year each). The IRS rollup 336990 (bicycles, motorcycles, RVs,
    armoured vehicles) stays in the stage tables but is left out here: no sponsor files the 336992 code itself."""
    latest_esop = {}
    for r in sy:
        if r["esop"] and r["active_participants"] is not None and r["naics"] not in ROLLUPS:
            cur = latest_esop.get(r["ein"])
            if cur is None or r["plan_year"] > cur["plan_year"]:
                latest_esop[r["ein"]] = r
    wr = sorted(latest_esop.values(), key=lambda r: (-r["active_participants"], r["name"]))[:WEB_TOP_N]
    cols = ["name", "city", "state", "naics", "active_participants", "total_participants", "plan_year",
            "esop_standalone", "esop_leveraged", "esop_s_corp", "individual"]
    web = {
        "dataset": DATASET,
        "title": "Largest employee-stock-ownership (ESOP) plan sponsors in aerospace, defense, transport, "
                 "logistics, metalworking and fuel (DOL Form 5500, plan years %d-%d, snapshot)" % (years[0], years[-1]),
        "source_url": LANDING,
        "retrieved": retrieved,
        "source_as_of": source_as_of,
        "note": ("Snapshot of DOL EBSA Form 5500 and 5500-SF 'Latest' FOIA files for plan years %d-%d; the newest "
                 "filing in the data was received %s. A sponsor is shown when one of its single-employer plans "
                 "carries pension feature code 2O (ESOP other than leveraged) or 2P (leveraged ESOP) in its latest "
                 "such plan year. esop_standalone = an ESOP-coded plan without a 401(k) feature (code 2J), i.e. a "
                 "stand-alone ESOP, the usual mark of an employee-owned company; false means the ESOP code sits "
                 "only on a 401(k) plan (a KSOP or employer-stock fund, common at listed companies). esop_s_corp = "
                 "code 2Q (sponsor is an S corporation). Business codes shown: "
                 "3364, 3327, 3328, 3329, 481, 4881, 484, 4885, 4931, 4247, 3241, 5413 (no sponsor files 336992; "
                 "the IRS rollup 336990, mostly bicycles, motorcycles and RVs, is left out of this list). active_participants is the largest end-of-year active participant count over the "
                 "sponsor's plans that year (a headcount proxy, not total staff); total_participants adds retired "
                 "and separated participants and beneficiaries. individual = 1 when the sponsor name reads as a "
                 "person's name (kept as published); filter individual = 0 for organisations only. "
                 "Top %d by active_participants, ties by name. "
                 "Year-by-year counts and the trend per sponsor are in the stage tables."
                 % (years[0], years[-1], newest_received, WEB_TOP_N)),
        "cols": cols,
        "rows": [[r["name"], r["city"], r["state"], r["naics"], r["active_participants"], r["total_participants"],
                  r["plan_year"], r["esop_standalone"], r["esop_leveraged"], r["esop_s_corp"], r["individual"]]
                 for r in wr],
    }
    with open(WEB_PATH, "w") as f:
        json.dump(web, f, separators=(",", ":"), ensure_ascii=False)
    log("web rows %d, %d bytes" % (len(wr), os.path.getsize(WEB_PATH)))

    return len(wr), sum(r["individual"] for r in wr)


def write_jsonl(path, rows):
    tmp = path + ".tmp"
    with gzip.open(tmp, "wt", encoding="utf-8") as f:
        for r in rows:
            f.write(json.dumps(r, separators=(",", ":"), ensure_ascii=False) + "\n")
    os.replace(tmp, path)


def main():
    t0 = time.time()
    ap = argparse.ArgumentParser()
    ap.add_argument("--years", default="2019,2020,2021,2022,2023,2024")
    ap.add_argument("--raw-dir", default=DEFAULT_RAW)
    ap.add_argument("--stage-dir", default=DEFAULT_STAGE)
    ap.add_argument("--retrieved", default=dt.date.today().isoformat())
    ap.add_argument("--keep-raw", action="store_true")
    ap.add_argument("--reuse-raw", action="store_true", help="use a zip already in the raw folder (size checked)")
    a = ap.parse_args()
    years = sorted(int(y) for y in a.years.split(","))
    os.makedirs(a.raw_dir, exist_ok=True)
    os.makedirs(a.stage_dir, exist_ok=True)

    given, surnames = sfe.load_given_names(FAA_AIRCRAFT)
    log("person screen: %d given names, %d surnames" % (len(given), len(surnames)))

    best, sources = {}, []
    total, person_reasons = collections.Counter(), collections.Counter()
    for y in years:
        for form, fname in (("5500", "F_5500_%d_Latest" % y), ("5500sf", "F_5500_SF_%d_Latest" % y)):
            url = BASE.format(year=y, file=fname + ".zip")
            dest = os.path.join(a.raw_dir, fname + ".zip")
            if a.reuse_raw and os.path.exists(dest):
                log("reusing raw " + dest)
                h = hashlib.sha256()
                with open(dest, "rb") as fh:
                    for chunk in iter(lambda: fh.read(1 << 20), b""):
                        h.update(chunk)
                nbytes, sha = os.path.getsize(dest), h.hexdigest()
                req = urllib.request.Request(url, headers={"User-Agent": UA}, method="HEAD")
                with urllib.request.urlopen(req, timeout=60) as r:
                    lm = r.headers.get("Last-Modified")
                    lm = dt.datetime.strptime(lm, "%a, %d %b %Y %H:%M:%S %Z").date().isoformat() if lm else None
                    if r.headers.get("Content-Length") and int(r.headers["Content-Length"]) != nbytes:
                        raise SystemExit("raw %s differs in size from the server copy; delete it" % dest)
            else:
                log("downloading " + url)
                nbytes, sha, lm = download(url, dest)
            with zipfile.ZipFile(dest) as z:
                csvs = [i for i in z.infolist() if i.filename.lower().endswith(".csv")]
                if len(csvs) != 1:
                    raise SystemExit("expected one CSV in %s, found %s" % (fname, [i.filename for i in csvs]))
                member, member_date = csvs[0].filename, "%04d-%02d-%02d" % csvs[0].date_time[:3]
            counts = collections.Counter()
            read_file(form, dest, member, set(years), given, surnames, counts, best, person_reasons)
            log("  %s: %s" % (fname, dict(counts)))
            total.update(counts)
            sources.append({"url": url, "file": fname + ".zip", "member": member, "retrieved": a.retrieved,
                            "bytes": nbytes, "sha256": sha, "source_as_of": member_date,
                            "source_as_of_note": "date stamp of the CSV inside the zip; HTTP Last-Modified %s" % lm,
                            "rows_source": counts["rows_source"], "rows_candidate": counts["rows_candidate"]})
            if not a.keep_raw:
                os.remove(dest)
            time.sleep(2)

    plans = list(best.values())
    sy = build_sponsor_years(plans)
    trend = build_trend(sy)
    sy_path = os.path.join(a.stage_dir, "sponsor_years.jsonl.gz")
    tr_path = os.path.join(a.stage_dir, "trend.jsonl.gz")
    write_jsonl(sy_path, sy)
    write_jsonl(tr_path, trend)
    log("plans %d, sponsor_years %d, trend %d" % (len(plans), len(sy), len(trend)))

    newest_received = max(r["latest_received_date"] for r in sy if r["latest_received_date"])
    source_as_of = min(newest_received, a.retrieved)
    by_year = collections.Counter(r["plan_year"] for r in sy)
    esop_by_year = collections.Counter(r["plan_year"] for r in sy if r["esop"])

    n_web, n_ind_web = build_web(sy, years, newest_received, source_as_of, a.retrieved)
    n_ind_sy = sum(r["individual"] for r in sy)
    n_ind_tr = sum(r["individual"] for r in trend)
    total["person_rows_dropped"] = 0

    # ------------------------------------------------------------------ provenance
    prov = {
        "dataset": DATASET,
        "title": TITLE,
        "publisher": "U.S. Department of Labor, Employee Benefits Security Administration (EBSA)",
        "source_url": LANDING,
        "source_as_of": source_as_of,
        "source_as_of_note": "newest DATE_RECEIVED among kept filings (the CSV stamps inside the zips are listed "
                             "per source)",
        "sources": sources + [{"url": INSTRUCTIONS, "file": "ebsa-5500-instructions-2026.pdf",
                               "retrieved": a.retrieved, "source_as_of": None,
                               "note": "read for the plan characteristic codes 2O, 2P, 2Q ; not staged"}],
        "licence": "U.S. government work (DOL EBSA public disclosure FOIA files), public domain; " + LANDING,
        "refresh": "DOL re-cuts the 'Latest' files about monthly as filings arrive; a plan year is near complete "
                   "about 18-24 months after it begins (plan year %d is still filling in)." % years[-1],
        "filters": ("Form 5500 and 5500-SF 'Latest' CSVs for form years %s, streamed. Kept: plan year begins in "
                    "one of those years; single-employer plan (5500 entity code 2, SF entity code 1; "
                    "multiemployer, multiple-employer, DFE and one-participant plans dropped); a valid 9-digit "
                    "sponsor EIN; sponsor business code starting 3364, 336992, 3329, 3327, 3328, 481, 4881, 484, "
                    "4885, 4931, 4247, 3241 or 5413, or the IRS rollup 336990; sponsor name present (names that "
                    "read as a person's name are kept and flagged individual = 1). The same EIN + plan number + plan year filed twice keeps the latest received "
                    "filing. Plans are then summed to one row per EIN x plan year (sponsor_years) and one row per "
                    "EIN (trend)." % ", ".join(str(y) for y in years)),
        "counts": dict(total),
        "tables": {
            "sponsor_years": {
                "rows_kept": len(sy), "individual_rows": n_ind_sy, "rows_by_plan_year": {str(k): v for k, v in sorted(by_year.items())},
                "esop_rows_by_plan_year": {str(k): v for k, v in sorted(esop_by_year.items())},
                "gz_bytes": os.path.getsize(sy_path),
                "fields": {
                    "ein": "sponsor EIN (SPONS_DFE_EIN / SF_SPONS_EIN), 9 digits: the join key. Stage only, never "
                           "in the web file",
                    "name": "sponsor name as filed, from the sponsor's plan with the most active participants",
                    "city": "sponsor mailing city (location city when no mailing address)",
                    "state": "2-letter state", "zip5": "first 5 digits of the ZIP",
                    "naics": "sponsor business code (6-digit NAICS-based IRS code; codes ending in 0 are rollups), "
                             "most frequent over that year's plans",
                    "plan_year": "year the plan year begins",
                    "as_of_date": "latest plan-year end date over the plans (the date the counts refer to)",
                    "active_participants": "max over the sponsor's plans of end-of-year active participants "
                                           "(TOT_ACTIVE_PARTCP_CNT / SF_TOT_ACT_PARTCP_EOY_CNT); people",
                    "total_participants": "max over plans of end-of-year active + retired/separated + "
                                          "beneficiaries (TOT_ACT_RTD_SEP_BENEF_CNT / SF_TOT_ACT_RTD_SEP_BENEF_CNT)",
                    "total_participants_boy": "max over plans of beginning-of-year participants (TOT_PARTCP_BOY_CNT"
                                              " / SF_TOT_PARTCP_BOY_CNT)",
                    "n_plans": "single-employer plans the sponsor filed for that plan year (in the kept codes)",
                    "n_pension_plans": "plans with a pension feature code", "n_welfare_plans": "plans with a welfare code",
                    "esop": "any plan has pension feature code 2O or 2P (ESOP, per the DOL instructions)",
                    "esop_leveraged": "any plan has code 2P (leveraged ESOP)",
                    "esop_s_corp": "any plan has code 2Q (employer maintaining the ESOP is an S corporation)",
                    "esop_standalone": "any plan has code 2O or 2P and not 2J (401(k)): a stand-alone ESOP rather "
                                       "than an employer-stock feature of a 401(k) (KSOP)",
                    "esop_plan_name": "any plan name contains 'stock ownership', 'ESOP' or 'KSOP' (name test only; "
                                      "plan names are not stored)",
                    "forms": "'5500', '5500sf' or both",
                    "latest_received_date": "latest DATE_RECEIVED over the plans",
                    "individual": "1 when the sponsor name shown reads as a person's name (sole proprietor or "
                                  "individual sponsor; person_rule), else 0; the row is kept as published",
                    "individual_basis": "reason for individual = 1 ('initial', 'given_name', 'given_first', "
                                        "'two_name_words', 'surname_comma_given'); null when 0",
                }},
            "trend": {
                "rows_kept": len(trend), "individual_rows": n_ind_tr, "gz_bytes": os.path.getsize(tr_path),
                "fields": {
                    "ein": "sponsor EIN (stage only)",
                    "name": "name in the last year", "city": "city in the last year", "state": "state",
                    "zip5": "ZIP5", "naics": "business code in the last year",
                    "first_year": "first plan year present", "last_year": "last plan year present",
                    "active_participants_first": "active_participants in first_year",
                    "active_participants_last": "active_participants in last_year",
                    "total_participants_first": "total_participants in first_year",
                    "total_participants_last": "total_participants in last_year",
                    "change_pct_calc": "computed here: 100 x (last - first) / first active participants; null "
                                       "when one year only or first is 0/null",
                    "years_present": "number of plan years with a kept filing",
                    "years_list": "those plan years, comma separated",
                    "esop_any": "esop true in any year", "esop_last": "esop true in last_year",
                    "esop_standalone_any": "esop_standalone true in any year",
                    "esop_plan_name_any": "esop_plan_name true in any year",
                    "individual": "individual flag of the name in last_year (see sponsor_years)",
                    "individual_basis": "reason for individual = 1; null when 0",
                }},
        },
        "web": {"file": "data/public/web/%s.json" % DATASET,
                "rule": "sponsors with an ESOP code (2O/2P) and an active count, IRS rollup 336990 left out: their "
                        "latest ESOP plan year; top %d by active_participants" % WEB_TOP_N, "rows": n_web,
                "individual_rows": n_ind_web},
        "keys": ["ein", "name", "city", "state", "zip5", "naics"],
        "gaps": [
            "Includes sole proprietors and individual registrants as published: sponsors whose name reads as a "
            "person's name are kept with their name and city/state/ZIP and flagged individual = 1 (%d sponsor_years "
            "rows, %d trend rows, %d web rows). The flag is a name-shape test, so some individuals are missed and a "
            "few firms named after a person are flagged; filter individual = 0 for organisations."
            % (n_ind_sy, n_ind_tr, n_ind_web),
            "Participant counts are plan participants, not employees: staff not in any plan are missed and a "
            "sponsor whose only plan is small undercounts. The max across plans is used, as the review advised.",
            "Plan year %d is still filling in (late filers), so a sponsor's last year can be %d for missing reasons."
            % (years[-1], years[-1] - 1),
            "A sponsor that changes EIN (merger, reorganisation) shows as two trend rows; one EIN can also cover "
            "several sites.",
            "Business codes are self-reported IRS codes; some sponsors in these industries file under other codes "
            "and are missed, and 5413 (architecture/engineering) and 3329 are broad.",
            "Schedule H/I financials and Schedule E (ESOP annual information) are not read.",
            "No sponsor files business code 336992 (the IRS list has only the rollup 336990, other transportation "
            "equipment: bicycles, motorcycles, RVs, armoured vehicles). 336990 sponsors are in the stage tables "
            "(naics 336990) but left out of the web list.",
            "Multiemployer, multiple-employer (PEO) and one-participant plans are left out.",
            "Data contract note: CONTRACT.md says EIN is never stored; this round's brief asks for EIN as the trend "
            "key in the stage tables. It is kept in stage only, never in the web file.",
        ],
        "person_rule": ("Rows are kept and flagged, not dropped (owner decision 2026-12-09): sponsors are staged as "
                        "published, sole proprietors and individual sponsors included. individual = 1 when the "
                        "sponsor name reads as a person's name (shared screen sam_fpds_entities.person_name_basis, "
                        "given names and surnames counted from the FAA registry's individual registrants, plus the "
                        "two-word supplement used by exim_authorizations); the reason is in individual_basis. "
                        "sponsor_years takes the flag of the name it shows (the plan with the most active "
                        "participants), trend the flag of the last year's name."),
        "person_rows_dropped": 0,
        "individual_rows": {"sponsor_years": n_ind_sy, "trend": n_ind_tr, "web": n_ind_web},
        "person_reasons": dict(person_reasons),
        "person_reasons_note": "filings (before the duplicate check) whose sponsor name reads as a person's name",
        "runtime_s": round(time.time() - t0, 1),
        "script": "data/public/fetch/%s.py" % DATASET,
    }
    with open(PROV_PATH, "w") as f:
        json.dump(prov, f, indent=1, ensure_ascii=False)
        f.write("\n")
    log("done in %.0fs" % (time.time() - t0))


if __name__ == "__main__":
    main()
