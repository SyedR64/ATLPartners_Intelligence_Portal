#!/usr/bin/env python3
"""fedreg_ftz_notices: Foreign-Trade Zones Board notices naming a company's production activity or subzone.

Source (Office of the Federal Register API v1, no key, no login, User-Agent "ATL-public-data/1.0", <= 1 request/s)
    https://www.federalregister.gov/api/v1/documents.json
        conditions[agencies][]=foreign-trade-zones-board, conditions[publication_date][gte]=<today - 5 years>,
        order=newest, per_page=1000 (API maximum), paged with next_page_url.
    Fields read: document_number, title, publication_date, html_url, abstract, type, docket_ids.

Filters
    * Kept: notices whose title holds one of the company-level actions
        'Notification of Proposed Production Activity', 'Authorization of (Limited) Production Activity',
        'Application for Production Authority', 'Application for Subzone' (incl. 'Subzone Expansion'),
        'Application for Expansion of Subzone', 'Approval of Subzone' (Status / Expansion),
        'Approval of Expansion of Subzone',
      and their negatives, kept with negative=true: 'Production Activity Not Authorized', 'Withdrawal of ...',
      'Denial of Subzone ...'. Zone-level notices (grantee designations, Alternative Site Framework reorganizations,
      service-area expansions, new zones) name no company and are dropped (counted).
    * Parsed from the title: ftz_number (zone, from 'Foreign-Trade Zone (FTZ) 26' or 'Subzone 18F'), subzone,
      company `name`, `activity` (the parenthesised products), `city` and `state` (the last 'City, State' segment).
    * Person flag: the shared sam_fpds_entities.person_name_basis on the company name. Every notice is kept as
      published; individual = 1 (reason in individual_basis) when the name reads as a person's.

Outputs
    <stage-dir>/notices.jsonl.gz         one row per kept notice
    data/public/web/fedreg_ftz_notices.json   every kept notice, newest first
    data/public/provenance/fedreg_ftz_notices.json
    <cache>/raw/fedreg_ftz_notices/page_NNN.json.gz   with --keep-raw: each API page as served (gzip)

Usage
    python3 data/public/fetch/fedreg_ftz_notices.py [--stage-dir DIR] [--retrieved YYYY-MM-DD] [--years 5]
        [--keep-raw]
"""
import argparse
import collections
import datetime as dt
import gzip
import json
import os
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request

DATASET = "fedreg_ftz_notices"
UA = "ATL-public-data/1.0"
HOME = os.path.expanduser("~")
FETCH_DIR = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.abspath(os.path.join(FETCH_DIR, "..", "..", ".."))
CACHE = os.path.join(HOME, "ATL", "public-data-cache")
DEFAULT_STAGE = os.path.join(CACHE, "stage", DATASET)
RAW_DIR = os.path.join(CACHE, "raw", DATASET)
FAA_AIRCRAFT = os.path.join(CACHE, "stage", "faa_registry", "aircraft.jsonl.gz")
WEB_PATH = os.path.join(REPO, "data", "public", "web", DATASET + ".json")
PROV_PATH = os.path.join(REPO, "data", "public", "provenance", DATASET + ".json")

API = "https://www.federalregister.gov/api/v1/documents.json"
LANDING = "https://www.federalregister.gov/agencies/foreign-trade-zones-board"
API_DOCS = "https://www.federalregister.gov/developers/documentation/api/v1"
FIELDS = ["document_number", "title", "publication_date", "html_url", "abstract", "type", "docket_ids"]
MIN_GAP_S = 1.0

sys.path.insert(0, FETCH_DIR)
import resolve  # noqa: E402  (imports build_db; standard library only)
import sam_fpds_entities as sfe  # noqa: E402

