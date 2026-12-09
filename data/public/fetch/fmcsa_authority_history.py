#!/usr/bin/env python3
"""fmcsa_authority_history: FMCSA operating-authority status changes (Motus), last 18 months, with company names.

Sources (US DOT / FMCSA open data on data.transportation.gov, Socrata, no key, User-Agent "ATL-public-data/1.0",
<= 1 request per second, backoff on 429/5xx)
    1. Motus AuthHist - All With History (yu5v-wbh6): one row per operating-authority status change: docket_number,
       usdot_number, op_auth_type, op_auth_status (Active, Pending, Inactive, Withdrawn), reason (free text),
       status_change_date (YYYYMMDD). Read with $where status_change_date >= the cutoff, $order :id, $limit/$offset.
           https://data.transportation.gov/resource/yu5v-wbh6.csv
    2. Company Census File (az4n-8mr2), looked up by dot_number in batches, for legal_name, dba_name, registered
       (physical) street, city, state, zip, country, phone, business_org_desc, power_units and total_drivers (the
       Motus file carries no names). Email, fax, cell-phone, officer and mailing-address columns are never requested.
           https://data.transportation.gov/resource/az4n-8mr2.csv

Reason text
    The reason column is free text and some rows read 'Withdrawn by <email address>' or 'Withdrawn by <user id>'. It is
    read in memory only, mapped to a neutral category (`action`), and never stored. Administrative rows
    ('Administrative status adjustment', 'Administrative Correction', and reinstatements that only correct a Motus
    system issue) are counted and not staged.

Tables
    events            grants, reinstatements, pending / published applications, voluntary suspensions, withdrawals,
                      dismissals and other neutral status changes
    events_diligence  (flagged, diligence only; never used for lead lists or the web file) involuntary suspensions,
                      inactivations for insurance or process-agent lapses, revocations, out-of-service and bond
                      shortfall changes

People (rule set by the user, 2026-12-09)
    Sole-proprietor carriers are kept under their registered legal names, as FMCSA publishes them; nothing is dropped
    or masked. Column `individual` is 1 when the census business_org_desc says INDIVIDUAL / sole proprietor or the
    legal name reads as a person's name (shared screen sam_fpds_entities.person_name_basis plus the narrow two-word
    supplement used by exim_authorizations), else 0; null when the USDOT number has no census record. Email addresses
    are never requested, and any found inside a kept text field are removed.

Outputs
    stage  <cache>/stage/fmcsa_authority_history/events.jsonl.gz and events_diligence.jsonl.gz
    web    data/public/web/fmcsa_authority_history.json  new for-hire property / household-goods carrier grants in the
           last 90 days (not brokers), newest first, at most 1,000 rows
    prov   data/public/provenance/fmcsa_authority_history.json

Usage
    python3 data/public/fetch/fmcsa_authority_history.py [--raw-dir DIR] [--stage-dir DIR] [--retrieved YYYY-MM-DD]
                                                         [--months 18] [--spacing 1.0] [--keep-raw]
                                                         [--reuse-raw]
    --keep-raw keeps every Motus page and census batch under <cache>/raw/fmcsa_authority_history/; --reuse-raw rebuilds
    the outputs from those saved files without any request (for rule changes).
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
import shutil
import sys
import time
import urllib.error
import urllib.parse
import urllib.request

DATASET = "fmcsa_authority_history"
TITLE = "FMCSA operating-authority status changes (Motus), last 18 months, with census carrier details"
UA = "ATL-public-data/1.0"
HOME = os.path.expanduser("~")
FETCH_DIR = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.abspath(os.path.join(FETCH_DIR, "..", "..", ".."))
CACHE = os.path.join(HOME, "ATL", "public-data-cache")
DEFAULT_RAW = os.path.join(CACHE, "raw", DATASET)
DEFAULT_STAGE = os.path.join(CACHE, "stage", DATASET)
FAA_AIRCRAFT = os.path.join(CACHE, "stage", "faa_registry", "aircraft.jsonl.gz")
WEB_PATH = os.path.join(REPO, "data", "public", "web", DATASET + ".json")
PROV_PATH = os.path.join(REPO, "data", "public", "provenance", DATASET + ".json")

HOST = "https://data.transportation.gov"
MOTUS = "yu5v-wbh6"
CENSUS = "az4n-8mr2"
LANDING = HOST + "/d/" + MOTUS
PAGE = 50000
LOOKUP_CHUNK = 400
WEB_DAYS = 90
WEB_MAX = 1000
MOTUS_COLS = ["docket_number", "usdot_number", "op_auth_type", "op_auth_status", "reason", "status_change_date"]
CENSUS_COLS = ["dot_number", "legal_name", "dba_name", "phy_street", "phy_city", "phy_state", "phy_zip", "phy_country",
               "phone", "business_org_desc", "power_units", "total_drivers"]
EMAIL_RX = re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+")
PERSON_ORG = ("INDIVIDUAL", "SOLE PROPRIETOR", "SOLE PROPRIETORSHIP")
# web file: for-hire freight carriers (property and household goods, US or Mexico-domiciled); brokers, freight
# forwarders, passenger carriers, private and 'Enterprise' authorities are left out
WEB_TYPES = {
    "Motor Carrier of Property (Except Household Goods)",
    "Motor Carrier of Household Goods",
    "Mexico Domiciled Motor Carrier of Property (Except Household Goods)",
    "Mexico Domiciled Motor Carrier of Household Goods",
}

sys.path.insert(0, FETCH_DIR)
import sam_fpds_entities as sfe  # noqa: E402  (shared person screen; standard library only)


def log(msg):
    print("[%s %s] %s" % (DATASET, time.strftime("%H:%M:%S"), msg), file=sys.stderr, flush=True)


class Client:
    def __init__(self, spacing):
        self.spacing, self.last, self.calls = spacing, 0.0, 0

    def get(self, url):
        for attempt in range(8):
            wait = self.last + self.spacing - time.time()
            if wait > 0:
                time.sleep(wait)
            self.last = time.time()
            self.calls += 1
            try:
                req = urllib.request.Request(url, headers={"User-Agent": UA})
                with urllib.request.urlopen(req, timeout=600) as r:
                    return r.read()
            except urllib.error.HTTPError as e:
                if e.code in (403, 429) or e.code >= 500:
                    log("HTTP %s, backing off (%d)" % (e.code, attempt + 1))
                    time.sleep(15 * (attempt + 1))
                    continue
                raise SystemExit("HTTP %s for %s" % (e.code, url[:200]))
            except Exception as e:  # noqa: BLE001
                log("network error %r, retry %d" % (str(e)[:120], attempt + 1))
                time.sleep(15 * (attempt + 1))
        raise SystemExit("gave up after retries: " + url[:200])


def url_for(ds, params, fmt="csv"):
    return "%s/resource/%s.%s?%s" % (HOST, ds, fmt, urllib.parse.urlencode(params, quote_via=urllib.parse.quote))


def rows_of(body):
    return list(csv.DictReader(io.StringIO(body.decode("utf-8-sig"), newline="")))


def view_meta(cl, ds):
    v = json.loads(cl.get("%s/api/views/%s.json" % (HOST, ds)))
    ts = v.get("rowsUpdatedAt")
    return {"name": v.get("name"), "license": v.get("license"),
            "rows_updated": dt.datetime.utcfromtimestamp(ts).date().isoformat() if ts else None}


def categorize(reason):
    """(action, diligence) for a free-text reason; action 'admin' rows are not staged. The text is never stored."""
    u = re.sub(r"\s+", " ", (reason or "").strip().upper())
    if not u:
        return "unspecified", False
    if "MOTUS ISSUE" in u or u.startswith("ADMINISTRATIVE"):
        return "admin", False
    if u == "GRANTED":
        return "granted", False
    if u.startswith("REINSTATED"):
        return "reinstated", False
    if u in ("INITIAL STATUS", "PENDING"):
        return "application_pending", False
    if u.startswith("PUBLISHED TO FMCSA REGISTER"):
        return "application_published", False
    if u == "VOLUNTARY SUSPENSION":
        return "voluntary_suspension", False
    if u.startswith("WITHDRAWN"):
        return "withdrawn", False
    if u == "DISMISSED":
        return "dismissed", False
    if u == "ETA EXPIRED":
        return "temporary_authority_expired", False
    if u.startswith("BOND/TRUST FUND RESTORED"):
        return "bond_restored", False
    if u.startswith("INVOLUNTARY SUSPENSION"):
        if "FILING CANCELLATION" in u:
            return "involuntary_suspension_filings", True
        if "INSURANCE" in u:
            return "involuntary_suspension_insurance", True
        if "BOC-3" in u:
            return "involuntary_suspension_process_agent", True
        return "involuntary_suspension", True
    if u.startswith("INACTIVATED"):
        if "INSURANCE" in u:
            return "inactivated_insurance", True
        if "BOC-3" in u:
            return "inactivated_process_agent", True
        return "inactivated", True
    if u == "REVOKED":
        return "revoked", True
    if u == "DISCONTINUED REVOCATION":
        return "revocation_discontinued", True
    if u == "OUT OF SERVICE":
        return "out_of_service", True
    if u.startswith("BOND/TRUST FUND BELOW"):
        return "bond_below_minimum", True
    if u == "ELIGIBLE FOR REINSTATEMENT":
        return "eligible_for_reinstatement", True
    return "other", False


def authority_class(t):
    u = (t or "").upper()
    hhg = "HOUSEHOLD GOODS" in u and "EXCEPT HOUSEHOLD" not in u
    if u.startswith("BROKER"):
        return "broker_hhg" if hhg else "broker_property"
    if u.startswith("FREIGHT FORWARDER"):
        return "freight_forwarder_hhg" if hhg else "freight_forwarder_property"
    pre = "mexico_" if u.startswith("MEXICO") else ("enterprise_" if u.startswith("ENTERPRISE") else "")
    if "PRIVATE" in u:
        return pre + "private_carrier"
    if "PASSENGER" in u:
        return pre + "carrier_passengers"
    return pre + ("carrier_hhg" if hhg else "carrier_property")


def person_basis(name, given, surnames):
    """Shared screen sam_fpds_entities.person_name_basis, then the narrow two-word supplement used by
    exim_authorizations ('Surname, Given' or two words that are both common given names or surnames)."""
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


def s(v):
    v = re.sub(r"\s+", " ", (v or "")).strip()
    return v or None


def ymd(v):
    v = (v or "").strip()
    if re.match(r"^\d{8}$", v):
        try:
            return dt.date(int(v[:4]), int(v[4:6]), int(v[6:8])).isoformat()
        except ValueError:
            return None
    return None


def intval(v):
    try:
        return int(float(v))
    except (TypeError, ValueError):
        return None


def write_jsonl(path, rows):
    with gzip.open(path, "wt", encoding="utf-8") as g:
        for r in rows:
            g.write(json.dumps(r, ensure_ascii=False, separators=(",", ":")) + "\n")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--raw-dir", default=DEFAULT_RAW)
    ap.add_argument("--stage-dir", default=DEFAULT_STAGE)
    ap.add_argument("--retrieved", default=dt.date.today().isoformat())
    ap.add_argument("--months", type=int, default=18)
    ap.add_argument("--spacing", type=float, default=1.0, help="seconds between requests (>= 0.5)")
    ap.add_argument("--keep-raw", action="store_true")
    ap.add_argument("--reuse-raw", action="store_true", help="rebuild from pages saved by an earlier --keep-raw run")
    a = ap.parse_args()
    if a.reuse_raw:
        a.keep_raw = True
    os.makedirs(a.raw_dir, exist_ok=True)
    os.makedirs(a.stage_dir, exist_ok=True)
    cl = Client(max(0.5, a.spacing))

    def fetch(name, url):
        """Body for url; saved as <raw>/name with --keep-raw, read back from there with --reuse-raw."""
        path = os.path.join(a.raw_dir, name)
        if a.reuse_raw:
            if not os.path.exists(path):
                raise SystemExit("--reuse-raw: %s missing; run once with --keep-raw" % path)
            with open(path, "rb") as f:
                return f.read()
        body = cl.get(url)
        if a.keep_raw:
            with open(path, "wb") as f:
                f.write(body)
        return body
    today = dt.date.fromisoformat(a.retrieved)
    cutoff = today - dt.timedelta(days=round(a.months * 365.25 / 12))
    where = "status_change_date >= '%s'" % cutoff.strftime("%Y%m%d")

    given, surnames = sfe.load_given_names(FAA_AIRCRAFT)
    log("person screen: %d given names, %d surnames" % (len(given), len(surnames)))
    if a.reuse_raw:
        with open(os.path.join(a.raw_dir, "meta.json")) as f:
            saved = json.load(f)
        meta, total = saved["meta"], saved["total"]
    else:
        meta = {ds: view_meta(cl, ds) for ds in (MOTUS, CENSUS)}
        total = int(json.loads(cl.get(url_for(MOTUS, {"$select": "count(*)", "$where": where}, "json")))[0]["count"])
        if a.keep_raw:
            with open(os.path.join(a.raw_dir, "meta.json"), "w") as f:
                json.dump({"meta": meta, "total": total, "where": where}, f)
    log("meta %s" % meta)
    log("Motus rows since %s: %d" % (cutoff, total))

    # ---- 1. Motus status changes
    stats = collections.Counter()
    actions = collections.Counter()
    h = hashlib.sha256()
    motus_bytes = 0
    first_url = None
    events = []
    max_date = None
    offset = 0
    while True:
        url = url_for(MOTUS, {"$select": ",".join(MOTUS_COLS), "$where": where, "$order": ":id",
                              "$limit": PAGE, "$offset": offset})
        first_url = first_url or url
        body = fetch("motus_p%03d.csv" % (offset // PAGE + 1), url)
        h.update(body)
        motus_bytes += len(body)
        page = rows_of(body)
        for r in page:
            stats["motus_rows"] += 1
            d = ymd(r.get("status_change_date"))
            if d and (max_date is None or d > max_date):
                max_date = d
            act, dil = categorize(r.get("reason"))
            actions[act] += 1
            if act == "admin":
                stats["admin_not_staged"] += 1
                continue
            dot = re.sub(r"\D", "", r.get("usdot_number") or "").lstrip("0")
            if not dot:
                stats["no_usdot"] += 1
                continue
            docket = s(r.get("docket_number"))
            atype = s(r.get("op_auth_type"))
            events.append({"dot": dot, "docket": docket, "type": atype, "status": s(r.get("op_auth_status")),
                           "action": act, "diligence": dil, "date": d})
        log("Motus page at offset %d: %d rows (total %d)" % (offset, len(page), stats["motus_rows"]))
        if len(page) < PAGE:
            break
        offset += PAGE
    if stats["motus_rows"] != total:
        log("NOTE: read %d rows, count said %d" % (stats["motus_rows"], total))

    # ---- 2. census names for every USDOT number
    dots = sorted({e["dot"] for e in events}, key=int)
    log("census lookups for %d USDOT numbers" % len(dots))
    census = {}
    ch = hashlib.sha256()
    census_bytes = 0
    census_first = None
    for i in range(0, len(dots), LOOKUP_CHUNK):
        chunk = dots[i:i + LOOKUP_CHUNK]
        url = url_for(CENSUS, {"$select": ",".join(CENSUS_COLS),
                               "$where": "dot_number in (%s)" % ",".join(chunk),
                               "$limit": LOOKUP_CHUNK * 2})
        census_first = census_first or url
        body = fetch("census_b%04d.csv" % (i // LOOKUP_CHUNK + 1), url)
        ch.update(body)
        census_bytes += len(body)
        for r in rows_of(body):
            d = re.sub(r"\D", "", r.get("dot_number") or "").lstrip("0")
            if d and d not in census:
                census[d] = r
        if (i // LOOKUP_CHUNK) % 25 == 0:
            log("  census %d/%d found %d" % (i + len(chunk), len(dots), len(census)))
    log("census found %d of %d" % (len(census), len(dots)))

    # ---- 3. flag individuals (kept, never dropped or masked) and build rows
    reasons = collections.Counter()
    verdict, individual = {}, {}
    for d in dots:
        c = census.get(d)
        if c is None:
            verdict[d], individual[d] = "no_census_record", None
            continue
        name = s(EMAIL_RX.sub("", c.get("legal_name") or ""))
        if not name or name in ("0", "-"):
            verdict[d], individual[d] = "blank_name", None
            continue
        if (c.get("business_org_desc") or "").strip().upper() in PERSON_ORG:
            verdict[d], individual[d] = "individual", 1
            reasons["census_business_org_individual"] += 1
            continue
        b = person_basis(name, given, surnames)
        if b:
            verdict[d], individual[d] = "individual", 1
            reasons["person_name_" + b] += 1
            continue
        verdict[d], individual[d] = "organisation", 0
    vc = collections.Counter(verdict.values())
    log("USDOT verdicts %s" % dict(vc))

    kept, dil_rows = [], []
    emails_removed = 0
    for e in events:
        c = census.get(e["dot"]) or {}
        dba_raw = c.get("dba_name") or ""
        if EMAIL_RX.search(dba_raw) or EMAIL_RX.search(c.get("legal_name") or ""):
            emails_removed += 1
        dba = s(EMAIL_RX.sub("", dba_raw))
        if dba in ("0", "-"):
            dba = None
        name = s(EMAIL_RX.sub("", c.get("legal_name") or ""))
        if name in ("0", "-"):
            name = None
        z = re.sub(r"\D", "", c.get("phy_zip") or "")
        cls = authority_class(e["type"])
        row = {
            "dot_number": e["dot"],
            "docket_number": e["docket"],
            "mc_number": e["docket"] if (e["docket"] or "").upper().startswith("MC") else None,
            "name": name,
            "dba": dba,
            "individual": individual[e["dot"]],
            "street": s(EMAIL_RX.sub("", c.get("phy_street") or "")),
            "city": s(c.get("phy_city")),
            "state": (s(c.get("phy_state")) or "").upper() or None,
            "zip5": z[:5] if len(z) >= 5 else None,
            "country": s(c.get("phy_country")),
            "phone": s(c.get("phone")),
            "authority_type": e["type"],
            "authority_class": cls,
            "broker": (e["type"] or "").startswith("Broker of Property"),
            "for_hire_freight_carrier": e["type"] in WEB_TYPES,
            "status": e["status"],
            "action": e["action"],
            "action_date": e["date"],
            "power_units": intval(c.get("power_units")),
            "drivers": intval(c.get("total_drivers")),
        }
        if e["diligence"]:
            row["diligence"] = True
            dil_rows.append(row)
        else:
            kept.append(row)
    order = lambda r: (r["action_date"] or "", r["dot_number"], r["authority_type"] or "")  # noqa: E731
    kept.sort(key=order, reverse=True)
    dil_rows.sort(key=order, reverse=True)
    ind_rows = sum(1 for r in kept if r["individual"] == 1)
    ind_dil = sum(1 for r in dil_rows if r["individual"] == 1)
    no_census_rows = sum(1 for r in kept + dil_rows if r["individual"] is None)
    log("events %d (individual %d), diligence %d (individual %d), no census name %d"
        % (len(kept), ind_rows, len(dil_rows), ind_dil, no_census_rows))

    p_ev = os.path.join(a.stage_dir, "events.jsonl.gz")
    p_dil = os.path.join(a.stage_dir, "events_diligence.jsonl.gz")
    write_jsonl(p_ev, kept)
    write_jsonl(p_dil, dil_rows)
    gz_ev, gz_dil = os.path.getsize(p_ev), os.path.getsize(p_dil)

    # ---- web: new for-hire freight carrier grants, last 90 days
    since = (dt.date.fromisoformat(max_date) - dt.timedelta(days=WEB_DAYS)).isoformat() if max_date else None
    cand = [r for r in kept if r["action"] == "granted" and r["for_hire_freight_carrier"] and not r["broker"]
            and r["name"] and r["action_date"] and since and r["action_date"] > since]
    seen, uniq = set(), []
    for r in sorted(cand, key=lambda r: (r["action_date"], r["power_units"] or 0, r["name"] or ""), reverse=True):
        k = (r["dot_number"], r["authority_type"], r["action_date"])
        if k in seen:
            continue
        seen.add(k)
        uniq.append(r)
    pick = uniq[:WEB_MAX]
    web_ind = sum(1 for r in pick if r["individual"] == 1)
    cols = ["action_date", "name", "dba", "individual", "street", "city", "state", "zip5", "phone", "dot_number",
            "mc_number", "authority_type", "power_units", "drivers"]
    web = {
        "dataset": DATASET,
        "title": "New for-hire truck carrier authorities granted by FMCSA, last 90 days (snapshot)",
        "source_url": LANDING,
        "retrieved": a.retrieved,
        "source_as_of": max_date,
        "note": ("Operating authorities granted by FMCSA (Motus status-change file) to for-hire carriers of property or "
                 "household goods, US or Mexico-domiciled, in the 90 days to %s. Brokers, freight forwarders, "
                 "passenger, private and 'Enterprise' authorities are left out. Rule: newest grant first, then larger "
                 "fleets, at most %d rows (%d listed of %d such grants). Legal name, DBA, registered address, phone "
                 "and fleet size come from the FMCSA company census matched on USDOT number, as FMCSA publishes them. "
                 "Sole-proprietor carriers are included under their registered legal names (individual = 1; %d of the "
                 "rows listed). Many grants go to new owner-operators who never haul a load, so treat this as a "
                 "recruiting list, not activity." % (max_date, WEB_MAX, len(pick), len(uniq), web_ind)),
        "cols": cols,
        "rows": [[r[c] for c in cols] for r in pick],
    }
    with open(WEB_PATH, "w", encoding="utf-8") as f:
        json.dump(web, f, ensure_ascii=False, separators=(",", ":"))
    log("web: %d rows, %d bytes" % (len(pick), os.path.getsize(WEB_PATH)))

    act_kept = collections.Counter(r["action"] for r in kept)
    act_dil = collections.Counter(r["action"] for r in dil_rows)
    fields = {
        "dot_number": "USDOT number (usdot_number), leading zeros removed",
        "docket_number": "docket as published (MC, FF or MX prefix)",
        "mc_number": "docket_number when it is an MC docket, else null",
        "name": "carrier legal name from the company census (legal_name), email text removed",
        "dba": "census dba_name as published (null when blank)",
        "individual": "1 when the census business_org_desc is INDIVIDUAL / sole proprietor or the legal name reads "
                      "as a person's name, else 0; null when the USDOT number has no census record",
        "street": "census registered (physical) street address",
        "city": "census physical city", "state": "census physical state (2-letter)",
        "zip5": "first 5 digits of the census physical zip", "country": "census physical country (US, CA, MX)",
        "phone": "census phone as published (the fax, cell-phone and email columns are not requested)",
        "authority_type": "op_auth_type as published",
        "authority_class": "carrier_property, carrier_hhg, carrier_passengers, private_carrier, broker_property, "
                           "broker_hhg, freight_forwarder_property, freight_forwarder_hhg, with prefix mexico_ or "
                           "enterprise_ where the type says so",
        "broker": "true when the authority type is 'Broker of Property (Except Household Goods)'",
        "for_hire_freight_carrier": "true for for-hire carrier authorities of property or household goods (US or "
                                    "Mexico-domiciled)",
        "status": "op_auth_status after the change (Active, Pending, Inactive, Withdrawn)",
        "action": "neutral category of the change derived from the free-text reason (the text itself is not kept)",
        "action_date": "ISO date of the status change (status_change_date)",
        "power_units": "census power units (trucks and tractors), current census value",
        "drivers": "census total drivers, current census value",
    }
    prov = {
        "dataset": DATASET,
        "title": TITLE,
        "publisher": "Federal Motor Carrier Safety Administration (US DOT), via data.transportation.gov",
        "source_url": LANDING,
        "sources": [
            {"url": first_url, "file": "Motus status changes, %d page(s) of SODA2 CSV, parsed in memory" % (
                (stats["motus_rows"] // PAGE) + 1), "dataset_id": MOTUS, "retrieved": a.retrieved,
             "bytes": motus_bytes, "sha256": h.hexdigest(), "rows": stats["motus_rows"],
             "rows_updated": meta[MOTUS]["rows_updated"], "source_as_of": max_date},
            {"url": census_first, "file": "census lookups by dot_number, %d batches of SODA2 CSV" % (
                (len(dots) + LOOKUP_CHUNK - 1) // LOOKUP_CHUNK), "dataset_id": CENSUS, "retrieved": a.retrieved,
             "bytes": census_bytes, "sha256": ch.hexdigest(), "rows": len(census),
             "rows_updated": meta[CENSUS]["rows_updated"], "source_as_of": meta[CENSUS]["rows_updated"]},
        ],
        "source_as_of": max_date,
        "source_as_of_note": "Newest status_change_date in the Motus file (%s); census names and fleet sizes are as of "
                             "the census update %s." % (max_date, meta[CENSUS]["rows_updated"]),
        "licence": ("US Government open data on data.transportation.gov (Socrata licence field: %s); public domain "
                    "(17 U.S.C. 105). No key, login or registration was used." % meta[MOTUS]["license"]),
        "refresh": ("FMCSA updates the Motus file daily. Re-running the script reads the status changes since the "
                    "cutoff (about %d requests of 50,000 rows) and looks up names in batches of %d USDOT numbers "
                    "(about %d requests at 1 per second, 5 to 10 minutes)."
                    % ((stats["motus_rows"] // PAGE) + 2, LOOKUP_CHUNK, (len(dots) + LOOKUP_CHUNK - 1) // LOOKUP_CHUNK)),
        "filters": ("Motus status changes dated %s to %s (%d rows). Not staged: %d administrative rows (status "
                    "adjustments, corrections, Motus system-issue reinstatements). %d rows whose USDOT number has no "
                    "census record and %d with a blank census name are kept with name null. Sole proprietors are kept "
                    "under their registered legal names and flagged individual = 1 (%d event rows, %d diligence rows). "
                    "The free-text reason is mapped to "
                    "`action` and never stored (6,000+ rows read 'Withdrawn by <email or user id>'). Involuntary "
                    "suspensions, inactivations, revocations, out-of-service and bond shortfalls go only to "
                    "events_diligence." % (cutoff.isoformat(), max_date, stats["motus_rows"], stats["admin_not_staged"],
                                           sum(1 for e in events if verdict[e["dot"]] == "no_census_record"),
                                           sum(1 for e in events if verdict[e["dot"]] == "blank_name"),
                                           ind_rows, ind_dil)),
        "tables": {
            "events": {"rows_source": stats["motus_rows"], "rows_kept": len(kept), "gz_bytes": gz_ev,
                       "level": "one row per authority status change (docket, authority type, date)",
                       "actions": dict(act_kept), "fields": fields},
            "events_diligence": {"rows_source": stats["motus_rows"], "rows_kept": len(dil_rows), "gz_bytes": gz_dil,
                                 "flagged": "diligence only: never used for lead lists or the web file",
                                 "level": "one row per authority status change of an enforcement-type category",
                                 "actions": dict(act_dil), "fields": dict(fields, diligence="always true")},
        },
        "keys": ["dot_number", "mc_number", "docket_number", "name", "dba", "street", "city", "state", "zip5", "phone"],
        "counts": {"actions_all_source_rows": dict(actions), "usdot_numbers": len(dots), "usdot_verdicts": dict(vc),
                   "events_individual_1": ind_rows, "diligence_individual_1": ind_dil,
                   "rows_without_census_name": no_census_rows, "web_rows_individual_1": web_ind,
                   "rows_with_email_text_removed": emails_removed, "web_candidates": len(uniq)},
        "person_rule": ("Rule set by the user (2026-12-09): no row is dropped or masked for being an individual. "
                        "Every carrier is kept as FMCSA publishes it (legal name, DBA, registered address, phone). "
                        "individual = 1 when the census business_org_desc is INDIVIDUAL or sole proprietor, or when "
                        "the legal name reads as a person's name under the shared screen "
                        "sam_fpds_entities.person_name_basis plus the narrow two-word supplement used by "
                        "exim_authorizations; else 0. Email addresses are never requested and are removed from any "
                        "kept text field; the reason text (which holds email addresses and user ids) is never stored. "
                        "Fax, cell-phone, email, officer and mailing columns of the census are never requested."),
        "person_rows_dropped": 0,
        "individual_rows": {"events": ind_rows, "events_diligence": ind_dil, "web": web_ind},
        "individual_reasons_by_usdot": dict(reasons),
        "gaps": [
            "Motus starts in 2025; older history sits in the legacy AuthHist file (frozen 2026-05-14) and is not read.",
            "Names, city and fleet size are today's census values, not values at the time of the change.",
            "Includes sole-proprietor carriers under their registered legal names, as published by FMCSA.",
            "Many grants go to new owner-operators that never haul a load.",
            "individual is a flag from business_org_desc and a name test; it misses some individuals and can flag a "
            "company whose name is a person's name.",
            "%d rows have no census record for their USDOT number, so name, address and fleet size are null."
            % sum(1 for e in events if verdict[e["dot"]] == "no_census_record"),
            "Status changes are not trucking activity, and 'Pending' rows are applications that may never be granted.",
            "The web file caps at %d rows, which covers only the newest days of the 90-day window." % WEB_MAX,
        ],
        "script": "data/public/fetch/%s.py" % DATASET,
    }
    with open(PROV_PATH, "w", encoding="utf-8") as f:
        json.dump(prov, f, ensure_ascii=False, indent=1)
        f.write("\n")

    if not a.keep_raw:
        shutil.rmtree(a.raw_dir, ignore_errors=True)
    print(json.dumps({"motus_rows": stats["motus_rows"], "events": len(kept), "diligence": len(dil_rows),
                      "events_individual_1": ind_rows, "diligence_individual_1": ind_dil,
                      "no_census_name": no_census_rows, "web_individual_1": web_ind,
                      "gz": [gz_ev, gz_dil], "web_rows": len(pick),
                      "web_candidates": len(uniq), "source_as_of": max_date, "requests": cl.calls}))


if __name__ == "__main__":
    main()
