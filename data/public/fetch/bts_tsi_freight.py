#!/usr/bin/env python3
"""bts_tsi_freight: BTS Transportation Services Index (freight) and its freight components, monthly.
Market context only: national series, no company rows.

Source (keyless, U.S. Bureau of Transportation Statistics, Socrata dataset bw6n-ddqk)
    https://data.bts.gov/resource/bw6n-ddqk.csv?$limit=1000   "Transportation Services Index and Seasonally-Adjusted
        Transportation Data": one row per month (obs_date = first of the month) from January 2000, with the
        freight TSI (tsi_freight, index, average 2000 = 100), its monthly change, the passenger and total TSI, and
        the inputs: air revenue ton-miles of freight and mail, rail carloads and intermodal units, internal
        waterways tonnage, pipeline (petroleum) movement, natural gas, truck tonnage index; raw and seasonally
        adjusted (_d11). Column meanings from the dataset's own column descriptions
        (https://data.bts.gov/api/views/bw6n-ddqk.json). BTS releases the TSI monthly, about two months after the
        data month; recent months fill in component by component.

Outputs
    stage  <cache>/stage/bts_tsi_freight/tsi.jsonl.gz   series x month x value (all months published)
    web    data/public/web/bts_tsi_freight.json   latest value per series with change vs the same month a year earlier
    prov   data/public/provenance/bts_tsi_freight.json

Usage
    python3 data/public/fetch/bts_tsi_freight.py [--raw-dir DIR] [--stage-dir DIR] [--retrieved YYYY-MM-DD] [--keep-raw]
"""
import argparse
import calendar
import csv
import datetime as dt
import gzip
import hashlib
import io
import json
import os
import sys
import time
import urllib.parse
import urllib.request

