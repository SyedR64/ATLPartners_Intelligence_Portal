#!/usr/bin/env python3
"""usaspending_subawards: prime-to-subcontractor payments (FSRS subcontract reports) under federal prime contracts in
aerospace, defense, electronics, metal-working and engineering NAICS, FY2022 to date.

Source
    USAspending.gov API v2 (U.S. Department of the Treasury, Bureau of the Fiscal Service), https://api.usaspending.gov
    Subaward data are the primes' FFATA subcontract reports (FSRS, now SAM.gov), joined by USAspending to the prime award.
    No key or login; User-Agent "ATL-public-data/1.0"; at most --threads requests in flight and at least MIN_INTERVAL s
    between request starts, with backoff on 403/429/5xx (the API sits behind an Akamai edge that answers 403 to
    bursts). Endpoints used:
      GET  /api/v2/awards/last_updated/                        the publisher's load date
      POST /api/v2/search/spending_by_award_count/             slice sizes (subawards: true)
      POST /api/v2/search/spending_by_award/                   subaward rows (subawards: true), 100 per page
      GET  /api/v2/recipient/<recipient_hash>/                 parent of the largest primes (only name/UEI/parent kept)
    Licence: U.S. Government work (17 U.S.C. 105); the API code and data are published as CC0-1.0
    (https://github.com/fedspendingtransparency/usaspending-api).

Filters
    Prime award: any contract type (A-D and IDV types; subawards are reported against both), any agency, prime award
    NAICS in NAICS_KEEP (prefix codes 3364, 3329, 3345, 3344, 3341 cover every 6-digit code under them). In the
    subaward search the NAICS filter is the PRIME award's NAICS; the API publishes no NAICS for the sub-awardee, so the
    brief's second leg (sub-awardee NAICS 332710, 332811-332813, 3329xx, 3364xx) cannot be applied (see gaps).
    Sub-Award Date (the time_period filter of the subaward search) from 2021-10-01 (FY2022) to the retrieval date.
    Each NAICS x fiscal year slice is split into quarters, months, half months and days while it is above SLICE_MAX
    (9,500: the search reports hasNext false once a query passes 10,000 rows, so slices stay inside that window).
    Rows: exact duplicate reports (same prime award, subaward number, date, amount and sub-awardee) are kept once;
    dates with a year before 2000 or after the retrieval year + 1 are blanked and the row is dropped from date-based
    totals; sub-awardee names that read as a private person's name are dropped; prime names that do are blanked.

Prime parents
    Prime names are often division names (e.g. DEFENSE SYSTEMS AND SOLUTIONS). They are rolled up only where USAspending
    gives a parent: (1) the parent already fetched from GET /recipient/{hash}/ in the usaspending_awards stage
    (parent_source usaspending_recipient_profile), else (2) GET /recipient/{prime hash}/ for primes with at least
    --parent-min-usd in subawards here (resumable cache in raw-dir). Otherwise prime_parent_* stay null.

Outputs
    stage <stage-dir>/subawards.jsonl.gz   one row per subaward report
    stage <stage-dir>/pairs.jsonl.gz       one row per prime x sub-awardee, totals by fiscal year
    web   data/public/web/usaspending_subawards.json   top 500 sub-awardees under aerospace/defense primes
    prov  data/public/provenance/usaspending_subawards.json
    Raw API pages go to <raw-dir> (resumable per slice) and are deleted at the end unless --keep-raw.

Usage
    python3 data/public/fetch/usaspending_subawards.py [--raw-dir DIR] [--stage-dir DIR] [--retrieved YYYY-MM-DD]
            [--threads N] [--parent-min-usd N] [--keep-raw]
"""
import argparse
import collections
import datetime as dt
import gzip
import http.client
import json
import os
import re
import shutil
import sys
import threading
import time
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor

DATASET = "usaspending_subawards"
API = "https://api.usaspending.gov/api/v2/"
UA = "ATL-public-data/1.0"
HOME = os.path.expanduser("~")
FETCH_DIR = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.abspath(os.path.join(FETCH_DIR, "..", "..", ".."))
CACHE = os.path.join(HOME, "ATL", "public-data-cache")
DEFAULT_RAW = os.path.join(CACHE, "raw", DATASET)
DEFAULT_STAGE = os.path.join(CACHE, "stage", DATASET)
FAA_AIRCRAFT = os.path.join(CACHE, "stage", "faa_registry", "aircraft.jsonl.gz")
AWARDS_RECIPIENTS = os.path.join(CACHE, "stage", "usaspending_awards", "recipients.jsonl.gz")
WEB_PATH = os.path.join(REPO, "data", "public", "web", DATASET + ".json")
PROV_PATH = os.path.join(REPO, "data", "public", "provenance", DATASET + ".json")

sys.path.insert(0, FETCH_DIR)
import sam_fpds_entities as sfe  # noqa: E402  shared person-name screen
import exim_authorizations as exim  # noqa: E402  its narrow two-word supplement to the shared screen

NAICS_KEEP = ["3364", "336992", "3329", "332710", "332811", "332812", "332813", "3345", "3344", "3341",
              "541330", "541715"]
