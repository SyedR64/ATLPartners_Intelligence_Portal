#!/usr/bin/env python3
"""FAA airports, fuel and operations -> ATL public-data layer (dataset id: faa_airports_fuel). Feeds SkyMark + Rampmaster.

Sources (all Federal Aviation Administration, free public downloads, no key or login)
    1. NASR 28-day subscription, airport CSV set (current cycle read from the landing page each run):
         landing  https://www.faa.gov/air_traffic/flight_info/aeronav/aero_data/NASR_Subscription/
         cycle    https://www.faa.gov/air_traffic/flight_info/aeronav/aero_data/NASR_Subscription/<yyyy-mm-dd>
         file     https://nfdc.faa.gov/webContent/28DaySub/extra/<dd>_<Mon>_<yyyy>_APT_CSV.zip  (GET; HEAD can 503)
       Read straight out of the ZIP (never extracted): APT_BASE.csv (one row per landing facility) and
       APT_RWY.csv (runways, for the longest runway). APT_CON.csv (people) is never opened.
    2. Terminal Area Forecast (TAF), linked from https://www.faa.gov/data_research/aviation/taf
         e.g. https://taf.faa.gov/Downloads/APO100_TAF_Final_2025.zip  (year-named: re-read the page each run)
       AirportsOperations.xlsx and BasedAircraft.xlsx, streamed with a stdlib inlineStr-aware XLSX reader.
       Kept: scenario 0 (historical actuals) for the latest actual fiscal year in the file (FY2024 in the 2025 TAF).
       NASR no longer publishes annual operations or based aircraft, so these come from the TAF.
       Airports.xlsx (same zip) gives the TAF's own tower flag ATCT_FLAG (1 = airport traffic control tower).
       Operations at an airport without a tower are not tower counts but FAA estimates, so every row carries
       ops_est = true when ATCT_FLAG is 0 (falls back to NASR TWR_TYPE_CODE NON-ATCT if the TAF has no
       Airports row for the id), false when ATCT_FLAG is 1, null when there are no TAF operations.
    3. Passenger boarding and all-cargo data, linked from
         https://www.faa.gov/airports/planning_capacity/passenger_allcargo_stats/passenger
       arp-cyYYYY-all-enplanements.xlsx (rank, region, state, locid, service level, hub L/M/S/N, enplanements)
       and ARP-CYYYYY-all-cargo-airports.xlsx (landed weight, lbs). Latest calendar year linked on the page.

Filters
    airports table : NASR rows with COUNTRY_CODE = US (states and US territories; the NASR also lists some
                     Canadian, Bahamian and Pacific freely-associated-state fields, which are dropped),
                     SITE_TYPE_CODE = A (airport; not heliports, seaplane bases, gliderports...),
                     FACILITY_USE_CODE = PU (open to the public), ARPT_STATUS = O (operational), and either a
                     non-blank FUEL_TYPES or TAF operations > 0 in the latest actual year.
    enplanements   : every airport row of the all-enplanements file (footer/total rows dropped), outer-joined
                     with the all-cargo file on locid.
    web file       : airports-table rows whose FUEL_TYPES lists a jet grade (A, A+, A++, A++10, A1, A1+, B, B+, J),
                     ranked by TAF total annual operations (sum of the six itinerant/local categories, excluding
                     TRACON overflights) descending; airports with no TAF row follow, ordered by state then name.
                     Military JP grades (J4, J5, J8, J8+10) alone do not qualify.
    A value the source does not give is null, never 0. A published 0 stays 0.

source_as_of
    Every provenance source_as_of is an ISO date (YYYY-MM-DD) the publisher states, or null; the label text
    (TAF edition, calendar year, which page gave the date) goes in a separate source_as_of_note field.

Outputs
    <stage-dir>/airports.jsonl.gz, enplanements.jsonl.gz   (default ~/ATL/public-data-cache/stage/faa_airports_fuel)
    data/public/provenance/faa_airports_fuel.json
    data/public/web/faa_airports_fuel.json   (<= 2 MB)
    Raw downloads go to <raw-dir> (default ~/ATL/public-data-cache/raw/faa_airports_fuel) and everything there
    except the sample/ folder is deleted at the end unless --keep-raw is given.

Usage
    python3 data/public/fetch/faa_airports_fuel.py [--raw-dir DIR] [--stage-dir DIR] [--no-download] [--keep-raw]
                                                   [--retrieved YYYY-MM-DD]

Python 3.9, standard library only.
"""

import argparse
import csv
import datetime
import gzip
import hashlib
import html
import io
import json
import os
import re
import shutil
import sys
import time
import urllib.parse
import urllib.request
import zipfile
import xml.etree.ElementTree as ET

DATASET = "faa_airports_fuel"
TITLE = "FAA airports, fuel grades, operations and enplanements"
PUBLISHER = "Federal Aviation Administration"
USER_AGENT = "ATL-public-data/1.0"

NASR_LANDING = "https://www.faa.gov/air_traffic/flight_info/aeronav/aero_data/NASR_Subscription/"
TAF_LANDING = "https://www.faa.gov/data_research/aviation/taf"
PAX_LANDING = "https://www.faa.gov/airports/planning_capacity/passenger_allcargo_stats/passenger"
TERMS_URL = "https://www.faa.gov/web_policies"

HERE = os.path.dirname(os.path.abspath(__file__))
REPO_ROOT = os.path.abspath(os.path.join(HERE, "..", "..", ".."))
DEFAULT_RAW = os.path.expanduser("~/ATL/public-data-cache/raw/" + DATASET)
DEFAULT_STAGE = os.path.expanduser("~/ATL/public-data-cache/stage/" + DATASET)
PROV_PATH = os.path.join(REPO_ROOT, "data", "public", "provenance", DATASET + ".json")
WEB_PATH = os.path.join(REPO_ROOT, "data", "public", "web", DATASET + ".json")
WEB_MAX_BYTES = 2 * 1024 * 1024

# Fuel grade codes (NASR APT data layout). Jet grades that count as "sells jet fuel":
JET_GRADES = ["A", "A+", "A++", "A++10", "A1", "A1+", "B", "B+", "J"]
MILITARY_JET_GRADES = ["J4", "J5", "J8", "J8+10"]
MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"]
HUB_NAMES = {"L": "Large hub", "M": "Medium hub", "S": "Small hub", "N": "Nonhub primary"}


