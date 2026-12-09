#!/usr/bin/env python3
"""census_port_hs6: monthly U.S. trade by port, HS6 commodity and partner country (Census Port HS6 files).
Statistics only: no company, person or facility rows. Writes two datasets, one per direction:

    census_port_hs6_imports_monthly   general imports by port of unlading
    census_port_hs6_exports_monthly   exports by port of export

Sources (all keyless, U.S. Census Bureau, Foreign Trade Division)
    Port HS6 monthly zips  https://www.census.gov/trade/downloads/<YYYY>/Port/im_hs6_m/PORTHS6MM<YYMM>.ZIP (imports)
                           https://www.census.gov/trade/downloads/<YYYY>/Port/ex_hs6_m/PORTHS6XM<YYMM>.ZIP (exports)
        One fixed-width TXT member per zip (about 1.1-1.2 million lines of 230 characters plus CRLF): HS6
        commodity x country x port for one statistical month, with month and year-to-date values (US dollars)
        and shipping weights (kilograms) for all methods, air, vessel and containerised vessel. Record layouts:
        https://www.census.gov/foreign-trade/reference/products/layouts/dporths6i.html (imports) and
        https://www.census.gov/foreign-trade/reference/products/layouts/dporths6e.html (exports). The newest month
        is found by trying YYMM from the current month downward (a month not yet released answers HTTP 404).
        Each zip is streamed to <cache>/raw/<dataset>/, hashed, its member read line by line (never extracted)
        and deleted after the stage files are written.
    Schedule C country list   https://www.census.gov/foreign-trade/schedules/c/country.txt
    Schedule D district/port  https://www.census.gov/foreign-trade/schedules/d/dist.txt (by district) and
                              https://www.census.gov/foreign-trade/schedules/d/dist2.txt (by name; used only for
                              port codes missing from dist.txt)

What is kept (aerospace parts and air cargo focus): every row with HS chapter 88 or heading 8411 at full detail;
all goods aggregated to port; aerospace aggregated to port x HS6. Everything else is aggregated away.

Outputs (for each dataset <ds>)
    stage  <cache>/stage/<ds>/aero_hs6.jsonl.gz    HS 88 / 8411 rows: hs6 x country x port x month
    stage  <cache>/stage/<ds>/port_mode.jsonl.gz   all goods per port x month, by method, with HS 88 / 8411 subtotals
    stage  <cache>/stage/<ds>/aero_port.jsonl.gz   HS 88 / 8411 per port x hs6 x month (countries summed)
    web    data/public/web/<ds>.json               ports ranked by aerospace value in the month, with air share
    prov   data/public/provenance/<ds>.json

Usage
    python3 data/public/fetch/census_port_hs6.py [--direction imports|exports|both] [--month YYYY-MM]
        [--raw-dir DIR] [--stage-root DIR] [--retrieved YYYY-MM-DD] [--keep-raw]
"""
import argparse
import calendar
import collections
import datetime as dt
import gzip
import hashlib
import json
import os
import re
import sys
import time
import urllib.error
import urllib.request
import zipfile

