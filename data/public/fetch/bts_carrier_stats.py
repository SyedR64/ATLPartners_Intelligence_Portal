#!/usr/bin/env python3
"""bts_carrier_stats: BTS Form 41 carrier-level figures (employees, operating revenue, fleet count and age).

Sources (data.bts.gov Socrata, keyless, public domain; BTS "Aviation Facts & Figures" (AFF) series)
    employees          AFF - P1a Employees Summary              https://data.bts.gov/d/em9t-xx9j
                       Form 41 Schedule P-1(a), average annual employment per carrier: full-time, part-time,
                       total and full-time-equivalent. Name only, no carrier code.
    operating_revenue  AFF - P12 Operating Revenues by Carrier  https://data.bts.gov/d/9tn7-rkk2
                       Form 41 Schedule P-1.2 operating revenue in US dollars (checked: Delta Air Lines 2024
                       Total = 61,790,498,000, i.e. dollars, not thousands), total plus the scheduled/charter
                       entity split as published. Has UNIQUE_CARRIER (same code space as T-100).
    fleet_age          AFF - Aircraft Fleet Age by Carrier      https://data.bts.gov/d/hinw-eisy
                       Form 41 Schedule B-43 summary: aircraft count and year-of-manufacture / age stats.
                       Name only. Data ends 2023 (rowsUpdatedAt 2024-12-12).
    Each CSV comes from /api/views/<id>/rows.csv?accessType=DOWNLOAD; each file's own as-of is the view's
    rowsUpdatedAt from /api/views/<id>.json.

Periods
    YEAR is text. Plain years ('2025') are full years. Partial years are published as '2026M1-8' (months 1 to 8)
    and '2026Q1-2' (quarters 1 to 2). Every row carries period (as published), year (int), months (count of months
    covered), partial_year (bool) and as_of (ISO, last day of the period). Partial rows must not be compared with
    full-year rows directly.

Filters
    Every Form 41 filer is an air carrier (NAICS 481xxx, in sector), so every row is kept except rows with a blank
    or redacted carrier name. A carrier name that reads as a person's name (shared screen
    sam_fpds_entities.person_name_basis) is kept as published and flagged individual = 1 (individual_basis = reason).

Raw
    Each CSV is stored gzip-compressed as <cache>/raw/bts_carrier_stats/<view id>.csv.gz (with <view id>.meta.json);
    --no-download rebuilds from those files. Deleted after staging unless --keep-raw.

Joins
    unique_carrier: from the source (operating_revenue) or bridged by name for employees / fleet_age (carrier_link
    says how). t100_airline_id / t100_name: the BTS T-100 stage (<cache>/stage/bts_t100/carrier_year.jsonl.gz) row
    with that UNIQUE_CARRIER code. match: the first entity key (uei, dot, cage, name_zip5, name_state) the row
    matches; these sources publish no identifier, ZIP or state, so match is null by construction.
    name_key_hit says whether name_key appears in the layer's name_state keys for any state (a name-only signal).

Python 3.9 standard library only. Usage:
    python3 data/public/fetch/bts_carrier_stats.py [--retrieved YYYY-MM-DD] [--keep-raw] [--no-download]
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

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import resolve  # noqa: E402  (imports build_db; that is fine)
import sam_fpds_entities as sfe  # noqa: E402

DATASET = "bts_carrier_stats"
TITLE = "BTS Form 41 carrier statistics: employees, operating revenue, fleet count and age"
PUBLISHER = "Bureau of Transportation Statistics, US Department of Transportation"
UA = "ATL-public-data/1.0"
REPO = os.path.abspath(os.path.join(HERE, "..", "..", ".."))
CACHE = os.path.expanduser("~/ATL/public-data-cache")
RAW = os.path.join(CACHE, "raw", DATASET)
STAGE = os.path.join(CACHE, "stage", DATASET)
T100_STAGE = os.path.join(CACHE, "stage", "bts_t100", "carrier_year.jsonl.gz")
FAA_STAGE = os.path.join(CACHE, "stage", "faa_registry", "aircraft.jsonl.gz")
ENTITY_KEYS = os.path.join(CACHE, "entity_keys.json.gz")

VIEWS = {
    "employees": {"id": "em9t-xx9j", "title": "AFF - P1a Employees Summary"},
    "operating_revenue": {"id": "9tn7-rkk2", "title": "AFF - P12 Operating Revenues by Carrier"},
    "fleet_age": {"id": "hinw-eisy", "title": "AFF - Aircraft Fleet Age by Carrier"},
}
CSV_URL = "https://data.bts.gov/api/views/%s/rows.csv?accessType=DOWNLOAD"
META_URL = "https://data.bts.gov/api/views/%s.json"
LANDING = "https://data.bts.gov/d/%s"

EMP_COLS = [("Full Time Employees", "full_time_employees"), ("Part Time Employees", "part_time_employees"),
            ("Total Employees", "total_employees"), ("Full-Time Equivalent Employees", "fte_employees")]
REV_COLS = [("Total", "op_revenue_total_usd"), ("Domestic (Scheduled)", "op_revenue_domestic_scheduled_usd"),
            ("Atlantic (Scheduled)", "op_revenue_atlantic_scheduled_usd"),
            ("Latin America (Scheduled)", "op_revenue_latin_america_scheduled_usd"),
            ("Pacific (Scheduled)", "op_revenue_pacific_scheduled_usd"),
            ("Domestic (Charter)", "op_revenue_domestic_charter_usd"),
            ("International (Charter)", "op_revenue_international_charter_usd")]
FLEET_COLS = [("Number Of Aircraft", "aircraft_count", int), ("Average Year of Manufacture", "avg_year_of_manufacture", float),
              ("Oldest Year of Manufacture", "oldest_year_of_manufacture", int),
              ("Youngest Year of Manufacture", "youngest_year_of_manufacture", int),
              ("Average Age", "avg_age_years", float), ("Oldest Age", "oldest_age_years", float),
              ("Youngest Age", "youngest_age_years", float)]
DBA_RE = re.compile(r"\s+(?:D\s*/\s*B\s*/\s*A|DBA)\s+", re.I)
REDACTED = re.compile(r"^(REDACTED|WITHHELD|N/?A|NONE|UNKNOWN|NULL|-+|\*+)$", re.I)


def log(*a):
    print(*a, file=sys.stderr, flush=True)


def http_get(url, tries=4, timeout=120):
    for i in range(tries):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": UA})
            with urllib.request.urlopen(req, timeout=timeout) as r:
                return r.read(), dict(r.headers)
        except Exception as e:  # noqa
            if i == tries - 1:
                raise
            log("retry", url, e)
            time.sleep(2 * (i + 1))


def ts_date(t):
    return dt.datetime.utcfromtimestamp(int(t)).date().isoformat() if t else None


def month_end(y, m):
    nxt = dt.date(y + (m == 12), m % 12 + 1, 1)
    return (nxt - dt.timedelta(days=1)).isoformat()


def parse_period(p):
    """'2025' -> full year; '2026M1-8' -> months 1..8; '2026Q1-2' -> quarters 1..2. Returns dict or None."""
    p = (p or "").strip()
    m = re.fullmatch(r"(\d{4})", p)
    if m:
        y = int(p)
        return {"year": y, "months": 12, "partial_year": False, "as_of": "%d-12-31" % y}
    m = re.fullmatch(r"(\d{4})M(\d{1,2})-(\d{1,2})", p)
    if m:
        y, a, b = int(m.group(1)), int(m.group(2)), int(m.group(3))
        return {"year": y, "months": b - a + 1, "partial_year": (b - a + 1) < 12, "as_of": month_end(y, b)}
    m = re.fullmatch(r"(\d{4})Q(\d)-(\d)", p)
    if m:
        y, a, b = int(m.group(1)), int(m.group(2)), int(m.group(3))
        return {"year": y, "months": 3 * (b - a + 1), "partial_year": (b - a + 1) < 4, "as_of": month_end(y, 3 * b)}
    return None


def num(s, typ=int):
    s = (s or "").strip().replace(",", "")
    if s == "":
        return None
    v = float(s)
    if typ is int:
        return int(round(v))
    return v


def legal_key(name):
    """nm() of the legal part of a name (before d/b/a, f/k/a, a/k/a) with AIRLINES singularised: a looser bridge key."""
    k = resolve.nm(resolve.DBA_SPLIT.split(name)[0])
    return re.sub(r"\bAIRLINES\b", "AIRLINE", k) if k else None


def sha256_file(path):
    """sha256 of the CSV as downloaded (the gzip on disk is decompressed while hashing)."""
    h = hashlib.sha256()
    with gzip.open(path, "rb") as f:
        for b in iter(lambda: f.read(1 << 20), b""):
            h.update(b)
    return h.hexdigest()


def csv_bytes(path):
    n = 0
    with gzip.open(path, "rb") as f:
        for b in iter(lambda: f.read(1 << 20), b""):
            n += len(b)
    return n


# ---------------------------------------------------------------- inputs

def download(retrieved, no_download):
    os.makedirs(RAW, exist_ok=True)
    meta = {}
    for table, v in VIEWS.items():
        vid = v["id"]
        csv_path = os.path.join(RAW, vid + ".csv.gz")
        meta_path = os.path.join(RAW, vid + ".meta.json")
        if not no_download or not os.path.exists(csv_path):
            b, hdr = http_get(CSV_URL % vid)
            ctype = hdr.get("Content-Type", "")
            if "csv" not in ctype:
                raise SystemExit("%s: unexpected content type %r" % (vid, ctype))
            with gzip.open(csv_path, "wb") as f:
                f.write(b)
            time.sleep(1.0)
            mb, _ = http_get(META_URL % vid)
            with open(meta_path, "wb") as f:
                f.write(mb)
            time.sleep(1.0)
        m = json.load(open(meta_path))
        meta[table] = {
            "view_id": vid, "csv": csv_path, "bytes": csv_bytes(csv_path), "gz_bytes": os.path.getsize(csv_path),
            "sha256": sha256_file(csv_path),
            "rows_updated": ts_date(m.get("rowsUpdatedAt")), "view_modified": ts_date(m.get("viewLastModified")),
            "name": m.get("name"), "licence": (m.get("license") or {}).get("name"),
            "licence_url": (m.get("license") or {}).get("termsLink"), "attribution_link": m.get("attributionLink"),
            "columns": [c["name"] for c in m.get("columns", [])],
        }
        log("%s %s: %d bytes, rowsUpdatedAt %s" % (table, vid, meta[table]["bytes"], meta[table]["rows_updated"]))
    return meta


def load_t100():
    """UNIQUE_CARRIER -> (airline_id, name) from the latest T-100 window; name -> code and name_key -> codes."""
    by_code, by_name, by_key = {}, {}, {}
    if not os.path.exists(T100_STAGE):
        log("T-100 stage missing: no T-100 links")
        return by_code, by_name, by_key
    rows = [json.loads(l) for l in gzip.open(T100_STAGE, "rt")]
    rows.sort(key=lambda r: r.get("window") or "")
    for r in rows:  # later windows overwrite earlier ones
        for code in r.get("unique_carriers_all") or [r.get("unique_carrier")]:
            if code:
                by_code[code] = (r.get("airline_id"), r.get("name"))
        if r.get("name") and r.get("unique_carrier"):
            by_name[r["name"].strip().upper()] = r["unique_carrier"]
            k = resolve.nm(r["name"])
            if k:
                by_key.setdefault(k, set()).add(r["unique_carrier"])
    log("T-100 carriers: %d codes" % len(by_code))
    return by_code, by_name, by_key


def load_entity_keys():
    d = json.load(gzip.open(ENTITY_KEYS, "rt"))
    names_any_state = set(k.rsplit("|", 1)[0] for k in d["name_state"])
    return d, names_any_state


# ---------------------------------------------------------------- main

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--retrieved", default=dt.date.today().isoformat())
    ap.add_argument("--keep-raw", action="store_true")
    ap.add_argument("--no-download", action="store_true")
    a = ap.parse_args()

    meta = download(a.retrieved, a.no_download)
    given, surnames = sfe.load_given_names(FAA_STAGE)
    log("given names %d, surnames %d" % (len(given), len(surnames)))
    t100_code, t100_name, t100_key = load_t100()
    ek, ek_names = load_entity_keys()

    raw = {}
    for table, m in meta.items():
        with gzip.open(m["csv"], "rt", newline="", encoding="utf-8-sig") as f:
            raw[table] = list(csv.DictReader(f))

    # name -> code bridge from the revenue table (same Form 41 filer names), per year and overall
    rev_name_year, rev_name, rev_key, rev_key2_year = {}, {}, {}, {}
    rev_years = []
    for r in raw["operating_revenue"]:
        n, c = (r.get("CARRIER_NAME") or "").strip(), (r.get("UNIQUE_CARRIER") or "").strip()
        per = parse_period(r.get("YEAR"))
        if n and c and per:
            rev_years.append(per["year"])
            rev_name_year[(n.upper(), r["YEAR"])] = c
            rev_name.setdefault(n.upper(), set()).add(c)
            k = resolve.nm(n)
            if k:
                rev_key.setdefault(k, set()).add(c)
            k2 = legal_key(n)
            if k2:
                rev_key2_year.setdefault((k2, per["year"]), set()).add(c)
    rev_first_year = min(rev_years)
    t100_key2 = {}
    for nmu, code in t100_name.items():
        k2 = legal_key(nmu)
        if k2:
            t100_key2.setdefault(k2, set()).add(code)

    def bridge(name, period, year):
        up = name.upper()
        if (up, period) in rev_name_year:
            return rev_name_year[(up, period)], "name_exact_p12_same_year"
        if len(rev_name.get(up, ())) == 1:
            return next(iter(rev_name[up])), "name_exact_p12"
        if up in t100_name:
            return t100_name[up], "name_exact_t100"
        k = resolve.nm(name)
        if k and len(rev_key.get(k, ())) == 1:
            return next(iter(rev_key[k])), "name_key_p12"
        if k and len(t100_key.get(k, ())) == 1:
            return next(iter(t100_key[k])), "name_key_t100"
        # looser legal-name key (part before d/b/a, AIRLINES -> AIRLINE) only for years the revenue table covers,
        # so a code later reused by a merged carrier is not pinned on an older, different filer
        k2 = legal_key(name)
        if k2 and year >= rev_first_year:
            if len(rev_key2_year.get((k2, year), ())) == 1:
                return next(iter(rev_key2_year[(k2, year)])), "legal_key_p12_same_year"
            if len(t100_key2.get(k2, ())) == 1:
                return next(iter(t100_key2[k2])), "legal_key_t100"
        return None, None

    counts = {}
    staged = {}
    period_bad = {}
    for table, rows in raw.items():
        name_col = "CARRIER_NAME" if table == "operating_revenue" else "UNIQUE_CARRIER_NAME"
        c = {"rows_source": len(rows), "blank_or_redacted_name": 0, "individual": 0, "bad_period": 0,
             "duplicates": 0}
        out, seen = [], set()
        for r in rows:
            name = (r.get(name_col) or "").strip()
            if not name or REDACTED.match(name):
                c["blank_or_redacted_name"] += 1
                continue
            basis = sfe.person_name_basis(name, given, surnames)
            per = parse_period(r.get("YEAR"))
            if not per:
                c["bad_period"] += 1
                period_bad.setdefault(table, set()).add(r.get("YEAR"))
                continue
            key = resolve.nm(name)
            dm = DBA_RE.split(name, maxsplit=1)
            row = {"name": name, "dba": dm[1].strip() if len(dm) == 2 and dm[1].strip() else None,
                   "name_key": key, "match": None, "name_key_hit": bool(key and key in ek_names),
                   "individual": 1 if basis else 0, "individual_basis": basis}
            if table == "operating_revenue":
                code = (r.get("UNIQUE_CARRIER") or "").strip() or None
                link = "source_code" if code else None
            else:
                code, link = bridge(name, r["YEAR"].strip(), per["year"])
            t = t100_code.get(code) if code else None
            row.update({"unique_carrier": code, "carrier_link": link,
                        "t100_airline_id": t[0] if t else None, "t100_name": t[1] if t else None,
                        "period": r["YEAR"].strip()})
            row.update(per)
            if table == "employees":
                for src, dst in EMP_COLS:
                    row[dst] = num(r.get(src))
            elif table == "operating_revenue":
                for src, dst in REV_COLS:
                    row[dst] = num(r.get(src))
                parts = [row[d] for s, d in REV_COLS[1:] if row[d] is not None]
                row["components_sum_matches_total"] = (row["op_revenue_total_usd"] is not None and
                                                       abs(sum(parts) - row["op_revenue_total_usd"]) <= 1)
            else:
                for src, dst, typ in FLEET_COLS:
                    v = num(r.get(src), typ)
                    row[dst] = round(v, 2) if isinstance(v, float) else v
            dk = (name.upper(), row["period"], row["unique_carrier"] if table == "operating_revenue" else None)
            if dk in seen:
                c["duplicates"] += 1
            seen.add(dk)
            c["individual"] += row["individual"]
            out.append(row)
        c["rows_kept"] = len(out)
        c["match"] = {k: sum(1 for x in out if x["match"] == k) for k in ("uei", "dot", "cage", "name_zip5", "name_state")}
        c["name_key_hit_rows"] = sum(1 for x in out if x["name_key_hit"])
        c["name_key_hit_carriers"] = len(set(x["name_key"] for x in out if x["name_key_hit"]))
        c["carriers"] = len(set(x["name_key"] for x in out))
        c["t100_linked_rows"] = sum(1 for x in out if x["t100_airline_id"])
        c["code_linked_rows"] = sum(1 for x in out if x["unique_carrier"])
        c["carrier_link"] = {}
        for x in out:
            c["carrier_link"][str(x["carrier_link"])] = c["carrier_link"].get(str(x["carrier_link"]), 0) + 1
        if table == "operating_revenue":
            c["components_sum_mismatch_rows"] = sum(1 for x in out if not x["components_sum_matches_total"])
        c["periods"] = sorted(set(x["period"] for x in out))
        counts[table] = c
        staged[table] = out
        log(table, json.dumps({k: v for k, v in c.items() if k != "periods"}))

    # ---- stage
    os.makedirs(STAGE, exist_ok=True)
    for table, rows in staged.items():
        p = os.path.join(STAGE, table + ".jsonl.gz")
        with gzip.open(p + ".part", "wt") as g:
            for r in rows:
                g.write(json.dumps(r, separators=(",", ":")) + "\n")
        os.replace(p + ".part", p)
        log("staged", table, len(rows))

    # ---- web: one row per carrier active in the latest two full years of revenue or employees
    def latest_full(rows):
        return max(r["year"] for r in rows if not r["partial_year"])
    rev_full = latest_full(staged["operating_revenue"])
    emp_full = latest_full(staged["employees"])
    active_from = min(rev_full, emp_full) - 1

    groups = {}

    def gkey(r):
        return ("C", r["unique_carrier"]) if r["unique_carrier"] else ("N", r["name_key"])

    for table in ("operating_revenue", "employees"):
        for r in staged[table]:
            if r["year"] >= active_from:
                g = groups.setdefault(gkey(r), {"names": {}, "code": r["unique_carrier"], "ind": {}})
                g["names"][r["as_of"]] = r["name"]
                g["ind"][r["as_of"]] = r["individual"]
    for table, rows in staged.items():
        for r in rows:
            g = groups.get(gkey(r))
            if g is None:
                continue
            g.setdefault(table, []).append(r)

    def pick(rows, partial):
        rs = [r for r in rows or [] if r["partial_year"] == partial]
        return max(rs, key=lambda r: r["as_of"]) if rs else None

    web_rows = []
    for k, g in groups.items():
        rf, rp = pick(g.get("operating_revenue"), False), pick(g.get("operating_revenue"), True)
        ef, ep = pick(g.get("employees"), False), pick(g.get("employees"), True)
        fl = pick(g.get("fleet_age"), False)
        name = g["names"][max(g["names"])]
        ind = g["ind"][max(g["ind"])]
        web_rows.append([
            None, name, g["code"],
            rf["period"] if rf else None, rf["op_revenue_total_usd"] if rf else None,
            rp["period"] if rp else None, rp["op_revenue_total_usd"] if rp else None,
            ef["period"] if ef else None, ef["total_employees"] if ef else None, ef["fte_employees"] if ef else None,
            ep["period"] if ep else None, ep["fte_employees"] if ep else None,
            fl["period"] if fl else None, fl["aircraft_count"] if fl else None, fl["avg_age_years"] if fl else None,
            ind,
        ])
    web_rows.sort(key=lambda x: (-(x[4] or -1), -(x[9] or -1), x[1]))
    for i, x in enumerate(web_rows, 1):
        x[0] = i
    cols = ["rank", "carrier", "carrier_code", "revenue_period", "op_revenue_usd", "revenue_ytd_period",
            "op_revenue_ytd_usd", "employees_period", "employees_total", "employees_fte", "employees_ytd_period",
            "employees_ytd_fte", "fleet_period", "aircraft", "avg_aircraft_age_years", "individual"]

    as_ofs = {t: meta[t]["rows_updated"] for t in meta}
    oldest = min(as_ofs.values())
    rev_ytd = sorted(set(r["period"] for r in staged["operating_revenue"] if r["partial_year"]))
    emp_ytd = sorted(set(r["period"] for r in staged["employees"] if r["partial_year"]))
    fleet_max = max(r["year"] for r in staged["fleet_age"])
    note = ("BTS Form 41 figures as published, per air carrier (real figures, not estimates). Rows = every carrier with "
            "operating revenue or employee rows for %d or later (%d carriers), ranked by op_revenue_usd of the carrier's "
            "latest full year, then employees_fte. op_revenue_usd is total operating revenue in US dollars (Schedule P-1.2) "
            "for revenue_period; op_revenue_ytd_usd is the partial-year figure for revenue_ytd_period (%s = quarters 1-2), "
            "not comparable with full years. employees_* are average annual employment (Schedule P-1(a)) for "
            "employees_period; employees_ytd_fte covers %s (months 1-8). aircraft and avg_aircraft_age_years come from the "
            "AFF fleet-age table, which ends in %d. carrier_code is the DOT UNIQUE_CARRIER code (same code space as "
            "T-100); for the employee and fleet tables, which publish names only, it is bridged by carrier name. "
            "source_as_of is the oldest of the three files' data.bts.gov rowsUpdatedAt dates: employees %s, operating "
            "revenue %s, fleet age %s. individual = 1 marks a carrier whose name reads as a person's name (%d rows); "
            "filter individual = 0 for organisations only."
            % (active_from, len(web_rows), ", ".join(rev_ytd), ", ".join(emp_ytd), fleet_max,
               as_ofs["employees"], as_ofs["operating_revenue"], as_ofs["fleet_age"],
               sum(1 for x in web_rows if x[-1])))
    web = {"dataset": DATASET, "title": TITLE, "source_url": LANDING % VIEWS["operating_revenue"]["id"],
           "retrieved": a.retrieved, "source_as_of": oldest, "note": note, "cols": cols, "rows": web_rows}
    wp = os.path.join(REPO, "data", "public", "web", DATASET + ".json")
    with open(wp, "w") as f:
        json.dump(web, f, indent=1)
        f.write("\n")
    log("web rows", len(web_rows), os.path.getsize(wp), "bytes")

    # ---- provenance
    common = {"name": "name as published (UNIQUE_CARRIER_NAME, or CARRIER_NAME in the revenue table)",
              "dba": "the part of name after 'd/b/a' or 'dba', when the published name has one; else null",
              "name_key": "resolve.nm(name): normalised matching name",
              "match": "first entity key matched (uei, dot, cage, name_zip5, name_state); always null: the source "
                       "publishes no identifier, ZIP or state",
              "name_key_hit": "derived: name_key appears in the layer's name_state keys for at least one state "
                              "(name-only signal, not an entity match)",
              "unique_carrier": "DOT UNIQUE_CARRIER code (source column in operating_revenue; bridged by name otherwise)",
              "carrier_link": "how unique_carrier was found: source_code; name_exact_p12_same_year / name_exact_p12 "
                              "(exact CARRIER_NAME in the revenue table); name_exact_t100 (exact T-100 "
                              "UNIQUE_CARRIER_NAME); name_key_p12 / name_key_t100 (same name_key, one code only); null",
              "t100_airline_id": "AIRLINE_ID of the bts_t100 carrier_year stage row with this UNIQUE_CARRIER code "
                                 "(latest T-100 window); null if the code is not in the T-100 stage",
              "t100_name": "UNIQUE_CARRIER_NAME of that T-100 row (check against name: codes can be reused over years)",
              "period": "YEAR as published: 'YYYY' full year, 'YYYYMa-b' months a..b, 'YYYYQa-b' quarters a..b",
              "year": "calendar year of the period (int)", "months": "months covered by the period",
              "partial_year": "true when the period covers less than 12 months",
              "as_of": "ISO date, last day of the period",
              "individual": "1 when name reads as a person's name (person_rule), else 0; derived, not in the source",
              "individual_basis": "why individual is 1: the shared screen's reason (initial, given_name, ...); null "
                                  "when 0"}
    fields = {
        "employees": dict(common, **{
            "full_time_employees": "Full Time Employees (average annual employment, Form 41 P-1(a))",
            "part_time_employees": "Part Time Employees", "total_employees": "Total Employees",
            "fte_employees": "Full-Time Equivalent Employees"}),
        "operating_revenue": dict(common, **{
            "op_revenue_total_usd": "Total operating revenue, US dollars (column Total); units checked against a "
                                    "large carrier's published annual revenue: dollars, not thousands",
            "op_revenue_domestic_scheduled_usd": "Domestic (Scheduled), USD",
            "op_revenue_atlantic_scheduled_usd": "Atlantic (Scheduled), USD",
            "op_revenue_latin_america_scheduled_usd": "Latin America (Scheduled), USD",
            "op_revenue_pacific_scheduled_usd": "Pacific (Scheduled), USD",
            "op_revenue_domestic_charter_usd": "Domestic (Charter), USD",
            "op_revenue_international_charter_usd": "International (Charter), USD",
            "components_sum_matches_total": "derived check: the published entity columns add up to Total (within $1)"}),
        "fleet_age": dict(common, **{
            "aircraft_count": "Number Of Aircraft", "avg_year_of_manufacture": "Average Year of Manufacture (2 dp)",
            "oldest_year_of_manufacture": "Oldest Year of Manufacture",
            "youngest_year_of_manufacture": "Youngest Year of Manufacture",
            "avg_age_years": "Average Age, years (2 dp)", "oldest_age_years": "Oldest Age, years",
            "youngest_age_years": "Youngest Age, years"}),
    }
    sources = []
    for table, m in meta.items():
        sources.append({"url": CSV_URL % m["view_id"], "file": m["view_id"] + ".csv.gz", "table": table,
                        "landing_url": LANDING % m["view_id"], "metadata_url": META_URL % m["view_id"],
                        "title": m["name"], "retrieved": a.retrieved, "bytes": m["bytes"], "sha256": m["sha256"],
                        "source_as_of": m["rows_updated"],
                        "source_as_of_note": "data.bts.gov rowsUpdatedAt (view last modified %s)" % m["view_modified"],
                        "columns": m["columns"]})
    prov = {
        "dataset": DATASET, "title": TITLE, "publisher": PUBLISHER, "sources": sources,
        "licence": "%s (data.bts.gov licence field; terms %s). Attribution: U.S. DOT/Bureau of Transportation Statistics."
                   % (meta["employees"]["licence"], meta["employees"]["licence_url"]),
        "refresh": "Employees and operating revenue: updated as BTS releases Form 41 data (rows last updated %s, data "
                   "through %s and %s). Fleet age: annual, but last updated %s with data through %d."
                   % (as_ofs["employees"], ", ".join(emp_ytd), ", ".join(rev_ytd), as_ofs["fleet_age"], fleet_max),
        "filters": "All three files are read whole. Every Form 41 filer is an air carrier (NAICS 481xxx, one of the five "
                   "sectors), so every row is kept except rows with a blank or redacted carrier name. Carriers whose "
                   "name reads as a person's name are kept and flagged (person_rule). No NAICS is published, so naics is not staged. Partial "
                   "years are kept and flagged (partial_year). Web file: carriers with revenue or employee rows for %d "
                   "or later." % active_from,
        "person_rule": "Rows are kept and flagged, never dropped or blanked for being a person: every row carries "
                       "individual (0/1) and individual_basis. individual = 1 when the carrier name reads as a person's "
                       "name by the shared screen sam_fpds_entities.person_name_basis (given names and surnames counted "
                       "from the FAA registry stage). The sources mark no row as an individual. Names stay as "
                       "published. Filter individual = 0 to narrow a list to organisations.",
        "person_rows_dropped": 0,
        "individual_rows": {t: counts[t]["individual"] for t in counts},
        "tables": {t: {"rows_source": counts[t]["rows_source"], "rows_kept": counts[t]["rows_kept"],
                       "individual_rows": counts[t]["individual"],
                       "dropped": {"blank_or_redacted_name": counts[t]["blank_or_redacted_name"],
                                   "bad_period": counts[t]["bad_period"]},
                       "carriers": counts[t]["carriers"], "periods": counts[t]["periods"],
                       "match": counts[t]["match"], "name_key_hit_rows": counts[t]["name_key_hit_rows"],
                       "name_key_hit_carriers": counts[t]["name_key_hit_carriers"],
                       "code_linked_rows": counts[t]["code_linked_rows"], "t100_linked_rows": counts[t]["t100_linked_rows"],
                       "carrier_link": counts[t]["carrier_link"],
                       "stage": "<cache>/stage/%s/%s.jsonl.gz" % (DATASET, t), "fields": fields[t]}
                   for t in counts},
        "keys": ["name", "name_key", "unique_carrier (DOT carrier code; source in operating_revenue, bridged by name "
                 "for employees and fleet_age)", "t100_airline_id (join to bts_t100 carrier_year.airline_id)"],
        "gaps": [
            "Includes sole proprietors and individual registrants as published: a carrier whose name reads as a "
            "person's name is staged as BTS released it, flagged individual = 1 (%s). Filter individual = 0 for "
            "organisations only." % ", ".join("%s %d" % (t, counts[t]["individual"]) for t in counts),
            "No UEI, USDOT number, CAGE, address, ZIP or state in any of the three files, so match against the layer's "
            "entity keys is null for every row; name_key_hit is a name-only signal for the resolver.",
            "employees and fleet_age publish carrier names only (no carrier code); unique_carrier is bridged by name and "
            "is null where no unambiguous bridge exists (see carrier_link counts).",
            "Fleet age (hinw-eisy) is stale: rowsUpdatedAt %s, newest year %d." % (as_ofs["fleet_age"], fleet_max),
            "The per-aircraft B-43 inventory is not on data.bts.gov as a keyless bulk file; only this summary is used.",
            "Only carriers that file Form 41 appear (large certificated carriers); Part 135 charter operators are absent.",
            "Latest periods are partial years (%s, %s); do not compare them with full years."
            % (", ".join(emp_ytd), ", ".join(rev_ytd)),
        ],
        "notes": {"revenue_components_mismatch_rows": counts["operating_revenue"]["components_sum_mismatch_rows"],
                  "duplicate_rows": {t: counts[t]["duplicates"] for t in counts}},
        "script": "data/public/fetch/%s.py" % DATASET,
    }
    pp = os.path.join(REPO, "data", "public", "provenance", DATASET + ".json")
    with open(pp, "w") as f:
        json.dump(prov, f, indent=1)
        f.write("\n")
    log("provenance written")

    if not a.keep_raw:
        for m in meta.values():
            for p in (m["csv"], os.path.join(RAW, m["view_id"] + ".meta.json")):
                if os.path.exists(p):
                    os.remove(p)
        log("raw files deleted")
    print(json.dumps({t: {k: v for k, v in counts[t].items() if k != "periods"} for t in counts}, indent=1))


if __name__ == "__main__":
    main()
