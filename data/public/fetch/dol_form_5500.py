#!/usr/bin/env python3
"""dol_form_5500: DOL EBSA Form 5500 and Form 5500-SF filings (FOIA bulk files) as a company headcount proxy.

Source
    U.S. Department of Labor, Employee Benefits Security Administration (EBSA), Form 5500 FOIA datasets,
    https://www.askebsa.dol.gov/FOIA%20Files/<year>/Latest/F_5500_<year>_Latest.zip     (Form 5500, larger plans)
    https://www.askebsa.dol.gov/FOIA%20Files/<year>/Latest/F_5500_SF_<year>_Latest.zip  (Form 5500-SF, small plans)
    plus the matching *_layout.txt files. Each zip holds one CSV (the latest filing per plan). Keyless, no login.
    Two years are read (default 2024 and 2023). The folder year is the form year: almost every row in it has a plan
    year beginning in that year, plus a few late filings for older plan years.

What is kept
    A filing (one plan, one plan year) is read when its plan year begins in one of the chosen years and it is not a
    DFE (pooled investment entity, which has no employer) or an SF one-participant plan (owner-only plan, no staff).
    It is kept when the sponsor's business code (Form 5500 'BUSINESS_CODE', a 6-digit NAICS-based IRS code) is in the
    ATL sector list, or when the sponsor name matches a company the layer already resolved (entity_keys.json.gz:
    resolve.nm(name)|zip5 or resolve.nm(name)|state, sponsor name first, then the dba name).
    IRS business codes often end in zeros (481000 Air transportation, 532400 machinery rental, 541700 R&D): such a
    code counts as in-sector when a sector code starts with its non-zero prefix of 4+ digits (or it is 481000 or
    493000, whose 3-digit groups are wholly in sector); these rows carry sector_basis 'naics_rollup'.
    Duplicates (the same plan and plan year in both files or filed twice) keep the latest-starting plan year, then the
    latest received filing; the plan identifiers used for this are held in memory only and never written.

People
    Sponsors are staged as the publisher releases them, sole proprietors and individuals included: no row, name, dba
    or street is dropped or blanked because it reads as a person. Every plan and sponsor row carries individual (0/1):
    1 when the sponsor name reads as a person's name under the shared screen sam_fpds_entities.person_name_basis
    (given names and surnames counted from the FAA registry's individual registrants), with the reason in
    individual_basis. Lists can be narrowed to organisations with individual = 0. A blank or redacted sponsor name
    is still not staged (no name to show).
    Not read into the stage (column selection, not a person rule): EIN, plan number, phone numbers, care-of names,
    administrator, signer, preparer and trustee/custodian fields, prior-sponsor fields, plan names, and the SF
    compliance questions.

Outputs
    stage  <cache>/stage/dol_form_5500/plans.jsonl.gz     one row per kept filing
    stage  <cache>/stage/dol_form_5500/sponsors.jsonl.gz  one row per sponsor (name_key + zip5) with at least one
                                                          single-employer plan: latest plan year, max active
                                                          participants over that year's single-employer plans ...
    web    data/public/web/dol_form_5500.json             in-sector sponsors, top 1,500 by active participants
    prov   data/public/provenance/dol_form_5500.json
    Raw zips are streamed to <cache>/raw/dol_form_5500/, hashed and read as a CSV stream from the zip; they (and the
    layout files) are kept there with --keep-raw, else deleted. --reuse-raw reads zips already in that folder.

Usage
    python3 data/public/fetch/dol_form_5500.py [--years 2024,2023] [--keep-raw] [--reuse-raw] [--retrieved YYYY-MM-DD]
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

DATASET = "dol_form_5500"
UA = "ATL-public-data/1.0"
BASE = "https://www.askebsa.dol.gov/FOIA%20Files/{year}/Latest/{file}"
LANDING = "https://www.dol.gov/agencies/ebsa/about-ebsa/our-activities/public-disclosure/foia/form-5500-datasets"
HOME = os.path.expanduser("~")
CACHE = os.path.join(HOME, "ATL", "public-data-cache")
RAW = os.path.join(CACHE, "raw", DATASET)
STAGE = os.path.join(CACHE, "stage", DATASET)
FETCH_DIR = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.abspath(os.path.join(FETCH_DIR, "..", "..", ".."))
WEB_PATH = os.path.join(REPO, "data", "public", "web", DATASET + ".json")
PROV_PATH = os.path.join(REPO, "data", "public", "provenance", DATASET + ".json")
ENTITY_KEYS = os.path.join(CACHE, "entity_keys.json.gz")
FAA_AIRCRAFT = os.path.join(CACHE, "stage", "faa_registry", "aircraft.jsonl.gz")
WEB_TOP_N = 1500

sys.path.insert(0, FETCH_DIR)
import resolve  # noqa: E402  (imports build_db, which is fine)
import sam_fpds_entities as spe  # noqa: E402

SECTOR_PREFIX = ["3364", "4811", "4812", "4881", "484", "4885", "4931", "492", "48832", "48833"]
SECTOR_EXACT = {"336992", "332992", "332993", "332994", "334511", "334220", "333924", "811310", "811219", "424710",
                "424720", "454310", "447190", "457110", "457120", "457210", "532411", "522220", "532490", "541330",
                "541715", "541712", "561210"}
ROLLUP_WHOLE = {"481000", "493000"}   # 3-digit groups that are entirely in sector (481 = 4811 + 4812; 493 = 4931)
# Broad manufacturing rollups where the sector codes are a small part (3329 other fabricated metal products holds
# 332992-4 ordnance among valves, springs and bearings; 3339 other general purpose machinery holds 333924 among pumps,
# compressors and packaging machinery): not kept on the code alone (measured 2026-12-09: 15,531 and 4,659 filings).
ROLLUP_EXCLUDE = {"332900", "333900"}
SECTOR_CODES = SECTOR_PREFIX + sorted(SECTOR_EXACT)

# Form 5500 TYPE_PLAN_ENTITY_CD (Part I line A) and Form 5500-SF SF_PLAN_ENTITY_CD
ENTITY_5500 = {"1": "multiemployer", "2": "single_employer", "3": "multiple_employer", "4": "dfe"}
ENTITY_SF = {"1": "single_employer", "2": "multiple_employer", "3": "one_participant", "4": "foreign"}

REDACTED = re.compile(r"^(?:REDACTED|WITHHELD|N/?A|NONE|UNKNOWN|NULL|X+|\*+|-+|\.+)$", re.I)


def log(msg):
    print("[%s] %s" % (DATASET, msg), file=sys.stderr, flush=True)


def http_get(url, timeout=300):
    return urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": UA}), timeout=timeout)


def download(url, dest, tries=3):
    """Stream url to dest; return (bytes, sha256, last_modified ISO date or None)."""
    for attempt in range(1, tries + 1):
        try:
            h, n = hashlib.sha256(), 0
            with http_get(url) as r, open(dest + ".part", "wb") as f:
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
        x = float(v.replace(",", ""))
    except ValueError:
        return None
    return int(x) if x.is_integer() else round(x, 2)


def iso(v):
    v = s(v)
    if v and re.match(r"^\d{4}-\d{2}-\d{2}", v):
        return v[:10]
    return None


def zip5(v):
    d = re.sub(r"[^0-9]", "", v or "")
    return d[:5] if len(d) >= 5 else None


def flag(v):
    v = s(v)
    if v is None:
        return None
    return v in ("1", "Y", "y", "T")


def sector_basis(code):
    if not code or not re.fullmatch(r"\d{6}", code):
        return None
    if code in SECTOR_EXACT or code.startswith(tuple(SECTOR_PREFIX)):
        return "naics"
    if code in ROLLUP_WHOLE:
        return "naics_rollup"
    if code in ROLLUP_EXCLUDE:
        return None
    p = code.rstrip("0")
    if p != code and len(p) >= 4 and any(c.startswith(p) for c in SECTOR_CODES):
        return "naics_rollup"
    return None


def plan_kind(pen, wel):
    pen, wel = (pen or "").strip(), (wel or "").strip()
    kind = "pension_welfare" if pen and wel else ("pension" if pen else ("welfare" if wel else None))
    codes = re.findall(r"[1-9][A-Z]", pen.upper())
    db = any(c[0] == "1" for c in codes)
    dc = any(c[0] == "2" for c in codes)
    ptype = "DB_DC" if db and dc else ("DB" if db else ("DC" if dc else None))
    return kind, ptype, (pen or None), (wel or None)


# Column map per form: our field -> source column
COLS = {
    "5500": dict(begin="FORM_PLAN_YEAR_BEGIN_DATE", end="FORM_TAX_PRD", entity="TYPE_PLAN_ENTITY_CD",
                 dfe="TYPE_DFE_PLAN_ENTITY_CD", name="SPONSOR_DFE_NAME", dba="SPONS_DFE_DBA_NAME",
                 a1="SPONS_DFE_MAIL_US_ADDRESS1", a2="SPONS_DFE_MAIL_US_ADDRESS2", city="SPONS_DFE_MAIL_US_CITY",
                 state="SPONS_DFE_MAIL_US_STATE", zip="SPONS_DFE_MAIL_US_ZIP",
                 fcity="SPONS_DFE_MAIL_FOREIGN_CITY", fcntry="SPONS_DFE_MAIL_FOREIGN_CNTRY",
                 l1="SPONS_DFE_LOC_US_ADDRESS1", l2="SPONS_DFE_LOC_US_ADDRESS2", lcity="SPONS_DFE_LOC_US_CITY",
                 lstate="SPONS_DFE_LOC_US_STATE", lzip="SPONS_DFE_LOC_US_ZIP",
                 ein="SPONS_DFE_EIN", pn="SPONS_DFE_PN", code="BUSINESS_CODE",
                 tot_boy="TOT_PARTCP_BOY_CNT", act_boy="TOT_ACT_PARTCP_BOY_CNT", act_eoy="TOT_ACTIVE_PARTCP_CNT",
                 tot_eoy="TOT_ACT_RTD_SEP_BENEF_CNT", bal_eoy="PARTCP_ACCOUNT_BAL_CNT",
                 emplrs="CONTRIB_EMPLRS_CNT", pen="TYPE_PENSION_BNFT_CODE", wel="TYPE_WELFARE_BNFT_CODE",
                 cb="COLLECTIVE_BARGAIN_IND", final="FINAL_FILING_IND", received="DATE_RECEIVED",
                 assets_eoy=None, net_assets_eoy=None, k401=None),
    "5500sf": dict(begin="SF_PLAN_YEAR_BEGIN_DATE", end="SF_TAX_PRD", entity="SF_PLAN_ENTITY_CD", dfe=None,
                   name="SF_SPONSOR_NAME", dba="SF_SPONSOR_DFE_DBA_NAME",
                   a1="SF_SPONS_US_ADDRESS1", a2="SF_SPONS_US_ADDRESS2", city="SF_SPONS_US_CITY",
                   state="SF_SPONS_US_STATE", zip="SF_SPONS_US_ZIP",
                   fcity="SF_SPONS_FOREIGN_CITY", fcntry="SF_SPONS_FOREIGN_CNTRY",
                   l1="SF_SPONS_LOC_US_ADDRESS1", l2="SF_SPONS_LOC_US_ADDRESS2", lcity="SF_SPONS_LOC_US_CITY",
                   lstate="SF_SPONS_LOC_US_STATE", lzip="SF_SPONS_LOC_US_ZIP",
                   ein="SF_SPONS_EIN", pn="SF_PLAN_NUM", code="SF_BUSINESS_CODE",
                   tot_boy="SF_TOT_PARTCP_BOY_CNT", act_boy="SF_TOT_ACT_PARTCP_BOY_CNT",
                   act_eoy="SF_TOT_ACT_PARTCP_EOY_CNT", tot_eoy="SF_TOT_ACT_RTD_SEP_BENEF_CNT",
                   bal_eoy="SF_PARTCP_ACCOUNT_BAL_CNT", emplrs=None, pen="SF_TYPE_PENSION_BNFT_CODE",
                   wel="SF_TYPE_WELFARE_BNFT_CODE", cb="COLLECTIVELY_BARGAINED", final="SF_FINAL_FILING_IND",
                   received="DATE_RECEIVED", assets_eoy="SF_TOT_ASSETS_EOY_AMT",
                   net_assets_eoy="SF_NET_ASSETS_EOY_AMT", k401="SF_401K_PLAN_IND"),
}


def g(row, col):
    return row.get(col) if col else None


def street(a1, a2):
    parts = [x for x in (s(a1), s(a2)) if x]
    return ", ".join(parts) if parts else None


class Keys:
    def __init__(self, path):
        d = json.load(gzip.open(path, "rt"))
        self.built = d.get("built")
        self.name_zip5 = set(d["name_zip5"])
        self.name_state = set(d["name_state"])

    def match(self, nk, zips, states):
        if not nk:
            return None
        for z in zips:
            if z and (nk + "|" + z) in self.name_zip5:
                return "name_zip5"
        for st in states:
            if st and (nk + "|" + st) in self.name_state:
                return "name_state"
        return None


def read_file(form, zpath, member, years, keys, given, surnames, counts, kept):
    c = COLS[form]
    with zipfile.ZipFile(zpath) as z:
        with z.open(member) as raw:
            f = io.TextIOWrapper(raw, encoding="utf-8", errors="replace", newline="")
            for row in csv.DictReader(f):
                counts["rows_source"] += 1
                begin = iso(g(row, c["begin"]))
                py = int(begin[:4]) if begin else None
                if py not in years:
                    counts["dropped_other_plan_year"] += 1
                    continue
                ecode = s(g(row, c["entity"]))
                emap = ENTITY_5500 if form == "5500" else ENTITY_SF
                etype = emap.get(ecode or "", None)
                if form == "5500" and (etype == "dfe" or s(g(row, c["dfe"]))):
                    counts["dropped_dfe"] += 1
                    continue
                if etype == "one_participant":
                    counts["dropped_one_participant_plan"] += 1
                    continue
                name = s(g(row, c["name"]))
                if not name or REDACTED.match(name) or not re.search(r"[A-Za-z0-9]", name):
                    counts["dropped_blank_or_redacted_name"] += 1
                    continue
                code = s(g(row, c["code"]))
                code = code if code and re.fullmatch(r"\d{6}", code) else None
                basis = sector_basis(code)
                nk = resolve.nm(name)
                dba = s(g(row, c["dba"]))
                st, lst = s(g(row, c["state"])), s(g(row, c["lstate"]))
                st = st.upper() if st and re.fullmatch(r"[A-Za-z]{2}", st) else None
                lst = lst.upper() if lst and re.fullmatch(r"[A-Za-z]{2}", lst) else None
                z5, lz5 = zip5(g(row, c["zip"])), zip5(g(row, c["lzip"]))
                m = keys.match(nk, (z5, lz5), (st, lst))
                via = "name" if m else None
                dk = resolve.nm(dba) if dba else None
                if not m and dk:
                    m = keys.match(dk, (z5, lz5), (st, lst))
                    via = "dba" if m else None
                if not basis and not m:
                    counts["dropped_out_of_scope"] += 1
                    continue
                # people are kept as published and flagged (owner decision 2026-12-09), never dropped or blanked
                pb = spe.person_name_basis(name, given, surnames)
                if pb:
                    counts["person_basis_" + pb] += 1
                if dba and spe.person_name_basis(dba, given, surnames):
                    counts["dba_reads_as_person"] += 1
                kind, ptype, pcodes, wcodes = plan_kind(g(row, c["pen"]), g(row, c["wel"]))
                fcntry = s(g(row, c["fcntry"]))
                rec = {
                    "form": form,
                    "file_year": None,  # set by caller
                    "plan_year": py,
                    "plan_year_begin": begin,
                    "as_of": iso(g(row, c["end"])),
                    "date_received": iso(g(row, c["received"])),
                    "entity_type": etype,
                    "multiemployer": etype == "multiemployer",
                    "multiple_employer": etype == "multiple_employer",
                    "plan_kind": kind,
                    "pension_type": ptype,
                    "pension_feature_codes": pcodes,
                    "welfare_feature_codes": wcodes,
                    "plan_401k": flag(g(row, c["k401"])) if c["k401"] else None,
                    "collectively_bargained": flag(g(row, c["cb"])),
                    "final_filing": flag(g(row, c["final"])),
                    "name": name,
                    "name_key": nk,
                    "dba": dba,
                    "street": street(g(row, c["a1"]), g(row, c["a2"])),
                    "city": s(g(row, c["city"])) or s(g(row, c["fcity"])),
                    "state": st,
                    "zip5": z5,
                    "country": "US" if (st or z5) else fcntry,
                    "loc_street": street(g(row, c["l1"]), g(row, c["l2"])),
                    "loc_city": s(g(row, c["lcity"])),
                    "loc_state": lst,
                    "loc_zip5": lz5,
                    "naics": code,
                    "sector_basis": basis,
                    "active_participants_boy": num(g(row, c["act_boy"])),
                    "active_participants_eoy": num(g(row, c["act_eoy"])),
                    "total_participants_boy": num(g(row, c["tot_boy"])),
                    "total_participants_eoy": num(g(row, c["tot_eoy"])),
                    "participants_with_balance_eoy": num(g(row, c["bal_eoy"])),
                    "contributing_employers": num(g(row, c["emplrs"])) if c["emplrs"] else None,
                    "total_assets_eoy": num(g(row, c["assets_eoy"])) if c["assets_eoy"] else None,
                    "net_assets_eoy": num(g(row, c["net_assets_eoy"])) if c["net_assets_eoy"] else None,
                    "match": m,
                    "match_via": via,
                    "individual": 1 if pb else 0,
                    "individual_basis": pb,
                }
                # in-memory duplicate key only (plan identity); never written
                dkey = hashlib.sha1(("%s|%s|%s" % (s(g(row, c["ein"])), s(g(row, c["pn"])), py)).encode()).hexdigest()
                kept.append((dkey, rec))
                counts["rows_candidate"] += 1


def dedupe(kept, counts):
    best = {}
    for dkey, rec in kept:
        cur = best.get(dkey)
        if cur is None or (rec["plan_year_begin"] or "", rec["date_received"] or "") > \
                (cur["plan_year_begin"] or "", cur["date_received"] or ""):
            best[dkey] = rec
    counts["duplicates_dropped"] = len(kept) - len(best)
    return list(best.values())


def build_sponsors(plans):
    grp = collections.defaultdict(list)
    for p in plans:
        if p["entity_type"] != "single_employer":
            continue
        grp[(p["name_key"], p["zip5"])].append(p)
    out = []
    for (nk, z), ps in grp.items():
        latest = max(p["plan_year"] for p in ps)
        cur = [p for p in ps if p["plan_year"] == latest]
        prev = [p for p in ps if p["plan_year"] == latest - 1]

        def mx(rows, f):
            v = [p[f] for p in rows if p[f] is not None]
            return max(v) if v else None
        lead = max(cur, key=lambda p: (p["active_participants_eoy"] or -1, p["date_received"] or ""))
        codes = collections.Counter(p["naics"] for p in sorted(cur, key=lambda p: p["date_received"] or "", reverse=True)
                                    if p["naics"])
        naics = codes.most_common(1)[0][0] if codes else None
        if naics is None:
            pc = collections.Counter(p["naics"] for p in ps if p["naics"])
            naics = pc.most_common(1)[0][0] if pc else None
        bases = [p["sector_basis"] for p in ps if p["sector_basis"]]
        basis = sector_basis(naics) or ("naics" if "naics" in bases else (bases[0] if bases else None))
        matches = [p for p in ps if p["match"]]
        mrank = {"name_zip5": 0, "name_state": 1}
        mrow = min(matches, key=lambda p: (mrank[p["match"]], 0 if p["match_via"] == "name" else 1)) if matches else None
        act_cur, act_prev = mx(cur, "active_participants_eoy"), mx(prev, "active_participants_eoy")
        ind = next((p for p in [lead] + ps if p["individual"]), None)
        out.append({
            "name": lead["name"],
            "name_key": nk,
            "dba": next((p["dba"] for p in cur if p["dba"]), None),
            "street": lead["street"],
            "city": lead["city"],
            "state": lead["state"],
            "zip5": z,
            "country": lead["country"],
            "naics": naics,
            "sector_basis": basis,
            "plan_year": latest,
            "as_of": max((p["as_of"] for p in cur if p["as_of"]), default=None),
            "active_participants_eoy": act_cur,
            "active_participants_boy": mx(cur, "active_participants_boy"),
            "total_participants_eoy": mx(cur, "total_participants_eoy"),
            "n_plans": len(cur),
            "has_db": any(p["pension_type"] in ("DB", "DB_DC") for p in cur),
            "has_dc": any(p["pension_type"] in ("DC", "DB_DC") for p in cur),
            "has_welfare": any(p["plan_kind"] in ("welfare", "pension_welfare") for p in cur),
            "forms": "+".join(sorted({p["form"] for p in cur})),
            "prev_plan_year": latest - 1 if prev else None,
            "prev_active_participants_eoy": act_prev,
            "active_change": (act_cur - act_prev) if (act_cur is not None and act_prev is not None) else None,
            "n_plans_all_years": len(ps),
            "match": mrow["match"] if mrow else None,
            "match_via": mrow["match_via"] if mrow else None,
            "individual": 1 if ind else 0,
            "individual_basis": ind["individual_basis"] if ind else None,
        })
    return out


def write_jsonl(path, rows):
    tmp = path + ".tmp"
    with gzip.open(tmp, "wt", encoding="utf-8") as f:
        for r in rows:
            f.write(json.dumps(r, separators=(",", ":"), ensure_ascii=False) + "\n")
    os.replace(tmp, path)


def plan_types_label(sp):
    t = []
    if sp["has_db"]:
        t.append("DB")
    if sp["has_dc"]:
        t.append("DC")
    if sp["has_welfare"]:
        t.append("welfare")
    return ", ".join(t) or None


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--years", default="2024,2023")
    ap.add_argument("--keep-raw", action="store_true")
    ap.add_argument("--reuse-raw", action="store_true", help="use a zip already in the raw folder (size checked)")
    ap.add_argument("--retrieved", default=dt.date.today().isoformat())
    a = ap.parse_args()
    years = [int(y) for y in a.years.split(",")]
    os.makedirs(RAW, exist_ok=True)
    os.makedirs(STAGE, exist_ok=True)

    log("loading entity keys and name lists")
    keys = Keys(ENTITY_KEYS)
    given, surnames = spe.load_given_names(FAA_AIRCRAFT)
    log("given names %d, surnames %d" % (len(given), len(surnames)))

    sources, per_file, kept = [], [], []
    total = collections.Counter()
    for y in years:
        for form, fname in (("5500", "F_5500_%d_Latest" % y), ("5500sf", "F_5500_SF_%d_Latest" % y)):
            # layout file (small, kept in provenance only)
            lurl = BASE.format(year=y, file=fname + "_layout.txt")
            ldest = os.path.join(RAW, fname + "_layout.txt")
            lb, lsha, llm = download(lurl, ldest)
            sources.append({"url": lurl, "file": fname + "_layout.txt", "retrieved": a.retrieved, "bytes": lb,
                            "sha256": lsha, "source_as_of": llm, "source_as_of_note": "HTTP Last-Modified"})
            if not a.keep_raw:
                os.remove(ldest)
            url = BASE.format(year=y, file=fname + ".zip")
            dest = os.path.join(RAW, fname + ".zip")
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
                member = csvs[0].filename
                member_date = "%04d-%02d-%02d" % csvs[0].date_time[:3]
            counts = collections.Counter()
            start = len(kept)
            log("reading %s (%s)" % (member, form))
            read_file(form, dest, member, set(years), keys, given, surnames, counts, kept)
            for _, rec in kept[start:]:
                rec["file_year"] = y
            log("  %s: %s" % (fname, dict(counts)))
            total.update(counts)
            sources.append({"url": url, "file": fname + ".zip", "member": member, "retrieved": a.retrieved,
                            "bytes": nbytes, "sha256": sha, "source_as_of": member_date,
                            "source_as_of_note": "date stamp of the CSV inside the zip; HTTP Last-Modified %s" % lm,
                            "rows_source": counts["rows_source"], "rows_candidate": counts["rows_candidate"]})
            per_file.append((fname, counts))
            if not a.keep_raw:
                os.remove(dest)
                log("  deleted raw " + fname + ".zip")

    plans = dedupe(kept, total)
    plans.sort(key=lambda p: (p["name_key"] or "", p["zip5"] or "", p["plan_year"], p["form"]))
    sponsors = build_sponsors(plans)
    sponsors.sort(key=lambda r: (-(r["active_participants_eoy"] or -1), r["name_key"] or ""))
    write_jsonl(os.path.join(STAGE, "plans.jsonl.gz"), plans)
    write_jsonl(os.path.join(STAGE, "sponsors.jsonl.gz"), sponsors)
    log("plans %d, sponsors %d" % (len(plans), len(sponsors)))

    # ---------------------------------------------------------------- stats
    def mstats(rows):
        c = collections.Counter(r["match"] for r in rows)
        return {"uei": 0, "dot": 0, "cage": 0, "name_zip5": c.get("name_zip5", 0),
                "name_state": c.get("name_state", 0), "none": c.get(None, 0)}
    plan_match, sp_match = mstats(plans), mstats(sponsors)
    ent = collections.Counter(p["entity_type"] for p in plans)
    sb = collections.Counter(p["sector_basis"] for p in plans)
    spb = collections.Counter(r["sector_basis"] for r in sponsors)
    rollups = collections.Counter(p["naics"] for p in plans if p["sector_basis"] == "naics_rollup")
    by_year_form = collections.Counter("%s %d" % (p["form"], p["plan_year"]) for p in plans)
    multi_sponsors = len({(p["name_key"], p["zip5"]) for p in plans if p["entity_type"] != "single_employer"}
                         - {(r["name_key"], r["zip5"]) for r in sponsors})
    log("plan match %s" % plan_match)
    log("sponsor match %s" % sp_match)

    # ---------------------------------------------------------------- web
    source_as_of = min(x["source_as_of"] for x in sources if x["file"].endswith(".zip"))
    web_rows = [r for r in sponsors if r["sector_basis"] and r["active_participants_eoy"] is not None]
    web_rows.sort(key=lambda r: (-r["active_participants_eoy"], r["name"]))
    web_rows = web_rows[:WEB_TOP_N]
    cols = ["name", "dba", "city", "state", "zip5", "naics", "sector_basis", "plan_year", "as_of",
            "active_participants_eoy", "prev_active_participants_eoy", "active_change", "total_participants_eoy",
            "n_plans", "plan_types", "forms", "in_layer", "individual"]
    web = {
        "dataset": DATASET,
        "title": "Employee benefit plan headcount proxy (DOL Form 5500 and 5500-SF)",
        "source_url": "https://www.askebsa.dol.gov/FOIA%20Files/" + str(max(years)) + "/Latest/",
        "retrieved": a.retrieved,
        "source_as_of": source_as_of,
        "note": ("Plan sponsors in the ATL sector business codes (sector_basis 'naics' = exact or prefix match; "
                 "'naics_rollup' = a broader IRS business code such as 481000 or 532400 that contains a sector code), "
                 "plan years %s. One row per sponsor (normalised name + ZIP5), latest plan year; "
                 "active_participants_eoy is the largest end-of-year active participant count over that year's "
                 "single-employer plans (a headcount proxy: employees covered by the plan, not total staff). "
                 "Multiemployer and multiple-employer plans are left out. Top %d sponsors by "
                 "active_participants_eoy, ties by name. in_layer = the sponsor name matches a company the "
                 "layer already resolved (name + ZIP5 or name + state). individual = 1 when the sponsor name "
                 "reads as a person's name (sole proprietor or individual sponsor, kept as published); filter "
                 "individual = 0 for organisations only. Source dates are the CSV stamps inside "
                 "the DOL zips (oldest shown)." % ("/".join(str(y) for y in sorted(years)), WEB_TOP_N)),
        "cols": cols,
        "rows": [[r["name"], r["dba"], r["city"], r["state"], r["zip5"], r["naics"], r["sector_basis"], r["plan_year"],
                  r["as_of"], r["active_participants_eoy"], r["prev_active_participants_eoy"], r["active_change"],
                  r["total_participants_eoy"], r["n_plans"], plan_types_label(r), r["forms"], bool(r["match"]),
                  r["individual"]]
                 for r in web_rows],
    }
    with open(WEB_PATH, "w") as f:
        json.dump(web, f, separators=(",", ":"), ensure_ascii=False)
    log("web rows %d, %d bytes" % (len(web["rows"]), os.path.getsize(WEB_PATH)))

    # ---------------------------------------------------------------- provenance
    rows_source = sum(c["rows_source"] for _, c in per_file)
    plan_fields = {
        "form": "'5500' (Form 5500, generally plans with 100+ participants) or '5500sf' (Form 5500-SF, small plans)",
        "file_year": "folder/form year of the DOL file the row came from",
        "plan_year": "year the plan year begins (from FORM_PLAN_YEAR_BEGIN_DATE / SF_PLAN_YEAR_BEGIN_DATE)",
        "plan_year_begin": "plan year begin date, ISO",
        "as_of": "plan year end date (FORM_TAX_PRD / SF_TAX_PRD), ISO: the date the end-of-year counts refer to",
        "date_received": "date EFAST2 received the filing (DATE_RECEIVED), ISO",
        "entity_type": "single_employer | multiemployer | multiple_employer (Form 5500 TYPE_PLAN_ENTITY_CD 2/1/3; "
                       "5500-SF SF_PLAN_ENTITY_CD 1/2); 'foreign' or null if the code is missing or other",
        "multiemployer": "true for multiemployer (union/Taft-Hartley) plans: many employers, excluded from sponsors",
        "multiple_employer": "true for multiple-employer plans (PEOs, associations): excluded from sponsors",
        "plan_kind": "pension | welfare | pension_welfare (from which benefit-code field is filled)",
        "pension_type": "DB | DC | DB_DC from the pension feature codes (codes starting 1 = defined benefit, "
                        "2 = defined contribution)",
        "pension_feature_codes": "TYPE_PENSION_BNFT_CODE as filed (EBSA characteristic codes, e.g. 2E2J2K)",
        "welfare_feature_codes": "TYPE_WELFARE_BNFT_CODE as filed (4A health, 4B life, 4D unemployment ...)",
        "plan_401k": "5500-SF only: SF_401K_PLAN_IND (plan has a 401(k) feature); null for Form 5500",
        "collectively_bargained": "COLLECTIVE_BARGAIN_IND / COLLECTIVELY_BARGAINED",
        "final_filing": "FINAL_FILING_IND / SF_FINAL_FILING_IND (plan terminated, last return)",
        "name": "plan sponsor name as filed (SPONSOR_DFE_NAME / SF_SPONSOR_NAME)",
        "name_key": "resolve.nm(name)",
        "dba": "sponsor dba name as filed; null when blank",
        "street": "sponsor mailing address lines 1-2 (US)",
        "city": "sponsor mailing city (US, else foreign city)",
        "state": "sponsor mailing state, 2-letter",
        "zip5": "first 5 digits of the sponsor mailing ZIP",
        "country": "'US' for US mailing addresses, else the foreign country code as filed",
        "loc_street": "sponsor location address (only when filed; many filers leave it blank)",
        "loc_city": "sponsor location city", "loc_state": "sponsor location state", "loc_zip5": "location ZIP5",
        "naics": "sponsor business code (BUSINESS_CODE / SF_BUSINESS_CODE): 6-digit NAICS-based IRS principal "
                 "business activity code; codes ending in zeros are rollups (e.g. 481000 = all air transportation)",
        "sector_basis": "'naics' (exact or prefix sector code), 'naics_rollup' (rolled-up IRS code containing a "
                        "sector code), null (kept only because the name matches the layer)",
        "active_participants_boy": "active participants at the beginning of the plan year (TOT_ACT_PARTCP_BOY_CNT / "
                                   "SF_TOT_ACT_PARTCP_BOY_CNT); count of people (employees in the plan)",
        "active_participants_eoy": "active participants at the end of the plan year (TOT_ACTIVE_PARTCP_CNT / "
                                   "SF_TOT_ACT_PARTCP_EOY_CNT): the headcount proxy",
        "total_participants_boy": "all participants at the beginning of the plan year (TOT_PARTCP_BOY_CNT / "
                                  "SF_TOT_PARTCP_BOY_CNT), includes retired and separated participants",
        "total_participants_eoy": "active + retired/separated + beneficiaries at end of year "
                                  "(TOT_ACT_RTD_SEP_BENEF_CNT / SF_TOT_ACT_RTD_SEP_BENEF_CNT)",
        "participants_with_balance_eoy": "participants with account balances at end of year (DC plans)",
        "contributing_employers": "Form 5500 only: number of contributing employers (multiemployer plans)",
        "total_assets_eoy": "5500-SF only: total plan assets at end of year, USD (SF_TOT_ASSETS_EOY_AMT)",
        "net_assets_eoy": "5500-SF only: net plan assets at end of year, USD (SF_NET_ASSETS_EOY_AMT)",
        "match": "first entity key the row matches: 'name_zip5' (mailing or location ZIP5) or 'name_state'; "
                 "null when kept on sector only. uei/dot/cage are not in this source",
        "match_via": "'name' (sponsor name) or 'dba' (dba name) for the match",
        "individual": "1 when the sponsor name reads as a person's name (sole proprietor or individual sponsor) "
                      "under sam_fpds_entities.person_name_basis, else 0; the row is kept as published",
        "individual_basis": "reason for individual = 1: 'initial', 'given_name' or 'given_first'; null when 0",
    }
    sponsor_fields = {
        "name": "sponsor name from the plan with the most active participants in the latest plan year",
        "name_key": "resolve.nm(name); with zip5 the grouping key of this table",
        "dba": "first non-null dba in the latest plan year",
        "street": "mailing street of that plan", "city": "mailing city", "state": "mailing state", "zip5": "ZIP5",
        "country": "'US' or foreign country code",
        "naics": "most frequent business code in the latest plan year (else any year)",
        "sector_basis": "as in plans, for this naics (or the best basis over the sponsor's plans)",
        "plan_year": "latest plan year (begin year) the sponsor filed for, within the years read",
        "as_of": "latest plan year end date among that year's plans, ISO",
        "active_participants_eoy": "MAX end-of-year active participants over the latest year's single-employer "
                                   "plans (not a sum: one employee is usually in several plans)",
        "active_participants_boy": "MAX beginning-of-year active participants, same plans",
        "total_participants_eoy": "MAX end-of-year total participants, same plans",
        "n_plans": "single-employer plans filed for the latest plan year",
        "has_db": "a defined benefit plan in the latest year", "has_dc": "a defined contribution plan",
        "has_welfare": "a welfare (health, life, disability ...) plan",
        "forms": "forms filed in the latest year: '5500', '5500sf' or '5500+5500sf'",
        "prev_plan_year": "latest plan year - 1 when the sponsor also filed for it, else null",
        "prev_active_participants_eoy": "MAX end-of-year active participants in prev_plan_year",
        "active_change": "active_participants_eoy - prev_active_participants_eoy (derived)",
        "n_plans_all_years": "single-employer filings for this sponsor across the years read",
        "match": "best entity key over the sponsor's plans: 'name_zip5' before 'name_state'; null if none",
        "match_via": "'name' or 'dba'",
        "individual": "1 when the sponsor name (of any of its plans) reads as a person's name, else 0",
        "individual_basis": "reason for individual = 1, as in plans; null when 0",
    }
    n_ind_plans = sum(p["individual"] for p in plans)
    n_ind_sponsors = sum(r["individual"] for r in sponsors)
    n_ind_web = sum(r["individual"] for r in web_rows)
    prov = {
        "dataset": DATASET,
        "title": "DOL EBSA Form 5500 and Form 5500-SF filings: plan sponsors and participant counts",
        "publisher": "U.S. Department of Labor, Employee Benefits Security Administration (EBSA)",
        "source_url": LANDING,
        "sources": sources,
        "licence": ("U.S. federal government data (a work of the U.S. Government, 17 U.S.C. 105); Form 5500 returns "
                    "are public disclosure documents that EBSA publishes as FOIA bulk files. The DOL terms page "
                    "could not be read by an automated client (see gaps); no restriction is stated in the files."),
        "refresh": ("EBSA re-posts the 'Latest' zip for each form year periodically (all six files showed HTTP "
                    "Last-Modified 2026-12-01 at retrieval; CSV stamps inside the zips are listed per source). "
                    "A form year keeps filling for about two years as extended and late returns arrive."),
        "filters": (
            "Read every row of the Form 5500 and 5500-SF 'Latest' CSVs for form years %s (streamed from the zip). "
            "Kept: plan year beginning in %s; not a DFE (pooled investment entity, Form 5500 entity code 4 or a DFE "
            "type); not an SF one-participant plan (owner-only plan, no employees); sponsor name present and not "
            "redacted; and either (a) the business code is in the ATL sector list (prefixes 3364, 4811, 4812, 4881, "
            "484, 4885, 4931, 492, 48832, 48833; exact 336992, 332992-4, 334511, 334220, 333924, 811310, 811219, "
            "424710, 424720, 454310, 447190, 457110, 457120, 457210, 532411, 522220, 532490, 541330, 541715, 541712, "
            "561210) or is a rolled-up IRS code that contains one (non-zero prefix of 4+ digits that starts a sector "
            "code, e.g. 532400, 541700, 811210, 334500, 334200, 336990, 488300, 447100, 424700, plus 481000 and "
            "493000; not 332900 or 333900, broad groups where the sector codes are a small part), or (b) the sponsor name (or dba) matches entity_keys.json.gz on resolve.nm(name)|ZIP5 "
            "(mailing or location ZIP) or resolve.nm(name)|state. Sponsors whose name reads as a person's name are "
            "kept and flagged individual = 1 (person_rule). The same plan and plan year seen twice keeps the latest plan-year start, then the "
            "latest received filing. Multiemployer and multiple-employer plans are staged (flagged) in plans but "
            "left out of sponsors." % (", ".join(str(y) for y in years), " or ".join(str(y) for y in years))),
        "person_rule": ("Rows are kept and flagged, not dropped (owner decision 2026-12-09): sponsors are staged as "
                        "published, sole proprietors and individual sponsors included, with name, dba and street as "
                        "filed. individual = 1 when the sponsor name reads as a person's name under the shared "
                        "screen sam_fpds_entities.person_name_basis (no business word; a middle initial, or common US "
                        "given names/surnames counted from the FAA registry's individual registrants); the reason is "
                        "in individual_basis. A dba that reads as a person's name is kept as filed (counted in "
                        "dba_reads_as_person). Blank or redacted sponsor names are still dropped (nothing to show). "
                        "Form 5500 has no sole-proprietor flag; SF one-participant (owner-only) plans are left out "
                        "as out of scope (no employees). Not staged (column selection): EIN, plan number, phone "
                        "numbers, care-of names, administrator, signer, preparer, trustee/custodian fields, "
                        "prior-sponsor fields and plan names."),
        "person_rows_dropped": 0,
        "individual_rows": {"plans": n_ind_plans, "sponsors": n_ind_sponsors, "web": n_ind_web},
        "counts": {
            "rows_source": rows_source,
            "dropped_other_plan_year": total["dropped_other_plan_year"],
            "dropped_dfe": total["dropped_dfe"],
            "dropped_one_participant_plan": total["dropped_one_participant_plan"],
            "dropped_blank_or_redacted_name": total["dropped_blank_or_redacted_name"],
            "dropped_out_of_scope": total["dropped_out_of_scope"],
            "person_rows_dropped": 0,
            "individual_rows_plans": n_ind_plans,
            "individual_rows_sponsors": n_ind_sponsors,
            "individual_basis_plans_before_dedupe": {k[len("person_basis_"):]: v for k, v in sorted(total.items())
                                                     if k.startswith("person_basis_")},
            "dba_reads_as_person": total["dba_reads_as_person"],
            "duplicates_dropped": total["duplicates_dropped"],
            "plans_by_form_and_plan_year": dict(sorted(by_year_form.items())),
            "plans_by_entity_type": {str(k): v for k, v in sorted(ent.items(), key=lambda kv: str(kv[0]))},
            "plans_by_sector_basis": {str(k): v for k, v in sorted(sb.items(), key=lambda kv: str(kv[0]))},
            "plans_by_rollup_code": dict(rollups.most_common()),
            "sponsors_by_sector_basis": {str(k): v for k, v in sorted(spb.items(), key=lambda kv: str(kv[0]))},
            "plan_match": plan_match,
            "sponsor_match": sp_match,
            "sponsors_with_only_multi_employer_plans_left_out": multi_sponsors,
            "entity_keys_built": keys.built,
        },
        "tables": {
            "plans": {"rows_source": rows_source, "rows_kept": len(plans), "individual_rows": n_ind_plans,
                      "fields": plan_fields},
            "sponsors": {"rows_source": len(plans), "rows_kept": len(sponsors), "individual_rows": n_ind_sponsors,
                         "fields": sponsor_fields},
        },
        "keys": ["name", "name_key", "dba", "street", "city", "state", "zip5", "loc_zip5", "naics"],
        "gaps": [
            "Includes sole proprietors and individual registrants as published: sponsors whose name reads as a "
            "person's name are kept with their name, dba and mailing street and flagged individual = 1 (%d plans, "
            "%d sponsors, %d web rows). The flag is a name-shape test, so some individuals are missed and a few "
            "firms named after a person are flagged; filter individual = 0 for organisations."
            % (n_ind_plans, n_ind_sponsors, n_ind_web),
            "No hard identifier for entity matching: the source's sponsor EIN is never stored (contract rule), and "
            "the files carry no UEI, CAGE or DOT number. Joins are on normalised name + ZIP5 or name + state only.",
            "The DOL landing page (www.dol.gov ... form-5500-datasets) answers HTTP 403 'Access Denied' to an "
            "automated client, so the publisher's own description and terms text could not be read; the file "
            "layouts were read from the *_layout.txt files on askebsa.dol.gov instead.",
            "Active participants are employees covered by a plan, not total employment: staff not yet eligible, "
            "excluded classes and staff of employers without a plan are missing; in pension plans, eligible "
            "non-contributing employees count as active. Firms that use a PEO or a parent company's plan file "
            "under that sponsor's name, so their own headcount is absent.",
            "Small companies without a plan, or with a welfare plan under 100 participants that is unfunded or fully "
            "insured (exempt from filing), do not appear.",
            "Form 5500 large-plan financials (Schedule H/I) are separate files and were not read; plan assets are "
            "given only for 5500-SF rows.",
            "Plan year 2025 ('Latest' 2025 files) was not read: still filling while extended returns arrive.",
            "Rolled-up IRS business codes (e.g. 532400, 541700, 811210, 334500) are broader than the sector "
            "NAICS they contain, so sector_basis 'naics_rollup' rows include some off-sector sponsors. Sponsors "
            "filing 332900 or 333900 (where ordnance 332992-4 and industrial trucks 333924 sit) are kept only when "
            "the name matches the layer, so small ordnance and ground-equipment makers without a layer match are "
            "missed.",
        ],
        "script": "data/public/fetch/%s.py" % DATASET,
    }
    with open(PROV_PATH, "w") as f:
        json.dump(prov, f, indent=1, ensure_ascii=False)
        f.write("\n")
    log("done: %s" % json.dumps(prov["counts"]))


if __name__ == "__main__":
    main()
