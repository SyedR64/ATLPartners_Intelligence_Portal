#!/usr/bin/env python3
"""fmcsa_all_carriers: every active interstate property motor carrier with 3+ power units, plus every USDOT number
the layer already resolved, with operating-authority status and first authority grant date.

Sources (publisher: Federal Motor Carrier Safety Administration, on data.transportation.gov, Socrata SODA2 API,
CSV via the /resource/ path; no key, token or login used):
  * az4n-8mr2  "Company Census File" (MCMIS census, updated daily)          https://data.transportation.gov/d/az4n-8mr2
  * 6eyk-hxee  "Carrier - All With History" (legacy operating authority: common / contract / broker status per docket;
               publisher: "last refreshed on 05/14/2026 and will no longer be updated")
                                                                            https://data.transportation.gov/d/6eyk-hxee
  * 9mw4-x3tu  "AuthHist - All With History" (legacy authority actions with served dates; same 05/14/2026 freeze)
                                                                            https://data.transportation.gov/d/9mw4-x3tu
  * inys-ebih  "Motus Carrier - All With History" (current Motus authority file, updated daily; only active and
               pending authority rows are read, to give a current status next to the frozen legacy one)
                                                                            https://data.transportation.gov/d/inys-ebih

Rows kept (table carriers, one row per USDOT number):
  * scope filter (server side, SoQL): census status_code='A' AND carrier_operation='A' (interstate) AND classdef
    contains AUTHORIZED FOR HIRE, EXEMPT FOR HIRE or PRIVATE PROPERTY AND power_units >= 3; then passenger operators
    (more buses than trucks, or passengers the only cargo flagged) are left out locally;
  * plus every USDOT number in <cache>/entity_keys.json.gz (any census status), fetched with dot_number IN (...) lookups;
  * minus rows with a blank or redacted legal name (placeholders).
Sole proprietors and individual registrants are kept as published (name, dba, street) and flagged: individual = 1 when
the census marks business_org_desc INDIVIDUAL (or sole proprietor), else when the legal name reads as a person's name
(shared screen sam_fpds_entities.person_name_basis); individual_basis holds the reason. Lists can be narrowed to
organisations with individual = 0.
Census columns company_officer_1/2, phone, cell_phone, fax, email_address, the authority files' bus_telno / fax /
mail_telno columns and dun_bradstreet_no are never requested.

Outputs:
  stage : <cache>/stage/fmcsa_all_carriers/carriers.jsonl.gz
  web   : data/public/web/fmcsa_all_carriers.json
  prov  : data/public/provenance/fmcsa_all_carriers.json
  raw   : <cache>/raw/fmcsa_all_carriers/ holds each CSV page only while it is parsed (deleted at once unless
          --keep-raw, which leaves every page under raw/); sample/ keeps the first page of each pull truncated to
          50 lines.

Usage: python3 data/public/fetch/fmcsa_all_carriers.py [--keep-raw] [--spacing SECONDS]
Python 3.9 standard library only. Requests are spaced >= 2 s apart (<= 0.5 req/s) and back off on throttling.
"""
import argparse
import collections
import csv
import datetime
import gzip
import hashlib
import io
import json
import os
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request

DS = "fmcsa_all_carriers"
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import resolve  # noqa: E402  (imports build_db, which is fine)
import sam_fpds_entities as sfe  # noqa: E402

HOME = os.path.expanduser("~")
CACHE = os.path.join(HOME, "ATL", "public-data-cache")
RAW = os.path.join(CACHE, "raw", DS)
STAGE = os.path.join(CACHE, "stage", DS)
ENTITY_KEYS = os.path.join(CACHE, "entity_keys.json.gz")
FAA_AIRCRAFT = os.path.join(CACHE, "stage", "faa_registry", "aircraft.jsonl.gz")
REPO = os.path.abspath(os.path.join(HERE, "..", "..", ".."))
WEB_OUT = os.path.join(REPO, "data", "public", "web", DS + ".json")
PROV_OUT = os.path.join(REPO, "data", "public", "provenance", DS + ".json")

HOST = "https://data.transportation.gov"
UA = "public-data-fetch/1.0"
PAGE = 50000
LOOKUP_CHUNK = 300
RETRIEVED = datetime.date.today().isoformat()
LEGACY_FROZEN = "2026-05-14"  # 6eyk-hxee and 9mw4-x3tu descriptions: "last refreshed on 05/14/2026"
WEB_TOP = 2000

CENSUS, LEGACY, AUTHHIST, MOTUS = "az4n-8mr2", "6eyk-hxee", "9mw4-x3tu", "inys-ebih"

CRGO = ["genfreight", "household", "metalsheet", "motoveh", "drivetow", "logpole", "bldgmat", "mobilehome",
        "machlrg", "produce", "liqgas", "intermodal", "passengers", "oilfield", "livestock", "grainfeed",
        "coalcoke", "meat", "garbage", "usmail", "chem", "drybulk", "coldfood", "beverages", "paperprod",
        "utility", "farmsupp", "construct", "waterwell", "cargoothr"]
CENSUS_COLS = (["dot_number", "legal_name", "dba_name", "status_code", "carrier_operation", "classdef", "carship",
                "business_org_desc", "hm_ind", "power_units", "truck_units", "bus_units", "total_drivers", "total_cdl",
                "mcs150_date", "mcs150_mileage", "mcs150_mileage_year", "add_date", "phy_street", "phy_city",
                "phy_state", "phy_zip", "phy_country", "docket1prefix", "docket1", "docket1_status_code",
                "docket2prefix", "docket2", "docket2_status_code", "docket3prefix", "docket3", "docket3_status_code"]
               + ["crgo_" + c for c in CRGO])