# (regex, action label, negative) -- first match wins, negatives first
ACTIONS = [
    (r"Production Activity Not Authorized|Not Authorized", "production_not_authorized", True),
    (r"Withdrawal of (?:the )?Notification of Proposed Production Activity", "withdrawal_production_notification",
     True),
    (r"Withdrawal of (?:the )?Application for (?:Expansion of )?Subzone(?: Status| Expansion)?", "withdrawal_subzone",
     True),
    (r"Withdrawal of (?:the )?Application for Production Authority", "withdrawal_production_authority", True),
    (r"Denial of (?:Subzone Status|Production Authority|Subzone)", "denial", True),
    (r"Notification of Proposed Production Activity", "proposed_production", False),
    (r"Authorization of Limited Production Activity", "limited_production_authorized", False),
    (r"Authorization of Production Activity", "production_authorized", False),
    (r"Application for Production Authority", "production_authority_application", False),
    (r"Application for Subzone Expansion|Application for Expansion of Subzone\s*\w*", "subzone_expansion_application",
     False),
    (r"Application for Subzone(?: Status)?", "subzone_application", False),
    (r"Approval of Subzone Expansion|Approval of Expansion of Subzone\s*\w*", "subzone_expansion_approved", False),
    (r"Approval of Subzone Status|Approval of Subzone", "subzone_approved", False),
]
ACTIONS = [(re.compile(rx, re.I), lab, neg) for rx, lab, neg in ACTIONS]
FTZ_RX = re.compile(r"Foreign[- ]Trade Zones?\s*(?:\(FTZ\)\s*)?(?:No\.\s*)?(\d{1,3})\b", re.I)
SUBZONE_RX = re.compile(r"\bSubzone\s+(\d{1,3}[A-Z]{1,2})\b")
ZONE_SEG_RX = re.compile(r"^\s*[;,]?\s*Foreign[- ]Trade Zone\s*(?:\(FTZ\)\s*)?\d{1,3}[^;]*;?", re.I)
STATE_ALT = "|".join(sorted((re.escape(k.title()) for k in resolve.STATE_NAMES), key=len, reverse=True))

_last = [0.0]


def log(msg):
    print("[%s] %s" % (DATASET, msg), file=sys.stderr, flush=True)


def http_json(url, tries=5, timeout=120, raw_path=None):
    """GET JSON with the plain client name, <= 1 request/s, backoff on 429/403/5xx and network errors. With raw_path
    the bytes as served are also written there (gzip)."""
    for i in range(tries):
        wait = MIN_GAP_S - (time.time() - _last[0])
        if wait > 0:
            time.sleep(wait)
        _last[0] = time.time()
        try:
            req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept": "application/json"})
            with urllib.request.urlopen(req, timeout=timeout) as r:
                body = r.read()
            if raw_path:
                with gzip.open(raw_path + ".part", "wb") as g:
                    g.write(body)
                os.replace(raw_path + ".part", raw_path)
            return json.loads(body.decode("utf-8"))
        except urllib.error.HTTPError as e:
            if e.code not in (403, 429) and e.code < 500:
                raise RuntimeError("HTTP %s for %s" % (e.code, url))
            log("HTTP %s (%d/%d)" % (e.code, i + 1, tries))
        except Exception as e:  # noqa: BLE001
            log("GET failed (%d/%d): %s" % (i + 1, tries, e))
        time.sleep(5 * (2 ** i))
    raise RuntimeError("giving up on " + url)


def api_url(since):
    q = [("conditions[agencies][]", "foreign-trade-zones-board"), ("conditions[publication_date][gte]", since),
         ("order", "newest"), ("per_page", "1000")] + [("fields[]", f) for f in FIELDS]
    return API + "?" + urllib.parse.urlencode(q)


def fetch_all(since, raw_dir=None):
    url, out, count, pages = api_url(since), [], None, 0
    while url:
        d = http_json(url, raw_path=os.path.join(raw_dir, "page_%03d.json.gz" % (pages + 1)) if raw_dir else None)
        pages += 1
        if count is None:
            count = d.get("count")
        out.extend(d.get("results") or [])
        url = d.get("next_page_url")
        log("page %d: %d results so far of %s" % (pages, len(out), count))
    return out, count, pages


