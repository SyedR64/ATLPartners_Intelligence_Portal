#!/usr/bin/env python3
"""ca_cbsa_border_wait_times: one dated snapshot of Canada-bound wait times at the Canada-U.S. land crossings (CBSA).
Market context only: crossings, no company, person or vehicle rows.

Source (keyless, Canada Border Services Agency)
    https://www.cbsa-asfc.gc.ca/bwt-taf/bwt-eng.csv   the CSV behind https://www.cbsa-asfc.gc.ca/bwt-taf/menu-eng.html
        UTF-8 with a byte-order mark, fields separated by ';;' (each row also ends with ';;'). Columns:
        Customs Office; Location (Canadian place/U.S. place); Last updated ("2026-12-09 12:58 AST", local with zone);
        Commercial Flow - Canada bound; Commercial Flow - U.S. bound; Travellers Flow - Canada bound;
        Travellers Flow - U.S. bound. Flow values are text: "No Delay", "<n> minute(s)", "Not Applicable", "--".
        On 2026-12-09 the U.S.-bound columns were "--" on every row: CBSA posts Canada-bound waits only (U.S.-bound
        waits are in cbp_border_wait_times).
    CBSA updates the file within the hour (each crossing has its own stamp; HTTP Last-Modified moves with them).
    The file is a snapshot with no history; each run stages what it saw.

Outputs
    stage  <cache>/stage/ca_cbsa_border_wait_times/snapshot.jsonl.gz   one row per crossing, this run's snapshot
    web    data/public/web/ca_cbsa_border_wait_times.json   every crossing, longest Canada-bound commercial delay first
    prov   data/public/provenance/ca_cbsa_border_wait_times.json

Usage
    python3 data/public/fetch/ca_cbsa_border_wait_times.py [--raw-dir DIR] [--stage-dir DIR] [--retrieved YYYY-MM-DD] [--keep-raw]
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

DATASET = "ca_cbsa_border_wait_times"
TITLE = "CBSA border wait times: Canada-bound commercial and traveller delays at Canada-U.S. land crossings"
UA = "ATL-public-data/1.0"
HOME = os.path.expanduser("~")
REPO = os.path.abspath(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", ".."))
DEFAULT_RAW = os.path.join(HOME, "ATL", "public-data-cache", "raw", DATASET)
DEFAULT_STAGE = os.path.join(HOME, "ATL", "public-data-cache", "stage", DATASET)
WEB_PATH = os.path.join(REPO, "data", "public", "web", DATASET + ".json")
PROV_PATH = os.path.join(REPO, "data", "public", "provenance", DATASET + ".json")

URL = "https://www.cbsa-asfc.gc.ca/bwt-taf/bwt-eng.csv"
PAGE = "https://www.cbsa-asfc.gc.ca/bwt-taf/menu-eng.html"
TERMS = "https://www.cbsa-asfc.gc.ca/help-aide/in-ai-eng.html"
EXPECTED = ["Customs Office", "Location", "Last updated", "Commercial Flow - Canada bound",
            "Commercial Flow - U.S. bound", "Travellers Flow - Canada bound", "Travellers Flow - U.S. bound"]
TZ_OFFSET = {"NST": -3.5, "NDT": -2.5, "AST": -4, "ADT": -3, "EST": -5, "EDT": -4, "CST": -6, "CDT": -5,
             "MST": -7, "MDT": -6, "PST": -8, "PDT": -7}
PROVINCE_OF = {"NB": "NB", "QC": "QC", "ON": "ON", "MB": "MB", "SK": "SK", "AB": "AB", "BC": "BC", "YT": "YT", "NS": "NS"}


def log(msg):
    print("[%s] %s" % (DATASET, msg), file=sys.stderr, flush=True)


def fetch(url, tries=3):
    for attempt in range(1, tries + 1):
        try:
            t0 = time.time()
            with urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": UA}), timeout=120) as r:
                body = r.read()
                headers = dict(r.headers.items())
            return body, headers, time.time() - t0
        except Exception as e:  # noqa: BLE001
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


def http_dt(s):
    try:
        return dt.datetime.strptime(s, "%a, %d %b %Y %H:%M:%S %Z")
    except (TypeError, ValueError):
        return None


def iso_utc(d):
    return d.strftime("%Y-%m-%dT%H:%M:%SZ") if d else None


def flow(v):
    """Flow text -> (status, delay minutes). 'No Delay' -> 0; '<n> minute(s)' -> n; others keep the text, delay null."""
    t = (v or "").strip()
    if t in ("", "--"):
        return None, None
    if t.lower() == "no delay":
        return "no delay", 0
    m = re.fullmatch(r"(\d+)\s*minutes?", t, re.I)
    if m:
        return "delay", int(m.group(1))
    m = re.fullmatch(r"(\d+)\s*hours?(?:\s*(\d+)\s*minutes?)?", t, re.I)
    if m:
        return "delay", int(m.group(1)) * 60 + int(m.group(2) or 0)
    return t, None


def parse_stamp(s):
    m = re.fullmatch(r"(\d{4}-\d{2}-\d{2}) (\d{1,2}):(\d{2})\s+([A-Z]{2,4})", (s or "").strip())
    if not m:
        return None, None, None
    local = dt.datetime.strptime("%s %02d:%s" % (m.group(1), int(m.group(2)), m.group(3)), "%Y-%m-%d %H:%M")
    zone = m.group(4)
    if zone not in TZ_OFFSET:
        return local, None, zone
    return local, local - dt.timedelta(hours=TZ_OFFSET[zone]), zone


def parse_csv(text):
    text = text.lstrip("﻿")
    lines = [l for l in text.splitlines() if l.strip()]
    split = lambda l: [c.strip() for c in l.rstrip().rstrip(";").split(";;")]  # noqa: E731
    hdr = split(lines[0])
    if hdr != EXPECTED:
        raise SystemExit("unexpected header: %r" % hdr)
    rows = []
    for l in lines[1:]:
        c = split(l)
        if len(c) != len(hdr):
            raise SystemExit("row with %d cells, expected %d: %r" % (len(c), len(hdr), l))
        rows.append(dict(zip(hdr, c)))
    return rows


def main():
    t_start = time.time()
    ap = argparse.ArgumentParser()
    ap.add_argument("--raw-dir", default=DEFAULT_RAW)
    ap.add_argument("--stage-dir", default=DEFAULT_STAGE)
    ap.add_argument("--retrieved", default=dt.date.today().isoformat())
    ap.add_argument("--keep-raw", action="store_true")
    ap.add_argument("--write-web", action="store_true", help="write the web file (only once CBSA permission is on file)")
    a = ap.parse_args()
    os.makedirs(a.raw_dir, exist_ok=True)
    os.makedirs(a.stage_dir, exist_ok=True)

    log("GET %s" % URL)
    body, headers, secs = fetch(URL)
    retrieved_utc = dt.datetime.utcnow().replace(microsecond=0)
    hl = {k.lower(): v for k, v in headers.items()}
    lm = http_dt(hl.get("last-modified"))
    raw_path = os.path.join(a.raw_dir, "bwt-eng.csv")
    with open(raw_path, "wb") as f:
        f.write(body)
    sha = hashlib.sha256(body).hexdigest()
    acao = hl.get("access-control-allow-origin")
    log("%d bytes in %.2f s, sha256 %s, Last-Modified %s, Access-Control-Allow-Origin %r"
        % (len(body), secs, sha, iso_utc(lm), acao))
    src = parse_csv(body.decode("utf-8"))

    stage = []
    for r in src:
        local, utc, zone = parse_stamp(r["Last updated"])
        loc = r["Location"]
        ca_place, _, us_place = loc.partition("/")
        ca_prov = ca_place.rsplit(",", 1)[-1].strip() if "," in ca_place else None
        us_state = us_place.rsplit(",", 1)[-1].strip() if "," in us_place else None
        cc_s, cc_d = flow(r["Commercial Flow - Canada bound"])
        cu_s, cu_d = flow(r["Commercial Flow - U.S. bound"])
        tc_s, tc_d = flow(r["Travellers Flow - Canada bound"])
        tu_s, tu_d = flow(r["Travellers Flow - U.S. bound"])
        stage.append({
            "customs_office": r["Customs Office"], "location": loc,
            "canada_place": ca_place.strip() or None, "canada_province": PROVINCE_OF.get(ca_prov, ca_prov),
            "us_place": us_place.strip() or None, "us_state": us_state if us_state and len(us_state) == 2 else None,
            "updated_text": r["Last updated"] or None,
            "updated_local": local.strftime("%Y-%m-%dT%H:%M") if local else None,
            "updated_zone": zone, "updated_utc": iso_utc(utc), "_utc": utc,
            "commercial_canada_bound_text": r["Commercial Flow - Canada bound"] or None,
            "commercial_canada_bound_status": cc_s, "commercial_canada_bound_delay_min": cc_d,
            "commercial_us_bound_text": r["Commercial Flow - U.S. bound"] or None,
            "commercial_us_bound_status": cu_s, "commercial_us_bound_delay_min": cu_d,
            "travellers_canada_bound_text": r["Travellers Flow - Canada bound"] or None,
            "travellers_canada_bound_status": tc_s, "travellers_canada_bound_delay_min": tc_d,
            "travellers_us_bound_text": r["Travellers Flow - U.S. bound"] or None,
            "travellers_us_bound_status": tu_s, "travellers_us_bound_delay_min": tu_d,
        })
    stamps = [s["_utc"] for s in stage if s["_utc"]]
    if not stamps:
        raise SystemExit("no 'Last updated' stamp could be read")
    as_of = max(stamps)
    source_as_of = as_of.date().isoformat()
    for s in stage:
        s.pop("_utc")
        s["snapshot_date"] = source_as_of
        s["snapshot_utc"] = iso_utc(as_of)
    write_jsonl_gz(os.path.join(a.stage_dir, "snapshot.jsonl.gz"), stage)
    log("stage written: snapshot %d rows; latest stamp %s UTC" % (len(stage), iso_utc(as_of)))
    us_bound_values = collections.Counter(s["commercial_us_bound_text"] for s in stage)

    # ---- web
    web_rows = []
    for s in stage:
        web_rows.append([None, s["customs_office"], s["canada_place"], s["us_place"], s["us_state"],
                         s["commercial_canada_bound_delay_min"], s["commercial_canada_bound_status"],
                         s["travellers_canada_bound_delay_min"], s["updated_text"], s["updated_utc"]])
    web_rows.sort(key=lambda w: (-(w[5] if w[5] is not None else -1), w[1]))
    for i, w in enumerate(web_rows, 1):
        w[0] = i
    cols = ["rank", "customs_office", "canada_place", "us_place", "us_state", "commercial_canada_bound_delay_min",
            "commercial_canada_bound_status", "travellers_canada_bound_delay_min", "updated_as_published", "updated_utc"]
    n_delay = sum(1 for w in web_rows if w[5])
    note = (
        "Dated snapshot of the CBSA border wait-time file, not a running series: as of %s UTC (latest 'Last "
        "updated' stamp in the file; file Last-Modified %s UTC, read %s UTC). CBSA updates the file within the "
        "hour, so these values age quickly; re-run the fetch to refresh. Rows: all %d Canada-U.S. land crossings "
        "in the file, longest Canada-bound commercial delay first (%d showed a delay of more than 0 minutes). "
        "Delays are minutes for traffic entering Canada, parsed from CBSA's text ('No Delay' = 0); "
        "commercial_canada_bound_status keeps other values as published (e.g. 'Not Applicable' where the "
        "crossing takes no commercial traffic). CBSA does not post U.S.-bound delays in this file (the U.S.-bound "
        "columns were '--' on every row); for U.S.-bound commercial waits see cbp_border_wait_times. updated_as_published "
        "is CBSA's stamp with the zone it prints."
        % (iso_utc(as_of), iso_utc(lm), iso_utc(retrieved_utc), len(web_rows), n_delay))
    web = {"dataset": DATASET, "title": "Canada-bound commercial wait times at Canada-U.S. crossings (CBSA, snapshot)",
           "source_url": PAGE, "retrieved": a.retrieved, "source_as_of": source_as_of,
           "source_as_of_utc": iso_utc(as_of), "note": note, "cols": cols, "rows": web_rows}
    # Not written: CBSA's site terms ask for prior written permission before commercial redistribution, so the portal
    # does not publish these rows (build_db.py PUBLISH_RULES omits the table too). Pass --write-web once permission is on file.
    if a.write_web:
        with open(WEB_PATH, "w") as f:
            json.dump(web, f, separators=(",", ":"), ensure_ascii=False)
        log("web written: %d rows (%d bytes)" % (len(web_rows), os.path.getsize(WEB_PATH)))
    else:
        log("web file not written (CBSA redistribution terms); %d rows staged only" % len(web_rows))

    fl = ("status: 'no delay', 'delay', or the published text when it is neither (e.g. 'Not Applicable'); null "
          "when the source shows '--' or nothing")
    fields = {
        "snapshot_date": "ISO date of source_as_of (UTC date of the latest 'Last updated' stamp in the file)",
        "snapshot_utc": "latest 'Last updated' stamp in the file, UTC",
        "customs_office": "Customs Office as published (CBSA office or crossing name)",
        "location": "Location as published: '<Canadian place>, <province>/<U.S. place>, <state>'",
        "canada_place": "Canadian side of Location, with province", "canada_province": "province code from Location",
        "us_place": "U.S. side of Location, with state", "us_state": "2-letter U.S. state code from Location",
        "updated_text": "Last updated as published, e.g. '2026-12-09 12:58 AST'",
        "updated_local": "Last updated as an ISO local datetime", "updated_zone": "zone abbreviation as printed",
        "updated_utc": "Last updated converted to UTC with the printed zone (applied as printed)",
    }
    for pre, label in (("commercial_canada_bound", "Commercial Flow - Canada bound"),
                       ("commercial_us_bound", "Commercial Flow - U.S. bound"),
                       ("travellers_canada_bound", "Travellers Flow - Canada bound"),
                       ("travellers_us_bound", "Travellers Flow - U.S. bound")):
        fields[pre + "_text"] = "%s as published" % label
        fields[pre + "_status"] = "%s %s" % (label, fl)
        fields[pre + "_delay_min"] = ("%s in minutes: 'No Delay' = 0, '<n> minute(s)' = n; null otherwise" % label)
    prov = {
        "dataset": DATASET,
        "title": TITLE,
        "publisher": "Canada Border Services Agency (CBSA)",
        "source_url": PAGE,
        "sources": [{
            "url": URL, "file": "bwt-eng.csv", "retrieved": a.retrieved, "retrieved_utc": iso_utc(retrieved_utc),
            "bytes": len(body), "sha256": sha, "source_as_of": source_as_of, "source_as_of_utc": iso_utc(as_of),
            "file_last_modified_utc": iso_utc(lm),
            "source_as_of_note": ("Latest 'Last updated' stamp across rows, converted to UTC with the zone CBSA "
                                  "prints. CBSA prints daylight-time abbreviations (CDT, MDT, PDT) for western "
                                  "crossings in December; they are applied as printed, which puts those stamps in "
                                  "line with the eastern ones."),
            "note": ("One GET, %.2f s, %d bytes. CORS: no Access-Control-Allow-Origin header, with or without an "
                     "Origin header on the request (checked 2026-12-09); this run: %s. A browser page on another "
                     "origin cannot read the file directly; a backend fetch can."
                     % (secs, len(body), ("present (%s)" % acao) if acao else "absent")),
        }],
        "licence": ("CBSA website terms (%s): material may be reproduced for personal or public non-commercial "
                    "purposes with attribution and a link to the CBSA original; reproduction for commercial "
                    "redistribution needs prior written permission. Staged here for internal reference with "
                    "attribution to the Canada Border Services Agency." % TERMS),
        "refresh": "Publisher: within the hour (each crossing is restamped at its own time, mostly hourly; the file's Last-Modified changes several times an hour). No history is kept by CBSA; one snapshot per run here.",
        "filters": "Every row of the file is kept (%d crossings)." % len(stage),
        "tables": {"snapshot": {
            "rows_source": len(src), "rows_kept": len(stage),
            "rows_source_note": "data rows in the CSV; U.S.-bound commercial values seen: %s" % json.dumps(dict(us_bound_values)),
            "fields": fields}},
        "web": {"file": "data/public/web/%s.json" % DATASET,
                "rule": "every crossing, ranked by Canada-bound commercial delay (minutes), longest first; crossings without a minute value follow by name."},
        "keys": ["customs_office (CBSA name), us_place / us_state to line up with CBP port names in cbp_border_wait_times"],
        "gaps": [
            "Snapshot only: no history from CBSA. Run on a schedule and keep each snapshot to build a series.",
            "Canada-bound only: the U.S.-bound columns were '--' on every row; U.S.-bound waits come from CBP "
            "(cbp_border_wait_times).",
            "No crossing code: crossings are named, not coded, so matching to CBP ports is by place name.",
            "Commercial reuse terms: CBSA site terms ask for prior written permission for commercial "
            "redistribution; check before showing this outside internal tools.",
        ],
        "person_rule": "Not applicable: crossings and delay values only.",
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
