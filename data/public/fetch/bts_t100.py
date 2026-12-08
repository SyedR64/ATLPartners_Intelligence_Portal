#!/usr/bin/env python3
"""BTS T-100 Segment (All Carriers): airport and airline activity, latest 12 months vs the 12 months before.

Source
    Bureau of Transportation Statistics (US DOT), TranStats table "T-100 Segment (All Carriers)"
    (internal id gnoyr_VQ=FMG). Table page https://www.transtats.bts.gov/Tables.asp?QO_VQ=EEE
    Download form https://www.transtats.bts.gov/DL_SelectFields.aspx?gnoyr_VQ=FMG&QO_fu146_anzr=Nv4+Pn44vr45
    There is no prezip file and no API key. The script GETs the ASP.NET form (cookie jar + hidden
    __VIEWSTATE fields), then POSTs it back with Geography=All, the year, the month and the wanted
    columns ticked. The reply is a zip holding T_T100_SEGMENT_ALL_CARRIER.csv. A text/html reply means
    the month is not published yet (status is 200 either way, so Content-Type and zip magic are checked).

Window
    The latest published month is read from the form's "Latest Available Data" label and confirmed by
    probing (step back month by month until a zip comes back). W1 = the 12 months ending at that month,
    W0 = the same 12 months one year earlier. 24 monthly pulls, 2 s apart, 3 tries each.

Filters
    All carriers (US and foreign) and all segments BTS publishes (BTS does not publish foreign-to-foreign
    segments). Source rows whose measures are all zero (route listed with no activity) are counted in
    rows_source but add nothing and are dropped. airport_month keeps every origin airport, foreign included,
    with its country; the web airport ranking keeps ORIGIN_COUNTRY = US (this includes PR, VI, GU and
    other US territories).

Outputs
    Raw zips      <raw-dir>/<YYYY>_<MM>.zip             (deleted after staging unless --keep-raw)
    Stage tables  <stage-dir>/airport_month.jsonl.gz    origin airport x month
                  <stage-dir>/airport_year.jsonl.gz     origin airport x 12-month window, with YoY on W1 rows
                  <stage-dir>/carrier_year.jsonl.gz     AIRLINE_ID x 12-month window, with YoY on W1 rows
    Provenance    data/public/provenance/bts_t100.json
    Web file      data/public/web/bts_t100.json  (top 300 US airports by W1 departures; all airlines with
                  W1 departures, ranked by departures)

Derived fields (named *_calc): asm_calc = sum(SEATS x DISTANCE), rpm_calc = sum(PASSENGERS x DISTANCE)
over segment rows (SEATS and PASSENGERS are already totals over the row's departures), load_factor_calc =
rpm_calc / asm_calc. YoY percentages are null when the prior-window value is 0 or missing.

Python 3.9 standard library only. Usage:
    python3 data/public/fetch/bts_t100.py [--raw-dir DIR] [--stage-dir DIR] [--latest YYYY-MM]
                                          [--retrieved YYYY-MM-DD] [--keep-raw] [--no-download]
"""
import argparse
import csv
import datetime as dt
import gzip
import hashlib
import html
import http.cookiejar
import io
import json
import os
import re
import sys
import time
import urllib.parse
import urllib.request
import zipfile

DATASET = "bts_t100"
TITLE = "BTS T-100 Segment (All Carriers)"
PUBLISHER = "Bureau of Transportation Statistics, US Department of Transportation"
FORM_URL = "https://www.transtats.bts.gov/DL_SelectFields.aspx?gnoyr_VQ=FMG&QO_fu146_anzr=Nv4+Pn44vr45"
TABLE_URL = "https://www.transtats.bts.gov/Tables.asp?QO_VQ=EEE"
FIELDS_URL = "https://www.transtats.bts.gov/Fields.asp?gnoyr_VQ=FMG"
PROFILE_URL = "https://www.transtats.bts.gov/TableInfo.asp?gnoyr_VQ=FMG&QO_fu146_anzr=Nv4%20Pn44vr45&V0s1_b0yB=D"
UA = "ATL-public-data/1.0"
CSV_NAME = "T_T100_SEGMENT_ALL_CARRIER.csv"
PAUSE_S = 2.0
MONTHS = ["January", "February", "March", "April", "May", "June", "July", "August", "September",
          "October", "November", "December"]

