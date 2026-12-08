#!/usr/bin/env python3
"""usaspending_awards: federal prime contract awards (DoD, DHS, NASA) in aerospace and defense NAICS codes.

Source
    USAspending.gov API v2 (U.S. Department of the Treasury, Bureau of the Fiscal Service), https://api.usaspending.gov
    No key or login. Contract data comes from FPDS-NG via the DATA Act broker. Endpoints used:
      GET  /api/v2/awards/last_updated/                       publisher's as-of date
      POST /api/v2/search/spending_by_award_count/            slice sizing (counts)
      POST /api/v2/search/spending_by_award/                  award rows (prime award summaries), 100 per page
      POST /api/v2/search/spending_by_category/recipient/     obligations per recipient per fiscal year
      GET  /api/v2/recipient/<recipient_hash>/                 parent UEI/name for the largest recipients
      GET  /api/v2/awards/<generated_internal_id>/             ceiling, potential end, office, competition for the
                                                               largest expiring awards
    Licence: CC0-1.0 per https://github.com/fedspendingtransparency/usaspending-api ; public federal data under the DATA Act.

Filters
    Awarding toptier agency in {Department of Defense, Department of Homeland Security,
    National Aeronautics and Space Administration}; award type codes A, B, C, D (BPA call, purchase order,
    delivery order, definitive contract; IDV master vehicles are excluded so ceilings are not mixed with
    obligations); NAICS in NAICS_KEEP (the 12 task codes plus 334220, which the Trident tool page filters on);
    time_period 2023-10-01 (start of FY2024) to the retrieval date with USAspending's default award-search
    semantics: the award's latest action date is on or after the start and its base (signed) date is on or
    before the end, i.e. awards with contract activity in FY2024 through FY2027 to date.
    The API caps offset paging at 50,000 rows, so each agency x NAICS slice larger than SLICE_MAX is split into
    award-amount bands (bisected until each band is small enough). Bands share their edge values, so rows are
    de-duplicated on generated_internal_id.

Outputs
    stage <stage-dir>/awards.jsonl.gz           one row per award (generated_internal_id), normalised field names
    stage <stage-dir>/recipients.jsonl.gz       one row per recipient (UEI, else USAspending recipient hash) with
                                                obligations by fiscal year (transaction action dates, same filters)
    stage <stage-dir>/expiring_awards.jsonl.gz  awards whose current period-of-performance end falls between the
                                                retrieval date and 18 months later, largest obligations first
    web   data/public/web/usaspending_awards.json   top 300 expiring awards by obligations to date (cols/rows)
                                                    plus the top 200 recipients (recipients_cols/recipients_rows)
    prov  data/public/provenance/usaspending_awards.json
    Raw API pages are written to <raw-dir> as gzip JSON lines (resumable: finished slices are skipped) and are
    deleted at the end unless --keep-raw (the sample/ folder is never touched).

Usage
    python3 data/public/fetch/usaspending_awards.py [--raw-dir DIR] [--stage-dir DIR] [--retrieved YYYY-MM-DD]
                                                    [--keep-raw] [--enrich-top N] [--detail-top N]
"""
import argparse
import datetime as dt
import gzip
import hashlib
import json
import os
import shutil
import sys
import time
import urllib.error
import urllib.request
from collections import Counter, defaultdict

