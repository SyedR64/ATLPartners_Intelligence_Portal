#!/usr/bin/env python3
"""usaspending_refueler_awards: federal contract awards for aircraft refuelers and fuel dispensing equipment (FY2024 on).

Source
    USAspending.gov API v2 (U.S. Department of the Treasury, Bureau of the Fiscal Service), https://api.usaspending.gov
    No key or login; generic User-Agent "public-data-fetch/1.0"; one request at a time, at least MIN_INTERVAL s apart, with
    backoff on 403/429/5xx (the API sits behind an Akamai edge that answers 403 to bursts). Endpoints used:
      GET  /api/v2/awards/last_updated/               the publisher's load date
      POST /api/v2/search/spending_by_award_count/    slice sizes
      POST /api/v2/search/spending_by_award/          award rows (prime award summaries), 100 per page
      POST /api/v2/search/spending_by_transaction/    newest transaction action date in the same filters (true as-of)
    Licence: U.S. Government work (17 U.S.C. 105); the API code and data are published as CC0-1.0
    (https://github.com/fedspendingtransparency/usaspending-api).

Filters (the research note's saved filter, widened as the brief asks)
    Award types A-D (BPA call, purchase order, delivery order, definitive contract; IDV master vehicles excluded),
    time_period FY2024 start (2023-10-01) to the retrieval date (USAspending award-search semantics: the award has a
    transaction on or after the start and was signed on or before the end), and either
      * psc_codes 4930 (lubrication and fuel dispensing equipment), every award, or
      * psc_codes 2320 (trucks and truck tractors, wheeled) or 3805 (earth moving and excavating equipment, where SkyMark's
        own refueler orders are often coded) with the API keyword search on 'refuel', 'refueler', 'refuelers',
        'fuel truck' or 'fuel trucks'.
    Awards to a placeholder for many recipients (MULTIPLE RECIPIENTS, ...) are dropped. Awards to individuals and sole
    proprietors are kept as published and flagged: individual = 1 when the recipient name reads as a private person's
    name (shared screen, see person_rule) or is USAspending's placeholder for an individual; individual_basis gives the
    reason. Filter individual = 0 for organisations only.

Outputs
    stage <stage-dir>/awards.jsonl.gz     one row per award (generated_internal_id)
    web   data/public/web/usaspending_refueler_awards.json   newest first (start date, then last modified), with
          an individual column
    prov  data/public/provenance/usaspending_refueler_awards.json
    Raw API rows go to <raw-dir>/<query>.jsonl.gz (gzip JSON lines; resumable) and are deleted at the end unless
    --keep-raw. A finished query file already on disk is re-used without new award requests.

Usage
    python3 data/public/fetch/usaspending_refueler_awards.py [--raw-dir DIR] [--stage-dir DIR] [--retrieved YYYY-MM-DD]
                                                             [--keep-raw]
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

DATASET = "usaspending_refueler_awards"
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

WINDOW_START = "2023-10-01"
AWARD_TYPES = ["A", "B", "C", "D"]
PSC_ALL = ["4930"]
PSC_KEYWORD = ["2320", "3805"]
KEYWORDS = ["refuel", "refueler", "refuelers", "fuel truck", "fuel trucks"]
DESC_RX = re.compile(r"refuel|fuel\s*truck", re.I)
PAGE = 100
MIN_INTERVAL = 1.0
WEB_MAX_BYTES = 1900000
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


def iso(v, max_year):
    """ISO date, or None when missing or impossible (year < 2000 or > max_year)."""
    v = clean(v)
    if not v:
        return None
    try:
        d = dt.date.fromisoformat(v[:10])
    except ValueError:
        return None
    return d.isoformat() if 2000 <= d.year <= max_year else None


def trim(v, n=160):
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


# ------------------------------------------------------------------------------------------------ fetch

def queries(window_end):
    tp = [{"start_date": WINDOW_START, "end_date": window_end}]
    out = [("psc_4930", {"award_type_codes": AWARD_TYPES, "psc_codes": PSC_ALL, "time_period": tp})]
    for kw in KEYWORDS:
        out.append(("kw_" + kw.replace(" ", "_"),
                    {"award_type_codes": AWARD_TYPES, "psc_codes": PSC_KEYWORD, "keywords": [kw], "time_period": tp}))
    return out


def fetch_query(raw_dir, qid, filters):
    out = os.path.join(raw_dir, qid + ".jsonl.gz")
    if os.path.exists(out):
        return out, None
    n_expected = int(request("POST", "search/spending_by_award_count/", {"filters": filters})["results"]["contracts"])
    if n_expected > 50000:
        raise RuntimeError("query %s has %d awards, above the API's 50,000-row paging cap" % (qid, n_expected))
    tmp = out + ".part"
    n = 0
    page = 1
    with gzip.open(tmp, "wt", encoding="utf-8") as fh:
        while True:
            d = request("POST", "search/spending_by_award/", {"filters": filters, "fields": AWARD_FIELDS,
                                                               "sort": "Award Amount", "order": "desc",
                                                               "limit": PAGE, "page": page})
            rows = d.get("results") or []
            for r in rows:
                fh.write(json.dumps(r, separators=(",", ":")) + "\n")
            n += len(rows)
            if len(rows) < PAGE:  # hasNext is not trusted: the API reports false past 10,000 rows
                break
            page += 1
    os.replace(tmp, out)
    log("%s: %d rows (count endpoint %d)" % (qid, n, n_expected))
    return out, n_expected


def newest_action_date(window_end):
    """Newest transaction action date (and its award) across the dataset's filters, from spending_by_transaction."""
    best = None
    for qid, f in queries(window_end):
        d = request("POST", "search/spending_by_transaction/",
                    {"filters": f, "fields": ["Award ID", "Action Date"], "sort": "Action Date", "order": "desc",
                     "limit": 1, "page": 1})
        for r in d.get("results") or []:
            a = (r.get("Action Date") or "")[:10]
            if a and a <= window_end and (best is None or a > best):
                best = a
    return best