SCOPE_WHERE = ("status_code='A' AND carrier_operation='A' AND (classdef like '%AUTHORIZED FOR HIRE%' OR "
               "classdef like '%EXEMPT FOR HIRE%' OR classdef like '%PRIVATE PROPERTY%') AND power_units::number >= 3")
LEGACY_COLS = ["docket_number", "dot_number", "common_stat", "contract_stat", "broker_stat", "common_app_pend",
               "contract_app_pend", "broker_app_pend", "property_chk", "hhg_chk", "passenger_chk", "private_auth_chk"]
LEGACY_WHERE = "dot_number != '00000000'"
AUTHHIST_COLS = ["dot_number", "mod_col_1", "orig_served_date"]
AUTHHIST_WHERE = "original_action_desc='GRANTED' AND dot_number != '00000000' AND orig_served_date IS NOT NULL"
MOTUS_COLS = ["usdot_number", "op_auth_type", "op_auth_status"]
MOTUS_WHERE = "op_auth_status in ('Active','Pending')"

CARSHIP = {"C": "carrier", "S": "shipper", "B": "broker", "R": "registrant", "F": "freight_forwarder",
           "I": "intermodal_equipment_provider", "T": "cargo_tank"}
OPERATION = {"A": "interstate", "B": "intrastate_hazmat", "C": "intrastate_non_hazmat"}
STAT = {"A": "active", "I": "inactive", "N": "none"}
STAT_RANK = {"active": 2, "inactive": 1, "none": 0}


def log(*a):
    print(time.strftime("%H:%M:%S"), *a, flush=True)


# ---------------------------------------------------------------- HTTP
class Client:
    def __init__(self, spacing):
        self.spacing = spacing
        self.last = 0.0
        self.calls = 0

    def get(self, url):
        for attempt in range(10):
            wait = self.last + self.spacing - time.time()
            if wait > 0:
                time.sleep(wait)
            self.last = time.time()
            self.calls += 1
            req = urllib.request.Request(url, headers={"User-Agent": UA})
            try:
                with urllib.request.urlopen(req, timeout=900) as r:
                    body, status = r.read(), r.status
            except urllib.error.HTTPError as e:
                body, status = e.read(), e.code
            except Exception as e:  # network hiccup
                log("  network error", repr(e)[:200], "retry", attempt + 1)
                time.sleep(15 * (attempt + 1))
                continue
            low = body[:400].lower()
            if status == 429 or b"too-many-requests" in low or b"too many requests" in low:
                log("  throttled, backing off", 15 * (attempt + 1), "s")
                time.sleep(15 * (attempt + 1))
                continue
            if status >= 500:
                log("  server error", status, "retry")
                time.sleep(20 * (attempt + 1))
                continue
            if status != 200:
                raise RuntimeError("HTTP %s for %s: %s" % (status, url, body[:300]))
            return body
        raise RuntimeError("gave up after retries: " + url)


def url_for(ds, params, fmt="csv"):
    return "%s/resource/%s.%s?%s" % (HOST, ds, fmt, urllib.parse.urlencode(params, quote_via=urllib.parse.quote))


def count(cl, ds, where=None):
    p = {"$select": "count(*)"}
    if where:
        p["$where"] = where
    return int(json.loads(cl.get(url_for(ds, p, "json")))[0]["count"])


def view_meta(cl, ds):
    v = json.loads(cl.get("%s/api/views/%s.json" % (HOST, ds)))
    ts = v.get("rowsUpdatedAt")
    return {"name": v.get("name"),
            "rows_updated": datetime.datetime.utcfromtimestamp(ts).date().isoformat() if ts else None,
            "license": v.get("license"),
            "rights": ((v.get("metadata") or {}).get("custom_fields") or {}).get("Common Core 3", {}).get("Rights"),
            "description": (v.get("description") or "")[:600]}


class Pull:
    """One logical download (several CSV pages): running sha256, bytes, rows, first URL."""

    def __init__(self, tag, ds, keep_raw):
        self.tag, self.ds, self.keep = tag, ds, keep_raw
        self.h = hashlib.sha256()
        self.bytes = self.rows = self.pages = 0
        self.first_url = None

    def page(self, cl, url):
        self.first_url = self.first_url or url
        body = cl.get(url)
        self.pages += 1
        self.h.update(body)
        self.bytes += len(body)
        path = os.path.join(RAW, "%s_p%03d.csv" % (self.tag, self.pages))
        with open(path, "wb") as f:  # raw page exists on disk only while parsed
            f.write(body)
        if self.pages == 1:
            os.makedirs(os.path.join(RAW, "sample"), exist_ok=True)
            with open(os.path.join(RAW, "sample", self.tag + "_head50.csv"), "wb") as f:
                f.write(b"\n".join(body.split(b"\n")[:50]) + b"\n")
        rows = list(csv.DictReader(io.StringIO(body.decode("utf-8-sig"))))
        if not self.keep:
            os.remove(path)
        self.rows += len(rows)
        return rows

    def source(self, retrieved_as_of):
        return {"url": self.first_url, "file": "%s_p*.csv (%d page%s of SODA2 CSV, parsed while streaming)"
                % (self.tag, self.pages, "s" * (self.pages != 1)), "retrieved": RETRIEVED, "bytes": self.bytes,
                "sha256": self.h.hexdigest(), "source_as_of": retrieved_as_of, "dataset_id": self.ds,
                "rows_read": self.rows}


def paged(cl, pull, select, where, order=":id"):
    off = 0
    while True:
        rows = pull.page(cl, url_for(pull.ds, {"$select": ",".join(select), "$where": where, "$order": order,
                                               "$limit": PAGE, "$offset": off}))
        log("  %s page %d rows %d total %d" % (pull.tag, pull.pages, len(rows), pull.rows))
        yield rows
        if len(rows) < PAGE:
            return
        off += PAGE