# --- small helpers -------------------------------------------------------------------------------
def log(msg):
    print("[%s] %s" % (DATASET, msg), flush=True)


def http_get(url, timeout=120):
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    return urllib.request.urlopen(req, timeout=timeout)


def fetch_text(url):
    with http_get(url) as r:
        data = r.read()
    time.sleep(0.5)
    return data.decode("utf-8", "replace")


def download(url, dest):
    """Stream url to dest; return (bytes, sha256)."""
    tmp = dest + ".part"
    h = hashlib.sha256()
    n = 0
    with http_get(url, timeout=300) as r, open(tmp, "wb") as f:
        while True:
            chunk = r.read(1 << 20)
            if not chunk:
                break
            f.write(chunk)
            h.update(chunk)
            n += len(chunk)
    os.replace(tmp, dest)
    time.sleep(0.5)
    return n, h.hexdigest()


def file_sha(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return os.path.getsize(path), h.hexdigest()


def blank(v):
    return v is None or (isinstance(v, str) and v.strip() == "")


def s(v):
    """Trimmed string or None."""
    if v is None:
        return None
    v = str(v).strip()
    return v or None


def num(v):
    """Parse a number; integral values come back as int. Blank -> None."""
    if v is None:
        return None
    if isinstance(v, (int, float)):
        f = float(v)
    else:
        t = str(v).strip().replace(",", "")
        if not t:
            return None
        try:
            f = float(t)
        except ValueError:
            return None
    if f == int(f):
        return int(f)
    return f


def iso_date(v):
    """yyyy/mm/dd or yyyy/mm -> yyyy-mm-dd / yyyy-mm; else None."""
    v = s(v)
    if not v:
        return None
    return v.replace("/", "-")


def sum_or_none(vals):
    vals = [v for v in vals if v is not None]
    return sum(vals) if vals else None


# --- XLSX streaming reader (stdlib) -------------------------------------------------------------
def _local(tag):
    return tag.rsplit("}", 1)[-1] if "}" in tag else tag.split(":")[-1]


def _col_index(ref):
    letters = re.match(r"[A-Z]+", ref).group(0)
    n = 0
    for ch in letters:
        n = n * 26 + (ord(ch) - 64)
    return n - 1


def xlsx_rows(xlsx):
    """Yield each row of the first worksheet as a list of str/None. Handles sharedStrings, inlineStr, x: prefixes.
    `xlsx` is a path or a file-like object."""
    with zipfile.ZipFile(xlsx) as z:
        names = z.namelist()
        shared = []
        if "xl/sharedStrings.xml" in names:
            with z.open("xl/sharedStrings.xml") as f:
                for _, el in ET.iterparse(f, events=("end",)):
                    if _local(el.tag) == "si":
                        shared.append("".join(t.text or "" for t in el.iter() if _local(t.tag) == "t"))
                        el.clear()
        sheets = sorted(n for n in names if re.match(r"xl/worksheets/sheet\d+\.xml$", n))
        sheet = "xl/worksheets/sheet1.xml" if "xl/worksheets/sheet1.xml" in names else sheets[0]
        with z.open(sheet) as f:
            row = {}
            for _, el in ET.iterparse(f, events=("end",)):
                tag = _local(el.tag)
                if tag == "c":
                    ref = el.get("r")
                    t = el.get("t")
                    val = None
                    if t == "inlineStr":
                        val = "".join(x.text or "" for x in el.iter() if _local(x.tag) == "t")
                    else:
                        for ch in el:
                            if _local(ch.tag) == "v":
                                val = ch.text
                        if t == "s" and val is not None:
                            val = shared[int(val)]
                    if ref is not None:
                        row[_col_index(ref)] = val
                    el.clear()
                elif tag == "row":
                    if row:
                        width = max(row) + 1
                        yield [row.get(i) for i in range(width)]
                    else:
                        yield []
                    row = {}
                    el.clear()


def xlsx_records(xlsx, header_key):
    """Yield dicts keyed by the header row (the first row containing header_key)."""
    header = None
    for r in xlsx_rows(xlsx):
        if header is None:
            if any(isinstance(c, str) and c.strip() == header_key for c in r):
                header = [re.sub(r"\s+", " ", c or "").strip() for c in r]
            continue
        rec = {}
        for i, h in enumerate(header):
            if h:
                rec[h] = r[i] if i < len(r) else None
        yield rec


# --- source discovery ----------------------------------------------------------------------------
def discover_nasr():
    page = fetch_text(NASR_LANDING)
    m = re.search(r"<h2>\s*Current\s*</h2>(.*?)</ul>", page, re.S | re.I)
    block = m.group(1) if m else page
    d = re.search(r"NASR_Subscription/(\d{4}-\d{2}-\d{2})", block)
    if not d:
        raise SystemExit("could not find the current NASR cycle on " + NASR_LANDING)
    cycle = d.group(1)
    cycle_url = NASR_LANDING + cycle
    zip_url = None
    try:
        cpage = fetch_text(cycle_url)
        z = re.search(r'href="([^"]*APT_CSV\.zip)"', cpage)
        if z:
            zip_url = urllib.parse.urljoin(cycle_url, html.unescape(z.group(1)))
    except Exception as e:  # fall back to the documented file-name pattern
        log("cycle page not read (%s); using the file-name pattern" % e)
    if not zip_url:
        dt = datetime.date.fromisoformat(cycle)
        zip_url = "https://nfdc.faa.gov/webContent/28DaySub/extra/%02d_%s_%d_APT_CSV.zip" % (
            dt.day, MONTHS[dt.month - 1], dt.year)
    return cycle, cycle_url, zip_url


def discover_taf():
    page = fetch_text(TAF_LANDING)
    links = re.findall(r'href="([^"]+\.zip)"', page, re.I)
    links = [urllib.parse.urljoin(TAF_LANDING, html.unescape(l)) for l in links]
    taf = [l for l in links if "taf" in l.lower()]
    if not taf:
        raise SystemExit("no TAF zip link found on " + TAF_LANDING)

    def yr(u):
        m = re.search(r"(20\d\d)", u)
        return int(m.group(1)) if m else 0
    taf.sort(key=yr, reverse=True)
    updated = re.search(r"Last updated:\s*([A-Za-z]+,\s*[A-Za-z]+\s+\d+,\s*\d{4})", page)
    return taf[0], (updated.group(1) if updated else None)


def discover_pax():
    page = fetch_text(PAX_LANDING)
    links = [urllib.parse.urljoin(PAX_LANDING, html.unescape(l))
             for l in re.findall(r'href="([^"]+\.xlsx)"', page, re.I)]

    def pick(pat):
        c = [l for l in links if re.search(pat, l, re.I)]
        c.sort(key=lambda u: int(re.search(r"cy(\d{4})", u, re.I).group(1)), reverse=True)
        return c[0] if c else None
    enpl = pick(r"cy\d{4}-all-enplanements\.xlsx$")
    cargo = pick(r"cy\d{4}-all-cargo-airports\.xlsx$")
    upd = re.search(r"Passenger Boardings, Rank Order.*?\(updated\s*([\d/]+)\)", re.sub(r"<[^>]+>", " ", page), re.S)
    cupd = re.search(r"Cargo Data\s*\(added\s*([\d/]+)\)", re.sub(r"<[^>]+>", " ", page), re.S)
    return enpl, cargo, (upd.group(1) if upd else None), (cupd.group(1) if cupd else None)


def mdy_to_iso(v):
    if not v:
        return None
    m, d, y = v.split("/")
    return "%04d-%02d-%02d" % (int(y), int(m), int(d))


def long_date_to_iso(v):
    """'Friday, February 27, 2026' -> '2026-02-27'; None if it does not parse."""
    if not v:
        return None
    try:
        return datetime.datetime.strptime(re.sub(r"\s+", " ", v.strip()), "%A, %B %d, %Y").date().isoformat()
    except ValueError:
        return None


# --- readers -------------------------------------------------------------------------------------
def read_nasr(zip_path):
    """Return (base_rows, rwy_longest {site_no: (len_ft, surface)}, eff_date, rows_source)."""
    with zipfile.ZipFile(zip_path) as z:
        names = {os.path.basename(n): n for n in z.namelist()}
        base = []
        with z.open(names["APT_BASE.csv"]) as f:
            rd = csv.DictReader(io.TextIOWrapper(f, encoding="utf-8-sig", newline=""))
            for r in rd:
                base.append(r)
        rwy = {}
        with z.open(names["APT_RWY.csv"]) as f:
            rd = csv.DictReader(io.TextIOWrapper(f, encoding="utf-8-sig", newline=""))
            for r in rd:
                ln = num(r.get("RWY_LEN"))
                if ln is None:
                    continue
                key = r["SITE_NO"]
                if key not in rwy or ln > rwy[key][0]:
                    rwy[key] = (ln, s(r.get("SURFACE_TYPE_CODE")))
    effs = sorted({r["EFF_DATE"] for r in base if r.get("EFF_DATE")})
    eff = iso_date(effs[-1]) if effs else None
    return base, rwy, eff


def read_taf(zip_path):
    """Return (ops {locid: row}, based {locid: row}, ops year, based year, atct {locid: bool}, counts)."""
    with zipfile.ZipFile(zip_path) as z:
        names = {os.path.basename(n): n for n in z.namelist()}
        member_dates = sorted(datetime.date(*z.getinfo(n).date_time[:3]).isoformat() for n in z.namelist())

        def load(member, fields):
            data = io.BytesIO(z.read(names[member]))
            out = {}
            locids_all = set()
            for rec in xlsx_records(data, "locid"):
                loc = s(rec.get("locid"))
                if not loc:
                    continue
                locids_all.add(loc)
                if num(rec.get("scenario")) != 0:
                    continue
                yr = num(rec.get("ayear"))
                if yr is None:
                    continue
                out.setdefault(yr, {})[loc] = {k: num(rec.get(k)) for k in fields}
            return out, locids_all

        ops_by_year, ops_locids = load("AirportsOperations.xlsx",
                                       ["itn_Ac", "itn_at", "itn_ga", "itn_mil", "loc_ga", "loc_mil", "tot_overs"])
        based_by_year, based_locids = load("BasedAircraft.xlsx", ["single", "jet", "multi", "helo", "other"])
        atct = {}
        if "Airports.xlsx" in names:
            for rec in xlsx_records(io.BytesIO(z.read(names["Airports.xlsx"])), "LOCID"):
                loc, flag = s(rec.get("LOCID")), num(rec.get("ATCT_FLAG"))
                if loc and flag in (0, 1):
                    atct[loc] = bool(flag)
    year = max(ops_by_year)
    byear = max(based_by_year)
    return (ops_by_year[year], based_by_year.get(year, {}), year, byear, atct,
            {"ops_locids": len(ops_locids), "based_locids": len(based_locids), "atct_locids": len(atct),
             "ops_latest_rows": len(ops_by_year[year]), "based_latest_rows": len(based_by_year.get(year, {})),
             "member_date_max": member_dates[-1] if member_dates else None})


LOCID_RE = re.compile(r"^[A-Z0-9]{3,4}$")


def is_airport_row(locid, rank, st):
    return (locid is not None and LOCID_RE.match(locid) and re.search(r"[A-Z]", locid)
            and num(rank) is not None and st is not None and re.match(r"^[A-Z]{2}$", st))


def hub_code(v):
    """FAA hub letter L/M/S/N; the files write "None" or "-" for airports without a hub class -> null."""
    v = s(v)
    return v if v in HUB_NAMES else None


def frac(v):
    f = num(v)
    return round(f, 4) if isinstance(f, float) else f


def rank_or_none(v):
    """The cargo file ranks airports with no qualifying landed weight as 9999 (a placeholder, not a rank) -> null."""
    n = num(v)
    return None if n == 9999 else n


def read_enplanements(path):
    rows, raw = [], 0
    for rec in xlsx_records(path, "Locid"):
        if all(blank(v) for v in rec.values()):
            continue
        raw += 1
        loc, st = s(rec.get("Locid")), s(rec.get("ST"))
        if not is_airport_row(loc, rec.get("Rank"), st):
            continue
        cy = [k for k in rec if re.match(r"CY\s*\d+\s*Enplanements", k)]
        cy.sort(key=lambda k: int(re.search(r"\d+", k).group(0)), reverse=True)
        rows.append({
            "faa_id": loc, "rank": num(rec.get("Rank")), "faa_region": s(rec.get("RO")), "state": st,
            "city": s(rec.get("City")), "name": s(rec.get("Airport Name")),
            "service_level": s(rec.get("S/L")), "hub": hub_code(rec.get("Hub")),
            "enplanements_latest": num(rec.get(cy[0])), "enplanements_prior": num(rec.get(cy[1])),
            "enpl_change_frac": frac(rec.get("% Change")),
            "_cols": cy,
        })
    return rows, raw


def read_cargo(path):
    rows, raw = [], 0
    for rec in xlsx_records(path, "Locid"):
        if all(blank(v) for v in rec.values()):
            continue
        raw += 1
        loc, st = s(rec.get("Locid")), s(rec.get("ST"))
        if not is_airport_row(loc, rec.get("Rank"), st):
            continue
        lw = [k for k in rec if re.match(r"\d{4}\s*Landed Weight", k)]
        lw.sort(key=lambda k: int(k[:4]), reverse=True)
        rows.append({
            "faa_id": loc, "cargo_rank": rank_or_none(rec.get("Rank")), "state": st, "city": s(rec.get("City")),
            "name": s(rec.get("Airport Name")), "service_level": s(rec.get("Svc Lvl")), "hub": hub_code(rec.get("Hub")),
            "cargo_landed_lbs_latest": num(rec.get(lw[0])), "cargo_landed_lbs_prior": num(rec.get(lw[1])),
            "cargo_change_frac": frac(rec.get("% Change")), "_cols": lw,
        })
    return rows, raw


# --- build ---------------------------------------------------------------------------------------
def split_list(v):
    v = s(v)
    return [t.strip() for t in v.split(",") if t.strip()] if v else []


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--raw-dir", default=DEFAULT_RAW)
    ap.add_argument("--stage-dir", default=DEFAULT_STAGE)
    ap.add_argument("--no-download", action="store_true", help="reuse files already in --raw-dir")
    ap.add_argument("--keep-raw", action="store_true", help="do not delete raw downloads at the end")
    ap.add_argument("--retrieved", default=datetime.date.today().isoformat())
    a = ap.parse_args()
    os.makedirs(a.raw_dir, exist_ok=True)
    os.makedirs(a.stage_dir, exist_ok=True)

    # 1. discover current files from the publisher's own pages
    cycle, cycle_url, nasr_url = discover_nasr()
    taf_url, taf_page_updated = discover_taf()
    enpl_url, cargo_url, enpl_updated, cargo_added = discover_pax()
    log("NASR cycle %s -> %s" % (cycle, nasr_url))
    log("TAF -> %s (page updated %s)" % (taf_url, taf_page_updated))
    log("enplanements -> %s ; cargo -> %s" % (enpl_url, cargo_url))
    if not enpl_url or not cargo_url:
        raise SystemExit("enplanement/cargo links not found on " + PAX_LANDING)

    sources = []
    paths = {}
    for key, url in (("nasr", nasr_url), ("taf", taf_url), ("enpl", enpl_url), ("cargo", cargo_url)):
        fname = os.path.basename(urllib.parse.urlparse(url).path)
        dest = os.path.join(a.raw_dir, fname)
        if a.no_download and os.path.exists(dest):
            n, sha = file_sha(dest)
        else:
            log("GET " + url)
            n, sha = download(url, dest)
        paths[key] = dest
        sources.append({"key": key, "url": url, "file": fname, "retrieved": a.retrieved, "bytes": n, "sha256": sha})
        log("  %s %d bytes sha256 %s" % (fname, n, sha))

    # 2. read
    base, rwy, eff = read_nasr(paths["nasr"])
    log("NASR APT_BASE rows %d, EFF_DATE %s, runways for %d sites" % (len(base), eff, len(rwy)))
    ops, based, ops_year, based_year, atct, taf_counts = read_taf(paths["taf"])
    log("TAF ops FY%d rows %d ; based FY%d rows %d ; ATCT flags %d (towered %d)" % (
        ops_year, len(ops), based_year, len(based), len(atct), sum(1 for v in atct.values() if v)))
    enpl_rows, enpl_raw = read_enplanements(paths["enpl"])
    cargo_rows, cargo_raw = read_cargo(paths["cargo"])
    enpl_cy = re.search(r"cy(\d{4})", enpl_url, re.I).group(1)
    cargo_cy = re.search(r"cy(\d{4})", cargo_url, re.I).group(1)
    log("enplanement rows %d (of %d non-blank sheet rows) ; cargo rows %d (of %d)"
        % (len(enpl_rows), enpl_raw, len(cargo_rows), cargo_raw))
    enpl = {r["faa_id"]: r for r in enpl_rows}
    cargo = {r["faa_id"]: r for r in cargo_rows}
    if len(enpl) != len(enpl_rows) or len(cargo) != len(cargo_rows):
        log("WARNING duplicate locids in enplanement/cargo files")

    # 3. airports table
    airports = []
    counts = {"nasr_rows": len(base), "site_A_use_PU_status_O": 0, "with_fuel": 0, "with_jet": 0,
              "kept_ops_only": 0, "dropped_non_us": 0, "dropped_non_us_jet": 0}
    for r in base:
        if r.get("SITE_TYPE_CODE") != "A" or r.get("FACILITY_USE_CODE") != "PU" or r.get("ARPT_STATUS") != "O":
            continue
        counts["site_A_use_PU_status_O"] += 1
        if r.get("COUNTRY_CODE") != "US":
            counts["dropped_non_us"] += 1
            if split_list(r.get("FUEL_TYPES")) and any(g in JET_GRADES for g in split_list(r.get("FUEL_TYPES"))):
                counts["dropped_non_us_jet"] += 1
            continue
        fid = s(r.get("ARPT_ID"))
        fuels = split_list(r.get("FUEL_TYPES"))
        o = ops.get(fid)
        ops_cols = None
        if o is not None:
            ops_cols = [o["itn_Ac"], o["itn_at"], o["itn_ga"], o["itn_mil"], o["loc_ga"], o["loc_mil"]]
        ops_total = sum_or_none(ops_cols) if ops_cols else None
        if not fuels and not (ops_total and ops_total > 0):
            continue
        # TAF tower flag; NASR tower type only when the TAF has no Airports row for this id
        taf_atct = atct.get(fid)
        if taf_atct is not None:
            ops_est, est_basis = (not taf_atct), "taf_atct_flag"
        else:
            twr = s(r.get("TWR_TYPE_CODE"))
            ops_est, est_basis = ((twr == "NON-ATCT") if twr else None), ("nasr_tower_type" if twr else None)
        if ops_total is None:
            ops_est, est_basis = None, None
        else:
            counts["ops_est_basis_" + str(est_basis)] = counts.get("ops_est_basis_" + str(est_basis), 0) + 1
        if fuels:
            counts["with_fuel"] += 1
        else:
            counts["kept_ops_only"] += 1
        jet = [g for g in fuels if g in JET_GRADES]
        if jet:
            counts["with_jet"] += 1
        b = based.get(fid)
        rl = rwy.get(r["SITE_NO"])
        e = enpl.get(fid)
        c = cargo.get(fid)
        airports.append({
            "faa_id": fid, "icao_id": s(r.get("ICAO_ID")), "site_no": s(r.get("SITE_NO")),
            "name": s(r.get("ARPT_NAME")), "city": s(r.get("CITY")), "county": s(r.get("COUNTY_NAME")),
            "state": s(r.get("STATE_CODE")), "country": s(r.get("COUNTRY_CODE")), "faa_region": s(r.get("REGION_CODE")),
            "lat": num(r.get("LAT_DECIMAL")), "lon": num(r.get("LONG_DECIMAL")), "elev_ft": num(r.get("ELEV")),
            "ownership": s(r.get("OWNERSHIP_TYPE_CODE")), "use": s(r.get("FACILITY_USE_CODE")),
            "status": s(r.get("ARPT_STATUS")), "site_type": s(r.get("SITE_TYPE_CODE")),
            "fuel_types": fuels, "jet_grades": jet, "sells_jet_fuel": bool(jet),
            "other_fuel": [g for g in fuels if g not in JET_GRADES],
            "military_jet": any(g in MILITARY_JET_GRADES for g in fuels),
            "contract_fuel": s(r.get("CONTR_FUEL_AVBL")),
            "services": split_list(r.get("OTHER_SERVICES")),
            "airframe_repair": s(r.get("AIRFRAME_REPAIR_SER_CODE")), "powerplant_repair": s(r.get("PWR_PLANT_REPAIR_SER")),
            "tower_type": s(r.get("TWR_TYPE_CODE")), "far139_class": s(r.get("FAR_139_TYPE_CODE")),
            "nasp_code": s(r.get("NASP_CODE")), "customs": s(r.get("CUST_FLAG")), "landing_fee": s(r.get("LNDG_FEE_FLAG")),
            "last_inspection": iso_date(r.get("LAST_INSPECTION")), "last_info_response": iso_date(r.get("LAST_INFO_RESPONSE")),
            "activation_date": iso_date(r.get("ACTIVATION_DATE")),
            "longest_runway_ft": rl[0] if rl else None, "longest_runway_surface": rl[1] if rl else None,
            "ops_air_carrier": o["itn_Ac"] if o else None, "ops_air_taxi": o["itn_at"] if o else None,
            "ops_ga_itinerant": o["itn_ga"] if o else None, "ops_mil_itinerant": o["itn_mil"] if o else None,
            "ops_ga_local": o["loc_ga"] if o else None, "ops_mil_local": o["loc_mil"] if o else None,
            "ops_total": ops_total, "ops_year": ("FY%d" % ops_year) if o else None,
            "taf_atct": taf_atct, "ops_est": ops_est, "ops_est_basis": est_basis,
            "based_single": b["single"] if b else None, "based_jet": b["jet"] if b else None,
            "based_multi": b["multi"] if b else None, "based_helo": b["helo"] if b else None,
            "based_other": b["other"] if b else None,
            "based_total": sum_or_none([b[k] for k in ("single", "jet", "multi", "helo", "other")]) if b else None,
            "based_year": ("FY%d" % ops_year) if b else None,
            "hub": e["hub"] if e else None, "service_level": e["service_level"] if e else None,
            "enplanements_cy%s" % enpl_cy[2:]: e["enplanements_latest"] if e else None,
            "enplanements_cy%s" % str(int(enpl_cy) - 1)[2:]: e["enplanements_prior"] if e else None,
            "cargo_landed_lbs_cy%s" % cargo_cy[2:]: c["cargo_landed_lbs_latest"] if c else None,
            "nasr_eff_date": iso_date(r.get("EFF_DATE")),
        })
    log("airports kept %d (%s)" % (len(airports), counts))

    # 4. enplanements table (outer join of the two FAA files)
    ek = "enplanements_cy%s" % enpl_cy[2:]
    ek0 = "enplanements_cy%s" % str(int(enpl_cy) - 1)[2:]
    ck = "cargo_landed_lbs_cy%s" % cargo_cy[2:]
    ck0 = "cargo_landed_lbs_cy%s" % str(int(cargo_cy) - 1)[2:]
    enpl_table = []
    for loc in sorted(set(enpl) | set(cargo)):
        e, c = enpl.get(loc), cargo.get(loc)
        src = e or c
        enpl_table.append({
            "faa_id": loc, "name": src["name"], "city": src["city"], "state": src["state"],
            "faa_region": e["faa_region"] if e else None,
            "service_level": (e or c)["service_level"], "hub": (e or c)["hub"],
            "enpl_rank": e["rank"] if e else None, ek: e["enplanements_latest"] if e else None,
            ek0: e["enplanements_prior"] if e else None, "enpl_change_frac": e["enpl_change_frac"] if e else None,
            "cargo_rank": c["cargo_rank"] if c else None, ck: c["cargo_landed_lbs_latest"] if c else None,
            ck0: c["cargo_landed_lbs_prior"] if c else None, "cargo_change_frac": c["cargo_change_frac"] if c else None,
            "in_enplanement_file": e is not None, "in_cargo_file": c is not None,
        })

    # 5. write stage tables
    def write_jsonl(name, rows):
        p = os.path.join(a.stage_dir, name + ".jsonl.gz")
        with gzip.open(p, "wt", encoding="utf-8") as f:
            for row in rows:
                f.write(json.dumps(row, ensure_ascii=False, separators=(",", ":")) + "\n")
        log("wrote %s (%d rows, %d bytes)" % (p, len(rows), os.path.getsize(p)))
        return p
    write_jsonl("airports", airports)
    write_jsonl("enplanements", enpl_table)

    # 6. web file
    jet_rows = [r for r in airports if r["sells_jet_fuel"]]
    ranked = sorted([r for r in jet_rows if r["ops_total"] is not None],
                    key=lambda r: (-r["ops_total"], r["state"] or "", r["name"] or ""))
    unranked = sorted([r for r in jet_rows if r["ops_total"] is None],
                      key=lambda r: (r["state"] or "", r["name"] or "", r["faa_id"] or ""))
    cols = ["faa_id", "icao", "name", "city", "state", "lat", "lon", "jet_grades", "other_fuel", "ops_total",
            "ops_est", "ops_air_carrier", "ops_air_taxi", "ops_ga", "ops_mil", "based_total", "based_jet", "hub",
            "enpl_cy%s" % enpl_cy[2:], "tower", "rwy_ft", "last_5010_insp", "services"]

    def add(*v):
        return sum_or_none(list(v))
    web_rows = []
    for r in ranked + unranked:
        web_rows.append([
            r["faa_id"], r["icao_id"], r["name"], r["city"], r["state"],
            round(r["lat"], 5) if r["lat"] is not None else None, round(r["lon"], 5) if r["lon"] is not None else None,
            ",".join(r["jet_grades"]), ",".join(r["other_fuel"]) or None, r["ops_total"], r["ops_est"],
            r["ops_air_carrier"], r["ops_air_taxi"], add(r["ops_ga_itinerant"], r["ops_ga_local"]),
            add(r["ops_mil_itinerant"], r["ops_mil_local"]), r["based_total"], r["based_jet"], r["hub"], r[ek],
            r["tower_type"], r["longest_runway_ft"], r["last_inspection"], ",".join(r["services"]) or None,
        ])
    note = ("Rule: every US (NASR COUNTRY_CODE US, incl. territories) public-use (NASR FACILITY_USE_CODE PU), operational (ARPT_STATUS O) airport (site type A) whose "
            "NASR FUEL_TYPES lists a jet grade (A, A+, A++, A++10, A1, A1+, B, B+ or J; military JP grades alone do not "
            "count), %d rows, ranked by annual operations descending; the %d airports with no TAF row follow (ops null), "
            "ordered by state then name. Fuel = grades the FAA lists as available for public use (NASR cycle %s); the FAA "
            "publishes no fuel provider/FBO names, prices or gallons. ops = FAA Terminal Area Forecast FY%d actuals "
            "(scenario 0), sum of itinerant air carrier, air taxi/commuter, GA and military plus local GA and military; "
            "TRACON overflights excluded. NASR no longer publishes operations or based aircraft. ops_est = true where "
            "the TAF's own tower flag (ATCT_FLAG) says the airport has no air traffic control tower: there the FAA "
            "has no tower count and the operations figures are FAA estimates, not counts (%d of the %d rows with "
            "ops); false = towered airport (tower count); null = no TAF operations. ops_ga = itinerant + local GA; ops_mil = itinerant + local military. "
            "based = TAF FY%d based aircraft (single, multi, jet, helo, other; hubs often report 0 GA based aircraft). "
            "hub = CY%s FAA passenger boarding file (L large, M medium, S small, N nonhub primary; null = not a primary "
            "airport in that file). enpl = CY%s enplanements. tower = NASR tower type. rwy_ft = longest runway length. "
            "last_5010_insp = last FAA 5010 physical inspection date." % (
                len(web_rows), len(unranked), eff, ops_year, sum(1 for r in ranked if r["ops_est"]), len(ranked),
                ops_year, enpl_cy, enpl_cy))
    web = {"dataset": DATASET, "title": TITLE, "source_url": NASR_LANDING, "retrieved": a.retrieved,
           "source_as_of": eff, "note": note, "cols": cols, "rows": web_rows}
    os.makedirs(os.path.dirname(WEB_PATH), exist_ok=True)
    blob = json.dumps(web, ensure_ascii=False, separators=(",", ":"))
    if len(blob.encode("utf-8")) > WEB_MAX_BYTES:
        raise SystemExit("web file over 2 MB")
    with open(WEB_PATH, "w", encoding="utf-8") as f:
        f.write(blob)
    log("wrote %s (%d rows, %d bytes)" % (WEB_PATH, len(web_rows), len(blob.encode("utf-8"))))

    # 7. provenance
    # source_as_of is always an ISO date the publisher states (or null); the label goes in source_as_of_note.
    taf_page_iso = long_date_to_iso(taf_page_updated)
    taf_edition = re.search(r"(20\d\d)", os.path.basename(taf_url)).group(1)
    as_of = {
        "nasr": (eff, "NASR 28-day cycle effective %s (APT_BASE EFF_DATE)" % eff),
        "taf": (taf_page_iso or taf_counts["member_date_max"],
                "%s TAF; date is the TAF page's 'Last updated' (%s); zip members dated %s; operations and based "
                "aircraft are FY%d actuals (Oct %d - Sep %d)" % (
                    taf_edition, taf_page_updated or "not shown", taf_counts["member_date_max"], ops_year,
                    ops_year - 1, ops_year)),
        "enpl": (mdy_to_iso(enpl_updated),
                 "CY%s enplanements; date is the passenger-boarding page's '(updated ...)' text%s" % (
                     enpl_cy, "" if enpl_updated else " (not found on this run)")),
        "cargo": (mdy_to_iso(cargo_added),
                  "CY%s all-cargo landed weight; date is the page's 'Cargo Data (added ...)' text%s" % (
                      cargo_cy, "" if cargo_added else " (not found on this run)")),
    }
    srcs = []
    for sct in sources:
        d = dict(sct)
        d["source_as_of"], d["source_as_of_note"] = as_of[d.pop("key")]
        srcs.append(d)
    srcs.insert(1, {"url": cycle_url, "file": None, "retrieved": a.retrieved, "bytes": None, "sha256": None,
                    "source_as_of": eff, "source_as_of_note": "NASR cycle effective date",
                    "role": "NASR cycle landing page, read to find the APT CSV zip"})
    srcs.append({"url": TAF_LANDING, "file": None, "retrieved": a.retrieved, "bytes": None, "sha256": None,
                 "source_as_of": taf_page_iso, "source_as_of_note": "page 'Last updated' date",
                 "role": "TAF landing page, read to find the current TAF zip"})
    srcs.append({"url": PAX_LANDING, "file": None, "retrieved": a.retrieved, "bytes": None, "sha256": None,
                 "source_as_of": None, "source_as_of_note": "the page dates each file separately (see the xlsx sources)",
                 "role": "Passenger boarding / all-cargo page, read to find the latest CY files"})

    yr = "FY%d" % ops_year
    af = {
        "faa_id": "FAA location identifier (NASR ARPT_ID; = TAF LOCID and enplanement Locid, join key)",
        "icao_id": "ICAO identifier (NASR ICAO_ID), null if none",
        "site_no": "FAA landing facility site number (NASR SITE_NO), string",
        "name": "airport name as published (NASR ARPT_NAME)", "city": "associated city (NASR CITY)",
        "county": "NASR COUNTY_NAME", "state": "NASR STATE_CODE (2-letter; territories included)",
        "country": "NASR COUNTRY_CODE", "faa_region": "NASR REGION_CODE",
        "lat": "latitude, decimal degrees (NASR LAT_DECIMAL)", "lon": "longitude, decimal degrees (NASR LONG_DECIMAL)",
        "elev_ft": "field elevation, feet MSL (NASR ELEV)",
        "ownership": "NASR OWNERSHIP_TYPE_CODE (PU public, PR private, MA/MR/MN Air Force/Army/Navy, CG Coast Guard)",
        "use": "NASR FACILITY_USE_CODE (always PU here)", "status": "NASR ARPT_STATUS (always O here)",
        "site_type": "NASR SITE_TYPE_CODE (always A here)",
        "fuel_types": "list of fuel grades available for public use (NASR FUEL_TYPES)",
        "jet_grades": "subset of fuel_types that are jet grades A, A+, A++, A++10, A1, A1+, B, B+, J",
        "sells_jet_fuel": "true if jet_grades is non-empty (the web-file rule)",
        "other_fuel": "fuel_types that are not in the jet list (avgas, mogas, UL, military JP, hydrogen...)",
        "military_jet": "true if FUEL_TYPES lists a military JP grade (J4, J5, J8, J8+10)",
        "contract_fuel": "NASR CONTR_FUEL_AVBL (Y/N, null when blank)",
        "services": "NASR OTHER_SERVICES codes (e.g. AFRT, AMB, AVNCS, CARGO, CHTR, INSTR, RNTL, SALES, SURV)",
        "airframe_repair": "NASR AIRFRAME_REPAIR_SER_CODE (MAJOR/MINOR/NONE)",
        "powerplant_repair": "NASR PWR_PLANT_REPAIR_SER (MAJOR/MINOR/NONE)",
        "tower_type": "NASR TWR_TYPE_CODE (NON-ATCT, ATCT, ATCT-TRACON, ...)",
        "far139_class": "NASR FAR_139_TYPE_CODE (Part 139 certificate class), null if none",
        "nasp_code": "NASR NASP_CODE (NPIAS/ASP code)", "customs": "NASR CUST_FLAG", "landing_fee": "NASR LNDG_FEE_FLAG",
        "last_inspection": "last FAA 5010 physical inspection date, yyyy-mm-dd (NASR LAST_INSPECTION)",
        "last_info_response": "last date the airport answered an FAA information request (NASR LAST_INFO_RESPONSE)",
        "activation_date": "NASR ACTIVATION_DATE (yyyy-mm)",
        "longest_runway_ft": "longest runway length in feet (max NASR APT_RWY RWY_LEN for the site)",
        "longest_runway_surface": "SURFACE_TYPE_CODE of that runway (APT_RWY)",
        "ops_air_carrier": "TAF %s itinerant air carrier operations (itn_Ac), scenario 0 actual" % yr,
        "ops_air_taxi": "TAF %s itinerant air taxi and commuter operations (itn_at)" % yr,
        "ops_ga_itinerant": "TAF %s itinerant general aviation operations (itn_ga)" % yr,
        "ops_mil_itinerant": "TAF %s itinerant military operations (itn_mil)" % yr,
        "ops_ga_local": "TAF %s local general aviation operations (loc_ga)" % yr,
        "ops_mil_local": "TAF %s local military operations (loc_mil)" % yr,
        "ops_total": "sum of the six TAF operation columns above (tot_overs, TRACON overflights, excluded); "
                     "null when the airport has no TAF row",
        "ops_year": "fiscal year of the ops figures (Oct-Sep), null when no TAF row",
        "taf_atct": "TAF Airports.xlsx ATCT_FLAG as true/false (true = airport traffic control tower); null when the "
                    "TAF has no Airports row for this id",
        "ops_est": "true when the ops_* figures are FAA estimates, not tower counts: TAF ATCT_FLAG 0 (no tower), or, "
                   "only when the TAF has no Airports row, NASR TWR_TYPE_CODE NON-ATCT; false for towered airports; "
                   "null when there are no TAF operations",
        "ops_est_basis": "which flag set ops_est: taf_atct_flag or nasr_tower_type (null when ops_est is null)",
        "based_single": "TAF %s based single-engine aircraft" % yr, "based_jet": "TAF %s based jet aircraft" % yr,
        "based_multi": "TAF %s based multi-engine aircraft" % yr, "based_helo": "TAF %s based helicopters" % yr,
        "based_other": "TAF %s other based aircraft" % yr, "based_total": "sum of the five based-aircraft columns",
        "based_year": "fiscal year of the based-aircraft figures",
        "hub": "CY%s hub class from the all-enplanements file (L/M/S/N), null if not a primary airport in that file" % enpl_cy,
        "service_level": "CY%s service level from the all-enplanements file (P primary, CS non-primary commercial, ...)" % enpl_cy,
        ek: "CY%s passenger enplanements (all-enplanements file)" % enpl_cy,
        ek0: "CY%d passenger enplanements (same file)" % (int(enpl_cy) - 1),
        ck: "CY%s all-cargo landed weight, lbs (all-cargo file; only qualifying cargo airports)" % cargo_cy,
        "nasr_eff_date": "NASR cycle effective date of the row (EFF_DATE)",
    }
    ef = {
        "faa_id": "Locid", "name": "Airport Name", "city": "City", "state": "ST", "faa_region": "RO (FAA region)",
        "service_level": "S/L (enplanement file) or Svc Lvl (cargo file)", "hub": "Hub (L/M/S/N, null if blank)",
        "enpl_rank": "Rank in the enplanement file", ek: "CY%s enplanements" % enpl_cy,
        ek0: "CY%d enplanements" % (int(enpl_cy) - 1), "enpl_change_frac": "% Change as a fraction (e.g. -0.0139)",
        "cargo_rank": "Rank in the all-cargo file (the file's 9999 placeholder for airports with no qualifying weight is stored as null)", ck: "%s landed weight (lbs.)" % cargo_cy,
        ck0: "%d landed weight (lbs.)" % (int(cargo_cy) - 1), "cargo_change_frac": "% Change as a fraction",
        "in_enplanement_file": "row appears in the all-enplanements file", "in_cargo_file": "row appears in the all-cargo file",
    }
    jet_with_ops = sum(1 for r in jet_rows if r["ops_total"] is not None)
    jet_with_hub = sum(1 for r in jet_rows if r["hub"])
    jet_in_enpl = sum(1 for r in jet_rows if r["faa_id"] in enpl)
    prov = {
        "dataset": DATASET, "title": TITLE, "publisher": PUBLISHER, "sources": srcs,
        "licence_short": "US federal government work (public domain, 17 U.S.C. 105); no named open licence",
        "licence": ("No licence or terms-of-use text on the NASR, TAF or passenger-boarding pages (checked %s); "
                    "US federal government work (17 U.S.C. 105), free public download with no key or registration; "
                    "FAA disclaimer and web policies at %s. No named open licence is claimed." % (a.retrieved, TERMS_URL)),
        "refresh": ("NASR: 28-day cycle (this build: cycle effective %s; FAA TXT subscriber files end after 2026, CSV is "
                    "used). TAF: annual (about Feb-Mar), actuals lag 1-2 fiscal years. Enplanements/all-cargo: annual by "
                    "calendar year, final data about late August-September of the following year." % eff),
        "filters": (
            "airports: NASR APT_BASE rows with COUNTRY_CODE US (50 states, DC and US territories; Canadian, Bahamian, "
            "Caribbean and Pacific freely-associated-state facilities that the NASR also lists are dropped), SITE_TYPE_CODE A (airports only; heliports, seaplane bases, gliderports, "
            "ultralight and balloon ports excluded), FACILITY_USE_CODE PU (open to public use), ARPT_STATUS O "
            "(operational), and a non-blank FUEL_TYPES or TAF %s operations > 0. TAF: scenario 0 (historical actual) "
            "rows for the latest actual fiscal year in the file (%s), joined on FAA id (LOCID trimmed). Hub, "
            "enplanements and cargo joined on FAA id from the CY%s files. enplanements: every airport row in the "
            "CY%s all-enplanements file (footer/total rows dropped: they lack a numeric rank, a 2-letter state or a "
            "letter in the locid) outer-joined with the CY%s all-cargo file. Web file: airports rows whose FUEL_TYPES "
            "lists a jet grade (A, A+, A++, A++10, A1, A1+, B, B+, J), ranked by ops_total descending, airports with no "
            "TAF row last (state, name). Missing values are null, never 0; published zeros are kept. NASR contact "
            "persons (APT_CON) and FSS phone numbers are not read or stored." % (yr, yr, enpl_cy, enpl_cy, cargo_cy)),
        "tables": {
            "airports": {"rows_source": len(base), "rows_kept": len(airports), "fields": af,
                         "counts": dict(counts, jet_fuel_airports=len(jet_rows), jet_with_taf_ops=jet_with_ops,
                                        jet_without_taf=len(jet_rows) - jet_with_ops, jet_with_hub=jet_with_hub,
                                        jet_in_enplanement_file=jet_in_enpl,
                                        taf_ops_locids_latest_year=len(ops), taf_based_locids_latest_year=len(based))},
            "enplanements": {"rows_source": enpl_raw + cargo_raw, "rows_kept": len(enpl_table), "fields": ef,
                             "counts": {"enplanement_sheet_rows": enpl_raw, "enplanement_airports": len(enpl_rows),
                                        "cargo_sheet_rows": cargo_raw, "cargo_airports": len(cargo_rows)}},
        },
        "web": {"path": "data/public/web/%s.json" % DATASET, "rows": len(web_rows), "cols": cols,
                "rule": "jet-fuel airports from the airports table, ranked by TAF %s ops_total desc, no-TAF rows last" % yr},
        "keys": ["faa_id (FAA location id / LOCID)", "icao_id", "site_no (FAA site number)", "name", "city", "state",
                 "lat", "lon"],
        "gaps": [
            "No FBO, fuel-provider or fueler names in any FAA file: SkyMark/Rampmaster's fueling_provider cannot be "
            "filled from FAA data (a per-airport commercial source would be needed; AirNav terms bar scraping, not tried).",
            "No fuel prices and no fuel volumes (gallons) in any FAA file; FUEL_TYPES only lists grades available for "
            "public use. Operations are not a fuel volume and no fuel proxy is derived here.",
            "Annual operations and based aircraft are no longer published in NASR (blank in all APT.txt records, absent "
            "from the CSV); TAF %s actuals are used instead. At airports without a tower (TAF ATCT_FLAG 0) these "
            "are FAA estimates, not counts (often carried from 5010 airport records); every row says so in ops_est. "
            "TAF is annual, so figures lag 1-2 years." % yr,
            "%d airports with TAF operations have ATCT_FLAG 0 in the TAF although the current NASR cycle lists a "
            "tower type starting ATCT; ops_est follows the TAF's own flag for them." % sum(
                1 for r in airports if r["ops_total"] is not None and r["taf_atct"] is False
                and (r["tower_type"] or "").startswith("ATCT")),
            "%d of %d jet-fuel airports have no TAF row, so their ops and based-aircraft fields are null." % (
                len(jet_rows) - jet_with_ops, len(jet_rows)),
            "ADIP (adip.faa.gov, 5010 forms with ops and based aircraft per airport) needs a login and has no bulk "
            "download, so it is not used.",
            "Hub class is null for airports not in the CY%s enplanement file (not a primary airport there); it is not "
            "the NPIAS hub designation used by the model page's classifyHub." % enpl_cy,
            "No UEI, CAGE, DOT number or repair-station certificate in these files: entity matching to fuelers/FBOs "
            "must use name or location.",
        ],
        "script": "data/public/fetch/%s.py" % DATASET,
    }
    os.makedirs(os.path.dirname(PROV_PATH), exist_ok=True)
    with open(PROV_PATH, "w", encoding="utf-8") as f:
        json.dump(prov, f, ensure_ascii=False, indent=2)
        f.write("\n")
    log("wrote " + PROV_PATH)

    # 8. clean raw (keep sample/)
    if not a.keep_raw:
        for n in os.listdir(a.raw_dir):
            if n == "sample":
                continue
            p = os.path.join(a.raw_dir, n)
            if os.path.isdir(p) and not os.path.islink(p):
                shutil.rmtree(p)
            else:
                os.remove(p)
        log("raw files deleted (sample/ kept)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
