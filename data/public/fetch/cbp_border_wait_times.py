#!/usr/bin/env python3
"""cbp_border_wait_times: one dated snapshot of U.S. land-border wait times (CBP), commercial lanes first.
Market context only: crossings and lanes, no company, person or vehicle rows.

Source (keyless, U.S. Customs and Border Protection)
    https://bwt.cbp.gov/api/bwtnew   JSON list, one object per crossing (85 on 2026-12-09: 55 on the Mexican
        border, 30 on the Canadian border). It is the feed behind https://bwt.cbp.gov/; there is no published
        API contract. Use GET: a HEAD on the same URL answers text/html. Each object carries port_number (CBP
        port code), border, port_name, crossing_name, hours, date/time (feed time, port local), port_status and
        lane blocks: commercial_vehicle_lanes (standard_lanes, FAST_lanes), passenger_vehicle_lanes
        (standard_lanes, NEXUS_SENTRI_lanes, ready_lanes), pedestrian_lanes. Each lane block has update_time
        ("At 1:00 pm EST", local, with the zone), operational_status, delay_minutes, lanes_open.
    CBP refreshes the feed about hourly. The file is a snapshot: no history is kept by the publisher, so each run
    of this script stages the snapshot it saw (re-run on a schedule to build a series).

Outputs
    stage  <cache>/stage/cbp_border_wait_times/snapshot.jsonl.gz   one row per crossing, this run's snapshot
    web    data/public/web/cbp_border_wait_times.json   crossings with commercial lanes, longest commercial delay first
    prov   data/public/provenance/cbp_border_wait_times.json
    The raw JSON is written to <cache>/raw/cbp_border_wait_times/, hashed and deleted unless --keep-raw.

Usage
    python3 data/public/fetch/cbp_border_wait_times.py [--raw-dir DIR] [--stage-dir DIR] [--retrieved YYYY-MM-DD] [--keep-raw]
"""
import argparse
import collections
import datetime as dt
import gzip
import hashlib
import json
import os
import re
import sys
import time
import urllib.request