def state_code(s):
    up = (s or "").strip().upper()
    if up in resolve.STATE_NAMES:
        return resolve.STATE_NAMES[up]
    return up if len(up) == 2 and up in resolve.US_STATES else None


def last_paren(s):
    """(start, end) of the last top-level parenthesised group in s, or None."""
    depth, start, best = 0, None, None
    for i, ch in enumerate(s):
        if ch == "(":
            if depth == 0:
                start = i
            depth += 1
        elif ch == ")" and depth:
            depth -= 1
            if depth == 0:
                best = (start, i + 1)
    return best


def colons_to_semicolons(s):
    """A few titles separate parts with ': '; turn those into '; ' outside parentheses ('(Pharmaceuticals: X)' stays)."""
    out, depth = [], 0
    for i, ch in enumerate(s):
        depth += (ch == "(") - (ch == ")" and depth > 0)
        out.append(";" if ch == ":" and depth == 0 and s[i + 1:i + 2] == " " else ch)
    return "".join(out)


def parse_title(title):
    """-> dict(action, negative, ftz_number, subzone, name, activity, city, state, correction)."""
    t = re.sub(r"\s+", " ", title or "").strip()
    out = {"action": None, "negative": False, "ftz_number": None, "subzone": None, "name": None, "activity": None,
           "city": None, "state": None, "correction": bool(re.search(r";\s*Correction\s*$", t, re.I))}
    t = re.sub(r";\s*Correction\s*$", "", t, flags=re.I)
    hit = None
    for rx, lab, neg in ACTIONS:
        m = rx.search(t)
        if m:
            hit = (m, lab, neg)
            break
    if not hit:
        return None
    m, out["action"], out["negative"] = hit
    z = FTZ_RX.search(t)
    sz = SUBZONE_RX.search(t)
    out["subzone"] = sz.group(1) if sz else None
    out["ftz_number"] = int(z.group(1)) if z else (int(re.match(r"\d+", sz.group(1)).group(0)) if sz else None)
    rest = colons_to_semicolons(t[m.end():])
    rest = ZONE_SEG_RX.sub("", rest, count=1)          # 'Not Authorized; Foreign-Trade Zone (FTZ) 116; ...'
    rest = re.sub(r"^\s*(?:Status|Expansion)\b", "", rest)
    rest = re.sub(r"^\s*\d{1,3}[A-Z]{1,2}\b", "", rest)  # subzone id right after the action
    rest = re.sub(r"[;,]?\s*(?:Opening|Extension|Reopening|Closing) of (?:the )?Comment Period[^;]*", "", rest,
                  flags=re.I)
    rest = rest.strip(" ;,")
    if not rest:
        return out
    segs = [x.strip(" ,") for x in rest.split(";") if x.strip(" ,")]
    body = None
    if len(segs) >= 2:
        lm = re.match(r"^(?P<city>.+?),\s*(?P<state>%s|[A-Z]{2})\.?$" % STATE_ALT, segs[-1])
        if lm and state_code(lm.group("state")):
            out["city"], out["state"] = lm.group("city").strip(), state_code(lm.group("state"))
            segs = segs[:-1]
        body = segs[0]
        if len(segs) >= 2 and segs[1].startswith("("):
            p = last_paren(segs[1])
            if p:
                out["activity"] = segs[1][p[0] + 1:p[1] - 1].strip() or None
    else:
        body = segs[0]
        pp = last_paren(body)
        after = body[pp[1]:] if pp else ""
        lm = re.match(r"^[\s,]*(?P<city>[A-Z].*?),?\s+(?P<state>%s)\.?$" % STATE_ALT, after) if pp else None
        if lm and state_code(lm.group("state")):  # 'Company (Products)[,] City[, City and City], State'
            out["activity"] = body[pp[0] + 1:pp[1] - 1].strip() or None
            out["city"], out["state"] = lm.group("city").strip(" ,"), state_code(lm.group("state"))
            body = body[:pp[0]].strip(" ,")
            segs = [body]
        lm = None if out["state"] else re.match(r"^(?P<body>.*?),\s*(?P<city>[^,()]+?),\s*(?P<state>%s|[A-Z]{2})\.?$" % STATE_ALT, body)
        if lm and state_code(lm.group("state")):
            body, out["city"], out["state"] = lm.group("body"), lm.group("city").strip(), \
                state_code(lm.group("state"))
    if out["state"] is None and len(segs) >= 2:  # 'San Jose and Fremont California', 'Southern New Jersey'
        lm = re.match(r"^(?P<city>.*?)\s*(?P<state>%s)$" % STATE_ALT, segs[-1])
        if lm:
            out["state"] = state_code(lm.group("state"))
            city = lm.group("city").strip(" ,")
            out["city"] = None if city in ("", "Southern", "Northern", "Eastern", "Western", "Central") else city
            if body == segs[-1]:
                body = None
    if body:
        p = last_paren(body)
        if p and body[p[1]:].strip(" ;,") == "":
            if out["activity"] is None:
                out["activity"] = body[p[0] + 1:p[1] - 1].strip() or None
            body = body[:p[0]].strip(" ;,")
    out["name"] = body or None
    return out