# ---------------------------------------------------------------- normalisers
def s(v):
    if v is None:
        return None
    v = str(v).strip()
    return v or None


def s0(v):
    v = s(v)
    if v is None or set(v) <= {"0"}:
        return None
    return v


def num(v):
    v = s(v)
    if v is None:
        return None
    try:
        f = float(v.replace(",", ""))
    except ValueError:
        return None
    return int(f) if f == int(f) else f


def dot_key(v):
    v = s(v)
    if v is None:
        return None
    try:
        n = int(float(v))
    except ValueError:
        return None
    return str(n) if n > 0 else None


def year(v):
    n = num(v)
    if n is None or not isinstance(n, int) or not 1950 <= n <= datetime.date.today().year + 1:
        return None
    return n


def ymd(v):
    v = s(v)
    if v and re.fullmatch(r"\d{8}", v):
        try:
            return datetime.date(int(v[:4]), int(v[4:6]), int(v[6:])).isoformat()
        except ValueError:
            return None
    return None


def mdy(v):
    v = s(v)
    m = re.fullmatch(r"(\d{1,2})/(\d{1,2})/(\d{4})", v or "")
    if not m:
        return None
    try:
        return datetime.date(int(m.group(3)), int(m.group(1)), int(m.group(2))).isoformat()
    except ValueError:
        return None


def zip5(v, country=None):
    v = s0(v)
    if not v or (s(country) or "US") != "US":
        return None
    m = re.match(r"^(\d{5})", v)
    return m.group(1) if m and m.group(1) != "00000" else None


def docket(prefix, number):
    if number is None or s(number) is None:
        return None
    raw = (s(prefix) or "") + (s(number) or "")
    m = re.fullmatch(r"([A-Z]+)0*(\d+)", raw.upper())
    return (m.group(1) + m.group(2)) if m else raw or None


def yn(v):
    v = s(v)
    return True if v == "Y" else False if v == "N" else None


REDACTED = re.compile(r"REDACT|WITHHELD|\*{2,}|^X{3,}$|^N/?A$|^NONE$|^UNKNOWN$", re.I)


def blank_or_redacted(name):
    return not name or bool(REDACTED.search(name))


def norm_census(r):
    pu, tu, bu = num(r.get("power_units")), num(r.get("truck_units")), num(r.get("bus_units"))
    drv = num(r.get("total_drivers"))
    miles = num(r.get("mcs150_mileage"))
    classes = [c.strip() for c in (s(r.get("classdef")) or "").split(";") if c.strip()]
    dockets = []
    for i in (1, 2, 3):
        d = docket(r.get("docket%dprefix" % i), r.get("docket%d" % i))
        if d and d not in [x["docket"] for x in dockets]:
            dockets.append({"docket": d, "status": s(r.get("docket%d_status_code" % i))})
    mcs = [x for x in dockets if x["docket"].startswith("MC")]
    mc = next((x["docket"] for x in mcs if x["status"] == "A"), mcs[0]["docket"] if mcs else None)
    cargo = [c for c in CRGO if s(r.get("crgo_" + c)) == "X"]
    plausible = bool(drv and drv >= 1 and pu is not None and pu <= 3 * drv and miles and miles >= 1000 * pu
                     and pu <= 150000)
    passenger = (bu is not None and tu is not None and bu > tu) or (
        "passengers" in cargo and not [c for c in cargo if c not in ("passengers", "cargoothr")])
    op = s(r.get("carrier_operation"))
    country = s(r.get("phy_country"))
    return {
        "dot_number": dot_key(r.get("dot_number")),
        "name": s0(r.get("legal_name")),
        "dba": s0(r.get("dba_name")),
        "street": s0(r.get("phy_street")),
        "city": s(r.get("phy_city")),
        "state": s(r.get("phy_state")),
        "zip5": zip5(r.get("phy_zip"), country),
        "postal_code": s0(r.get("phy_zip")),
        "country": country,
        "naics": None,
        "mc_number": mc,
        "dockets": dockets,
        "status": s(r.get("status_code")),
        "carrier_operation": op,
        "carrier_operation_desc": OPERATION.get(op),
        "classdef": classes,
        "for_hire": "AUTHORIZED FOR HIRE" in classes,
        "exempt_for_hire": "EXEMPT FOR HIRE" in classes,
        "private_property": "PRIVATE PROPERTY" in classes,
        "entity_types": [CARSHIP.get(c.strip(), c.strip()) for c in (s(r.get("carship")) or "").split(";") if c.strip()],
        "business_org": s(r.get("business_org_desc")),
        "hazmat": yn(r.get("hm_ind")),
        "power_units": pu,
        "truck_units": tu,
        "bus_units": bu,
        "drivers": drv,
        "cdl_drivers": num(r.get("total_cdl")),
        "mcs150_date": ymd(r.get("mcs150_date")),
        "mcs150_miles": miles if miles else None,
        "mcs150_miles_year": year(r.get("mcs150_mileage_year")),
        "add_date": ymd(r.get("add_date")),
        "cargo": cargo,
        "passenger_operator": passenger,
        "fleet_figures_plausible": plausible,
    }


def in_scope(c):
    return (c["status"] == "A" and c["carrier_operation"] == "A" and (c["for_hire"] or c["exempt_for_hire"] or
            c["private_property"]) and (c["power_units"] or 0) >= 3 and not c["passenger_operator"])