WANTED = [
    "DEPARTURES_SCHEDULED", "DEPARTURES_PERFORMED", "PAYLOAD", "SEATS", "PASSENGERS", "FREIGHT", "MAIL",
    "DISTANCE", "AIR_TIME", "UNIQUE_CARRIER", "AIRLINE_ID", "UNIQUE_CARRIER_NAME", "CARRIER", "CARRIER_NAME",
    "ORIGIN_AIRPORT_ID", "ORIGIN", "ORIGIN_CITY_NAME", "ORIGIN_STATE_ABR", "ORIGIN_COUNTRY",
    "DEST_AIRPORT_ID", "DEST", "DEST_COUNTRY", "AIRCRAFT_CONFIG", "YEAR", "MONTH", "CLASS", "DATA_SOURCE",
]
NUMS = ["DEPARTURES_SCHEDULED", "DEPARTURES_PERFORMED", "PAYLOAD", "SEATS", "PASSENGERS", "FREIGHT", "MAIL",
        "DISTANCE", "AIR_TIME"]

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.abspath(os.path.join(HERE, "..", "..", ".."))
CACHE = os.path.expanduser("~/ATL/public-data-cache")


def log(*a):
    print(*a, file=sys.stderr, flush=True)


# ---------------------------------------------------------------- download

def _opener():
    jar = http.cookiejar.CookieJar()
    op = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(jar))
    op.addheaders = [("User-Agent", UA)]
    return op


def _hidden_inputs(page):
    out = {}
    for tag in re.findall(r"<input[^>]+>", page, re.I):
        if not re.search(r'type="hidden"', tag, re.I):
            continue
        n = re.search(r'name="([^"]*)"', tag)
        v = re.search(r'value="([^"]*)"', tag)
        if n:
            out[n.group(1)] = html.unescape(v.group(1)) if v else ""
    return out


def latest_label(page):
    m = re.search(r"Latest Available Data:\s*([A-Za-z]+)\s+(\d{4})", page)
    if not m:
        return None
    try:
        return int(m.group(2)), MONTHS.index(m.group(1).capitalize()) + 1
    except ValueError:
        return None


def get_form():
    op = _opener()
    with op.open(FORM_URL, timeout=120) as r:
        page = r.read().decode("utf-8", "replace")
    return op, page


def fetch_month(year, month, dest):
    """POST the form for one month. Returns (status, info): status 'zip' (saved to dest) or 'html'."""
    last_err = None
    for attempt in range(3):
        try:
            op, page = get_form()
            form = _hidden_inputs(page)
            form.update({"cboGeography": "All", "cboYear": str(year), "cboPeriod": str(month),
                         "chkDownloadZip": "on", "btnDownload": "Download"})
            for c in WANTED:
                form[c] = "on"
            body = urllib.parse.urlencode(form).encode()
            req = urllib.request.Request(FORM_URL, data=body, method="POST",
                                         headers={"Content-Type": "application/x-www-form-urlencoded",
                                                  "User-Agent": UA, "Referer": FORM_URL})
            with op.open(req, timeout=300) as r:
                ctype = r.headers.get("Content-Type", "")
                disp = r.headers.get("Content-Disposition", "")
                tmp = dest + ".part"
                h = hashlib.sha256()
                n = 0
                first = b""
                with open(tmp, "wb") as f:
                    while True:
                        chunk = r.read(1 << 16)
                        if not chunk:
                            break
                        if not first:
                            first = chunk[:4]
                        h.update(chunk)
                        n += len(chunk)
                        f.write(chunk)
            if "zip" not in ctype.lower() or first[:2] != b"PK":
                os.remove(tmp)
                return "html", {"content_type": ctype}
            os.replace(tmp, dest)
            fname = re.search(r'filename="?([^";]+)', disp)
            return "zip", {"bytes": n, "sha256": h.hexdigest(), "content_type": ctype,
                           "served_name": fname.group(1) if fname else None}
        except Exception as e:  # network hiccup: retry
            last_err = e
            log("  try %d failed for %d-%02d: %s" % (attempt + 1, year, month, e))
            time.sleep(PAUSE_S * (attempt + 2))
    raise RuntimeError("download failed for %d-%02d: %s" % (year, month, last_err))


def zip_ok(path):
    try:
        with zipfile.ZipFile(path) as z:
            return CSV_NAME in z.namelist()
    except Exception:
        return False