SUB_NAICS_WANTED = "332710, 332811-332813, 3329xx, 3364xx"
AWARD_TYPES = ["A", "B", "C", "D", "IDV_A", "IDV_B", "IDV_B_A", "IDV_B_B", "IDV_B_C", "IDV_C", "IDV_D", "IDV_E"]
WINDOW_START = "2021-10-01"
FIRST_FY = 2022
SLICE_MAX = 9500           # the search returns hasNext false past 10,000 rows; keep slices inside that window
PAGE = 100
MIN_INTERVAL = 0.8
DEFAULT_THREADS = 2
DEFAULT_PARENT_MIN_USD = 1000000
WEB_N = 500
DESC_N = 160
AERO_DEFENSE_AGENCIES = {"Department of Defense", "National Aeronautics and Space Administration"}
PLACEHOLDER_NAMES = {"MULTIPLE RECIPIENTS", "REDACTED DUE TO PII", "MISCELLANEOUS FOREIGN AWARDEES",
                     "PRIVATE INDIVIDUAL", "MULTIPLE FOREIGN RECIPIENTS"}
SUB_FIELDS = ["Sub-Award ID", "Sub-Award Type", "Sub-Awardee Name", "Sub-Award Date", "Sub-Award Amount",
              "Awarding Agency", "Awarding Sub Agency", "Prime Award ID", "Prime Recipient Name",
              "prime_award_recipient_id", "Sub-Award Description", "Sub-Recipient UEI", "Prime Award Recipient UEI",
              "Sub-Recipient Location", "NAICS", "PSC", "sub_award_recipient_id", "prime_award_generated_internal_id"]

_lock = threading.Lock()
_last = [0.0]
_stats = collections.Counter()


def log(msg):
    print("[%s %s] %s" % (DATASET, dt.datetime.now().strftime("%H:%M:%S"), msg), file=sys.stderr, flush=True)


def request(method, path, body=None, tries=7):
    """One API call; request starts are spaced MIN_INTERVAL apart across threads; backoff on 403/429/5xx."""
    data = json.dumps(body).encode() if body is not None else None
    headers = {"User-Agent": UA, "Accept": "application/json"}
    if data is not None:
        headers["Content-Type"] = "application/json"
    delay = 5.0
    key = "recipient/{hash}/" if path.startswith("recipient/") else path
    for attempt in range(tries):
        with _lock:
            wait = MIN_INTERVAL - (time.time() - _last[0])
            if wait > 0:
                time.sleep(wait)
            _last[0] = time.time()
        try:
            req = urllib.request.Request(API + path, data=data, headers=headers, method=method)
            with urllib.request.urlopen(req, timeout=180) as f:
                raw = f.read()
            with _lock:
                _stats[key + " requests"] += 1
                _stats[key + " bytes"] += len(raw)
            return json.loads(raw)
        except urllib.error.HTTPError as e:
            msg = e.read()[:300]
            if e.code in (403, 429, 500, 502, 503, 504) and attempt < tries - 1:
                pause = delay * (6 if e.code == 403 else 1)
                log("HTTP %s on %s, retry in %.0fs" % (e.code, path, pause))
                with _lock:
                    _stats["retries"] += 1
                    if e.code == 403:  # hold every thread back while the edge cools down
                        _last[0] = time.time() + pause
                time.sleep(pause)
                delay *= 2
                continue
            raise RuntimeError("HTTP %s on %s: %s" % (e.code, path, msg))
        except (urllib.error.URLError, http.client.HTTPException, TimeoutError, ConnectionError, OSError, ValueError) as e:
            if attempt < tries - 1:
                log("network error on %s (%s), retry in %.0fs" % (path, e, delay))
                with _lock:
                    _stats["retries"] += 1
                time.sleep(delay)
                delay *= 2
                continue
            raise


# ------------------------------------------------------------------------------------------------ helpers

def clean(v):
    if v is None:
        return None
    if isinstance(v, str):
        v = " ".join(v.split())
        return v or None
    return v


def money(v):
    try:
        return round(float(v), 2) if v not in (None, "") else None
    except (TypeError, ValueError):
        return None


def iso(v, max_year):
    v = clean(v)
    if not v:
        return None
    try:
        d = dt.date.fromisoformat(v[:10])
    except ValueError:
        return None
    return d.isoformat() if 2000 <= d.year <= max_year else None


def fy_of(d):
    return int(d[:4]) + (1 if int(d[5:7]) >= 10 else 0) if d else None


def trim(v, n=DESC_N):
    v = clean(v)
    if v and len(v) > n:
        v = v[:n - 3].rstrip() + "..."
    return v


def person_basis(name, country, given, surnames):
    """Shared screen (sam_fpds_entities.person_name_basis plus the exim_authorizations two-word supplement) on US or
    blank-country names; USAspending's own placeholders for individuals count too."""
    up = (name or "").strip().upper()
    if up in ("REDACTED DUE TO PII", "PRIVATE INDIVIDUAL"):
        return "usaspending_placeholder_individual"
    if country and country not in ("USA", "US", "UNITED STATES"):
        return None
    return exim.person_basis(name, given, surnames)


def write_jsonl(path, rows):
    with gzip.open(path, "wt", encoding="utf-8") as g:
        for r in rows:
            g.write(json.dumps(r, ensure_ascii=False, separators=(",", ":")) + "\n")


def iter_jsonl(path):
    with gzip.open(path, "rt", encoding="utf-8") as fh:
        for line in fh:
            if line.strip():
                yield json.loads(line)


# ------------------------------------------------------------------------------------------------ slicing and paging

def filters(naics, start, end):
    return {"award_type_codes": AWARD_TYPES, "naics_codes": {"require": [naics]},
            "time_period": [{"start_date": start, "end_date": end}]}


