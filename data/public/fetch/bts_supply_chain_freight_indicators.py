#!/usr/bin/env python3
"""bts_supply_chain_freight_indicators: BTS Supply Chain and Freight Indicators (port queues, rail, trucking, ocean
and barge rates, air and trade context), last three years. Market context only: no company rows.

Source (keyless, U.S. Bureau of Transportation Statistics, Socrata dataset y5ut-ibwt)
    https://data.bts.gov/resource/y5ut-ibwt.csv   one long table: id, date, year, indicator, measure1, measure2,
        measure1_description, measure2_description, value1, units, note, source. About 45 indicators compiled by
        BTS from MARAD, STB (EP 724 rail service data), FHWA, DOL/BLS, USDA and others; daily, weekly or monthly
        depending on the indicator. Paged with $limit/$offset/$order=:id and filtered server-side to the last
        three years ($where date >= cutoff). The legacy /api/views/y5ut-ibwt/rows.csv export carries a Sunset
        header (2026-12-22), so the /resource/ endpoint is used. Metadata (rowsUpdatedAt, licence) from
        https://data.bts.gov/api/views/y5ut-ibwt.json.

Outputs
    stage  <cache>/stage/bts_supply_chain_freight_indicators/indicators.jsonl.gz   series x date x value
    web    data/public/web/bts_supply_chain_freight_indicators.json   latest value per series, with change vs a year earlier
    prov   data/public/provenance/bts_supply_chain_freight_indicators.json

Usage
    python3 data/public/fetch/bts_supply_chain_freight_indicators.py [--raw-dir DIR] [--stage-dir DIR] [--retrieved YYYY-MM-DD] [--years N] [--keep-raw]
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
import statistics
import sys
import time
import urllib.parse
import urllib.request

DATASET = "bts_supply_chain_freight_indicators"
TITLE = "BTS Supply Chain and Freight Indicators: port queues, rail service, trucking rates, ocean and barge rates"
UA = "ATL-public-data/1.0"
HOME = os.path.expanduser("~")
REPO = os.path.abspath(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", ".."))
DEFAULT_RAW = os.path.join(HOME, "ATL", "public-data-cache", "raw", DATASET)
DEFAULT_STAGE = os.path.join(HOME, "ATL", "public-data-cache", "stage", DATASET)
WEB_PATH = os.path.join(REPO, "data", "public", "web", DATASET + ".json")
PROV_PATH = os.path.join(REPO, "data", "public", "provenance", DATASET + ".json")

DSID = "y5ut-ibwt"
RESOURCE = "https://data.bts.gov/resource/%s.csv" % DSID
META = "https://data.bts.gov/api/views/%s.json" % DSID
LANDING = "https://data.bts.gov/d/%s" % DSID
PAGE = 50000

# Indicators kept (whitespace-normalised name as published -> (series slug, group)). Left out on purpose:
# JOLTS labour turnover, personal consumption of durable goods, vehicle miles travelled (mostly passenger travel),
# and 'Average Dwell Time at Major Terminals by Railroad' (published without dates).
KEEP = {
    "Number of Containerships Awaiting Berths at all U.S. Ports": ("ships_awaiting_berth", "ports"),
    "Number of Containerships Anchored off U.S. Ports": ("ships_anchored", "ports"),
    "Capacity of Containerships Calling at U.S. Ports (in TEUs)": ("ship_capacity_calling_teu", "ports"),
    "Loaded Import Containers at Select U.S. Ports in TEUs": ("loaded_import_teu", "ports"),
    "Loaded Export Containers at Select U.S. Ports in TEUs": ("loaded_export_teu", "ports"),
    "Empty Export Containers at Select U.S. Ports in TEUs": ("empty_export_teu", "ports"),
    "Empty Export Containers (in TEUs), Aggregated Select U.S. Ports": ("empty_export_teu_total", "ports"),
    "Containerized Imports at U.S. Ports in TEUs": ("containerized_imports_teu", "ports"),
    "Containerized Exports at U.S. Ports in TEUs": ("containerized_exports_teu", "ports"),
    "Average Truck Speed in MPH Around Port of Los Angeles-Long Beach": ("truck_speed_lalb_mph", "port_trucking"),
    "Average Truck Speed in MPH Around Port of Los Angeles-Long Beach by Time of Day": ("truck_speed_lalb_tod_mph", "port_trucking"),
    "Average Truck Speed in MPH Around Port of New York-New Jersey": ("truck_speed_nynj_mph", "port_trucking"),
    "PTI Around Port of Los Angeles-Long Beach": ("pti_lalb", "port_trucking"),
    "PTI Around Port of New York-New Jersey": ("pti_nynj", "port_trucking"),
    "Planning Time Index at Port of Los Angeles-Long Beach by Time of Day": ("pti_lalb_tod", "port_trucking"),
    "Average Truck Speed in MPH at 10 Bottleneck Locations": ("truck_speed_bottlenecks_mph", "trucking"),
    "Average Planning Time Index at 10 Bottleneck Locations": ("pti_bottlenecks", "trucking"),
    "Truck Spot Rates in $ per Mile by Truck Type": ("truck_spot_rate_usd_mile", "trucking"),
    "Producer Price Index for Trucking (Dec. 2003=100): General Freight, Specialized Freight": ("ppi_trucking", "trucking"),
    "Producer Price Index: Diesel Fuel, Seasonally Adjusted": ("ppi_diesel", "fuel"),
    "U.S. Diesel Sales Prices (in Dollars per Gallon)": ("diesel_retail_usd_gal", "fuel"),
    "Number of Non-Farm Truck Transportation Employees in Thousands (Seasonally Adjusted)": ("truck_transport_employees_k", "trucking"),
    "New Active Carriers Added to MCMIS: Total New Active Carriers Added, New For-hire Carriers Added, New Private Carriers Added": ("new_motor_carriers", "trucking"),
    "U.S. Class I Rail Intermodal Units": ("rail_intermodal_units", "rail"),
    "U.S. Class I Total Rail Non-Intermodal Carloads": ("rail_carloads", "rail"),
    "U.S. Class I Containers on Rail Flat Cars": ("rail_containers_on_flatcars", "rail"),
    "U.S. Class I Trailers on a Rail Flat Car": ("rail_trailers_on_flatcars", "rail"),
    "Average Train Speed in MPH by Railroad": ("rail_train_speed_mph", "rail"),
    "Average Terminal Dwell Time in Hours by Railroad": ("rail_terminal_dwell_h", "rail"),
    "Average Dwell Time at Class I Railroad Terminals": ("rail_terminal_dwell_by_yard_h", "rail"),
    "Rail Cars Online": ("rail_cars_online", "rail"),
    "Number of Rail Transportation Employees in Thousands (Seasonally Adjusted)": ("rail_employees_k", "rail"),
    "Freight Rates in $ per 40ft Container from Shanghai to LA": ("ocean_rate_shanghai_la_usd_feu", "ocean_rates"),
    "Freight Rates in $ per 40ft Container To Central China (Shanghai) from U.S. Midwest, U.S. West Coast": ("ocean_rate_us_to_shanghai_usd_feu", "ocean_rates"),
    "Downbound Grain Barge Rates": ("grain_barge_rate_usd_ton", "barge"),
    "Number of Warehousing and Storage Employees in Thousands (Seasonally Adjusted)": ("warehouse_employees_k", "warehousing"),
    "Total Business: Inventory to Sales Ratio": ("inventory_to_sales", "demand"),
    "U.S. Goods Imports in Millions of $ (Nominal)": ("goods_imports_musd", "demand"),
    "U.S. Goods Imports Indexed (Feb. 2020 = 100)": ("goods_imports_index", "demand"),
    "Freight Transportation Services Index": ("freight_tsi", "demand"),
}


# Display units for the web file where the published unit field holds a sentence (stage keeps it as published).
UNIT_SHORT = {
    "U.S. Diesel Sales Prices (in Dollars per Gallon)": "Dollars per gallon (retail average, week ending Monday)",
}


def log(msg):
    print("[%s] %s" % (DATASET, msg), file=sys.stderr, flush=True)


def norm(s):
    return re.sub(r"\s+", " ", (s or "").replace("\xa0", " ")).strip()


def slug(s):
    return re.sub(r"[^a-z0-9]+", "_", norm(s).lower()).strip("_")


def http_get(url, timeout=180):
    return urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": UA}), timeout=timeout)


def get_json(url, tries=3):
    for attempt in range(1, tries + 1):
        try:
            with http_get(url, 60) as r:
                return json.loads(r.read().decode("utf-8"))
        except Exception as e:  # noqa: BLE001
            log("GET %s attempt %d failed: %s" % (url, attempt, e))
            if attempt == tries:
                raise
            time.sleep(5 * attempt)


def write_jsonl_gz(path, rows):
    tmp = path + ".tmp"
    with gzip.open(tmp, "wt", encoding="utf-8") as f:
        for r in rows:
            f.write(json.dumps(r, separators=(",", ":"), ensure_ascii=False) + "\n")
    os.replace(tmp, path)


def fetch_rows(raw_dir, where):
    dest = os.path.join(raw_dir, "%s.csv" % DSID)
    h = hashlib.sha256()
    nbytes, rows, offset, last_mod = 0, [], 0, None
    with open(dest, "wb") as f:
        while True:
            url = RESOURCE + "?" + urllib.parse.urlencode({"$where": where, "$order": ":id", "$limit": PAGE,
                                                           "$offset": offset})
            for attempt in range(1, 4):
                try:
                    with http_get(url) as r:
                        body = r.read()
                        last_mod = r.headers.get("Last-Modified") or last_mod
                    break
                except Exception as e:  # noqa: BLE001
                    log("page offset %d attempt %d failed: %s" % (offset, attempt, e))
                    if attempt == 3:
                        raise
                    time.sleep(5 * attempt)
            h.update(body)
            nbytes += len(body)
            f.write(body)
            page = list(csv.DictReader(io.StringIO(body.decode("utf-8"))))
            rows.extend(page)
            log("page offset %d: %d rows" % (offset, len(page)))
            if len(page) < PAGE:
                break
            offset += PAGE
            time.sleep(0.6)
    return rows, dest, nbytes, h.hexdigest(), last_mod


def num(v):
    try:
        x = float(v)
    except (TypeError, ValueError):
        return None
    return int(x) if x.is_integer() and abs(x) < 1e15 else round(x, 6)


def frequency(dates):
    if len(dates) < 3:
        return "irregular"
    gaps = [(b - a).days for a, b in zip(dates, dates[1:])]
    m = statistics.median(gaps)
    if m <= 2:
        return "daily"
    if 5 <= m <= 9:
        return "weekly"
    if 26 <= m <= 35:
        return "monthly"
    return "irregular"


def year_ago(obs, latest, freq):
    """obs: sorted [(date, value)]; return the observation nearest one year before latest, or None."""
    if freq == "monthly":
        tgt = latest.replace(year=latest.year - 1)
        tol = 3
    else:
        tgt = latest - dt.timedelta(days=364 if freq == "weekly" else 365)
        tol = 4 if freq == "weekly" else 7
    best = None
    for d, v in obs:
        gap = abs((d - tgt).days)
        if gap <= tol and (best is None or gap < best[0]):
            best = (gap, d, v)
    return (best[1], best[2]) if best else None


def main():
    t_start = time.time()
    ap = argparse.ArgumentParser()
    ap.add_argument("--raw-dir", default=DEFAULT_RAW)
    ap.add_argument("--stage-dir", default=DEFAULT_STAGE)
    ap.add_argument("--retrieved", default=dt.date.today().isoformat())
    ap.add_argument("--years", type=int, default=3)
    ap.add_argument("--keep-raw", action="store_true")
    a = ap.parse_args()
    os.makedirs(a.raw_dir, exist_ok=True)
    os.makedirs(a.stage_dir, exist_ok=True)

    meta = get_json(META)
    rows_updated = dt.datetime.utcfromtimestamp(meta["rowsUpdatedAt"]).strftime("%Y-%m-%dT%H:%M:%SZ") if meta.get("rowsUpdatedAt") else None
    licence_name = (meta.get("license") or {}).get("name")
    total = int(get_json(RESOURCE.replace(".csv", ".json") + "?" + urllib.parse.urlencode({"$select": "count(*)"}))[0]["count"])
    ret = dt.date.fromisoformat(a.retrieved)
    cutoff = dt.date(ret.year - a.years, ret.month, 1)
    where = "date >= '%sT00:00:00'" % cutoff.isoformat()
    expected = int(get_json(RESOURCE.replace(".csv", ".json") + "?" + urllib.parse.urlencode(
        {"$select": "count(*)", "$where": where}))[0]["count"])
    log("dataset rows %d; rows since %s: %d; rowsUpdatedAt %s" % (total, cutoff, expected, rows_updated))
    src, raw_path, nbytes, sha, last_mod = fetch_rows(a.raw_dir, where)
    if len(src) != expected:
        raise SystemExit("fetched %d rows, server count %d" % (len(src), expected))

    keep_norm = {norm(k): v for k, v in KEEP.items()}
    seen_ind = collections.Counter(norm(r["indicator"]) for r in src)
    missing = [k for k in keep_norm if k not in seen_ind]
    if missing:
        log("kept indicators with no rows in the window: %s" % missing)
    dropped_ind = {k: n for k, n in seen_ind.items() if k not in keep_norm}

    out, bad = [], 0
    for r in src:
        ind = norm(r["indicator"])
        if ind not in keep_norm:
            continue
        base, group = keep_norm[ind]
        m1, m2 = norm(r["measure1"]) or None, norm(r["measure2"]) or None
        series = base + "".join(":" + slug(m) for m in (m1, m2) if m)
        v = num(r["value1"])
        d = (r["date"] or "")[:10]
        if v is None or not d:
            bad += 1
            continue
        out.append({"series": series, "group": group, "indicator": ind, "measure1": m1, "measure2": m2,
                    "measure1_description": norm(r["measure1_description"]) or None,
                    "measure2_description": norm(r["measure2_description"]) or None,
                    "date": d, "value": v, "unit": norm(r["units"]) or None, "source": norm(r["source"]) or None,
                    "row_id": r["id"]})
    out.sort(key=lambda x: (x["group"], x["series"], x["date"]))
    by = collections.defaultdict(list)
    for x in out:
        by[x["series"]].append(x)
    freq = {}
    for s, xs in by.items():
        ds = sorted({dt.date.fromisoformat(x["date"]) for x in xs})
        freq[s] = frequency(ds)
    for x in out:
        x["frequency"] = freq[x["series"]]
    write_jsonl_gz(os.path.join(a.stage_dir, "indicators.jsonl.gz"), out)
    log("stage written: indicators %d rows, %d series (%d rows without a value or date skipped)" % (len(out), len(by), bad))

    # ---- web: latest value per series with change vs a year earlier. Series that stopped more than 180 days
    # before the newest date of their indicator (CP and KCS before CPKC) stay in the stage table only.
    ind_latest = collections.defaultdict(str)
    for x in out:
        ind_latest[x["indicator"]] = max(ind_latest[x["indicator"]], x["date"])
    web_rows, ended = [], []
    for s, xs in by.items():
        obs = sorted((dt.date.fromisoformat(x["date"]), x["value"]) for x in xs)
        ld, lv = obs[-1]
        if (dt.date.fromisoformat(ind_latest[xs[0]["indicator"]]) - ld).days > 180:
            ended.append("%s (last %s)" % (s, ld.isoformat()))
            continue
        ya = year_ago(obs, ld, freq[s])
        x0 = xs[-1]
        measure = " / ".join(m for m in (x0["measure1"], x0["measure2"]) if m) or None
        chg = round(lv - ya[1], 4) if ya else None
        pct = round(100.0 * (lv - ya[1]) / ya[1], 1) if ya and ya[1] else None
        r4 = lambda v: round(v, 4) if isinstance(v, float) else v  # noqa: E731
        web_rows.append([x0["group"], s, x0["indicator"], measure, UNIT_SHORT.get(x0["indicator"], x0["unit"]),
                         freq[s], ld.isoformat(), r4(lv), ya[0].isoformat() if ya else None,
                         r4(ya[1]) if ya else None, chg, pct])
    order = ["ports", "port_trucking", "trucking", "fuel", "rail", "ocean_rates", "barge", "warehousing", "demand"]
    web_rows.sort(key=lambda w: (order.index(w[0]), w[1]))
    latest_all = max(w[6] for w in web_rows)
    oldest_latest = min(w[6] for w in web_rows)
    cols = ["group", "series", "indicator", "measure", "unit", "frequency", "latest_date", "latest_value",
            "year_ago_date", "year_ago_value", "change_calc", "change_pct_calc"]
    note = (
        "Dated snapshot of the BTS Supply Chain and Freight Indicators (data.bts.gov %s), not a running feed: the "
        "newest observation in the file is %s and series end on different dates (latest_date per row, the oldest "
        "%s); BTS last updated the rows %s. The publisher refreshes the table weekly to monthly by indicator "
        "(containership counts and diesel weekly, rail service weekly from STB EP 724, port TEUs and trade monthly "
        "with a one to two month lag). Rows: one per series (indicator x measure) kept, latest value with the "
        "value about a year earlier: the observation nearest 364 days before for weekly series (within 4 days), "
        "the same month a year before for monthly series. change_calc = latest - year ago and change_pct_calc = "
        "the change in percent, both computed here. Units as BTS publishes them (the diesel price unit shortened). Railroad series use the "
        "railroads' own reporting codes (BNSF, CN, CPKC, CSX, NS, UP). The full three-year history is in the stage "
        "table indicators, which also keeps %d series that ended before the window's last year (CP and KCS, "
        "replaced by CPKC reporting in 2025) and are left out here."
        % (DSID, latest_all, oldest_latest, rows_updated[:10] if rows_updated else "unknown", len(ended)))
    web = {"dataset": DATASET, "title": "Freight market indicators: latest value and change vs a year earlier (BTS)",
           "source_url": LANDING, "retrieved": a.retrieved, "source_as_of": latest_all, "note": note,
           "cols": cols, "rows": web_rows}
    with open(WEB_PATH, "w") as f:
        json.dump(web, f, separators=(",", ":"), ensure_ascii=False)
    log("web written: %d rows (%d bytes)" % (len(web_rows), os.path.getsize(WEB_PATH)))

    per_ind = collections.OrderedDict()
    for k, (base, group) in KEEP.items():
        xs = [x for x in out if x["indicator"] == norm(k)]
        if xs:
            per_ind[base] = {"indicator": norm(k), "group": group, "rows": len(xs),
                             "series": len({x["series"] for x in xs}),
                             "first_date": min(x["date"] for x in xs), "latest_date": max(x["date"] for x in xs),
                             "unit": xs[0]["unit"], "frequency": freq[xs[0]["series"]],
                             "source": xs[0]["source"]}
    prov = {
        "dataset": DATASET,
        "title": TITLE,
        "publisher": ("U.S. Bureau of Transportation Statistics (compiled from MARAD, STB, FHWA, BLS, USDA, Census, "
                      "EIA, FMCSA and private rate sources named in each row's source field)"),
        "source_url": LANDING,
        "sources": [{
            "url": RESOURCE, "file": os.path.basename(raw_path), "retrieved": a.retrieved, "bytes": nbytes,
            "sha256": sha, "source_as_of": latest_all,
            "source_as_of_note": ("Newest observation date among the kept series (series end on different dates, "
                                  "oldest latest date %s). Socrata rowsUpdatedAt %s; HTTP Last-Modified %s. Bytes "
                                  "and sha256 are of the CSV pages fetched with $where=%s, $order=:id, $limit=%d."
                                  % (oldest_latest, rows_updated, last_mod, where, PAGE)),
            "note": "Server row count for the window checked against rows fetched (%d)." % expected,
        }],
        "licence": ("Socrata licence field '%s' (%s); U.S. government work. Some rows carry figures BTS cites from "
                    "private sources (e.g. truck spot rates, container rates; see each row's source field)."
                    % (licence_name, LANDING)),
        "refresh": ("Publisher: rows updated weekly (last %s); weekly series (containership counts, diesel, rail "
                    "service, spot rates) lag days to a week, monthly series (port TEUs, imports, employment, "
                    "TSI) one to three months." % rows_updated),
        "filters": ("Server-side: date on or after %s (the last %d years). Client-side: the %d indicators in KEEP "
                    "(ports, port-area trucking, trucking rates and capacity, fuel, Class I rail, ocean and barge "
                    "rates, warehousing, demand). Left out: %s. Rows without a numeric value are skipped (%d)."
                    % (cutoff, a.years, len(KEEP), json.dumps(dropped_ind), bad)),
        "tables": {"indicators": {
            "rows_source": total, "rows_kept": len(out),
            "rows_source_note": "all rows in %s; %d fall in the date window and were fetched" % (DSID, len(src)),
            "fields": {
                "series": "series key built here: indicator slug, then ':'-joined slugs of measure1 and measure2",
                "group": "grouping set here: ports, port_trucking, trucking, fuel, rail, ocean_rates, barge, warehousing, demand",
                "indicator": "indicator as published (whitespace normalised)",
                "measure1": "measure1 as published (port, railroad, terminal, truck type, waterway location ...); null when blank",
                "measure2": "measure2 as published (railroad name for terminal dwell); null when blank",
                "measure1_description": "measure1_description as published", "measure2_description": "measure2_description as published",
                "date": "observation date, ISO (source date; week-ending or month-start as BTS publishes it)",
                "value": "value1 as published (number)",
                "unit": "units as published",
                "source": "source as published (agency or data provider)",
                "row_id": "source id field",
                "frequency": "daily, weekly, monthly or irregular, from the median gap between dates of the series (computed here)",
            },
            "indicators": per_ind}},
        "web": {"file": "data/public/web/%s.json" % DATASET,
                "rule": "one row per series: latest observation, observation about a year earlier, change and percent change (computed here)."},
        "keys": ["series, date", "measure1 holds port names (BTS spelling: LA-LB, NY-NJ, Sea-Tac, Port of VA ...) and railroad codes"],
        "gaps": [
            "'Average Dwell Time at Major Terminals by Railroad' is published without dates and is not kept.",
            "Railroad series switch from CP and KCS to CPKC; CP and KCS rows stop in the window (stage only; left out of the web file: %s)." % "; ".join(ended),
            "Port TEU series cover nine named ports only (Charleston, Houston, Long Beach, Los Angeles, NY-NJ, Oakland, Port of VA, Savannah, Sea-Tac).",
            "Containership counts come from CBP vessel data analysed by MARAD (per the row notes); the current week is an estimate and is revised.",
            "The BTS row notes are not copied; read them on %s." % LANDING,
        ],
        "person_rule": "Not applicable: aggregates only (ports, railroads, national series).",
        "person_rows_dropped": 0,
        "entity_match": "Not applicable: no company rows. Railroad codes can join to stb_ep724_rail_service.",
        "runtime_s": round(time.time() - t_start, 1),
        "script": "data/public/fetch/%s.py" % DATASET,
    }
    with open(PROV_PATH, "w") as f:
        json.dump(prov, f, indent=1, ensure_ascii=False)
        f.write("\n")
    log("provenance written")
    if not a.keep_raw and os.path.exists(raw_path):
        os.remove(raw_path)
        log("raw file deleted")


if __name__ == "__main__":
    main()