def file_meta(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return {"bytes": os.path.getsize(path), "sha256": h.hexdigest()}


def month_add(y, m, k):
    i = y * 12 + (m - 1) + k
    return i // 12, i % 12 + 1


# ---------------------------------------------------------------- aggregation

def fnum(s):
    if s is None or s == "":
        return 0.0
    return float(s)


def pct(cur, prior):
    if prior is None or prior <= 0 or cur is None:
        return None
    return round((cur - prior) / prior * 100.0, 1)


def new_meas():
    return {"departures_performed": 0.0, "departures_scheduled": 0.0, "seats": 0.0, "passengers": 0.0,
            "freight_lbs": 0.0, "mail_lbs": 0.0, "payload_lbs": 0.0, "departures_freighter": 0.0}


def add_meas(d, r):
    d["departures_performed"] += r["DEPARTURES_PERFORMED"]
    d["departures_scheduled"] += r["DEPARTURES_SCHEDULED"]
    d["seats"] += r["SEATS"]
    d["passengers"] += r["PASSENGERS"]
    d["freight_lbs"] += r["FREIGHT"]
    d["mail_lbs"] += r["MAIL"]
    d["payload_lbs"] += r["PAYLOAD"]
    if r["AIRCRAFT_CONFIG"] == "2":  # 2 = freight configuration
        d["departures_freighter"] += r["DEPARTURES_PERFORMED"]


def ints(d):
    return {k: (int(round(v)) if isinstance(v, float) else v) for k, v in d.items()}


def aggregate(months, raw_dir, win_of):
    """Stream every month's CSV once. Returns aggregates and per-month row counts."""
    ap_month = {}   # (airport_id, y, m) -> meas
    ap_attr = {}    # airport_id -> (sortkey, attrs) latest seen
    car = {}        # (airline_id, win) -> meas + calc
    car_attr = {}   # airline_id -> (sortkey, attrs)
    car_codes = {}  # airline_id -> set of UNIQUE_CARRIER
    car_src = {}    # (airline_id, win) -> set of DATA_SOURCE
    counts = {}
    for (y, m) in months:
        path = os.path.join(raw_dir, "%d_%02d.zip" % (y, m))
        n_src = n_zero = n_badkey = 0
        win = win_of[(y, m)]
        sk = y * 100 + m
        with zipfile.ZipFile(path) as z, z.open(CSV_NAME) as fb:
            rd = csv.DictReader(io.TextIOWrapper(fb, encoding="utf-8", errors="replace", newline=""))
            missing = [c for c in WANTED if c not in (rd.fieldnames or [])]
            if missing:
                raise RuntimeError("%s lacks columns %s" % (path, missing))
            for row in rd:
                n_src += 1
                for c in NUMS:
                    row[c] = fnum(row[c])
                if int(row["YEAR"]) != y or int(row["MONTH"]) != m:
                    raise RuntimeError("row month mismatch in %s: %s-%s" % (path, row["YEAR"], row["MONTH"]))
                if not any(row[c] for c in ("DEPARTURES_PERFORMED", "DEPARTURES_SCHEDULED", "SEATS",
                                            "PASSENGERS", "FREIGHT", "MAIL", "PAYLOAD")):
                    n_zero += 1
                    continue
                aid = row["ORIGIN_AIRPORT_ID"].strip()
                lid = row["AIRLINE_ID"].strip()
                if not aid or not lid:
                    n_badkey += 1
                    continue
                # airport x month
                k = (aid, y, m)
                d = ap_month.get(k)
                if d is None:
                    d = ap_month[k] = new_meas()
                add_meas(d, row)
                prev = ap_attr.get(aid)
                if prev is None or prev[0] <= sk:
                    ap_attr[aid] = (sk, {"airport_code": row["ORIGIN"], "city_name": row["ORIGIN_CITY_NAME"],
                                         "state": row["ORIGIN_STATE_ABR"] or None,
                                         "country": row["ORIGIN_COUNTRY"] or None})
                # carrier x window
                kc = (lid, win)
                c = car.get(kc)
                if c is None:
                    c = car[kc] = new_meas()
                    c.update({"asm_calc": 0.0, "rpm_calc": 0.0, "air_time_min": 0.0})
                add_meas(c, row)
                c["asm_calc"] += row["SEATS"] * row["DISTANCE"]
                c["rpm_calc"] += row["PASSENGERS"] * row["DISTANCE"]
                c["air_time_min"] += row["AIR_TIME"]
                prevc = car_attr.get(lid)
                if prevc is None or prevc[0] <= sk:
                    car_attr[lid] = (sk, {"name": row["UNIQUE_CARRIER_NAME"], "unique_carrier": row["UNIQUE_CARRIER"],
                                          "carrier": row["CARRIER"] or None, "carrier_name": row["CARRIER_NAME"]})
                car_codes.setdefault(lid, set()).add(row["UNIQUE_CARRIER"])
                car_src.setdefault(kc, set()).add(row["DATA_SOURCE"])
        counts[(y, m)] = {"rows_source": n_src, "rows_all_zero": n_zero, "rows_missing_key": n_badkey}
        log("  %d-%02d: %d rows, %d all-zero, %d missing key" % (y, m, n_src, n_zero, n_badkey))
    return ap_month, ap_attr, car, car_attr, car_codes, car_src, counts


# ---------------------------------------------------------------- main

def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--raw-dir", default=os.path.join(CACHE, "raw", DATASET))
    ap.add_argument("--stage-dir", default=os.path.join(CACHE, "stage", DATASET))
    ap.add_argument("--repo", default=REPO, help="repo root (for provenance/ and web/ output)")
    ap.add_argument("--latest", help="force the latest month YYYY-MM instead of probing")
    ap.add_argument("--retrieved", default=dt.date.today().isoformat())
    ap.add_argument("--keep-raw", action="store_true", help="do not delete raw zips after staging")
    ap.add_argument("--no-download", action="store_true", help="use only zips already in --raw-dir")
    ap.add_argument("--top-airports", type=int, default=300)
    a = ap.parse_args()
    os.makedirs(a.raw_dir, exist_ok=True)
    os.makedirs(a.stage_dir, exist_ok=True)

    # 1. latest month
    _, page = get_form()
    label = latest_label(page)
    log("form label latest:", label)
    src_meta = {}
    if a.latest:
        ly, lm = map(int, a.latest.split("-"))
    else:
        today = dt.date.today()
        start = month_add(*label, 1) if label else (today.year, today.month)
        cy, cm = start
        found = None
        for _ in range(8):
            dest = os.path.join(a.raw_dir, "%d_%02d.zip" % (cy, cm))
            if zip_ok(dest):
                found = (cy, cm)
                break
            if a.no_download:
                cy, cm = month_add(cy, cm, -1)
                continue
            time.sleep(PAUSE_S)
            st, info = fetch_month(cy, cm, dest)
            log("probe %d-%02d -> %s" % (cy, cm, st))
            if st == "zip":
                src_meta[(cy, cm)] = info
                found = (cy, cm)
                break
            cy, cm = month_add(cy, cm, -1)
        if not found:
            sys.exit("no published month found")
        ly, lm = found
    w1 = [month_add(ly, lm, -k) for k in range(11, -1, -1)]
    w0 = [month_add(y, m, -12) for (y, m) in w1]
    lab = lambda ms: "%d-%02d..%d-%02d" % (ms[0][0], ms[0][1], ms[-1][0], ms[-1][1])
    W1, W0 = lab(w1), lab(w0)
    win_of = {k: W1 for k in w1}
    win_of.update({k: W0 for k in w0})
    months = w0 + w1
    log("windows: prior %s, latest %s" % (W0, W1))

    # 2. download
    for (y, m) in months:
        dest = os.path.join(a.raw_dir, "%d_%02d.zip" % (y, m))
        if zip_ok(dest):
            if (y, m) not in src_meta:
                src_meta[(y, m)] = dict(file_meta(dest), served_name=None, reused=True)
            continue
        if a.no_download:
            sys.exit("missing %s and --no-download set" % dest)
        time.sleep(PAUSE_S)
        st, info = fetch_month(y, m, dest)
        if st != "zip":
            sys.exit("BTS returned HTML (no data) for %d-%02d; stopping" % (y, m))
        src_meta[(y, m)] = info
        log("got %d-%02d: %d bytes" % (y, m, info["bytes"]))

    # 3. aggregate
    ap_month, ap_attr, car, car_attr, car_codes, car_src, counts = aggregate(months, a.raw_dir, win_of)
    rows_source = sum(c["rows_source"] for c in counts.values())
    rows_zero = sum(c["rows_all_zero"] for c in counts.values())
    rows_badkey = sum(c["rows_missing_key"] for c in counts.values())

    # airport_month rows
    am_rows = []
    for (aid, y, m), d in sorted(ap_month.items(), key=lambda kv: (kv[0][0], kv[0][1], kv[0][2])):
        at = ap_attr[aid][1]
        r = {"airport_id": aid, "airport_code": at["airport_code"], "city_name": at["city_name"],
             "state": at["state"], "country": at["country"], "year": y, "month": m,
             "window": win_of[(y, m)]}
        r.update(ints(d))
        am_rows.append(r)

    # airport_year rows
    ay = {}
    for (aid, y, m), d in ap_month.items():
        k = (aid, win_of[(y, m)])
        t = ay.get(k)
        if t is None:
            t = ay[k] = new_meas()
            t["monthly_departures"] = {}
        for f in new_meas():
            t[f] += d[f]
        t["monthly_departures"][(y, m)] = d["departures_performed"]
    MEAS = list(new_meas().keys())
    ay_rows = []
    for (aid, win), t in sorted(ay.items()):
        at = ap_attr[aid][1]
        r = {"airport_id": aid, "airport_code": at["airport_code"], "city_name": at["city_name"],
             "state": at["state"], "country": at["country"], "window": win}
        r.update(ints({f: t[f] for f in MEAS}))
        ms = w1 if win == W1 else w0
        r["months_with_activity"] = sum(1 for k in ms if k in t["monthly_departures"])
        if win == W1:
            p = ay.get((aid, W0))
            for f in ("departures_performed", "seats", "passengers", "freight_lbs", "mail_lbs"):
                r["yoy_%s_pct" % f] = pct(t[f], p[f] if p else None)
        else:
            for f in ("departures_performed", "seats", "passengers", "freight_lbs", "mail_lbs"):
                r["yoy_%s_pct" % f] = None
        ay_rows.append(r)

    # carrier_year rows
    cy_rows = []
    for (lid, win), c in sorted(car.items()):
        at = car_attr[lid][1]
        lf = (c["rpm_calc"] / c["asm_calc"]) if c["asm_calc"] > 0 else None
        srcs = sorted(car_src[(lid, win)])
        r = {"airline_id": lid, "name": at["name"], "unique_carrier": at["unique_carrier"],
             "unique_carriers_all": sorted(car_codes[lid]), "carrier": at["carrier"],
             "carrier_name": at["carrier_name"],
             "carrier_type": ("US" if any(s.endswith("U") for s in srcs) else "") +
                             ("/" if any(s.endswith("U") for s in srcs) and any(s.endswith("F") for s in srcs) else "") +
                             ("foreign" if any(s.endswith("F") for s in srcs) else ""),
             "data_sources": srcs, "window": win}
        r.update(ints({f: c[f] for f in MEAS}))
        r["air_time_min"] = int(round(c["air_time_min"]))
        r["asm_calc"] = int(round(c["asm_calc"]))
        r["rpm_calc"] = int(round(c["rpm_calc"]))
        r["load_factor_calc"] = round(lf, 4) if lf is not None else None
        p = car.get((lid, W0)) if win == W1 else None
        for f in ("departures_performed", "seats", "passengers", "freight_lbs", "asm_calc", "rpm_calc"):
            r["yoy_%s_pct" % f] = pct(c[f], p[f]) if p else None
        if p and p["asm_calc"] > 0 and lf is not None:
            r["load_factor_calc_change_pts"] = round((lf - p["rpm_calc"] / p["asm_calc"]) * 100, 2)
        else:
            r["load_factor_calc_change_pts"] = None
        cy_rows.append(r)

    # 4. stage
    def write_stage(name, rows):
        path = os.path.join(a.stage_dir, name + ".jsonl.gz")
        tmp = path + ".part"
        with gzip.open(tmp, "wt", encoding="utf-8") as f:
            for r in rows:
                f.write(json.dumps(r, ensure_ascii=False, separators=(",", ":")) + "\n")
        os.replace(tmp, path)
        log("stage %s: %d rows" % (path, len(rows)))
        return path
    stage_paths = {"airport_month": write_stage("airport_month", am_rows),
                   "airport_year": write_stage("airport_year", ay_rows),
                   "carrier_year": write_stage("carrier_year", cy_rows)}

    # 5. web file
    us_w1 = [r for r in ay_rows if r["window"] == W1 and r["country"] == "US" and r["departures_performed"] > 0]
    us_w1.sort(key=lambda r: (-r["departures_performed"], r["airport_code"]))
    top = us_w1[:a.top_airports]
    ay_idx = {(r["airport_id"], r["window"]): r for r in ay_rows}
    ap_cols = ["rank", "airport_code", "airport_id", "city_name", "state", "departures", "departures_prior",
               "yoy_departures_pct", "seats", "yoy_seats_pct", "passengers", "yoy_passengers_pct", "freight_lbs",
               "yoy_freight_pct", "departures_freighter", "monthly_departures"]
    ap_rows_web = []
    for i, r in enumerate(top, 1):
        p = ay_idx.get((r["airport_id"], W0))
        mon = [int(round(ap_month[(r["airport_id"], y, m)]["departures_performed"]))
               if (r["airport_id"], y, m) in ap_month else 0 for (y, m) in w1]
        ap_rows_web.append([i, r["airport_code"], r["airport_id"], r["city_name"], r["state"],
                            r["departures_performed"], p["departures_performed"] if p else None,
                            r["yoy_departures_performed_pct"], r["seats"], r["yoy_seats_pct"], r["passengers"],
                            r["yoy_passengers_pct"], r["freight_lbs"], r["yoy_freight_lbs_pct"],
                            r["departures_freighter"], mon])
    al = [r for r in cy_rows if r["window"] == W1 and r["departures_performed"] > 0]
    al.sort(key=lambda r: (-r["departures_performed"], r["name"]))
    cy_idx = {(r["airline_id"], r["window"]): r for r in cy_rows}
    al_cols = ["rank", "airline_id", "name", "carrier", "unique_carrier", "carrier_type", "departures",
               "departures_prior", "yoy_departures_pct", "seats", "yoy_seats_pct", "passengers",
               "yoy_passengers_pct", "freight_lbs", "yoy_freight_pct", "asm_calc", "yoy_asm_calc_pct", "rpm_calc",
               "yoy_rpm_calc_pct", "load_factor_calc", "load_factor_calc_change_pts"]
    al_rows_web = []
    for i, r in enumerate(al, 1):
        p = cy_idx.get((r["airline_id"], W0))
        al_rows_web.append([i, r["airline_id"], r["name"], r["carrier"], r["unique_carrier"], r["carrier_type"],
                            r["departures_performed"], p["departures_performed"] if p else None,
                            r["yoy_departures_performed_pct"], r["seats"], r["yoy_seats_pct"], r["passengers"],
                            r["yoy_passengers_pct"], r["freight_lbs"], r["yoy_freight_lbs_pct"], r["asm_calc"],
                            r["yoy_asm_calc_pct"], r["rpm_calc"], r["yoy_rpm_calc_pct"], r["load_factor_calc"],
                            r["load_factor_calc_change_pts"]])
    as_of = "%s %d" % (MONTHS[lm - 1], ly)
    web = {
        "dataset": DATASET, "title": TITLE, "source_url": TABLE_URL, "retrieved": a.retrieved,
        "source_as_of": "Latest Available Data: %s (BTS TranStats)" % as_of,
        "note": ("Source: BTS T-100 Segment (All Carriers), US and foreign carriers on segments touching the US. "
                 "Latest window %s vs prior window %s. cols/rows = top %d US airports (ORIGIN_COUNTRY=US, "
                 "territories included) ranked by departures performed from the airport in the latest window; "
                 "seats, passengers and freight are carried on those departing segments. monthly_departures = "
                 "12 values, oldest first. tables.airlines = every airline (keyed by DOT AIRLINE_ID) with "
                 "departures in the latest window, ranked by departures; foreign carriers show only their "
                 "US-touching flights. *_calc fields are derived, not BTS-reported: asm_calc = seats x segment "
                 "miles, rpm_calc = passengers x segment miles, load_factor_calc = rpm_calc/asm_calc. YoY in "
                 "percent, null when the prior value is 0 or missing. No airport names in the source: "
                 "city_name is BTS's 'City, ST'." % (W1, W0, a.top_airports)),
        "cols": ap_cols, "rows": ap_rows_web,
        "tables": {"airlines": {"note": "All airlines with departures performed in %s, ranked by departures." % W1,
                                "cols": al_cols, "rows": al_rows_web}},
    }
    web_path = os.path.join(a.repo, "data", "public", "web", DATASET + ".json")
    with open(web_path, "w", encoding="utf-8") as f:
        json.dump(web, f, ensure_ascii=False, separators=(",", ":"))
    log("web %s: %d airports, %d airlines, %d bytes" % (web_path, len(ap_rows_web), len(al_rows_web),
                                                        os.path.getsize(web_path)))

    # 6. provenance
    sources = []
    for (y, m) in months:
        info = src_meta[(y, m)]
        sources.append({"url": FORM_URL, "file": "%d_%02d.zip (%s; POST cboGeography=All cboYear=%d cboPeriod=%d)"
                        % (y, m, info.get("served_name") or CSV_NAME, y, m),
                        "retrieved": a.retrieved, "bytes": info["bytes"], "sha256": info["sha256"],
                        "source_as_of": "Latest Available Data: %s" % as_of,
                        "period": "%d-%02d" % (y, m), "rows": counts[(y, m)]["rows_source"]})
    meas_doc = {
        "departures_performed": "count, sum of DEPARTURES_PERFORMED",
        "departures_scheduled": "count, sum of DEPARTURES_SCHEDULED",
        "seats": "available seats, sum of SEATS (already summed over departures in each source row)",
        "passengers": "non-stop segment passengers, sum of PASSENGERS",
        "freight_lbs": "pounds, sum of FREIGHT (mail not included)",
        "mail_lbs": "pounds, sum of MAIL",
        "payload_lbs": "pounds of available payload, sum of PAYLOAD",
        "departures_freighter": "departures performed by aircraft in freight configuration (AIRCRAFT_CONFIG=2)",
    }
    ap_attr_doc = {
        "airport_id": "ORIGIN_AIRPORT_ID, DOT airport id (stable across code changes)",
        "airport_code": "ORIGIN, 3-letter airport code (latest seen in the pulled months)",
        "city_name": "ORIGIN_CITY_NAME as published ('City, ST'); BTS gives no airport name",
        "state": "ORIGIN_STATE_ABR, 2-letter; null for foreign airports",
        "country": "ORIGIN_COUNTRY, 2-letter (US includes US territories)",
        "window": "12-month window label YYYY-MM..YYYY-MM (%s latest, %s prior)" % (W1, W0),
    }
    yoy_doc = "percent change of the latest window vs the prior window; null on prior-window rows and when the prior value is 0 or missing"
    prov = {
        "dataset": DATASET, "title": TITLE, "publisher": PUBLISHER,
        "sources": sources,
        "source_pages": [TABLE_URL, FIELDS_URL, PROFILE_URL],
        "licence": ("US government work. TranStats pages carry no licence text; the Data.gov entry for the related "
                    "BTS T-100 data says it is 'not protected by any U.S. copyrights' and available for "
                    "'unrestricted public use' (https://catalog.data.gov/dataset/t-100-domestic-market-and-segment-data)."),
        "refresh": "Monthly; BTS publishes each month roughly 10 weeks after it ends. Re-run this script to roll the window.",
        "filters": ("All carriers and all published segments for the 24 months %s and %s (Geography=All). Source rows "
                    "with every measure zero (%d of %d) were dropped; %d rows lacked an airport or airline id and were "
                    "dropped. airport_* tables aggregate by origin airport (departures counted where the flight "
                    "departs) and keep foreign origins with their country; the web airport list keeps "
                    "country US only. carrier_year aggregates by DOT AIRLINE_ID per 12-month window. Foreign-to-"
                    "foreign segments are not published by BTS." % (W0, W1, rows_zero, rows_source, rows_badkey)),
        "tables": {
            "airport_month": {"rows_source": rows_source, "rows_kept": len(am_rows),
                              "fields": dict(ap_attr_doc, year="YEAR", month="MONTH", **meas_doc)},
            "airport_year": {"rows_source": rows_source, "rows_kept": len(ay_rows),
                             "fields": dict(ap_attr_doc, **meas_doc, months_with_activity="months in the window with any activity",
                                            yoy_departures_performed_pct=yoy_doc, yoy_seats_pct=yoy_doc,
                                            yoy_passengers_pct=yoy_doc, yoy_freight_lbs_pct=yoy_doc,
                                            yoy_mail_lbs_pct=yoy_doc)},
            "carrier_year": {"rows_source": rows_source, "rows_kept": len(cy_rows),
                             "fields": dict({
                                 "airline_id": "AIRLINE_ID, DOT airline id (one per operating certificate)",
                                 "name": "UNIQUE_CARRIER_NAME as published (latest seen)",
                                 "unique_carrier": "UNIQUE_CARRIER code (latest seen)",
                                 "unique_carriers_all": "every UNIQUE_CARRIER code seen for this airline_id",
                                 "carrier": "CARRIER, IATA-style code (not unique over time)",
                                 "carrier_name": "CARRIER_NAME as published",
                                 "carrier_type": "US, foreign or US/foreign from DATA_SOURCE (2nd letter U/F)",
                                 "data_sources": "DATA_SOURCE codes seen (DU, DF, IU, IF)",
                                 "window": ap_attr_doc["window"]}, **meas_doc,
                                 air_time_min="minutes, sum of AIR_TIME",
                                 asm_calc="DERIVED: available seat-miles = sum(SEATS x DISTANCE) over segment rows",
                                 rpm_calc="DERIVED: revenue passenger-miles = sum(PASSENGERS x DISTANCE) over segment rows",
                                 load_factor_calc="DERIVED: rpm_calc / asm_calc (0-1); null when asm_calc is 0",
                                 load_factor_calc_change_pts="DERIVED: change in load_factor_calc vs prior window, percentage points",
                                 yoy_departures_performed_pct=yoy_doc, yoy_seats_pct=yoy_doc, yoy_passengers_pct=yoy_doc,
                                 yoy_freight_lbs_pct=yoy_doc, yoy_asm_calc_pct=yoy_doc, yoy_rpm_calc_pct=yoy_doc)},
        },
        "web_file": {"path": "data/public/web/%s.json" % DATASET, "airports_rows": len(ap_rows_web),
                     "airlines_rows": len(al_rows_web)},
        "keys": ["airport_code (IATA/FAA 3-letter)", "airport_id (DOT)", "city_name", "state", "country",
                 "airline_id (DOT)", "unique_carrier", "carrier (IATA)", "name"],
        "gaps": [
            "BTS and DOT web-policy pages (bts.gov/ntl/policies, transportation.gov/web-policies) returned HTTP 403 to "
            "automated clients, so the site's own terms could not be quoted; the licence wording is from Data.gov.",
            "No airport names, coordinates or FAA site ids in T-100: join airport_code/airport_id to an FAA NASR or "
            "airport master dataset.",
            "AIRCRAFT_TYPE is a numeric DOT code and was not decoded (lookup table L_AIRCRAFT_TYPE not pulled); "
            "fleet-type mix is therefore not in this dataset.",
            "ASM, RPM and load factor are derived from seats/passengers x segment distance (*_calc), not BTS-reported "
            "Schedule P or T-2 figures.",
            "Foreign carriers report only US-touching segments; BTS does not publish foreign-to-foreign segments.",
            "Departures are counted at the origin; arrivals at an airport are not in the airport tables.",
            "No prezip/bulk file exists for this table; data comes from the TranStats download form, one month per request.",
        ],
        "script": "data/public/fetch/%s.py" % DATASET,
    }
    prov_path = os.path.join(a.repo, "data", "public", "provenance", DATASET + ".json")
    with open(prov_path, "w", encoding="utf-8") as f:
        json.dump(prov, f, ensure_ascii=False, indent=1)
    log("provenance", prov_path)

    # 7. clean raw (sample folder is left alone)
    if not a.keep_raw:
        for (y, m) in months:
            p = os.path.join(a.raw_dir, "%d_%02d.zip" % (y, m))
            if os.path.exists(p):
                os.remove(p)
        for fn in os.listdir(a.raw_dir):
            if re.match(r"\d{4}_\d{2}\.zip$", fn):  # probe leftovers outside the window
                os.remove(os.path.join(a.raw_dir, fn))
        log("raw zips removed")
    print(json.dumps({"latest": W1, "prior": W0, "rows_source": rows_source, "rows_all_zero": rows_zero,
                      "airport_month": len(am_rows), "airport_year": len(ay_rows), "carrier_year": len(cy_rows),
                      "web_airports": len(ap_rows_web), "web_airlines": len(al_rows_web)}))


if __name__ == "__main__":
    main()