DATASET = "usaspending_awards"
API = "https://api.usaspending.gov/api/v2/"
UA = "ATL-public-data/1.0"
HOME = os.path.expanduser("~")
REPO = os.path.abspath(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", ".."))
DEFAULT_RAW = os.path.join(HOME, "ATL", "public-data-cache", "raw", DATASET)
DEFAULT_STAGE = os.path.join(HOME, "ATL", "public-data-cache", "stage", DATASET)
WEB_PATH = os.path.join(REPO, "data", "public", "web", DATASET + ".json")
PROV_PATH = os.path.join(REPO, "data", "public", "provenance", DATASET + ".json")

AGENCIES = [
    ("dod", "Department of Defense"),
    ("dhs", "Department of Homeland Security"),
    ("nasa", "National Aeronautics and Space Administration"),
]
NAICS_KEEP = ["336411", "336412", "336413", "336414", "336415", "336419", "334511", "334220",
              "488190", "541330", "541715", "541512", "811310"]
AWARD_TYPES = ["A", "B", "C", "D"]
WINDOW_START = "2023-10-01"
SLICE_MAX = 45000          # API offset cap is 50,000 rows; keep headroom
PAGE = 100
MIN_INTERVAL = 0.55        # seconds between requests (<= 2 req/s per the data contract)
EXPIRY_MONTHS = 18
WEB_EXPIRING_N = 300
WEB_RECIPIENTS_N = 200

AWARD_FIELDS = ["Award ID", "generated_internal_id", "Recipient Name", "recipient_id", "Recipient UEI",
                "Recipient Location", "Primary Place of Performance", "Awarding Agency", "Awarding Sub Agency",
                "Funding Agency", "Funding Sub Agency", "Award Amount", "Description", "Contract Award Type",
                "Start Date", "End Date", "Last Date to Order", "Base Obligation Date", "NAICS", "PSC",
                "Last Modified Date"]

_last_call = [0.0]
_stats = defaultdict(lambda: {"requests": 0, "bytes": 0})


def log(msg):
    print("[%s %s] %s" % (DATASET, dt.datetime.now().strftime("%H:%M:%S"), msg), file=sys.stderr, flush=True)


def _request(method, path, body=None, tries=6):
    url = API + path
    data = json.dumps(body).encode() if body is not None else None
    headers = {"User-Agent": UA, "Accept": "application/json"}
    if data is not None:
        headers["Content-Type"] = "application/json"
    delay = 2.0
    for attempt in range(tries):
        wait = MIN_INTERVAL - (time.time() - _last_call[0])
        if wait > 0:
            time.sleep(wait)
        _last_call[0] = time.time()
        try:
            req = urllib.request.Request(url, data=data, headers=headers, method=method)
            with urllib.request.urlopen(req, timeout=180) as f:
                raw = f.read()
            if path.startswith("recipient/"):
                key = "recipient/{recipient_hash}/"
            elif path.startswith("awards/") and not path.startswith("awards/last_updated"):
                key = "awards/{generated_internal_id}/"
            else:
                key = path
            _stats[key]["requests"] += 1
            _stats[key]["bytes"] += len(raw)
            return json.loads(raw)
        except urllib.error.HTTPError as e:
            msg = e.read()[:300]
            if e.code in (429, 500, 502, 503, 504) and attempt < tries - 1:
                log("HTTP %s on %s, retry in %.0fs" % (e.code, path, delay))
                time.sleep(delay)
                delay *= 2
                continue
            raise RuntimeError("HTTP %s on %s: %s" % (e.code, path, msg))
        except (urllib.error.URLError, TimeoutError, ConnectionError, OSError) as e:
            if attempt < tries - 1:
                log("network error on %s (%s), retry in %.0fs" % (path, e, delay))
                time.sleep(delay)
                delay *= 2
                continue
            raise


def post(path, body):
    return _request("POST", path, body)


def get(path):
    return _request("GET", path)


# ---------------------------------------------------------------- filters and slicing

def base_filters(agency_name, start, end, naics=None, band=None):
    f = {
        "award_type_codes": AWARD_TYPES,
        "agencies": [{"type": "awarding", "tier": "toptier", "name": agency_name}],
        "naics_codes": {"require": list(naics or NAICS_KEEP)},
        "time_period": [{"start_date": start, "end_date": end}],
    }
    if band is not None:
        f["award_amounts"] = [{"lower_bound": int(band[0]), "upper_bound": int(band[1])}]
    return f


def count(filters):
    d = post("search/spending_by_award_count/", {"filters": filters})
    return int(d["results"]["contracts"])


INITIAL_BANDS = [(-1e13, 0.0), (0.0, 1000.0), (1000.0, 10000.0), (10000.0, 100000.0),
                 (100000.0, 1000000.0), (1000000.0, 1e13)]


def split_band(lo, hi):
    # the award search accepts whole-dollar bounds only (fractional bounds return HTTP 422)
    if lo > 0:
        mid = float(int(round((lo * hi) ** 0.5)))
    else:
        mid = float(int(round((lo + hi) / 2.0)))
    return [(lo, mid), (mid, hi)]


def plan_slices(raw_dir, window_end):
    path = os.path.join(raw_dir, "plan.json")
    if os.path.exists(path):
        with open(path) as fh:
            plan = json.load(fh)
        if plan.get("window_end") == window_end:
            log("re-using slice plan (%d slices)" % len(plan["slices"]))
            return plan
    slices = []
    totals = {}
    for ag_id, ag_name in AGENCIES:
        tot = count(base_filters(ag_name, WINDOW_START, window_end))
        totals[ag_id] = tot
        log("%s: %d awards in window" % (ag_id, tot))
        for n in NAICS_KEEP:
            c = count(base_filters(ag_name, WINDOW_START, window_end, [n]))
            if c == 0:
                continue
            if c <= SLICE_MAX:
                slices.append({"id": "%s_%s" % (ag_id, n), "agency": ag_name, "naics": n, "band": None, "count": c})
                continue
            todo = list(INITIAL_BANDS)
            while todo:
                lo, hi = todo.pop(0)
                bc = count(base_filters(ag_name, WINDOW_START, window_end, [n], (lo, hi)))
                if bc == 0:
                    continue
                if bc > SLICE_MAX:
                    todo = split_band(lo, hi) + todo
                    continue
                slices.append({"id": "%s_%s_%s_%s" % (ag_id, n, ("%.2f" % lo).replace("-", "m"), "%.2f" % hi),
                               "agency": ag_name, "naics": n, "band": [lo, hi], "count": bc})
            log("%s %s: %d awards split into %d amount bands" % (ag_id, n, c,
                sum(1 for s in slices if s["naics"] == n and s["agency"] == ag_name)))
    plan = {"window_start": WINDOW_START, "window_end": window_end, "agency_totals": totals, "slices": slices}
    with open(path, "w") as fh:
        json.dump(plan, fh, indent=1)
    return plan


def fetch_slice(raw_dir, s, window_end):
    out = os.path.join(raw_dir, "awards", s["id"] + ".jsonl.gz")
    if os.path.exists(out):
        return out
    os.makedirs(os.path.dirname(out), exist_ok=True)
    tmp = out + ".part"
    filters = base_filters(s["agency"], WINDOW_START, window_end, [s["naics"]],
                           tuple(s["band"]) if s["band"] else None)
    seen = set()
    n_rows = 0
    page = 1
    with gzip.open(tmp, "wt", encoding="utf-8") as fh:
        while True:
            body = {"filters": filters, "fields": AWARD_FIELDS, "sort": "Award Amount", "order": "desc",
                    "limit": PAGE, "page": page}
            d = post("search/spending_by_award/", body)
            rows = d.get("results") or []
            for r in rows:
                fh.write(json.dumps(r, separators=(",", ":")) + "\n")
                seen.add(r.get("generated_internal_id"))
            n_rows += len(rows)
            if len(rows) < PAGE:
                break
            page += 1
            if page * PAGE > 50000:
                raise RuntimeError("slice %s exceeds the 50,000-row paging cap" % s["id"])
    if len(seen) != s["count"]:
        log("WARN slice %s: count endpoint said %d, paged %d rows (%d unique)" % (s["id"], s["count"], n_rows, len(seen)))
    os.replace(tmp, out)
    log("slice %s: %d rows" % (s["id"], n_rows))
    return out


# ---------------------------------------------------------------- recipient fiscal-year totals

def fiscal_years(window_end):
    end = dt.date.fromisoformat(window_end)
    out = []
    fy = 2024
    while True:
        s = dt.date(fy - 1, 10, 1)
        if s > end:
            break
        e = min(dt.date(fy, 9, 30), end)
        out.append((fy, s.isoformat(), e.isoformat(), e < dt.date(fy, 9, 30)))
        fy += 1
    return out


def fetch_recipient_fy(raw_dir, window_end):
    files = []
    for ag_id, ag_name in AGENCIES:
        for fy, s, e, partial in fiscal_years(window_end):
            out = os.path.join(raw_dir, "recipient_fy", "%s_fy%d.jsonl.gz" % (ag_id, fy))
            files.append((ag_id, fy, out))
            if os.path.exists(out):
                continue
            os.makedirs(os.path.dirname(out), exist_ok=True)
            tmp = out + ".part"
            filters = base_filters(ag_name, s, e)
            page = 1
            n = 0
            with gzip.open(tmp, "wt", encoding="utf-8") as fh:
                while True:
                    d = post("search/spending_by_category/recipient/", {"filters": filters, "limit": PAGE, "page": page})
                    rows = d.get("results") or []
                    for r in rows:
                        fh.write(json.dumps(r, separators=(",", ":")) + "\n")
                    n += len(rows)
                    if len(rows) < PAGE:
                        break
                    page += 1
            os.replace(tmp, out)
            log("recipient totals %s FY%d: %d recipients" % (ag_id, fy, n))
    return files


# ---------------------------------------------------------------- normalisation helpers

def iter_jsonl_gz(path):
    with gzip.open(path, "rt", encoding="utf-8") as fh:
        for line in fh:
            if line.strip():
                yield json.loads(line)


def clean(v):
    if v is None:
        return None
    if isinstance(v, str):
        v = v.strip()
        return v or None
    return v


def money(v):
    if v is None or v == "":
        return None
    try:
        return round(float(v), 2)
    except (TypeError, ValueError):
        return None


def fy_of(date_str):
    if not date_str:
        return None
    try:
        d = dt.date.fromisoformat(date_str[:10])
    except ValueError:
        return None
    return d.year + 1 if d.month >= 10 else d.year


def idv_piid_from_key(key):
    # generated_internal_id = CONT_AWD_<piid>_<agency>_<parent idv piid>_<parent agency>
    if not key or not key.startswith("CONT_AWD_"):
        return None
    parts = key[len("CONT_AWD_"):].split("_")
    if len(parts) >= 4:
        p = parts[-2]
        return None if p == "-NONE-" else p
    return None


def norm_award(r):
    loc = r.get("Recipient Location") or {}
    pop = r.get("Primary Place of Performance") or {}
    naics = r.get("NAICS") or {}
    psc = r.get("PSC") or {}
    key = r.get("generated_internal_id")
    country = clean(loc.get("location_country_code"))
    return {
        "award_key": key,
        "award_id": clean(r.get("Award ID")),
        "idv_piid": idv_piid_from_key(key),
        "vehicle_type": clean(r.get("Contract Award Type")),
        "name": clean(r.get("Recipient Name")),
        "uei": clean(r.get("Recipient UEI")),
        "recipient_hash": clean(r.get("recipient_id")),
        "parent_uei": None,
        "parent_name": None,
        "cage": None,
        "street": clean(loc.get("address_line1")),
        "city": clean(loc.get("city_name")),
        "state": clean(loc.get("state_code")),
        "zip5": clean(loc.get("zip5")),
        "country": country,
        "pop_city": clean(pop.get("city_name")),
        "pop_state": clean(pop.get("state_code")),
        "pop_zip5": clean(pop.get("zip5")),
        "pop_country": clean(pop.get("location_country_code")),
        "agency": clean(r.get("Awarding Agency")),
        "sub_agency": clean(r.get("Awarding Sub Agency")),
        "office": None,
        "funding_agency": clean(r.get("Funding Agency")),
        "funding_sub_agency": clean(r.get("Funding Sub Agency")),
        "naics": clean(naics.get("code")),
        "naics_desc": clean(naics.get("description")),
        "psc": clean(psc.get("code")),
        "psc_desc": clean(psc.get("description")),
        "obligated": money(r.get("Award Amount")),
        "pop_start": clean(r.get("Start Date")),
        "pop_end": clean(r.get("End Date")),
        "start_fy": fy_of(r.get("Start Date")),
        "base_obligation_date": clean(r.get("Base Obligation Date")),
        "last_date_to_order": clean(r.get("Last Date to Order")),
        "last_modified": clean(r.get("Last Modified Date")),
        "description": clean(r.get("Description")),
    }


def recipient_key(uei, rhash, name):
    if uei:
        return uei
    if rhash:
        return "hash:" + rhash
    return "name:" + (name or "")


REDACTED_NAMES = {"MULTIPLE RECIPIENTS", "REDACTED DUE TO PII", "MISCELLANEOUS FOREIGN AWARDEES",
                  "PRIVATE INDIVIDUAL"}


def is_individual(business_types):
    for b in business_types or []:
        b = str(b).lower()
        if "sole_proprietor" in b or "sole proprietor" in b or b in ("individual", "individuals"):
            return True
    return False


# ---------------------------------------------------------------- main build

def sha_of_files(paths):
    h = hashlib.sha256()
    total = 0
    for p in sorted(paths):
        with gzip.open(p, "rb") as fh:
            while True:
                b = fh.read(1 << 20)
                if not b:
                    break
                h.update(b)
                total += len(b)
    return h.hexdigest(), total


def write_jsonl_gz(path, rows):
    tmp = path + ".part"
    n = 0
    with gzip.open(tmp, "wt", encoding="utf-8") as fh:
        for r in rows:
            fh.write(json.dumps(r, separators=(",", ":"), ensure_ascii=False) + "\n")
            n += 1
    os.replace(tmp, path)
    return n


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--raw-dir", default=DEFAULT_RAW)
    ap.add_argument("--stage-dir", default=DEFAULT_STAGE)
    ap.add_argument("--retrieved", default=dt.date.today().isoformat())
    ap.add_argument("--keep-raw", action="store_true")
    ap.add_argument("--enrich-top", type=int, default=1000, help="recipients enriched with parent UEI/name")
    ap.add_argument("--detail-top", type=int, default=WEB_EXPIRING_N, help="expiring awards enriched from /awards/{id}/")
    ap.add_argument("--only-naics", default=None, help=argparse.SUPPRESS)  # testing: comma list
    args = ap.parse_args()
    if args.only_naics:
        NAICS_KEEP[:] = [n for n in args.only_naics.split(",") if n]
    os.makedirs(args.raw_dir, exist_ok=True)
    os.makedirs(args.stage_dir, exist_ok=True)
    retrieved = args.retrieved
    window_end = retrieved

    lu = get("awards/last_updated/")
    m, d_, y = lu["last_updated"].split("/")
    source_as_of = "%s-%s-%s" % (y, m, d_)
    log("publisher last_updated %s; window %s..%s" % (source_as_of, WINDOW_START, window_end))

    # 1. awards
    plan = plan_slices(args.raw_dir, window_end)
    award_files = []
    for i, s in enumerate(plan["slices"]):
        award_files.append(fetch_slice(args.raw_dir, s, window_end))
        if i % 10 == 0:
            log("progress: %d/%d slices" % (i + 1, len(plan["slices"])))

    # 2. recipient totals per fiscal year
    fy_files = fetch_recipient_fy(args.raw_dir, window_end)
    fys = fiscal_years(window_end)
    fy_cols = {}
    for fy, s, e, partial in fys:
        fy_cols[fy] = "obligated_fy%d%s" % (fy, "_to_date" if partial else "")

    # 3. first pass over awards: de-duplicate, aggregate recipients
    seen = set()
    rows_source = 0
    dup = 0
    agg = {}
    for p in award_files:
        for r in iter_jsonl_gz(p):
            rows_source += 1
            k = r.get("generated_internal_id")
            if k in seen:
                dup += 1
                continue
            seen.add(k)
            a = norm_award(r)
            rk = recipient_key(a["uei"], a["recipient_hash"], a["name"])
            g = agg.get(rk)
            if g is None:
                g = agg[rk] = {"recipient_key": rk, "uei": a["uei"], "recipient_hashes": set(), "names": Counter(),
                               "loc": None, "loc_mod": "", "award_count": 0, "awards_obligated_to_date": 0.0,
                               "sub_agencies": Counter(), "agencies": Counter(), "naics": Counter()}
            if a["recipient_hash"]:
                g["recipient_hashes"].add(a["recipient_hash"])
            if a["name"]:
                g["names"][a["name"]] += 1
            mod = a["last_modified"] or ""
            if mod >= g["loc_mod"]:
                g["loc_mod"] = mod
                g["loc"] = (a["name"], a["street"], a["city"], a["state"], a["zip5"], a["country"])
            g["award_count"] += 1
            g["awards_obligated_to_date"] += a["obligated"] or 0.0
            ob = a["obligated"] or 0.0
            if a["sub_agency"]:
                g["sub_agencies"][a["sub_agency"]] += ob
            if a["agency"]:
                g["agencies"][a["agency"]] += 1
            if a["naics"]:
                g["naics"][a["naics"]] += ob
    log("awards: %d rows paged, %d duplicates across amount bands, %d unique" % (rows_source, dup, len(seen)))

    # FY totals from the category endpoint (keyed by recipient hash, carries uei)
    fy_rows_source = 0
    hash_to_key = {}
    for rk, g in agg.items():
        for h in g["recipient_hashes"]:
            hash_to_key[h] = rk
    fy_only = 0
    for ag_id, fy, p in fy_files:
        col = fy_cols[fy]
        for r in iter_jsonl_gz(p):
            fy_rows_source += 1
            h = clean(r.get("recipient_id"))
            uei = clean(r.get("uei"))
            rk = None
            if uei and uei in agg:
                rk = uei
            elif h and h in hash_to_key:
                rk = hash_to_key[h]
            else:
                rk = recipient_key(uei, h, clean(r.get("name")))
            g = agg.get(rk)
            if g is None:
                fy_only += 1
                g = agg[rk] = {"recipient_key": rk, "uei": uei, "recipient_hashes": set([h]) if h else set(),
                               "names": Counter([clean(r.get("name"))] if r.get("name") else []), "loc": None,
                               "loc_mod": "", "award_count": 0, "awards_obligated_to_date": 0.0,
                               "sub_agencies": Counter(), "agencies": Counter(), "naics": Counter()}
            g[col] = round(g.get(col, 0.0) + (money(r.get("amount")) or 0.0), 2)
            code = clean(r.get("code"))
            if code and code.isdigit() and len(code) == 9:
                g["duns"] = code
    log("recipient FY rows %d; %d recipients only in FY totals" % (fy_rows_source, fy_only))

    def fy_total(g):
        return sum(g.get(c, 0.0) for c in fy_cols.values())

    ranked = sorted(agg.values(), key=lambda g: (-fy_total(g), -g["awards_obligated_to_date"], g["recipient_key"]))

    # 4. parent enrichment for the largest recipients
    enrich_path = os.path.join(args.raw_dir, "recipient_detail.jsonl")
    enriched = {}
    if os.path.exists(enrich_path):
        with open(enrich_path) as fh:
            for line in fh:
                if line.strip():
                    o = json.loads(line)
                    enriched[o["_hash"]] = o
    with open(enrich_path, "a") as fh:
        done = 0
        for g in ranked[:args.enrich_top]:
            names = g["names"].most_common(1)
            if names and names[0][0] in REDACTED_NAMES:
                continue
            hashes = sorted(g["recipient_hashes"], key=lambda h: (not h.endswith("-C"), h))
            if not hashes:
                continue
            h = hashes[0]
            if h in enriched:
                continue
            try:
                o = get("recipient/%s/" % h)
            except RuntimeError as e:
                log("recipient %s: %s" % (h, e))
                o = {"_error": str(e)[:200]}
            keep = {"_hash": h, "name": o.get("name"), "uei": o.get("uei"), "duns": o.get("duns"),
                    "parent_name": o.get("parent_name"), "parent_uei": o.get("parent_uei"),
                    "parent_id": o.get("parent_id"), "business_types": o.get("business_types"),
                    "recipient_level": o.get("recipient_level"), "_error": o.get("_error")}
            enriched[h] = keep
            fh.write(json.dumps(keep) + "\n")
            done += 1
            if done % 100 == 0:
                log("enriched %d recipients" % done)

    recipients = []
    parent_by_key = {}
    for rank, g in enumerate(ranked, 1):
        e = None
        for h in g["recipient_hashes"]:
            if h in enriched and not enriched[h].get("_error"):
                e = enriched[h]
                break
        loc = g["loc"] or (None, None, None, None, None, None)
        name = loc[0] or (g["names"].most_common(1)[0][0] if g["names"] else None)
        row = {
            "recipient_key": g["recipient_key"],
            "uei": g["uei"],
            "name": name,
            "recipient_hashes": sorted(g["recipient_hashes"]),
            "duns": g.get("duns") or (e or {}).get("duns"),
            "cage": None,
            "parent_uei": (e or {}).get("parent_uei"),
            "parent_name": (e or {}).get("parent_name"),
            "business_types": (e or {}).get("business_types"),
            "parent_enriched": bool(e),
            "street": loc[1], "city": loc[2], "state": loc[3], "zip5": loc[4], "country": loc[5],
        }
        for fy, col in sorted(fy_cols.items()):
            row[col] = round(g.get(col, 0.0), 2) if col in g else None
        row["obligated_fy_total"] = round(fy_total(g), 2)
        row["award_count"] = g["award_count"]
        row["awards_obligated_to_date"] = round(g["awards_obligated_to_date"], 2)
        row["sub_agencies"] = [k for k, _ in g["sub_agencies"].most_common()]
        row["agencies"] = sorted(g["agencies"])
        row["top_naics"] = g["naics"].most_common(1)[0][0] if g["naics"] else None
        row["naics_list"] = [k for k, _ in g["naics"].most_common()]
        row["redacted_name"] = bool(name in REDACTED_NAMES) if name else True
        row["rank_by_fy_obligations"] = rank
        recipients.append(row)
        if e:
            parent_by_key[g["recipient_key"]] = (e.get("parent_uei"), e.get("parent_name"))

    # 5. second pass: write awards (with parent where enriched), collect expiring
    start = dt.date.fromisoformat(retrieved)
    em = start.month - 1 + EXPIRY_MONTHS
    exp_end = dt.date(start.year + em // 12, em % 12 + 1, min(start.day, 28))
    exp_end_s, start_s = exp_end.isoformat(), start.isoformat()
    expiring = []
    awards_path = os.path.join(args.stage_dir, "awards.jsonl.gz")
    seen2 = set()
    stats = Counter()

    def gen_awards():
        for p in award_files:
            for r in iter_jsonl_gz(p):
                k = r.get("generated_internal_id")
                if k in seen2:
                    continue
                seen2.add(k)
                a = norm_award(r)
                pk = parent_by_key.get(recipient_key(a["uei"], a["recipient_hash"], a["name"]))
                if pk:
                    a["parent_uei"], a["parent_name"] = pk
                for f in ("award_key", "award_id", "name", "uei", "naics", "obligated", "pop_end"):
                    if a[f] is None:
                        stats["null_" + f] += 1
                if a["pop_end"] and start_s <= a["pop_end"] <= exp_end_s and (a["obligated"] or 0) > 0:
                    expiring.append(a)
                yield a

    n_awards = write_jsonl_gz(awards_path, gen_awards())
    log("awards stage: %d rows; nulls %s" % (n_awards, dict(stats)))

    expiring.sort(key=lambda a: (-(a["obligated"] or 0), a["award_key"]))
    # 6. detail enrichment for the largest expiring awards
    det_path = os.path.join(args.raw_dir, "award_detail.jsonl")
    details = {}
    if os.path.exists(det_path):
        with open(det_path) as fh:
            for line in fh:
                if line.strip():
                    o = json.loads(line)
                    details[o["_key"]] = o
    with open(det_path, "a") as fh:
        for a in expiring[:args.detail_top]:
            if a["award_key"] in details:
                continue
            try:
                o = get("awards/%s/" % a["award_key"])
            except RuntimeError as e:
                log("award %s: %s" % (a["award_key"], e))
                o = {"_error": str(e)[:200]}
            ltc = o.get("latest_transaction_contract_data") or {}
            pop = o.get("period_of_performance") or {}
            rec = o.get("recipient") or {}
            keep = {"_key": a["award_key"], "_error": o.get("_error"),
                    "base_and_all_options": o.get("base_and_all_options"),
                    "base_exercised_options": o.get("base_exercised_options"),
                    "total_obligation": o.get("total_obligation"),
                    "potential_end_date": (pop.get("potential_end_date") or "")[:10] or None,
                    "end_date": pop.get("end_date"),
                    "office": (o.get("awarding_agency") or {}).get("office_agency_name"),
                    "funding_office": (o.get("funding_agency") or {}).get("office_agency_name"),
                    "extent_competed": ltc.get("extent_competed_description"),
                    "set_aside": ltc.get("type_set_aside_description"),
                    "number_of_offers_received": ltc.get("number_of_offers_received"),
                    "solicitation_identifier": ltc.get("solicitation_identifier"),
                    "solicitation_procedures": ltc.get("solicitation_procedures_description"),
                    "contract_pricing": ltc.get("type_of_contract_pricing_description"),
                    "multi_year_contract": ltc.get("multi_year_contract_description"),
                    "dod_acquisition_program": ltc.get("dod_acquisition_program_description"),
                    "parent_uei": rec.get("parent_recipient_uei"),
                    "parent_name": rec.get("parent_recipient_name"),
                    "business_categories": rec.get("business_categories")}
            details[a["award_key"]] = keep
            fh.write(json.dumps(keep) + "\n")

    DETAIL_FIELDS = ["base_and_all_options", "potential_end_date", "office", "funding_office", "extent_competed",
                     "set_aside", "number_of_offers_received", "solicitation_identifier", "solicitation_procedures",
                     "contract_pricing", "multi_year_contract", "dod_acquisition_program", "business_categories"]

    def exp_rows():
        for i, a in enumerate(expiring, 1):
            r = dict(a)
            dd = details.get(a["award_key"])
            ok = bool(dd) and not dd.get("_error")
            for f in DETAIL_FIELDS:
                r[f] = dd.get(f) if ok else None
            if ok:
                r["office"] = dd.get("office")
                if dd.get("base_and_all_options") is not None:
                    r["base_and_all_options"] = money(dd.get("base_and_all_options"))
                if not r["parent_uei"] and dd.get("parent_uei"):
                    r["parent_uei"], r["parent_name"] = dd.get("parent_uei"), dd.get("parent_name")
                if dd.get("number_of_offers_received") not in (None, ""):
                    try:
                        r["number_of_offers_received"] = int(dd["number_of_offers_received"])
                    except ValueError:
                        pass
            r["detail_enriched"] = ok
            r["rank_by_obligated"] = i
            yield r

    exp_list = list(exp_rows())
    n_exp = write_jsonl_gz(os.path.join(args.stage_dir, "expiring_awards.jsonl.gz"), exp_list)
    n_rec = write_jsonl_gz(os.path.join(args.stage_dir, "recipients.jsonl.gz"), recipients)
    log("expiring %d, recipients %d" % (n_exp, n_rec))

    # 7. web file
    web_cols = ["award_id", "idv_piid", "name", "uei", "parent_name", "parent_uei", "city", "state", "agency", "sub_agency",
                "office", "naics", "psc", "psc_desc", "vehicle_type", "obligated", "base_and_all_options", "pop_start",
                "pop_end", "potential_end_date", "extent_competed", "set_aside", "number_of_offers_received",
                "dod_acquisition_program", "description"]
    web_rows = []
    skipped_ind = 0
    for r in exp_list:
        if len(web_rows) >= WEB_EXPIRING_N:
            break
        if r["name"] in REDACTED_NAMES or is_individual(r.get("business_categories")):
            skipped_ind += 1
            continue
        row = []
        for c in web_cols:
            v = r.get(c)
            if c == "description" and v and len(v) > 160:
                v = v[:157].rstrip() + "..."
            row.append(v)
        web_rows.append(row)
    rec_cols = ["uei", "name", "parent_name", "parent_uei", "city", "state"] + [fy_cols[k] for k in sorted(fy_cols)] + \
               ["obligated_fy_total", "award_count", "top_naics", "sub_agencies"]
    rec_rows = []
    for r in recipients:
        if len(rec_rows) >= WEB_RECIPIENTS_N:
            break
        if r["redacted_name"] or is_individual(r.get("business_types")):
            continue
        row = []
        for c in rec_cols:
            v = r.get(c)
            if c == "sub_agencies":
                v = "; ".join((v or [])[:3]) or None
            row.append(v)
        rec_rows.append(row)
    fy_text = ", ".join("FY%d %s to %s" % (fy, s, e) for fy, s, e, _ in fys)
    web = {
        "dataset": DATASET,
        "title": "Federal contract awards: DoD, DHS and NASA, aerospace and defense NAICS (USAspending.gov)",
        "source_url": "https://api.usaspending.gov/api/v2/search/spending_by_award/",
        "retrieved": retrieved,
        "source_as_of": source_as_of,
        "note": ("Prime contract awards (types A-D: BPA calls, purchase orders, delivery orders, definitive contracts; IDV "
                 "master vehicles excluded) awarded by DoD, DHS or NASA under NAICS %s, with contract activity from "
                 "%s to %s. Rows: the %d awards with the largest obligations to date whose current period-of-performance "
                 "end (pop_end, exercised options only) falls between %s and %s (18 months), out of %d such awards; "
                 "these are recompete signals. obligated = dollars obligated to date, NOT the ceiling; "
                 "base_and_all_options (ceiling), potential_end_date, office, competition and set-aside come from each "
                 "award's detail record. A delivery order's idv_piid is its parent vehicle. parent_* comes from "
                 "USAspending's recipient profile. CAGE, solicitation due dates and SAM notices are not published by "
                 "USAspending (they need a SAM.gov API key). DoD publishes contract actions with a 90-day delay, so the "
                 "latest quarter is incomplete for DoD. recipients_rows: the %d recipients with the largest obligations "
                 "in these filters summed over %s (transaction action dates), with fiscal-year columns.")
                % (", ".join(NAICS_KEEP), WINDOW_START, window_end, len(web_rows), start_s, exp_end_s, n_exp,
                   len(rec_rows), fy_text),
        "cols": web_cols,
        "rows": web_rows,
        "recipients_cols": rec_cols,
        "recipients_rows": rec_rows,
    }
    os.makedirs(os.path.dirname(WEB_PATH), exist_ok=True)
    with open(WEB_PATH, "w") as fh:
        json.dump(web, fh, separators=(",", ":"), ensure_ascii=False)
    log("web file %d bytes" % os.path.getsize(WEB_PATH))

    # 8. provenance
    award_sha, award_bytes = sha_of_files(award_files)
    fy_sha, fy_bytes = sha_of_files([p for _, _, p in fy_files])
    agency_counts = Counter()
    slice_counts = Counter()
    for s in plan["slices"]:
        slice_counts[s["agency"]] += 1
    n_enriched = sum(1 for r in recipients if r["parent_enriched"])
    n_parent = sum(1 for r in recipients if r["parent_uei"])
    n_detail = sum(1 for r in exp_list if r["detail_enriched"])

    award_fields = {
        "award_key": "USAspending generated_internal_id (CONT_AWD_<piid>_<agency>_<parent piid>_<parent agency>); primary key",
        "award_id": "PIID, contract or order number (Award ID); not unique on its own",
        "idv_piid": "parent IDV PIID for delivery orders/BPA calls, parsed from generated_internal_id; null if none",
        "vehicle_type": "Contract Award Type: DEFINITIVE CONTRACT, DELIVERY ORDER, PURCHASE ORDER, BPA CALL",
        "name": "recipient name as published (Recipient Name)",
        "uei": "recipient SAM Unique Entity ID (Recipient UEI)",
        "recipient_hash": "USAspending recipient id (hash; -C child, -P parent, -R recipient)",
        "parent_uei": "parent UEI from GET /recipient/{hash}/ (only for the largest recipients) or the award detail record; else null",
        "parent_name": "parent name, same source as parent_uei",
        "cage": "always null: USAspending does not publish CAGE codes",
        "street": "recipient address line 1 (Recipient Location.address_line1)",
        "city": "recipient city", "state": "recipient state (2-letter)", "zip5": "recipient ZIP5",
        "country": "recipient country code (ISO alpha-3 as published, e.g. USA)",
        "pop_city": "place of performance city", "pop_state": "place of performance state",
        "pop_zip5": "place of performance ZIP5", "pop_country": "place of performance country code",
        "agency": "awarding toptier agency", "sub_agency": "awarding sub-tier agency (e.g. Department of the Navy, Missile Defense Agency)",
        "office": "awarding office; null in awards (search API does not return it), filled in expiring_awards for detail-enriched rows",
        "funding_agency": "funding toptier agency", "funding_sub_agency": "funding sub-tier agency",
        "naics": "NAICS code (6-digit)", "naics_desc": "NAICS description",
        "psc": "product/service code", "psc_desc": "PSC description",
        "obligated": "Award Amount: total dollars obligated to date on the award (USD), not the ceiling; can be 0 or negative after de-obligations",
        "pop_start": "period of performance start (Start Date)",
        "pop_end": "current period of performance end, exercised options only (End Date)",
        "start_fy": "federal fiscal year of pop_start (Oct-Sep), derived",
        "base_obligation_date": "date of the base award obligation",
        "last_date_to_order": "last date to order (mostly null for these award types)",
        "last_modified": "USAspending last modified timestamp",
        "description": "award description as published",
    }
    rec_fields = {
        "recipient_key": "UEI, else 'hash:'+USAspending recipient hash, else 'name:'+name",
        "uei": "SAM UEI", "name": "recipient name (from the most recently modified award)",
        "recipient_hashes": "USAspending recipient ids seen for this UEI",
        "duns": "legacy DUNS as published by USAspending (may be null)",
        "cage": "always null (not published by USAspending)",
        "parent_uei": "parent UEI from GET /recipient/{hash}/; enriched only for the top %d recipients by FY obligations" % args.enrich_top,
        "parent_name": "parent name, same source", "business_types": "USAspending business type codes (enriched rows only)",
        "parent_enriched": "true if the recipient profile was fetched",
        "street": "address line 1 from the most recently modified award", "city": "city", "state": "state",
        "zip5": "ZIP5", "country": "country code",
        "obligated_fy_total": "sum of the fiscal-year columns",
        "award_count": "number of awards in the awards table for this recipient",
        "awards_obligated_to_date": "sum of obligated (to date) over those awards",
        "sub_agencies": "awarding sub-agencies, largest obligations first", "agencies": "awarding toptier agencies",
        "top_naics": "NAICS with the largest obligations to date", "naics_list": "all NAICS, largest first",
        "redacted_name": "true when the published name is a placeholder (e.g. MULTIPLE RECIPIENTS)",
        "rank_by_fy_obligations": "rank by obligated_fy_total, then awards_obligated_to_date",
    }
    for fy, s, e, partial in fys:
        rec_fields[fy_cols[fy]] = ("obligations (USD) on transactions dated %s to %s, same agency/NAICS/award-type filters, "
                                   "from POST /search/spending_by_category/recipient/; null when the endpoint lists no obligations for the "
                                   "recipient in that year%s" % (s, e, "; partial year" if partial else ""))
    exp_fields = dict(award_fields)
    exp_fields.update({
        "base_and_all_options": "ceiling: base plus all options value (USD) from GET /awards/{id}/; detail-enriched rows only",
        "potential_end_date": "potential end date if all options are exercised (detail)",
        "office": "awarding office (detail)", "funding_office": "funding office (detail)",
        "extent_competed": "extent competed (detail, latest transaction)",
        "set_aside": "type of set-aside (detail)", "number_of_offers_received": "offers received (detail)",
        "solicitation_identifier": "solicitation id if published (detail; often null)",
        "solicitation_procedures": "solicitation procedures (detail)", "contract_pricing": "type of contract pricing (detail)",
        "multi_year_contract": "multi-year contract flag (detail)", "dod_acquisition_program": "DoD acquisition program description (detail)",
        "business_categories": "recipient business categories (detail)",
        "detail_enriched": "true for the top %d rows fetched from GET /awards/{id}/" % args.detail_top,
        "rank_by_obligated": "rank by obligated, descending",
    })
    prov = {
        "dataset": DATASET,
        "title": "USAspending.gov prime contract awards: DoD, DHS and NASA in aerospace and defense NAICS, FY2024 to date",
        "publisher": "U.S. Department of the Treasury, Bureau of the Fiscal Service (USAspending.gov); contract data from FPDS-NG",
        "sources": [
            {"url": API + "search/spending_by_award/", "file": "POST spending_by_award pages (%d slices)" % len(plan["slices"]),
             "retrieved": retrieved, "bytes": award_bytes, "sha256": award_sha, "source_as_of": source_as_of,
             "hash_note": "sha256 and bytes cover the stored result rows (JSON lines) of all slices, in slice-id order"},
            {"url": API + "search/spending_by_category/recipient/", "file": "POST spending_by_category/recipient pages by agency x fiscal year",
             "retrieved": retrieved, "bytes": fy_bytes, "sha256": fy_sha, "source_as_of": source_as_of},
            {"url": API + "recipient/{recipient_hash}/", "file": "GET recipient profiles (top %d recipients)" % args.enrich_top,
             "retrieved": retrieved, "bytes": None, "sha256": None, "source_as_of": source_as_of},
            {"url": API + "awards/{generated_internal_id}/", "file": "GET award detail (top %d expiring awards)" % args.detail_top,
             "retrieved": retrieved, "bytes": None, "sha256": None, "source_as_of": source_as_of},
            {"url": API + "search/spending_by_award_count/", "file": "POST counts used to size slices and check row totals",
             "retrieved": retrieved, "bytes": None, "sha256": None, "source_as_of": source_as_of},
            {"url": API + "awards/last_updated/", "file": "GET last_updated", "retrieved": retrieved, "bytes": None,
             "sha256": None, "source_as_of": source_as_of},
        ],
        "licence": ("CC0-1.0 per the usaspending-api repository (https://github.com/fedspendingtransparency/usaspending-api); "
                    "federal spending data published under the DATA Act, no key, no stated attribution requirement "
                    "(https://www.usaspending.gov/about)."),
        "refresh": ("USAspending updates daily (awards/last_updated returned %s on %s). DoD contract actions are published "
                    "with a 90-day delay. Rebuild monthly." % (source_as_of, retrieved)),
        "filters": ("Awarding toptier agency DoD, DHS or NASA; award types A, B, C, D (BPA call, purchase order, delivery order, "
                    "definitive contract; IDV master vehicles excluded); NAICS %s (334220 added because the Trident tool page "
                    "filters on it); time_period %s to %s using USAspending's default award-search rule (latest action date "
                    "on or after the start and base signed date on or before the end), i.e. awards with activity in FY2024 "
                    "through FY%d to date. Paged per agency x NAICS, with slices over %d rows split into award-amount bands; "
                    "rows de-duplicated on generated_internal_id. expiring_awards: pop_end between %s and %s and obligated > 0, "
                    "sorted by obligated descending. Recipient FY columns: %s. Web file leaves out placeholder names "
                    "(e.g. MULTIPLE RECIPIENTS) and any recipient whose business types mark a sole proprietor or individual."
                    % (", ".join(NAICS_KEEP), WINDOW_START, window_end, fys[-1][0], SLICE_MAX, start_s, exp_end_s, fy_text)),
        "tables": {
            "awards": {"rows_source": rows_source, "rows_kept": n_awards,
                       "rows_source_note": ("rows paged from the API including %d boundary duplicates between amount bands; "
                                            "the count endpoint reported %s awards in total (%s)"
                                            % (dup, sum(plan["agency_totals"].values()),
                                               ", ".join("%s %d" % (k, v) for k, v in plan["agency_totals"].items()))),
                       "fields": award_fields},
            "recipients": {"rows_source": fy_rows_source, "rows_kept": n_rec,
                           "rows_source_note": "recipient x agency x fiscal-year rows from spending_by_category/recipient; kept = distinct recipients across those and the awards table",
                           "fields": rec_fields},
            "expiring_awards": {"rows_source": n_awards, "rows_kept": n_exp, "fields": exp_fields},
        },
        "keys": ["uei", "parent_uei", "name", "street", "city", "state", "zip5", "naics", "award_id (PIID)",
                 "award_key (generated_internal_id)", "duns (legacy, recipients only)"],
        "gaps": [
            "cage is null everywhere: no USAspending endpoint publishes CAGE codes. They are in SAM.gov Entity Management data, which needs an API key.",
            "SAM.gov Entity Management API and its public entity extract (https://open.gsa.gov/api/entity-api/) need a SAM.gov api_key; not fetched. Syed would need a free SAM.gov account (login.gov), then Account Details > request a Public API Key (personal, non-federal: 10 requests/day without a role, 1,000/day with a role). The bulk entity extract also needs extract access: request a System Account with Read Public and extract permission, or confirm the personal key has it. This would add CAGE, entity addresses, business types and public parent/hierarchy fields.",
            "SAM.gov Get Opportunities Public API (https://open.gsa.gov/api/get-opportunities-public-api/) needs the same api_key on every call (postedFrom/postedTo at most one year apart, up to 1,000 rows per call); not fetched. Trident's solicitation_number, due_date and sam_notice_id/url stay null until a key exists.",
            "parent_uei/parent_name: the award search returns them null, so they come from GET /recipient/{hash}/ for the top %d recipients by FY obligations (%d enriched, %d with a parent UEI) and from the award detail record for the top %d expiring awards; null elsewhere." % (args.enrich_top, n_enriched, n_parent, args.detail_top),
            "Awarding office, ceiling (base_and_all_options), potential end date, extent competed, set-aside and offers received are only in the per-award detail endpoint, fetched for the top %d expiring awards (%d succeeded)." % (args.detail_top, n_detail),
            "DoD publishes contract actions about 90 days after the action date, so FY%d to date (and the last quarter of FY2026) is incomplete for DoD." % fys[-1][0],
            "obligated is obligations to date on each award; it is not annual spend and not the ceiling. Fiscal-year obligations are in the recipients table only.",
            "pop_end is the current end with exercised options only; an award can run longer if options are exercised (see potential_end_date where fetched).",
            "The async bulk download (POST /api/v2/download/awards/) stayed queued in research testing and files.usaspending.gov/award_data_archive is not listable (403), so the paged search API was used.",
            "Only awarding agencies DoD, DHS and NASA and the listed NAICS codes are covered; IDV master vehicles (IDV_A to IDV_E) are excluded.",
        ],
        "script": "data/public/fetch/%s.py" % DATASET,
        "slices": {"count": len(plan["slices"]), "by_agency": dict(slice_counts)},
        "web_file": {"rows": len(web_rows), "recipients_rows": len(rec_rows), "skipped_placeholder_or_individual": skipped_ind},
    }
    with open(PROV_PATH, "w") as fh:
        json.dump(prov, fh, indent=1, ensure_ascii=False)
        fh.write("\n")
    log("provenance written")

    if not args.keep_raw:
        for sub in ("awards", "recipient_fy"):
            shutil.rmtree(os.path.join(args.raw_dir, sub), ignore_errors=True)
        for f in ("plan.json", "recipient_detail.jsonl", "award_detail.jsonl"):
            try:
                os.remove(os.path.join(args.raw_dir, f))
            except FileNotFoundError:
                pass
        log("raw files deleted (sample/ kept)")
    log("done")


if __name__ == "__main__":
    main()