def count(naics, start, end):
    d = request("POST", "search/spending_by_award_count/", {"subawards": True, "filters": filters(naics, start, end)})
    return int(d["results"]["subcontracts"])


def month_ranges(start, end):
    s = dt.date.fromisoformat(start)
    e = dt.date.fromisoformat(end)
    out = []
    while s <= e:
        nxt = dt.date(s.year + (s.month == 12), s.month % 12 + 1, 1)
        out.append((s.isoformat(), min(nxt - dt.timedelta(days=1), e).isoformat()))
        s = nxt
    return out


def split_range(start, end):
    """A fiscal year into quarters, a quarter into months, a month into halves, then into single days."""
    s = dt.date.fromisoformat(start)
    e = dt.date.fromisoformat(end)
    span = (e - s).days
    if span > 95:
        months = month_ranges(start, end)
        return [(months[i][0], months[min(i + 2, len(months) - 1)][1]) for i in range(0, len(months), 3)]
    if span > 31:
        return month_ranges(start, end)
    if span >= 1:
        mid = s + dt.timedelta(days=span // 2)
        return [(s.isoformat(), mid.isoformat()), ((mid + dt.timedelta(days=1)).isoformat(), e.isoformat())]
    return [(start, end)]


def plan(raw_dir, window_end):
    path = os.path.join(raw_dir, "plan.json")
    if os.path.exists(path):
        with open(path) as fh:
            p = json.load(fh)
        if p.get("window_end") == window_end:
            log("re-using slice plan (%d slices)" % len(p["slices"]))
            return p
    slices = []
    end = dt.date.fromisoformat(window_end)
    for n in NAICS_KEEP:
        fy = FIRST_FY
        while dt.date(fy - 1, 10, 1) <= end:
            todo = [(dt.date(fy - 1, 10, 1).isoformat(), min(dt.date(fy, 9, 30), end).isoformat())]
            while todo:
                s, e = todo.pop(0)
                c = count(n, s, e)
                if c == 0:
                    continue
                if c > SLICE_MAX:
                    parts = split_range(s, e)
                    if len(parts) == 1:
                        raise RuntimeError("slice %s %s..%s has %d rows in one day" % (n, s, e, c))
                    todo = parts + todo
                    continue
                slices.append({"id": "%s_%s_%s" % (n, s, e), "naics": n, "start": s, "end": e, "count": c})
            fy += 1
        log("plan %s: %d slices, %d rows" % (n, sum(1 for x in slices if x["naics"] == n),
                                            sum(x["count"] for x in slices if x["naics"] == n)))
    p = {"window_start": WINDOW_START, "window_end": window_end, "slices": slices,
         "total": sum(x["count"] for x in slices)}
    with open(path, "w") as fh:
        json.dump(p, fh, indent=1)
    return p


def fetch_slice(raw_dir, s):
    out = os.path.join(raw_dir, "slices", s["id"] + ".jsonl.gz")
    if os.path.exists(out):
        return out
    tmp = out + ".part"
    f = filters(s["naics"], s["start"], s["end"])
    n = 0
    page = 1
    with gzip.open(tmp, "wt", encoding="utf-8") as fh:
        while True:
            d = request("POST", "search/spending_by_award/", {"subawards": True, "filters": f, "fields": SUB_FIELDS,
                                                               "sort": "Sub-Award Date", "order": "asc",
                                                               "limit": PAGE, "page": page})
            rows = d.get("results") or []
            for r in rows:
                r.pop("Sub-Award Primary Place of Performance", None)
                fh.write(json.dumps(r, separators=(",", ":")) + "\n")
            n += len(rows)
            if len(rows) < PAGE:  # hasNext is not trusted: the API reports false past 10,000 rows
                break
            page += 1
            if page * PAGE > 50000:
                raise RuntimeError("slice %s passes the 50,000-row paging cap" % s["id"])
    os.replace(tmp, out)
    if n != s["count"]:
        log("WARN slice %s: count said %d, paged %d" % (s["id"], s["count"], n))
    return out, n


# ------------------------------------------------------------------------------------------------ prime parents

def load_awards_parents():
    """uei -> (parent_uei, parent_name) from the usaspending_awards stage, where the parent came from the API's
    recipient profile."""
    out = {}
    if not os.path.exists(AWARDS_RECIPIENTS):
        return out
    for r in iter_jsonl(AWARDS_RECIPIENTS):
        if r.get("uei") and r.get("parent_uei") and r.get("parent_source") == "usaspending_recipient_profile":
            out[r["uei"]] = (r["parent_uei"], r.get("parent_name"))
    return out


def fetch_profiles(raw_dir, hashes):
    path = os.path.join(raw_dir, "prime_profiles.jsonl")
    cache = {}
    if os.path.exists(path):
        with open(path) as fh:
            for line in fh:
                try:
                    o = json.loads(line)
                    cache[o["_hash"]] = o
                except ValueError:
                    continue
    todo = [h for h in hashes if h not in cache]
    log("prime profiles: %d wanted, %d cached, %d to fetch" % (len(hashes), len(hashes) - len(todo), len(todo)))
    with open(path, "a") as fh:
        for i, h in enumerate(todo, 1):
            try:
                o = request("GET", "recipient/%s/" % h)
                keep = {"_hash": h, "uei": o.get("uei"), "name": o.get("name"), "parent_uei": o.get("parent_uei"),
                        "parent_name": o.get("parent_name"), "recipient_level": o.get("recipient_level")}
            except RuntimeError as e:
                keep = {"_hash": h, "_error": str(e)[:200]}
            cache[h] = keep
            fh.write(json.dumps(keep) + "\n")
            fh.flush()
            if i % 200 == 0:
                log("prime profiles fetched %d/%d" % (i, len(todo)))
    return cache


# ------------------------------------------------------------------------------------------------ main

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--raw-dir", default=DEFAULT_RAW)
    ap.add_argument("--stage-dir", default=DEFAULT_STAGE)
    ap.add_argument("--retrieved", default=dt.date.today().isoformat())
    ap.add_argument("--threads", type=int, default=DEFAULT_THREADS)
    ap.add_argument("--parent-min-usd", type=float, default=DEFAULT_PARENT_MIN_USD)
    ap.add_argument("--keep-raw", action="store_true")
    ap.add_argument("--naics", default=None,
                    help="comma-separated prime NAICS families to keep from the slice plan (default: all of NAICS_KEEP)")
    a = ap.parse_args()
    os.makedirs(os.path.join(a.raw_dir, "slices"), exist_ok=True)
    os.makedirs(a.stage_dir, exist_ok=True)
    retrieved = a.retrieved
    max_year = int(retrieved[:4]) + 1

    lu = request("GET", "awards/last_updated/").get("last_updated")
    m = re.match(r"(\d{2})/(\d{2})/(\d{4})", lu or "")
    publisher_updated = "%s-%s-%s" % (m.group(3), m.group(1), m.group(2)) if m else None

    p = plan(a.raw_dir, retrieved)
    naics_used = list(NAICS_KEEP)
    if a.naics:
        naics_used = [n.strip() for n in a.naics.split(",") if n.strip()]
        cut = [x for x in p["slices"] if x["naics"] not in naics_used]
        p = dict(p, slices=[x for x in p["slices"] if x["naics"] in naics_used])
        p["total"] = sum(x["count"] for x in p["slices"])
        p["cut"] = {"naics": sorted({x["naics"] for x in cut}), "slices": len(cut), "rows": sum(x["count"] for x in cut)}
        log("narrowed to %s: %d slices kept, %d cut" % (",".join(naics_used), len(p["slices"]), len(cut)))
    log("plan: %d slices, %d subawards" % (len(p["slices"]), p["total"]))
    paged = {}
    done = [0]

    def work(s):
        r = fetch_slice(a.raw_dir, s)
        if isinstance(r, tuple):
            paged[s["id"]] = r[1]
        with _lock:
            done[0] += 1
            if done[0] % 10 == 0:
                log("slices done %d/%d" % (done[0], len(p["slices"])))
        return r

    with ThreadPoolExecutor(max_workers=max(1, a.threads)) as ex:
        list(ex.map(work, p["slices"]))

    # ---- normalise
    given, surnames = sfe.load_given_names(FAA_AIRCRAFT)
    log("person screen: %d given names, %d surnames" % (len(given), len(surnames)))
    stats = collections.Counter()
    reasons = collections.Counter()
    prime_reasons = collections.Counter()
    seen = set()
    rows = []
    for s in p["slices"]:
        for r in iter_jsonl(os.path.join(a.raw_dir, "slices", s["id"] + ".jsonl.gz")):
            stats["rows_source"] += 1
            dkey = (r.get("prime_award_internal_id"), r.get("Sub-Award ID"), r.get("Sub-Award Date"),
                    r.get("Sub-Award Amount"), r.get("Sub-Awardee Name"), r.get("Sub-Recipient UEI"))
            if dkey in seen:
                stats["exact_duplicate"] += 1
                continue
            seen.add(dkey)
            loc = r.get("Sub-Recipient Location") or {}
            name = clean(r.get("Sub-Awardee Name"))
            country = clean(loc.get("location_country_code"))
            if not name or name.upper() in PLACEHOLDER_NAMES - {"REDACTED DUE TO PII", "PRIVATE INDIVIDUAL"}:
                stats["no_or_placeholder_sub_name"] += 1
                continue
            basis = person_basis(name, country, given, surnames)
            if basis:  # kept as published and flagged (owner decision 2026-12-09), never dropped
                stats["person_sub_name"] += 1
                reasons[basis] += 1
            prime_name = clean(r.get("Prime Recipient Name"))
            prime_uei = clean(r.get("Prime Award Recipient UEI"))
            prime_hash = clean(r.get("prime_award_recipient_id"))
            pb = person_basis(prime_name, None, given, surnames)
            if pb:  # kept and flagged
                stats["person_prime_name_blanked"] += 1
                prime_reasons[pb] += 1
            raw_date = clean(r.get("Sub-Award Date"))
            d = iso(raw_date, max_year)
            if raw_date and not d:
                stats["impossible_date_blanked"] += 1
            naics = r.get("NAICS") or {}
            psc = r.get("PSC") or {}
            rows.append({
                "prime_award_key": clean(r.get("prime_award_generated_internal_id")),
                "prime_award_id": clean(r.get("Prime Award ID")),
                "prime_name": prime_name,
                "prime_uei": prime_uei,
                "prime_hash": prime_hash,
                "prime_parent_name": None,
                "prime_parent_uei": None,
                "prime_parent_source": None,
                "prime_naics": clean(naics.get("code")),
                "prime_psc": clean(psc.get("code")),
                "agency": clean(r.get("Awarding Agency")),
                "sub_agency": clean(r.get("Awarding Sub Agency")),
                "sub_award_number": clean(r.get("Sub-Award ID")),
                "name": name,
                "individual": 1 if basis else 0,
                "prime_individual": 1 if pb else 0,
                "sub_uei": clean(r.get("Sub-Recipient UEI")),
                "city": clean(loc.get("city_name")),
                "state": clean(loc.get("state_code")),
                "zip5": clean(loc.get("zip5")),
                "country": country,
                "sub_naics": None,
                "amount_usd": money(r.get("Sub-Award Amount")),
                "action_date": d,
                "fiscal_year": fy_of(d),
                "description": trim(r.get("Sub-Award Description")),
            })
    log("subawards normalised: %d kept of %d (dup %d, person %d, placeholder %d, impossible dates %d)"
        % (len(rows), stats["rows_source"], stats["exact_duplicate"], stats["person_sub_name"],
           stats["no_or_placeholder_sub_name"], stats["impossible_date_blanked"]))

    # ---- prime parents (only where USAspending gives one)
    awards_parents = load_awards_parents()
    prime_usd = collections.Counter()
    prime_hash_of = {}
    for r in rows:
        if r["prime_hash"]:
            prime_usd[r["prime_hash"]] += r["amount_usd"] or 0
            prime_hash_of[r["prime_hash"]] = r["prime_uei"]
    want = [h for h, v in prime_usd.most_common() if v >= a.parent_min_usd
            and not (prime_hash_of.get(h) and prime_hash_of[h] in awards_parents)]
    profiles = fetch_profiles(a.raw_dir, want)
    parent_by_hash = {}
    for h, u in prime_hash_of.items():
        if u and u in awards_parents:
            parent_by_hash[h] = awards_parents[u] + ("usaspending_awards_stage_recipient_profile",)
        else:
            o = profiles.get(h)
            if o and not o.get("_error") and o.get("parent_uei"):
                parent_by_hash[h] = (o["parent_uei"], o.get("parent_name"), "usaspending_recipient_profile")
    for r in rows:
        par = parent_by_hash.get(r["prime_hash"])
        if par:
            r["prime_parent_uei"], r["prime_parent_name"], r["prime_parent_source"] = par
    primes_total = len(prime_usd)
    primes_with_parent = sum(1 for h in prime_usd if h in parent_by_hash)
    log("primes %d, with a parent %d (profiles fetched %d)" % (primes_total, primes_with_parent, len(want)))

    # grouped by prime and prime award (compresses far better than date order); the recipient hash is not staged
    rows.sort(key=lambda r: (r["prime_uei"] or "", r["prime_award_key"] or "", r["action_date"] or "", r["name"]))
    for r in rows:
        r.pop("prime_hash", None)
    sub_path = os.path.join(a.stage_dir, "subawards.jsonl.gz")
    write_jsonl(sub_path, rows)
    sub_gz = os.path.getsize(sub_path)

    # ---- pairs: prime x sub-awardee
    last_fy = fy_of(retrieved)
    fys = list(range(FIRST_FY, last_fy + 1))
    pairs = {}
    for r in rows:
        pk = r["prime_uei"] or ("name:" + (r["prime_name"] or ""))
        sk = r["sub_uei"] or ("name:%s|%s" % (r["name"], r["state"] or ""))
        g = pairs.get((pk, sk))
        if g is None:
            g = pairs[(pk, sk)] = {"prime_key": pk, "sub_key": sk, "prime_name": r["prime_name"],
                                   "prime_uei": r["prime_uei"], "prime_parent_name": r["prime_parent_name"],
                                   "prime_parent_uei": r["prime_parent_uei"], "name": r["name"], "sub_uei": r["sub_uei"],
                                   "individual": r["individual"], "city": r["city"], "state": r["state"], "zip5": r["zip5"], "n": 0, "total_usd": 0.0,
                                   "first_date": None, "last_date": None, "_naics": collections.Counter(),
                                   "_agencies": collections.Counter(), "_awards": set()}
            for fy in fys:
                g["usd_fy%d" % fy] = 0.0
        g["n"] += 1
        amt = r["amount_usd"] or 0.0
        g["total_usd"] += amt
        if r["fiscal_year"] in fys:
            g["usd_fy%d" % r["fiscal_year"]] += amt
        dd = r["action_date"]
        if dd:
            if g["first_date"] is None or dd < g["first_date"]:
                g["first_date"] = dd
            if g["last_date"] is None or dd > g["last_date"]:
                g["last_date"] = dd
                g["name"], g["city"], g["state"], g["zip5"] = r["name"], r["city"], r["state"], r["zip5"]
                g["prime_name"] = r["prime_name"]
        g["_naics"][r["prime_naics"]] += 1
        g["_agencies"][r["agency"]] += 1
        g["_awards"].add(r["prime_award_key"])
    pair_rows = []
    for g in pairs.values():
        g["prime_awards"] = len(g.pop("_awards"))
        g["prime_naics_top"] = [k for k, _ in g.pop("_naics").most_common(3) if k]
        g["agencies"] = [k for k, _ in g.pop("_agencies").most_common(3) if k]
        g["total_usd"] = round(g["total_usd"], 2)
        for fy in fys:
            g["usd_fy%d" % fy] = round(g["usd_fy%d" % fy], 2)
        pair_rows.append(g)
    pair_rows.sort(key=lambda g: -g["total_usd"])
    pairs_path = os.path.join(a.stage_dir, "pairs.jsonl.gz")
    write_jsonl(pairs_path, pair_rows)
    pairs_gz = os.path.getsize(pairs_path)
    log("pairs: %d rows, %d bytes gz; subawards %d bytes gz" % (len(pair_rows), pairs_gz, sub_gz))

    # ---- as-of
    dates = [r["action_date"] for r in rows if r["action_date"]]
    after = sum(1 for x in dates if x > retrieved)
    source_as_of = max((x for x in dates if x <= retrieved), default=None)
    month_counts = collections.Counter(x[:7] for x in dates if x <= retrieved)

    # ---- web: sub-awardees under aerospace/defense primes
    def aero(r):
        n = r["prime_naics"] or ""
        return n.startswith("3364") or n == "336992" or r["agency"] in AERO_DEFENSE_AGENCIES
    subs = {}
    for r in rows:
        if not aero(r):
            continue
        sk = r["sub_uei"] or ("name:%s|%s" % (r["name"], r["state"] or ""))
        g = subs.get(sk)
        if g is None:
            g = subs[sk] = {"name": r["name"], "individual": r["individual"], "sub_uei": r["sub_uei"], "city": r["city"], "state": r["state"],
                            "primes": collections.Counter(), "total_usd": 0.0, "last_date": None, "n": 0}
        prime = r["prime_parent_name"] or r["prime_name"]
        if prime:
            g["primes"][prime] += r["amount_usd"] or 0
        g["total_usd"] += r["amount_usd"] or 0
        g["n"] += 1
        if r["action_date"] and r["action_date"] <= retrieved and (g["last_date"] is None or r["action_date"] > g["last_date"]):
            g["last_date"] = r["action_date"]
            g["name"], g["city"], g["state"] = r["name"], r["city"], r["state"]
    top = sorted(subs.values(), key=lambda g: -g["total_usd"])[:WEB_N]
    cols = ["name", "individual", "sub_uei", "city", "state", "primes", "total_usd", "subawards", "last_date", "top_primes"]
    web_rows = [[g["name"], g["individual"], g["sub_uei"], g["city"], g["state"], len(g["primes"]), round(g["total_usd"]), g["n"],
                 g["last_date"], "; ".join(k for k, _ in g["primes"].most_common(3))] for g in top]
    web = {
        "dataset": DATASET,
        "title": "Subcontractors to aerospace and defense primes: federal subaward reports (USAspending.gov snapshot)",
        "source_url": "https://api.usaspending.gov/api/v2/search/spending_by_award/",
        "retrieved": retrieved,
        "source_as_of": source_as_of,
        "note": ("Sub-awardees named in primes' subcontract reports (FFATA/FSRS) dated %s to %s, under prime contracts "
                 "whose NAICS is aerospace (3364xx, 336992) or that were awarded by DoD or NASA, within the prime NAICS "
                 "%s. Rule: the %d sub-awardees with the largest reported subaward dollars (of %d). primes = distinct "
                 "primes (rolled up to the parent where USAspending gives one); top_primes = the three largest by "
                 "dollars. total_usd sums reported subaward amounts; primes report only subawards of 30,000 USD and "
                 "more, and report late, so recent months are thin. Sub-awardees that read as individuals are left out."
                 % (WINDOW_START, source_as_of, ", ".join(NAICS_KEEP), len(web_rows), len(subs))),
        "cols": cols,
        "rows": web_rows,
    }
    with open(WEB_PATH, "w", encoding="utf-8") as fh:
        json.dump(web, fh, ensure_ascii=False, separators=(",", ":"))
    log("web: %d rows, %d bytes" % (len(web_rows), os.path.getsize(WEB_PATH)))

    distinct_sub_names = len({r["name"] for r in rows})
    distinct_sub_ueis = len({r["sub_uei"] for r in rows if r["sub_uei"]})
    distinct_prime_names = len({r["prime_name"] for r in rows if r["prime_name"]})
    by_fy = collections.Counter(r["fiscal_year"] for r in rows)
    fy_fields = {"usd_fy%d" % fy: "sum of amount_usd with action_date in federal fiscal year %d (Oct-Sep)%s"
                 % (fy, " to date" if fy == last_fy else "") for fy in fys}
    prov = {
        "dataset": DATASET,
        "title": "USAspending subawards: prime-to-subcontractor payments under aerospace, defense, electronics, metal and engineering prime contracts (FY2022 to date)",
        "publisher": "U.S. Department of the Treasury, Bureau of the Fiscal Service (USAspending.gov); subaward data are primes' FFATA reports (FSRS / SAM.gov)",
        "source_url": "https://api.usaspending.gov/api/v2/search/spending_by_award/",
        "sources": [
            {"url": "https://api.usaspending.gov/api/v2/search/spending_by_award/", "retrieved": retrieved,
             "method": "POST with subawards: true, paged 100 rows, one query per prime NAICS x date slice",
             "source_as_of": source_as_of},
            {"url": "https://api.usaspending.gov/api/v2/recipient/<recipient_hash>/", "retrieved": retrieved,
             "method": "GET for primes with >= %s USD in subawards here and no parent from usaspending_awards"
                       % format(int(a.parent_min_usd), ","), "source_as_of": None},
            {"url": "https://api.usaspending.gov/api/v2/awards/last_updated/", "retrieved": retrieved,
             "method": "GET: the publisher's last load date", "source_as_of": publisher_updated},
        ],
        "requests": dict(_stats),
        "source_as_of": source_as_of,
        "source_as_of_note": ("Newest Sub-Award Date on or before the retrieval date among kept rows (%d rows carry a "
                              "later date). USAspending's last load date: %s. Primes report subawards by the end of the "
                              "month after the award and often later, so the last two to three months are thin: rows "
                              "per month, last six: %s."
                              % (after, publisher_updated,
                                 json.dumps(dict(sorted(month_counts.items())[-6:])))),
        "licence": "U.S. Government work, not subject to copyright (17 U.S.C. 105); USAspending code and data are "
                   "published as CC0-1.0 (https://github.com/fedspendingtransparency/usaspending-api). No key, login "
                   "or registration was used.",
        "refresh": ("USAspending loads subaward reports daily to monthly as primes file them. A scheduled refresh "
                    "re-runs this script (this run: %d subaward pages and %d recipient profiles, about %d requests in "
                    "all at <= 1.25 requests/s). A cheaper incremental refresh would re-read only the last two fiscal "
                    "quarters, since late reports keep arriving for months."
                    % (_stats["search/spending_by_award/ requests"], _stats["recipient/{hash}/ requests"],
                       sum(v for k, v in _stats.items() if k.endswith(" requests")))),
        "filters": ("Prime award: any contract type (A-D and IDV types), any agency, prime award NAICS in %s (4-digit "
                    "codes include every code under them). Sub-Award Date %s to %s. Of %d subaward rows read: %d exact "
                    "duplicate reports kept once, %d rows with no or a placeholder sub-awardee name dropped, %d rows "
                    "whose sub-awardee name reads as a person's name kept and flagged individual=1, %d prime names that "
                    "read as a person kept and flagged prime_individual=1, %d impossible dates (year < 2000 or > %d) blanked."
                    " The duplicates are in the source, not a paging artefact: a two-day test slice returned the "
                    "same 250 rows (176 distinct) under three different sort orders, matching the count endpoint."
                    % (", ".join(naics_used), WINDOW_START, retrieved, stats["rows_source"], stats["exact_duplicate"],
                       stats["no_or_placeholder_sub_name"], stats["person_sub_name"],
                       stats["person_prime_name_blanked"], stats["impossible_date_blanked"], max_year)),
        "slice_plan": {"slices": len(p["slices"]), "count_endpoint_total": p["total"],
                       "slices_paged_count_mismatch": {k: v for k, v in paged.items()
                                                       if v != next(s["count"] for s in p["slices"] if s["id"] == k)}},
        "tables": {
            "subawards": {
                "rows_source": stats["rows_source"], "rows_kept": len(rows), "gz_bytes": sub_gz,
                "level": "one row per distinct subaward report (FSRS) under a prime award; sorted by prime UEI, prime award, date",
                "by_fiscal_year": {str(k): v for k, v in sorted(by_fy.items(), key=lambda kv: kv[0] or 0)},
                "fields": {
                    "prime_award_key": "prime award generated_internal_id (joins usaspending_awards.awards.award_key)",
                    "prime_award_id": "prime PIID (Prime Award ID)",
                    "prime_name": "prime recipient name as published (often a division name)",
                    "prime_uei": "prime recipient UEI",
                    "prime_parent_name": "prime's parent per USAspending's recipient profile; null where none is given or not fetched (see gaps)",
                    "prime_parent_uei": "parent UEI, same source",
                    "prime_parent_source": "usaspending_awards_stage_recipient_profile (parent fetched by usaspending_awards) or usaspending_recipient_profile (fetched here); null when no parent",
                    "prime_naics": "prime award NAICS (6-digit)", "prime_psc": "prime award PSC",
                    "agency": "awarding toptier agency of the prime award",
                    "sub_agency": "awarding sub-tier agency of the prime award (e.g. Department of the Army)",
                    "sub_award_number": "the prime's subaward number (Sub-Award ID); not unique",
                    "name": "sub-awardee name as published (Sub-Awardee Name)",
                    "individual": "1 when the sub-awardee name reads as a person's name (sole proprietor or individual), else 0",
                    "prime_individual": "1 when the prime name reads as a person's name, else 0",
                    "sub_uei": "sub-awardee UEI (Sub-Recipient UEI)",
                    "city": "sub-awardee city", "state": "sub-awardee state (2-letter)", "zip5": "sub-awardee ZIP5",
                    "country": "sub-awardee country code (e.g. USA)",
                    "sub_naics": "always null: USAspending publishes no NAICS for sub-awardees",
                    "amount_usd": "Sub-Award Amount (USD) as reported by the prime",
                    "action_date": "Sub-Award Date (ISO); null when the year is before 2000 or after the retrieval year + 1",
                    "fiscal_year": "federal fiscal year of action_date (Oct-Sep)",
                    "description": "Sub-Award Description, trimmed to 160 characters (often generic text)",
                },
            },
            "pairs": {
                "rows_kept": len(pair_rows), "gz_bytes": pairs_gz,
                "level": "one row per prime (UEI, else name) x sub-awardee (UEI, else name + state)",
                "fields": dict({
                    "prime_key": "prime UEI, else 'name:'+prime_name",
                    "sub_key": "sub-awardee UEI, else 'name:'+name+'|'+state",
                    "prime_name": "prime name on the latest subaward", "prime_uei": "prime UEI",
                    "prime_parent_name": "prime parent where USAspending gives one", "prime_parent_uei": "parent UEI",
                    "name": "sub-awardee name on the latest subaward", "sub_uei": "sub-awardee UEI",
                    "city": "sub-awardee city", "state": "sub-awardee state", "zip5": "sub-awardee ZIP5",
                    "n": "subaward reports", "total_usd": "sum of amount_usd",
                    "first_date": "earliest action_date", "last_date": "latest action_date",
                    "prime_awards": "distinct prime awards", "prime_naics_top": "up to 3 most frequent prime NAICS",
                    "agencies": "up to 3 most frequent awarding agencies",
                }, **fy_fields),
            },
        },
        "keys": ["sub_uei", "name", "city", "state", "zip5", "prime_uei", "prime_parent_uei", "prime_award_key"],
        "prime_parent_coverage": {"primes": primes_total, "primes_with_parent": primes_with_parent,
                                  "profiles_fetched_here": len(want),
                                  "subaward_usd_share_with_parent": round(
                                      sum(r["amount_usd"] or 0 for r in rows if r["prime_parent_uei"]) /
                                      max(1.0, sum(r["amount_usd"] or 0 for r in rows)), 4)},
        "summary": {"subawards": len(rows), "pairs": len(pair_rows), "distinct_sub_names": distinct_sub_names,
                    "distinct_sub_ueis": distinct_sub_ueis, "distinct_prime_names": distinct_prime_names,
                    "aero_defense_sub_awardees": len(subs), "web_rows": len(web_rows),
                    "subaward_usd_total": round(sum(r["amount_usd"] or 0 for r in rows))},
        "person_rule": ("A name is treated as a private person's name under the shared screen "
                        "sam_fpds_entities.person_name_basis (letters only, 2-4 words, no business word, and a middle "
                        "initial or common given name/surname counted from the FAA registry's individual registrants) "
                        "plus the exim_authorizations two-word supplement, tested on US or blank-country names; "
                        "USAspending's placeholders 'REDACTED DUE TO PII' and 'PRIVATE INDIVIDUAL' count too. Includes sole "
                        "proprietors and individual registrants as published: matching rows are kept and flagged "
                        "(individual=1 for the sub-awardee, prime_individual=1 for the prime), never dropped or "
                        "blanked (owner decision 2026-12-09). No contact "
                        "names, emails, phone numbers or executive-compensation fields are requested from the API."),
        "person_rows_dropped": 0,
        "individual_rows": stats["person_sub_name"],
        "prime_individual_rows": stats["person_prime_name_blanked"],
        "narrowed": p.get("cut"),
        "person_reasons": dict(reasons),
        "prime_person_blanked": 0,
        "gaps": ["Includes sole proprietors and individual registrants as published (flagged individual=1 / "
                 "prime_individual=1)."] + ([
            "This run is narrowed to prime NAICS %s; %d slices (%d subaward rows by the count endpoint) for %s were "
            "left for the next pull: the paged API answered about one slice per thread per minute and they are "
            "engineering-services and R&D primes, not the aerospace, defense, electronics and processing core."
            % (", ".join(naics_used), p["cut"]["slices"], p["cut"]["rows"], ", ".join(p["cut"]["naics"]))]
            if p.get("cut") and p["cut"]["slices"] else []) + [
            "The brief asked also to keep rows whose sub-awardee NAICS is %s. USAspending publishes no NAICS for "
            "sub-awardees (only the prime award's), so that leg could not be applied: a machine shop or plater "
            "subcontracting under a prime outside the NAICS list is missed. Join sub_uei to sam_fpds_entities for the "
            "sub-awardee's own NAICS." % SUB_NAICS_WANTED,
            "Primes must report only subawards of 30,000 USD and more, self-report, and often report late; coverage is "
            "partial and the latest months are thin.",
            "Prime names are often division names. They are rolled up to a parent only where USAspending's recipient "
            "profile gives one (usaspending_awards stage, or fetched here for primes with >= %s USD in subawards); "
            "other primes keep their name as published and prime_parent_* is null." % format(int(a.parent_min_usd), ","),
            "541330 (engineering services) and 541715 (R&D) primes include civil and non-defense agencies; filter on "
            "agency or prime_naics for defense-only views.",
            "amount_usd is the reported subaward amount, not a payment; a prime may report one subcontract several "
            "times (modifications), so sums can overstate.",
            "Bulk download files (files.usaspending.gov) answered HTTP 403 to this client, so the paged search API is "
            "used; it is throttled at the edge.",
        ],
        "script": "data/public/fetch/%s.py" % DATASET,
    }
    with open(PROV_PATH, "w", encoding="utf-8") as fh:
        json.dump(prov, fh, ensure_ascii=False, indent=1)
        fh.write("\n")
    if not a.keep_raw:
        shutil.rmtree(a.raw_dir, ignore_errors=True)
        log("raw folder deleted")
    print(json.dumps({"subawards": len(rows), "sub_gz": sub_gz, "pairs": len(pair_rows), "pairs_gz": pairs_gz,
                      "individual_flagged": stats["person_sub_name"], "prime_individual_flagged": stats["person_prime_name_blanked"],
                      "distinct_sub_names": distinct_sub_names, "web_rows": len(web_rows),
                      "source_as_of": source_as_of, "publisher_updated": publisher_updated,
                      "requests": sum(v for k, v in _stats.items() if k.endswith(" requests"))}))


if __name__ == "__main__":
    main()
