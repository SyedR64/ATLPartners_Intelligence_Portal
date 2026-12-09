#!/usr/bin/env python3
"""imf_portwatch_daily_ports: IMF PortWatch daily port calls and estimated trade volumes for U.S. ports, last 90 days.
Market context only: ports, no vessel, company or person rows.

Source (keyless, IMF PortWatch on ArcGIS Online, item 83b1bbc7b3354c5fb1f40673bb8f852e)
    https://services9.arcgis.com/weJ1QsnbMYJlCHdG/arcgis/rest/services/Daily_Ports_Data/FeatureServer/0
        one row per port per day (UTC dates): portcalls by vessel type (container, dry bulk, general cargo, RoRo,
        tanker; 'cargo' = the sum of the five) and estimated import / export volume in metric tons by the same
        types. PortWatch derives both from AIS ship positions; volumes are model estimates from vessel draught.
        Queried with where ISO3='USA' AND date >= DATE '<start>', paged 1000 rows at a time (resultOffset,
        orderByFields=ObjectId); the server count is checked against rows fetched.
    https://services9.arcgis.com/weJ1QsnbMYJlCHdG/arcgis/rest/services/PortWatch_ports_database/FeatureServer/0
        port reference: UN/LOCODE, latitude, longitude for each portid.
    PortWatch adds a week of days at a time (layer lastEditDate; newest date a few days behind).

Outputs
    stage  <cache>/stage/imf_portwatch_daily_ports/daily.jsonl.gz   port x day, last 90 days
    web    data/public/web/imf_portwatch_daily_ports.json   per U.S. port: last 30 days vs the 30 days before
    prov   data/public/provenance/imf_portwatch_daily_ports.json

Usage
    python3 data/public/fetch/imf_portwatch_daily_ports.py [--raw-dir DIR] [--stage-dir DIR] [--retrieved YYYY-MM-DD] [--days N] [--keep-raw]
"""
import argparse
import collections
import datetime as dt
import gzip
import hashlib
import json
import os
import sys
import time
import urllib.parse
import urllib.request

