#!/usr/bin/env python3
"""fmcsa_census: FMCSA motor carrier census + broker operating authority, for the Arrive Logistics tool.

Source (publisher: Federal Motor Carrier Safety Administration, on data.transportation.gov, Socrata SODA2 API,
no key or app token used):
  * az4n-8mr2  "Company Census File" (MCMIS census, updated daily)
      https://data.transportation.gov/d/az4n-8mr2
  * inys-ebih  "Motus Carrier - All With History" (operating authority, current Motus system, updated daily)
      https://data.transportation.gov/d/inys-ebih
  * 6eyk-hxee  "Carrier - All With History" (legacy operating authority; publisher says last refreshed 2026-05-14
      and no longer updated)
      https://data.transportation.gov/d/6eyk-hxee

Filters (applied server side with SoQL, so only needed rows and columns are downloaded):
  carriers : census status_code='A' (active) AND carrier_operation='A' (interstate) AND classdef contains
             'AUTHORIZED FOR HIRE' AND power_units >= 10.  Officer names, phones, fax and e-mail are never requested.
  brokers  : union, keyed on USDOT number (str(int())), of
             - Motus rows with op_auth_type like 'Broker%' AND op_auth_status='Active'  (Motus wins on a duplicate)
             - legacy rows with broker_stat='A'  (legacy-only rows get authority_as_of 2026-05-14)
             enriched with: Motus active motor-carrier authority (carrier_authority_active) and the census record of
             the same USDOT number (census status, entity type, fleet size). Phones/fax are never requested.

Outputs:
  raw   : <raw-dir>/*.json  (one file per API page; deleted at the end unless --keep-raw; sample/ is never touched)
  stage : <stage-dir>/carriers.jsonl.gz, <stage-dir>/brokers.jsonl.gz  (one JSON object per line)
  web   : data/public/web/fmcsa_census.json  (top 500 plausible, non-individual, non-passenger for-hire carriers by
          power units, plus carrier and broker counts by state)
  prov  : data/public/provenance/fmcsa_census.json

Usage: python3 data/public/fetch/fmcsa_census.py [--raw-dir DIR] [--stage-dir DIR] [--reuse-raw] [--keep-raw]
Python 3.9 standard library only. Calls are spaced >= 7 s apart and back off on "too many requests".
"""
import argparse
import collections
import datetime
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

