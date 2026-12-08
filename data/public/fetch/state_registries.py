#!/usr/bin/env python3
"""state_registries: state business-entity registries (NY, CO, OR, CT, TX) filtered to aerospace, transport and logistics names.

Source
    Five open Socrata (SODA) datasets, queried with no key or app token, <= 1 request per second:
      NY  Active Corporations: Beginning 1800 (NY Department of State)   https://data.ny.gov/resource/n9v6-gdp6.json
      CO  Business Entities in Colorado (Colorado Secretary of State)     https://data.colorado.gov/resource/4ykn-tg5h.json
      OR  Active Businesses - ALL (Oregon Secretary of State)             https://data.oregon.gov/resource/tckn-sxa6.json
      CT  Connecticut Business Registry - Business Master (Sec. of State) https://data.ct.gov/resource/n7gp-d28j.json
      TX  Active Franchise Taxpayers (Texas Comptroller)                  https://data.texas.gov/resource/9cir-efmm.json
    The publisher's as-of date is the portal's rowsUpdatedAt stamp from https://<domain>/api/views/<id>.json.
    Not covered (see provenance gaps): OpenCorporates (API token required), Florida Sunbiz (credentialed SFTP,
    file carries FEI/EIN), Iowa and Washington (no open entity dataset found).

Filters
    1. Server side: one query per state per pull term, upper(<name column>) like '%TERM%', for the terms
       AVIATION, AERO, AVIONIC, AIR, JET, HELICOPTER, LOGISTIC, FREIGHT, TRUCKING, TRANSPORT, CARGO, DEFENSE, FUEL
       (AERO also returns AEROSPACE names and AIR returns AIRCRAFT names). Only the columns needed are selected:
       agent, officer, chairman and person-name columns, CT e-mail and ownership-survey columns are never requested.
    2. Client side, whole-word: the name is split into tokens on any non-letter/non-digit character and an entity is
       kept when at least one token is in the variant list of one of the 15 keywords (KEYWORD_VARIANTS below; e.g.
       transport = TRANSPORT, TRANSPORTS, TRANSPORTATION, TRANSPORTER(S), TRANSPORTING; air = AIR plus AIRLINE(S),
       AIRWAY(S), AIRPORT(S) and a few other aviation compounds). Substring-only hits (REPAIR, FAIRFIELD, JETTY,
       AEROBICS) are dropped. All statuses are kept where the source has a status column (CO, CT; TX raw codes).
    3. OR has one row per role (principal place of business, mailing address, registered agent, authorised
       representative); rows are grouped per registry_number and the address comes from the principal place of
       business row, else the mailing address row. Person names on agent/representative rows are never requested.
    4. De-duplicated within each state on the state's entity id.

Outputs
    stage  <stage-dir>/entities.jsonl.gz       one JSON object per kept entity (fields in provenance)
    web    data/public/web/state_registries.json  counts by state x keyword (plus an "any" row per state); no entity rows
    prov   data/public/provenance/state_registries.json
    Raw filtered pulls go to <raw-dir>/<st>_<TERM>.jsonl and are deleted after staging (the sample/ folder is kept)
    unless --keep-raw is given. Existing complete raw files are reused, so an interrupted run can be resumed.

Usage
    python3 data/public/fetch/state_registries.py [--raw-dir DIR] [--stage-dir DIR] [--retrieved YYYY-MM-DD]
                                                  [--states NY,CO,OR,CT,TX] [--keep-raw]
"""
import argparse
import datetime as dt
import gzip
import hashlib
import json
import os
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request