DATASET = "imf_portwatch_daily_ports"
TITLE = "IMF PortWatch daily port calls and estimated trade volumes, U.S. ports"
UA = "ATL-public-data/1.0"
HOME = os.path.expanduser("~")
REPO = os.path.abspath(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", ".."))
DEFAULT_RAW = os.path.join(HOME, "ATL", "public-data-cache", "raw", DATASET)
DEFAULT_STAGE = os.path.join(HOME, "ATL", "public-data-cache", "stage", DATASET)
WEB_PATH = os.path.join(REPO, "data", "public", "web", DATASET + ".json")
PROV_PATH = os.path.join(REPO, "data", "public", "provenance", DATASET + ".json")

BASE = "https://services9.arcgis.com/weJ1QsnbMYJlCHdG/arcgis/rest/services"
DAILY = BASE + "/Daily_Ports_Data/FeatureServer/0"
PORTS = BASE + "/PortWatch_ports_database/FeatureServer/0"
ITEM = "https://www.arcgis.com/home/item.html?id=83b1bbc7b3354c5fb1f40673bb8f852e"
LANDING = "https://portwatch.imf.org/"
TERMS = "https://www.imf.org/external/terms.htm"
TYPES = ["container", "dry_bulk", "general_cargo", "roro", "tanker", "cargo"]
NUM_FIELDS = (["portcalls_" + t for t in TYPES] + ["portcalls"] + ["import_" + t for t in TYPES] + ["import"]
              + ["export_" + t for t in TYPES] + ["export"])
PAGE = 1000


def log(msg):
    print("[%s] %s" % (DATASET, msg), file=sys.stderr, flush=True)


def get_json(url, params, tries=3):
    q = url + "?" + urllib.parse.urlencode(dict(params, f="json"))
    for attempt in range(1, tries + 1):
        try:
            with urllib.request.urlopen(urllib.request.Request(q, headers={"User-Agent": UA}), timeout=120) as r:
                body = r.read()
            d = json.loads(body.decode("utf-8"))
            if "error" in d:
                raise RuntimeError(d["error"])
            return d, body
        except Exception as e:  # noqa: BLE001
            log("GET attempt %d failed: %s" % (attempt, e))
            if attempt == tries:
                raise
            time.sleep(5 * attempt)


def write_jsonl_gz(path, rows):
    tmp = path + ".tmp"
    with gzip.open(tmp, "wt", encoding="utf-8") as f:
        for r in rows:
            f.write(json.dumps(r, separators=(",", ":"), ensure_ascii=False) + "\n")
    os.replace(tmp, path)


def ms_utc(ms):
    return dt.datetime.utcfromtimestamp(ms / 1000.0).strftime("%Y-%m-%dT%H:%M:%SZ") if ms else None


def pct(a, b):
    return round(100.0 * (a - b) / b, 1) if b else None


def main():
    t_start = time.time()
    ap = argparse.ArgumentParser()
    ap.add_argument("--raw-dir", default=DEFAULT_RAW)
    ap.add_argument("--stage-dir", default=DEFAULT_STAGE)
    ap.add_argument("--retrieved", default=dt.date.today().isoformat())
    ap.add_argument("--days", type=int, default=90)
    ap.add_argument("--keep-raw", action="store_true")
    a = ap.parse_args()
    os.makedirs(a.raw_dir, exist_ok=True)
    os.makedirs(a.stage_dir, exist_ok=True)

    layer, _ = get_json(DAILY, {})
    last_edit = ms_utc((layer.get("editingInfo") or {}).get("dataLastEditDate") or (layer.get("editingInfo") or {}).get("lastEditDate"))
    have = {f["name"] for f in layer.get("fields", [])}
    missing = [f for f in ["date", "portid", "portname", "ISO3"] + NUM_FIELDS if f not in have]
    if missing:
        raise SystemExit("fields missing from the layer: %s" % missing)
    st, _ = get_json(DAILY + "/query", {"where": "ISO3='USA'", "outStatistics": json.dumps(
        [{"statisticType": "max", "onStatisticField": "date", "outStatisticFieldName": "maxd"}])})
    max_date = dt.date.fromisoformat(st["features"][0]["attributes"]["maxd"][:10])
    start = max_date - dt.timedelta(days=a.days - 1)
    where = "ISO3='USA' AND date >= DATE '%s'" % start.isoformat()
    cnt, _ = get_json(DAILY + "/query", {"where": where, "returnCountOnly": "true"})
    expected = cnt["count"]
    log("newest date %s; window %s..%s; %d rows expected; layer last edit %s" % (max_date, start, max_date, expected, last_edit))

    raw_path = os.path.join(a.raw_dir, "daily_usa.jsonl")
    h, nbytes, feats, offset = hashlib.sha256(), 0, [], 0
    with open(raw_path, "wb") as rf:
        while True:
            d, body = get_json(DAILY + "/query", {
                "where": where, "outFields": ",".join(["date", "portid", "portname"] + NUM_FIELDS),
                "returnGeometry": "false", "orderByFields": "ObjectId", "resultOffset": offset,
                "resultRecordCount": PAGE})
            h.update(body)
            nbytes += len(body)
            rf.write(body + b"\n")
            page = [f["attributes"] for f in d.get("features", [])]
            feats.extend(page)
            if not d.get("exceededTransferLimit") and len(page) < PAGE:
                break
            if not page:
                break
            offset += len(page)
            time.sleep(0.5)
    log("fetched %d rows in %d bytes" % (len(feats), nbytes))
    if len(feats) != expected:
        raise SystemExit("fetched %d rows, server count %d" % (len(feats), expected))

    pd, _ = get_json(PORTS + "/query", {"where": "ISO3='USA'", "outFields": "portid,portname,LOCODE,lat,lon",
                                         "returnGeometry": "false", "resultRecordCount": 2000})
    ref = {p["attributes"]["portid"]: p["attributes"] for p in pd.get("features", [])}
    log("port reference: %d U.S. ports" % len(ref))

    stage = []
    for r in feats:
        x = {"date": r["date"][:10], "portid": r["portid"], "port_name": r["portname"],
             "locode": (ref.get(r["portid"]) or {}).get("LOCODE")}
        for f in NUM_FIELDS:
            v = r.get(f)
            x[f] = (int(v) if isinstance(v, float) and v.is_integer() else v)
        stage.append(x)
    stage.sort(key=lambda x: (x["port_name"], x["date"]))
    write_jsonl_gz(os.path.join(a.stage_dir, "daily.jsonl.gz"), stage)
    n_ports = len({x["portid"] for x in stage})
    log("stage written: daily %d rows, %d ports" % (len(stage), n_ports))

    # ---- web: last 30 days vs the 30 days before, per port
    last_from = max_date - dt.timedelta(days=29)
    prior_from = max_date - dt.timedelta(days=59)
    agg = collections.defaultdict(lambda: collections.defaultdict(float))
    for x in stage:
        d = dt.date.fromisoformat(x["date"])
        w = "last" if d >= last_from else ("prior" if d >= prior_from else None)
        if not w:
            continue
        for f in ("portcalls", "portcalls_container", "portcalls_dry_bulk", "portcalls_tanker", "import", "export"):
            agg[x["portid"]][w + ":" + f] += x[f] or 0
    rows = []
    for pid, s in agg.items():
        if not (s["last:portcalls"] or s["prior:portcalls"]):
            continue
        p = ref.get(pid) or {}
        name = next(x["port_name"] for x in stage if x["portid"] == pid)
        lt, pt = s["last:import"] + s["last:export"], s["prior:import"] + s["prior:export"]
        rows.append([None, name, p.get("LOCODE"), round(p["lat"], 4) if p.get("lat") is not None else None,
                     round(p["lon"], 4) if p.get("lon") is not None else None,
                     int(s["last:portcalls"]), int(s["prior:portcalls"]),
                     int(s["last:portcalls"] - s["prior:portcalls"]), pct(s["last:portcalls"], s["prior:portcalls"]),
                     int(s["last:portcalls_container"]), int(s["last:portcalls_dry_bulk"]),
                     int(s["last:portcalls_tanker"]), int(round(s["last:import"])), int(round(s["last:export"])),
                     pct(lt, pt)])
    rows.sort(key=lambda w: (-w[5], -w[6], w[1]))
    for i, w in enumerate(rows, 1):
        w[0] = i
    cols = ["rank", "port_name", "locode", "lat", "lon", "port_calls_last30_calc", "port_calls_prior30_calc",
            "port_calls_change_calc", "port_calls_change_pct_calc", "container_calls_last30_calc",
            "dry_bulk_calls_last30_calc", "tanker_calls_last30_calc", "import_t_last30_calc",
            "export_t_last30_calc", "trade_t_change_pct_calc"]
    note = (
        "Dated snapshot of IMF PortWatch daily port data, not a running feed: the newest day is %s (UTC); PortWatch "
        "adds a week of days at a time (layer last edited %s), so the newest day is a few days to a week behind. "
        "Rows: %d U.S. ports with at least one call in the last 60 days, most calls first. Last 30 days = %s to %s; "
        "prior 30 days = %s to %s. port_calls counts vessel calls of all cargo types (container, dry bulk, general "
        "cargo, RoRo, tanker); import_t and export_t are PortWatch's estimated cargo tonnes (metric tons) loaded "
        "and unloaded, modelled from AIS ship positions and draught, so treat them as estimates, not port "
        "statistics. All _calc columns are sums and changes computed here from the daily rows. locode is the "
        "UN/LOCODE from the PortWatch ports database. Daily rows for the last %d days are in the stage table daily."
        % (max_date, last_edit[:10] if last_edit else "unknown", len(rows), last_from, max_date, prior_from,
           last_from - dt.timedelta(days=1), a.days))
    web = {"dataset": DATASET, "title": "U.S. port calls and estimated trade, last 30 days vs prior 30 (IMF PortWatch)",
           "source_url": LANDING, "retrieved": a.retrieved, "source_as_of": max_date.isoformat(), "note": note,
           "cols": cols, "rows": rows}
    with open(WEB_PATH, "w") as f:
        json.dump(web, f, separators=(",", ":"), ensure_ascii=False)
    log("web written: %d rows (%d bytes)" % (len(rows), os.path.getsize(WEB_PATH)))

    fields = {"date": "day (UTC), ISO", "portid": "PortWatch port id (stage only)", "port_name": "portname as published",
              "locode": "UN/LOCODE from the PortWatch ports database (joined on portid)"}
    for t in TYPES:
        lab = "all five cargo types" if t == "cargo" else t.replace("_", " ")
        fields["portcalls_" + t] = "vessel calls, %s" % lab
        fields["import_" + t] = "estimated import (unloaded) volume, metric tons, %s" % lab
        fields["export_" + t] = "estimated export (loaded) volume, metric tons, %s" % lab
    fields.update({"portcalls": "vessel calls, total as published", "import": "estimated import volume, metric tons, total",
                   "export": "estimated export volume, metric tons, total"})
    prov = {
        "dataset": DATASET,
        "title": TITLE,
        "publisher": "International Monetary Fund, PortWatch (with the University of Oxford; AIS data from UN Global Platform)",
        "source_url": LANDING,
        "sources": [
            {"url": DAILY, "file": os.path.basename(raw_path), "retrieved": a.retrieved, "bytes": nbytes,
             "sha256": h.hexdigest(), "source_as_of": max_date.isoformat(),
             "source_as_of_note": ("Newest date in the layer for U.S. ports (max of date). Layer last edit %s." % last_edit),
             "note": ("ArcGIS REST query, where=%s, paged %d rows, orderByFields=ObjectId; bytes and sha256 are of "
                      "the JSON pages. Server count %d matches rows fetched. Item page %s." % (where, PAGE, expected, ITEM))},
            {"url": PORTS, "file": None, "retrieved": a.retrieved, "source_as_of": None,
             "note": "Port reference (LOCODE, lat, lon) for %d U.S. ports, joined on portid." % len(ref)},
        ],
        "licence": ("IMF terms of use (%s), as named on the ArcGIS item; PortWatch asks for attribution to IMF "
                    "PortWatch. Staged here for internal reference with attribution." % TERMS),
        "refresh": "Publisher: weekly batch of new days (newest day lags a few days to a week); history is also revised.",
        "filters": "ISO3 = 'USA' and the last %d days ending at the newest date (%s to %s); all fields kept." % (a.days, start, max_date),
        "tables": {"daily": {"rows_source": expected, "rows_kept": len(stage),
                             "rows_source_note": "U.S. rows in the window (%d ports x %d days)" % (n_ports, a.days),
                             "fields": fields}},
        "web": {"file": "data/public/web/%s.json" % DATASET,
                "rule": "per U.S. port with any calls in the last 60 days: sums over the last 30 and prior 30 days, changes computed here; ranked by last-30-day calls."},
        "keys": ["portid, date", "locode (UN/LOCODE) to join with other port tables"],
        "gaps": [
            "Trade volumes are PortWatch model estimates from AIS draught, not customs or port-authority statistics.",
            "Coverage follows AIS reception; small ports and inland river terminals are thin or missing.",
            "Rows exist for every port and day, so a zero can mean no call seen rather than a confirmed closure.",
            "PortWatch revises recent days; re-run weekly.",
            "%d of the %d web rows have no LOCODE in the PortWatch ports database (e.g. combined harbours such as "
            "New York-New Jersey); match those by port name." % (sum(1 for w in rows if not w[2]), len(rows)),
        ],
        "person_rule": "Not applicable: port aggregates only.",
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