DATASET = "cbp_border_wait_times"
TITLE = "CBP border wait times: commercial and passenger lanes at U.S. land ports on the Canada and Mexico borders"
UA = "ATL-public-data/1.0"
HOME = os.path.expanduser("~")
REPO = os.path.abspath(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", ".."))
DEFAULT_RAW = os.path.join(HOME, "ATL", "public-data-cache", "raw", DATASET)
DEFAULT_STAGE = os.path.join(HOME, "ATL", "public-data-cache", "stage", DATASET)
WEB_PATH = os.path.join(REPO, "data", "public", "web", DATASET + ".json")
PROV_PATH = os.path.join(REPO, "data", "public", "provenance", DATASET + ".json")

URL = "https://bwt.cbp.gov/api/bwtnew"
PAGE = "https://bwt.cbp.gov/"
BORDERS = {"Canadian Border": "canada", "Mexican Border": "mexico"}
TZ_OFFSET = {"EST": -5, "EDT": -4, "CST": -6, "CDT": -5, "MST": -7, "MDT": -6, "PST": -8, "PDT": -7,
             "AKST": -9, "AKDT": -8, "HST": -10, "AST": -4, "ADT": -3}


def log(msg):
    print("[%s] %s" % (DATASET, msg), file=sys.stderr, flush=True)


def fetch(url, tries=3):
    """GET url; return (body bytes, headers, seconds)."""
    for attempt in range(1, tries + 1):
        try:
            t0 = time.time()
            req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept": "application/json"})
            with urllib.request.urlopen(req, timeout=120) as r:
                body = r.read()
                headers = dict(r.headers.items())
            return body, headers, time.time() - t0
        except Exception as e:  # noqa: BLE001 - retry any network error
            log("fetch attempt %d failed: %s" % (attempt, e))
            if attempt == tries:
                raise
            time.sleep(10 * attempt)


def write_jsonl_gz(path, rows):
    tmp = path + ".tmp"
    with gzip.open(tmp, "wt", encoding="utf-8") as f:
        for r in rows:
            f.write(json.dumps(r, separators=(",", ":"), ensure_ascii=False) + "\n")
    os.replace(tmp, path)


def to_int(v):
    v = (v or "").strip()
    return int(v) if re.fullmatch(r"\d+", v) else None


def clean(v):
    v = (v or "").strip()
    return v or None


def parse_update(text, feed_local):
    """'At 1:00 pm EST' / 'At Noon CST' / 'At Midnight EST' -> (local datetime, utc datetime, zone) or Nones.
    The date is the feed date; an update clock time later than the feed time means the day before."""
    m = re.match(r"At\s+(?:(\d{1,2}):(\d{2})\s*([ap]m)|(Noon|Midnight))\s+([A-Z]{2,4})$", (text or "").strip(), re.I)
    if not m or feed_local is None:
        return None, None, None
    if m.group(4):
        hh, mm = (12, 0) if m.group(4).lower() == "noon" else (0, 0)
    else:
        hh, mm = int(m.group(1)) % 12, int(m.group(2))
        if m.group(3).lower() == "pm":
            hh += 12
    zone = m.group(5).upper()
    if zone not in TZ_OFFSET:
        return None, None, zone
    local = feed_local.replace(hour=hh, minute=mm, second=0)
    if local > feed_local + dt.timedelta(minutes=10):
        local -= dt.timedelta(days=1)
    utc = local - dt.timedelta(hours=TZ_OFFSET[zone])
    return local, utc, zone


def iso_utc(d):
    return d.strftime("%Y-%m-%dT%H:%M:%SZ") if d else None


def lane(block, feed_local):
    b = block or {}
    local, utc, zone = parse_update(b.get("update_time"), feed_local)
    return {
        "status": clean(b.get("operational_status")),
        "delay_min": to_int(b.get("delay_minutes")),
        "lanes_open": to_int(b.get("lanes_open")),
        "update_text": clean(b.get("update_time")),
        "update_local": local.strftime("%Y-%m-%dT%H:%M") if local else None,
        "update_zone": zone,
        "update_utc": iso_utc(utc),
        "_utc": utc,
    }


def build_rows(data):
    rows = []
    skipped = collections.Counter()
    for x in data:
        border = BORDERS.get(x.get("border"))
        if not border:
            skipped[x.get("border")] += 1
            continue
        try:
            feed_local = dt.datetime.strptime("%s %s" % (x.get("date"), x.get("time")), "%m/%d/%Y %H:%M:%S")
        except (TypeError, ValueError):
            feed_local = None
        cv = x.get("commercial_vehicle_lanes") or {}
        pv = x.get("passenger_vehicle_lanes") or {}
        cs, cf = lane(cv.get("standard_lanes"), feed_local), lane(cv.get("FAST_lanes"), feed_local)
        ps, pn, pr = (lane(pv.get("standard_lanes"), feed_local), lane(pv.get("NEXUS_SENTRI_lanes"), feed_local),
                      lane(pv.get("ready_lanes"), feed_local))
        # Feed zone: from any lane update stamp on this row (all lanes of a port share its zone).
        zone = next((l["update_zone"] for l in (cs, cf, ps, pn, pr) if l["update_zone"] in TZ_OFFSET), None)
        rows.append({
            "port_code": clean(x.get("port_number")),
            "port_name": clean(x.get("port_name")),
            "crossing_name": clean(x.get("crossing_name")),
            "border": border,
            "hours": clean(x.get("hours")),
            "port_status": clean(x.get("port_status")),
            "feed_time_local": feed_local.strftime("%Y-%m-%dT%H:%M:%S") if feed_local else None,
            "feed_zone": zone,
            "_feed_local": feed_local,
            "cv_max_lanes": to_int(cv.get("maximum_lanes")),
            "cv_max_lanes_text": clean(cv.get("maximum_lanes")),
            "cv_std": cs, "cv_fast": cf, "pv_std": ps, "pv_nexus_sentri": pn, "pv_ready": pr,
            "pv_max_lanes": to_int(pv.get("maximum_lanes")),
        })
    return rows, skipped


def flatten(r, snap_utc, snap_date):
    out = {"snapshot_date": snap_date, "snapshot_utc": snap_utc}
    for k in ("port_code", "port_name", "crossing_name", "border", "hours", "port_status", "feed_time_local",
              "feed_zone", "cv_max_lanes", "pv_max_lanes"):
        out[k] = r[k]
    for pre in ("cv_std", "cv_fast", "pv_std", "pv_nexus_sentri", "pv_ready"):
        for k, v in r[pre].items():
            if not k.startswith("_"):
                out["%s_%s" % (pre, k)] = v
    out["has_commercial_lanes"] = r["cv_max_lanes"] is not None
    return out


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

    log("GET %s" % URL)
    body, headers, secs = fetch(URL)
    retrieved_utc = dt.datetime.utcnow().replace(microsecond=0)
    raw_path = os.path.join(a.raw_dir, "bwtnew.json")
    with open(raw_path, "wb") as f:
        f.write(body)
    sha = hashlib.sha256(body).hexdigest()
    acao = {k.lower(): v for k, v in headers.items()}.get("access-control-allow-origin")
    log("%d bytes in %.2f s, sha256 %s, Access-Control-Allow-Origin %r" % (len(body), secs, sha, acao))
    data = json.loads(body.decode("utf-8"))
    if not isinstance(data, list) or not data:
        raise SystemExit("unexpected payload: not a non-empty JSON list")

    rows, skipped = build_rows(data)
    if skipped:
        log("rows on other borders skipped: %s" % dict(skipped))

    # Feed generation instant (UTC): feed local time minus the port's zone offset; the most common value wins.
    gen = collections.Counter()
    for r in rows:
        if r["_feed_local"] and r["feed_zone"]:
            gen[r["_feed_local"] - dt.timedelta(hours=TZ_OFFSET[r["feed_zone"]])] += 1
    feed_utc = gen.most_common(1)[0][0] if gen else None
    cv_updates = [l["_utc"] for r in rows for l in (r["cv_std"], r["cv_fast"]) if l["_utc"]]
    latest_cv = max(cv_updates) if cv_updates else None
    as_of_utc = latest_cv or feed_utc
    if as_of_utc is None:
        raise SystemExit("no update time could be read from the feed")
    source_as_of = as_of_utc.date().isoformat()
    snap_utc = iso_utc(feed_utc or as_of_utc)
    log("feed generated %s UTC; latest commercial lane update %s UTC" % (iso_utc(feed_utc), iso_utc(latest_cv)))

    stage = [flatten(r, snap_utc, source_as_of) for r in rows]
    stage.sort(key=lambda r: (r["border"], r["port_name"] or "", r["crossing_name"] or "", r["port_code"] or ""))
    write_jsonl_gz(os.path.join(a.stage_dir, "snapshot.jsonl.gz"), stage)
    log("stage written: snapshot %d rows" % len(stage))

    # ---- web: crossings that have commercial lanes
    web_rows = []
    for r in stage:
        if not r["has_commercial_lanes"]:
            continue
        web_rows.append([
            None, r["border"], r["port_name"], r["crossing_name"], r["port_code"], r["hours"], r["port_status"],
            r["cv_max_lanes"],
            r["cv_std_delay_min"], r["cv_std_lanes_open"], r["cv_std_status"],
            r["cv_fast_delay_min"], r["cv_fast_lanes_open"], r["cv_fast_status"],
            r["cv_std_update_text"], r["cv_std_update_utc"],
            r["pv_std_delay_min"], r["pv_std_lanes_open"],
        ])
    web_rows.sort(key=lambda w: (-max(w[8] if w[8] is not None else -1, w[11] if w[11] is not None else -1),
                                 w[1], w[2] or "", w[3] or ""))
    for i, w in enumerate(web_rows, 1):
        w[0] = i
    cols = ["rank", "border", "port_name", "crossing_name", "port_code", "hours", "port_status", "commercial_max_lanes",
            "commercial_std_delay_min", "commercial_std_lanes_open", "commercial_std_status",
            "commercial_fast_delay_min", "commercial_fast_lanes_open", "commercial_fast_status",
            "commercial_update_local", "commercial_update_utc", "passenger_std_delay_min", "passenger_std_lanes_open"]
    n_reporting = sum(1 for w in web_rows if w[8] is not None or w[11] is not None)
    note = (
        "Dated snapshot of the CBP border wait-time feed, not a running series: as of %s UTC (latest commercial "
        "lane update in the feed; the feed itself was generated %s UTC and read %s UTC). CBP refreshes the feed "
        "about hourly, so these values age quickly; re-run the fetch to refresh. Rows: the %d U.S. land crossings "
        "on the Canada and Mexico borders that have commercial vehicle lanes (of %d crossings in the feed), "
        "longest commercial delay (standard or FAST, minutes) first; %d of them carried a commercial delay value "
        "in this snapshot, the rest show a status only (for example 'Update Pending' or 'Lanes Closed', or the "
        "crossing is outside its hours). Delays are in minutes as CBP posts them for the U.S.-bound direction; "
        "commercial_update_local is CBP's own stamp in the port's time zone. FAST lanes are the commercial "
        "lanes for pre-enrolled carriers; passenger columns are secondary. Crossings without commercial lanes "
        "and the pedestrian and NEXUS/SENTRI and Ready lane values are in the stage table snapshot."
        % (iso_utc(as_of_utc), iso_utc(feed_utc), iso_utc(retrieved_utc), len(web_rows), len(stage), n_reporting))
    web = {"dataset": DATASET,
           "title": "U.S. land border commercial wait times by crossing (CBP, snapshot)",
           "source_url": PAGE, "retrieved": a.retrieved, "source_as_of": source_as_of,
           "source_as_of_utc": iso_utc(as_of_utc), "note": note, "cols": cols, "rows": web_rows}
    with open(WEB_PATH, "w") as f:
        json.dump(web, f, separators=(",", ":"), ensure_ascii=False)
    log("web written: %d rows (%d bytes)" % (len(web_rows), os.path.getsize(WEB_PATH)))

    by_border = collections.Counter(r["border"] for r in stage)
    by_status = collections.Counter(r["cv_std_status"] for r in stage if r["has_commercial_lanes"])
    lane_fields = {
        "status": "operational_status as published: 'no delay', 'delay', 'Update Pending', 'Lanes Closed', 'N/A'",
        "delay_min": "delay_minutes as published, integer minutes; null when blank",
        "lanes_open": "lanes_open as published, integer; null when blank",
        "update_text": "update_time as published, e.g. 'At 1:00 pm EST' (port local time with zone)",
        "update_local": "update_time as a local ISO datetime (YYYY-MM-DDTHH:MM) on the feed date; a clock time later than the feed time is taken as the day before",
        "update_zone": "time-zone abbreviation from update_time",
        "update_utc": "update_local converted to UTC with the published zone (EST -5, CST -6, MST -7, PST -8 ...)",
    }
    fields = {
        "snapshot_date": "ISO date of source_as_of (UTC date of the latest commercial lane update in this snapshot)",
        "snapshot_utc": "UTC instant the feed was generated (feed date/time minus the port's zone offset; most common value across rows)",
        "port_code": "CBP port number as published (port_number), e.g. 070801; several crossings can share a port",
        "port_name": "port_name as published",
        "crossing_name": "crossing_name as published (bridge, facility); null when blank",
        "border": "'canada' or 'mexico' (source border 'Canadian Border' / 'Mexican Border')",
        "hours": "hours of operation as published, e.g. '24 hrs/day', '6 am-10 pm'",
        "port_status": "port_status as published (e.g. Open)",
        "feed_time_local": "feed date and time as published (port local time, no zone in the source)",
        "feed_zone": "zone abbreviation taken from the row's lane update stamps; null when no lane has one",
        "cv_max_lanes": "commercial_vehicle_lanes.maximum_lanes, integer; null when 'N/A' (no commercial lanes)",
        "pv_max_lanes": "passenger_vehicle_lanes.maximum_lanes, integer; null when 'N/A'",
        "has_commercial_lanes": "true when cv_max_lanes is a number",
    }
    for pre, label in (("cv_std", "commercial standard lanes"), ("cv_fast", "commercial FAST lanes"),
                       ("pv_std", "passenger standard lanes"), ("pv_nexus_sentri", "passenger NEXUS/SENTRI lanes"),
                       ("pv_ready", "passenger Ready lanes")):
        for k, v in lane_fields.items():
            fields["%s_%s" % (pre, k)] = "%s: %s" % (label, v)
    prov = {
        "dataset": DATASET,
        "title": TITLE,
        "publisher": "U.S. Customs and Border Protection (CBP)",
        "source_url": PAGE,
        "sources": [{
            "url": URL, "file": "bwtnew.json", "retrieved": a.retrieved, "retrieved_utc": iso_utc(retrieved_utc),
            "bytes": len(body), "sha256": sha, "source_as_of": source_as_of, "source_as_of_utc": iso_utc(as_of_utc),
            "source_as_of_note": ("Latest commercial lane update_time in the snapshot, converted to UTC with the zone "
                                  "CBP prints (feed generated %s UTC). Contract dates are ISO dates; the UTC instant "
                                  "is kept in source_as_of_utc." % iso_utc(feed_utc)),
            "note": ("One GET, %.2f s, %d bytes uncompressed (about 11 KB with gzip). CORS: the server answers "
                     "Access-Control-Allow-Origin: * when the request carries an Origin header (checked 2026-12-09 "
                     "with a browser-style Origin); this script sends none, and the header was %s in this run. The "
                     "feed is the JSON behind https://bwt.cbp.gov/ (no published API contract); HEAD on the same URL "
                     "answers text/html, so only GET is used."
                     % (secs, len(body), ("present (%s)" % acao) if acao else "absent")),
        }],
        "licence": ("U.S. Government work (CBP); no licence or terms statement is shown on https://bwt.cbp.gov/ or in "
                    "the feed. Treated as public domain U.S. government information; attribute U.S. Customs and "
                    "Border Protection."),
        "refresh": ("Publisher: about hourly (lane stamps on the hour or half hour, feed regenerated each hour). The "
                    "feed keeps no history; this dataset is one snapshot per run."),
        "filters": ("Every crossing whose border is 'Canadian Border' or 'Mexican Border' is kept (%d of %d in this "
                    "snapshot: %s). Pedestrian lanes, construction notices and automation flags are not kept. The web "
                    "file keeps the crossings with commercial vehicle lanes (maximum_lanes is a number)."
                    % (len(stage), len(data), dict(by_border))),
        "tables": {"snapshot": {
            "rows_source": len(data), "rows_kept": len(stage),
            "rows_source_note": ("objects in the feed; commercial lanes present at %d crossings; commercial standard "
                                 "lane status counts: %s" % (sum(1 for r in stage if r["has_commercial_lanes"]),
                                                             json.dumps(dict(by_status)))),
            "fields": fields}},
        "web": {"file": "data/public/web/%s.json" % DATASET,
                "rule": ("crossings with commercial lanes, ranked by the larger of the commercial standard and FAST "
                         "delay (minutes), longest first; crossings with no delay value follow, by border and name.")},
        "keys": ["port_code (CBP port number) and port_name; crossing_name distinguishes bridges at one port",
                 "border ('canada', 'mexico')"],
        "gaps": [
            "Snapshot only: CBP publishes the current state, not history. A series needs this script run on a "
            "schedule (hourly), with each run's snapshot kept.",
            "Undocumented feed: field names and paths come from the public site's own requests and may change "
            "without notice.",
            "Many lane values are blank at any moment (crossing closed for the night, 'Update Pending', lane type "
            "not present); delay_min is null then, not 0.",
            "Delays are for traffic entering the U.S.; the Canada-bound direction is in ca_cbsa_border_wait_times "
            "(CBSA), and Mexico-bound waits are not published by CBP.",
            "Time zones: CBP prints standard-time abbreviations (EST, CST, MST, PST); they are applied as printed.",
        ],
        "person_rule": "Not applicable: the feed has crossings and lane counts only, no company or person data.",
        "person_rows_dropped": 0,
        "entity_match": "Not applicable: no company rows; joins on port_code / port_name and border.",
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
