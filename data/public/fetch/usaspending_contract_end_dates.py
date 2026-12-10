#!/usr/bin/env python3
"""usaspending_contract_end_dates: prime contracts in aerospace, defense, electronics and metal NAICS whose current
period-of-performance end falls between 90 days ago and 24 months ahead (recompete and revenue-at-risk dates).

Source
    USAspending.gov API v2 (U.S. Department of the Treasury, Bureau of the Fiscal Service), https://api.usaspending.gov
    No key or login; generic User-Agent "public-data-fetch/1.0"; one request at a time, at least MIN_INTERVAL s apart, with
    backoff on 403/429/5xx (the API sits behind an Akamai edge that answers 403 to bursts). Endpoints used:
      GET  /api/v2/awards/last_updated/               the publisher's load date
      POST /api/v2/search/spending_by_award/          award rows (prime award summaries), 100 per page,
                                                      sorted by End Date descending, read until End Date < window start
      POST /api/v2/search/spending_by_transaction/    newest transaction action date per NAICS filter (true as-of)
    Licence: U.S. Government work (17 U.S.C. 105); the API code and data are published as CC0-1.0
    (https://github.com/fedspendingtransparency/usaspending-api).

Filters
    Award types A-D (BPA call, purchase order, delivery order, definitive contract; IDV master vehicles excluded), all
    awarding agencies, NAICS in NAICS_KEEP (prefix codes 3364, 3329, 3345, 3344, 3341 cover every 6-digit code under
    them), award amount (obligated to date) >= --min-usd (default 100,000), award-search time_period FY2017 start
    (2016-10-01) to the retrieval date (the award has a transaction since then), and period_of_performance current
    end date (End Date) between the retrieval date minus 90 days and the retrieval date plus 24 months. The search API
    has no end-date filter, so each NAICS x amount-band slice is read sorted by End Date descending and paging stops at
    the first page that reaches below the window; a slice that would pass the API's 50,000-row offset cap is split
    into narrower amount bands. Rows are de-duplicated on generated_internal_id (bands share their edges).
    Awards whose recipient name is a USAspending placeholder for many recipients (MULTIPLE RECIPIENTS, ...) are
    dropped. Awards to individuals and sole proprietors are kept as published and flagged: individual = 1 when the
    recipient name reads as a private person's name (shared screen, see person_basis) or is USAspending's placeholder
    for an individual (REDACTED DUE TO PII, PRIVATE INDIVIDUAL); individual_basis gives the reason. Filter
    individual = 0 for organisations only.

Outputs
    stage <stage-dir>/contracts.jsonl.gz   one row per award (generated_internal_id), soonest end first
    web   data/public/web/usaspending_contract_end_dates.json   the 500 soonest upcoming ends (pop_end_date >= the
          retrieval date) among awards with at least WEB_MIN_USD obligated, individuals included (individual column)
    prov  data/public/provenance/usaspending_contract_end_dates.json
    Raw API rows go to <raw-dir>/slices/*.jsonl.gz (gzip JSON lines of the in-window rows of each page; resumable
    per slice) and are deleted at the end unless --keep-raw. A finished slice already on disk is re-used, so a run
    over a kept raw folder rebuilds stage, web and provenance without new award requests.

Usage
    python3 data/public/fetch/usaspending_contract_end_dates.py [--raw-dir DIR] [--stage-dir DIR]
            [--retrieved YYYY-MM-DD] [--min-usd N] [--keep-raw]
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
import time
import urllib.error
import urllib.request

DATASET = "usaspending_contract_end_dates"
API = "https://api.usaspending.gov/api/v2/"
UA = "public-data-fetch/1.0"
HOME = os.path.expanduser("~")
FETCH_DIR = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.abspath(os.path.join(FETCH_DIR, "..", "..", ".."))
CACHE = os.path.join(HOME, "ATL", "public-data-cache")
DEFAULT_RAW = os.path.join(CACHE, "raw", DATASET)
DEFAULT_STAGE = os.path.join(CACHE, "stage", DATASET)
FAA_AIRCRAFT = os.path.join(CACHE, "stage", "faa_registry", "aircraft.jsonl.gz")
WEB_PATH = os.path.join(REPO, "data", "public", "web", DATASET + ".json")
PROV_PATH = os.path.join(REPO, "data", "public", "provenance", DATASET + ".json")

sys.path.insert(0, FETCH_DIR)
import sam_fpds_entities as sfe  # noqa: E402  shared person-name screen
import exim_authorizations as exim  # noqa: E402  its narrow two-word supplement to the shared screen

NAICS_KEEP = ["3364", "336992", "3329", "332710", "332811", "332812", "332813", "3345", "3344", "3341",
              "541330", "541715"]
AWARD_TYPES = ["A", "B", "C", "D"]
SEARCH_START = "2016-10-01"
DAYS_BACK = 90
MONTHS_AHEAD = 24
DEFAULT_MIN_USD = 100000
WEB_N = 500
WEB_MIN_USD = 1000000
PAGE = 100
OFFSET_CAP = 10000  # keep slices inside the 10,000-row window where hasNext and ordering are reliable
MIN_INTERVAL = 1.0
BIG = 10 ** 13
INITIAL_BANDS = [(250000, 1000000), (1000000, 10000000), (10000000, BIG)]  # below 250,000 starts at --min-usd
PLACEHOLDER_NAMES = {"MULTIPLE RECIPIENTS", "REDACTED DUE TO PII", "MISCELLANEOUS FOREIGN AWARDEES",
                     "PRIVATE INDIVIDUAL", "MULTIPLE FOREIGN RECIPIENTS"}
AWARD_FIELDS = ["Award ID", "generated_internal_id", "Recipient Name", "Recipient UEI", "recipient_id",
                "Recipient Location", "Awarding Agency", "Awarding Sub Agency", "Award Amount", "Description",
                "Contract Award Type", "Start Date", "End Date", "Base Obligation Date", "NAICS", "PSC",
                "Last Modified Date"]

_last = [0.0]
_stats = {"requests": 0, "bytes": 0, "retries": 0}


def log(msg):
    print("[%s %s] %s" % (DATASET, dt.datetime.now().strftime("%H:%M:%S"), msg), file=sys.stderr, flush=True)


def request(method, path, body=None, tries=7):
    """One API call with a floor between calls and backoff on 403 (edge throttle), 429 and 5xx."""
    data = json.dumps(body).encode() if body is not None else None
    headers = {"User-Agent": UA, "Accept": "application/json"}
    if data is not None:
        headers["Content-Type"] = "application/json"
    delay = 5.0
    for attempt in range(tries):
        wait = MIN_INTERVAL - (time.time() - _last[0])
        if wait > 0:
            time.sleep(wait)
        _last[0] = time.time()
        try:
            req = urllib.request.Request(API + path, data=data, headers=headers, method=method)
            with urllib.request.urlopen(req, timeout=180) as f:
                raw = f.read()
            _stats["requests"] += 1
            _stats["bytes"] += len(raw)
            return json.loads(raw)
        except urllib.error.HTTPError as e:
            msg = e.read()[:300]
            if e.code in (403, 429, 500, 502, 503, 504) and attempt < tries - 1:
                pause = delay * (6 if e.code == 403 else 1)
                log("HTTP %s on %s, retry in %.0fs" % (e.code, path, pause))
                _stats["retries"] += 1
                time.sleep(pause)
                delay *= 2
                continue
            raise RuntimeError("HTTP %s on %s: %s" % (e.code, path, msg))
        except (urllib.error.URLError, http.client.HTTPException, TimeoutError, ConnectionError, OSError, ValueError) as e:
            if attempt < tries - 1:
                log("network error on %s (%s), retry in %.0fs" % (path, e, delay))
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


def iso(v, max_year=None):
    v = clean(v)
    if not v:
        return None
    try:
        d = dt.date.fromisoformat(v[:10])
    except ValueError:
        return None
    if d.year < 2000 or (max_year and d.year > max_year):
        return None
    return d.isoformat()


def trim(v, n=160):
    v = clean(v)
    if v and len(v) > n:
        v = v[:n - 3].rstrip() + "..."
    return v


def add_months(d, n):
    y, m = divmod(d.month - 1 + n, 12)
    y += d.year
    m += 1
    for day in (d.day, 30, 29, 28):
        try:
            return dt.date(y, m, day)
        except ValueError:
            continue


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


# ------------------------------------------------------------------------------------------------ fetch

def filters(naics, band, window_end):
    return {"award_type_codes": AWARD_TYPES, "naics_codes": {"require": [naics]},
            "award_amounts": [{"lower_bound": int(band[0]), "upper_bound": int(band[1])}],
            "time_period": [{"start_date": SEARCH_START, "end_date": window_end}]}


class CapHit(Exception):
    pass


def fetch_slice(raw_dir, naics, band, lo_date, hi_date, search_end):
    """Rows of one NAICS x amount band with End Date in [lo_date, hi_date]; raises CapHit if the API's offset cap
    would be passed before End Date drops below lo_date."""
    sid = "%s_%d_%d" % (naics, band[0], band[1])
    out = os.path.join(raw_dir, "slices", sid + ".jsonl.gz")
    if os.path.exists(out):
        return out
    os.makedirs(os.path.dirname(out), exist_ok=True)
    tmp = out + ".part"
    f = filters(naics, band, search_end)
    page = 1
    kept = 0
    seen = 0
    with gzip.open(tmp, "wt", encoding="utf-8") as fh:
        while True:
            if page * PAGE > OFFSET_CAP:
                raise CapHit(sid)
            d = request("POST", "search/spending_by_award/", {"filters": f, "fields": AWARD_FIELDS, "sort": "End Date",
                                                               "order": "desc", "limit": PAGE, "page": page})
            rows = d.get("results") or []
            seen += len(rows)
            low = None
            for r in rows:
                e = (r.get("End Date") or "")[:10]
                if not e:
                    continue
                low = e if low is None or e < low else low
                if lo_date <= e <= hi_date:
                    fh.write(json.dumps(r, separators=(",", ":")) + "\n")
                    kept += 1
            if len(rows) < PAGE:  # hasNext is not trusted: the API reports false past 10,000 rows
                break
            if low is not None and low < lo_date:
                break
            page += 1
    os.replace(tmp, out)
    log("slice %s: %d rows in window (%d read, %d pages)" % (sid, kept, seen, page))
    return out


def fetch_naics(raw_dir, naics, min_usd, lo_date, hi_date, search_end):
    todo = [(min_usd, INITIAL_BANDS[0][0])] + [b for b in INITIAL_BANDS if b[0] >= min_usd] \
        if min_usd < INITIAL_BANDS[0][0] else [(min_usd, BIG)]
    files = []
    while todo:
        band = todo.pop(0)
        try:
            files.append(fetch_slice(raw_dir, naics, band, lo_date, hi_date, search_end))
        except CapHit:
            lo, hi = band
            mid = int(round((lo * min(hi, 10 ** 11)) ** 0.5)) if lo > 0 else int((lo + min(hi, 10 ** 11)) / 2)
            log("slice %s_%d_%d passes the offset cap; split at %d" % (naics, lo, hi, mid))
            todo = [(lo, mid), (mid, hi)] + todo
    return files


def newest_action_date(search_end):
    best = None
    per = {}
    for n in NAICS_KEEP:
        f = {"award_type_codes": AWARD_TYPES, "naics_codes": {"require": [n]},
             "time_period": [{"start_date": (dt.date.fromisoformat(search_end) - dt.timedelta(days=365)).isoformat(),
                              "end_date": search_end}]}
        d = request("POST", "search/spending_by_transaction/",
                    {"filters": f, "fields": ["Award ID", "Action Date"], "sort": "Action Date", "order": "desc",
                     "limit": 1, "page": 1})
        rs = d.get("results") or []
        a = (rs[0].get("Action Date") or "")[:10] if rs else None
        per[n] = a
        if a and a <= search_end and (best is None or a > best):
            best = a
    return best, per


# ------------------------------------------------------------------------------------------------ main

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--raw-dir", default=DEFAULT_RAW)
    ap.add_argument("--stage-dir", default=DEFAULT_STAGE)
    ap.add_argument("--retrieved", default=dt.date.today().isoformat())
    ap.add_argument("--min-usd", type=int, default=DEFAULT_MIN_USD)
    ap.add_argument("--keep-raw", action="store_true")
    a = ap.parse_args()
    os.makedirs(a.raw_dir, exist_ok=True)
    os.makedirs(a.stage_dir, exist_ok=True)
    retrieved = a.retrieved
    today = dt.date.fromisoformat(retrieved)
    lo_date = (today - dt.timedelta(days=DAYS_BACK)).isoformat()
    hi_date = add_months(today, MONTHS_AHEAD).isoformat()
    log("end-date window %s to %s, min %d USD" % (lo_date, hi_date, a.min_usd))

    lu = request("GET", "awards/last_updated/").get("last_updated")
    m = re.match(r"(\d{2})/(\d{2})/(\d{4})", lu or "")
    publisher_updated = "%s-%s-%s" % (m.group(3), m.group(1), m.group(2)) if m else None

    files = []
    for n in NAICS_KEEP:
        files += fetch_naics(a.raw_dir, n, a.min_usd, lo_date, hi_date, retrieved)

    by_key = {}
    for p in files:
        for r in iter_jsonl(p):
            k = r.get("generated_internal_id")
            if k:
                by_key[k] = r
    log("distinct awards in window: %d" % len(by_key))

    given, surnames = sfe.load_given_names(FAA_AIRCRAFT)
    stats = collections.Counter()
    reasons = collections.Counter()
    out = []
    for k, r in by_key.items():
        loc = r.get("Recipient Location") or {}
        name = clean(r.get("Recipient Name"))
        country = clean(loc.get("location_country_code"))
        if (name or "").upper() in PLACEHOLDER_NAMES - {"REDACTED DUE TO PII", "PRIVATE INDIVIDUAL"}:
            stats["placeholder_name"] += 1
            continue
        basis = person_basis(name, country, given, surnames)
        naics = r.get("NAICS") or {}
        psc = r.get("PSC") or {}
        end = iso(r.get("End Date"))
        amt = money(r.get("Award Amount"))
        if amt is None or amt < a.min_usd:
            stats["below_min_usd"] += 1
            continue
        if basis:
            stats["individual"] += 1
            reasons[basis] += 1
        out.append({
            "award_key": k,
            "award_id": clean(r.get("Award ID")),
            "name": name,
            "recipient_uei": clean(r.get("Recipient UEI")),
            "recipient_hash": clean(r.get("recipient_id")),
            "city": clean(loc.get("city_name")),
            "state": clean(loc.get("state_code")),
            "zip5": clean(loc.get("zip5")),
            "country": country,
            "agency": clean(r.get("Awarding Agency")),
            "sub_agency": clean(r.get("Awarding Sub Agency")),
            "naics": clean(naics.get("code")),
            "naics_desc": clean(naics.get("description")),
            "psc": clean(psc.get("code")),
            "psc_desc": clean(psc.get("description")),
            "vehicle_type": clean(r.get("Contract Award Type")),
            "amount_usd": amt,
            "start_date": iso(r.get("Start Date")),
            "pop_end_date": end,
            "days_to_end": (dt.date.fromisoformat(end) - today).days if end else None,
            "base_obligation_date": iso(r.get("Base Obligation Date")),
            "last_modified_date": iso(r.get("Last Modified Date")),
            "description": trim(r.get("Description")),
            "individual": 1 if basis else 0,
            "individual_basis": basis,
        })
    out.sort(key=lambda r: (r["pop_end_date"] or "9999", -(r["amount_usd"] or 0), r["award_key"]))
    stage_path = os.path.join(a.stage_dir, "contracts.jsonl.gz")
    write_jsonl(stage_path, out)
    gz_bytes = os.path.getsize(stage_path)
    log("stage contracts: %d rows, %d bytes gz (individual %d kept and flagged, placeholder %d dropped)"
        % (len(out), gz_bytes, stats["individual"], stats["placeholder_name"]))

    newest_action, per_naics_action = newest_action_date(retrieved)
    mods = [r["last_modified_date"] for r in out if r["last_modified_date"]]
    newest_mod = max((x for x in mods if x <= retrieved), default=None)
    future_mod = sum(1 for x in mods if x > retrieved)
    source_as_of = newest_action or newest_mod
    log("newest action %s, newest last-modified %s, publisher %s" % (newest_action, newest_mod, publisher_updated))

    upcoming = [r for r in out if r["pop_end_date"] and r["pop_end_date"] >= retrieved]
    pick = [r for r in upcoming if (r["amount_usd"] or 0) >= WEB_MIN_USD][:WEB_N]
    names = collections.Counter(r["name"] for r in out)
    cols = ["name", "recipient_uei", "city", "state", "award_id", "agency", "sub_agency", "naics", "psc", "amount_usd",
            "start_date", "pop_end_date", "description", "individual"]
    web = {
        "dataset": DATASET,
        "title": "Federal prime contracts ending soon: aerospace, defense, electronics and metal NAICS (USAspending.gov snapshot)",
        "source_url": "https://api.usaspending.gov/api/v2/search/spending_by_award/",
        "retrieved": retrieved,
        "source_as_of": source_as_of,
        "note": ("Prime contract awards (types A-D; IDV master vehicles excluded), any agency, NAICS %s (4-digit codes "
                 "include every code under them), whose current period-of-performance end (pop_end_date, exercised "
                 "options only) falls from %s to %s. Rows: the %d soonest upcoming ends (pop_end_date on or after %s) "
                 "among awards with at least %s USD obligated, soonest first; the stage table holds all %d awards with "
                 "at least %s USD in the whole window. amount_usd = dollars obligated to date, not the ceiling. An end "
                 "date is the contract's current end, not a recompete decision: options or extensions can move it. "
                 "Newest transaction action date in these filters: %s; DoD publishes contract actions with a 90-day "
                 "delay. Awards to individuals and sole proprietors are included as published and marked "
                 "individual = 1 (filter individual = 0 for organisations only)."
                 % (", ".join(NAICS_KEEP), lo_date, hi_date, len(pick), retrieved, format(WEB_MIN_USD, ","),
                    len(out), format(a.min_usd, ","), source_as_of)),
        "cols": cols,
        "rows": [[r[c] for c in cols] for r in pick],
    }
    with open(WEB_PATH, "w", encoding="utf-8") as fh:
        json.dump(web, fh, ensure_ascii=False, separators=(",", ":"))
    log("web: %d rows, %d bytes" % (len(pick), os.path.getsize(WEB_PATH)))

    by_agency = collections.Counter(r["agency"] for r in out)
    prov = {
        "dataset": DATASET,
        "title": "USAspending prime contracts in aerospace, defense, electronics and metal NAICS with a period-of-performance end from 90 days ago to 24 months ahead",
        "publisher": "U.S. Department of the Treasury, Bureau of the Fiscal Service (USAspending.gov); contract data from FPDS-NG",
        "source_url": "https://api.usaspending.gov/api/v2/search/spending_by_award/",
        "sources": [
            {"url": "https://api.usaspending.gov/api/v2/search/spending_by_award/", "retrieved": retrieved,
             "method": "POST, paged 100 rows, sorted by End Date descending per NAICS x amount band",
             "source_as_of": source_as_of},
            {"url": "https://api.usaspending.gov/api/v2/search/spending_by_transaction/", "retrieved": retrieved,
             "method": "POST per NAICS filter, sorted by Action Date descending, 1 row: newest action date",
             "source_as_of": newest_action},
            {"url": "https://api.usaspending.gov/api/v2/awards/last_updated/", "retrieved": retrieved,
             "method": "GET: the publisher's last load date", "source_as_of": publisher_updated},
        ],
        "requests": dict(_stats),
        "source_as_of": source_as_of,
        "source_as_of_note": ("True as-of = newest transaction action date (on or before the retrieval date) in these "
                              "NAICS filters, from spending_by_transaction (per NAICS: %s). Newest award Last Modified "
                              "Date among kept rows: %s (%d rows carry a later, future-dated value). USAspending's own "
                              "last load date: %s. DoD contract actions are published with a 90-day delay, so DoD "
                              "awards are complete only to about 90 days before the as-of."
                              % (json.dumps(per_naics_action), newest_mod, future_mod, publisher_updated)),
        "licence": "U.S. Government work, not subject to copyright (17 U.S.C. 105); USAspending code and data are "
                   "published as CC0-1.0 (https://github.com/fedspendingtransparency/usaspending-api). No key, login "
                   "or registration was used.",
        "refresh": ("USAspending loads FPDS contract data daily. A scheduled refresh (weekly is enough: the window "
                    "moves by days) re-runs this script with the default --retrieved (today); this run made %d "
                    "requests." % _stats["requests"]),
        "filters": ("Award types A, B, C, D (BPA call, purchase order, delivery order, definitive contract; IDV master "
                    "vehicles excluded); every awarding agency; NAICS %s; obligated to date >= %s USD; award-search "
                    "time_period %s to the retrieval date (the award has a transaction since FY2017); current "
                    "period-of-performance end from %s (retrieval date minus %d days) to %s (plus %d months). The "
                    "search API cannot filter on the end date, so each NAICS x amount band was read sorted by End Date "
                    "descending until it passed below the window. Dropped: %d placeholder recipient names (MULTIPLE "
                    "RECIPIENTS and the like). Awards to individuals are kept and flagged (%d rows, see person_rule). "
                    "Fuel PSCs (4930) are not targeted here (see usaspending_refueler_awards)."
                    % (", ".join(NAICS_KEEP), format(a.min_usd, ","), SEARCH_START, lo_date, DAYS_BACK, hi_date,
                       MONTHS_AHEAD, stats["placeholder_name"], stats["individual"])),
        "tables": {
            "contracts": {
                "rows_source": len(by_key), "rows_kept": len(out), "gz_bytes": gz_bytes,
                "individual_rows": stats["individual"],
                "level": "one row per prime award (generated_internal_id)",
                "upcoming_rows": len(upcoming), "ended_in_last_90_days_rows": len(out) - len(upcoming),
                "by_agency": dict(by_agency.most_common()),
                "fields": {
                    "award_key": "USAspending generated_internal_id (CONT_AWD_<piid>_<agency>_<parent piid>_<parent agency>); primary key",
                    "award_id": "PIID: contract or order number (Award ID)",
                    "name": "recipient name as published (Recipient Name)",
                    "recipient_uei": "recipient SAM Unique Entity ID",
                    "recipient_hash": "USAspending recipient id (hash)",
                    "city": "recipient city", "state": "recipient state (2-letter)", "zip5": "recipient ZIP5",
                    "country": "recipient country code as published (e.g. USA)",
                    "agency": "awarding toptier agency", "sub_agency": "awarding sub-tier agency (e.g. Department of the Navy)",
                    "naics": "NAICS code (6-digit)", "naics_desc": "NAICS description",
                    "psc": "product/service code", "psc_desc": "PSC description",
                    "vehicle_type": "Contract Award Type (DEFINITIVE CONTRACT, DELIVERY ORDER, PURCHASE ORDER, BPA CALL)",
                    "amount_usd": "Award Amount: total dollars obligated to date (USD), not the ceiling",
                    "start_date": "period of performance start (Start Date)",
                    "pop_end_date": "period_of_performance_current_end_date (End Date): current end, exercised options only",
                    "days_to_end": "pop_end_date minus the retrieval date, in days (negative = already ended)",
                    "base_obligation_date": "date of the base award obligation",
                    "last_modified_date": "USAspending Last Modified Date (date part)",
                    "description": "award description as published, trimmed to 160 characters",
                    "individual": "1 when the recipient is an individual or sole proprietor (person_rule), else 0; the row is kept as published",
                    "individual_basis": "reason individual is 1 (usaspending_placeholder_individual, initial, given_name, given_first, surname_comma_given, two_name_words); null otherwise",
                },
            },
        },
        "keys": ["recipient_uei", "name", "city", "state", "zip5", "award_id", "award_key"],
        "summary": {"contracts": len(out), "upcoming": len(upcoming), "distinct_recipient_names": len(names),
                    "distinct_recipient_ueis": len({r["recipient_uei"] for r in out if r["recipient_uei"]}),
                    "web_rows": len(pick), "obligated_usd_total": round(sum(r["amount_usd"] or 0 for r in out))},
        "person_rule": ("Rows are kept and flagged, never dropped or blanked: individual = 1 when the recipient name "
                        "reads as a private person's name under the shared screen sam_fpds_entities.person_name_basis "
                        "(letters only, 2-4 words, no business word, and a middle initial or common given name/surname "
                        "counted from the FAA registry's individual registrants) plus the exim_authorizations two-word "
                        "supplement, tested on US or blank-country recipients, or when the name is USAspending's "
                        "placeholder 'REDACTED DUE TO PII' or 'PRIVATE INDIVIDUAL'; individual_basis gives the reason. "
                        "Name, city, state and ZIP are staged as published. No contact names, emails or phone numbers are "
                        "requested from the API."),
        "person_rows_dropped": 0,
        "individual_rows": {"contracts": stats["individual"], "web": sum(r["individual"] for r in pick)},
        "individual_basis_counts": dict(reasons),
        "raw": ("kept under raw/%s/slices/ (gzip JSON lines, in-window rows of every page)" % DATASET) if a.keep_raw
               else "deleted after staging (run with --keep-raw to keep)",
        "gaps": [
            "Includes sole proprietors and individual registrants as published: awards whose recipient is an individual "
            "(a person-shaped name, or USAspending's PII placeholder) are staged with name, city, state and ZIP as "
            "released and flagged individual = 1 (%d rows). Filter individual = 0 for organisations only."
            % stats["individual"],
            "Awards below %s USD obligated to date are not kept (about a million small purchase orders in these "
            "NAICS since FY2022 would otherwise swamp the table); re-run with --min-usd 0 to keep them."
            % format(a.min_usd, ","),
            "pop_end_date is the current end with exercised options only. The ceiling (base_and_all_options), the "
            "potential end date with all options and the last date to order are only on each award's detail record "
            "(GET /api/v2/awards/<id>/), not fetched here for every row; usaspending_awards fetches them for its "
            "largest expiring DoD/DHS/NASA awards.",
            "IDV master vehicles (IDIQs, GWACs, BPAs) are excluded; their orders are in as delivery orders and BPA calls.",
            "The award search's time_period starts at FY2017: an award with no transaction since 30 September 2016 "
            "but a current end inside the window is missed (rare).",
            "DoD publishes contract actions with a 90-day delay, so recent DoD awards and modifications (including "
            "extensions that would move an end date) are missing.",
            "Classified contracts do not appear in USAspending.",
            "Bulk download files (files.usaspending.gov) answered HTTP 403 to this client, so the paged search API is "
            "used; it is throttled at the edge, so the script waits at least %.1f s between calls." % MIN_INTERVAL,
        ],
        "script": "data/public/fetch/%s.py" % DATASET,
    }
    with open(PROV_PATH, "w", encoding="utf-8") as fh:
        json.dump(prov, fh, ensure_ascii=False, indent=1)
        fh.write("\n")
    if not a.keep_raw:
        shutil.rmtree(a.raw_dir, ignore_errors=True)
        log("raw folder deleted")
    print(json.dumps({"contracts": len(out), "gz_bytes": gz_bytes, "upcoming": len(upcoming),
                      "individual": stats["individual"], "distinct_recipient_names": len(names),
                      "web_rows": len(pick), "source_as_of": source_as_of, "newest_last_modified": newest_mod,
                      "publisher_updated": publisher_updated, "requests": _stats}))


if __name__ == "__main__":
    main()
