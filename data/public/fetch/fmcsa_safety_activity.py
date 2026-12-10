#!/usr/bin/env python3
"""fmcsa_safety_activity: FMCSA carrier fleet, recent mileage and insurance on file, per USDOT (activity counts stay local).

Activity and insurance only. Nothing enforcement-like is read: no BASIC measures, percentiles, alerts, acute/critical
flags, violation counts, out-of-service counts or crash fields are requested from the API.

Sources (publisher: Federal Motor Carrier Safety Administration, on data.transportation.gov, Socrata SODA2, no key or
app token used):
  * 4y6x-dmck  SMS AB PassProperty (interstate + intrastate hazmat carriers; monthly SMS snapshot)
               columns read: dot_number, insp_total, driver_insp_total, vehicle_insp_total
  * h9zy-gjn8  SMS C PassProperty (intrastate non-hazmat carriers; same snapshot), same four columns
  * kjg3-diqy  SMS Input - Motor Carrier Census Information (same snapshot): names, physical address, operation and
               classification flags, power units, drivers, recent mileage (VMT). Phone, fax, e-mail and mailing
               address are never requested.
  * fx4q-ay7w  Vehicle Inspection File: aggregated server side ($group by dot_number) over the last 24 months:
               inspection count, count of vehicle-level inspections (levels 1, 2, 5, 6), latest inspection date and a
               carrier name/state as written on the inspection report (fallback name only). No row-level download.
  * az4n-8mr2  Company Census File: only dot_number where business_org_desc = 'INDIVIDUAL' (to flag sole proprietors)
  * c5y8-a4uz  Motus Insur - All With History: active or pending insurance/bond filings (current Motus system)
  * 3uet-3z4i  Motus InsHist - All With History: ended filings (cancelled / replaced) with cancellation date
  * ypjt-5ydn  Insur - All With History (legacy L&I file, frozen 2026-05-14): used only for dockets with no row in
               either Motus file
  * 6eyk-hxee  Carrier - All With History (legacy L&I, frozen): docket -> USDOT map for those legacy-only dockets

Kept: USDOT numbers in the entity keys (~/ATL/public-data-cache/entity_keys.json.gz) or with >= 5 inspections in
24 months (inspection-file count or SMS insp_total). Dropped: blank or redacted names, and passenger carriers (pc_flag)
that match no entity key (bus/coach operators are outside the five sectors). Sole proprietors and individual
registrants are kept as published and flagged: individual = 1 when the Company Census marks the USDOT INDIVIDUAL, else
when the name reads as a person's name (shared screen sam_fpds_entities.person_name_basis); individual_basis gives the
reason. Names, dba, street and insurer names are not masked.

Outputs:
  stage : <stage-dir>/activity.jsonl.gz, <stage-dir>/insurance.jsonl.gz
  web   : data/public/web/fmcsa_safety_activity.json
  prov  : data/public/provenance/fmcsa_safety_activity.json
  raw   : with --keep-raw every API page is also written to <raw-dir>/<tag>_pNNN.csv; without it pages are streamed
          and parsed in memory (hashed as they arrive) and nothing raw is kept on disk.

Usage: python3 data/public/fetch/fmcsa_safety_activity.py [--stage-dir DIR] [--raw-dir DIR] [--keep-raw]
Python 3.9 standard library only. Calls are spaced >= 1.5 s apart and back off on "too many requests".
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

DS = "fmcsa_safety_activity"
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
CACHE = os.path.expanduser("~/ATL/public-data-cache")
DEFAULT_RAW = os.path.join(CACHE, "raw", DS)
DEFAULT_STAGE = os.path.join(CACHE, "stage", DS)
ENTITY_KEYS = os.path.join(CACHE, "entity_keys.json.gz")
FAA_AIRCRAFT = os.path.join(CACHE, "stage", "faa_registry", "aircraft.jsonl.gz")
CENSUS_STAGE = os.path.join(CACHE, "stage", "fmcsa_census")
REPO = os.path.abspath(os.path.join(HERE, "..", "..", ".."))
WEB_OUT = os.path.join(REPO, "data", "public", "web", DS + ".json")
PROV_OUT = os.path.join(REPO, "data", "public", "provenance", DS + ".json")

HOST = "https://data.transportation.gov"
UA = "public-data-fetch/1.0"
PAGE = 50000
SPACING = 1.5
TODAY = datetime.date.today()
RETRIEVED = TODAY.isoformat()
LEGACY_FROZEN = "2026-05-14"  # ypjt-5ydn / 6eyk-hxee descriptions: "last refreshed on 05/14/2026 and will no longer be updated"
MIN_INSP = 5

SMS_AB, SMS_C, SMS_CENSUS = "4y6x-dmck", "h9zy-gjn8", "kjg3-diqy"
INSP, CENSUS = "fx4q-ay7w", "az4n-8mr2"
M_INS, M_HIST, L_INS, L_CARRIER = "c5y8-a4uz", "3uet-3z4i", "ypjt-5ydn", "6eyk-hxee"

SMS_COLS = ["dot_number", "insp_total", "driver_insp_total", "vehicle_insp_total"]
SMS_CENSUS_COLS = ["dot_number", "legal_name", "dba_name", "carrier_operation", "hm_flag", "pc_flag", "phy_street",
                   "phy_city", "phy_state", "phy_zip", "phy_country", "mcs150_date", "add_date", "nbr_power_unit",
                   "driver_total", "recent_mileage", "recent_mileage_year", "private_only", "authorized_for_hire",
                   "exempt_for_hire", "private_property", "private_passenger_business",
                   "private_passenger_nonbusiness", "us_mail", "federal_government", "state_government",
                   "local_government", "indian_tribe"]
M_INS_COLS = ["docket_number", "usdot_number", "ins_form_code", "ins_type_code", "ins_class_code", "max_cov_amount",
              "underl_lim_amount", "effective_date", "insurance_company_name"]
M_HIST_COLS = ["docket_number", "usdot_number", "ins_form_code", "filing_status_reason", "ins_type_code",
               "ins_type_desc", "ins_class_code", "effective_date", "underl_lim_amount", "max_cov_amount",
               "cancl_effective_date", "insurance_company_name"]
L_INS_COLS = ["prefix_docket_number", "ins_type_code", "ins_class_code", "max_cov_amount", "underl_lim_amount",
              "effective_date", "ins_form_code", "name_company"]

INS_TYPE = {"1": "BIPD", "2": "cargo", "3": "surety_bond", "4": "trust_fund"}
INS_CLASS = {"P": "primary", "E": "excess"}
DESC_TYPE = {"BIPD": "1", "CARGO": "2", "SURETY": "3", "TRUST FUND": "4"}  # history rows with a blank type code
HIST_STATUS = {"CANCEL": "cancelled", "TERM/CANCL": "cancelled", "TERM/REPL": "replaced", "NAMECHG": "name_change"}
VEHICLE_LEVELS = ("1", "2", "5", "6")
OP = {"A": "interstate", "B": "intrastate_hazmat", "C": "intrastate_non_hazmat"}

KEEP_RAW_DIR = None  # set by --keep-raw: API pages are also written here

SECTOR_PREFIX = ("3364", "4811", "4812", "4881", "484", "4885", "4931", "492", "48832", "48833")


def log(*a):
    print(time.strftime("%H:%M:%S"), *a, flush=True)


class Client:
    def __init__(self):
        self.last = 0.0
        self.calls = 0

    def get(self, url, timeout=900):
        for attempt in range(8):
            wait = self.last + SPACING - time.time()
            if wait > 0:
                time.sleep(wait)
            self.last = time.time()
            self.calls += 1
            req = urllib.request.Request(url, headers={"User-Agent": UA})
            try:
                with urllib.request.urlopen(req, timeout=timeout) as r:
                    body, status = r.read(), r.status
            except urllib.error.HTTPError as e:
                body, status = e.read(), e.code
            except Exception as e:  # network hiccup or timeout
                log("  network error", repr(e)[:160], "retry", attempt + 1)
                time.sleep(15 * (attempt + 1))
                continue
            low = body[:400].lower()
            if status == 429 or b"too many requests" in low or b"too-many-requests" in low:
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


def csv_url(ds, params):
    return "%s/resource/%s.csv?%s" % (HOST, ds, urllib.parse.urlencode(params, quote_via=urllib.parse.quote))


def stream(client, tag, ds, select, where=None, order=":id", group=None, on_row=None):
    """Page through a SODA2 CSV query; parse each page in memory and hand rows to on_row. Pages are written to
    KEEP_RAW_DIR when it is set (--keep-raw), else nothing raw is kept. Returns a source entry (first page URL, pages, bytes, sha256 of the concatenated page bodies, rows)."""
    h, nbytes, nrows, pages, off, first = hashlib.sha256(), 0, 0, 0, 0, None
    while True:
        p = {"$select": select, "$order": order, "$limit": PAGE, "$offset": off}
        if where:
            p["$where"] = where
        if group:
            p["$group"] = group
        url = csv_url(ds, p)
        first = first or url
        body = client.get(url)
        h.update(body)
        nbytes += len(body)
        pages += 1
        if KEEP_RAW_DIR:
            os.makedirs(KEEP_RAW_DIR, exist_ok=True)
            with open(os.path.join(KEEP_RAW_DIR, "%s_p%03d.csv" % (tag, pages)), "wb") as f:
                f.write(body)
        rd = csv.DictReader(io.StringIO(body.decode("utf-8")))
        n = 0
        for r in rd:
            n += 1
            on_row(r)
        nrows += n
        if pages % 5 == 1 or n < PAGE:
            log("  %s page %d rows %d total %d" % (tag, pages, n, nrows))
        if n < PAGE:
            break
        off += PAGE
    kept = ("kept as raw/%s/%s_p*.csv" % (DS, tag)) if KEEP_RAW_DIR else "not kept"
    return {"url": first, "file": "%s.csv pages (%d page%s, streamed and parsed in memory, %s)" % (
        tag, pages, "s" * (pages > 1), kept), "retrieved": RETRIEVED, "bytes": nbytes, "sha256": h.hexdigest(),
        "rows": nrows, "dataset_id": ds}


def view_meta(client, ds):
    v = json.loads(client.get("%s/api/views/%s.json" % (HOST, ds)))
    ts = v.get("rowsUpdatedAt")
    return {"name": v.get("name"), "rows_updated": (datetime.datetime.utcfromtimestamp(ts).strftime("%Y-%m-%d")
                                                    if ts else None),
            "description": v.get("description") or "", "license": v.get("license")}


# ---------------------------------------------------------------- normalisers
def s(v):
    if v is None:
        return None
    v = str(v).strip()
    return v or None


def s0(v):
    v = s(v)
    return None if v is None or set(v) <= {"0"} else v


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
    v = s(v)
    if v is None:
        return None
    try:
        n = int(float(v))
    except ValueError:
        return None
    return str(n) if n > 0 else None


def docket(v):
    """'MC009153' -> 'MC9153'; 'MC1225642' unchanged; blank/0 -> None."""
    v = s(v)
    if not v:
        return None
    m = re.fullmatch(r"([A-Z]+)0*(\d+)", v.upper())
    return (m.group(1) + m.group(2)) if m else None


def tf(v):
    v = (s(v) or "").lower()
    return True if v in ("true", "y", "1") else False if v in ("false", "n", "0") else None


MON = {m: i for i, m in enumerate("JAN FEB MAR APR MAY JUN JUL AUG SEP OCT NOV DEC".split(), 1)}


def dmy(v):
    """'09-AUG-26' -> '2026-08-09' (two-digit years above next year's are read as 19xx)."""
    v = s(v)
    m = re.fullmatch(r"(\d{1,2})-([A-Z]{3})-(\d{2})", (v or "").upper())
    if not m or m.group(2) not in MON:
        return None
    yy = int(m.group(3))
    y = 2000 + yy if yy <= (TODAY.year % 100) + 1 else 1900 + yy
    try:
        return datetime.date(y, MON[m.group(2)], int(m.group(1))).isoformat()
    except ValueError:
        return None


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


def redacted(name):
    return not name or bool(re.search(r"REDACT|WITHHELD|NOT DISCLOSED|^N/?A$|^UNKNOWN$|^X+$", name.upper()))


def write_jsonl_gz(path, rows):
    tmp = path + ".tmp"
    with gzip.open(tmp, "wt", encoding="utf-8") as f:
        for r in rows:
            f.write(json.dumps(r, ensure_ascii=False, separators=(",", ":")) + "\n")
    os.replace(tmp, path)


def minus_24_months(d):
    """Start of a 24-month window ending on d (inclusive): same day two years earlier, plus one day."""
    try:
        start = d.replace(year=d.year - 2)
    except ValueError:  # 29 Feb
        start = d.replace(year=d.year - 2, day=28)
    return start + datetime.timedelta(days=1)


# ---------------------------------------------------------------- main

def web_file(act_rows, bipd, bond, sms_asof, m_ins_asof):
    """The page's list: the 500 largest fleets (power units, then recent vehicle miles) with liability cover and broker
    bond on file. Inspection counts stay in the stage table and are not part of the page list."""
    def consistent(r):
        """Self-reported fleet figures that agree with each other: power units and drivers within 3:1 or 1:5 of each
        other, and no more than 250,000 recent vehicle miles per power unit (census typos such as 150,000 power units
        with 8 drivers would otherwise top the list)."""
        pu, dr, vmt = r["power_units"] or 0, r["drivers"] or 0, r["recent_vmt"] or 0
        return pu > 0 and dr > 0 and pu <= 3 * dr + 5 and dr <= 5 * pu + 5 and vmt <= 250000 * pu

    web_elig = [r for r in act_rows if not r["pc_flag"] and consistent(r)]
    web_elig.sort(key=lambda r: (-(r["power_units"] or 0), -(r["recent_vmt"] or 0), int(r["dot_number"])))
    top = web_elig[:500]
    cols = ["name", "dba", "city", "state", "carrier_operation_desc", "power_units", "drivers", "recent_vmt",
            "recent_vmt_year", "bipd_coverage_usd", "bipd_insurer", "broker_bond_on_file", "entity_match",
            "individual"]
    rows = []
    for r in top:
        b = bipd.get(r["dot_number"])
        rows.append([r["name"], r["dba"], r["city"], r["state"], r["carrier_operation_desc"], r["power_units"],
                     r["drivers"], r["recent_vmt"], r["recent_vmt_year"], b[0] if b else None, b[1] if b else None,
                     r["dot_number"] in bond, r["match"], r["individual"]])
    return {
        "dataset": DS,
        "title": "FMCSA carrier activity: largest fleets, recent mileage and liability cover on file",
        "source_url": "https://data.transportation.gov/d/kjg3-diqy",
        "retrieved": RETRIEVED,
        "source_as_of": min(x for x in (sms_asof, m_ins_asof) if x),
        "note": ("Rows: the %d kept carriers with the most power units (ties by recent vehicle miles), among %d kept "
                 "carriers whose power units, drivers and miles agree (within 3 power units per driver or 5 drivers per "
                 "power unit, and at most 250,000 miles per power unit); bus/passenger carriers are not shown. "
                 "Sole proprietors and individual registrants are included as published; individual = 1 marks them "
                 "(Company Census INDIVIDUAL, or a name that reads as a person's name). Power units, drivers and recent vehicle miles (recent_vmt, for recent_vmt_year) come from "
                 "the SMS census snapshot of %s. bipd_coverage_usd is the largest liability (BIPD) limit on file in "
                 "the Motus insurance file (as of %s) or, for dockets not yet in Motus, the legacy file frozen %s; "
                 "bipd_insurer is the insurer of that filing. broker_bond_on_file = an active BMC-84 surety bond or "
                 "BMC-85 trust fund. entity_match = how the carrier joins the layer (dot, name_zip5, name_state or "
                 "null).") % (len(top), len(act_rows), sms_asof, m_ins_asof, LEGACY_FROZEN),
        "cols": cols,
        "rows": rows,
    }

def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--stage-dir", default=DEFAULT_STAGE)
    ap.add_argument("--raw-dir", default=DEFAULT_RAW, help="run marker, and the API pages when --keep-raw is given")
    ap.add_argument("--keep-raw", action="store_true", help="write every API page to --raw-dir as <tag>_pNNN.csv")
    a = ap.parse_args()
    global KEEP_RAW_DIR
    KEEP_RAW_DIR = a.raw_dir if a.keep_raw else None
    os.makedirs(a.stage_dir, exist_ok=True)
    os.makedirs(a.raw_dir, exist_ok=True)
    cl = Client()

    import resolve  # noqa: E402  (imports build_db; used for resolve.nm only)
    import sam_fpds_entities as sfe  # noqa: E402  (shared person-name screen)

    log("loading entity keys and the person-name word lists")
    ek = json.load(gzip.open(ENTITY_KEYS, "rt"))
    ek_dot, ek_nz, ek_ns = set(ek["dot"]), set(ek["name_zip5"]), set(ek["name_state"])
    given, surnames = sfe.load_given_names(FAA_AIRCRAFT)
    log("entity keys: dot", len(ek_dot), "name_zip5", len(ek_nz), "name_state", len(ek_ns),
        "| given", len(given), "surnames", len(surnames))

    meta = {ds: view_meta(cl, ds) for ds in (SMS_AB, SMS_C, SMS_CENSUS, INSP, CENSUS, M_INS, M_HIST, L_INS, L_CARRIER)}
    for ds, m in meta.items():
        log("meta", ds, m["name"], "rows updated", m["rows_updated"])
    sms_asof = meta[SMS_AB]["rows_updated"]

    sources = []

    # ------------------------------------------------------------ inspections (server-side aggregates)
    mx = json.loads(cl.get("%s/resource/%s.json?%s" % (HOST, INSP, urllib.parse.urlencode(
        {"$select": "max(insp_date) as mx, min(insp_date) as mn"}))))[0]
    insp_asof_d = datetime.date(int(mx["mx"][:4]), int(mx["mx"][4:6]), int(mx["mx"][6:]))
    win_start_d = minus_24_months(insp_asof_d)
    insp_asof, win_start = insp_asof_d.isoformat(), win_start_d.isoformat()
    log("inspection file covers", mx["mn"], "to", mx["mx"], "| 24-month window", win_start, "to", insp_asof)
    wstart = win_start_d.strftime("%Y%m%d")
    insp = {}

    def on_insp(r):
        d = dot_key(r.get("dot_number"))
        if d:
            insp[d] = {"n": num(r.get("n")) or 0, "last": ymd(r.get("last")), "veh": 0,
                       "name": s(r.get("nm")), "state": s(r.get("st"))}

    src = stream(cl, "inspections_24m_by_dot", INSP,
                 "dot_number, count(*) as n, max(insp_date) as last, max(insp_carrier_name) as nm, "
                 "max(insp_carrier_state) as st", where="insp_date >= '%s'" % wstart, order="dot_number",
                 group="dot_number", on_row=on_insp)
    src.update(source_as_of=insp_asof, note="Vehicle Inspection File grouped by dot_number over inspection dates %s to "
               "%s (latest inspection date in the file; dataset rows updated %s)." % (win_start, insp_asof,
                                                                                      meta[INSP]["rows_updated"]))
    sources.append(src)
    insp_rows_total = sum(v["n"] for v in insp.values())

    def on_veh(r):
        d = dot_key(r.get("dot_number"))
        if d in insp:
            insp[d]["veh"] = num(r.get("n")) or 0

    src = stream(cl, "vehicle_level_inspections_24m_by_dot", INSP, "dot_number, count(*) as n",
                 where="insp_date >= '%s' AND insp_level_id in (%s)" % (wstart, ",".join("'%s'" % x for x in VEHICLE_LEVELS)),
                 order="dot_number", group="dot_number", on_row=on_veh)
    src.update(source_as_of=insp_asof, note="Same window, inspection levels 1, 2, 5 and 6 only (the levels that "
               "examine the vehicle).")
    sources.append(src)
    log("inspection DOTs", len(insp), "inspections in window", insp_rows_total)

    # ------------------------------------------------------------ SMS inspection totals
    sms = {}

    def mk_sms(tag):
        def on(r):
            d = dot_key(r.get("dot_number"))
            if d:
                sms[d] = {"file": tag, "insp": num(r.get("insp_total")), "drv": num(r.get("driver_insp_total")),
                          "veh": num(r.get("vehicle_insp_total"))}
        return on

    for ds, tag in ((SMS_C, "C"), (SMS_AB, "AB")):  # AB second so it wins on the (rare) DOT in both
        src = stream(cl, "sms_%s_passproperty" % tag.lower(), ds, ",".join(SMS_COLS), order="dot_number",
                     on_row=mk_sms(tag))
        src.update(source_as_of=meta[ds]["rows_updated"], note="SMS %s PassProperty monthly snapshot; only the four "
                   "inspection-count columns were requested." % tag)
        sources.append(src)
    log("SMS DOTs", len(sms))

    # ------------------------------------------------------------ candidate DOTs
    cand = set(ek_dot)
    for d, v in insp.items():
        if v["n"] >= MIN_INSP:
            cand.add(d)
    for d, v in sms.items():
        if (v["insp"] or 0) >= MIN_INSP:
            cand.add(d)
    log("candidate DOTs", len(cand))

    # ------------------------------------------------------------ SMS census (names, fleet, mileage)
    census = {}
    n_census_src = [0]

    def on_census(r):
        n_census_src[0] += 1
        d = dot_key(r.get("dot_number"))
        if d in cand:
            census[d] = r

    src = stream(cl, "sms_census", SMS_CENSUS, ",".join(SMS_CENSUS_COLS), order="dot_number", on_row=on_census)
    src.update(source_as_of=meta[SMS_CENSUS]["rows_updated"], note="SMS Input census, same monthly snapshot; phone, "
               "fax, e-mail and mailing-address columns were not requested. Only candidate USDOTs held in memory.")
    sources.append(src)
    log("census rows read", n_census_src[0], "candidate rows kept", len(census))

    # ------------------------------------------------------------ sole proprietors marked by the Company Census
    individual = set()

    def on_ind(r):
        d = dot_key(r.get("dot_number"))
        if d:
            individual.add(d)

    src = stream(cl, "company_census_individual_dots", CENSUS, "dot_number", where="business_org_desc='INDIVIDUAL'",
                 order="dot_number", on_row=on_ind)
    src.update(source_as_of=meta[CENSUS]["rows_updated"], note="Company Census File: only the USDOT numbers whose "
               "business organisation is INDIVIDUAL (used to flag sole proprietors; nothing else read).")
    sources.append(src)
    log("census INDIVIDUAL DOTs", len(individual))

    # names from the fmcsa_census stage (brokers/large carriers) as a second name source
    fc_names = {}
    for t in ("carriers", "brokers"):
        p = os.path.join(CENSUS_STAGE, t + ".jsonl.gz")
        if os.path.exists(p):
            for line in gzip.open(p, "rt"):
                r = json.loads(line)
                if r.get("dot_number") and r.get("name"):
                    fc_names.setdefault(r["dot_number"], r)

    # ------------------------------------------------------------ build activity rows; individuals kept and flagged
    drop = collections.Counter()
    persons = collections.Counter()  # individual = 1 activity rows by basis (all kept)
    dba_nulled = [0]
    activity = {}
    name_for = {}  # dot -> (name, state, zip5) for kept DOTs (used by insurance)

    def individual_basis(d, name):
        """Reason the registrant is a sole proprietor or individual, or None (the row is kept either way)."""
        if d in individual:
            return "census_individual"
        b = sfe.person_name_basis(name, given, surnames)
        return ("person_name_" + b) if b else None

    def match_of(d, nk, z, st):
        if d in ek_dot:
            return "dot"
        if nk and z and (nk + "|" + z) in ek_nz:
            return "name_zip5"
        if nk and st and (nk + "|" + st) in ek_ns:
            return "name_state"
        return None

    for d in sorted(cand, key=int):
        c, iv, sv, fc = census.get(d), insp.get(d), sms.get(d), fc_names.get(d)
        if c:
            name, dba = s0(c.get("legal_name")), s0(c.get("dba_name"))
            street, city, st = s0(c.get("phy_street")), s(c.get("phy_city")), s(c.get("phy_state"))
            ctry = s(c.get("phy_country"))
            z = zip5(c.get("phy_zip"), ctry)
            name_src = "sms_census"
        elif fc:
            name, dba, street, city, st = fc.get("name"), fc.get("dba"), fc.get("street"), fc.get("city"), fc.get("state")
            ctry, z, name_src = fc.get("country"), fc.get("zip5"), "fmcsa_census_stage"
        elif iv and iv.get("name"):
            name, dba, street, city, st, ctry, z = iv["name"], None, None, None, iv.get("state"), None, None
            name_src = "inspection_report"
        else:
            name = None
            name_src = None
        if redacted(name):
            drop["blank_or_redacted_name"] += 1
            continue
        ib = individual_basis(d, name)
        if dba and redacted(dba):
            dba = None
            dba_nulled[0] += 1
        nk = resolve.nm(name)
        m = match_of(d, nk, z, st)
        pc = tf(c.get("pc_flag")) if c else None
        name_for[d] = (name, dba, st, z, nk, m, ib)
        if not (c or iv or sv):
            continue  # entity-key DOT with no activity data at all (it may still have insurance)
        if pc and not m:
            drop["passenger_carrier_no_entity_match"] += 1
            continue
        has_insp = (iv and iv["n"] >= MIN_INSP) or (sv and (sv["insp"] or 0) >= MIN_INSP)
        if not m and not has_insp:
            continue  # cannot happen (candidate rule), kept for safety
        op = s(c.get("carrier_operation")) if c else None
        row = {
            "dot_number": d, "name": name, "dba": dba, "street": street, "city": city, "state": st, "zip5": z,
            "country": ctry, "name_key": nk, "match": m, "name_source": name_src,
            "individual": 1 if ib else 0, "individual_basis": ib,
            "carrier_operation": op, "carrier_operation_desc": OP.get(op),
            "hm_flag": tf(c.get("hm_flag")) if c else None, "pc_flag": pc,
            "authorized_for_hire": tf(c.get("authorized_for_hire")) if c else None,
            "exempt_for_hire": tf(c.get("exempt_for_hire")) if c else None,
            "private_property": tf(c.get("private_property")) if c else None,
            "private_only": tf(c.get("private_only")) if c else None,
            "us_mail": tf(c.get("us_mail")) if c else None,
            "government": (any(tf(c.get(k)) for k in ("federal_government", "state_government", "local_government",
                                                      "indian_tribe")) if c else None),
            "power_units": num(c.get("nbr_power_unit")) if c else None,
            "drivers": num(c.get("driver_total")) if c else None,
            "recent_vmt": (num(c.get("recent_mileage")) or None) if c else None,
            "recent_vmt_year": ((num(c.get("recent_mileage_year")) or None) if c else None),
            "mcs150_date": dmy(c.get("mcs150_date")) if c else None,
            "added_date": dmy(c.get("add_date")) if c else None,
            "sms_file": sv["file"] if sv else None,
            "sms_insp_total": sv["insp"] if sv else None,
            "sms_driver_insp_total": sv["drv"] if sv else None,
            "sms_vehicle_insp_total": sv["veh"] if sv else None,
            "sms_as_of": sms_asof if (sv or c) else None,
            "inspections_24m": iv["n"] if iv else 0,
            "vehicle_inspections_24m": iv["veh"] if iv else 0,
            "last_inspection_date": iv["last"] if iv else None,
            "inspections_window_start": win_start, "inspections_as_of": insp_asof,
            "in_sms_census": bool(c),
            "as_of": sms_asof,
        }
        if row["recent_vmt_year"] is not None and not 1950 <= row["recent_vmt_year"] <= TODAY.year + 1:
            row["recent_vmt_year"] = None
        activity[d] = row
        if ib:
            persons[ib] += 1
    log("activity rows", len(activity), "drops", dict(drop), "individual (kept)", dict(persons))

    kept_dots = set(name_for)  # every candidate DOT with a usable name (with or without activity)

    # ------------------------------------------------------------ insurance
    ins_rows, motus_dockets = [], set()
    ins_src_counts = collections.Counter()

    def insurer(v):
        return s(v)

    def cov(v, kind):
        n = num(v)
        return n if n else None

    def add_ins(d, dk, typ, form, cls, cov_usd, under_usd, ins_name, eff, status, end, source, as_of):
        nm_, dba, st, z, nk, m, ib = name_for[d]
        ins_rows.append({
            "dot_number": d, "docket": dk, "name": nm_, "state": st, "zip5": z, "name_key": nk, "match": m,
            "individual": 1 if ib else 0, "individual_basis": ib,
            "type": INS_TYPE.get(typ), "type_code": typ, "form_code": form, "coverage_class": INS_CLASS.get(cls),
            "coverage_usd": cov_usd, "underlying_limit_usd": under_usd, "insurer": ins_name,
            "effective_date": eff, "status": status, "end_date": end, "source": source, "as_of": as_of})

    m_ins_asof, m_hist_asof = meta[M_INS]["rows_updated"], meta[M_HIST]["rows_updated"]
    dk2dot = {}

    def on_mins(r):
        dk = docket(r.get("docket_number"))
        d = dot_key(r.get("usdot_number"))
        if dk:
            motus_dockets.add(dk)
            if d:
                dk2dot.setdefault(dk, d)
        ins_src_counts["motus_current_read"] += 1
        if d in kept_dots:
            eff = ymd(r.get("effective_date"))
            status = "pending" if (eff and eff > RETRIEVED) else "active"
            add_ins(d, dk, s(r.get("ins_type_code")), s(r.get("ins_form_code")), s(r.get("ins_class_code")),
                    cov(r.get("max_cov_amount"), 1), cov(r.get("underl_lim_amount"), 1),
                    insurer(r.get("insurance_company_name")), eff, status, None, "motus_current", m_ins_asof)

    src = stream(cl, "motus_insur", M_INS, ",".join(M_INS_COLS), on_row=on_mins)
    src.update(source_as_of=m_ins_asof, note="Motus active or pending insurance and bond filings (policy numbers not "
               "requested).")
    sources.append(src)

    def on_mhist(r):
        dk = docket(r.get("docket_number"))
        d = dot_key(r.get("usdot_number"))
        if dk:
            motus_dockets.add(dk)
            if d:
                dk2dot.setdefault(dk, d)
        ins_src_counts["motus_history_read"] += 1
        if d in kept_dots:
            reason = s(r.get("filing_status_reason"))
            desc = (s(r.get("ins_type_desc")) or "").upper()
            status = HIST_STATUS.get(reason) or ("cancelled" if "CANCELLATION" in desc else "ended")
            typ = s(r.get("ins_type_code")) or DESC_TYPE.get(desc.replace(" CANCELLATION", "").strip())
            add_ins(d, dk, typ, s(r.get("ins_form_code")), s(r.get("ins_class_code")),
                    cov(r.get("max_cov_amount"), 1), cov(r.get("underl_lim_amount"), 1),
                    insurer(r.get("insurance_company_name")), ymd(r.get("effective_date")), status,
                    ymd(r.get("cancl_effective_date")), "motus_history", m_hist_asof)

    src = stream(cl, "motus_inshist", M_HIST, ",".join(M_HIST_COLS), on_row=on_mhist)
    src.update(source_as_of=m_hist_asof, note="Motus ended filings (cancelled, replaced, name change) with the "
               "cancellation effective date.")
    sources.append(src)
    log("motus insurance rows staged so far", len(ins_rows), "motus dockets", len(motus_dockets))

    legacy_rows = []

    def on_lins(r):
        ins_src_counts["legacy_read"] += 1
        dk = docket(r.get("prefix_docket_number"))
        if dk and dk not in motus_dockets:
            legacy_rows.append((dk, r))

    src = stream(cl, "legacy_insur", L_INS, ",".join(L_INS_COLS), on_row=on_lins)
    src.update(source_as_of=LEGACY_FROZEN, note="Legacy L&I insurance file; publisher: 'last refreshed on 05/14/2026 "
               "and will no longer be updated'. Used only for dockets with no row in either Motus file.")
    sources.append(src)
    need = set(dk for dk, _ in legacy_rows)
    log("legacy insurance rows for dockets absent from Motus", len(legacy_rows), "dockets", len(need))

    def on_lcar(r):
        dk = docket(r.get("docket_number"))
        if dk in need and dk not in dk2dot:
            d = dot_key(r.get("dot_number"))
            if d:
                dk2dot[dk] = d

    src = stream(cl, "legacy_carrier_docket_dot", L_CARRIER, "docket_number,dot_number", on_row=on_lcar)
    src.update(source_as_of=LEGACY_FROZEN, note="Legacy L&I carrier file, two columns, used only to map legacy "
               "insurance dockets to USDOT numbers.")
    sources.append(src)

    legacy_kept = 0
    for dk, r in legacy_rows:
        d = dk2dot.get(dk)
        if d not in kept_dots:
            continue
        typ = s(r.get("ins_type_code"))
        mc = num(r.get("max_cov_amount"))
        ul = num(r.get("underl_lim_amount"))
        # legacy amounts are in thousands of dollars ('00750' = $750,000); cargo and bond rows carry 00000 (not given)
        cov_usd = mc * 1000 if mc else None
        under_usd = ul * 1000 if ul else None
        form = s(r.get("ins_form_code"))
        add_ins(d, dk, typ, ("BMC-" + form) if form else None, s(r.get("ins_class_code")), cov_usd, under_usd,
                insurer(r.get("name_company")), mdy(r.get("effective_date")), "active_or_pending_as_of_freeze", None,
                "legacy_frozen", LEGACY_FROZEN)
        legacy_kept += 1
    # de-duplicate identical rows
    seen, uniq = set(), []
    for r in ins_rows:
        k = tuple(r[f] for f in ("dot_number", "docket", "type_code", "form_code", "coverage_class", "coverage_usd",
                                 "underlying_limit_usd", "insurer", "effective_date", "status", "end_date", "source"))
        if k in seen:
            continue
        seen.add(k)
        uniq.append(r)
    ins_dups = len(ins_rows) - len(uniq)
    ins_rows = sorted(uniq, key=lambda r: (int(r["dot_number"]), r["docket"] or "", r["source"], r["type_code"] or "",
                                           r["effective_date"] or ""))
    log("insurance rows", len(ins_rows), "legacy kept", legacy_kept, "dups dropped", ins_dups)

    # ------------------------------------------------------------ write stage
    act_rows = [activity[d] for d in sorted(activity, key=int)]
    os.makedirs(a.stage_dir, exist_ok=True)  # a run once failed here because the directory had gone mid-run
    write_jsonl_gz(os.path.join(a.stage_dir, "activity.jsonl.gz"), act_rows)
    write_jsonl_gz(os.path.join(a.stage_dir, "insurance.jsonl.gz"), ins_rows)
    log("stage written")

    # ------------------------------------------------------------ match counts
    act_match = collections.Counter(r["match"] or "none" for r in act_rows)
    ins_dots = {}
    for r in ins_rows:
        ins_dots[r["dot_number"]] = r["match"]
    ins_match = collections.Counter(v or "none" for v in ins_dots.values())
    ins_row_match = collections.Counter(r["match"] or "none" for r in ins_rows)

    # ------------------------------------------------------------ web file
    bipd = {}
    for r in ins_rows:
        if r["type"] == "BIPD" and r["status"] in ("active", "pending", "active_or_pending_as_of_freeze") and r["coverage_usd"]:
            b = bipd.get(r["dot_number"])
            if b is None or r["coverage_usd"] > b[0]:
                bipd[r["dot_number"]] = (r["coverage_usd"], r["insurer"], r["source"])
    bond = {r["dot_number"] for r in ins_rows if r["type"] in ("surety_bond", "trust_fund")
            and r["status"] in ("active", "pending", "active_or_pending_as_of_freeze")}
    web = web_file(act_rows, bipd, bond, sms_asof, m_ins_asof)
    with open(WEB_OUT, "w") as f:
        json.dump(web, f, ensure_ascii=False, separators=(",", ":"))
    log("web rows", len(web["rows"]), "bytes", os.path.getsize(WEB_OUT))

    # ------------------------------------------------------------ provenance
    act_fields = {
        "dot_number": "USDOT number, string without leading zeros (all sources' dot_number / usdot_number)",
        "name": "carrier legal name (SMS census legal_name; else the fmcsa_census stage name; else the carrier name on "
                "the latest inspection report, max(insp_carrier_name))",
        "dba": "doing-business-as name as published (SMS census dba_name); null when blank, 0 or redacted",
        "street": "physical street (SMS census phy_street)", "city": "physical city (phy_city)",
        "state": "physical state, 2-letter (phy_state; inspection report state when no census record)",
        "zip5": "first 5 digits of phy_zip (US only)", "country": "phy_country",
        "name_key": "resolve.nm(name)", "match": "first entity key matched: dot, name_zip5, name_state, or null",
        "name_source": "sms_census, fmcsa_census_stage or inspection_report",
        "individual": "1 when the registrant is a sole proprietor or individual (Company Census business_org_desc "
                      "INDIVIDUAL, else a name that reads as a person's name under "
                      "sam_fpds_entities.person_name_basis), else 0. Rows are kept as published either way",
        "individual_basis": "reason for individual = 1: census_individual, person_name_initial, "
                            "person_name_given_first or person_name_given_name; null when individual = 0",
        "carrier_operation": "SMS census carrier_operation code: A interstate, B intrastate hazmat, C intrastate non-hazmat",
        "carrier_operation_desc": "plain-English label of carrier_operation",
        "hm_flag": "hazardous-materials carrier flag (hm_flag)", "pc_flag": "passenger carrier flag (pc_flag)",
        "authorized_for_hire": "classification: authorized for-hire", "exempt_for_hire": "classification: exempt for-hire",
        "private_property": "classification: private carrier of property", "private_only": "private_only flag",
        "us_mail": "classification: US mail", "government": "classification: federal, state, local government or tribe",
        "power_units": "number of power units on the carrier's registration (nbr_power_unit; SMS census snapshot)",
        "drivers": "total drivers on registration (driver_total)",
        "recent_vmt": "recent vehicle miles travelled used by SMS (recent_mileage); null when 0 or blank",
        "recent_vmt_year": "year of recent_vmt (recent_mileage_year)",
        "mcs150_date": "date of the latest MCS-150 registration update (ISO)",
        "added_date": "date the carrier was added to the FMCSA census (add_date, ISO)",
        "sms_file": "AB (interstate and intrastate hazmat) or C (intrastate non-hazmat) SMS PassProperty file",
        "sms_insp_total": "SMS insp_total: inspections in the SMS 24-month measurement period ending at the snapshot",
        "sms_driver_insp_total": "SMS driver_insp_total: driver inspections in that period",
        "sms_vehicle_insp_total": "SMS vehicle_insp_total: vehicle inspections in that period",
        "sms_as_of": "SMS snapshot date (dataset rows-updated date of 4y6x-dmck)",
        "inspections_24m": "count of inspection records in the Vehicle Inspection File with insp_date in "
                           "[inspections_window_start, inspections_as_of] for this USDOT (server-side count(*))",
        "vehicle_inspections_24m": "same window, inspection levels 1, 2, 5, 6 only",
        "last_inspection_date": "latest insp_date for this USDOT in the window (ISO)",
        "inspections_window_start": "first day of the 24-month window (ISO)",
        "inspections_as_of": "latest inspection date in the Vehicle Inspection File (window end, ISO)",
        "in_sms_census": "true when the USDOT is in the SMS census snapshot (active interstate or intrastate hazmat or "
                         "intrastate carrier)",
        "as_of": "SMS snapshot date (census and SMS figures); inspection counts carry inspections_as_of",
    }
    ins_fields = {
        "dot_number": "USDOT number (Motus usdot_number; legacy rows via the legacy carrier file docket -> dot_number)",
        "docket": "MC/FF/MX docket number, leading zeros dropped (docket_number / prefix_docket_number)",
        "name": "carrier name from the activity screen (same rules as activity.name)",
        "state": "carrier physical state", "zip5": "carrier ZIP5", "name_key": "resolve.nm(name)",
        "match": "first entity key matched: dot, name_zip5, name_state, or null",
        "individual": "same as activity.individual for the carrier's USDOT",
        "individual_basis": "same as activity.individual_basis",
        "type": "BIPD (liability), cargo, surety_bond (BMC-84) or trust_fund (BMC-85), from ins_type_code",
        "type_code": "ins_type_code as published (1 BIPD, 2 cargo, 3 surety, 4 trust fund); for Motus history rows "
                     "with a blank code, taken from ins_type_desc (e.g. 'BIPD CANCELLATION' -> 1)",
        "form_code": "filing form, e.g. BMC-91X, BMC-91, BMC-34, BMC-84, BMC-85 (legacy codes prefixed BMC-)",
        "coverage_class": "primary or excess (ins_class_code P / E); null when blank",
        "coverage_usd": "maximum coverage in US dollars (max_cov_amount; legacy file publishes thousands of dollars and "
                        "is multiplied by 1,000; 0 or blank -> null)",
        "underlying_limit_usd": "underlying limit for excess layers, US dollars (underl_lim_amount; 0 -> null)",
        "insurer": "insurance or surety company name as published (insurance_company_name / name_company); not the "
                   "carrier",
        "effective_date": "policy effective date (ISO)",
        "status": "active (on file, effective), pending (on file, effective date after retrieval), cancelled, "
                  "replaced, name_change, ended (Motus history without a reason), or "
                  "active_or_pending_as_of_freeze (legacy file, as of 2026-05-14)",
        "end_date": "cancellation effective date for history rows (cancl_effective_date, ISO)",
        "source": "motus_current (c5y8-a4uz), motus_history (3uet-3z4i) or legacy_frozen (ypjt-5ydn)",
        "as_of": "rows-updated date of the source file (legacy: 2026-05-14)",
    }
    prov = {
        "dataset": DS,
        "title": "FMCSA carrier fleet, recent mileage and insurance on file",
        "publisher": "Federal Motor Carrier Safety Administration (US DOT), published on data.transportation.gov",
        "sources": sources,
        "licence": ("No licence text published: data.transportation.gov metadata license = None for every dataset "
                    "used; US federal government data (public domain under 17 U.S.C. 105). Dataset pages: "
                    "https://data.transportation.gov/d/4y6x-dmck , /d/h9zy-gjn8 , /d/kjg3-diqy , /d/fx4q-ay7w , "
                    "/d/az4n-8mr2 , /d/c5y8-a4uz , /d/3uet-3z4i , /d/ypjt-5ydn , /d/6eyk-hxee ."),
        "refresh": ("SMS files (4y6x-dmck, h9zy-gjn8, kjg3-diqy): monthly snapshot (this run: %s). Vehicle Inspection "
                    "File, Company Census and Motus insurance files: daily. Legacy insurance and carrier files: frozen "
                    "%s. Re-run monthly after the SMS snapshot.") % (sms_asof, LEGACY_FROZEN),
        "filters": ("Universe: USDOT numbers in entity_keys.json.gz (dot set, %d) plus USDOTs with >= %d inspections in "
                    "the 24 months %s to %s, by either the Vehicle Inspection File count or SMS insp_total (%d "
                    "candidates). Dropped and not staged: blank or redacted names and passenger carriers (SMS census pc_flag) that match no entity key (bus and coach operators are "
                    "outside the five sectors). Sole proprietors and individual registrants are kept as published and "
                    "flagged individual = 1 (person_rule). Candidates with no census, SMS or inspection record get no activity row "
                    "but may have insurance rows. Activity drop counts: %s. Insurance: every Motus current and history "
                    "filing whose USDOT has a usable name; legacy (frozen) filings only for dockets that have no row "
                    "in either Motus file, mapped to USDOT through the legacy carrier file; exact duplicate rows "
                    "dropped (%d). Never requested: SMS BASIC measures, inspections-with-violation counts, "
                    "acute/critical indicators, driver and vehicle out-of-service counts, inspection violation and "
                    "out-of-service totals, crash data, census phone/fax/e-mail/mailing address, insurance policy "
                    "numbers. Web file: see its note.") % (
            len(ek_dot), MIN_INSP, win_start, insp_asof, len(cand), json.dumps(dict(drop), sort_keys=True), ins_dups),
        "person_rule": ("Rows are kept and flagged, never dropped or masked, for being a person. individual = 1 when the "
                        "Company Census marks the USDOT business_org_desc = INDIVIDUAL (sole proprietor), else when its "
                        "name reads as a person's name under the shared screen sam_fpds_entities.person_name_basis "
                        "(letters only, 2-4 words, no business word, and a middle initial or common US given "
                        "names/surnames counted from the FAA registry's individual registrants); individual_basis gives "
                        "the reason. The name tested is the SMS census legal name, else the fmcsa_census stage name, "
                        "else the inspection-report carrier name; a USDOT with none of these is dropped as blank. "
                        "Insurance rows carry the flag of their USDOT. Name, dba, street and insurer name stay as "
                        "published. Filter individual = 0 to narrow a list to organisations."),
        "person_rows_dropped": 0,
        "individual_rows": {"activity": sum(r["individual"] for r in act_rows),
                            "insurance": sum(r["individual"] for r in ins_rows)},
        "individual_rows_by_basis": {"activity": dict(persons)},
        "dba_nulled_redacted": dba_nulled[0],
        "tables": {
            "activity": {"rows_source": len(cand), "rows_source_note": (
                "candidate USDOTs (entity keys plus 5+ inspections); inputs: %d USDOTs with inspections in the window "
                "(%d inspection records), %d USDOTs in the SMS PassProperty files, %d SMS census rows read") % (
                len(insp), insp_rows_total, len(sms), n_census_src[0]),
                "rows_kept": len(act_rows), "individual_rows": sum(r["individual"] for r in act_rows),
                "fields": act_fields},
            "insurance": {"rows_source": ins_src_counts["motus_current_read"] + ins_src_counts["motus_history_read"]
                          + ins_src_counts["legacy_read"],
                          "rows_source_note": "Motus current %d + Motus history %d + legacy %d rows read" % (
                              ins_src_counts["motus_current_read"], ins_src_counts["motus_history_read"],
                              ins_src_counts["legacy_read"]),
                          "rows_kept": len(ins_rows), "individual_rows": sum(r["individual"] for r in ins_rows),
                          "rows_kept_by_source": dict(collections.Counter(
                              r["source"] for r in ins_rows)),
                          "rows_kept_by_status": dict(collections.Counter(r["status"] for r in ins_rows)),
                          "fields": ins_fields},
        },
        "match_counts": {"activity_rows_by_match": dict(act_match),
                         "insurance_dots_by_match": dict(ins_match),
                         "insurance_rows_by_match": dict(ins_row_match)},
        "keys": ["dot_number", "docket (MC/FF number, as mc_number-style string)", "name", "name_key", "state", "zip5",
                 "street", "city"],
        "gaps": [
            "Includes sole proprietors and individual registrants as published (name, dba, physical street, city, "
            "state, ZIP); %d of %d activity rows and %d of %d insurance rows carry individual = 1. Phone, fax, e-mail "
            "and mailing-address columns are not requested for any row." % (
                sum(r["individual"] for r in act_rows), len(act_rows), sum(r["individual"] for r in ins_rows),
                len(ins_rows)),
            "SMS 'average power units' and 'carrier segment' are not in the published SMS PassProperty or SMS census "
            "files on data.transportation.gov; power_units is the registration figure (nbr_power_unit) from the SMS "
            "census instead.",
            "The task's insurance id ypjt-5ydn is the legacy L&I file, frozen 2026-05-14 ('will no longer be "
            "updated'); current filings come from the Motus file c5y8-a4uz instead, with legacy rows only for "
            "dockets not yet in Motus. Legacy rows may be stale (cancelled since the freeze); they carry "
            "source = legacy_frozen and as_of 2026-05-14.",
            "Legacy file publishes coverage in thousands of dollars and gives 00000 for cargo and bond rows, so "
            "legacy cargo/bond coverage_usd is null.",
            "The legacy InsHist file (6sqe-dvqs) was not read: cancellations are taken from Motus history only.",
            "Insurance is published per docket; filings for dockets with no USDOT in Motus and none in the legacy "
            "carrier file cannot be placed and are not staged.",
            "Activity counts from the SMS and vehicle files are kept in the local database only; the published layer "
            "carries fleet, recent mileage, liability cover and broker bond figures, and none of it is scored.",
        ],
        "script": "data/public/fetch/%s.py" % DS,
        "api_calls": cl.calls,
    }
    with open(PROV_OUT, "w") as f:
        json.dump(prov, f, ensure_ascii=False, indent=1)
    with open(os.path.join(a.raw_dir, "last_run.json"), "w") as f:
        json.dump({"retrieved": RETRIEVED, "note": ("raw pages kept as <tag>_pNNN.csv in this directory"
                                                     if KEEP_RAW_DIR else "raw pages were streamed, not kept")}, f)
    log("done; api calls", cl.calls)
    log("SUMMARY", json.dumps({"activity": len(act_rows), "insurance": len(ins_rows), "act_match": act_match,
                               "ins_dot_match": ins_match, "individual": persons, "drop": drop}, default=dict))


if __name__ == "__main__":
    main()
