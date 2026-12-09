#!/usr/bin/env python3
"""freight_flows: state-to-state freight flows by mode (FAF5) and inbound border freight crossings (BTS).
Market context only: no company, person or facility rows.

Sources (both keyless, U.S. public domain)
    FAF5.7.1_State.zip  https://faf.ornl.gov/faf5/data/download_files/FAF5.7.1_State.zip
        Freight Analysis Framework version 5.7.1 (BTS and FHWA, hosted by Oak Ridge National Laboratory),
        state database, mid-range estimates: one CSV (FAF5.7.1_State.csv, about 530 MB unzipped) of
        origin state x destination state x foreign region x mode x SCTG2 commodity x trade type x distance
        band, with tons (thousand tons), value (million 2017 dollars), current value (million current
        dollars, 2018-2024) and ton-miles (million) for 2017 (base year), 2018-2024 (annual estimates) and
        the forecast years 2030, 2035, 2040, 2045, 2050. The zip is streamed to <cache>/raw, hashed, the CSV
        member is read row by row (never extracted) and the zip is deleted afterwards. The code lists
        (state, mode, trade type) come from FAF5_metadata.xlsx inside the same zip.
    Border Crossing Entry Data  https://data.bts.gov/resource/keg4-3bc2.csv  (Socrata, dataset keg4-3bc2)
        Monthly inbound crossings by U.S.-Canada and U.S.-Mexico port of entry (CBP counts, published by BTS).
        Paged with $limit/$offset/$order=:id, filtered server-side to the freight measures (Trucks, Trains)
        for the last 10 calendar years. The legacy /api/views/.../rows.csv export is deprecated (sunset
        2026-12-22), so the /resource/ endpoint is used.

Outputs
    stage  <cache>/stage/freight_flows/faf_state_mode.jsonl.gz    orig state x dest state x trade type x mode x year
    stage  <cache>/stage/freight_flows/faf_state_totals.jsonl.gz  state x mode x year: outbound / inbound / within
    stage  <cache>/stage/freight_flows/border_crossings.jsonl.gz  port state x border x year x measure
    web    data/public/web/freight_flows.json    FAF state totals by mode for the latest estimate year
    prov   data/public/provenance/freight_flows.json

Usage
    python3 data/public/fetch/freight_flows.py [--raw-dir DIR] [--stage-dir DIR] [--retrieved YYYY-MM-DD] [--keep-raw]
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
import xml.etree.ElementTree as ET
import zipfile

DATASET = "freight_flows"
TITLE = "Freight flows: FAF5 state-to-state tons and value by mode, and BTS inbound border freight crossings"
UA = "ATL-public-data/1.0"
HOME = os.path.expanduser("~")
REPO = os.path.abspath(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", ".."))
DEFAULT_RAW = os.path.join(HOME, "ATL", "public-data-cache", "raw", DATASET)
DEFAULT_STAGE = os.path.join(HOME, "ATL", "public-data-cache", "stage", DATASET)
WEB_PATH = os.path.join(REPO, "data", "public", "web", DATASET + ".json")
PROV_PATH = os.path.join(REPO, "data", "public", "provenance", DATASET + ".json")

FAF_VERSION = "FAF5.7.1"
FAF_URL = "https://faf.ornl.gov/faf5/data/download_files/FAF5.7.1_State.zip"
FAF_PAGE = "https://faf.ornl.gov/faf5/"
BORDER_ID = "keg4-3bc2"
BORDER_RESOURCE = "https://data.bts.gov/resource/%s.csv" % BORDER_ID
BORDER_META = "https://data.bts.gov/api/views/%s.json" % BORDER_ID
BORDER_PAGE = "https://data.bts.gov/d/%s" % BORDER_ID

# FAF dms_mode codes kept for the lane table (FAF5_metadata.xlsx, tab Mode).
KEEP_MODES = {1: "truck", 4: "air", 5: "multiple_modes_mail"}
TRADE_TYPES = {1: "domestic", 2: "import", 3: "export"}
BASE_YEAR = 2017
BORDER_MEASURES = ("Trucks", "Trains")
BORDER_YEARS = 10
PAGE = 50000

STATE_CODES = {
    "Alabama": "AL", "Alaska": "AK", "Arizona": "AZ", "Arkansas": "AR", "California": "CA", "Colorado": "CO",
    "Connecticut": "CT", "Delaware": "DE", "Washington DC": "DC", "District of Columbia": "DC", "Florida": "FL",
    "Georgia": "GA", "Hawaii": "HI", "Idaho": "ID", "Illinois": "IL", "Indiana": "IN", "Iowa": "IA",
    "Kansas": "KS", "Kentucky": "KY", "Louisiana": "LA", "Maine": "ME", "Maryland": "MD",
    "Massachusetts": "MA", "Michigan": "MI", "Minnesota": "MN", "Mississippi": "MS", "Missouri": "MO",
    "Montana": "MT", "Nebraska": "NE", "Nevada": "NV", "New Hampshire": "NH", "New Jersey": "NJ",
    "New Mexico": "NM", "New York": "NY", "North Carolina": "NC", "North Dakota": "ND", "Ohio": "OH",
    "Oklahoma": "OK", "Oregon": "OR", "Pennsylvania": "PA", "Rhode Island": "RI", "South Carolina": "SC",
    "South Dakota": "SD", "Tennessee": "TN", "Texas": "TX", "Utah": "UT", "Vermont": "VT", "Virginia": "VA",
    "Washington": "WA", "West Virginia": "WV", "Wisconsin": "WI", "Wyoming": "WY",
}


def log(msg):
    print("[%s] %s" % (DATASET, msg), file=sys.stderr, flush=True)


def http_get(url, timeout=300):
    return urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": UA}), timeout=timeout)


def http_date(s):
    if not s:
        return None
    try:
        return dt.datetime.strptime(s, "%a, %d %b %Y %H:%M:%S %Z").date().isoformat()
    except ValueError:
        return None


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
            return n, h.hexdigest(), http_date(lm)
        except Exception as e:  # noqa: BLE001 - retry any network error
            log("download attempt %d failed for %s: %s" % (attempt, url, e))
            if os.path.exists(dest):
                os.remove(dest)
            if attempt == tries:
                raise
            time.sleep(10 * attempt)


def write_jsonl_gz(path, rows):
    tmp = path + ".tmp"
    with gzip.open(tmp, "wt", encoding="utf-8") as f:
        for r in rows:
            f.write(json.dumps(r, separators=(",", ":"), ensure_ascii=False) + "\n")
    os.replace(tmp, path)


def r3(v):
    return None if v is None else round(v, 3)


# ---------------------------------------------------------------- FAF metadata (xlsx inside the zip)

XNS = "{http://schemas.openxmlformats.org/spreadsheetml/2006/main}"


def xlsx_sheets(data):
    """Return {sheet name: [[cell text, ...], ...]} for a small xlsx given as bytes (standard library only)."""
    z = zipfile.ZipFile(io.BytesIO(data))
    ss = []
    if "xl/sharedStrings.xml" in z.namelist():
        for si in ET.fromstring(z.read("xl/sharedStrings.xml")).findall(XNS + "si"):
            ss.append("".join(t.text or "" for t in si.iter(XNS + "t")))
    wb = ET.fromstring(z.read("xl/workbook.xml"))
    rels = ET.fromstring(z.read("xl/_rels/workbook.xml.rels"))
    target = {r.get("Id"): r.get("Target") for r in rels}
    out = {}
    for sh in wb.iter(XNS + "sheet"):
        rid = sh.get("{http://schemas.openxmlformats.org/officeDocument/2006/relationships}id")
        path = "xl/" + target[rid].lstrip("/").replace("xl/", "", 1)
        rows = []
        for row in ET.fromstring(z.read(path)).iter(XNS + "row"):
            vals = []
            for c in row.findall(XNS + "c"):
                v = c.find(XNS + "v")
                if v is None:
                    is_ = c.find(XNS + "is")
                    vals.append("".join(x.text or "" for x in is_.iter(XNS + "t")) if is_ is not None else "")
                else:
                    vals.append(ss[int(v.text)] if c.get("t") == "s" else v.text)
            rows.append(vals)
        out[sh.get("name")] = rows
    return out


def faf_codes(zpath):
    with zipfile.ZipFile(zpath) as z:
        meta = [n for n in z.namelist() if n.lower().endswith("metadata.xlsx")]
        if not meta:
            raise SystemExit("FAF5_metadata.xlsx not found in zip")
        sheets = xlsx_sheets(z.read(meta[0]))
    states = {}
    for row in sheets["State"][1:]:
        if len(row) >= 2 and row[0].strip():
            states[int(row[0])] = row[1].strip()
    modes = {}
    for row in sheets["Mode"][1:]:
        if len(row) >= 2 and row[0].strip():
            modes[int(row[0])] = row[1].strip()
    trades = {}
    for row in sheets["Trade Type"][1:]:
        if len(row) >= 2 and row[0].strip():
            trades[int(row[0])] = row[1].strip()
    for code in states.values():
        if code not in STATE_CODES:
            raise SystemExit("unknown FAF state name %r" % code)
    return states, modes, trades


# ---------------------------------------------------------------- FAF parse

def parse_faf(zpath, states, modes):
    with zipfile.ZipFile(zpath) as z:
        names = [n for n in z.namelist() if n.lower().endswith(".csv")]
        if len(names) != 1:
            raise SystemExit("expected one .csv in %s, found %s" % (zpath, names))
        member = names[0]
        info = z.getinfo(member)
        member_date = "%04d-%02d-%02d" % info.date_time[:3]
        with z.open(member) as raw:
            rdr = csv.reader(io.TextIOWrapper(raw, encoding="utf-8", newline=""))
            hdr = next(rdr)
            ix = {h: i for i, h in enumerate(hdr)}
            years = sorted({int(h.split("_")[-1]) for h in hdr if h.startswith("tons_")})
            cur_years = sorted({int(h.split("_")[-1]) for h in hdr if h.startswith("current_value_")})
            cols = []
            for y in years:
                cols.append((y, ix["tons_%d" % y], ix["value_%d" % y],
                             ix.get("current_value_%d" % y), ix["tmiles_%d" % y]))
            io_, id_, im, it = ix["dms_origst"], ix["dms_destst"], ix["dms_mode"], ix["trade_type"]
            lanes = {}   # (orig, dest, trade, mode, year) -> [tons, value, curval, tmiles, records]
            tot = {}     # (state, mode or 0, year, dir) -> [tons, value, curval, tmiles]
            n = 0
            mode_rows = {}
            bad = 0
            for row in rdr:
                n += 1
                try:
                    o, d, m, t = int(row[io_]), int(row[id_]), int(row[im]), int(row[it])
                except ValueError:
                    bad += 1
                    continue
                mode_rows[m] = mode_rows.get(m, 0) + 1
                keep = m in KEEP_MODES
                for (y, ci_t, ci_v, ci_c, ci_m) in cols:
                    tons = float(row[ci_t] or 0)
                    val = float(row[ci_v] or 0)
                    cur = float(row[ci_c]) if (ci_c is not None and row[ci_c] != "") else None
                    tm = float(row[ci_m] or 0)
                    for mm in ((m, 0) if keep else (0,)):
                        for key in ((o, mm, y, "out"), (d, mm, y, "in")) + (((o, mm, y, "within"),) if o == d else ()):
                            a = tot.get(key)
                            if a is None:
                                a = tot[key] = [0.0, 0.0, None, 0.0]
                            a[0] += tons
                            a[1] += val
                            if cur is not None:
                                a[2] = (a[2] or 0.0) + cur
                            a[3] += tm
                    if keep:
                        k = (o, d, t, m, y)
                        a = lanes.get(k)
                        if a is None:
                            a = lanes[k] = [0.0, 0.0, None, 0.0, 0]
                        a[0] += tons
                        a[1] += val
                        if cur is not None:
                            a[2] = (a[2] or 0.0) + cur
                        a[3] += tm
                        a[4] += 1
                if n % 500000 == 0:
                    log("FAF rows read: %d" % n)
    if bad:
        log("FAF rows with non-numeric codes skipped: %d" % bad)
    return lanes, tot, n, bad, years, cur_years, member, info.file_size, member_date, mode_rows


def year_type(y, years_cur):
    if y == BASE_YEAR:
        return "base_year"
    if y in years_cur:
        return "annual_estimate"
    return "forecast"


def faf_tables(lanes, tot, states, modes, years, cur_years):
    lane_rows = []
    for (o, d, t, m, y), a in lanes.items():
        if a[0] == 0 and a[1] == 0 and a[3] == 0:
            continue
        on, dn = states.get(o), states.get(d)
        lane_rows.append({
            "orig_state": STATE_CODES.get(on), "orig_state_fips": "%02d" % o, "orig_state_name": on,
            "dest_state": STATE_CODES.get(dn), "dest_state_fips": "%02d" % d, "dest_state_name": dn,
            "trade_type": TRADE_TYPES.get(t, str(t)), "mode_code": m, "mode": KEEP_MODES[m],
            "mode_label": modes.get(m), "year": y, "year_type": year_type(y, cur_years),
            "tons_kt": r3(a[0]), "value_musd_2017usd": r3(a[1]), "value_musd_current": r3(a[2]),
            "tmiles_m": r3(a[3]), "faf_records": a[4], "faf_version": FAF_VERSION,
        })
    lane_rows.sort(key=lambda r: (r["orig_state"] or "", r["dest_state"] or "", r["trade_type"], r["mode_code"], r["year"]))

    tot_rows = []
    keys = sorted({(s, m, y) for (s, m, y, _d) in tot})
    for (s, m, y) in keys:
        out = tot.get((s, m, y, "out")) or [0.0, 0.0, None, 0.0]
        inn = tot.get((s, m, y, "in")) or [0.0, 0.0, None, 0.0]
        wit = tot.get((s, m, y, "within")) or [0.0, 0.0, None, 0.0]
        sn = states.get(s)
        cur = y in cur_years
        tot_rows.append({
            "state": STATE_CODES.get(sn), "state_fips": "%02d" % s, "state_name": sn,
            "mode_code": m if m else None, "mode": KEEP_MODES[m] if m else "all_modes",
            "mode_label": modes.get(m) if m else "All modes (FAF codes 1-8)",
            "year": y, "year_type": year_type(y, cur_years),
            "out_tons_kt": r3(out[0]), "in_tons_kt": r3(inn[0]), "within_tons_kt": r3(wit[0]),
            "out_value_musd_2017usd": r3(out[1]), "in_value_musd_2017usd": r3(inn[1]),
            "within_value_musd_2017usd": r3(wit[1]),
            "out_value_musd_current": r3(out[2] or 0.0) if cur else None,
            "in_value_musd_current": r3(inn[2] or 0.0) if cur else None,
            "within_value_musd_current": r3(wit[2] or 0.0) if cur else None,
            "out_tmiles_m": r3(out[3]), "in_tmiles_m": r3(inn[3]),
            "faf_version": FAF_VERSION,
        })
    tot_rows.sort(key=lambda r: (r["state"] or "", r["mode_code"] or 0, r["year"]))
    return lane_rows, tot_rows


# ---------------------------------------------------------------- Border crossings

def border_fetch(raw_dir, since_year):
    where = "measure in(%s) AND date >= '%d-01-01T00:00:00'" % (
        ",".join("'%s'" % m for m in BORDER_MEASURES), since_year)
    dest = os.path.join(raw_dir, "border_crossing_%s.csv" % BORDER_ID)
    h = hashlib.sha256()
    nbytes = 0
    rows = []
    offset = 0
    last_mod = None
    with open(dest, "wb") as f:
        while True:
            q = urllib.parse.urlencode({"$where": where, "$order": ":id", "$limit": PAGE, "$offset": offset})
            url = BORDER_RESOURCE + "?" + q
            for attempt in range(1, 4):
                try:
                    with http_get(url, timeout=180) as r:
                        body = r.read()
                        last_mod = http_date(r.headers.get("Last-Modified")) or last_mod
                    break
                except Exception as e:  # noqa: BLE001
                    log("border page offset %d attempt %d failed: %s" % (offset, attempt, e))
                    if attempt == 3:
                        raise
                    time.sleep(5 * attempt)
            h.update(body)
            nbytes += len(body)
            f.write(body)
            page = list(csv.DictReader(io.StringIO(body.decode("utf-8"))))
            rows.extend(page)
            log("border page offset %d: %d rows" % (offset, len(page)))
            if len(page) < PAGE:
                break
            offset += PAGE
            time.sleep(0.6)
    return rows, dest, nbytes, h.hexdigest(), last_mod, where


def border_meta():
    try:
        d = json.loads(http_get(BORDER_META, timeout=60).read().decode("utf-8"))
    except Exception as e:  # noqa: BLE001
        log("border metadata read failed: %s" % e)
        return {}
    out = {"name": d.get("name"), "licence": (d.get("license") or {}).get("name"),
           "attribution": d.get("attribution")}
    for k in ("rowsUpdatedAt", "viewLastModified"):
        if d.get(k):
            out[k] = dt.datetime.utcfromtimestamp(d[k]).date().isoformat()
    return out


def border_count(where=None):
    q = {"$select": "count(*)"}
    if where:
        q["$where"] = where
    url = BORDER_RESOURCE.replace(".csv", ".json") + "?" + urllib.parse.urlencode(q)
    d = json.loads(http_get(url, timeout=60).read().decode("utf-8"))
    return int(d[0]["count"])


def border_latest_year():
    q = {"$select": "max(date)"}
    url = BORDER_RESOURCE.replace(".csv", ".json") + "?" + urllib.parse.urlencode(q)
    d = json.loads(http_get(url, timeout=60).read().decode("utf-8"))
    v = list(d[0].values())[0]
    return int(v[:4]), v[:10]


def border_table(rows):
    agg = {}
    unknown_states = set()
    for r in rows:
        st = STATE_CODES.get((r.get("state") or "").strip())
        if not st:
            unknown_states.add(r.get("state"))
            continue
        date = (r.get("date") or "")[:10]
        y, m = int(date[:4]), int(date[5:7])
        k = (st, r.get("border"), y, r.get("measure"))
        a = agg.get(k)
        if a is None:
            a = agg[k] = {"value": 0, "months": set(), "ports": set(), "state_name": r.get("state")}
        try:
            v = float(r.get("value") or 0)
        except ValueError:
            v = 0.0
        a["value"] += v
        a["months"].add(m)
        a["ports"].add(r.get("port_code"))
    out = []
    for (st, border, y, meas), a in agg.items():
        lm = max(a["months"])
        out.append({
            "state": st, "state_name": a["state_name"], "border": border, "year": y,
            "measure": meas.lower(), "measure_label": meas,
            "inbound_crossings": int(a["value"]) if float(a["value"]).is_integer() else a["value"],
            "months_reported": len(a["months"]), "first_month": min(a["months"]), "last_month": lm,
            "ports_reporting": len(a["ports"]),
            "as_of": "%04d-%02d-%02d" % (y, lm, calendar.monthrange(y, lm)[1]),
        })
    out.sort(key=lambda r: (r["state"], r["measure"], r["year"]))
    return out, unknown_states


# ---------------------------------------------------------------- web

def build_web(tot_rows, cur_years, retrieved, source_as_of, border_rows):
    latest = max(cur_years)
    by = {}
    for r in tot_rows:
        if r["year"] == latest:
            by[(r["state"], r["mode"])] = r
    states = sorted({s for (s, _m) in by})
    out = []
    for st in states:
        row = [None, st, by[(st, "all_modes")]["state_name"], latest]
        three_total = 0.0
        for m in ("truck", "air", "multiple_modes_mail"):
            r = by.get((st, m))
            if r is None:
                row += [0.0, 0.0, 0.0, 0.0]
                continue
            row += [round(r["out_tons_kt"], 1), round(r["in_tons_kt"], 1),
                    round(r["out_value_musd_current"], 1), round(r["in_value_musd_current"], 1)]
            three_total += r["out_value_musd_current"] + r["in_value_musd_current"] - r["within_value_musd_current"]
        a = by[(st, "all_modes")]
        all_total = a["out_value_musd_current"] + a["in_value_musd_current"] - a["within_value_musd_current"]
        row += [round(three_total, 1), round(all_total, 1),
                round(100.0 * three_total / all_total, 1) if all_total else None]
        out.append(row)
    out.sort(key=lambda r: (-(r[-3] or 0), r[1]))
    for i, r in enumerate(out, 1):
        r[0] = i
    cols = ["rank", "state", "state_name", "year",
            "truck_out_ktons", "truck_in_ktons", "truck_out_value_musd", "truck_in_value_musd",
            "air_out_ktons", "air_in_ktons", "air_out_value_musd", "air_in_value_musd",
            "multimode_mail_out_ktons", "multimode_mail_in_ktons", "multimode_mail_out_value_musd",
            "multimode_mail_in_value_musd",
            "three_mode_value_musd_calc", "all_modes_value_musd_calc", "three_mode_share_pct_calc"]
    note = (
        "Source: %s state database (BTS and FHWA, hosted by ORNL), mid-range estimates. Rows: the 50 states and "
        "DC for %d, the latest annual estimate year in the release (2017 is the base year; 2030-2050 are "
        "forecasts and are in the stage tables only), ranked by three_mode_value_musd_calc, largest first. "
        "Modes are FAF domestic modes (dms_mode): truck (1), air including truck-air (4), multiple modes and "
        "mail (5). out = freight whose domestic leg starts in the state (for imports: the U.S. entry state), "
        "in = freight whose domestic leg ends in the state (for exports: the U.S. exit state); both include "
        "flows within the state, so out + in double-counts within-state freight. Tons in thousand tons; values "
        "in million current %d dollars (FAF current_value). *_calc fields are derived here: "
        "three_mode_value_musd_calc = out + in - within-state value summed over the three modes (each flow "
        "touching the state counted once); all_modes_value_musd_calc = the same over all eight FAF modes; "
        "three_mode_share_pct_calc = the ratio. FAF figures are modelled estimates, not counts. "
        "source_as_of is the file date of the %s release (zip Last-Modified). Inbound border truck and train "
        "crossings by port state (BTS, last %d years) are in the stage table border_crossings."
        % (FAF_VERSION, latest, latest, FAF_VERSION, BORDER_YEARS)
    )
    return {
        "dataset": DATASET, "title": "Freight by state and mode, %d (FAF5: truck, air, multiple modes and mail)" % latest,
        "source_url": FAF_PAGE, "retrieved": retrieved, "source_as_of": source_as_of, "note": note,
        "cols": cols, "rows": out,
    }, latest


# ---------------------------------------------------------------- main

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--raw-dir", default=DEFAULT_RAW)
    ap.add_argument("--stage-dir", default=DEFAULT_STAGE)
    ap.add_argument("--retrieved", default=dt.date.today().isoformat())
    ap.add_argument("--keep-raw", action="store_true")
    a = ap.parse_args()
    os.makedirs(a.raw_dir, exist_ok=True)
    os.makedirs(a.stage_dir, exist_ok=True)

    # ---- FAF
    zpath = os.path.join(a.raw_dir, os.path.basename(FAF_URL))
    log("downloading %s" % FAF_URL)
    faf_bytes, faf_sha, faf_lm = download(FAF_URL, zpath)
    log("FAF zip: %d bytes sha256 %s last-modified %s" % (faf_bytes, faf_sha, faf_lm))
    states, modes, trades = faf_codes(zpath)
    (lanes, tot, faf_n, faf_bad, years, cur_years, member, member_size, member_date,
     mode_rows) = parse_faf(zpath, states, modes)
    log("FAF rows read: %d; lane keys %d; total keys %d" % (faf_n, len(lanes), len(tot)))
    lane_rows, tot_rows = faf_tables(lanes, tot, states, modes, years, cur_years)
    write_jsonl_gz(os.path.join(a.stage_dir, "faf_state_mode.jsonl.gz"), lane_rows)
    write_jsonl_gz(os.path.join(a.stage_dir, "faf_state_totals.jsonl.gz"), tot_rows)
    log("stage written: faf_state_mode %d rows, faf_state_totals %d rows" % (len(lane_rows), len(tot_rows)))
    kept_src_rows = sum(v for k, v in mode_rows.items() if k in KEEP_MODES)

    # ---- Border crossings
    meta = border_meta()
    total_rows = border_count()
    latest_year, latest_date = border_latest_year()
    since = latest_year - BORDER_YEARS + 1
    brows, bpath, b_bytes, b_sha, b_lm, where = border_fetch(a.raw_dir, since)
    expected = border_count(where)
    if expected != len(brows):
        raise SystemExit("border rows fetched %d != server count %d" % (len(brows), expected))
    border_rows, unknown = border_table(brows)
    if unknown:
        log("border rows with unmapped state skipped: %s" % sorted(map(str, unknown)))
    write_jsonl_gz(os.path.join(a.stage_dir, "border_crossings.jsonl.gz"), border_rows)
    log("stage written: border_crossings %d rows (from %d source rows)" % (len(border_rows), len(brows)))

    # ---- web
    web, web_year = build_web(tot_rows, cur_years, a.retrieved, faf_lm or member_date, border_rows)
    with open(WEB_PATH, "w") as f:
        json.dump(web, f, separators=(",", ":"), ensure_ascii=False)
    log("web written: %d rows (%d bytes)" % (len(web["rows"]), os.path.getsize(WEB_PATH)))

    border_as_of = meta.get("rowsUpdatedAt") or b_lm
    partial = latest_date[5:7] != "12"
    fc_years = [y for y in years if y not in cur_years and y != BASE_YEAR]
    prov = {
        "dataset": DATASET,
        "title": TITLE,
        "publisher": ("Bureau of Transportation Statistics and Federal Highway Administration (FAF5, hosted by Oak Ridge "
                      "National Laboratory); Bureau of Transportation Statistics with U.S. Customs and Border "
                      "Protection counts (border crossings)"),
        "sources": [
            {"url": FAF_URL, "file": os.path.basename(FAF_URL), "retrieved": a.retrieved, "bytes": faf_bytes,
             "sha256": faf_sha, "source_as_of": faf_lm or member_date,
             "source_as_of_note": ("HTTP Last-Modified of the zip (%s); the CSV member %s (%d bytes) is dated %s. "
                                   "%s is the current FAF5 version on the ORNL page; data years %s (base year %d, "
                                   "annual estimates %d-%d, forecasts %s)."
                                   % (faf_lm, member, member_size, member_date, FAF_VERSION,
                                      ", ".join(map(str, years)), BASE_YEAR, min(cur_years), max(cur_years),
                                      ", ".join(map(str, fc_years))))},
            {"url": BORDER_RESOURCE, "file": os.path.basename(bpath), "retrieved": a.retrieved, "bytes": b_bytes,
             "sha256": b_sha, "source_as_of": border_as_of,
             "source_as_of_note": ("Socrata rowsUpdatedAt %s (HTTP Last-Modified %s). Data run through %s (monthly; "
                                   "%d is a partial year). Bytes and sha256 are of the concatenated CSV pages fetched "
                                   "with $where=%s, $order=:id, $limit=%d."
                                   % (meta.get("rowsUpdatedAt"), b_lm, latest_date[:7], latest_year, where, PAGE))},
        ],
        "licence": ("FAF5: U.S. DOT (BTS/FHWA) data product, a U.S. government work in the public domain; the ORNL "
                    "page offers it for free download without terms (https://faf.ornl.gov/faf5/). Border Crossing "
                    "Entry Data: Socrata licence field 'Public Domain', attribution 'U.S. Department of Homeland "
                    "Security, Customs and Border Protection' (%s)." % BORDER_PAGE),
        "refresh": ("FAF5: one release per year or so adds the latest annual estimate year (5.7.1 added 2024; file "
                    "dated 2025-08-07); re-run after a new FAF5.x release (the URL carries the version, update "
                    "FAF_URL). Border crossings: monthly, about two months after the data month (data through "
                    "%s, updated %s)." % (latest_date[:7], border_as_of)),
        "filters": (
            "Market context only; no company, person or facility rows, so the sector NAICS and entity-key filters "
            "do not apply. FAF5: every row of %s is read (streamed from the zip). faf_state_mode keeps the rows "
            "whose domestic mode dms_mode is 1 truck, 4 air (include truck-air) or 5 multiple modes and mail, "
            "summed over commodity (SCTG2), distance band and foreign region/foreign modes, grouped by origin "
            "state (dms_origst) x destination state (dms_destst) x trade type x mode x year, all %d data years; "
            "groups that are zero in every measure are dropped. faf_state_totals sums the same three modes plus "
            "an all_modes row (all eight dms_mode codes) per state x year, as outbound (state is dms_origst), "
            "inbound (state is dms_destst) and within-state (both). Rail, water, pipeline, other/unknown and "
            "no-domestic-mode rows are left out of the lane table by request (they count only in all_modes). "
            "Border crossings: server-side filter measure in (Trucks, Trains) and date from %d-01-01 (the last %d "
            "calendar years up to the latest month published, %s), then summed by port state x border x year x "
            "measure. Passenger, pedestrian, bus and personal-vehicle measures are dropped."
            % (member, len(years), since, BORDER_YEARS, latest_date[:7])),
        "tables": {
            "faf_state_mode": {
                "rows_source": faf_n,
                "rows_kept": len(lane_rows),
                "rows_source_note": ("FAF CSV data rows read (all modes); %d of them have dms_mode 1, 4 or 5 and feed "
                                     "this table; rows by dms_mode: %s; %d rows had non-numeric codes and were skipped"
                                     % (kept_src_rows, json.dumps({str(k): v for k, v in sorted(mode_rows.items())}),
                                        faf_bad)),
                "fields": {
                    "orig_state": "2-letter code of the state where the domestic leg starts (FAF dms_origst; for imports the U.S. entry state)",
                    "orig_state_fips": "FAF/FIPS 2-digit state code (dms_origst)",
                    "orig_state_name": "state name from FAF5_metadata.xlsx, tab State",
                    "dest_state": "2-letter code of the state where the domestic leg ends (FAF dms_destst; for exports the U.S. exit state)",
                    "dest_state_fips": "FAF/FIPS 2-digit state code (dms_destst)",
                    "dest_state_name": "state name from FAF5_metadata.xlsx",
                    "trade_type": "'domestic', 'import' or 'export' (FAF trade_type 1, 2, 3)",
                    "mode_code": "FAF dms_mode code: 1, 4 or 5",
                    "mode": "'truck' (1), 'air' (4, includes truck-air) or 'multiple_modes_mail' (5)",
                    "mode_label": "FAF label for the mode code (FAF5_metadata.xlsx, tab Mode)",
                    "year": "data year (int): 2017 base year, 2018-2024 annual estimates, 2030-2050 forecasts",
                    "year_type": "'base_year', 'annual_estimate' or 'forecast' (mid-range scenario)",
                    "tons_kt": "freight weight, thousand tons (sum of tons_<year>)",
                    "value_musd_2017usd": "freight value, million constant 2017 dollars (sum of value_<year>)",
                    "value_musd_current": "freight value, million current dollars of that year (sum of current_value_<year>); FAF publishes it for 2018-2024 only, null for 2017 and forecasts",
                    "tmiles_m": "ton-miles, million (sum of tmiles_<year>; domestic portion only)",
                    "faf_records": "number of FAF CSV rows (commodity x distance band x foreign region x foreign mode) summed into this row",
                    "faf_version": "FAF release, e.g. FAF5.7.1",
                },
            },
            "faf_state_totals": {
                "rows_source": faf_n,
                "rows_kept": len(tot_rows),
                "rows_source_note": "FAF CSV data rows read; this table holds one row per state x mode (truck, air, multiple_modes_mail, all_modes) x year",
                "fields": {
                    "state": "2-letter state code (50 states and DC)",
                    "state_fips": "FAF/FIPS 2-digit state code",
                    "state_name": "state name from FAF5_metadata.xlsx",
                    "mode_code": "FAF dms_mode code (1, 4, 5); null for all_modes",
                    "mode": "'truck', 'air', 'multiple_modes_mail' or 'all_modes' (all eight FAF domestic mode codes, including rail, water, pipeline, other and no domestic mode)",
                    "mode_label": "FAF label for the mode code",
                    "year": "data year (int)",
                    "year_type": "'base_year', 'annual_estimate' or 'forecast'",
                    "out_tons_kt": "thousand tons whose domestic leg starts in the state (dms_origst = state; includes exports leaving from the state and imports entering through it, and within-state flows)",
                    "in_tons_kt": "thousand tons whose domestic leg ends in the state (dms_destst = state; includes within-state flows)",
                    "within_tons_kt": "thousand tons with origin and destination in the same state (already inside out and in)",
                    "out_value_musd_2017usd": "outbound value, million 2017 dollars",
                    "in_value_musd_2017usd": "inbound value, million 2017 dollars",
                    "within_value_musd_2017usd": "within-state value, million 2017 dollars",
                    "out_value_musd_current": "outbound value, million current dollars (2018-2024 only, else null)",
                    "in_value_musd_current": "inbound value, million current dollars (2018-2024 only, else null)",
                    "within_value_musd_current": "within-state value, million current dollars (2018-2024 only, else null)",
                    "out_tmiles_m": "million ton-miles of flows starting in the state",
                    "in_tmiles_m": "million ton-miles of flows ending in the state",
                    "faf_version": "FAF release",
                },
            },
            "border_crossings": {
                "rows_source": total_rows,
                "rows_kept": len(border_rows),
                "rows_source_note": ("all rows in dataset %s (every measure, port and month since 1996); %d of them "
                                     "match the filter (Trucks or Trains, %d onward) and were fetched and summed into "
                                     "this table" % (BORDER_ID, len(brows), since)),
                "fields": {
                    "state": "2-letter code of the port of entry's state (source state, full name mapped to USPS code)",
                    "state_name": "state name as published",
                    "border": "'US-Canada Border' or 'US-Mexico Border' (source border)",
                    "year": "calendar year (int)",
                    "measure": "'trucks' or 'trains' (source measure, lower case)",
                    "measure_label": "source measure as published: Trucks or Trains",
                    "inbound_crossings": "sum of the monthly inbound counts (source value) over the state's ports and the months reported in the year; trucks = truck crossings, trains = train crossings entering the U.S.",
                    "months_reported": "distinct months with at least one row for this state x measure in the year",
                    "first_month": "first month (1-12) with data in the year",
                    "last_month": "last month (1-12) with data in the year",
                    "ports_reporting": "distinct ports of entry (source port_code) with at least one row in the year",
                    "as_of": "ISO date: last day of last_month in that year",
                },
            },
        },
        "web": {
            "file": "data/public/web/%s.json" % DATASET,
            "rule": ("FAF %d (latest annual estimate year), 50 states and DC, one row per state with outbound and "
                     "inbound thousand tons and million current dollars for truck, air and multiple modes and mail, "
                     "ranked by three_mode_value_musd_calc (out + in - within over the three modes), largest first."
                     % web_year),
        },
        "keys": ["state (2-letter USPS code) and state_fips (FAF/FIPS) on every table; orig_state / dest_state on the lane table",
                 "mode (FAF domestic mode) and year"],
        "gaps": [
            "Border crossings: the current BTS dataset publishes only eight measures (Trucks, Trains, Buses, Bus "
            "Passengers, Personal Vehicles, Personal Vehicle Passengers, Pedestrians, Train Passengers); the "
            "loaded and empty truck container and rail container measures of the older releases are no longer "
            "in it (checked with a $group=measure query on %s), so this table has trucks and trains only." % a.retrieved,
            "Border crossings: %d is a partial year (data through %s); months_reported says how many months each "
            "row covers. Counts are inbound only (CBP does not count outbound crossings)." % (latest_year, latest_date[:7]),
            "FAF5 is a modelled estimate built mainly from the 2017 Commodity Flow Survey and trade data; 2018-2024 "
            "are annual estimates and 2030-2050 are forecasts (mid-range scenario; high and low scenarios are in a "
            "separate file not loaded here).",
            "FAF publishes current-dollar values only for 2018-2024; 2017 and forecast years carry constant 2017 dollars only.",
            "FAF state file is state-level; the FAF-zone (metro) regional file and commodity (SCTG2) detail were not "
            "kept, to keep the tables small (commodity detail can be added from the same zip).",
            "The BTS FAF version page (https://www.bts.gov/faf/versions) answered HTTP 403 to this client, so the "
            "release date is taken from the file's Last-Modified header.",
        ],
        "person_rule": "Not applicable: both sources are aggregates (state, port and lane totals) with no company, person or facility rows.",
        "person_rows_dropped": 0,
        "entity_match": "Not applicable: no company rows; tables join on state (and mode/year).",
        "script": "data/public/fetch/%s.py" % DATASET,
    }
    with open(PROV_PATH, "w") as f:
        json.dump(prov, f, indent=1, ensure_ascii=False)
        f.write("\n")
    log("provenance written")

    if not a.keep_raw:
        for p in (zpath, bpath):
            if os.path.exists(p):
                os.remove(p)
        log("raw files deleted")


if __name__ == "__main__":
    main()