UA = "ATL-public-data/1.0"
HOME = os.path.expanduser("~")
REPO = os.path.abspath(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", ".."))
CACHE = os.path.join(HOME, "ATL", "public-data-cache")
SCRIPT = "data/public/fetch/census_port_hs6.py"

COUNTRY_URL = "https://www.census.gov/foreign-trade/schedules/c/country.txt"
DIST_URL = "https://www.census.gov/foreign-trade/schedules/d/dist.txt"
DIST_NAME_URL = "https://www.census.gov/foreign-trade/schedules/d/dist2.txt"
PORT_PAGE = "https://www.census.gov/foreign-trade/data/dataproducts.html"  # lists the monthly Port HS6 zips
LICENCE_NOTE = ("U.S. Census Bureau data products are U.S. government works in the public domain; Census asks "
                "users to cite the source, e.g. 'Source: U.S. Census Bureau' "
                "(https://www.census.gov/about/policies/citation.html).")

DIRECTIONS = {
    "imports": {
        "dataset": "census_port_hs6_imports_monthly",
        "title": "Census Port HS6 imports, monthly: aerospace (HS 88, 8411) by port and country, and all goods by port",
        "url": "https://www.census.gov/trade/downloads/{yyyy}/Port/im_hs6_m/PORTHS6MM{yymm}.ZIP",
        "layout": "https://www.census.gov/foreign-trade/reference/products/layouts/dporths6i.html",
        "port_role": "port of unlading",
        "value_basis": "general imports, customs value in US dollars",
        "partner_role": "country of origin",
        "flow": "imports",
    },
    "exports": {
        "dataset": "census_port_hs6_exports_monthly",
        "title": "Census Port HS6 exports, monthly: aerospace (HS 88, 8411) by port and country, and all goods by port",
        "url": "https://www.census.gov/trade/downloads/{yyyy}/Port/ex_hs6_m/PORTHS6XM{yymm}.ZIP",
        "layout": "https://www.census.gov/foreign-trade/reference/products/layouts/dporths6e.html",
        "port_role": "port of export",
        "value_basis": "exports (domestic and foreign), f.a.s. value in US dollars",
        "partner_role": "country of destination",
        "flow": "exports",
    },
}

# Fixed-width layout, identical in both record layouts (record length 230; positions are 1-based in the layout).
RECORD_LEN = 230
NUM_FIELDS = ["value_mo", "air_val_mo", "air_swt_mo", "ves_val_mo", "ves_swt_mo", "cnt_val_mo", "cnt_swt_mo",
              "value_yr", "air_val_yr", "air_swt_yr", "ves_val_yr", "ves_swt_yr", "cnt_val_yr", "cnt_swt_yr"]
# Stage names for the 14 numeric fields, same order.
OUT_NUM = ["value_mo_usd", "air_value_mo_usd", "air_weight_mo_kg", "vessel_value_mo_usd", "vessel_weight_mo_kg",
           "cnt_value_mo_usd", "cnt_weight_mo_kg", "value_ytd_usd", "air_value_ytd_usd", "air_weight_ytd_kg",
           "vessel_value_ytd_usd", "vessel_weight_ytd_kg", "cnt_value_ytd_usd", "cnt_weight_ytd_kg"]

# Short labels for the HS headings kept, written here from the Harmonized System heading titles (HS 2022) and,
# for 8800, from the Census Schedule B text of code 8800.00.0000.
HS4_LABEL = {
    "8411": "Turbojets, turbopropellers and other gas turbines, and parts (includes non-aircraft gas turbines)",
    "8800": "Civil aircraft, engines, equipment and parts (Census code 8800.00.0000, exports only)",
    "8801": "Balloons, dirigibles, gliders and other non-powered aircraft",
    "8802": "Powered aircraft (helicopters, aeroplanes), spacecraft and launch vehicles",
    "8804": "Parachutes and rotochutes, and parts",
    "8805": "Aircraft launching gear, deck arrestors, ground flying trainers, and parts",
    "8806": "Unmanned aircraft",
    "8807": "Parts of aircraft, unmanned aircraft and non-powered aircraft (heading 8807)",
}

US_STATES = set("AL AK AZ AR CA CO CT DE DC FL GA HI ID IL IN IA KS KY LA ME MD MA MI MN MS MO MT NE NV NH NJ NM NY NC "
                "ND OH OK OR PA RI SC SD TN TX UT VT VA WA WV WI WY PR VI GU AS MP".split())
SPECIAL_DISTRICTS = {"60", "70", "80"}  # vessels under own power, low-valued estimates, mail (exports)
WEB_MAX_ROWS = 500
PROBE_MONTHS = 24


def log(msg):
    print("[census_port_hs6] %s" % msg, file=sys.stderr, flush=True)


def http_date(s):
    if not s:
        return None
    try:
        return dt.datetime.strptime(s, "%a, %d %b %Y %H:%M:%S %Z").date().isoformat()
    except ValueError:
        return None


def http_open(url, method="GET", timeout=300, tries=4):
    """Open url; retry on 429/5xx and network errors. Returns the response, or None on HTTP 404."""
    for attempt in range(1, tries + 1):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": UA}, method=method)
            return urllib.request.urlopen(req, timeout=timeout)
        except urllib.error.HTTPError as e:
            if e.code == 404:
                return None
            if e.code != 429 and e.code < 500:
                raise
            log("HTTP %d for %s (attempt %d)" % (e.code, url, attempt))
            err = e
        except (urllib.error.URLError, OSError) as e:
            log("network error for %s (attempt %d): %s" % (url, attempt, e))
            err = e
        if attempt == tries:
            raise err
        time.sleep(10 * attempt)


def fetch_small(url):
    """GET a small text file; return (bytes, sha256, last_modified)."""
    r = http_open(url, timeout=120)
    if r is None:
        raise IOError("HTTP 404 for %s" % url)
    with r:
        data = r.read()
        lm = http_date(r.headers.get("Last-Modified"))
    time.sleep(1)
    return data, hashlib.sha256(data).hexdigest(), lm


def download(url, dest, tries=3):
    """Stream url to dest; return (bytes, sha256, last_modified_iso_date)."""
    for attempt in range(1, tries + 1):
        try:
            h = hashlib.sha256()
            n = 0
            r = http_open(url)
            if r is None:
                raise IOError("HTTP 404 for %s" % url)
            with r, open(dest, "wb") as f:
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


def month_url(direction, y, m):
    return DIRECTIONS[direction]["url"].format(yyyy="%04d" % y, yymm="%02d%02d" % (y % 100, m))


def find_latest_month(direction, today):
    """Try YYMM from the current month downward; return (year, month, url, tried) for the first that exists."""
    y, m = today.year, today.month
    tried = []
    for _ in range(PROBE_MONTHS):
        url = month_url(direction, y, m)
        r = http_open(url, method="HEAD", timeout=60)
        time.sleep(1)
        if r is not None:
            r.close()
            return y, m, url, tried
        tried.append("%04d-%02d" % (y, m))
        m -= 1
        if m == 0:
            y, m = y - 1, 12
    raise SystemExit("no %s Port HS6 file found in the last %d months" % (direction, PROBE_MONTHS))


# ---------------------------------------------------------------- code lists

def parse_countries(text):
    """Schedule C: 'code | name | ISO' lines -> {code: (name, iso)}."""
    out = {}
    produced = None
    for line in text.splitlines():
        m = re.search(r"Produced:\s*([0-9A-Z]+)", line)
        if m and not produced:
            produced = m.group(1)
        p = [x.strip() for x in line.split("|")]
        if len(p) == 3 and re.fullmatch(r"\d{4}", p[0]):
            out[p[0]] = (p[1], p[2] or None)
    return out, produced


def parse_districts(text):
    """Schedule D by district: district header lines 'DD | | name' and port lines ' | PPPP | name'."""
    dists, ports = {}, {}
    produced = None
    for line in text.splitlines():
        m = re.search(r"Produced\s*:?\s*([0-9A-Z]+)\]", line)
        if m and not produced:
            produced = m.group(1)
        p = [x.strip() for x in line.split("|")]
        if len(p) != 3:
            continue
        if re.fullmatch(r"\d\d", p[0]) and not p[1]:
            dists[p[0]] = p[2]
        elif not p[0] and re.fullmatch(r"\d{4}", p[1]):
            ports[p[1]] = p[2]
    return dists, ports, produced


def parse_port_names(text):
    """Schedule D by name: 'name | code | Port|District' -> {port code: name}."""
    out = {}
    for line in text.splitlines():
        p = [x.strip() for x in line.split("|")]
        if len(p) == 3 and p[2] == "Port" and re.fullmatch(r"\d{4}", p[1]):
            out[p[1]] = p[0]
    return out


def state_of(name):
    if not name:
        return None
    hits = re.findall(r"[,.]\s*([A-Z]{2})\b", name)
    for h in reversed(hits):
        if h in US_STATES:
            return h
    return None


class Codes(object):
    def __init__(self, countries, dists, ports, ports_by_name):
        self.countries, self.dists, self.ports, self.ports_by_name = countries, dists, ports, ports_by_name
        self._port = {}
        self.unlisted_ports = collections.Counter()
        self.unlisted_countries = collections.Counter()

    def port(self, code):
        """Return dict with port_name (Schedule D or None), port_label, district, state, port_listed, name_source."""
        if code in self._port:
            return self._port[code]
        d = code[:2]
        dname = self.dists.get(d)
        name, src = self.ports.get(code), "schedule_d_by_district"
        if name is None and code in self.ports_by_name:
            name, src = self.ports_by_name[code], "schedule_d_by_name"
        if name is not None:
            label = name
        elif d in SPECIAL_DISTRICTS and dname:
            label, src = dname, "district_name"
        elif dname:
            label, src = "Other port, %s district" % dname, "district_name"
        else:
            label, src = "Unlisted port", None
        st = None
        if d not in SPECIAL_DISTRICTS:
            st = state_of(name) or state_of(dname)
        info = {"port_name": name, "port_label": label, "district_code": d, "district_name": dname, "state": st,
                "port_listed": name is not None, "port_name_source": src}
        self._port[code] = info
        return info

    def country(self, code):
        c = self.countries.get(code)
        if c is None:
            self.unlisted_countries[code] += 1
            return None, None
        return c


# ---------------------------------------------------------------- parse one month file

def is_aero(hs6):
    return hs6[:2] == "88" or hs6[:4] == "8411"


def parse_month(zpath, codes, year, month):
    with zipfile.ZipFile(zpath) as z:
        members = [i for i in z.infolist() if i.filename.upper().endswith(".TXT")]
        if len(members) != 1:
            raise SystemExit("expected one .TXT member in %s, found %s" % (zpath, [i.filename for i in members]))
        info = members[0]
        member = {"name": info.filename, "bytes": info.file_size, "date": "%04d-%02d-%02d" % info.date_time[:3]}
        ym = "%04d%02d" % (year, month)
        n = 0
        bad_len = 0
        other_ym = collections.Counter()
        checks = collections.Counter()
        grand = [0] * 14
        ports = {}
        aero_rows = []
        aero_port = {}
        hs4_rows = collections.Counter()
        with z.open(info) as f:
            for line in f:
                n += 1
                rec = line.rstrip(b"\r\n")
                if len(rec) != RECORD_LEN:
                    bad_len += 1
                    continue
                s = rec.decode("ascii")
                hs6, cty, port, yy, mm = s[0:6], s[6:10], s[10:14], s[14:18], s[18:20]
                if yy + mm != ym:
                    other_ym[yy + mm] += 1
                    continue
                v = [int(s[20 + 15 * i:35 + 15 * i]) for i in range(14)]
                # consistency checks (counted, not enforced)
                if v[1] + v[3] > v[0]:
                    checks["air_plus_vessel_gt_total_mo"] += 1
                if v[5] > v[3]:
                    checks["containerised_gt_vessel_mo"] += 1
                if v[0] > v[7]:
                    checks["month_gt_ytd"] += 1
                if v[0] == 0 and v[7] > 0:
                    checks["rows_month_zero_ytd_positive"] += 1
                for i in range(14):
                    grand[i] += v[i]
                p = ports.get(port)
                if p is None:
                    p = ports[port] = {"rows": 0, "v": [0] * 14, "ch88": [0] * 4, "h8411": [0] * 4, "ctys": set()}
                p["rows"] += 1
                pv = p["v"]
                for i in range(14):
                    pv[i] += v[i]
                p["ctys"].add(cty)
                if not is_aero(hs6):
                    continue
                hs4 = hs6[:4]
                hs4_rows[hs4] += 1
                sub = p["ch88"] if hs6[:2] == "88" else p["h8411"]
                sub[0] += v[0]
                sub[1] += v[1]
                sub[2] += v[7]
                sub[3] += v[8]
                pi = codes.port(port)
                cname, ciso = codes.country(cty)
                row = {"period": "%04d-%02d" % (year, month), "year": year, "month": month,
                       "as_of": month_end(year, month), "hs6": hs6, "hs4": hs4, "hs_chapter": hs6[:2],
                       "hs4_label": HS4_LABEL.get(hs4), "port_code": port, "port_name": pi["port_name"],
                       "port_label": pi["port_label"], "district_code": pi["district_code"],
                       "district_name": pi["district_name"], "state": pi["state"], "cty_code": cty,
                       "country": cname, "country_iso": ciso}
                for i, k in enumerate(OUT_NUM):
                    row[k] = v[i]
                row["other_value_mo_usd_calc"] = v[0] - v[1] - v[3]
                row["other_value_ytd_usd_calc"] = v[7] - v[8] - v[10]
                aero_rows.append(row)
                key = (port, hs6)
                ap = aero_port.get(key)
                if ap is None:
                    ap = aero_port[key] = {"v": [0] * 14, "ctys": set(), "ctys_mo": set(), "rows": 0}
                ap["rows"] += 1
                for i in range(14):
                    ap["v"][i] += v[i]
                ap["ctys"].add(cty)
                if v[0] > 0:
                    ap["ctys_mo"].add(cty)
    if bad_len:
        raise SystemExit("%d lines in %s are not %d characters long" % (bad_len, zpath, RECORD_LEN))
    if other_ym:
        raise SystemExit("rows for another month in %s: %s" % (zpath, dict(other_ym)))
    return {"member": member, "lines": n, "checks": checks, "grand": grand, "ports": ports,
            "aero_rows": aero_rows, "aero_port": aero_port, "hs4_rows": hs4_rows}


def month_end(y, m):
    return "%04d-%02d-%02d" % (y, m, calendar.monthrange(y, m)[1])


def pct(a, b, nd=1):
    if a is None or not b:
        return None
    return round(100.0 * a / b, nd)


def build_tables(parsed, codes, year, month):
    period, as_of = "%04d-%02d" % (year, month), month_end(year, month)
    port_rows = []
    for code, p in parsed["ports"].items():
        pi = codes.port(code)
        v = p["v"]
        r = {"period": period, "year": year, "month": month, "as_of": as_of, "port_code": code,
             "port_name": pi["port_name"], "port_label": pi["port_label"], "port_listed": pi["port_listed"],
             "district_code": pi["district_code"], "district_name": pi["district_name"], "state": pi["state"],
             "source_rows": p["rows"], "countries": len(p["ctys"])}
        for i, k in enumerate(OUT_NUM):
            r[k] = v[i]
        r["other_value_mo_usd_calc"] = v[0] - v[1] - v[3]
        r["other_value_ytd_usd_calc"] = v[7] - v[8] - v[10]
        r["air_share_mo_pct_calc"] = pct(v[1], v[0])
        c, h = p["ch88"], p["h8411"]
        r.update({"ch88_value_mo_usd": c[0], "ch88_air_value_mo_usd": c[1], "ch88_value_ytd_usd": c[2],
                  "ch88_air_value_ytd_usd": c[3], "hs8411_value_mo_usd": h[0], "hs8411_air_value_mo_usd": h[1],
                  "hs8411_value_ytd_usd": h[2], "hs8411_air_value_ytd_usd": h[3]})
        port_rows.append(r)
        if pi["port_name"] is None:
            codes.unlisted_ports[code] += p["rows"]
    port_rows.sort(key=lambda r: (-r["value_mo_usd"], r["port_code"]))

    ap_rows = []
    for (code, hs6), ap in parsed["aero_port"].items():
        pi = codes.port(code)
        v = ap["v"]
        r = {"period": period, "year": year, "month": month, "as_of": as_of, "port_code": code,
             "port_name": pi["port_name"], "port_label": pi["port_label"], "district_code": pi["district_code"],
             "district_name": pi["district_name"], "state": pi["state"], "hs6": hs6, "hs4": hs6[:4],
             "hs_chapter": hs6[:2], "hs4_label": HS4_LABEL.get(hs6[:4]), "source_rows": ap["rows"],
             "countries": len(ap["ctys"]), "countries_mo": len(ap["ctys_mo"])}
        for i, k in enumerate(OUT_NUM):
            r[k] = v[i]
        r["other_value_mo_usd_calc"] = v[0] - v[1] - v[3]
        r["air_share_mo_pct_calc"] = pct(v[1], v[0])
        ap_rows.append(r)
    ap_rows.sort(key=lambda r: (r["port_code"], r["hs6"]))
    aero_rows = sorted(parsed["aero_rows"], key=lambda r: (r["hs6"], r["port_code"], r["cty_code"]))
    return port_rows, ap_rows, aero_rows


def write_jsonl_gz(path, rows):
    tmp = path + ".tmp"
    with gzip.open(tmp, "wt", encoding="utf-8") as f:
        for r in rows:
            f.write(json.dumps(r, separators=(",", ":"), ensure_ascii=False) + "\n")
    os.replace(tmp, path)


# ---------------------------------------------------------------- web

WEB_COLS = ["rank", "port", "state", "district", "month", "aero_value_usd", "aero_air_value_usd",
            "air_share_pct_calc", "aero_vessel_value_usd", "aero_other_value_usd_calc", "ch88_value_usd",
            "hs8411_value_usd", "aero_value_ytd_usd", "top_partner_country", "top_partner_share_pct_calc",
            "partner_countries", "all_goods_value_usd", "all_goods_air_value_usd", "all_goods_air_share_pct_calc",
            "aero_share_of_port_pct_calc"]


def build_web(cfg, port_rows, aero_rows, year, month, retrieved, source_as_of, as_of_note):
    period = "%04d-%02d" % (year, month)
    by_port = {}
    for r in aero_rows:
        a = by_port.get(r["port_code"])
        if a is None:
            a = by_port[r["port_code"]] = {"v": 0, "air": 0, "ves": 0, "ytd": 0, "cty": collections.Counter()}
        a["v"] += r["value_mo_usd"]
        a["air"] += r["air_value_mo_usd"]
        a["ves"] += r["vessel_value_mo_usd"]
        a["ytd"] += r["value_ytd_usd"]
        if r["value_mo_usd"] > 0:
            a["cty"][r["country"] or "Unlisted country"] += r["value_mo_usd"]
    pr = {r["port_code"]: r for r in port_rows}
    ranked = sorted((c for c in by_port if by_port[c]["v"] > 0), key=lambda c: (-by_port[c]["v"], c))
    total_ports = len(ranked)
    us_aero = sum(by_port[c]["v"] for c in by_port)
    us_air = sum(by_port[c]["air"] for c in by_port)
    rows = []
    for i, c in enumerate(ranked[:WEB_MAX_ROWS], 1):
        a, p = by_port[c], pr[c]
        top = a["cty"].most_common(1)[0] if a["cty"] else (None, 0)
        rows.append([
            i, p["port_label"], p["state"], p["district_name"], period, a["v"], a["air"], pct(a["air"], a["v"]),
            a["ves"], a["v"] - a["air"] - a["ves"], p["ch88_value_mo_usd"], p["hs8411_value_mo_usd"], a["ytd"],
            top[0], pct(top[1], a["v"]), len(a["cty"]), p["value_mo_usd"], p["air_value_mo_usd"],
            pct(p["air_value_mo_usd"], p["value_mo_usd"]), pct(a["v"], p["value_mo_usd"], 2),
        ])
    label = dt.date(year, month, 1).strftime("%B %Y")
    flow = cfg["flow"]
    note = (
        "Source: U.S. Census Bureau Port HS6 %s file for %s (%s). Rows: every port with "
        "aerospace %s in the month (HS chapter 88 aircraft, spacecraft and parts, plus HS heading 8411 turbojets, "
        "turbopropellers and other gas turbines and parts), ranked by aerospace value, largest first (%d ports%s). "
        "U.S. aerospace %s in the month: %d US dollars, %.1f%% by air. port is the Census Schedule D name of the "
        "%s as published (a port missing from Schedule D shows as its district); state is taken from that name "
        "(else the district name); district is the Census customs district. Rows from Census districts 60 (vessels "
        "under their own power), 70 (low-value and late-receipt estimates) and 80 (export mail) are Census "
        "categories, not ports, and have no state. *_calc fields are derived here, not Census-reported: "
        "air_share_pct_calc = aerospace air value / aerospace value; aero_other_value_usd_calc = aerospace value "
        "minus air minus vessel (truck, rail, mail and other or unknown methods); top_partner_share_pct_calc = "
        "the largest partner country's share of the port's aerospace value (partner = %s); "
        "all_goods_air_share_pct_calc = air value / total value for all goods at the port; "
        "aero_share_of_port_pct_calc = aerospace value / all goods value. aero_value_ytd_usd is the Census "
        "year-to-date value (January to %s). Heading 8411 includes non-aircraft gas turbines.%s "
        "source_as_of: data month %s, written as its last day per the contract; %s"
        % (flow, label, cfg["value_basis"], flow, total_ports,
           "" if total_ports <= WEB_MAX_ROWS else ", top %d shown" % WEB_MAX_ROWS,
           flow, us_aero, pct(us_air, us_aero) or 0.0, cfg["port_role"], cfg["partner_role"], label,
           (" Exports of civil aircraft, engines, equipment and parts are mostly reported under Census code "
            "8800.00.0000 (HS6 880000), so export heading 8411 is mainly non-civil and non-aircraft turbines."
            if flow == "exports" else ""),
           label, as_of_note)
    )
    web = {"dataset": cfg["dataset"],
           "title": "Aerospace %s by port, %s (Census Port HS6)" % (flow, label),
           "source_url": PORT_PAGE, "retrieved": retrieved, "source_as_of": source_as_of, "note": note,
           "cols": WEB_COLS, "rows": rows}
    return web, total_ports, us_aero, us_air


# ---------------------------------------------------------------- provenance

def field_docs(cfg):
    vb = cfg["value_basis"]
    num = {
        "value_mo_usd": "total value in the month, all methods of transport (%s; layout value_mo)" % vb,
        "air_value_mo_usd": "value shipped by air in the month (layout air_val_mo)",
        "air_weight_mo_kg": "shipping weight of air shipments in the month, kilograms (layout air_swt_mo)",
        "vessel_value_mo_usd": "value shipped by vessel in the month (layout ves_val_mo)",
        "vessel_weight_mo_kg": "shipping weight of vessel shipments in the month, kilograms (layout ves_swt_mo)",
        "cnt_value_mo_usd": "containerised vessel value in the month, a subset of vessel value (layout cnt_val_mo)",
        "cnt_weight_mo_kg": "containerised vessel shipping weight in the month, kilograms (layout cnt_swt_mo)",
        "value_ytd_usd": "year-to-date total value, January through the data month (layout value_yr)",
        "air_value_ytd_usd": "year-to-date air value (layout air_val_yr)",
        "air_weight_ytd_kg": "year-to-date air shipping weight, kilograms (layout air_swt_yr)",
        "vessel_value_ytd_usd": "year-to-date vessel value (layout ves_val_yr)",
        "vessel_weight_ytd_kg": "year-to-date vessel shipping weight, kilograms (layout ves_swt_yr)",
        "cnt_value_ytd_usd": "year-to-date containerised vessel value (layout cnt_val_yr)",
        "cnt_weight_ytd_kg": "year-to-date containerised vessel shipping weight, kilograms (layout cnt_swt_yr)",
        "other_value_mo_usd_calc": "derived: value_mo_usd - air_value_mo_usd - vessel_value_mo_usd (truck, rail, pipeline, mail and other or unknown methods)",
        "other_value_ytd_usd_calc": "derived: value_ytd_usd - air_value_ytd_usd - vessel_value_ytd_usd",
    }
    common = {
        "period": "data month, YYYY-MM (layout year and month)",
        "year": "statistical year (layout positions 15-18)",
        "month": "statistical month 1-12 (layout positions 19-20)",
        "as_of": "ISO date: last day of the data month",
        "port_code": "4-digit Census port code, district + port (layout port_code, positions 11-14; %s)" % cfg["port_role"],
        "port_name": "port name as published in Census Schedule D (dist.txt, or dist2.txt for codes missing there); null when the code is in neither list",
        "port_label": "port_name, or for an unlisted code 'Other port, <district name> district' (the district name alone for the special districts 60, 70, 80)",
        "district_code": "2-digit Census customs district (first two digits of port_code)",
        "district_name": "district name from Schedule D (dist.txt)",
        "state": "2-letter state or territory code read from the end of the port name (else the district name); null for the special districts 60 vessels under own power, 70 low-valued estimates, 80 mail, and for names with no single state (e.g. district 59 NORFOLK/MOBILE/CHARLESTON)",
    }
    hs = {
        "hs6": "6-digit commodity code (layout commodity, positions 1-6): HTSUSA for imports, Schedule B for exports, both Harmonized System based",
        "hs4": "first four digits of hs6 (HS heading)",
        "hs_chapter": "first two digits of hs6: '88' or '84'",
        "hs4_label": "short heading label written here from the HS 2022 heading title (8800: Census Schedule B text); not a Census field",
    }
    aero_hs6 = dict(common)
    aero_hs6.update(hs)
    aero_hs6.update({
        "cty_code": "4-digit Census Schedule C country code (layout cty_code, positions 7-10; %s)" % cfg["partner_role"],
        "country": "country name from Schedule C (country.txt)",
        "country_iso": "ISO 3166 alpha-2 code from Schedule C",
    })
    aero_hs6.update(num)
    port_mode = dict(common)
    port_mode.update({
        "port_listed": "true when the port code is in Schedule D",
        "source_rows": "source lines (hs6 x country) summed into this row",
        "countries": "distinct partner countries with a line at this port (month or year-to-date value)",
    })
    port_mode.update(num)
    port_mode.update({
        "air_share_mo_pct_calc": "derived: 100 x air_value_mo_usd / value_mo_usd (null when value is 0)",
        "ch88_value_mo_usd": "HS chapter 88 (aircraft, spacecraft and parts) value in the month",
        "ch88_air_value_mo_usd": "HS chapter 88 air value in the month",
        "ch88_value_ytd_usd": "HS chapter 88 year-to-date value",
        "ch88_air_value_ytd_usd": "HS chapter 88 year-to-date air value",
        "hs8411_value_mo_usd": "HS heading 8411 (turbojets, turbopropellers, other gas turbines and parts) value in the month",
        "hs8411_air_value_mo_usd": "HS heading 8411 air value in the month",
        "hs8411_value_ytd_usd": "HS heading 8411 year-to-date value",
        "hs8411_air_value_ytd_usd": "HS heading 8411 year-to-date air value",
    })
    aero_port = dict(common)
    aero_port.update(hs)
    aero_port.update({
        "source_rows": "source lines (countries) summed into this row",
        "countries": "distinct partner countries with a line (month or year-to-date value)",
        "countries_mo": "distinct partner countries with value in the month",
    })
    aero_port.update({k: v for k, v in num.items() if k != "other_value_ytd_usd_calc"})
    aero_port["air_share_mo_pct_calc"] = "derived: 100 x air_value_mo_usd / value_mo_usd (null when value is 0)"
    return aero_hs6, port_mode, aero_port


def build_prov(cfg, a, year, month, zsrc, code_srcs, parsed, tables, web_info, codes, tried):
    port_rows, ap_rows, aero_rows = tables
    total_ports, us_aero, us_air = web_info
    label = dt.date(year, month, 1).strftime("%B %Y")
    flow = cfg["flow"]
    g = parsed["grand"]
    aero_hs6_f, port_mode_f, aero_port_f = field_docs(cfg)
    unlisted = sorted(codes.unlisted_ports)
    unlisted_val = {c: next(r["value_mo_usd"] for r in port_rows if r["port_code"] == c) for c in unlisted}
    hs4_rows = dict(sorted(parsed["hs4_rows"].items()))
    checks = dict(sorted(parsed["checks"].items()))
    for k in ("air_plus_vessel_gt_total_mo", "containerised_gt_vessel_mo", "month_gt_ytd"):
        checks.setdefault(k, 0)
    sources = [zsrc] + code_srcs
    gaps = [
        "Statistics only: Census trade files carry no company, shipper or consignee names (Census confidentiality "
        "rules), so no row names a business; the finest unit is HS6 x country x port x month.",
        "Census does not flag withheld or combined cells in this file; any detail Census held back to avoid "
        "disclosing a single trader is not visible here. Census estimates for low-valued shipments and for late "
        "Canadian receipts are reported under district 70 (for example LOW VALUE, CANADIAN LATE RECEIPTS "
        "ESTIMATE), vessels moving under their own power under district 60 and export mail under district 80; "
        "these rows are kept but carry no state and are not real ports.",
        "Values are in US dollars (%s); weights are shipping weights in kilograms and are given only for air "
        "and vessel shipments. Methods other than air and vessel (truck, rail, pipeline, mail, other) have no "
        "separate value in the file; other_value_*_calc is total minus air minus vessel." % cfg["value_basis"],
        "Air vs vessel follows the Census method of transport at the %s; goods that move by truck to an "
        "airport or seaport in another district count at that port, not at the shipper's location."
        % cfg["port_role"],
        "Heading 8411 at HS6 mixes aircraft engines with industrial and marine gas turbines (841181, 841182, "
        "841199 are mostly non-aircraft); the civil/non-civil and aircraft/non-aircraft split exists only at 10 "
        "digits, which this file does not have.",
        "Aggregated away: all commodities other than HS chapter 88 and heading 8411 are kept only as port totals "
        "(port_mode); partner country is dropped for those, and for aerospace in aero_port.",
        "Schedule D (produced %s) lacks %d port code(s) seen in this month: %s; they are labelled by their "
        "district. Schedule C (country list, produced %s): %s."
        % (code_srcs[1].get("produced"), len(unlisted),
           ", ".join("%s (%d US dollars in the month)" % (c, unlisted_val[c]) for c in unlisted) or "none",
           code_srcs[0].get("produced"),
           "every country code in the file is listed" if not codes.unlisted_countries else
           "codes missing from it, left with country null: %s" % ", ".join(sorted(codes.unlisted_countries))),
        "HS6 descriptions are not included: Census publishes them only as 10-digit Schedule B / HTS lists; "
        "hs4_label is a short heading label written here.",
        "The Census international trade API (api.census.gov timeseries/intltrade) now redirects keyless requests "
        "to a missing-key page, so totals were checked inside the file (see checks), not against the API.",
        "One month per run; the year-to-date fields give January-to-month totals. Earlier months need a run with "
        "--month.",
    ]
    if flow == "exports":
        gaps.insert(5, "Exports of civil aircraft, engines, equipment and parts are reported mostly under Census code "
                       "8800.00.0000 (HS6 880000), which hides the aircraft / engine / parts split for civil exports; "
                       "export heading 8411 and the other 88 headings are mainly non-civil items.")
    prov = {
        "dataset": cfg["dataset"],
        "title": cfg["title"],
        "publisher": "U.S. Census Bureau (Foreign Trade Division, as the Schedule C and D lists sign it)",
        "source_url": zsrc["url"],
        "sources": sources,
        "licence": LICENCE_NOTE,
        "refresh": ("Monthly. Census posts each month's Port HS6 file after the monthly trade release (%s data: "
                    "file Last-Modified %s; later months are listed but not yet linked on the data products page). "
                    "Re-run monthly; the script "
                    "tries YYMM from the current month downward and takes the first file that exists (this run "
                    "tried %s first)." % (label, zsrc.get("file_last_modified"), ", ".join(tried) or "nothing")),
        "filters": (
            "Statistics only; no company or person rows, so sector NAICS and entity-key filters do not apply. "
            "Every line of %s is read (fixed width, positions from the record layout %s). aero_hs6 keeps every "
            "line whose HS6 starts with 88 (chapter 88: aircraft, spacecraft and parts, including Census code "
            "880000) or 8411 (turbojets, turbopropellers, other gas turbines and parts), at full detail, "
            "including lines with zero value in the month and only year-to-date value. port_mode sums all lines "
            "(all commodities and countries) per port, with chapter 88 and heading 8411 subtotals. aero_port sums "
            "the aero_hs6 lines per port x HS6 (countries summed). Every other commodity is aggregated away."
            % (parsed["member"]["name"], cfg["layout"])),
        "checks": {
            "data_month": "%04d-%02d" % (year, month),
            "lines_read": parsed["lines"],
            "lines_wrong_month": 0,
            "lines_wrong_length": 0,
            "sum_value_mo_usd_all_lines": g[0],
            "sum_air_value_mo_usd_all_lines": g[1],
            "sum_vessel_value_mo_usd_all_lines": g[3],
            "sum_cnt_value_mo_usd_all_lines": g[5],
            "sum_value_ytd_usd_all_lines": g[7],
            "port_mode_value_mo_usd_total": sum(r["value_mo_usd"] for r in port_rows),
            "aero_value_mo_usd_total": us_aero,
            "aero_air_value_mo_usd_total": us_air,
            "lines_failing": checks,
            "note": ("air + vessel <= total, containerised <= vessel and month <= year-to-date were tested on every "
                     "line; counts above are lines that failed (0 = all pass). rows_month_zero_ytd_positive counts "
                     "lines present only for their year-to-date value."),
        },
        "tables": {
            "aero_hs6": {
                "rows_source": parsed["lines"],
                "rows_kept": len(aero_rows),
                "rows_source_note": ("lines in %s; %d of them are HS 88 or 8411 and are kept (lines by HS heading: %s)"
                                     % (parsed["member"]["name"], len(aero_rows), json.dumps(hs4_rows))),
                "fields": aero_hs6_f,
            },
            "port_mode": {
                "rows_source": parsed["lines"],
                "rows_kept": len(port_rows),
                "rows_source_note": "every line summed by port; one row per port with any line in the month",
                "fields": port_mode_f,
            },
            "aero_port": {
                "rows_source": len(aero_rows),
                "rows_kept": len(ap_rows),
                "rows_source_note": "aero_hs6 lines summed by port x HS6",
                "fields": aero_port_f,
            },
        },
        "web": {
            "file": "data/public/web/%s.json" % cfg["dataset"],
            "rule": ("%s: every port with HS 88 + 8411 %s value above zero in the month (%d ports, at most %d "
                     "shown), ranked by that value, largest first, with air share, top partner country and the "
                     "port's all-goods totals; names, not codes." % (label, flow, total_ports, WEB_MAX_ROWS)),
        },
        "keys": ["port_code (Census 4-digit port, district + port) and port_label; state (2-letter USPS code)",
                 "hs6 / hs4 / hs_chapter; cty_code and country_iso for partner country", "period (YYYY-MM)"],
        "gaps": gaps,
        "person_rule": "Not applicable: the source has no company, person or facility rows (port aggregates only).",
        "person_rows_dropped": 0,
        "entity_match": "Not applicable: no company rows; tables join on port_code / state, hs6 and period.",
        "script": SCRIPT,
    }
    return prov


# ---------------------------------------------------------------- main

def run_direction(direction, a, codes, code_srcs, today):
    cfg = DIRECTIONS[direction]
    ds = cfg["dataset"]
    raw_dir = os.path.join(a.raw_root, ds)
    stage_dir = os.path.join(a.stage_root, ds)
    os.makedirs(raw_dir, exist_ok=True)
    os.makedirs(stage_dir, exist_ok=True)

    if a.month:
        year, month = int(a.month[:4]), int(a.month[5:7])
        url, tried = month_url(direction, year, month), []
    else:
        year, month, url, tried = find_latest_month(direction, today)
    log("%s: data month %04d-%02d, %s" % (direction, year, month, url))
    zpath = os.path.join(raw_dir, os.path.basename(url))
    nbytes, sha, lm = download(url, zpath)
    log("%s: %d bytes sha256 %s last-modified %s" % (direction, nbytes, sha, lm))

    parsed = parse_month(zpath, codes, year, month)
    log("%s: %d lines read, %d aerospace lines, %d ports" % (direction, parsed["lines"], len(parsed["aero_rows"]),
                                                             len(parsed["ports"])))
    port_rows, ap_rows, aero_rows = build_tables(parsed, codes, year, month)
    write_jsonl_gz(os.path.join(stage_dir, "aero_hs6.jsonl.gz"), aero_rows)
    write_jsonl_gz(os.path.join(stage_dir, "port_mode.jsonl.gz"), port_rows)
    write_jsonl_gz(os.path.join(stage_dir, "aero_port.jsonl.gz"), ap_rows)
    log("%s: stage written: aero_hs6 %d, port_mode %d, aero_port %d rows"
        % (direction, len(aero_rows), len(port_rows), len(ap_rows)))

    label = dt.date(year, month, 1).strftime("%B %Y")
    source_as_of = month_end(year, month)
    as_of_note = ("the zip was last modified %s and its member %s is dated %s."
                  % (lm, parsed["member"]["name"], parsed["member"]["date"]))
    zsrc = {"url": url, "file": os.path.basename(url), "retrieved": a.retrieved, "bytes": nbytes, "sha256": sha,
            "source_as_of": source_as_of,
            "source_as_of_note": ("Data month %s (every line carries year %04d, month %02d); the publisher gives a "
                                  "month, so the last day of the month is used. File Last-Modified %s; member %s "
                                  "(%d bytes, %d lines) dated %s. Record layout: %s"
                                  % (label, year, month, lm, parsed["member"]["name"], parsed["member"]["bytes"],
                                     parsed["lines"], parsed["member"]["date"], cfg["layout"])),
            "file_last_modified": lm,
            "note": "Port HS6 %s, %s; record layout %s" % (cfg["flow"], label, cfg["layout"])}

    web, total_ports, us_aero, us_air = build_web(cfg, port_rows, aero_rows, year, month, a.retrieved,
                                                  source_as_of, as_of_note)
    web_path = os.path.join(REPO, "data", "public", "web", ds + ".json")
    with open(web_path, "w") as f:
        json.dump(web, f, separators=(",", ":"), ensure_ascii=False)
    log("%s: web written: %d rows (%d bytes)" % (direction, len(web["rows"]), os.path.getsize(web_path)))

    prov = build_prov(cfg, a, year, month, zsrc, code_srcs, parsed, (port_rows, ap_rows, aero_rows),
                      (total_ports, us_aero, us_air), codes, tried)
    prov_path = os.path.join(REPO, "data", "public", "provenance", ds + ".json")
    with open(prov_path, "w") as f:
        json.dump(prov, f, indent=1, ensure_ascii=False)
        f.write("\n")
    log("%s: provenance written" % direction)

    if not a.keep_raw:
        os.remove(zpath)
        log("%s: raw zip deleted" % direction)
    codes.unlisted_ports.clear()


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--direction", choices=["imports", "exports", "both"], default="both")
    ap.add_argument("--month", help="YYYY-MM; default: newest month available")
    ap.add_argument("--raw-dir", dest="raw_root", default=os.path.join(CACHE, "raw"),
                    help="parent of the per-dataset raw folders")
    ap.add_argument("--stage-root", default=os.path.join(CACHE, "stage"),
                    help="parent of the per-dataset stage folders")
    ap.add_argument("--retrieved", default=dt.date.today().isoformat())
    ap.add_argument("--keep-raw", action="store_true")
    a = ap.parse_args()
    if a.month and not re.fullmatch(r"\d{4}-\d{2}", a.month):
        raise SystemExit("--month must be YYYY-MM")
    t0 = time.time()

    log("loading Schedule C and Schedule D code lists")
    srcs = []
    texts = {}
    for url, note in ((COUNTRY_URL, "Schedule C country codes (by code)"),
                      (DIST_URL, "Schedule D district and port codes (by district)"),
                      (DIST_NAME_URL, "Schedule D district and port codes (by name)")):
        data, sha, lm = fetch_small(url)
        text = data.decode("utf-8", "replace")
        texts[url] = text
        srcs.append({"url": url, "file": os.path.basename(url), "retrieved": a.retrieved, "bytes": len(data),
                     "sha256": sha, "file_last_modified": lm, "note": note})
    countries, c_prod = parse_countries(texts[COUNTRY_URL])
    dists, ports, d_prod = parse_districts(texts[DIST_URL])
    ports_by_name = parse_port_names(texts[DIST_NAME_URL])
    if len(countries) < 200 or len(ports) < 300 or len(dists) < 40:
        raise SystemExit("code lists too short: %d countries, %d ports, %d districts"
                         % (len(countries), len(ports), len(dists)))
    log("code lists: %d countries, %d districts, %d ports (+%d by name)"
        % (len(countries), len(dists), len(ports), len(ports_by_name)))
    srcs[0]["produced"] = c_prod
    srcs[1]["produced"] = d_prod
    srcs[2]["produced"] = d_prod
    for s, prod in zip(srcs, (c_prod, d_prod, d_prod)):
        s["source_as_of"] = s["file_last_modified"]
        s["source_as_of_note"] = ("HTTP Last-Modified of the file; the list's own header says 'Produced %s'."
                                  % prod)
    codes = Codes(countries, dists, ports, ports_by_name)
    today = dt.date.today()
    for d in (["imports", "exports"] if a.direction == "both" else [a.direction]):
        run_direction(d, a, codes, srcs, today)
    if codes.unlisted_countries:
        log("country codes missing from Schedule C: %s" % dict(codes.unlisted_countries))
    log("done in %.0f s" % (time.time() - t0))


if __name__ == "__main__":
    main()