# ---------------------------------------------------------------- entity keys
class Keys:
    def __init__(self):
        d = json.load(gzip.open(ENTITY_KEYS, "rt"))
        self.built = d.get("built")
        self.dot = set(d["dot"])
        self.name_zip5 = set(d["name_zip5"])
        self.name_state = set(d["name_state"])

    def match(self, c):
        if c["dot_number"] and c["dot_number"] in self.dot:
            return "dot"
        keys = [k for k in (c.get("name_key"), resolve.nm(c["dba"]) if c.get("dba") else None) if k]
        for k in keys:
            if c["zip5"] and (k + "|" + c["zip5"]) in self.name_zip5:
                return "name_zip5"
        for k in keys:
            if c["state"] and (k + "|" + c["state"]) in self.name_state:
                return "name_state"
        return None


def write_jsonl_gz(path, rows):
    tmp = path + ".tmp"
    with gzip.open(tmp, "wt", encoding="utf-8") as f:
        for r in rows:
            f.write(json.dumps(r, ensure_ascii=False, separators=(",", ":")) + "\n")
    os.replace(tmp, path)


# ---------------------------------------------------------------- main
def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--keep-raw", action="store_true")
    ap.add_argument("--spacing", type=float, default=2.0, help="seconds between requests (>= 0.5)")
    a = ap.parse_args()
    os.makedirs(RAW, exist_ok=True)
    os.makedirs(STAGE, exist_ok=True)
    cl = Client(max(0.5, a.spacing))
    t0 = time.time()

    meta = {ds: view_meta(cl, ds) for ds in (CENSUS, LEGACY, AUTHHIST, MOTUS)}
    for ds, m in meta.items():
        log("meta", ds, m["name"], "rowsUpdatedAt", m["rows_updated"])
    census_asof = meta[CENSUS]["rows_updated"]
    motus_asof = meta[MOTUS]["rows_updated"]
    for ds in (LEGACY, AUTHHIST):
        if "05/14/2026" not in meta[ds]["description"]:
            log("NOTE: freeze statement not found in", ds, "description; check LEGACY_FROZEN")

    given, surnames = sfe.load_given_names(FAA_AIRCRAFT)
    log("person screen: given names %d, surnames %d" % (len(given), len(surnames)))
    keys = Keys()
    log("entity keys built", keys.built, "dot", len(keys.dot))

    counts = collections.Counter()
    census_total = count(cl, CENSUS)
    scope_count = count(cl, CENSUS, SCOPE_WHERE)
    log("census rows", census_total, "scope filter count", scope_count)

    carriers = {}
    p_scope = Pull("census_scope", CENSUS, a.keep_raw)
    for rows in paged(cl, p_scope, CENSUS_COLS, SCOPE_WHERE, order="dot_number"):
        for r in rows:
            c = norm_census(r)
            if not c["dot_number"]:
                counts["scope_no_dot"] += 1
                continue
            if c["dot_number"] in carriers:
                counts["scope_duplicate_dot"] += 1
                continue
            carriers[c["dot_number"]] = c
    log("scope rows", len(carriers))

    # census lookups for entity-key USDOT numbers not already pulled (any status)
    missing = sorted((d for d in keys.dot if d not in carriers and d.isdigit()), key=int)
    log("entity-key USDOTs not in scope pull:", len(missing))
    p_look = Pull("census_entity_key_lookup", CENSUS, a.keep_raw)
    found = set()
    for i in range(0, len(missing), LOOKUP_CHUNK):
        chunk = missing[i:i + LOOKUP_CHUNK]
        rows = p_look.page(cl, url_for(CENSUS, {"$select": ",".join(CENSUS_COLS),
                                                "$where": "dot_number in (%s)" % ",".join(chunk), "$limit": PAGE}))
        for r in rows:
            c = norm_census(r)
            if c["dot_number"] and c["dot_number"] not in carriers:
                carriers[c["dot_number"]] = c
                found.add(c["dot_number"])
        if (i // LOOKUP_CHUNK) % 20 == 0:
            log("  lookup %d/%d found %d" % (i + len(chunk), len(missing), len(found)))
    counts["entity_key_dots_total"] = len(keys.dot)
    counts["entity_key_dots_lookup"] = len(missing)
    counts["entity_key_dots_found_by_lookup"] = len(found)
    counts["entity_key_dots_not_in_census"] = len(missing) - len(found)

    # scope + placeholder filter; sole proprietors and person-named registrants are kept and flagged
    person_reasons = collections.Counter()
    kept = {}
    for dot, c in carriers.items():
        scope = in_scope(c)
        ek = dot in keys.dot
        if not scope and not ek:
            counts["dropped_out_of_scope"] += 1  # passenger operators from the scope pull
            continue
        if blank_or_redacted(c["name"]):
            counts["dropped_blank_or_redacted_name"] += 1
            continue
        if (c["business_org"] or "").upper() in ("INDIVIDUAL", "SOLE PROPRIETOR", "SOLE PROPRIETORSHIP"):
            basis = "source_business_org_individual"
        else:
            pb = sfe.person_name_basis(c["name"], given, surnames)
            basis = ("person_name_" + pb) if pb else None
        c["individual"] = 1 if basis else 0
        c["individual_basis"] = basis
        if basis:
            person_reasons[basis] += 1
        if c["dba"] and blank_or_redacted(c["dba"]):
            c["dba"] = None
            counts["dba_nulled_redacted"] += 1
        c["in_scope"] = scope
        c["kept_because"] = "scope_and_entity_key" if (scope and ek) else ("scope" if scope else "entity_key")
        kept[dot] = c
    log("kept", len(kept), "individual (flagged, kept)", sum(person_reasons.values()), dict(person_reasons))
    want = set(kept)

    # legacy authority status (frozen 2026-05-14)
    leg = {}
    p_leg = Pull("legacy_authority", LEGACY, a.keep_raw)
    leg_count = count(cl, LEGACY, LEGACY_WHERE)
    for rows in paged(cl, p_leg, LEGACY_COLS, LEGACY_WHERE):
        for r in rows:
            dot = dot_key(r.get("dot_number"))
            if dot not in want:
                continue
            g = leg.setdefault(dot, {"common": "none", "contract": "none", "broker": "none", "app_pending": False,
                                     "property": False, "hhg": False, "passenger": False, "private": False,
                                     "dockets": []})
            for f in ("common", "contract", "broker"):
                v = STAT.get(s(r.get(f + "_stat")) or "", "none")
                if STAT_RANK[v] > STAT_RANK[g[f]]:
                    g[f] = v
            if any(yn(r.get(f + "_app_pend")) for f in ("common", "contract", "broker")):
                g["app_pending"] = True
            for f, col in (("property", "property_chk"), ("hhg", "hhg_chk"), ("passenger", "passenger_chk"),
                           ("private", "private_auth_chk")):
                if yn(r.get(col)):
                    g[f] = True
            dk = docket(None, r.get("docket_number"))
            if dk and dk not in g["dockets"]:
                g["dockets"].append(dk)
    log("legacy authority rows matched to kept USDOTs:", len(leg))

    # authority history: first and latest grant served dates (frozen 2026-05-14)
    hist = {}
    p_hist = Pull("authority_history_granted", AUTHHIST, a.keep_raw)
    hist_count = count(cl, AUTHHIST, AUTHHIST_WHERE)
    hist_total = count(cl, AUTHHIST)
    for rows in paged(cl, p_hist, AUTHHIST_COLS, AUTHHIST_WHERE):
        for r in rows:
            dot = dot_key(r.get("dot_number"))
            if dot not in want:
                continue
            d = mdy(r.get("orig_served_date"))
            if not d or d > RETRIEVED:
                counts["authhist_bad_date"] += 1
                continue
            t = s(r.get("mod_col_1"))
            h = hist.get(dot)
            if h is None:
                hist[dot] = {"first": d, "first_type": t, "latest": d, "n": 1}
            else:
                h["n"] += 1
                if d < h["first"]:
                    h["first"], h["first_type"] = d, t
                if d > h["latest"]:
                    h["latest"] = d
    log("authority history matched to kept USDOTs:", len(hist))

    # current Motus authority (active / pending types)
    mot = {}
    p_mot = Pull("motus_authority_active_pending", MOTUS, a.keep_raw)
    mot_count = count(cl, MOTUS, MOTUS_WHERE)
    for rows in paged(cl, p_mot, MOTUS_COLS, MOTUS_WHERE):
        for r in rows:
            dot = dot_key(r.get("usdot_number"))
            if dot not in want:
                continue
            g = mot.setdefault(dot, {"active": [], "pending": []})
            t, st = s(r.get("op_auth_type")), s(r.get("op_auth_status"))
            lst = g["active"] if st == "Active" else g["pending"] if st == "Pending" else None
            if t and lst is not None and t not in lst:
                lst.append(t)
    log("Motus authority matched to kept USDOTs:", len(mot))

    # assemble
    out = []
    match_counts = collections.Counter()
    match_by_kept = collections.Counter()
    for dot in sorted(kept, key=int):
        c = kept[dot]
        c["name_key"] = resolve.nm(c["name"])
        g = leg.get(dot)
        c["legacy_authority_found"] = g is not None
        c["auth_common"] = g["common"] if g else None
        c["auth_contract"] = g["contract"] if g else None
        c["auth_broker"] = g["broker"] if g else None
        c["auth_application_pending"] = g["app_pending"] if g else None
        c["auth_property"] = g["property"] if g else None
        c["auth_household_goods"] = g["hhg"] if g else None
        c["auth_passenger"] = g["passenger"] if g else None
        c["auth_private"] = g["private"] if g else None
        c["auth_dockets"] = g["dockets"] if g else []
        c["auth_carrier_active"] = (g["common"] == "active" or g["contract"] == "active") if g else None
        c["legacy_authority_as_of"] = LEGACY_FROZEN if g else None
        h = hist.get(dot)
        c["first_authority_granted"] = h["first"] if h else None
        c["first_authority_type"] = h["first_type"] if h else None
        c["latest_authority_granted"] = h["latest"] if h else None
        c["authority_grants"] = h["n"] if h else 0
        c["authority_history_as_of"] = LEGACY_FROZEN
        m = mot.get(dot)
        c["motus_active_authority"] = m["active"] if m else []
        c["motus_pending_authority"] = m["pending"] if m else []
        c["motus_as_of"] = motus_asof
        c["as_of"] = census_asof
        c["match"] = keys.match(c)
        match_counts[c["match"]] += 1
        match_by_kept[(c["kept_because"], c["match"])] += 1
        out.append(c)
    stage_path = os.path.join(STAGE, "carriers.jsonl.gz")
    write_jsonl_gz(stage_path, out)
    log("stage written", stage_path, len(out))

    # ---------------- web file
    cand = [c for c in out if c["in_scope"] and c["fleet_figures_plausible"] and c["country"] == "US"]
    cand.sort(key=lambda c: (-(c["power_units"] or 0), -(c["drivers"] or 0), c["name"] or ""))

    def op_label(c):
        parts = []
        if c["for_hire"]:
            parts.append("for-hire")
        if c["exempt_for_hire"]:
            parts.append("exempt for-hire")
        if c["private_property"]:
            parts.append("private")
        return " + ".join(parts)

    def auth_label(c):
        if c["motus_active_authority"]:
            return "active (current file)"
        if c["auth_carrier_active"]:
            return "active (May 2026 file)"
        if c["auth_application_pending"] or c["motus_pending_authority"]:
            return "pending"
        if c["legacy_authority_found"]:
            return "not active"
        return "no authority record"

    cols = ["rank", "name", "dba", "city", "state", "operation", "power_units", "drivers", "mcs150_miles",
            "mcs150_miles_year", "mcs150_date", "registered_year", "first_authority_year", "authority", "broker_too",
            "hazmat", "in_layer", "individual"]
    wrows = []
    for i, c in enumerate(cand[:WEB_TOP], 1):
        wrows.append([i, c["name"], c["dba"], c["city"], c["state"], op_label(c), c["power_units"], c["drivers"],
                      c["mcs150_miles"], c["mcs150_miles_year"], c["mcs150_date"],
                      int(c["add_date"][:4]) if c["add_date"] else None,
                      int(c["first_authority_granted"][:4]) if c["first_authority_granted"] else None,
                      auth_label(c),
                      bool(c["auth_broker"] == "active" or any("Broker" in t for t in c["motus_active_authority"])),
                      c["hazmat"], c["match"] is not None, c["individual"]])
    web = {"dataset": DS,
           "title": "FMCSA interstate property carriers with 3+ power units (census + operating authority)",
           "source_url": "https://data.transportation.gov/d/az4n-8mr2",
           "retrieved": RETRIEVED,
           "source_as_of": LEGACY_FROZEN,
           "note": ("Top %d of %d in-scope carriers by power units (ties: drivers, then name). In scope = active, "
                    "interstate, for-hire / exempt for-hire / private property carrier with 3+ power units, not a "
                    "passenger operator, US address, and fleet figures that pass a consistency check (power units <= "
                    "3 x drivers, >= 1,000 MCS-150 miles per power unit). Sole proprietors and individual "
                    "registrants are included as published; individual = 1 marks them (census business_org_desc "
                    "INDIVIDUAL, or a legal name that reads as a person's name). Fleet, driver and mileage figures are self-reported on the MCS-150 (mcs150_date is the "
                    "filing date; mcs150_miles is for mcs150_miles_year). registered_year is the USDOT add date. "
                    "first_authority_year is the earliest served date of an operating-authority grant in the legacy "
                    "authority history file. authority: 'active (current file)' = an active authority in the Motus "
                    "file (as of %s); 'active (May 2026 file)' = active common or contract authority in the legacy "
                    "file. broker_too = active broker authority in either file. in_layer = the carrier matches a "
                    "company the ATL layer already resolved. source_as_of is the oldest source date: census %s, "
                    "Motus %s, legacy authority and authority history files frozen by the publisher on %s.")
                   % (min(WEB_TOP, len(cand)), len(cand), motus_asof, census_asof, motus_asof, LEGACY_FROZEN),
           "cols": cols, "rows": wrows}
    tmp = WEB_OUT + ".tmp"
    with open(tmp, "w") as f:
        json.dump(web, f, ensure_ascii=False, separators=(",", ":"))
    os.replace(tmp, WEB_OUT)
    log("web written", WEB_OUT, os.path.getsize(WEB_OUT), "bytes")

    # ---------------- provenance
    n_scope = sum(1 for c in out if c["in_scope"])
    n_ek = sum(1 for c in out if c["kept_because"] != "scope")
    status_ek = collections.Counter(c["status"] for c in out if not c["in_scope"])
    fields = {
        "dot_number": "USDOT number, unpadded string (census dot_number)",
        "name": "legal name as published (census legal_name)",
        "dba": "doing-business-as name as published (census dba_name); null when blank, 0 or redacted",
        "street": "physical street (census phy_street)",
        "city": "physical city (census phy_city)",
        "state": "physical state or province code (census phy_state)",
        "zip5": "first 5 digits of the physical ZIP for US addresses (census phy_zip); null otherwise",
        "postal_code": "physical postal code as published (census phy_zip)",
        "country": "physical country code (census phy_country: US, CA, MX ...)",
        "naics": "always null: FMCSA publishes no NAICS code (all rows are motor carriers, NAICS 484 family by activity)",
        "mc_number": "MC docket from the census docket1-3 fields (active one first), e.g. MC123456",
        "dockets": "all census dockets [{docket, status}] (docket1-3 prefix+number, docket*_status_code)",
        "status": "census status_code: A active, I inactive, P pending",
        "carrier_operation": "census carrier_operation code: A interstate, B intrastate hazmat, C intrastate non-hazmat",
        "carrier_operation_desc": "derived label for carrier_operation",
        "classdef": "census classdef split on ';' (AUTHORIZED FOR HIRE, EXEMPT FOR HIRE, PRIVATE PROPERTY, ...)",
        "for_hire": "classdef contains AUTHORIZED FOR HIRE",
        "exempt_for_hire": "classdef contains EXEMPT FOR HIRE",
        "private_property": "classdef contains PRIVATE PROPERTY",
        "entity_types": "census carship codes as words (carrier, shipper, broker, registrant, freight_forwarder, "
                        "intermodal_equipment_provider, cargo_tank)",
        "business_org": "census business_org_desc (CORPORATION, PARTNERSHIP, INDIVIDUAL; mostly blank)",
        "individual": "1 when the registrant is a sole proprietor or individual (census business_org_desc INDIVIDUAL or "
                      "sole proprietor, else a legal name that reads as a person's name under "
                      "sam_fpds_entities.person_name_basis), else 0. Rows are kept as published either way",
        "individual_basis": "reason for individual = 1: source_business_org_individual, person_name_initial, "
                            "person_name_given_first or person_name_given_name; null when individual = 0",
        "hazmat": "census hm_ind: true when the carrier reports hazardous materials operation",
        "power_units": "power units as filed (census power_units)",
        "truck_units": "truck units as filed (census truck_units)",
        "bus_units": "bus units as filed (census bus_units)",
        "drivers": "total drivers as filed (census total_drivers)",
        "cdl_drivers": "CDL drivers as filed (census total_cdl)",
        "mcs150_date": "date of the latest MCS-150 filing, ISO (census mcs150_date)",
        "mcs150_miles": "vehicle miles travelled reported on the MCS-150 for mcs150_miles_year (census mcs150_mileage); "
                        "null when blank or 0",
        "mcs150_miles_year": "year the MCS-150 mileage covers (census mcs150_mileage_year); null when 0 or implausible",
        "add_date": "date the USDOT record was added (first registration), ISO (census add_date)",
        "cargo": "cargo classes ticked on the MCS-150 (census crgo_* = X), as short codes",
        "passenger_operator": "derived: bus_units > truck_units, or passengers the only cargo ticked",
        "fleet_figures_plausible": "derived: drivers >= 1, power_units <= 3 x drivers, mcs150_miles >= 1,000 x "
                                   "power_units and power_units <= 150,000",
        "in_scope": "derived: meets the scope filter (active, interstate, for-hire / exempt for-hire / private property, "
                    "3+ power units, not a passenger operator)",
        "kept_because": "scope, entity_key (USDOT in the layer's entity keys only) or scope_and_entity_key",
        "name_key": "resolve.nm(name): normalised matching name",
        "match": "first entity key the row matches: dot, name_zip5, name_state (legal name, then dba) or null",
        "legacy_authority_found": "the USDOT has at least one docket row in the legacy authority file 6eyk-hxee",
        "auth_common": "best common-carrier authority status over the USDOT's dockets in 6eyk-hxee (common_stat): "
                       "active, inactive, none",
        "auth_contract": "same for contract-carrier authority (contract_stat)",
        "auth_broker": "same for broker authority (broker_stat)",
        "auth_application_pending": "any common/contract/broker application pending flag = Y (6eyk-hxee *_app_pend)",
        "auth_property": "property authority flag (6eyk-hxee property_chk = Y on any docket)",
        "auth_household_goods": "household goods flag (hhg_chk)",
        "auth_passenger": "passenger flag (passenger_chk)",
        "auth_private": "private authority flag (private_auth_chk)",
        "auth_dockets": "MC/FF/MX dockets of the USDOT in 6eyk-hxee (leading zeros removed)",
        "auth_carrier_active": "derived: auth_common or auth_contract is active",
        "legacy_authority_as_of": "2026-05-14, the publisher's freeze date for 6eyk-hxee; null when no legacy row",
        "first_authority_granted": "earliest orig_served_date of a GRANTED authority action for the USDOT in 9mw4-x3tu, ISO",
        "first_authority_type": "authority type of that earliest grant (9mw4-x3tu mod_col_1)",
        "latest_authority_granted": "latest orig_served_date of a GRANTED action, ISO",
        "authority_grants": "number of GRANTED authority action rows for the USDOT in 9mw4-x3tu",
        "authority_history_as_of": "2026-05-14, the publisher's freeze date for 9mw4-x3tu",
        "motus_active_authority": "op_auth_type values with op_auth_status Active in the Motus file inys-ebih",
        "motus_pending_authority": "op_auth_type values with op_auth_status Pending in inys-ebih",
        "motus_as_of": "inys-ebih rowsUpdatedAt date",
        "as_of": "census az4n-8mr2 rowsUpdatedAt date (the census snapshot the row comes from)",
    }
    prov = {
        "dataset": DS,
        "title": "FMCSA interstate property carriers with 3+ power units, with operating authority status and dates",
        "publisher": "Federal Motor Carrier Safety Administration (US DOT), via data.transportation.gov",
        "sources": [
            dict(p_scope.source(census_asof), note="census, scope filter: " + SCOPE_WHERE),
            dict(p_look.source(census_asof), note="census lookups by dot_number IN (...) for entity-key USDOTs"),
            dict(p_leg.source(LEGACY_FROZEN), note="legacy authority, where " + LEGACY_WHERE,
                 rows_updated_at=meta[LEGACY]["rows_updated"],
                 source_as_of_note="publisher: last refreshed 05/14/2026, no longer updated; rowsUpdatedAt still moves"),
            dict(p_hist.source(LEGACY_FROZEN), note="authority history, where " + AUTHHIST_WHERE,
                 rows_updated_at=meta[AUTHHIST]["rows_updated"],
                 source_as_of_note="publisher: last refreshed 05/14/2026, no longer updated"),
            dict(p_mot.source(motus_asof), note="Motus authority, where " + MOTUS_WHERE),
        ],
        "licence": ("No licence text published: data.transportation.gov metadata license = %s, Common Core Rights = "
                    "%s. US federal government data (17 U.S.C. 105). Pages: https://data.transportation.gov/d/az4n-8mr2 "
                    ", https://data.transportation.gov/d/6eyk-hxee , https://data.transportation.gov/d/9mw4-x3tu , "
                    "https://data.transportation.gov/d/inys-ebih") % (meta[CENSUS]["license"], meta[CENSUS]["rights"]),
        "refresh": ("census and Motus: daily. 6eyk-hxee and 9mw4-x3tu: frozen by the publisher on 2026-05-14 (no "
                    "longer updated). Re-run weekly for census changes."),
        "filters": ("carriers = census rows with status_code A, carrier_operation A (interstate), classdef containing "
                    "AUTHORIZED FOR HIRE, EXEMPT FOR HIRE or PRIVATE PROPERTY and power_units >= 3 (server side; %d "
                    "source rows of %d census rows), minus passenger operators (%d), PLUS every USDOT number in the "
                    "layer's entity keys (%d keys; %d were not in the scope pull and were looked up, %d found in the "
                    "census, any status). Sole proprietors and individual registrants are kept as published and "
                    "flagged individual = 1 (%d: census business_org_desc INDIVIDUAL or a legal name that reads as a "
                    "person's name); %d blank or redacted names dropped, %d redacted DBAs set to null. One row per USDOT. Authority status (6eyk-hxee), first grant "
                    "date (9mw4-x3tu GRANTED rows) and current Motus authority (inys-ebih Active/Pending rows) are "
                    "attached by USDOT number. Officer, phone, fax, e-mail and D&B columns are never requested.")
                   % (scope_count, census_total, counts["dropped_out_of_scope"], len(keys.dot), len(missing),
                      len(found), sum(person_reasons.values()), counts["dropped_blank_or_redacted_name"],
                      counts["dba_nulled_redacted"]),
        "tables": {"carriers": {
            "rows_source": scope_count + p_look.rows,
            "rows_source_note": "census scope-filter rows (%d) + census rows returned by the entity-key lookups (%d); "
                                "full census %d rows; legacy authority rows read %d (of %d with a USDOT); authority "
                                "history GRANTED rows read %d (of %d rows in the file); Motus active/pending rows read %d"
                                % (scope_count, p_look.rows, census_total, p_leg.rows, leg_count, p_hist.rows,
                                   hist_total, p_mot.rows),
            "rows_kept": len(out),
            "individual_rows": sum(c["individual"] for c in out),
            "rows_kept_in_scope": n_scope,
            "rows_kept_entity_key_only": len(out) - n_scope,
            "rows_kept_with_entity_key_dot": n_ek,
            "entity_key_only_rows_by_census_status": dict(status_ek),
            "match": {str(k): v for k, v in match_counts.items()},
            "match_by_kept_because": {"%s|%s" % k: v for k, v in sorted(match_by_kept.items(), key=str)},
            "with_legacy_authority": len(leg), "with_authority_history": len(hist), "with_motus_authority": len(mot),
            "fields": fields}},
        "web": {"file": "data/public/web/%s.json" % DS, "rows": len(wrows),
                "individual_rows": sum(1 for r in wrows if r[-1]),
                "rule": "top %d in-scope, US, fleet-plausible carriers by power units; sole proprietors and "
                        "individual registrants included, column individual marks them" % WEB_TOP},
        "keys": ["dot_number", "mc_number", "auth_dockets", "name", "dba", "name_key", "street", "city", "state", "zip5"],
        "person_rule": ("Rows are kept and flagged, never dropped or masked, for being a person. individual = 1 when the "
                        "census business_org_desc is INDIVIDUAL (or sole proprietor), else when the legal name reads as "
                        "a person's name under the shared screen sam_fpds_entities.person_name_basis (given names and "
                        "surnames counted from the FAA registry's individual registrants; applied to every row whatever "
                        "its country); individual_basis gives the reason. Name, dba and street stay as published. "
                        "Filter individual = 0 to narrow a list to organisations."),
        "person_rows_dropped": 0,
        "individual_rows": {"carriers": sum(c["individual"] for c in out)},
        "individual_rows_by_basis": dict(person_reasons),
        "counts": dict(counts),
        "gaps": [
            "Includes sole proprietors and individual registrants as published (name, dba, physical street, city, "
            "state, ZIP); %d of %d rows carry individual = 1. Phone, fax, e-mail and officer columns are not requested "
            "for any row." % (sum(c["individual"] for c in out), len(out)),
            "6eyk-hxee (common/contract/broker status) and 9mw4-x3tu (authority history) were frozen by the publisher on "
            "2026-05-14; status changes after that date appear only in the Motus file, which holds active/pending rows "
            "for %d of the kept USDOTs. The Motus authority-history files (yu5v-wbh6, p9yb-q9bt) were not read."
            % len(mot),
            "power_units, drivers and mileage are self-reported on the MCS-150 and can be years old (mcs150_date); "
            "fleet_figures_plausible flags inconsistent filings. Census business_org_desc is blank on most rows, so the "
            "individual flag leans on the name test; person-named carriers outside the US (CA/MX) are tested with US "
            "name lists and some may carry individual = 0.",
            "No revenue, freight spend, lanes, NAICS or shipper relationships are published by FMCSA.",
            "Only fleet, registration, mileage and operating-authority fields are staged; other census and "
            "SAFER fields are not read.",
            "Intrastate-only carriers, passenger operators and carriers under 3 power units are outside the scope "
            "filter unless their USDOT is already in the layer's entity keys.",
            "%d entity-key USDOT numbers were not found in the census at all." % (len(missing) - len(found)),
            "The legacy /api/views/<id>/rows.csv export carries a Sunset header for 2026-12-22; this script uses the "
            "/resource/ SODA path instead.",
        ],
        "script": "data/public/fetch/%s.py" % DS,
        "requests": cl.calls,
        "runtime_s": int(time.time() - t0),
    }
    tmp = PROV_OUT + ".tmp"
    with open(tmp, "w") as f:
        json.dump(prov, f, ensure_ascii=False, indent=1)
    os.replace(tmp, PROV_OUT)
    log("provenance written", PROV_OUT)
    log("SUMMARY", json.dumps({"rows_kept": len(out), "in_scope": n_scope, "match": {str(k): v for k, v in
                                                                                    match_counts.items()},
                               "individual": sum(person_reasons.values()), "requests": cl.calls}))
    if not a.keep_raw:
        for fn in os.listdir(RAW):
            p = os.path.join(RAW, fn)
            if os.path.isfile(p):
                os.remove(p)


if __name__ == "__main__":
    main()
