#!/usr/bin/env python3
"""eia_jet_fuel: kerosene-type jet fuel volumes by US state (EIA). Market context only: no companies.

Sources (both keyless, U.S. Energy Information Administration bulk downloads, listed in
https://www.eia.gov/opendata/bulk/manifest.txt)
    PET.zip   https://www.eia.gov/opendata/bulk/PET.zip   one PET.txt of JSON lines (about 195k lines, 370 MB
              unzipped). Kept: the series named "<area> Kerosene-Type Jet Fuel All Sales/Deliveries by Prime
              Supplier, Monthly|Annual" (form EIA-782C), units Thousand Gallons per Day. EIA stopped this
              series after the March 2022 data (table page: "Release Date: 5/19/2022, Next Release Date: TBD").
              The dnav .xls form of the same table is old BIFF, which the standard library cannot read, so the
              bulk JSON is used instead.
    SEDS.zip  https://www.eia.gov/opendata/bulk/SEDS.zip  one SEDS.txt of JSON lines. Kept: jet fuel (MSN codes
              starting JF) consumption, expenditure and price series by state, annual (see SEDS_KEEP).
    Licence: EIA content is in the public domain (https://www.eia.gov/about/copyrights_reuse.php).

Outputs
    stage  <cache>/stage/eia_jet_fuel/prime_supplier_jet.jsonl.gz  one row per area x frequency x period
    stage  <cache>/stage/eia_jet_fuel/seds_jet.jsonl.gz            one row per state x MSN x year
    web    data/public/web/eia_jet_fuel.json   latest SEDS year: jet fuel consumption by state, largest first
    prov   data/public/provenance/eia_jet_fuel.json
    Raw zips are streamed to <cache>/raw/eia_jet_fuel/, hashed, read member-by-member line by line and deleted.

Usage
    python3 data/public/fetch/eia_jet_fuel.py [--raw-dir DIR] [--stage-dir DIR] [--retrieved YYYY-MM-DD] [--keep-raw]
"""
import argparse
import calendar
import datetime as dt
import gzip
import hashlib
import json
import os
import sys
import time
import urllib.request
import zipfile