DATASET = "state_registries"
UA = "ATL-public-data/1.0"
HOME = os.path.expanduser("~")
REPO = os.path.abspath(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", ".."))
DEFAULT_RAW = os.path.join(HOME, "ATL", "public-data-cache", "raw", DATASET)
DEFAULT_STAGE = os.path.join(HOME, "ATL", "public-data-cache", "stage", DATASET)
WEB_PATH = os.path.join(REPO, "data", "public", "web", DATASET + ".json")
PROV_PATH = os.path.join(REPO, "data", "public", "provenance", DATASET + ".json")
PAGE = 50000
MIN_GAP_S = 1.0

PULL_TERMS = ["AVIATION", "AERO", "AVIONIC", "AIR", "JET", "HELICOPTER", "LOGISTIC", "FREIGHT", "TRUCKING",
              "TRANSPORT", "CARGO", "DEFENSE", "FUEL"]

# keyword -> name tokens that count as a whole-word match for it
KEYWORD_VARIANTS = {
    "aviation": ["AVIATION", "AVIATIONS"],
    "aerospace": ["AEROSPACE"],
    "aero": ["AERO", "AEROS", "AERONAUTIC", "AERONAUTICS", "AERONAUTICAL", "AEROMOTIVE", "AEROSTRUCTURE",
             "AEROSTRUCTURES", "AEROSYSTEMS"],
    "aircraft": ["AIRCRAFT", "AIRCRAFTS"],
    "avionics": ["AVIONICS", "AVIONIC"],
    "air": ["AIR", "AIRLINE", "AIRLINES", "AIRWAY", "AIRWAYS", "AIRPORT", "AIRPORTS", "AIRFIELD", "AIRFIELDS",
            "AIRFRAME", "AIRFRAMES", "AIRCARGO", "AIRFREIGHT", "AIRMOTIVE", "AIRPARK", "AIRSTRIP", "AIRLIFT",
            "AIRSHIP", "AIRSHIPS"],
    "jet": ["JET", "JETS"],
    "helicopter": ["HELICOPTER", "HELICOPTERS"],
    "logistics": ["LOGISTICS", "LOGISTIC", "LOGISTICAL"],
    "freight": ["FREIGHT", "FREIGHTS", "FREIGHTWAY", "FREIGHTWAYS", "FREIGHTLINE", "FREIGHTLINES"],
    "trucking": ["TRUCKING", "TRUCKINGS"],
    "transport": ["TRANSPORT", "TRANSPORTS", "TRANSPORTATION", "TRANSPORTATIONS", "TRANSPORTER", "TRANSPORTERS",
                  "TRANSPORTING"],
    "cargo": ["CARGO", "CARGOS", "CARGOES"],
    "defense": ["DEFENSE"],
    "fuel": ["FUEL", "FUELS", "FUELING", "FUELLING", "FUELER", "FUELERS"],
}
KEYWORDS = list(KEYWORD_VARIANTS.keys())
TOKEN_TO_KW = {}
for _kw, _toks in KEYWORD_VARIANTS.items():
    for _t in _toks:
        TOKEN_TO_KW[_t] = _kw

SOURCES = {
    "NY": {
        "domain": "data.ny.gov", "id": "n9v6-gdp6", "name_col": "current_entity_name",
        "title": "Active Corporations: Beginning 1800", "publisher": "New York Department of State, Division of Corporations",
        "select": ["dos_id", "current_entity_name", "initial_dos_filing_date", "county", "jurisdiction", "entity_type",
                   "dos_process_address_1", "dos_process_address_2", "dos_process_city", "dos_process_state",
                   "dos_process_zip", "location_address_1", "location_address_2", "location_city",
                   "location_state", "location_zip"],
        "id_col": "dos_id",
        "licence": "No licence named on the dataset; data.ny.gov use is governed by the OPEN-NY Terms of Use "
                   "(https://data.ny.gov/dataset/OPEN-NY-Terms-Of-Use/77gx-ii52), not read in full here.",
        "refresh": "monthly per the dataset description (portal rows-updated stamp can be more recent)",
        "active_basis": "dataset lists active corporations only (per its title); no per-row status",
    },
    "CO": {
        "domain": "data.colorado.gov", "id": "4ykn-tg5h", "name_col": "entityname",
        "title": "Business Entities in Colorado", "publisher": "Colorado Department of State",
        "select": ["entityid", "entityname", "entitystatus", "entitytype", "entityformdate", "jurisdictonofformation",
                   "principaladdress1", "principaladdress2", "principalcity", "principalstate", "principalzipcode",
                   "principalcountry", "mailingaddress1", "mailingaddress2", "mailingcity", "mailingstate",
                   "mailingzipcode", "mailingcountry"],
        "id_col": "entityid",
        "licence": "Public Domain (portal licence field, https://data.colorado.gov/api/views/4ykn-tg5h.json)",
        "refresh": "daily",
        "active_basis": "status is 'Good Standing' or 'Exists'",
    },
    "OR": {
        "domain": "data.oregon.gov", "id": "tckn-sxa6", "name_col": "business_name",
        "title": "Active Businesses - ALL", "publisher": "Oregon Secretary of State, Corporation Division",
        "select": ["registry_number", "business_name", "entity_type", "registry_date", "associated_name_type",
                   "entity_of_record_reg_number", "address", "address_continued", "city", "state", "zip",
                   "jurisdiction"],
        "id_col": "registry_number",
        "licence": "No licence stated on the dataset; the Secretary of State publishes it as the public "
                   "'Oregon Active Business Data List' (https://sos.oregon.gov/business/Pages/public-Information-data.aspx). "
                   "Terms not confirmed.",
        "refresh": "weekly",
        "active_basis": "dataset lists active businesses only (per its title); no per-row status",
    },
    "CT": {
        "domain": "data.ct.gov", "id": "n7gp-d28j", "name_col": "name",
        "title": "Connecticut Business Registry - Business Master", "publisher": "Connecticut Secretary of the State",
        "select": ["accountnumber", "name", "business_type", "status", "date_registration", "citizenship",
                   "billingstreet", "billing_unit", "billingcity", "billingstate", "billingpostalcode",
                   "billingcountry", "naics_code", "geo_location"],
        "id_col": "accountnumber",
        "licence": "Public Domain (portal licence field, https://data.ct.gov/api/views/n7gp-d28j.json)",
        "refresh": "daily",
        "active_basis": "status is 'Active'",
    },
    "TX": {
        "domain": "data.texas.gov", "id": "9cir-efmm", "name_col": "taxpayer_name",
        "title": "Active Franchise Taxpayers", "publisher": "Texas Comptroller of Public Accounts",
        "select": ["taxpayer_number", "taxpayer_name", "taxpayer_address", "taxpayer_city", "taxpayer_state",
                   "taxpayer_zip", "taxpayer_organizational_type", "secretary_of_state_sos_or_coa_file_number",
                   "sos_charter_date", "sos_status_code", "right_to_transact_business_code"],
        "id_col": "taxpayer_number",
        "licence": "Public Domain (portal licence field, https://data.texas.gov/api/views/9cir-efmm.json)",
        "refresh": "monthly (Comptroller active franchise taxpayer file)",
        "active_basis": "listed in the Comptroller's Active Franchise Taxpayers file (franchise-tax standing, not "
                        "Secretary of State status)",
    },
}
ORDER = ["NY", "CO", "OR", "CT", "TX"]

_last_call = [0.0]


def log(msg):
    print("[state_registries] " + msg, file=sys.stderr, flush=True)


def get_json(url, tries=5):
    for attempt in range(1, tries + 1):
        wait = MIN_GAP_S - (time.time() - _last_call[0])
        if wait > 0:
            time.sleep(wait)
        _last_call[0] = time.time()
        try:
            req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept": "application/json"})
            with urllib.request.urlopen(req, timeout=600) as r:
                body = r.read()
            return json.loads(body.decode("utf-8")), len(body)
        except urllib.error.HTTPError as e:
            if e.code in (429, 500, 502, 503, 504) and attempt < tries:
                log("HTTP %s, retry %d in %ds" % (e.code, attempt, 10 * attempt))
                time.sleep(10 * attempt)
                continue
            raise
        except (urllib.error.URLError, TimeoutError, ConnectionError, OSError) as e:
            if attempt < tries:
                log("network error %s, retry %d in %ds" % (e, attempt, 10 * attempt))
                time.sleep(10 * attempt)
                continue
            raise


def soda_url(src, params):
    return "https://%s/resource/%s.json?%s" % (src["domain"], src["id"], urllib.parse.urlencode(params))


def metadata(src):
    m, _ = get_json("https://%s/api/views/%s.json" % (src["domain"], src["id"]))
    ts = m.get("rowsUpdatedAt")
    as_of = dt.datetime.utcfromtimestamp(ts).strftime("%Y-%m-%d") if ts else None
    cnt, _ = get_json(soda_url(src, {"$select": "count(*)"}))
    total = int(list(cnt[0].values())[0])
    return as_of, total, (m.get("license") or {}).get("name")


def pull(st, src, term, raw_dir):
    """Stream all rows whose upper(name) contains term to <raw>/<st>_<term>.jsonl; return row count."""
    final = os.path.join(raw_dir, "%s_%s.jsonl" % (st, term))
    if os.path.exists(final):
        with open(final, "rb") as f:
            n = sum(1 for _ in f)
        log("%s %s: reuse %s (%d rows)" % (st, term, os.path.basename(final), n))
        return n
    part = final + ".part"
    where = "upper(%s) like '%%%s%%'" % (src["name_col"], term)
    n = 0
    offset = 0
    t0 = time.time()
    with open(part, "w", encoding="utf-8") as out:
        while True:
            params = {"$select": ",".join(src["select"]), "$where": where, "$order": ":id",
                      "$limit": str(PAGE), "$offset": str(offset)}
            rows, _ = get_json(soda_url(src, params))
            for r in rows:
                out.write(json.dumps(r, ensure_ascii=False, separators=(",", ":"), sort_keys=True) + "\n")
            n += len(rows)
            if len(rows) < PAGE:
                break
            offset += PAGE
    os.replace(part, final)
    log("%s %s: %d rows in %.0fs" % (st, term, n, time.time() - t0))
    return n


# ---------- normalisation helpers ----------
NOINFO = {"", "NO INFORMATION PROVIDED", "N/A", "NONE"}


def s(v):
    if v is None:
        return None
    if isinstance(v, (dict, list)):
        return v
    v = re.sub(r"\s+", " ", str(v)).strip()
    return None if v.upper() in NOINFO else v


def join_street(a, b):
    a, b = s(a), s(b)
    if a and b:
        return a + " " + b
    return a or b


def iso_date(v):
    v = s(v)
    if not v:
        return None
    m = re.match(r"^(\d{4}-\d{2}-\d{2})", v)
    return m.group(1) if m else None


def zip5(v):
    v = s(v)
    if not v:
        return None
    m = re.match(r"^(\d{5})(?:\b|-|\d{4}$)", v)
    return m.group(1) if m else None


def match_keywords(name):
    toks = re.findall(r"[A-Z0-9]+", (name or "").upper())
    found = set()
    for t in toks:
        kw = TOKEN_TO_KW.get(t)
        if kw:
            found.add(kw)
    return [k for k in KEYWORDS if k in found]


def base(st, eid, name, typ, status, formed):
    return {"registry_state": st, "entity_id": eid, "name": name, "type": typ, "status": status, "formed": formed,
            "street": None, "city": None, "state": None, "zip5": None, "country": None, "addr_kind": None,
            "jurisdiction": None}


def norm_ny(r):
    e = base("NY", s(r.get("dos_id")), s(r.get("current_entity_name")), s(r.get("entity_type")), None,
             iso_date(r.get("initial_dos_filing_date")))
    e["jurisdiction"] = s(r.get("jurisdiction"))
    e["county"] = s(r.get("county"))
    if s(r.get("location_address_1")) or s(r.get("location_city")):
        p, e["addr_kind"] = "location_", "location"
    elif s(r.get("dos_process_address_1")) or s(r.get("dos_process_city")):
        p, e["addr_kind"] = "dos_process_", "service_of_process"
    else:
        return e
    e["street"] = join_street(r.get(p + "address_1"), r.get(p + "address_2"))
    e["city"] = s(r.get(p + "city"))
    e["state"] = s(r.get(p + "state"))
    e["zip5"] = zip5(r.get(p + "zip"))
    return e


def norm_co(r):
    e = base("CO", s(r.get("entityid")), s(r.get("entityname")), s(r.get("entitytype")), s(r.get("entitystatus")),
             iso_date(r.get("entityformdate")))
    e["jurisdiction"] = s(r.get("jurisdictonofformation"))
    if s(r.get("principaladdress1")) or s(r.get("principalcity")):
        p, e["addr_kind"] = "principal", "principal"
    elif s(r.get("mailingaddress1")) or s(r.get("mailingcity")):
        p, e["addr_kind"] = "mailing", "mailing"
    else:
        return e
    e["street"] = join_street(r.get(p + "address1"), r.get(p + "address2"))
    e["city"] = s(r.get(p + "city"))
    e["state"] = s(r.get(p + "state"))
    e["zip5"] = zip5(r.get(p + "zipcode"))
    e["country"] = s(r.get(p + "country"))
    return e


def norm_or(rows):
    """rows: all role rows for one registry_number."""
    r0 = rows[0]
    e = base("OR", s(r0.get("registry_number")), s(r0.get("business_name")), s(r0.get("entity_type")), None,
             iso_date(r0.get("registry_date")))
    e["jurisdiction"] = s(r0.get("jurisdiction"))
    e["or_entity_of_record_reg_number"] = s(r0.get("entity_of_record_reg_number"))
    pick = None
    for kind, label in (("PRINCIPAL PLACE OF BUSINESS", "principal"), ("MAILING ADDRESS", "mailing")):
        for r in rows:
            if s(r.get("associated_name_type")) == kind and (s(r.get("address")) or s(r.get("city"))):
                pick = (r, label)
                break
        if pick:
            break
    if pick:
        r, e["addr_kind"] = pick
        e["street"] = join_street(r.get("address"), r.get("address_continued"))
        e["city"] = s(r.get("city"))
        e["state"] = s(r.get("state"))
        e["zip5"] = zip5(r.get("zip"))
    return e


def norm_ct(r):
    e = base("CT", s(r.get("accountnumber")), s(r.get("name")), s(r.get("business_type")), s(r.get("status")),
             iso_date(r.get("date_registration")))
    e["jurisdiction"] = s(r.get("citizenship"))
    street = join_street(r.get("billingstreet"), r.get("billing_unit"))
    if street or s(r.get("billingcity")):
        e["addr_kind"] = "billing"
        e["street"] = street
        e["city"] = s(r.get("billingcity"))
        e["state"] = s(r.get("billingstate"))
        e["zip5"] = zip5(r.get("billingpostalcode"))
        e["country"] = s(r.get("billingcountry"))
    nc = s(r.get("naics_code"))
    m = re.search(r"\((\d{2,6})\)\s*$", nc or "")
    e["naics"] = m.group(1) if m else None
    e["naics_label"] = nc
    g = r.get("geo_location")
    e["lat"] = e["lon"] = None
    if isinstance(g, dict) and isinstance(g.get("coordinates"), list) and len(g["coordinates"]) == 2:
        try:
            e["lon"], e["lat"] = float(g["coordinates"][0]), float(g["coordinates"][1])
        except (TypeError, ValueError):
            pass
    return e


def norm_tx(r):
    e = base("TX", s(r.get("taxpayer_number")), s(r.get("taxpayer_name")), s(r.get("taxpayer_organizational_type")),
             s(r.get("sos_status_code")), iso_date(r.get("sos_charter_date")))
    e["sos_file_number"] = s(r.get("secretary_of_state_sos_or_coa_file_number"))
    e["tx_right_to_transact_code"] = s(r.get("right_to_transact_business_code"))
    if s(r.get("taxpayer_address")) or s(r.get("taxpayer_city")):
        e["addr_kind"] = "taxpayer_address"
        e["street"] = s(r.get("taxpayer_address"))
        e["city"] = s(r.get("taxpayer_city"))
        e["state"] = s(r.get("taxpayer_state"))
        e["zip5"] = zip5(r.get("taxpayer_zip"))
    return e


NORM = {"NY": norm_ny, "CO": norm_co, "CT": norm_ct, "TX": norm_tx}


def is_active(e):
    st = e["registry_state"]
    if st in ("NY", "OR", "TX"):
        return True  # active-only lists by publisher definition; basis stated per state
    if st == "CO":
        return e["status"] in ("Good Standing", "Exists")
    if st == "CT":
        return e["status"] == "Active"
    return False


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--raw-dir", default=DEFAULT_RAW)
    ap.add_argument("--stage-dir", default=DEFAULT_STAGE)
    ap.add_argument("--retrieved", default=dt.date.today().isoformat())
    ap.add_argument("--states", default=",".join(ORDER))
    ap.add_argument("--keep-raw", action="store_true")
    a = ap.parse_args()
    states = [x.strip().upper() for x in a.states.split(",") if x.strip()]
    os.makedirs(a.raw_dir, exist_ok=True)
    os.makedirs(a.stage_dir, exist_ok=True)

    meta, entities, stats, prov_sources = {}, {}, {}, []
    for st in states:
        src = SOURCES[st]
        as_of, total, lic = metadata(src)
        meta[st] = {"as_of": as_of, "total": total, "licence_field": lic}
        log("%s %s/%s: %d rows, rows updated %s, licence field %s" % (st, src["domain"], src["id"], total, as_of, lic))
        pulled = {}
        for term in PULL_TERMS:
            pulled[term] = pull(st, src, term, a.raw_dir)

        # hash raw pulls in fixed order and normalise
        h = hashlib.sha256()
        nbytes = 0
        seen_rows = 0
        ents = {}
        or_rows = {}
        for term in PULL_TERMS:
            fn = os.path.join(a.raw_dir, "%s_%s.jsonl" % (st, term))
            with open(fn, "rb") as f:
                for line in f:
                    h.update(line)
                    nbytes += len(line)
                    seen_rows += 1
                    r = json.loads(line)
                    if st == "OR":
                        rid = s(r.get("registry_number"))
                        if rid is None:
                            continue
                        key = (rid, s(r.get("associated_name_type")), s(r.get("address")), s(r.get("city")),
                               s(r.get("zip")))
                        or_rows.setdefault(rid, {})[key] = r
                    else:
                        e = NORM[st](r)
                        if e["entity_id"] is None:
                            continue
                        ents[e["entity_id"]] = e
        if st == "OR":
            for rid, d in or_rows.items():
                ents[rid] = norm_or(list(d.values()))
        unique_pulled = len(ents)
        kept = {}
        for eid, e in ents.items():
            kws = match_keywords(e["name"])
            if kws:
                e["kw"] = kws
                kept[eid] = e
        entities[st] = kept
        stats[st] = {"rows_source": total, "rows_pulled": seen_rows, "entities_pulled": unique_pulled,
                     "entities_kept": len(kept), "pulled_by_term": pulled}
        log("%s: pulled %d rows -> %d unique ids -> %d kept (whole-word)" % (st, seen_rows, unique_pulled, len(kept)))
        prov_sources.append({
            "url": "https://%s/resource/%s.json" % (src["domain"], src["id"]),
            "file": "%s_<TERM>.jsonl (%d filtered SODA pulls, upper(%s) like '%%TERM%%')" % (st, len(PULL_TERMS), src["name_col"]),
            "retrieved": a.retrieved, "bytes": nbytes, "sha256": h.hexdigest(), "source_as_of": as_of,
            "state": st, "title": src["title"], "publisher": src["publisher"],
            "metadata_url": "https://%s/api/views/%s.json" % (src["domain"], src["id"]),
            "licence": src["licence"], "refresh": src["refresh"],
        })

    # ---------- stage ----------
    stage_fn = os.path.join(a.stage_dir, "entities.jsonl.gz")
    tmp = stage_fn + ".tmp"
    n_out = 0
    field_order = ["registry_state", "entity_id", "name", "type", "status", "formed", "street", "city", "state",
                   "zip5", "country", "addr_kind", "jurisdiction", "kw", "county", "sos_file_number",
                   "tx_right_to_transact_code", "or_entity_of_record_reg_number", "naics", "naics_label", "lat", "lon"]
    with gzip.open(tmp, "wt", encoding="utf-8") as out:
        for st in states:
            for eid in sorted(entities[st]):
                e = entities[st][eid]
                rec = {k: e[k] for k in field_order if k in e}
                out.write(json.dumps(rec, ensure_ascii=False, separators=(",", ":")) + "\n")
                n_out += 1
    os.replace(tmp, stage_fn)
    log("stage: %d rows -> %s" % (n_out, stage_fn))

    # ---------- web: counts by state x keyword ----------
    rows = []
    for st in states:
        ents = list(entities[st].values())
        basis = SOURCES[st]["active_basis"]
        for kw in ["any"] + KEYWORDS:
            sel = ents if kw == "any" else [e for e in ents if kw in e["kw"]]
            rows.append([st, kw, len(sel), sum(1 for e in sel if is_active(e)), basis])
    as_ofs = sorted(v["as_of"] for v in meta.values() if v["as_of"])
    web = {
        "dataset": DATASET,
        "title": "State business registries: aerospace, transport and logistics entity counts",
        "source_url": "; ".join("https://%s/resource/%s.json" % (SOURCES[st]["domain"], SOURCES[st]["id"]) for st in states),
        "retrieved": a.retrieved,
        "source_as_of": ", ".join("%s %s" % (st, meta[st]["as_of"]) for st in states),
        "note": ("Counts of registry entities whose name contains the keyword as a whole word (variants listed in the "
                 "provenance file). 'any' = entities matching at least one keyword; an entity matching several keywords "
                 "is counted under each. NY, OR and TX publish active-only lists; CO and CT include all statuses, and "
                 "'active' uses the stated basis per state. Counts are per registry, so a company registered in two "
                 "states is counted in both. 'air' also matches HVAC names (AIR CONDITIONING) and 'defense' matches "
                 "legal/self-defense names; no further exclusion is applied. TX is the Comptroller's franchise-tax file, "
                 "not a Secretary of State registry. No entity rows are published here; the full table is in the stage file."),
        "cols": ["state", "keyword", "entities", "active", "active_basis"],
        "rows": rows,
    }
    os.makedirs(os.path.dirname(WEB_PATH), exist_ok=True)
    with open(WEB_PATH, "w", encoding="utf-8") as f:
        json.dump(web, f, ensure_ascii=False, indent=1)
    log("web: %d rows -> %s (%d bytes)" % (len(rows), WEB_PATH, os.path.getsize(WEB_PATH)))

    # ---------- provenance ----------
    variants_txt = "; ".join("%s = %s" % (k, ", ".join(v)) for k, v in KEYWORD_VARIANTS.items())
    prov = {
        "dataset": DATASET,
        "title": "State business-entity registries (NY, CO, OR, CT, TX), aerospace/transport/logistics names",
        "publisher": "; ".join("%s: %s" % (st, SOURCES[st]["publisher"]) for st in states),
        "sources": prov_sources,
        "licence": " | ".join("%s: %s" % (st, SOURCES[st]["licence"]) for st in states),
        "refresh": "; ".join("%s %s" % (st, SOURCES[st]["refresh"]) for st in states),
        "filters": ("Server side, per state and per term, rows whose upper(name) contains one of %s (AERO also returns "
                    "AEROSPACE names, AIR returns AIRCRAFT names). Client side, an entity is kept only when a name token "
                    "(split on any character other than A-Z/0-9) is a listed variant of one of the 15 keywords: %s. "
                    "All statuses are kept (CO and CT carry dissolved, forfeited and other inactive records; NY, OR and TX "
                    "are active-only lists). OR rows are grouped per registry_number and the address is taken from the "
                    "PRINCIPAL PLACE OF BUSINESS row, else the MAILING ADDRESS row. NY address is the location_* address "
                    "when present, else the service-of-process address. De-duplicated on the state's entity id. Agent, "
                    "officer, chairman and person-name columns, CT e-mails and ownership-survey flags are never fetched."
                    % (", ".join(PULL_TERMS), variants_txt)),
        "tables": {"entities": {
            "rows_source": sum(stats[st]["rows_source"] for st in states),
            "rows_kept": n_out,
            "rows_source_note": ("rows_source is the sum of the five datasets' total row counts at fetch time (count(*) "
                                 "per dataset); OR has one row per role, so its row total overstates OR entities about "
                                 "3x. by_state gives per-dataset totals, raw rows pulled by the server-side substring "
                                 "filter, unique ids pulled and entities kept after whole-word matching."),
            "by_state": stats,
            "fields": {
                "registry_state": "state whose registry issued the record (NY, CO, OR, CT, TX)",
                "entity_id": "registry id: NY dos_id, CO entityid, OR registry_number, CT accountnumber, TX taxpayer_number (11-digit Comptroller id)",
                "name": "entity name as published (whitespace trimmed); CO dissolved names carry the publisher's ', Dissolved <date>' suffix",
                "type": "entity type as published: NY entity_type, CO entitytype code (DLLC, DPC, FLLC...), OR entity_type, CT business_type, TX taxpayer_organizational_type raw code (code table not in the open portal)",
                "status": "status as published: CO entitystatus, CT status, TX sos_status_code raw code; null for NY and OR (active-only lists without a status column)",
                "formed": "ISO date: NY initial_dos_filing_date, CO entityformdate, OR registry_date, CT date_registration, TX sos_charter_date",
                "street": "street line(s) of the address named in addr_kind",
                "city": "city of that address", "state": "state of that address as published (2-letter for US)",
                "zip5": "first five digits of the published ZIP",
                "country": "country of the address (CO principal/mailing country, CT billingcountry); null where not given",
                "addr_kind": "which address the street/city/state/zip5 come from: location or service_of_process (NY), principal or mailing (CO, OR), billing (CT), taxpayer_address (TX)",
                "jurisdiction": "jurisdiction of formation as published (NY jurisdiction, CO jurisdictonofformation, OR jurisdiction, CT citizenship Domestic/Foreign); null for TX",
                "kw": "list of the 15 keywords matched as whole words in the name",
                "county": "NY only: county as published",
                "sos_file_number": "TX only: Secretary of State or certificate-of-authority file number (secretary_of_state_sos_or_coa_file_number)",
                "tx_right_to_transact_code": "TX only: right_to_transact_business_code raw code",
                "or_entity_of_record_reg_number": "OR only: registry number of the entity of record (links an assumed business name to its owning entity)",
                "naics": "CT only: NAICS code parsed from the brackets in naics_code (self-reported)",
                "naics_label": "CT only: naics_code text as published",
                "lat": "CT only: latitude from geo_location when published", "lon": "CT only: longitude from geo_location when published",
            }}},
        "keys": ["name", "street", "city", "state", "zip5", "entity_id (per registry_state)", "sos_file_number (TX)", "naics (CT)"],
        "gaps": [
            "OpenCorporates: the API (https://api.opencorporates.com/v0.4/) returned HTTP 401 without an API token and account sign-up leads to paid plans; not used. Its current share-alike licence text was not located, so no claim is made about it.",
            "Florida Sunbiz bulk files (https://dos.fl.gov/sunbiz/other-services/data-downloads/) are on a credentialed SFTP host (no SFTP client in the Python standard library) and carry FEI/EIN numbers the contract forbids storing; not fetched.",
            "Iowa: the former data.iowa.gov business-entity dataset returns 404 and no replacement was found. Washington: no Secretary of State entity dataset on data.wa.gov. Delaware, Illinois, Ohio, Maryland and Vermont portals have no entity registry on Socrata.",
            "NY (OPEN-NY Terms of Use) and OR (no licence named) terms were not read in full; confirm before any redistribution beyond internal use.",
            "TX organisation-type, SOS status and right-to-transact code tables are only in the account-gated FTACT record layout, so TX codes are kept raw and not translated. The TX file lists franchise taxpayers, not formations, and its address is the taxpayer address.",
            "NY addresses are mostly the service-of-process address (often a registered agent or law office), not the operating site; addr_kind says which.",
            "Whole-word matching misses fused brand names (e.g. JETBLUE, AIRBUS-style compounds not in the variant list) and still includes off-sector names ('air' in HVAC names, 'defense' in legal or self-defense names, 'fuel' in nutrition names).",
            "The same company registered in several states appears once per registry; no cross-state matching is done here.",
        ],
        "script": "data/public/fetch/state_registries.py",
    }
    os.makedirs(os.path.dirname(PROV_PATH), exist_ok=True)
    with open(PROV_PATH, "w", encoding="utf-8") as f:
        json.dump(prov, f, ensure_ascii=False, indent=1)
    log("provenance -> %s" % PROV_PATH)

    if not a.keep_raw:
        for st in states:
            for term in PULL_TERMS:
                fn = os.path.join(a.raw_dir, "%s_%s.jsonl" % (st, term))
                if os.path.exists(fn):
                    os.remove(fn)
        log("raw pulls deleted (sample/ kept)")


if __name__ == "__main__":
    main()