# ------------------------------------------------------------------------------------------------ main

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--raw-dir", default=DEFAULT_RAW)
    ap.add_argument("--stage-dir", default=DEFAULT_STAGE)
    ap.add_argument("--retrieved", default=dt.date.today().isoformat())
    ap.add_argument("--keep-raw", action="store_true")
    a = ap.parse_args()
    os.makedirs(a.raw_dir, exist_ok=True)
    os.makedirs(a.stage_dir, exist_ok=True)
    retrieved = a.retrieved
    max_year = int(retrieved[:4]) + 1

    lu = request("GET", "awards/last_updated/").get("last_updated")  # MM/DD/YYYY
    m = re.match(r"(\d{2})/(\d{2})/(\d{4})", lu or "")
    publisher_updated = "%s-%s-%s" % (m.group(3), m.group(1), m.group(2)) if m else None
    log("publisher last_updated %s" % publisher_updated)

    counts = {}
    hits = collections.defaultdict(set)
    rows_by_key = {}
    for qid, f in queries(retrieved):
        path, n_exp = fetch_query(a.raw_dir, qid, f)
        counts[qid] = n_exp
        for r in iter_jsonl(path):
            k = r.get("generated_internal_id")
            if not k:
                continue
            hits[k].add(qid)
            rows_by_key[k] = r
    log("distinct awards: %d" % len(rows_by_key))

    given, surnames = sfe.load_given_names(FAA_AIRCRAFT)
    log("person screen: %d given names, %d surnames" % (len(given), len(surnames)))
    stats = collections.Counter()
    reasons = collections.Counter()
    out = []
    for k, r in rows_by_key.items():
        loc = r.get("Recipient Location") or {}
        name = clean(r.get("Recipient Name"))
        country = clean(loc.get("location_country_code"))
        if (name or "").upper() in PLACEHOLDER_NAMES - {"REDACTED DUE TO PII", "PRIVATE INDIVIDUAL"}:
            stats["placeholder_name"] += 1
            continue
        basis = person_basis(name, country, given, surnames)
        if basis:
            stats["individual"] += 1
            reasons[basis] += 1
        naics = r.get("NAICS") or {}
        psc = r.get("PSC") or {}
        q = sorted(hits[k])
        kws = [x[3:].replace("_", " ") for x in q if x.startswith("kw_")]
        desc = clean(r.get("Description"))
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
            "amount_usd": money(r.get("Award Amount")),
            "start_date": iso(r.get("Start Date"), max_year),
            "pop_end_date": iso(r.get("End Date"), max_year),
            "base_obligation_date": iso(r.get("Base Obligation Date"), max_year),
            "last_modified_date": iso(r.get("Last Modified Date"), max_year),
            "description": trim(desc),
            "match_basis": "psc_4930" if "psc_4930" in hits[k] else "psc_2320_3805_keyword",
            "keywords_matched": kws or None,
            "keyword_in_description": bool(desc and DESC_RX.search(desc)),
            "individual": 1 if basis else 0,
            "individual_basis": basis,
        })
    stats["kept"] = len(out)
    out.sort(key=lambda r: (r["start_date"] or "", r["last_modified_date"] or "", r["award_key"]), reverse=True)
    stage_path = os.path.join(a.stage_dir, "awards.jsonl.gz")
    write_jsonl(stage_path, out)
    gz_bytes = os.path.getsize(stage_path)
    log("stage awards: %d rows, %d bytes gz (individual %d kept and flagged, placeholder %d dropped)"
        % (len(out), gz_bytes, stats["individual"], stats["placeholder_name"]))

    newest_action = newest_action_date(retrieved)
    newest_mod = max((r["last_modified_date"] for r in out if r["last_modified_date"]
                      and r["last_modified_date"] <= retrieved), default=None)
    newest_start = max((r["start_date"] for r in out if r["start_date"] and r["start_date"] <= retrieved), default=None)
    source_as_of = newest_action or newest_mod
    log("newest action %s, newest last-modified %s, newest start %s" % (newest_action, newest_mod, newest_start))

    by_basis = collections.Counter(r["match_basis"] for r in out)
    kw_rows = [r for r in out if r["match_basis"] != "psc_4930"]
    recipients = collections.Counter(r["name"] for r in out)

    # ---- web file: every kept award, newest first, within the size budget
    cols = ["name", "recipient_uei", "city", "state", "award_id", "agency", "sub_agency", "naics", "psc", "amount_usd",
            "start_date", "pop_end_date", "description", "match_basis", "keyword_in_description", "individual"]
    rows = [[r[c] for c in cols] for r in out]
    while True:
        web = {
            "dataset": DATASET,
            "title": "Federal contract awards for aircraft refuelers and fuel dispensing equipment (USAspending.gov snapshot)",
            "source_url": "https://api.usaspending.gov/api/v2/search/spending_by_award/",
            "retrieved": retrieved,
            "source_as_of": source_as_of,
            "note": ("Federal prime contract awards (types A-D; IDV master vehicles excluded) with a transaction from %s "
                     "to %s, under PSC 4930 (lubrication and fuel dispensing equipment; match_basis psc_4930) or under "
                     "PSC 2320 / 3805 and found by the API keyword search for refuel, refueler(s) or fuel truck(s) "
                     "(match_basis psc_2320_3805_keyword; the search also matches recipient names, so every PSC 2320 "
                     "award to a recipient named '... Refuelers' is in; keyword_in_description is true only when the "
                     "description itself mentions refuel or fuel truck). Newest first by period-of-performance start date. %d of %d "
                     "kept awards listed. amount_usd = dollars obligated to date on the award (not the ceiling); "
                     "pop_end_date = current period-of-performance end. Newest transaction action date in these filters: "
                     "%s (DoD publishes contract actions with a 90-day delay, so recent DoD orders are missing). "
                     "Awards to individuals and sole proprietors are included as published and marked individual = 1 "
                     "(filter individual = 0 for organisations only)."
                     % (WINDOW_START, retrieved, len(rows), len(out), source_as_of)),
            "cols": cols,
            "rows": rows,
        }
        blob = json.dumps(web, ensure_ascii=False, separators=(",", ":"))
        if len(blob.encode()) <= WEB_MAX_BYTES:
            break
        rows = rows[:int(len(rows) * 0.9)]
    with open(WEB_PATH, "w", encoding="utf-8") as fh:
        fh.write(blob)
    log("web: %d rows, %d bytes" % (len(rows), os.path.getsize(WEB_PATH)))

    prov = {
        "dataset": DATASET,
        "title": "USAspending federal contract awards for aircraft refuelers and fuel dispensing equipment (FY2024 to date)",
        "publisher": "U.S. Department of the Treasury, Bureau of the Fiscal Service (USAspending.gov); contract data from FPDS-NG",
        "source_url": "https://api.usaspending.gov/api/v2/search/spending_by_award/",
        "sources": [
            {"url": "https://api.usaspending.gov/api/v2/search/spending_by_award/", "retrieved": retrieved,
             "method": "POST, paged 100 rows, one query per filter below; count checked on spending_by_award_count",
             "source_as_of": source_as_of},
            {"url": "https://api.usaspending.gov/api/v2/search/spending_by_transaction/", "retrieved": retrieved,
             "method": "POST, same filters, sorted by Action Date descending, 1 row: newest action date",
             "source_as_of": newest_action},
            {"url": "https://api.usaspending.gov/api/v2/awards/last_updated/", "retrieved": retrieved,
             "method": "GET: the publisher's last load date", "source_as_of": publisher_updated},
        ],
        "requests": dict(_stats),
        "source_as_of": source_as_of,
        "source_as_of_note": ("Newest transaction action date (on or before the retrieval date) among awards in these "
                              "filters, from spending_by_transaction. Newest award Last Modified Date: %s; newest "
                              "period-of-performance start: %s; USAspending's own last load date: %s. DoD contract "
                              "actions are published with a 90-day delay." % (newest_mod, newest_start, publisher_updated)),
        "licence": "U.S. Government work, not subject to copyright (17 U.S.C. 105); USAspending code and data are "
                   "published as CC0-1.0 (https://github.com/fedspendingtransparency/usaspending-api). No key, login "
                   "or registration was used.",
        "refresh": "USAspending loads FPDS contract data daily (DoD with a 90-day publication delay). A scheduled "
                   "refresh re-runs this script (about %d requests, under a minute of API time)." % _stats["requests"],
        "filters": ("Award types A, B, C, D (BPA call, purchase order, delivery order, definitive contract; IDV master "
                    "vehicles excluded); USAspending award-search time_period %s to the retrieval date (an award is in "
                    "when it has a transaction on or after the start and was signed on or before the end). Kept: every "
                    "award under PSC 4930, plus awards under PSC 2320 or 3805 found by the API keyword search (each of "
                    "%s run separately and unioned; the API matches the keyword in the description and other text "
                    "fields, so keyword_in_description says whether the description itself mentions it). Dropped: %d "
                    "placeholder recipient names (MULTIPLE RECIPIENTS and the like). Awards to individuals are kept and "
                    "flagged (%d rows, see person_rule)."
                    % (WINDOW_START, ", ".join("'%s'" % k for k in KEYWORDS), stats["placeholder_name"],
                       stats["individual"])),
        "query_counts": counts,
        "tables": {
            "awards": {
                "rows_source": len(rows_by_key), "rows_kept": len(out), "gz_bytes": gz_bytes,
                "individual_rows": stats["individual"],
                "level": "one row per prime award (generated_internal_id)",
                "by_match_basis": dict(by_basis),
                "fields": {
                    "award_key": "USAspending generated_internal_id (CONT_AWD_<piid>_<agency>_<parent piid>_<parent agency>); primary key",
                    "award_id": "PIID: contract or order number (Award ID)",
                    "name": "recipient name as published (Recipient Name)",
                    "recipient_uei": "recipient SAM Unique Entity ID",
                    "recipient_hash": "USAspending recipient id (hash)",
                    "city": "recipient city", "state": "recipient state (2-letter)", "zip5": "recipient ZIP5",
                    "country": "recipient country code as published (e.g. USA)",
                    "agency": "awarding toptier agency", "sub_agency": "awarding sub-tier agency (the buyer, e.g. Federal Acquisition Service)",
                    "naics": "NAICS code (6-digit)", "naics_desc": "NAICS description",
                    "psc": "product/service code", "psc_desc": "PSC description",
                    "vehicle_type": "Contract Award Type (DELIVERY ORDER, PURCHASE ORDER, DEFINITIVE CONTRACT, BPA CALL)",
                    "amount_usd": "Award Amount: total dollars obligated to date (USD), not the ceiling",
                    "start_date": "period of performance start (Start Date)",
                    "pop_end_date": "current period of performance end (End Date), exercised options only",
                    "base_obligation_date": "date of the base award obligation",
                    "last_modified_date": "USAspending Last Modified Date (date part)",
                    "description": "award description as published, trimmed to 160 characters",
                    "match_basis": "psc_4930, or psc_2320_3805_keyword (PSC 2320/3805 found by keyword)",
                    "keywords_matched": "the keywords whose API search returned the award (null for PSC 4930 only)",
                    "keyword_in_description": "true when the description itself mentions refuel or fuel truck",
                    "individual": "1 when the recipient is an individual or sole proprietor (person_rule), else 0; the row is kept as published",
                    "individual_basis": "reason individual is 1 (usaspending_placeholder_individual, initial, given_name, given_first, surname_comma_given, two_name_words); null otherwise",
                },
            },
        },
        "keys": ["recipient_uei", "name", "city", "state", "zip5", "award_id", "award_key"],
        "summary": {"awards": len(out), "psc_4930": by_basis.get("psc_4930", 0),
                    "keyword_awards": len(kw_rows),
                    "keyword_awards_with_description_match": sum(1 for r in kw_rows if r["keyword_in_description"]),
                    "distinct_recipient_names": len(recipients), "web_rows": len(rows),
                    "top_recipients_by_awards": recipients.most_common(10)},
        "person_rule": ("Rows are kept and flagged, never dropped or blanked: individual = 1 when the recipient name "
                        "reads as a private person's name under the shared screen sam_fpds_entities.person_name_basis "
                        "(letters only, 2-4 words, no business word, and a middle initial or common given name/surname "
                        "counted from the FAA registry's individual registrants) plus the exim_authorizations two-word "
                        "supplement, tested on US or blank-country recipients, or when the name is USAspending's "
                        "placeholder 'REDACTED DUE TO PII' or 'PRIVATE INDIVIDUAL'; individual_basis gives the reason. "
                        "Name, city, state and ZIP are staged as published. No contact names, emails or phone numbers are "
                        "requested from the API."),
        "person_rows_dropped": 0,
        "individual_rows": {"awards": stats["individual"], "web": sum(1 for r in rows if r[-1])},
        "individual_basis_counts": dict(reasons),
        "raw": ("kept under raw/%s/ (one gzip JSON lines file per query)" % DATASET) if a.keep_raw
               else "deleted after staging (run with --keep-raw to keep)",
        "gaps": [
            "Includes sole proprietors and individual registrants as published: awards whose recipient is an individual "
            "(a person-shaped name, or USAspending's PII placeholder) are staged with name, city, state and ZIP as "
            "released and flagged individual = 1 (%d rows). Filter individual = 0 for organisations only."
            % stats["individual"],
            "PSC 4930 is fuel dispensing and lubrication equipment of every kind (pumps, nozzles, hose reels, fuel "
            "dispensers, some refueling trucks); it is not limited to aircraft refuelers. Use match_basis and the "
            "description to separate refuelers.",
            "The API keyword search also matches recipient names, so every PSC 2320/3805 award to SkyMark Refuelers "
            "LLC is returned (including e.g. septic pump trucks); keyword_in_description separates awards whose "
            "description mentions refuel or fuel truck.",
            "The keyword leg depends on the API's text search; refueler orders coded under other PSCs (e.g. 2330 "
            "trailers or 4930 itself) or described without the word 'refuel' or 'fuel truck' are missed.",
            "amount_usd is obligations to date; unit counts appear only in some descriptions (e.g. '100EA 6000GALLON "
            "REFUELERS') and are not parsed.",
            "DoD publishes contract actions with a 90-day delay, so DoD orders of the last quarter are incomplete.",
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
    print(json.dumps({"awards": len(out), "gz_bytes": gz_bytes, "by_basis": dict(by_basis),
                      "individual": stats["individual"], "distinct_recipients": len(recipients),
                      "web_rows": len(rows), "source_as_of": source_as_of, "newest_last_modified": newest_mod,
                      "publisher_updated": publisher_updated, "requests": _stats}))


if __name__ == "__main__":
    main()