DATASET = "eia_jet_fuel"
TITLE = "EIA jet fuel by state: prime supplier sales (EIA-782C) and SEDS consumption"
UA = "ATL-public-data/1.0"
HOME = os.path.expanduser("~")
REPO = os.path.abspath(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", ".."))
DEFAULT_RAW = os.path.join(HOME, "ATL", "public-data-cache", "raw", DATASET)
DEFAULT_STAGE = os.path.join(HOME, "ATL", "public-data-cache", "stage", DATASET)
WEB_PATH = os.path.join(REPO, "data", "public", "web", DATASET + ".json")
PROV_PATH = os.path.join(REPO, "data", "public", "provenance", DATASET + ".json")

PET_URL = "https://www.eia.gov/opendata/bulk/PET.zip"
SEDS_URL = "https://www.eia.gov/opendata/bulk/SEDS.zip"
MANIFEST_URL = "https://www.eia.gov/opendata/bulk/manifest.txt"
PRIME_TABLE_URL = "https://www.eia.gov/dnav/pet/pet_cons_prim_dcu_nus_m.htm"
SEDS_PAGE_URL = "https://www.eia.gov/state/seds/"
LICENCE_URL = "https://www.eia.gov/about/copyrights_reuse.php"

PRIME_PHRASE = "Kerosene-Type Jet Fuel All Sales/Deliveries by Prime Supplier"

# SEDS mnemonic series codes kept (MSN = 2-letter fuel JF + 2-letter sector + 1-letter unit type).
SEDS_KEEP = {
    "JFTCP": ("consumption", "all sectors", "Jet fuel total consumption"),
    "JFACP": ("consumption", "transportation", "Jet fuel consumed by the transportation sector"),
    "JFTCB": ("consumption_btu", "all sectors", "Jet fuel total consumption"),
    "JFACB": ("consumption_btu", "transportation", "Jet fuel consumed by the transportation sector"),
    "JFTCV": ("expenditure", "all sectors", "Jet fuel total expenditures"),
    "JFACV": ("expenditure", "transportation", "Jet fuel expenditures in the transportation sector"),
    "JFTCD": ("price", "all sectors", "Jet fuel average price, all sectors"),
    "JFACD": ("price", "transportation", "Jet fuel price in the transportation sector"),
}
WEB_HISTORY_YEARS = 10


def log(msg):
    print("[%s] %s" % (DATASET, msg), file=sys.stderr, flush=True)


def http_get(url, timeout=300):
    return urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": UA}), timeout=timeout)


def download(url, dest, tries=3):
    """Stream url to dest; return (bytes, sha256, last_modified_iso_date)."""
    for attempt in range(1, tries + 1):
        try:
            h = hashlib.sha256()
            n = 0
            with http_get(url) as r, open(dest, "wb") as f:
                while True:
                    chunk = r.read(1 << 20)
                    if not chunk:
                        break
                    h.update(chunk)
                    f.write(chunk)
                    n += len(chunk)
                expected = r.headers.get("Content-Length")
                lm = r.headers.get("Last-Modified")
            if expected and int(expected) != n:
                raise IOError("short read %d of %s bytes" % (n, expected))
            lm_iso = None
            if lm:
                try:
                    lm_iso = dt.datetime.strptime(lm, "%a, %d %b %Y %H:%M:%S %Z").date().isoformat()
                except ValueError:
                    lm_iso = None
            return n, h.hexdigest(), lm_iso
        except Exception as e:  # noqa: BLE001 - retry any network error
            log("download attempt %d failed for %s: %s" % (attempt, url, e))
            if os.path.exists(dest):
                os.remove(dest)
            if attempt == tries:
                raise
            time.sleep(10 * attempt)


def manifest_dates():
    """Return {dataset: last_updated ISO date} from the EIA bulk manifest."""
    try:
        d = json.loads(http_get(MANIFEST_URL, timeout=60).read().decode("utf-8"))
        return {k: (v.get("last_updated") or "")[:10] or None for k, v in d.get("dataset", {}).items()}
    except Exception as e:  # noqa: BLE001
        log("manifest read failed: %s" % e)
        return {}


def month_end(y, m):
    return "%04d-%02d-%02d" % (y, m, calendar.monthrange(y, m)[1])


def num(v):
    if isinstance(v, bool) or not isinstance(v, (int, float)):
        return None
    return int(v) if float(v).is_integer() else v


def iter_zip_lines(path):
    with zipfile.ZipFile(path) as z:
        names = [n for n in z.namelist() if n.lower().endswith(".txt")]
        if len(names) != 1:
            raise SystemExit("expected one .txt member in %s, found %s" % (path, names))
        with z.open(names[0]) as f:
            for line in f:
                yield line


def parse_prime(path):
    """Kerosene-type jet fuel prime supplier series from PET.txt."""
    rows, series = [], []
    lines = 0
    for line in iter_zip_lines(path):
        lines += 1
        if b"Kerosene-Type Jet Fuel" not in line or b"Prime Supplier" not in line:
            continue
        d = json.loads(line)
        sid, name = d.get("series_id"), d.get("name") or ""
        if not sid or PRIME_PHRASE not in name:
            continue  # category lines and other products
        freq = d.get("f")
        geo = d.get("geography") or ""
        area = name.split(" " + PRIME_PHRASE)[0].strip()
        if geo == "USA":
            area_type, state = "us", None
        elif "+" in geo:
            area_type, state = "padd", None
        elif geo.startswith("USA-") and len(geo) == 6:
            area_type, state = "state", geo[4:]
        else:
            area_type, state = "other", None
        last_upd = (d.get("last_updated") or "")[:10] or None
        series.append({"series_id": sid, "freq": freq, "area": area, "area_type": area_type, "state": state,
                       "units": d.get("units"), "start": d.get("start"), "end": d.get("end"),
                       "last_updated": last_upd, "points": len(d.get("data") or [])})
        for period, val in d.get("data") or []:
            period = str(period)
            if freq == "M" and len(period) == 6:
                y, m = int(period[:4]), int(period[4:])
                per, as_of = "%04d-%02d" % (y, m), month_end(y, m)
            elif freq == "A" and len(period) == 4:
                y, m = int(period), None
                per, as_of = period, "%s-12-31" % period
            else:
                raise SystemExit("unexpected period %r in %s" % (period, sid))
            v = num(val)
            rows.append({
                "series_id": sid, "product": "kerosene-type jet fuel", "area": area, "area_type": area_type,
                "state": state, "frequency": "monthly" if freq == "M" else "annual", "period": per,
                "year": y, "month": m, "as_of": as_of, "value": v,
                "value_status": "reported" if v is not None else "not_published",
                "units": d.get("units"), "series_last_updated": last_upd,
            })
    rows.sort(key=lambda r: (r["area_type"] != "us", r["area_type"], r["area"], r["frequency"], r["period"]))
    return rows, series, lines


def parse_seds(path):
    rows, series = [], []
    lines = 0
    jf_series = 0
    for line in iter_zip_lines(path):
        lines += 1
        if b'"SEDS.JF' not in line[:60]:
            continue
        d = json.loads(line)
        sid = d.get("series_id")
        if not sid:
            continue
        jf_series += 1
        parts = sid.split(".")
        msn, geo = parts[1], parts[2]
        if msn not in SEDS_KEEP:
            continue
        measure, sector, _ = SEDS_KEEP[msn]
        name = d.get("name") or ""
        state_name = name.rsplit(", ", 1)[1] if ", " in name else None
        last_upd = (d.get("last_updated") or "")[:10] or None
        series.append({"series_id": sid, "msn": msn, "state": geo, "units": d.get("units"),
                       "start": d.get("start"), "end": d.get("end"), "last_updated": last_upd,
                       "points": len(d.get("data") or [])})
        for period, val in d.get("data") or []:
            y = int(str(period))
            v = num(val)
            rows.append({
                "series_id": sid, "msn": msn, "measure": measure, "sector": sector,
                "area_type": "us" if geo == "US" else "state", "state": None if geo == "US" else geo,
                "state_name": "United States" if geo == "US" else state_name, "year": y,
                "as_of": "%d-12-31" % y, "value": v, "units": d.get("units"), "series_name": name,
                "series_last_updated": last_upd,
            })
    rows.sort(key=lambda r: (r["msn"], r["area_type"] != "us", r["state"] or "", r["year"]))
    return rows, series, lines, jf_series


def write_jsonl_gz(path, rows):
    tmp = path + ".tmp"
    with gzip.open(tmp, "wt", encoding="utf-8") as f:
        for r in rows:
            f.write(json.dumps(r, separators=(",", ":"), ensure_ascii=False) + "\n")
    os.replace(tmp, path)


def pct(a, b):
    if a is None or b in (None, 0):
        return None
    return round(100.0 * (a - b) / b, 1)


def build_web(seds_rows, prime_rows, retrieved, seds_as_of, seds_as_of_note):
    by = {}
    for r in seds_rows:
        by[(r["msn"], r["state"] or "US", r["year"])] = r
    years = sorted({r["year"] for r in seds_rows if r["msn"] == "JFTCP" and r["value"] is not None})
    latest = years[-1]
    us_total = (by.get(("JFTCP", "US", latest)) or {}).get("value")
    states = sorted({r["state"] for r in seds_rows if r["state"]})
    # Prime supplier: last full calendar year (annual series) per state, for context only.
    prime_last = {}
    for r in prime_rows:
        if r["frequency"] == "annual" and r["area_type"] == "state" and r["value"] is not None:
            if r["state"] not in prime_last or r["year"] > prime_last[r["state"]][0]:
                prime_last[r["state"]] = (r["year"], r["value"])
    out = []
    for st in states:
        def val(msn, y=latest):
            return (by.get((msn, st, y)) or {}).get("value")
        tot = val("JFTCP")
        name = (by.get(("JFTCP", st, latest)) or {}).get("state_name")
        hist = [val("JFTCP", y) for y in range(latest - WEB_HISTORY_YEARS + 1, latest + 1)]
        out.append([
            None, st, name, latest, tot,
            round(tot * 42 / 1000.0, 1) if tot is not None else None,
            round(100.0 * tot / us_total, 2) if (tot is not None and us_total) else None,
            pct(tot, val("JFTCP", latest - 1)),
            pct(tot, val("JFTCP", 2019)),
            val("JFACP"), val("JFTCV"), val("JFTCD"),
            hist,
        ])
    out.sort(key=lambda r: (-(r[4] or -1), r[1]))
    for i, r in enumerate(out, 1):
        r[0] = i
    cols = ["rank", "state", "state_name", "year", "jet_fuel_thousand_bbl", "jet_fuel_million_gal_calc",
            "share_of_us_pct_calc", "yoy_pct_calc", "vs_2019_pct_calc", "transport_sector_thousand_bbl",
            "expenditure_million_usd", "avg_price_usd_per_mmbtu", "history_thousand_bbl"]
    first_hist = latest - WEB_HISTORY_YEARS + 1
    note = (
        "Source: EIA State Energy Data System (SEDS), jet fuel series JFTCP (total consumption, thousand barrels), "
        "JFACP (transportation sector, thousand barrels), JFTCV (total expenditures, million dollars) and JFTCD "
        "(average price, dollars per million Btu). Rows: the 50 states and DC for %d, the latest SEDS year, "
        "ranked by total jet fuel consumption (JFTCP), largest first. The U.S. total for %d is %s thousand barrels. "
        "*_calc fields are derived here, not EIA-reported: jet_fuel_million_gal_calc = thousand barrels x 42 / 1000; "
        "share_of_us_pct_calc = state JFTCP / U.S. JFTCP; yoy_pct_calc vs %d; vs_2019_pct_calc vs 2019. "
        "history_thousand_bbl = JFTCP for %d..%d, oldest first. State figures are EIA estimates (method: SEDS "
        "technical notes, https://www.eia.gov/state/seds/sep_use/notes/use_petrol.pdf); states with large hub "
        "airports rank high. Values are as published, including zeros (DC is 0 for %d). "
        "source_as_of: %s "
        "The EIA prime supplier series (kerosene-type jet fuel sales by state, thousand gallons per day, EIA-782C) "
        "stopped after March 2022 and is not shown here; it is kept in the stage table prime_supplier_jet."
        % (latest, latest, us_total, latest - 1, first_hist, latest, latest, seds_as_of_note)
    )
    return {
        "dataset": DATASET, "title": "Jet fuel consumption by state (EIA SEDS, %d)" % latest,
        "source_url": SEDS_PAGE_URL, "retrieved": retrieved, "source_as_of": seds_as_of, "note": note,
        "cols": cols, "rows": out,
    }, latest, us_total


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--raw-dir", default=DEFAULT_RAW)
    ap.add_argument("--stage-dir", default=DEFAULT_STAGE)
    ap.add_argument("--retrieved", default=dt.date.today().isoformat())
    ap.add_argument("--keep-raw", action="store_true")
    a = ap.parse_args()
    os.makedirs(a.raw_dir, exist_ok=True)
    os.makedirs(a.stage_dir, exist_ok=True)

    mdates = manifest_dates()
    sources = []
    raw = {}
    for ds, url in (("PET", PET_URL), ("SEDS", SEDS_URL)):
        dest = os.path.join(a.raw_dir, ds + ".zip")
        log("downloading %s" % url)
        n, sha, lm = download(url, dest)
        raw[ds] = dest
        sources.append({"url": url, "file": ds + ".zip", "retrieved": a.retrieved, "bytes": n, "sha256": sha,
                        "file_last_modified": lm, "manifest_last_updated": mdates.get(ds)})
        log("%s: %d bytes sha256 %s" % (ds, n, sha))

    log("parsing PET.txt (prime supplier jet fuel)")
    prime_rows, prime_series, pet_lines = parse_prime(raw["PET"])
    log("parsing SEDS.txt (JF series)")
    seds_rows, seds_series, seds_lines, seds_jf_series = parse_seds(raw["SEDS"])
    if len(prime_series) < 100 or len(seds_series) < 400:
        raise SystemExit("too few series found: prime %d, seds %d" % (len(prime_series), len(seds_series)))

    write_jsonl_gz(os.path.join(a.stage_dir, "prime_supplier_jet.jsonl.gz"), prime_rows)
    write_jsonl_gz(os.path.join(a.stage_dir, "seds_jet.jsonl.gz"), seds_rows)
    log("stage written: prime_supplier_jet %d rows, seds_jet %d rows" % (len(prime_rows), len(seds_rows)))

    # Source dates as the publisher states them (series last_updated); oldest wins per the contract.
    prime_upd = sorted({s["last_updated"] for s in prime_series if s["last_updated"]})
    prime_end_m = max(s["end"] for s in prime_series if s["freq"] == "M")
    seds_upd = sorted({s["last_updated"] for s in seds_series if s["last_updated"]})
    web_msn = {"JFTCP", "JFACP", "JFTCV", "JFTCD"}
    web_upd = sorted({s["last_updated"] for s in seds_series if s["msn"] in web_msn and s["last_updated"]})
    sources[0]["source_as_of"] = prime_upd[0]
    sources[0]["source_as_of_note"] = (
        "Oldest series last_updated used (annual series: %s; monthly series: %s). EIA table page: Release Date "
        "5/19/2022, Next Release Date TBD. Monthly data end %s-%s. The PET.zip file was rebuilt %s (manifest) "
        "for other series."
        % (", ".join(sorted({s["last_updated"] for s in prime_series if s["freq"] == "A"})),
           ", ".join(sorted({s["last_updated"] for s in prime_series if s["freq"] == "M"})),
           prime_end_m[:4], prime_end_m[4:], sources[0].get("manifest_last_updated"))
    )
    sources[1]["source_as_of"] = seds_upd[0]
    sources[1]["source_as_of_note"] = (
        "Kept SEDS series carry last_updated %s (oldest used, per contract); SEDS.zip manifest last_updated %s. "
        "Data run through %s." % (", ".join(seds_upd), sources[1].get("manifest_last_updated"),
                                  max(s["end"] for s in seds_series))
    )

    seds_note = ("oldest last_updated among the SEDS series shown (%s); other dates: %s; SEDS.zip file %s."
                 % (web_upd[0], ", ".join(web_upd[1:]) or "none", sources[1].get("manifest_last_updated")))
    web, latest, us_total = build_web(seds_rows, prime_rows, a.retrieved, web_upd[0], seds_note)
    with open(WEB_PATH, "w") as f:
        json.dump(web, f, separators=(",", ":"), ensure_ascii=False)
    log("web written: %d rows (%d bytes)" % (len(web["rows"]), os.path.getsize(WEB_PATH)))

    prime_points = sum(s["points"] for s in prime_series)
    seds_points = sum(s["points"] for s in seds_series)
    n_withheld = sum(1 for r in prime_rows if r["value"] is None)
    prov = {
        "dataset": DATASET,
        "title": TITLE,
        "publisher": "U.S. Energy Information Administration",
        "sources": sources,
        "licence": ("EIA: 'U.S. government publications are in the public domain and are not subject to copyright "
                    "protection'; EIA asks for attribution (source: U.S. Energy Information Administration). "
                    + LICENCE_URL),
        "refresh": ("Prime supplier (EIA-782C): stopped; last release 2022-05-19 with data through March 2022, next "
                    "release TBD. SEDS: annual (series last_updated dates are in sources); PET.zip and SEDS.zip are "
                    "rebuilt by EIA when series in them change (manifest last_updated); re-run this script after "
                    "each SEDS release."),
        "filters": (
            "Market context only; no company or facility rows, so the sector NAICS and entity-key filters do not "
            "apply. PET.zip: every line of PET.txt is read; kept are the series whose name contains '%s' "
            "(kerosene-type jet fuel, all sales/deliveries by prime supplier), monthly and annual, for every area "
            "EIA publishes (states, DC, PADD regions, U.S.); all periods kept (1983-2022). Jet fuel naphtha and "
            "all other products are dropped. Values EIA does not publish (withheld 'W', not available, or no "
            "data) come as null in the bulk file and are kept as value null, value_status 'not_published'. "
            "SEDS.zip: every line of SEDS.txt is read; kept are the jet fuel series with MSN %s for the 50 states, "
            "DC and the U.S., all years. Dropped JF series: CO2 emissions (JFACE, JFTCE, JFEIE) and total end-use "
            "series (JFTXB, JFTXP, JFTXV, JFTXD)." % (PRIME_PHRASE, ", ".join(sorted(SEDS_KEEP)))
        ),
        "tables": {
            "prime_supplier_jet": {
                "rows_source": prime_points,
                "rows_kept": len(prime_rows),
                "rows_source_note": ("data points in the %d kerosene-type jet fuel prime supplier series found "
                                     "among %d PET.txt lines; %d of them are null (not published)"
                                     % (len(prime_series), pet_lines, n_withheld)),
                "fields": {
                    "series_id": "EIA series id, e.g. PET.C500050061.M (source series_id)",
                    "product": "always 'kerosene-type jet fuel'",
                    "area": "area as EIA names it in the series name: a state, 'District of Columbia', a PADD region such as 'Lower Atlantic (PADD 1C)', or 'U.S.'",
                    "area_type": "'state' (50 states and DC), 'padd' (PADD region aggregate) or 'us' (national total)",
                    "state": "2-letter state code for area_type state, else null (source geography USA-XX)",
                    "frequency": "'monthly' or 'annual' (source f = M or A)",
                    "period": "YYYY-MM for monthly, YYYY for annual",
                    "year": "calendar year (int)",
                    "month": "month 1-12 for monthly rows, null for annual",
                    "as_of": "ISO date: last day of the period (month end, or Dec 31 for annual)",
                    "value": "prime supplier sales volume in thousand gallons per day (daily average over the period); null when EIA does not publish it",
                    "value_status": "'reported' when value is a number; 'not_published' when the bulk file gives null (EIA table legend: W = withheld to avoid disclosure of individual company data, NA = not available, - = no data reported)",
                    "units": "'Thousand Gallons per Day' (source units)",
                    "series_last_updated": "ISO date EIA last updated the series (source last_updated)",
                },
            },
            "seds_jet": {
                "rows_source": seds_points,
                "rows_kept": len(seds_rows),
                "rows_source_note": ("data points in the %d kept JF series (%d JF series and %d lines in SEDS.txt)"
                                     % (len(seds_series), seds_jf_series, seds_lines)),
                "fields": {
                    "series_id": "EIA series id SEDS.<MSN>.<ST>.A, e.g. SEDS.JFTCP.TX.A",
                    "msn": "SEDS mnemonic series name: " + "; ".join(
                        "%s = %s (%s, %s)" % (k, v[2], v[0], v[1]) for k, v in sorted(SEDS_KEEP.items())),
                    "measure": "'consumption' (thousand barrels per year, MSN ending P), 'consumption_btu' (billion Btu, ending B), 'expenditure' (million dollars, ending V), 'price' (dollars per million Btu, ending D)",
                    "sector": "'all sectors' (TC series) or 'transportation' (AC series)",
                    "area_type": "'state' (50 states and DC) or 'us' (national total)",
                    "state": "2-letter state code; null for the U.S. row",
                    "state_name": "state name from the series name; 'United States' for the U.S. row",
                    "year": "data year (int)",
                    "as_of": "ISO date: Dec 31 of the data year",
                    "value": "annual value in the units below (source data)",
                    "units": "source units: Thousand barrels, Billion Btu, Million dollars, or Dollars per million Btu",
                    "series_name": "series name as published",
                    "series_last_updated": "ISO date EIA last updated the series (source last_updated)",
                },
            },
        },
        "web": {
            "file": "data/public/web/%s.json" % DATASET,
            "rule": ("SEDS %d (latest year with JFTCP data), the 50 states and DC ranked by JFTCP total jet fuel "
                     "consumption, largest first; U.S. total %s thousand barrels. *_calc fields derived "
                     "(million gallons = thousand barrels x 42 / 1000; shares and percent changes)." % (latest, us_total)),
        },
        "keys": ["state (2-letter USPS code; joins any table with a state field)",
                 "area / area_type for PADD regions (prime supplier only)"],
        "gaps": [
            "Prime supplier sales (EIA-782C) end with March 2022 data; EIA lists the next release as TBD, so no "
            "state-month jet fuel sales exist after that from this source.",
            "The dnav table download (PET_CONS_PRIM_DCU_*.xls) is old BIFF .xls, which the standard library cannot "
            "read; the identical series are taken from the keyless PET.zip bulk file instead.",
            "Some prime supplier state-months are not published (withheld for company confidentiality or not "
            "available): %d of %d data points are null (District of Columbia: %d of %d)."
            % (n_withheld, len(prime_rows), sum(1 for r in prime_rows if r["state"] == "DC" and r["value"] is None),
               sum(1 for r in prime_rows if r["state"] == "DC")),
            "Neither source is airport-level or company-level; both are state aggregates. SEDS lags about two "
            "years (latest year %d)." % latest,
            "SEDS gives jet fuel consumption only for the 50 states, DC and the U.S.; no territories.",
            "The EIA API v2 (api.eia.gov) needs a registered key and was not used.",
        ],
        "person_rule": "Not applicable: the source has no company, person or facility rows (state aggregates only).",
        "person_rows_dropped": 0,
        "entity_match": "Not applicable: no company rows; tables join on state only.",
        "script": "data/public/fetch/%s.py" % DATASET,
    }
    with open(PROV_PATH, "w") as f:
        json.dump(prov, f, indent=1, ensure_ascii=False)
        f.write("\n")
    log("provenance written")

    if not a.keep_raw:
        for p in raw.values():
            os.remove(p)
        log("raw files deleted")


if __name__ == "__main__":
    main()