def write_jsonl(path, rows):
    with gzip.open(path, "wt", encoding="utf-8") as g:
        for r in rows:
            g.write(json.dumps(r, ensure_ascii=False, separators=(",", ":")) + "\n")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--stage-dir", default=DEFAULT_STAGE)
    ap.add_argument("--retrieved", default=dt.date.today().isoformat(), help="retrieval date (ISO); default today")
    ap.add_argument("--years", type=int, default=5)
    ap.add_argument("--keep-raw", action="store_true",
                    help="keep each API page as served (gzip) under <cache>/raw/%s/" % DATASET)
    a = ap.parse_args()
    if a.keep_raw:
        os.makedirs(RAW_DIR, exist_ok=True)
    os.makedirs(a.stage_dir, exist_ok=True)
    today = dt.date.fromisoformat(a.retrieved)
    since = dt.date(today.year - a.years, today.month, min(today.day, 28)).isoformat()

    given, surnames = sfe.load_given_names(FAA_AIRCRAFT)
    log("person screen: %d given names, %d surnames" % (len(given), len(surnames)))
    results, count, pages = fetch_all(since, RAW_DIR if a.keep_raw else None)
    log("API count %s, %d results in %d pages" % (count, len(results), pages))

    stats = collections.Counter()
    person_reasons = collections.Counter()
    dropped_kinds = collections.Counter()
    rows, seen = [], set()
    for x in results:
        dn = x.get("document_number")
        if dn in seen:
            stats["duplicate"] += 1
            continue
        seen.add(dn)
        title = re.sub(r"\s+", " ", x.get("title") or "").strip()
        p = parse_title(title)
        if p is None:
            stats["zone_level_or_other"] += 1
            k = re.sub(r"\d+[A-Z]?", "#", title.split(";")[1].strip() if ";" in title else title)[:60]
            dropped_kinds[k] += 1
            continue
        basis = None
        if p["name"]:
            basis = sfe.person_name_basis(p["name"], given, surnames)
            if basis:
                stats["individual_rows"] += 1
                person_reasons[basis] += 1
        else:
            stats["no_company_parsed"] += 1
        docket = None
        for d in x.get("docket_ids") or []:
            mm = re.search(r"\b([BS]-\d{1,3}-\d{4})\b", d or "")
            if mm:
                docket = mm.group(1)
                break
        abstract = re.sub(r"\s+", " ", x.get("abstract") or "").strip() or None
        rows.append({
            "document_number": dn,
            "publication_date": x.get("publication_date"),
            "action": p["action"],
            "negative": p["negative"],
            "correction": p["correction"],
            "ftz_number": p["ftz_number"],
            "subzone": p["subzone"],
            "name": p["name"],
            "name_key": resolve.nm(p["name"]) if p["name"] else None,
            "activity": p["activity"],
            "city": p["city"],
            "state": p["state"],
            "docket": docket,
            "title": title,
            "abstract": abstract,
            "html_url": x.get("html_url"),
            "individual": 1 if basis else 0,
            "individual_basis": basis,
        })
        stats["kept"] += 1
        stats["negative"] += p["negative"]
    rows.sort(key=lambda r: (r["publication_date"] or "", r["document_number"] or ""), reverse=True)
    as_of = max(r["publication_date"] for r in rows)
    first = min(r["publication_date"] for r in rows)
    by_action = collections.Counter(r["action"] for r in rows)
    log("kept %d of %d (%s to %s); negatives %d; zone-level/other dropped %d; individual flagged %d; no company %d"
        % (len(rows), len(results), first, as_of, stats["negative"], stats["zone_level_or_other"],
           stats["individual_rows"], stats["no_company_parsed"]))

    stage_path = os.path.join(a.stage_dir, "notices.jsonl.gz")
    write_jsonl(stage_path, rows)
    gz = os.path.getsize(stage_path)

    web = {
        "dataset": DATASET,
        "title": "Foreign-Trade Zones Board notices: company production activity and subzones (snapshot)",
        "source_url": LANDING,
        "retrieved": a.retrieved,
        "source_as_of": as_of,
        "note": ("Federal Register notices of the Foreign-Trade Zones Board that name a company, published %s to %s, "
                 "newest first (%d notices): proposed production activity, authorizations (including limited "
                 "authorizations), subzone applications and approvals, and their withdrawals, denials or "
                 "non-authorizations (negative = true). A proposed-production or subzone notice is a dated sign that "
                 "a named plant imports inputs and ships finished goods from a zone. Company, products (activity), "
                 "city and state are parsed from the title. Zone-level notices (grantee designations, site "
                 "reorganizations) are left out. Snapshot retrieved %s." % (first, as_of, len(rows), a.retrieved)),
        "cols": ["publication_date", "action", "negative", "name", "activity", "city", "state", "ftz_number",
                 "subzone", "html_url", "individual"],
        "rows": [[r["publication_date"], r["action"], r["negative"], r["name"], r["activity"], r["city"], r["state"],
                  r["ftz_number"], r["subzone"], r["html_url"], r["individual"]] for r in rows],
    }
    with open(WEB_PATH, "w", encoding="utf-8") as f:
        json.dump(web, f, ensure_ascii=False, separators=(",", ":"))
    log("web: %d rows, %d bytes" % (len(rows), os.path.getsize(WEB_PATH)))

    prov = {
        "dataset": DATASET,
        "title": "Foreign-Trade Zones Board Federal Register notices naming a company (production activity, "
                 "subzones), last %d years" % a.years,
        "publisher": "U.S. Department of Commerce, Foreign-Trade Zones Board, via the Office of the Federal Register",
        "source_url": API,
        "sources": [{"url": api_url(since), "retrieved": a.retrieved, "api_count": count, "pages": pages,
                     "rows": len(results), "source_as_of": as_of}],
        "api_documentation": API_DOCS,
        "source_as_of": as_of,
        "source_as_of_note": "Newest publication date among the kept notices.",
        "licence": "U.S. Government work, not subject to copyright (17 U.S.C. 105). The Federal Register API is "
                   "public and keyless; no key, login or registration was used.",
        "refresh": "The Board publishes a few notices a week. Re-running the script re-reads the last 5 years (one "
                   "API page, about 1 MB) and rewrites the table; a weekly run is enough.",
        "filters": ("All Foreign-Trade Zones Board documents published %s or later (%d). Kept (%d): titles naming a "
                    "company-level action: proposed production activity, (limited) production authorization, "
                    "production authority applications, subzone applications/approvals and subzone expansions, plus "
                    "their negatives (not authorized, withdrawals, denials: %d, flagged negative=true). Dropped: %d "
                    "zone-level or other notices (grantee designations, Alternative Site Framework reorganizations "
                    "and expansions, new zones). Notices whose company name reads as a person's are kept and "
                    "flagged individual = 1 (%d)."
                    % (since, len(results), len(rows), stats["negative"], stats["zone_level_or_other"],
                       stats["individual_rows"])),
        "tables": {
            "notices": {
                "rows_source": len(results), "rows_kept": len(rows), "gz_bytes": gz,
                "individual_rows": stats["individual_rows"],
                "level": "one row per notice",
                "fields": {
                    "document_number": "Federal Register document number",
                    "publication_date": "ISO date published",
                    "action": "derived from the title: proposed_production, production_authorized, "
                              "limited_production_authorized, production_authority_application, subzone_application, "
                              "subzone_expansion_application, subzone_approved, subzone_expansion_approved, "
                              "production_not_authorized, withdrawal_production_notification, withdrawal_subzone, "
                              "withdrawal_production_authority, denial",
                    "negative": "true for not authorized, withdrawal and denial notices",
                    "correction": "true when the title ends '; Correction'",
                    "ftz_number": "foreign-trade zone number (integer)",
                    "subzone": "subzone id when the title gives one (e.g. 18F)",
                    "name": "company named in the title (organisation)",
                    "name_key": "resolve.nm(name)",
                    "activity": "products / activity in parentheses in the title (e.g. 'Vinyl Flooring')",
                    "city": "plant city (or cities) as written in the title",
                    "state": "2-letter state",
                    "docket": "Board docket (e.g. B-45-2026 or S-12-2026) when the API gives one",
                    "title": "title as published",
                    "abstract": "summary as published, when given",
                    "html_url": "Federal Register page of the notice",
                    "individual": "1 when the company name reads as a person's name under the shared screen "
                                  "sam_fpds_entities.person_name_basis, else 0; the notice and name are kept either way",
                    "individual_basis": "reason for individual = 1 (e.g. initial, given_first), else null",
                },
            },
        },
        "keys": ["name", "name_key", "city", "state"],
        "summary": {"kept": len(rows), "by_action": dict(by_action), "negatives": stats["negative"],
                    "no_company_parsed": stats["no_company_parsed"],
                    "dropped_kinds_top": dropped_kinds.most_common(15)},
        "person_rule": ("Rows are kept and flagged, never dropped or blanked, for being a person (owner decision "
                        "2026-12-09). sam_fpds_entities.person_name_basis (the layer's shared screen) is run on the "
                        "parsed company name; individual = 1 when it reads as a person's name (reason in "
                        "individual_basis), and the notice is staged as published. %d flagged. Filter individual = 0 "
                        "for organisations only." % stats["individual_rows"]),
        "person_rows_dropped": 0,
        "individual_rows": {"notices": stats["individual_rows"]},
        "person_reasons": dict(person_reasons),
        "gaps": [
            "Includes sole proprietors and individual registrants as published: a notice whose company name reads as "
            "a person's name is kept with its name, city and state and flagged individual = 1 (%d rows). The flag is "
            "a name-shape test, so it can miss individuals and flag a firm named after a person; filter "
            "individual = 0 for organisations." % stats["individual_rows"],
            "Company, products and location are parsed from free-text titles whose punctuation varies (semicolons "
            "or commas between parts); a few rows keep part of the location in name or miss the products.",
            "Notices say a company proposes or is authorized to produce in a zone; they give no volumes, values or "
            "inputs in the title (the full text lists foreign-status components and duty rates).",
            "Subzone and production notices cover zone users that apply to the Board; companies using a zone "
            "operator's general-purpose site without production activity do not appear.",
            "No company identifier (EIN, UEI) is published; joins are by name + state.",
        ],
        "script": "data/public/fetch/%s.py" % DATASET,
    }
    with open(PROV_PATH, "w", encoding="utf-8") as f:
        json.dump(prov, f, ensure_ascii=False, indent=1)
        f.write("\n")
    print(json.dumps({"kept": len(rows), "gz_bytes": gz, "source_as_of": as_of, "first": first,
                      "negatives": stats["negative"], "zone_level": stats["zone_level_or_other"],
                      "individual_rows": stats["individual_rows"], "no_company": stats["no_company_parsed"],
                      "by_action": dict(by_action)}))


if __name__ == "__main__":
    main()