DATASET = "bts_tsi_freight"
TITLE = "BTS Transportation Services Index: freight index and freight components, monthly"
UA = "ATL-public-data/1.0"
HOME = os.path.expanduser("~")
REPO = os.path.abspath(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", ".."))
DEFAULT_RAW = os.path.join(HOME, "ATL", "public-data-cache", "raw", DATASET)
DEFAULT_STAGE = os.path.join(HOME, "ATL", "public-data-cache", "stage", DATASET)
WEB_PATH = os.path.join(REPO, "data", "public", "web", DATASET + ".json")
PROV_PATH = os.path.join(REPO, "data", "public", "provenance", DATASET + ".json")

DSID = "bw6n-ddqk"
URL = "https://data.bts.gov/resource/%s.csv" % DSID
META = "https://data.bts.gov/api/views/%s.json" % DSID
LANDING = "https://data.bts.gov/d/%s" % DSID
RELEASES = "https://www.bts.gov/newsroom/transportation-services-index-release-schedule"

# column -> (unit, seasonally adjusted). Labels come from the dataset's column descriptions.
KEEP = {
    "tsi_freight": ("index, average 2000 = 100", True),
    "tsi_freight_c": ("index points, change from the prior month", True),
    "tsi_total": ("index, average 2000 = 100", True),
    "tsi_total_c": ("index points, change from the prior month", True),
    "truck_d11": ("truck tonnage index", True),
    "rail_frt_carloads": ("carloads", False),
    "rail_frt_carloads_d11": ("carloads", True),
    "rail_frt_intermodal": ("intermodal units", False),
    "rail_frt_intermodal_d11": ("intermodal units", True),
    "air_rtmfm": ("ton-miles", False),
    "air_rtmfm_d11": ("ton-miles", True),
    "waterborne": ("million short tons", False),
    "waterborne_d11": ("million short tons", True),
    "petroleum": ("thousand barrels", False),
    "petroleum_d11": ("thousand barrels", True),
    "natural_gas": ("billion cubic feet", False),
    "natural_gas_d11": ("billion cubic feet", True),
}


def log(msg):
    print("[%s] %s" % (DATASET, msg), file=sys.stderr, flush=True)


def http_get(url, timeout=120):
    return urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": UA}), timeout=timeout)


def get(url, tries=3):
    for attempt in range(1, tries + 1):
        try:
            with http_get(url) as r:
                return r.read(), dict(r.headers.items())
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


def num(v):
    try:
        x = float(v)
    except (TypeError, ValueError):
        return None
    return int(x) if x.is_integer() and abs(x) < 1e15 else round(x, 6)


def month_end(d):
    return d.replace(day=calendar.monthrange(d.year, d.month)[1])


def main():
    t_start = time.time()
    ap = argparse.ArgumentParser()
    ap.add_argument("--raw-dir", default=DEFAULT_RAW)
    ap.add_argument("--stage-dir", default=DEFAULT_STAGE)
    ap.add_argument("--retrieved", default=dt.date.today().isoformat())
    ap.add_argument("--keep-raw", action="store_true")
    a = ap.parse_args()
    os.makedirs(a.raw_dir, exist_ok=True)
    os.makedirs(a.stage_dir, exist_ok=True)

    mbody, _ = get(META)
    meta = json.loads(mbody.decode("utf-8"))
    labels = {c["fieldName"]: (c.get("description") or c.get("name") or "").strip() for c in meta.get("columns", [])}
    rows_updated = (dt.datetime.utcfromtimestamp(meta["rowsUpdatedAt"]).strftime("%Y-%m-%dT%H:%M:%SZ")
                    if meta.get("rowsUpdatedAt") else None)
    licence_name = (meta.get("license") or {}).get("name")
    missing_cols = [k for k in KEEP if k not in labels]
    if missing_cols:
        raise SystemExit("columns missing from the dataset: %s" % missing_cols)

    url = URL + "?" + urllib.parse.urlencode({"$limit": 1000, "$order": "obs_date"})
    log("GET %s" % url)
    body, headers = get(url)
    raw_path = os.path.join(a.raw_dir, "%s.csv" % DSID)
    with open(raw_path, "wb") as f:
        f.write(body)
    sha = hashlib.sha256(body).hexdigest()
    src = list(csv.DictReader(io.StringIO(body.decode("utf-8"))))
    cnt_body, _ = get(URL.replace(".csv", ".json") + "?" + urllib.parse.urlencode({"$select": "count(*)"}))
    expected = int(json.loads(cnt_body.decode("utf-8"))[0]["count"])
    if expected != len(src):
        raise SystemExit("fetched %d rows, server count %d" % (len(src), expected))
    log("%d rows, %d bytes, rowsUpdatedAt %s" % (len(src), len(body), rows_updated))

    out = []
    for r in src:
        d = (r.get("obs_date") or "")[:10]
        if not d:
            continue
        for col, (unit, sa) in KEEP.items():
            v = num(r.get(col))
            if v is None:
                continue
            out.append({"series": col, "date": d, "value": v, "unit": unit, "seasonally_adjusted": sa,
                        "label": labels.get(col) or col, "row_id": r.get("id")})
    out.sort(key=lambda x: (x["series"], x["date"]))
    write_jsonl_gz(os.path.join(a.stage_dir, "tsi.jsonl.gz"), out)
    log("stage written: tsi %d rows" % len(out))

    by = {}
    for x in out:
        by.setdefault(x["series"], []).append(x)
    web_rows = []
    for col in KEEP:
        xs = by.get(col)
        if not xs:
            continue
        last = xs[-1]
        ld = dt.date.fromisoformat(last["date"])
        prior = {x["date"]: x["value"] for x in xs}.get(ld.replace(year=ld.year - 1).isoformat())
        v = last["value"]
        chg = round(v - prior, 4) if prior is not None and not col.endswith("_c") else None
        pct = (round(100.0 * (v - prior) / prior, 1) if prior not in (None, 0) and not col.endswith("_c") else None)
        web_rows.append([col, last["label"], last["unit"], last["seasonally_adjusted"], last["date"][:7], v,
                         prior, chg, pct])
    tsi = by["tsi_freight"][-1]
    tsi_month = dt.date.fromisoformat(tsi["date"])
    source_as_of = month_end(tsi_month).isoformat()
    newest = max(x["date"] for x in out)
    cols = ["series", "label", "unit", "seasonally_adjusted", "latest_month", "latest_value", "year_ago_value",
            "change_calc", "change_pct_calc"]
    note = (
        "Dated snapshot of the BTS Transportation Services Index table (data.bts.gov %s), not a running feed: the "
        "freight TSI runs to %s (source_as_of is that month's last day); some components run to %s, others "
        "end earlier (latest_month per row). BTS publishes the TSI monthly, about two months after the data "
        "month (rows last updated %s). Rows: the freight TSI, its monthly change, the total TSI for reference "
        "and the freight inputs (truck tonnage, rail carloads and intermodal, air freight and mail ton-miles, "
        "internal waterways, pipeline, natural gas), raw and seasonally adjusted, each with the value for the "
        "same month a year earlier; change_calc and change_pct_calc are computed here (left blank for the "
        "monthly-change series). Labels are the dataset's own column descriptions. History since 2000 is in "
        "the stage table tsi."
        % (DSID, tsi["date"][:7], newest[:7], rows_updated[:10] if rows_updated else "unknown"))
    web = {"dataset": DATASET, "title": "Freight Transportation Services Index and components, latest month (BTS)",
           "source_url": LANDING, "retrieved": a.retrieved, "source_as_of": source_as_of, "note": note,
           "cols": cols, "rows": web_rows}
    with open(WEB_PATH, "w") as f:
        json.dump(web, f, separators=(",", ":"), ensure_ascii=False)
    log("web written: %d rows (%d bytes)" % (len(web_rows), os.path.getsize(WEB_PATH)))

    prov = {
        "dataset": DATASET,
        "title": TITLE,
        "publisher": "U.S. Bureau of Transportation Statistics",
        "source_url": LANDING,
        "sources": [{
            "url": url, "file": os.path.basename(raw_path), "retrieved": a.retrieved, "bytes": len(body), "sha256": sha,
            "source_as_of": source_as_of,
            "source_as_of_note": ("Freight TSI latest month %s; the source gives months only, so the last day of the "
                                  "month is used. Newest month with any kept component: %s. Socrata rowsUpdatedAt "
                                  "%s; HTTP Last-Modified %s." % (tsi["date"][:7], newest[:7], rows_updated,
                                                                  headers.get("Last-Modified"))),
            "note": "Server count(*) %d matches rows fetched." % expected,
        }],
        "licence": "Socrata licence field '%s' (%s); U.S. government work." % (licence_name, LANDING),
        "refresh": "Publisher: monthly, about two months after the data month (release schedule %s)." % RELEASES,
        "filters": ("All %d months are read; the %d columns in KEEP (freight TSI, its change, total TSI and its "
                    "change, and the freight components raw and seasonally adjusted) are kept as one row per series "
                    "x month; blank cells are skipped. Passenger columns (air seat and passenger miles, enplanements, "
                    "transit, rail passenger miles, VMT), the passenger TSI and the undocumented ind_pro, manuf, "
                    "inv_to_sales and idx_* columns are left out." % (len(src), len(KEEP))),
        "tables": {"tsi": {
            "rows_source": len(src), "rows_kept": len(out),
            "rows_source_note": "source rows are months (wide table); the stage table is long (series x month)",
            "fields": {
                "series": "source column name (e.g. tsi_freight, rail_frt_carloads_d11; _d11 = seasonally adjusted)",
                "date": "obs_date, first day of the month (ISO)",
                "value": "value as published",
                "unit": "unit, from the column description",
                "seasonally_adjusted": "true for the TSI and _d11 columns",
                "label": "the dataset's column description",
                "row_id": "source id (e.g. SATD202610)",
            }}},
        "web": {"file": "data/public/web/%s.json" % DATASET,
                "rule": "one row per kept series: latest month, its value, the same month a year earlier, change and percent change (computed here)."},
        "keys": ["series, date (month)"],
        "gaps": [
            "National series only; no state, port or company split.",
            "Components arrive at different times: the latest months are partly blank until BTS fills them (e.g. air and pipeline lag rail).",
            "BTS revises recent months; re-run after each monthly release.",
        ],
        "person_rule": "Not applicable: national aggregates.",
        "person_rows_dropped": 0,
        "entity_match": "Not applicable: no company rows.",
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