DS = "fmcsa_census"
HOME = os.path.expanduser("~")
DEFAULT_RAW = os.path.join(HOME, "ATL", "public-data-cache", "raw", DS)
DEFAULT_STAGE = os.path.join(HOME, "ATL", "public-data-cache", "stage", DS)
REPO = os.path.abspath(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", ".."))
WEB_OUT = os.path.join(REPO, "data", "public", "web", DS + ".json")
PROV_OUT = os.path.join(REPO, "data", "public", "provenance", DS + ".json")

HOST = "https://data.transportation.gov"
UA = "ATL-public-data/1.0"
PAGE = 50000
SPACING = 7.0
RETRIEVED = datetime.date.today().isoformat()
LEGACY_FROZEN = "2026-05-14"  # from the 6eyk-hxee description: "last refreshed on 05/14/2026"

CENSUS, MOTUS, LEGACY = "az4n-8mr2", "inys-ebih", "6eyk-hxee"

CRGO = ["genfreight", "household", "metalsheet", "motoveh", "drivetow", "logpole", "bldgmat", "mobilehome",
        "machlrg", "produce", "liqgas", "intermodal", "passengers", "oilfield", "livestock", "grainfeed",
        "coalcoke", "meat", "garbage", "usmail", "chem", "drybulk", "coldfood", "beverages", "paperprod",
        "utility", "farmsupp", "construct", "waterwell", "cargoothr"]

CARRIER_COLS = (["dot_number", "legal_name", "dba_name", "status_code", "carrier_operation", "classdef", "carship",
                 "business_org_desc", "dun_bradstreet_no", "hm_ind", "power_units", "truck_units", "bus_units",
                 "total_drivers", "total_cdl", "fleetsize", "mcs150_date", "mcs150_mileage", "mcs150_mileage_year",
                 "add_date", "safety_rating", "safety_rating_date", "phy_street", "phy_city", "phy_state",
                 "phy_zip", "phy_country", "docket1prefix", "docket1", "docket1_status_code", "docket2prefix",
                 "docket2", "docket2_status_code", "docket3prefix", "docket3", "docket3_status_code",
                 "crgo_cargoothr_desc"] + ["crgo_" + c for c in CRGO])
CARRIER_WHERE = ("status_code='A' AND carrier_operation='A' AND classdef like '%AUTHORIZED FOR HIRE%' "
                 "AND power_units::number >= 10")

MOTUS_COLS = ["docket_number", "usdot_number", "op_auth_type", "op_auth_status", "bond_req", "bond_file",
              "bipd_file", "cargo_file", "legal_name", "dba_name", "bus_street_po", "bus_city", "bus_state_code",
              "bus_ctry_code", "bus_zip_code"]
MOTUS_BROKER_WHERE = "op_auth_type like 'Broker%' AND op_auth_status='Active'"
MOTUS_MC_WHERE = "op_auth_status='Active' AND op_auth_type like '%Motor Carrier%'"

LEGACY_COLS = ["docket_number", "dot_number", "common_stat", "contract_stat", "broker_stat", "property_chk",
               "hhg_chk", "bond_req", "bond_file", "bipd_file", "cargo_file", "legal_name", "dba_name",
               "bus_street_po", "bus_city", "bus_state_code", "bus_ctry_code", "bus_zip_code"]
LEGACY_WHERE = "broker_stat='A'"

CENSUS_LOOKUP_COLS = ["dot_number", "status_code", "carship", "classdef", "carrier_operation", "power_units",
                      "total_drivers", "mcs150_date", "legal_name", "dba_name", "business_org_desc", "phy_city",
                      "phy_state", "phy_zip", "phy_country"]
CENSUS_B_WHERE = "carship like '%B%'"

CARSHIP = {"C": "carrier", "S": "shipper", "B": "broker", "R": "registrant", "F": "freight_forwarder",
           "I": "intermodal_equipment_provider", "T": "cargo_tank"}

# words that mark a business (not a personal) name; used only to keep sole proprietors out of the web file
BIZ_WORDS = set("""INC INCORPORATED LLC L.L.C LLC. CORP CORPORATION CO COMPANY LTD LIMITED LP LLP PLLC PC
TRUCKING TRUCK TRUCKS TRUCKLINES TRANSPORT TRANSPORTS TRANSPORTATION TRANSIT EXPRESS LOGISTICS FREIGHT LINES LINE
CARRIER CARRIERS SERVICES SERVICE ENTERPRISES ENTERPRISE GROUP HAULING HAULERS SYSTEMS DELIVERY DISTRIBUTION
CARTAGE MOVING STORAGE TANK TANKLINES FARMS FARM INDUSTRIES HOLDINGS SOLUTIONS AMERICA USA INTERNATIONAL
TRANSFER BROS BROTHERS SONS AND &""".split())


def log(*a):
    print(time.strftime("%H:%M:%S"), *a, flush=True)


class Client:
    def __init__(self):
        self.last = 0.0
        self.calls = 0

    def get(self, url):
        for attempt in range(8):
            wait = self.last + SPACING - time.time()
            if wait > 0:
                time.sleep(wait)
            self.last = time.time()
            self.calls += 1
            req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept": "application/json"})
            try:
                with urllib.request.urlopen(req, timeout=600) as r:
                    body = r.read()
                    status = r.status
            except urllib.error.HTTPError as e:
                body, status = e.read(), e.code
            except Exception as e:  # network hiccup
                log("  network error", repr(e)[:200], "retry", attempt + 1)
                time.sleep(15 * (attempt + 1))
                continue
            low = body[:400].lower()
            if status == 429 or b"too many requests" in low or b"too-many-requests" in low:
                log("  throttled, backing off", 10 * (attempt + 1), "s")
                time.sleep(10 * (attempt + 1))
                continue
            if status >= 500:
                log("  server error", status, "retry")
                time.sleep(20 * (attempt + 1))
                continue
            if status != 200:
                raise RuntimeError("HTTP %s for %s: %s" % (status, url, body[:300]))
            return body
        raise RuntimeError("gave up after retries: " + url)


def soql_url(ds, params):
    return "%s/resource/%s.json?%s" % (HOST, ds, urllib.parse.urlencode(params, quote_via=urllib.parse.quote))


def pull(client, raw_dir, tag, ds, select, where, order=":id", reuse=False):
    """Page through a filtered SODA2 query; save each page raw; return (rows, source_entry)."""
    man_path = os.path.join(raw_dir, tag + ".manifest.json")
    if reuse and os.path.exists(man_path):
        man = json.load(open(man_path))
        rows = []
        for f in man["files"]:
            rows.extend(json.load(open(os.path.join(raw_dir, f))))
        log("reuse", tag, len(rows), "rows from", len(man["files"]), "raw pages")
        return rows, man["source"]
    count = int(json.loads(client.get(soql_url(ds, {"$select": "count(*)", "$where": where})))[0]["count"])
    log(tag, ": source count", count)
    rows, files, h, nbytes, off = [], [], hashlib.sha256(), 0, 0
    first_url = None
    while True:
        params = {"$select": ",".join(select), "$where": where, "$order": order, "$limit": PAGE, "$offset": off}
        url = soql_url(ds, params)
        first_url = first_url or url
        body = client.get(url)
        page = json.loads(body)
        if isinstance(page, dict):
            raise RuntimeError("API error for %s: %s" % (tag, str(page)[:300]))
        fn = "%s_p%02d.json" % (tag, len(files) + 1)
        with open(os.path.join(raw_dir, fn), "wb") as f:
            f.write(body)
        files.append(fn)
        h.update(body)
        nbytes += len(body)
        rows.extend(page)
        log("  page", len(files), "rows", len(page), "total", len(rows))
        if len(page) < PAGE:
            break
        off += PAGE
    if len(rows) != count:
        log("  WARNING row count", len(rows), "!= source count", count)
    src = {"url": first_url, "file": "%s_p*.json (%d page%s of SODA2 JSON)" % (tag, len(files), "s" * (len(files) > 1)),
           "retrieved": RETRIEVED, "bytes": nbytes, "sha256": h.hexdigest(), "rows": len(rows),
           "rows_source_count": count, "dataset_id": ds}
    json.dump({"files": files, "source": src}, open(man_path, "w"))
    return rows, src


def view_meta(client, raw_dir, ds, reuse=False):
    p = os.path.join(raw_dir, "view_%s.json" % ds)
    if reuse and os.path.exists(p):
        body = open(p, "rb").read()
    else:
        body = client.get("%s/api/views/%s.json" % (HOST, ds))
        open(p, "wb").write(body)
    v = json.loads(body)
    ts = v.get("rowsUpdatedAt")
    upd = datetime.datetime.utcfromtimestamp(ts).strftime("%Y-%m-%dT%H:%M:%SZ") if ts else None
    return {"name": v.get("name"), "rows_updated_at": upd, "description": v.get("description") or "",
            "license": v.get("license"),
            "rights": ((v.get("metadata") or {}).get("custom_fields") or {}).get("Common Core 3", {}).get("Rights")}


# ---------------------------------------------------------------- normalisers
def s(v):
    if v is None:
        return None
    v = str(v).strip()
    return v or None


def s0(v):
    """Text field where the source writes zeros ('0', '00000') for 'none': those become null."""
    v = s(v)
    if v is None or set(v) <= {"0"}:
        return None
    return v


def num(v):
    v = s(v)
    if v is None:
        return None
    try:
        f = float(v)
    except ValueError:
        return None
    return int(f) if f == int(f) else f


def dot_key(v):
    """USDOT number as an unpadded string; null when blank or 0 (the source's placeholder for 'no USDOT')."""
    v = s(v)
    if v is None:
        return None
    try:
        n = int(float(v))
    except ValueError:
        return None
    return str(n) if n > 0 else None


MIN_YEAR = 1950


def year(v):
    """Calendar year, or null when blank, 0 (the source's placeholder) or not a plausible year (e.g. 1, 100, 1000)."""
    n = num(v)
    if n is None or not isinstance(n, int) or not MIN_YEAR <= n <= datetime.date.today().year + 1:
        return None
    return n


def ymd(v):
    v = s(v)
    if v and re.fullmatch(r"\d{8}", v):
        return "%s-%s-%s" % (v[:4], v[4:6], v[6:])
    return None


def zip5(v, country=None):
    """First 5 digits of a US ZIP; null for non-US addresses (their code is kept in postal_code) and for 00000."""
    v = s0(v)
    if not v or (s(country) or "US") != "US":
        return None
    m = re.match(r"^(\d{5})", v)
    return m.group(1) if m and m.group(1) != "00000" else None


def docket(prefix, number):
    """('MC','009153') -> 'MC9153'; 'MC009153' -> 'MC9153'; keeps 10-digit Motus dockets as published."""
    if number is None:
        return None
    raw = (s(prefix) or "") + (s(number) or "")
    m = re.fullmatch(r"([A-Z]+)0*(\d+)", raw.upper())
    return (m.group(1) + m.group(2)) if m else raw or None


def yn(v):
    v = s(v)
    return True if v == "Y" else False if v == "N" else None


def carship_list(v):
    v = s(v)
    if not v:
        return []
    return [CARSHIP.get(c.strip(), c.strip()) for c in v.split(";") if c.strip()]


def is_business_name(name):
    toks = set(re.split(r"[^A-Z0-9&.]+", (name or "").upper()))
    toks |= {t.rstrip(".") for t in toks}
    return bool(toks & BIZ_WORDS)


def norm_carrier(r):
    pu, tu, bu = num(r.get("power_units")), num(r.get("truck_units")), num(r.get("bus_units"))
    drv = num(r.get("total_drivers"))
    miles = num(r.get("mcs150_mileage"))
    classdef = s(r.get("classdef")) or ""
    classes = [c.strip() for c in classdef.split(";") if c.strip()]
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
    # passenger operator: more buses than trucks, or passengers is the only cargo flagged (FedEx, Swift etc. tick
    # 'passengers' among many property classes, so the flag alone does not make a passenger operator)
    passenger = (bu is not None and tu is not None and bu > tu) or (
        "passengers" in cargo and not [c for c in cargo if c not in ("passengers", "cargoothr")])
    bod = s(r.get("business_org_desc"))
    return {
        "dot_number": dot_key(r.get("dot_number")),
        "name": s0(r.get("legal_name")),
        "dba": s0(r.get("dba_name")),
        "street": s0(r.get("phy_street")),
        "city": s(r.get("phy_city")),
        "state": s(r.get("phy_state")),
        "zip5": zip5(r.get("phy_zip"), r.get("phy_country")),
        "postal_code": s0(r.get("phy_zip")),
        "country": s(r.get("phy_country")),
        "mc_number": mc,
        "dockets": dockets,
        "duns": s0(r.get("dun_bradstreet_no")),
        "status": s(r.get("status_code")),
        "carrier_operation": s(r.get("carrier_operation")),
        "interstate": s(r.get("carrier_operation")) == "A",
        "classdef": classes,
        "for_hire": "AUTHORIZED FOR HIRE" in classes,
        "exempt_for_hire": "EXEMPT FOR HIRE" in classes,
        "private_property": "PRIVATE PROPERTY" in classes,
        "carship": s(r.get("carship")),
        "entity_types": carship_list(r.get("carship")),
        "business_org": bod,
        "hm": yn(r.get("hm_ind")),
        "power_units": pu,
        "truck_units": tu,
        "bus_units": bu,
        "drivers": drv,
        "cdl_drivers": num(r.get("total_cdl")),
        "fleetsize_code": s0(r.get("fleetsize")),
        "mcs150_date": ymd(r.get("mcs150_date")),
        "mcs150_miles": miles if miles else None,
        "mcs150_miles_filed_zero": miles == 0,
        "mcs150_year": year(r.get("mcs150_mileage_year")),
        "add_date": ymd(r.get("add_date")),
        "safety_rating": s(r.get("safety_rating")),
        "safety_rating_date": ymd(r.get("safety_rating_date")),
        "cargo": cargo,
        "cargo_other_desc": s0(r.get("crgo_cargoothr_desc")),
        "passenger_operator": passenger,
        "pu_plausible": plausible,
        "individual_flag": (bod or "").upper() == "INDIVIDUAL" or (bod is None and not is_business_name(r.get("legal_name"))),
    }


def build_brokers(motus_b, motus_mc, legacy, census_by_dot, motus_asof):
    br = collections.OrderedDict()
    mc_active = set(dot_key(r.get("usdot_number")) for r in motus_mc if dot_key(r.get("usdot_number")))

    def key(dot, dk):
        return dot if dot else "docket:" + (dk or "?")

    for r in motus_b:
        dot = dot_key(r.get("usdot_number"))
        dk = docket(None, r.get("docket_number"))
        k = key(dot, dk)
        b = br.get(k)
        if b is None:
            b = br[k] = {
                "dot_number": dot, "mc_number": None, "mc_numbers": [],
                "name": s0(r.get("legal_name")), "dba": s0(r.get("dba_name")),
                "street": s0(r.get("bus_street_po")), "city": s(r.get("bus_city")),
                "state": s(r.get("bus_state_code")), "zip5": zip5(r.get("bus_zip_code"), r.get("bus_ctry_code")),
                "postal_code": s0(r.get("bus_zip_code")),
                "country": s(r.get("bus_ctry_code")),
                "authority_types": [], "authority_status": "Active", "authority_source": "motus",
                "in_motus": True, "in_legacy": False, "authority_as_of": motus_asof,
                "bond_required": yn(r.get("bond_req")), "bond_on_file": yn(r.get("bond_file")),
                "bipd_on_file_raw": s(r.get("bipd_file")), "cargo_ins_on_file": yn(r.get("cargo_file")),
                "carrier_authority_active": None,
            }
        t = s(r.get("op_auth_type"))
        if t and t not in b["authority_types"]:
            b["authority_types"].append(t)
        if dk and dk not in b["mc_numbers"]:
            b["mc_numbers"].append(dk)
        if yn(r.get("bond_file")):
            b["bond_on_file"] = True
    for b in br.values():
        prop = b["mc_numbers"][0] if b["mc_numbers"] else None
        b["mc_number"] = prop
        b["carrier_authority_active"] = (b["dot_number"] in mc_active) if b["dot_number"] else None

    legacy_only = 0
    legacy_also_motus = 0
    for r in legacy:
        dot = dot_key(r.get("dot_number"))
        dk = docket(None, r.get("docket_number"))
        k = key(dot, dk)
        carrier_auth = s(r.get("common_stat")) == "A" or s(r.get("contract_stat")) == "A"
        if k in br and br[k]["in_motus"]:
            b = br[k]
            if not b["in_legacy"]:
                legacy_also_motus += 1
            b["in_legacy"] = True
            if dk and dk not in b["mc_numbers"]:
                b["mc_numbers"].append(dk)
            continue
        b = br.get(k)
        if b is None:
            legacy_only += 1
            types = []
            if s(r.get("property_chk")) == "Y":
                types.append("Broker (legacy file; property)")
            if s(r.get("hhg_chk")) == "Y":
                types.append("Broker (legacy file; household goods)")
            b = br[k] = {
                "dot_number": dot, "mc_number": dk, "mc_numbers": [dk] if dk else [],
                "name": s0(r.get("legal_name")), "dba": s0(r.get("dba_name")),
                "street": s0(r.get("bus_street_po")), "city": s(r.get("bus_city")),
                "state": s(r.get("bus_state_code")), "zip5": zip5(r.get("bus_zip_code"), r.get("bus_ctry_code")),
                "postal_code": s0(r.get("bus_zip_code")),
                "country": s(r.get("bus_ctry_code")),
                "authority_types": types or ["Broker (legacy file)"], "authority_status": "Active",
                "authority_source": "legacy", "in_motus": False, "in_legacy": True,
                "authority_as_of": LEGACY_FROZEN,
                "bond_required": yn(r.get("bond_req")), "bond_on_file": yn(r.get("bond_file")),
                "bipd_on_file_raw": s(r.get("bipd_file")), "cargo_ins_on_file": yn(r.get("cargo_file")),
                "carrier_authority_active": carrier_auth or ((dot in mc_active) if dot else False),
            }
        else:  # second legacy row for the same USDOT
            if dk and dk not in b["mc_numbers"]:
                b["mc_numbers"].append(dk)
            b["carrier_authority_active"] = b["carrier_authority_active"] or carrier_auth
    for b in br.values():
        c = census_by_dot.get(b["dot_number"]) if b["dot_number"] else None
        b["census_found"] = c is not None
        b["census_status"] = s(c.get("status_code")) if c else None
        b["census_carship"] = s(c.get("carship")) if c else None
        b["census_entity_types"] = carship_list(c.get("carship")) if c else []
        b["census_power_units"] = num(c.get("power_units")) if c else None
        b["census_drivers"] = num(c.get("total_drivers")) if c else None
        b["census_mcs150_date"] = ymd(c.get("mcs150_date")) if c else None
        b["census_business_org"] = s(c.get("business_org_desc")) if c else None
        b["individual_flag"] = ((b["census_business_org"] or "").upper() == "INDIVIDUAL" or
                                (b["census_business_org"] is None and not is_business_name(b["name"])))
    return list(br.values()), legacy_only, legacy_also_motus


def write_jsonl_gz(path, rows):
    tmp = path + ".tmp"
    with gzip.open(tmp, "wt", encoding="utf-8") as f:
        for r in rows:
            f.write(json.dumps(r, ensure_ascii=False, separators=(",", ":")) + "\n")
    os.replace(tmp, path)


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--raw-dir", default=DEFAULT_RAW)
    ap.add_argument("--stage-dir", default=DEFAULT_STAGE)
    ap.add_argument("--reuse-raw", action="store_true", help="re-normalise from raw pages already on disk")
    ap.add_argument("--keep-raw", action="store_true", help="do not delete raw pages at the end")
    a = ap.parse_args()
    os.makedirs(a.raw_dir, exist_ok=True)
    os.makedirs(a.stage_dir, exist_ok=True)
    cl = Client()

    meta = {ds: view_meta(cl, a.raw_dir, ds, a.reuse_raw) for ds in (CENSUS, MOTUS, LEGACY)}
    for ds, m in meta.items():
        log("meta", ds, m["name"], "rowsUpdatedAt", m["rows_updated_at"])
    census_asof = (meta[CENSUS]["rows_updated_at"] or "")[:10] or None
    motus_asof = (meta[MOTUS]["rows_updated_at"] or "")[:10] or None

    carriers_raw, src_car = pull(cl, a.raw_dir, "census_carriers", CENSUS, CARRIER_COLS, CARRIER_WHERE,
                                 order="dot_number", reuse=a.reuse_raw)
    motus_b, src_mb = pull(cl, a.raw_dir, "motus_brokers", MOTUS, MOTUS_COLS, MOTUS_BROKER_WHERE, reuse=a.reuse_raw)
    motus_mc, src_mm = pull(cl, a.raw_dir, "motus_active_motor_carrier", MOTUS, ["usdot_number", "docket_number",
                            "op_auth_type"], MOTUS_MC_WHERE, reuse=a.reuse_raw)
    legacy, src_lg = pull(cl, a.raw_dir, "legacy_brokers", LEGACY, LEGACY_COLS, LEGACY_WHERE, reuse=a.reuse_raw)
    census_b, src_cb = pull(cl, a.raw_dir, "census_broker_entities", CENSUS, CENSUS_LOOKUP_COLS, CENSUS_B_WHERE,
                            order="dot_number", reuse=a.reuse_raw)
    census_by_dot = {dot_key(r.get("dot_number")): r for r in census_b}

    # census lookups for broker USDOT numbers not covered by the carship-B pull
    want = set()
    for r in motus_b:
        want.add(dot_key(r.get("usdot_number")))
    for r in legacy:
        want.add(dot_key(r.get("dot_number")))
    want.discard(None)
    missing = sorted((d for d in want if d not in census_by_dot), key=int)
    log("broker USDOTs", len(want), "not in carship-B census pull:", len(missing))
    lookup_path = os.path.join(a.raw_dir, "census_broker_lookup.manifest.json")
    src_lk = None
    if a.reuse_raw and os.path.exists(lookup_path):
        man = json.load(open(lookup_path))
        for f in man["files"]:
            for r in json.load(open(os.path.join(a.raw_dir, f))):
                census_by_dot[dot_key(r.get("dot_number"))] = r
        src_lk = man["source"]
    elif missing:
        files, h, nb, n = [], hashlib.sha256(), 0, 0
        first = None
        for i in range(0, len(missing), 400):
            chunk = missing[i:i + 400]
            url = soql_url(CENSUS, {"$select": ",".join(CENSUS_LOOKUP_COLS),
                                    "$where": "dot_number in (%s)" % ",".join(chunk), "$limit": PAGE})
            first = first or url
            body = cl.get(url)
            page = json.loads(body)
            fn = "census_broker_lookup_p%03d.json" % (len(files) + 1)
            open(os.path.join(a.raw_dir, fn), "wb").write(body)
            files.append(fn)
            h.update(body)
            nb += len(body)
            for r in page:
                census_by_dot[dot_key(r.get("dot_number"))] = r
            n += len(page)
            log("  lookup chunk", len(files), "asked", len(chunk), "found", len(page))
        src_lk = {"url": first.split("&%24where")[0] + "&$where=dot_number in (<chunks of 400 broker USDOT numbers>)",
                  "file": "census_broker_lookup_p*.json (%d pages)" % len(files), "retrieved": RETRIEVED,
                  "bytes": nb, "sha256": h.hexdigest(), "rows": n, "dataset_id": CENSUS}
        json.dump({"files": files, "source": src_lk}, open(lookup_path, "w"))

    # ------------------------------------------------------------ carriers
    carriers = [norm_carrier(r) for r in carriers_raw]
    seen, dup = set(), 0
    uniq = []
    for c in carriers:
        if c["dot_number"] in seen:
            dup += 1
            continue
        seen.add(c["dot_number"])
        uniq.append(c)
    carriers = uniq
    carriers.sort(key=lambda c: int(c["dot_number"]))
    write_jsonl_gz(os.path.join(a.stage_dir, "carriers.jsonl.gz"), carriers)
    log("stage carriers", len(carriers), "dup dropped", dup)

    # ------------------------------------------------------------ brokers
    brokers, legacy_only, legacy_also_motus = build_brokers(motus_b, motus_mc, legacy, census_by_dot, motus_asof)
    brokers.sort(key=lambda b: (int(b["dot_number"]) if b["dot_number"] else 10 ** 12, b["mc_number"] or ""))
    write_jsonl_gz(os.path.join(a.stage_dir, "brokers.jsonl.gz"), brokers)
    n_motus = sum(1 for b in brokers if b["in_motus"])
    log("stage brokers", len(brokers), "motus", n_motus, "legacy only", legacy_only)

    # ------------------------------------------------------------ web file
    elig = [c for c in carriers if c["pu_plausible"] and not c["passenger_operator"] and not c["individual_flag"]]
    elig.sort(key=lambda c: (-c["power_units"], int(c["dot_number"])))
    top = elig[:500]
    cols = ["dot_number", "name", "dba", "city", "state", "zip5", "country", "mc_number", "power_units", "truck_units",
            "drivers", "mcs150_miles", "mcs150_year", "mcs150_date", "safety_rating", "hm", "cargo", "carship"]
    rows = [[c[k] for k in cols] for c in top]
    by_state = collections.defaultdict(lambda: [0, 0, 0, 0])
    for c in carriers:
        k = (c["state"] or "", c["country"] or "")
        by_state[k][0] += 1
        if c["pu_plausible"] and not c["passenger_operator"]:
            by_state[k][1] += 1
    for b in brokers:
        k = (b["state"] or "", b["country"] or "")
        by_state[k][2] += 1
        if b["in_motus"]:
            by_state[k][3] += 1
    state_rows = sorted(([k[0] or None, k[1] or None] + v for k, v in by_state.items()),
                        key=lambda r: (r[1] != "US", r[1] or "", r[0] or ""))
    n_plaus = sum(1 for c in carriers if c["pu_plausible"])
    n_pass = sum(1 for c in carriers if c["passenger_operator"])
    n_ind = sum(1 for c in carriers if c["individual_flag"])
    min_pu = top[-1]["power_units"] if top else None
    safer_tpl = ("https://safer.fmcsa.dot.gov/query.asp?searchtype=ANY&query_type=queryCarrierSnapshot"
                 "&query_param=USDOT&query_string={dot_number}")
    web = {
        "dataset": DS,
        "title": "FMCSA motor carrier census: largest active for-hire carriers, and carriers/brokers by state",
        "source_url": "https://data.transportation.gov/d/az4n-8mr2",
        "retrieved": RETRIEVED,
        "source_as_of": census_asof,
        "note": ("Rows: the top %d of %d active interstate authorized-for-hire carriers with >= 10 power units in the "
                 "FMCSA Company Census (as of %s), ranked by self-reported power units, after dropping rows that fail "
                 "a plausibility check (drivers >= 1, power units <= 3 x drivers, MCS-150 mileage >= 1,000 miles per power "
                 "unit, power units <= 150,000; %d of %d pass), passenger operators (bus units > truck units, or passengers the only cargo "
                 "flag; %d) and sole proprietors (business organisation INDIVIDUAL, or no business word in the name when "
                 "the organisation field is blank; %d). Smallest fleet shown: %s power units. Power units, drivers and "
                 "mileage are as filed on the carrier's MCS-150 (mcs150_date = filing date; mcs150_miles null when "
                 "filed as 0). mc_number is the census MC docket (active one preferred). cargo = census cargo flags. "
                 "carship = FMCSA entity type letters (C carrier, B broker, S shipper, F freight forwarder, T cargo "
                 "tank, R registrant, I intermodal equipment provider). safety_rating S/C/U = Satisfactory/Conditional/"
                 "Unsatisfactory, null = unrated. No revenue is published: none is shown. Per-carrier detail: FMCSA "
                 "SAFER Company Snapshot, link %s (one lookup at a time; not scraped). state_counts: per physical/"
                 "business state, carriers = all %d active interstate for-hire carriers with >= 10 power units, "
                 "carriers_plausible = those passing the plausibility check (passenger operators excluded), brokers = "
                 "%d active property/household-goods broker authorities (USDOT union of the FMCSA Motus authority "
                 "file and the legacy authority file frozen 2026-05-14; %d are legacy-only and may have lapsed "
                 "since), brokers_motus = those confirmed active in the current Motus file.")
                % (len(top), len(carriers), census_asof, n_plaus, len(carriers), n_pass, n_ind, min_pu, safer_tpl,
                   len(carriers), len(brokers), legacy_only),
        "cols": cols,
        "rows": rows,
        "state_cols": ["state", "country", "carriers", "carriers_plausible", "brokers", "brokers_motus"],
        "state_counts": state_rows,
        "safer_url_template": safer_tpl,
    }
    os.makedirs(os.path.dirname(WEB_OUT), exist_ok=True)
    with open(WEB_OUT, "w") as f:
        json.dump(web, f, ensure_ascii=False, separators=(",", ":"))
    log("web rows", len(rows), "states", len(state_rows), "bytes", os.path.getsize(WEB_OUT))

    # ------------------------------------------------------------ provenance
    src_car["source_as_of"] = census_asof
    src_cb["source_as_of"] = census_asof
    if src_lk:
        src_lk["source_as_of"] = census_asof
    src_mb["source_as_of"] = motus_asof
    src_mm["source_as_of"] = motus_asof
    src_lg["source_as_of"] = LEGACY_FROZEN
    src_lg["note"] = ("Publisher description: 'last refreshed on 05/14/2026 and will no longer be updated'. "
                      "The portal's rowsUpdatedAt reads %s (a platform timestamp), so the publisher's stated date is used."
                      % meta[LEGACY]["rows_updated_at"])
    src_car["note"] = "Census carriers; dataset rowsUpdatedAt %s." % meta[CENSUS]["rows_updated_at"]
    src_cb["note"] = "Census records with entity type B (broker), all statuses; used only to enrich the broker table."
    src_mb["note"] = "Motus active broker authorities; dataset rowsUpdatedAt %s." % meta[MOTUS]["rows_updated_at"]
    src_mm["note"] = "Motus active motor-carrier authorities (3 columns); used only for brokers' carrier_authority_active."
    if src_lk:
        src_lk["note"] = "Census lookups by USDOT number for broker USDOTs not in the entity-type-B pull."
    sources = [x for x in (src_car, src_mb, src_lg, src_mm, src_cb, src_lk) if x]

    car_fields = {
        "dot_number": "USDOT number, unpadded string (census dot_number). Key.",
        "name": "Legal name as filed (census legal_name). Sole proprietors file personal names: see individual_flag.",
        "dba": "Doing-business-as name (census dba_name); null when blank or 0.",
        "street": "Physical street (census phy_street).", "city": "Physical city (phy_city).",
        "state": "Physical state/province code (phy_state).", "zip5": "First 5 digits of phy_zip for US addresses; null otherwise and for 00000.",
        "postal_code": "phy_zip as published (ZIP+4 or Canadian/Mexican postal code); null when blank or all zeros.",
        "country": "Physical country (phy_country): US, CA, MX.",
        "mc_number": "First MC docket among census docket1-3 with status A, else first MC docket; 'MC'+digits, leading zeros dropped.",
        "dockets": "All census dockets (MC/FF/MX) with status A/I, de-duplicated.",
        "duns": "Dun & Bradstreet number as published (dun_bradstreet_no); null when blank or 0 (the census writes 0 for 'none').",
        "status": "Census status_code (A = active; all rows are A).",
        "carrier_operation": "A interstate (all rows), B intrastate hazmat, C intrastate non-hazmat.",
        "interstate": "carrier_operation == 'A'.",
        "classdef": "Census classification list (AUTHORIZED FOR HIRE, EXEMPT FOR HIRE, PRIVATE PROPERTY, PRIVATE PASSENGER..., government, OTHER).",
        "for_hire": "classdef contains AUTHORIZED FOR HIRE (true for all rows).",
        "exempt_for_hire": "classdef contains EXEMPT FOR HIRE.",
        "private_property": "classdef contains PRIVATE PROPERTY (also hauls its own goods).",
        "carship": "Census entity type letters as published (C carrier, S shipper, B broker, R registrant, F freight forwarder, I intermodal equipment provider, T cargo tank; per MCMIS dictionary Rev 8).",
        "entity_types": "carship decoded to words.",
        "business_org": "Census business_org_desc (CORPORATION, PARTNERSHIP, INDIVIDUAL; dictionary: from reviews only, often blank).",
        "hm": "Hazmat indicator (hm_ind Y/N).",
        "power_units": "Total power units, integer, self-reported on MCS-150 (power_units). Often implausible: see pu_plausible.",
        "truck_units": "Total trucks (truck_units).", "bus_units": "Total buses (bus_units).",
        "drivers": "Total drivers, interstate + intrastate (total_drivers).", "cdl_drivers": "Total CDL drivers (total_cdl).",
        "fleetsize_code": "MCMIS fleet size letter code (fleetsize); null when blank or 0.",
        "mcs150_date": "Date of last MCS-150 filing, ISO (mcs150_date).",
        "mcs150_miles": "Annual vehicle miles reported on MCS-150 (mcs150_mileage); null when blank or filed as 0.",
        "mcs150_miles_filed_zero": "True when mcs150_mileage was filed as 0.",
        "mcs150_year": "Calendar year of the mileage (mcs150_mileage_year); null when blank, 0 (the census placeholder for 'no year') or not a plausible year (before %d or after next year; the census has a few values such as 1, 100 and 1000)." % MIN_YEAR,
        "add_date": "Date the census record was added, ISO.",
        "safety_rating": "S satisfactory, C conditional, U unsatisfactory, null unrated (safety_rating).",
        "safety_rating_date": "Date of the rating, ISO.",
        "cargo": "Cargo classes flagged X in the census crgo_* columns, column name without the crgo_ prefix (genfreight, coldfood, metalsheet, ...).",
        "cargo_other_desc": "Free-text other cargo (crgo_cargoothr_desc); null when blank or 0.",
        "passenger_operator": "Derived: bus_units > truck_units, or passengers is the only cargo class flagged (besides other).",
        "pu_plausible": "Derived plausibility check of the self-reported size: drivers >= 1 AND power_units <= 3 x drivers AND mcs150_mileage >= 1,000 x power_units (at least 1,000 miles per unit per year) AND power_units <= 150,000.",
        "individual_flag": "Derived: business_org INDIVIDUAL, or business_org blank and the legal name has no business word (INC, LLC, TRUCKING, ...). Rows flagged are kept in stage for matching only and never shown in web files.",
    }
    br_fields = {
        "dot_number": "USDOT number, unpadded string (Motus usdot_number / legacy dot_number). Key; null when the authority row has none or 0 (the legacy file writes 0 for 'no USDOT'); such rows are keyed on their docket instead, one row per docket.",
        "mc_number": "Broker docket: first Motus broker docket, else legacy docket_number; 'MC'+digits, leading zeros dropped (Motus 8-digit dockets as published).",
        "mc_numbers": "All broker dockets seen for this USDOT in either file.",
        "name": "Legal name from the authority file (Motus when present, else legacy).", "dba": "DBA name from the authority file.",
        "street": "Business street (bus_street_po).", "city": "Business city.", "state": "Business state code.",
        "zip5": "First 5 of bus_zip_code for US addresses; null otherwise.", "postal_code": "bus_zip_code as published.", "country": "Business country code.",
        "authority_types": "Motus op_auth_type values held (Broker of Property / Broker of Household Goods); legacy-only rows say 'Broker (legacy file; property|household goods)' from property_chk/hhg_chk.",
        "authority_status": "Always 'Active' (filter).",
        "authority_source": "'motus' if an active Motus broker authority exists, else 'legacy'.",
        "in_motus": "Active broker authority in the Motus file.", "in_legacy": "broker_stat = A in the legacy file.",
        "authority_as_of": "Motus dataset update date for motus rows; 2026-05-14 (legacy freeze) for legacy-only rows.",
        "bond_required": "Surety bond/trust fund required (bond_req Y/N).",
        "bond_on_file": "BMC-84/85 bond or trust fund on file (bond_file Y/N).",
        "bipd_on_file_raw": "BI&PD insurance on file, text as published (bipd_file). Both dictionaries say 'in thousands', but Motus values look like dollars (e.g. 1000000.000) while legacy look like thousands (e.g. 00750): units differ by file, so kept raw.",
        "cargo_ins_on_file": "Cargo insurance on file (cargo_file Y/N).",
        "carrier_authority_active": "Also holds active motor-carrier authority: Motus active 'Motor Carrier' OA for the same USDOT, or legacy common_stat/contract_stat = A.",
        "census_found": "A census record exists for the USDOT.",
        "census_status": "Census status_code (A active, I inactive, P pending). Legacy-only brokers with census status I are probably no longer operating.",
        "census_carship": "Census entity type letters.", "census_entity_types": "census_carship decoded.",
        "census_power_units": "Census power units (self-reported).", "census_drivers": "Census total drivers.",
        "census_mcs150_date": "Census last MCS-150 date.", "census_business_org": "Census business_org_desc.",
        "individual_flag": "Derived as for carriers; stage only, never surfaced.",
    }
    cen_b_status = collections.Counter(b["census_status"] for b in brokers)
    lo_status = collections.Counter(b["census_status"] for b in brokers if not b["in_motus"])
    prov = {
        "dataset": DS,
        "title": "FMCSA motor carrier census (active interstate for-hire carriers >= 10 power units) and active broker authority",
        "publisher": "Federal Motor Carrier Safety Administration (US DOT), published on data.transportation.gov",
        "sources": sources,
        "licence": ("No licence text published. data.transportation.gov metadata: license = %s, Common Core 'Rights' = '%s', "
                    "publisher FMCSA (US federal government data, public domain under 17 U.S.C. 105). Dataset pages: "
                    "https://data.transportation.gov/d/az4n-8mr2 , https://data.transportation.gov/d/inys-ebih , "
                    "https://data.transportation.gov/d/6eyk-hxee . FMCSA's own site terms could not be read "
                    "(fmcsa.dot.gov answers 403 to scripts)." % (meta[CENSUS]["license"], meta[CENSUS]["rights"])),
        "refresh": ("Census (az4n-8mr2) and Motus authority (inys-ebih): daily (Motus dictionary: targeted daily by "
                    "9:30 AM Eastern). Legacy authority (6eyk-hxee): frozen, last refreshed 2026-05-14. Re-run weekly."),
        "filters": ("carriers: census rows with status_code A (active), carrier_operation A (interstate), classdef "
                    "containing AUTHORIZED FOR HIRE and power_units >= 10, filtered server side (%d source rows, all "
                    "kept; %d duplicate USDOT dropped). brokers: every USDOT holding an active broker operating authority: "
                    "Motus op_auth_type 'Broker of Property (Except Household Goods)' or 'Broker of Household Goods' "
                    "with op_auth_status Active (%d authority rows), unioned with legacy rows broker_stat = A (%d rows); "
                    "one row per USDOT, Motus values win; %d USDOTs are in both files, %d legacy-only. Freight "
                    "forwarders are not included. Census columns company_officer_1/2, phone, cell_phone, fax, "
                    "email_address and authority-file phones/fax are never downloaded. Web file: see its note."
                    % (len(carriers_raw), dup, len(motus_b), len(legacy), legacy_also_motus, legacy_only)),
        "tables": {
            "carriers": {"rows_source": src_car["rows_source_count"], "rows_kept": len(carriers),
                         "rows_pu_plausible": n_plaus, "rows_passenger_operator": n_pass,
                         "rows_individual_flag": n_ind, "fields": car_fields},
            "brokers": {"rows_source": {"motus_active_broker_authority_rows": src_mb["rows_source_count"],
                                        "legacy_broker_stat_A_rows": src_lg["rows_source_count"]},
                        "rows_kept": len(brokers), "rows_in_motus": n_motus, "rows_legacy_only": legacy_only,
                        "rows_in_both": legacy_also_motus,
                        "census_status_counts": {str(k): v for k, v in cen_b_status.items()},
                        "legacy_only_census_status_counts": {str(k): v for k, v in lo_status.items()},
                        "rows_carrier_authority_active": sum(1 for b in brokers if b["carrier_authority_active"]),
                        "fields": br_fields},
        },
        "web": {"file": "data/public/web/%s.json" % DS, "rows": len(rows), "state_rows": len(state_rows),
                "rule": "top 500 by power_units among pu_plausible, non-passenger, non-individual carriers"},
        "keys": ["dot_number", "mc_number", "name", "dba", "street", "city", "state", "zip5", "postal_code", "country", "duns"],
        "safer": ("FMCSA SAFER Company Snapshot (https://safer.fmcsa.dot.gov/CompanySnapshot.aspx) gives, per carrier, "
                  "one at a time: identity and addresses, USDOT/MC numbers and operating status, power units, drivers, "
                  "MCS-150 date and mileage, operation classification, cargo carried, US inspection and out-of-service "
                  "summary (24 months), crash counts and safety rating. The page says the snapshot is 'available via an "
                  "ad-hoc query (one carrier at a time) free of charge'; no bulk terms are stated, so it is used only as a "
                  "per-carrier deep link (web safer_url_template) and never scraped. Its size and cargo fields are the same "
                  "census data already in this dataset; inspection/crash summaries are not included here."),
        "gaps": [
            "Broker authority is split across two FMCSA files: the current Motus file has %d active broker USDOTs; the legacy file "
            "(frozen 2026-05-14) adds %d legacy-only brokers whose status may have changed since (of these, census status: %s)."
            % (n_motus, legacy_only, dict(lo_status)),
            "power_units, drivers and mileage are self-reported on the MCS-150 and many values are implausible; pu_plausible flags them. "
            "MCS-150 filings can be years old (mcs150_date).",
            "No revenue, freight spend, lanes or shipper relationships are published by FMCSA; nothing of that kind is stored.",
            "Shippers: the census marks hazmat shippers (entity type S) only; general shippers are not registered with FMCSA, so "
            "shipper targeting cannot come from this source.",
            "BI&PD amounts are kept as raw text: units differ between the Motus and legacy files despite both dictionaries saying thousands.",
            "SAFER per-carrier snapshot data (inspections, out-of-service rates, crash counts) not collected: single-lookup site, no bulk terms.",
            "FMCSA's own site (fmcsa.dot.gov, ai.fmcsa.dot.gov) refuses scripted requests (HTTP 403), so the monthly MCMIS census "
            "download and FMCSA web terms were not read; data.transportation.gov is the source.",
            "Officer names, phone, fax and e-mail columns exist in the source but are deliberately never downloaded or stored.",
            "The census and authority files write 0 where a value is missing (mcs150_mileage_year, dun_bradstreet_no, dba_name, "
            "fleetsize, postal codes 00000, USDOT number 0 on some legacy broker rows). These are stored as null, never as 0; "
            "mcs150_mileage filed as 0 is null in mcs150_miles with mcs150_miles_filed_zero = true. Counts the carrier filed "
            "(power units, trucks, buses, drivers) are kept as filed, including 0.",
            "Intrastate-only carriers, private fleets and carriers under 10 power units are outside the stage filter.",
        ],
        "script": "data/public/fetch/%s.py" % DS,
    }
    with open(PROV_OUT, "w") as f:
        json.dump(prov, f, ensure_ascii=False, indent=2)
    log("provenance written; API calls", cl.calls)

    if not a.keep_raw:
        n = 0
        for fn in os.listdir(a.raw_dir):
            p = os.path.join(a.raw_dir, fn)
            if os.path.isfile(p) and fn.endswith(".json"):
                os.remove(p)
                n += 1
        log("deleted", n, "raw files (sample/ kept)")


if __name__ == "__main__":
    sys.exit(main())
