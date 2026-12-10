#!/usr/bin/env python3
"""ca_importers_database: Canadian importers of aircraft, aircraft parts and gas turbines (Canadian Importers Database).

A reference list of Canadian firms, kept apart from the US company table: nothing here is matched to US companies and
no `match` column is written.

Source (Innovation, Science and Economic Development Canada, ISED; data from the Canada Border Services Agency; no key,
no login, User-Agent "ATL-public-data/1.0", <= 1 request per second)
    The Open Canada catalogue (CKAN, keyless) lists one package per data year, "Canadian Importers Database (YYYY)":
    https://open.canada.ca/data/api/action/package_search?q=Canadian+Importers+Database
    The script takes the newest year and reads two of its resources:
      * "Major Importers by HS6"  (cid-bdic-majorimportersbyhs6YYYY.xls)
      * "Major Importers by HS10" (cid-bdic-majorimportersbyhs10YYYY.xls)
    Columns: HS code, COMPANY-ENTREPRISE, CITY-VILLE, PROVINCE_ENG, PROVINCE_FRA, POSTAL_CODE-CODE_POSTAL, DATA_YEAR.
    "Major importers" are the businesses that together account for up to 80% of the imports of a product (ISED's
    definition); importers of record include customs brokers and non-resident importers. No values or volumes.
    For data year 2024 the catalogue calls the files XLSX but they are Excel binary workbooks (xlsb) named .xls; the
    script reads xlsb (a small BIFF12 reader), xlsx or CSV, whichever the bytes are.

Filters
    * Kept: rows whose HS code is in chapter 88 (aircraft, spacecraft and parts) or heading 8411 (turbojets,
      turbopropellers and other gas turbines, and parts). Rows of the two files are grouped to one row per importer
      (name + postal code, or name + city + province when there is no postal code).
    * Not staged: CBSA placeholder accounts ('RELEASE PRIOR TO PAYMENT', 'LVS ONE-TIME IMPORTER').
    * Individuals are kept as published and flagged: individual = 1 when the name reads as a person's name under the
      shared screen sam_fpds_entities.person_name_basis (given/surname lists loaded as fmc_oti.py loads them); a guard
      leaves names whose letters end in a legal form glued to the previous word ('PROFESSIONALSINC.') at 0;
      individual_basis gives the reason.
    * Address: city, province and the full postal code as published, plus the postal FSA (first three characters).

Outputs
    stage  <cache>/stage/ca_importers_database/importers.jsonl.gz
    web    data/public/web/ca_importers_database.json   importers located in Canada, by province then name
    prov   data/public/provenance/ca_importers_database.json
    Raw workbooks go to <cache>/raw/ca_importers_database/ and are deleted after staging unless --keep-raw.

Usage
    python3 data/public/fetch/ca_importers_database.py [--raw-dir DIR] [--stage-dir DIR] [--keep-raw]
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
import shutil
import struct
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
import zipfile

DATASET = "ca_importers_database"
UA = "ATL-public-data/1.0"
HOME = os.path.expanduser("~")
FETCH_DIR = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.abspath(os.path.join(FETCH_DIR, "..", "..", ".."))
CACHE = os.path.join(HOME, "ATL", "public-data-cache")
DEFAULT_RAW = os.path.join(CACHE, "raw", DATASET)
DEFAULT_STAGE = os.path.join(CACHE, "stage", DATASET)
FAA_AIRCRAFT = os.path.join(CACHE, "stage", "faa_registry", "aircraft.jsonl.gz")
WEB_PATH = os.path.join(REPO, "data", "public", "web", DATASET + ".json")
PROV_PATH = os.path.join(REPO, "data", "public", "provenance", DATASET + ".json")

CKAN_SEARCH = "https://open.canada.ca/data/api/action/package_search?q=Canadian+Importers+Database&rows=50"
CKAN_DATASET = "https://open.canada.ca/data/en/dataset/"
LANDING = ("https://ised-isde.canada.ca/site/ised/en/research-and-business-intelligence/"
           "canadian-importers-database")
LICENCE_URL = "https://open.canada.ca/en/open-government-licence-canada"
ATTRIBUTION = "Contains information licensed under the Open Government Licence – Canada."
RESOURCES = {"hs6": "Major Importers by HS6", "hs10": "Major Importers by HS10"}
WEB_MAX = 1000
MIN_GAP_S = 1.0

sys.path.insert(0, FETCH_DIR)
import sam_fpds_entities as sfe  # noqa: E402

_last = [0.0]


def log(msg):
    print("[%s] %s" % (DATASET, msg), file=sys.stderr, flush=True)


def http_get(url, tries=4, timeout=180):
    """GET with the plain client name, <= 1 request per second. Returns (status, bytes, headers).
    A 4xx answer is returned at once (no retry: it is the host's decision, not a network fault)."""
    for i in range(tries):
        wait = MIN_GAP_S - (time.time() - _last[0])
        if wait > 0:
            time.sleep(wait)
        _last[0] = time.time()
        try:
            req = urllib.request.Request(url, headers={"User-Agent": UA})
            with urllib.request.urlopen(req, timeout=timeout) as r:
                return r.status, r.read(), dict(r.headers)
        except urllib.error.HTTPError as e:
            if 400 <= e.code < 500:
                return e.code, b"", dict(e.headers or {})
            log("HTTP %s (%d/%d) %s" % (e.code, i + 1, tries, url))
        except Exception as e:  # noqa: BLE001
            log("GET failed (%d/%d) %s: %s" % (i + 1, tries, url, e))
        if i == tries - 1:
            raise RuntimeError("giving up on " + url)
        time.sleep(5 * (i + 1))


def sha256(b):
    return hashlib.sha256(b).hexdigest()


# ----------------------------------------------------------------------------------------------- workbook readers

def _biff12_records(buf):
    """(record type, payload) for each BIFF12 record: type and size are 7-bit varints (type <= 2 bytes, size <= 4)."""
    i, n = 0, len(buf)
    while i < n:
        b = buf[i]
        i += 1
        rt = b & 0x7F
        if b & 0x80:
            b = buf[i]
            i += 1
            rt |= (b & 0x7F) << 7
        size = 0
        for k in range(4):
            b = buf[i]
            i += 1
            size |= (b & 0x7F) << (7 * k)
            if not b & 0x80:
                break
        yield rt, buf[i:i + size]
        i += size


def _rk(v):
    if v & 2:
        x = struct.unpack("<i", struct.pack("<I", v & 0xFFFFFFFC))[0] >> 2
    else:
        x = struct.unpack("<d", struct.pack("<Q", (v & 0xFFFFFFFC) << 32))[0]
    return x / 100.0 if v & 1 else x


def _wstr(d, off):
    cch = struct.unpack_from("<I", d, off)[0]
    return d[off + 4:off + 4 + 2 * cch].decode("utf-16-le")


def xlsb_rows(data):
    """Rows of the first worksheet of an xlsb workbook as lists of cell values (str, float, bool or None).
    Cell records read: blank 1, RK 2, error 3, bool 4, real 5, string 6, shared string 7, formula string/number/bool
    8-10, rich string 62; row header 0 starts a row."""
    z = zipfile.ZipFile(io.BytesIO(data))
    sst = []
    if "xl/sharedStrings.bin" in z.namelist():
        for rt, d in _biff12_records(z.read("xl/sharedStrings.bin")):
            if rt == 19:
                sst.append(_wstr(d, 1))
    sheets = sorted(n for n in z.namelist() if re.match(r"xl/worksheets/sheet\d+\.bin$", n))
    cur = None
    for rt, d in _biff12_records(z.read(sheets[0])):
        if rt == 0:
            if cur is not None:
                yield [cur.get(i) for i in range(max(cur) + 1)] if cur else []
            cur = {}
        elif cur is not None and (1 <= rt <= 11 or rt == 62):
            col = struct.unpack_from("<I", d, 0)[0]
            if rt == 2:
                v = _rk(struct.unpack_from("<I", d, 8)[0])
            elif rt in (5, 9):
                v = struct.unpack_from("<d", d, 8)[0]
            elif rt in (6, 8):
                v = _wstr(d, 8)
            elif rt == 62:
                v = _wstr(d, 9)
            elif rt == 7:
                v = sst[struct.unpack_from("<I", d, 8)[0]]
            elif rt in (4, 10):
                v = bool(d[8])
            else:
                v = None
            cur[col] = v
    if cur is not None:
        yield [cur.get(i) for i in range(max(cur) + 1)] if cur else []


NS = {"m": "http://schemas.openxmlformats.org/spreadsheetml/2006/main"}


def xlsx_rows(data):
    z = zipfile.ZipFile(io.BytesIO(data))
    shared = []
    if "xl/sharedStrings.xml" in z.namelist():
        for si in ET.fromstring(z.read("xl/sharedStrings.xml")).findall("m:si", NS):
            shared.append("".join(t.text or "" for t in si.iter("{%s}t" % NS["m"])))
    sheets = sorted(n for n in z.namelist() if re.match(r"xl/worksheets/sheet\d+\.xml$", n))
    with z.open(sheets[0]) as f:
        for _ev, el in ET.iterparse(f):
            if el.tag != "{%s}row" % NS["m"]:
                continue
            row = {}
            for c in el.findall("m:c", NS):
                t, v = c.get("t"), c.find("m:v", NS)
                if t == "s" and v is not None:
                    val = shared[int(v.text)]
                elif t == "inlineStr":
                    val = "".join(x.text or "" for x in c.iter("{%s}t" % NS["m"]))
                else:
                    val = v.text if v is not None else None
                ref = re.match(r"[A-Z]+", c.get("r")).group(0)
                idx = 0
                for ch in ref:
                    idx = idx * 26 + ord(ch) - 64
                row[idx - 1] = val
            el.clear()
            yield [row.get(i) for i in range(max(row) + 1)] if row else []


def table_rows(data):
    """(format, row iterator) for xlsb, xlsx or CSV bytes."""
    if data[:2] == b"PK":
        names = zipfile.ZipFile(io.BytesIO(data)).namelist()
        if "xl/workbook.bin" in names:
            return "xlsb", xlsb_rows(data)
        if "xl/workbook.xml" in names:
            return "xlsx", xlsx_rows(data)
        raise RuntimeError("unknown workbook layout: %s" % names[:10])
    text = data.decode("utf-8-sig", "replace")
    return "csv", csv.reader(io.StringIO(text))


# ----------------------------------------------------------------------------------------------- codes, names, places

def code_str(v, width):
    """HS code cell -> zero-padded digit string (the files store codes as text; a number would have lost a 0)."""
    if v is None:
        return ""
    if isinstance(v, float):
        v = "%d" % v
    s = re.sub(r"\D", "", str(v))
    return s.zfill(width) if s else ""


def is_aero(code):
    return code.startswith("88") or code.startswith("8411")


PRODUCT_LABELS = [
    ("8801", "balloons, gliders"), ("8802", "aircraft"), ("8804", "parachutes"),
    ("8805", "launch gear, flight simulators"), ("8806", "unmanned aircraft"), ("8807", "aircraft parts"),
    ("84111", "turbojets"), ("84112", "turboprops"), ("84118", "other gas turbines"),
    ("841191", "turbojet and turboprop parts"), ("841199", "gas turbine parts"),
]


def product_labels(codes):
    out = []
    for c in sorted(codes):
        lab = next((lab for p, lab in PRODUCT_LABELS if c.startswith(p)), None)
        if lab and lab not in out:
            out.append(lab)
    return out


PLACEHOLDER_RE = re.compile(r"RELEASE PRIOR TO PAYMENT|ONE[- ]TIME IMPORTER|^UNKNOWN\b|^NOT AVAILABLE$", re.I)
GLUED_FORM_RE = re.compile(r"(INC|LTD|LTEE|LIMITED|LIMITEE|CORP|CORPORATION|ULC|LLC|COMPANY)$")


def business_hint(name):
    """True when the name's letters end in a legal form glued to the previous word ('PROFESSIONALSINC.')."""
    letters = re.sub(r"[^A-Z]", "", (name or "").upper())
    return bool(GLUED_FORM_RE.search(letters))


def person_basis(name, given, surnames):
    if business_hint(name):
        return None
    return sfe.person_name_basis(name, given, surnames)


PROVINCES = {  # PROVINCE_ENG as published -> code
    "Alberta": "AB", "British Columbia": "BC", "Manitoba": "MB", "New Brunswick": "NB",
    "Newfoundland and Labrador": "NL", "Nova Scotia": "NS", "Northwest Territories": "NT", "Nunavut": "NU",
    "Ontario": "ON", "Prince Edward Island": "PE", "Quebec": "QC", "Saskatchewan": "SK", "Yukon": "YT",
}
US_STATE_NAMES = set("""Alabama|Alaska|Arizona|Arkansas|California|Colorado|Connecticut|Delaware|District of Columbia|
Florida|Georgia|Hawaii|Idaho|Illinois|Indiana|Iowa|Kansas|Kentucky|Louisiana|Maine|Maryland|Massachusetts|Michigan|
Minnesota|Mississippi|Missouri|Montana|Nebraska|Nevada|New Hampshire|New Jersey|New Mexico|New York|North Carolina|
North Dakota|Ohio|Oklahoma|Oregon|Pennsylvania|Rhode Island|South Carolina|South Dakota|Tennessee|Texas|Utah|Vermont|
Virginia|Washington|West Virginia|Wisconsin|Wyoming|Puerto Rico""".replace("\n", "").split("|"))
NUMBERED_RE = re.compile(r"^\s*\d[\d\- ]{3,}\s*(ALBERTA|ONTARIO|QU[EÉ]BEC|B\.?C\.?|BRITISH COLUMBIA|MANITOBA|"
                         r"SASKATCHEWAN|NOVA SCOTIA|NEW BRUNSWICK|CANADA|NEWFOUNDLAND(?:\s+(?:AND|&)\s+LABRADOR)?|"
                         r"PRINCE EDWARD ISLAND|P\.?E\.?I\.?|YUKON|NORTHWEST TERRITORIES|NUNAVUT|N\.?S\.?|N\.?B\.?|"
                         r"N\.?L\.?)?\s*"
                         r"(INC|LTD|LTEE|LIMITED|LIMITEE|CORP|CORPORATION|ULC|CO)?\.?\s*$", re.I)
TRADE_SPLIT_RE = re.compile(r"\s+(?:DBA|D\.B\.A\.?|O/A|OPERATING AS|FAISANT AFFAIRE SOUS LE NOM DE)\s+", re.I)


def display_name(name):
    """Name for the web file: a numbered company's trade name when one is given ('650584 ALBERTA INC. DBA X' -> 'X');
    None for a numbered company with no trade name (the number is a corporation number); a trailing account-like
    number of six or more digits is cut ('FEDERAL EXPRESS 250735456' -> 'FEDERAL EXPRESS')."""
    parts = TRADE_SPLIT_RE.split(name, maxsplit=1)
    if NUMBERED_RE.match(parts[0]):
        return parts[1].strip(" ,") if len(parts) > 1 and parts[1].strip(" ,") else None
    return re.sub(r"\s+\d{6,}\s*$", "", name).strip() or None


def fsa_of(pc):
    p = re.sub(r"\s+", "", (pc or "").upper())
    return p[:3] if re.match(r"^[ABCEGHJ-NPRSTVXY]\d[A-Z]", p) else None


# ----------------------------------------------------------------------------------------------- catalogue

def newest_package(search_json):
    best = None
    for p in search_json["result"]["results"]:
        m = re.match(r"^\s*Canadian Importers Database \((\d{4})\)\s*$", p.get("title") or "")
        if m and (best is None or int(m.group(1)) > best[0]):
            best = (int(m.group(1)), p)
    if not best:
        raise RuntimeError("no 'Canadian Importers Database (YYYY)' package in the catalogue answer")
    return best


def pick_resource(pkg, label):
    for r in pkg.get("resources") or []:
        if (r.get("name") or "").strip().lower() == label.lower():
            return r
    raise RuntimeError("resource %r not in package %s" % (label, pkg.get("name")))


# ----------------------------------------------------------------------------------------------- main

def write_jsonl(path, rows):
    with gzip.open(path, "wt", encoding="utf-8") as g:
        for r in rows:
            g.write(json.dumps(r, ensure_ascii=False, separators=(",", ":")) + "\n")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--raw-dir", default=DEFAULT_RAW)
    ap.add_argument("--stage-dir", default=DEFAULT_STAGE)
    ap.add_argument("--keep-raw", action="store_true")
    a = ap.parse_args()
    os.makedirs(a.raw_dir, exist_ok=True)
    os.makedirs(a.stage_dir, exist_ok=True)
    today = dt.date.today().isoformat()

    given, surnames = sfe.load_given_names(FAA_AIRCRAFT)
    log("person screen: %d given names, %d surnames" % (len(given), len(surnames)))

    status, body, _h = http_get(CKAN_SEARCH)
    if status != 200:
        raise RuntimeError("catalogue answered HTTP %s" % status)
    year, pkg = newest_package(json.loads(body.decode("utf-8")))
    log("newest package: %s (%s), licence %s, modified %s"
        % (pkg.get("title"), pkg.get("name"), pkg.get("license_id"), pkg.get("metadata_modified")))
    sources = [{"url": CKAN_SEARCH, "file": None, "retrieved": today, "bytes": len(body), "sha256": None,
                "source_as_of": str(year),
                "note": "catalogue search; package '%s' (%s%s), licence %s, metadata modified %s"
                        % (pkg.get("title"), CKAN_DATASET, pkg.get("name"), pkg.get("license_title"),
                           pkg.get("metadata_modified"))}]

    stats = collections.Counter()
    groups = collections.OrderedDict()
    years_seen = collections.Counter()
    for level, label in RESOURCES.items():
        res = pick_resource(pkg, label)
        url = res["url"]
        status, data, hdr = http_get(url)
        if status != 200:
            raise RuntimeError("%s answered HTTP %s" % (url, status))
        fn = os.path.basename(urllib.parse.urlparse(url).path)
        with open(os.path.join(a.raw_dir, fn), "wb") as f:
            f.write(data)
        fmt, it = table_rows(data)
        header, n, kept = None, 0, 0
        width = 6 if level == "hs6" else 10
        for row in it:
            if header is None:
                cells = [str(c or "").strip().upper() for c in row]
                if any(c.startswith("COMPANY") for c in cells):
                    want = {"COMPANY": "COMPANY", "CITY": "CITY", "PROVINCE": "PROVINCE_ENG", "POSTAL": "POSTAL",
                            "YEAR": "DATA_YEAR"}
                    header = {k: next(i for i, c in enumerate(cells) if c.startswith(pre)) for k, pre in want.items()}
                    header["CODE"] = 0  # first column: HS6-SH6 or HS10-SH10
                continue
            if not row or all(c in (None, "") for c in row):
                continue
            n += 1

            def cell(k):
                i = header.get(k)
                v = row[i] if i is not None and i < len(row) else None
                return v.strip() if isinstance(v, str) else v
            code = code_str(cell("CODE"), width)
            yv = cell("YEAR")
            years_seen[int(yv) if isinstance(yv, float) else str(yv)] += 1
            if not is_aero(code):
                continue
            kept += 1
            name = re.sub(r"\s+", " ", str(cell("COMPANY") or "")).strip()
            pc = re.sub(r"\s+", " ", str(cell("POSTAL") or "")).strip().upper()
            city = re.sub(r"\s+", " ", str(cell("CITY") or "")).strip() or None
            prov = str(cell("PROVINCE") or "").strip() or None
            key = (name.upper(), pc or ("%s|%s" % ((city or "").upper(), (prov or "").upper())))
            g = groups.get(key)
            if g is None:
                g = groups[key] = {"name": name, "city": city, "province_published": prov, "postal": pc,
                                   "hs6": set(), "hs10": set(), "files": set()}
            g[level].add(code)
            if level == "hs10":
                g["hs6"].add(code[:6])
            g["files"].add(level)
        hl = {k.lower(): v for k, v in hdr.items()}
        sources.append({"url": url, "file": fn, "retrieved": today, "bytes": len(data), "sha256": sha256(data),
                        "last_modified": hl.get("last-modified"), "source_as_of": str(year),
                        "note": "%s (%s, read as %s): %d data rows, %d in HS chapter 88 or heading 8411"
                                % (label, res.get("format"), fmt, n, kept)})
        stats[level + "_rows"] = n
        stats[level + "_aero_rows"] = kept
        log("%s: %s, %d rows, %d aero rows" % (label, fmt, n, kept))

    person_reasons = collections.Counter()
    rows = []
    for g in groups.values():
        stats["importers_source"] += 1
        if not g["name"] or PLACEHOLDER_RE.search(g["name"]):
            stats["placeholder"] += 1
            continue
        basis = person_basis(g["name"], given, surnames)
        if basis:
            stats["individual"] += 1
            person_reasons[basis] += 1
        prov = g["province_published"]
        country = "CA" if prov in PROVINCES else ("US" if prov in US_STATE_NAMES else None)
        rows.append({
            "name": g["name"],
            "city": g["city"],
            "province": PROVINCES.get(prov) if country == "CA" else None,
            "province_published": prov,
            "country": country,
            "postal_code": g["postal"] or None,
            "postal_fsa": fsa_of(g["postal"]) if country == "CA" else None,
            "hs6_codes": sorted(g["hs6"]),
            "hs10_codes": sorted(g["hs10"]),
            "products": product_labels(g["hs6"]),
            "listed_in": sorted(g["files"]),
            "data_year": year,
            "as_of": str(year),
            "individual": 1 if basis else 0,
            "individual_basis": basis,
        })
    rows.sort(key=lambda r: (r["country"] or "~", r["province"] or "~", r["name"].upper()))
    write_jsonl(os.path.join(a.stage_dir, "importers.jsonl.gz"), rows)
    n_ind = sum(r["individual"] for r in rows)
    log("stage importers: %d rows (%d in Canada, %d individual); %d placeholders"
        % (len(rows), sum(r["country"] == "CA" for r in rows), n_ind, stats["placeholder"]))

    # ---- web file: importers located in Canada
    in_ca = [r for r in rows if r["country"] == "CA"]
    web_rows, numbered_only = [], 0
    for r in in_ca:
        dn = display_name(r["name"])
        if not dn:
            numbered_only += 1
            continue
        web_rows.append((dn, r))
    web_rows.sort(key=lambda x: (x[1]["province"], x[0].upper()))
    over = max(0, len(web_rows) - WEB_MAX)
    web_rows = web_rows[:WEB_MAX]
    web = {
        "dataset": DATASET,
        "title": "Canadian importers of aircraft, aircraft parts and gas turbines (Canadian Importers Database %d)"
                 % year,
        "source_url": LANDING,
        "retrieved": today,
        "source_as_of": str(year),
        "note": ("A reference list of Canadian firms, not US targets: nothing here is matched to US companies. "
                 "ISED's Canadian Importers Database for data year %d names the major importers of each product, "
                 "the firms that together account for up to 80%% of its imports (customs brokers and non-resident "
                 "importers included; no values or volumes). Kept: importers of a product in HS chapter 88 or "
                 "heading 8411 (industrial gas turbines included). Rule: every importer located in Canada (%d), "
                 "listed by province then name; %d numbered companies with no trade name and %d importers located "
                 "outside Canada are left out. Postal FSA is the first three characters of the postal code. "
                 "Importers named as individuals are listed as published and flagged individual = 1 (%d rows here); "
                 "filter individual = 0 for organisations only. %s"
                 % (year, len(web_rows), numbered_only, len(rows) - len(in_ca),
                    sum(r["individual"] for _dn, r in web_rows), ATTRIBUTION)),
        "cols": ["name", "city", "province", "postal_fsa", "hs_codes", "products", "year", "individual"],
        "rows": [[dn, r["city"], r["province"], r["postal_fsa"], " ".join(r["hs6_codes"]),
                  "; ".join(r["products"]), r["data_year"], r["individual"]] for dn, r in web_rows],
    }
    with open(WEB_PATH, "w", encoding="utf-8") as f:
        json.dump(web, f, ensure_ascii=False, separators=(",", ":"))
    log("web: %d rows, %d bytes" % (len(web_rows), os.path.getsize(WEB_PATH)))

    # ---- provenance
    prov = {
        "dataset": DATASET,
        "title": "Canadian importers of aircraft, aircraft parts and gas turbines (Canadian Importers Database, HS "
                 "chapter 88 and heading 8411)",
        "publisher": "Innovation, Science and Economic Development Canada (ISED), from Canada Border Services Agency "
                     "data; catalogued on open.canada.ca",
        "source_url": LANDING,
        "sources": sources,
        "source_as_of_note": "source_as_of is the data year (%d; the package covers %s to %s), not the publication "
                             "(%s) or retrieval date." % (year, (pkg.get("time_period_coverage_start") or "")[:10],
                                                          (pkg.get("time_period_coverage_end") or "")[:10],
                                                          (pkg.get("date_published") or "")[:10]),
        "refresh": "Annual: ISED publishes each data year about 21 months after it ends (data year %d was catalogued "
                   "%s). The script asks the catalogue for the newest 'Canadian Importers Database (YYYY)' package on "
                   "every run." % (year, (pkg.get("date_published") or "")[:10]),
        "licence": "Open Government Licence - Canada (%s; catalogue licence id '%s'). Required attribution: '%s' No "
                   "key, login or registration was used." % (LICENCE_URL, pkg.get("license_id"), ATTRIBUTION),
        "attribution": ATTRIBUTION,
        "filters": ("The newest data year's 'Major Importers by HS6' (%d rows) and 'Major Importers by HS10' (%d rows) "
                    "are read in full. Kept: rows whose HS code starts 88 (HS chapter 88) or 8411 (HS heading 8411): "
                    "%d HS6 rows and %d HS10 rows, grouped to %d importers on name + postal code (or name + city + "
                    "province without a postal code). Not staged: %d CBSA placeholder accounts. Importers named as "
                    "individuals are kept and flagged (person_rule)."
                    % (stats["hs6_rows"], stats["hs10_rows"], stats["hs6_aero_rows"], stats["hs10_aero_rows"],
                       stats["importers_source"], stats["placeholder"])),
        "data_years_in_files": {str(k): v for k, v in years_seen.items()},
        "tables": {
            "importers": {
                "rows_source": stats["importers_source"], "rows_kept": len(rows), "individual_rows": n_ind,
                "level": "importer of record (name + postal code), both files combined",
                "fields": {
                    "name": "COMPANY-ENTREPRISE as published (spaces collapsed; the source cuts names at 60 "
                            "characters, and bilingual names read 'ENGLISH/FRENCH')",
                    "city": "CITY-VILLE as published (cut at 22 characters in the source)",
                    "province": "2-letter province or territory code from PROVINCE_ENG; null outside Canada",
                    "province_published": "PROVINCE_ENG as published (a US state name for non-resident importers)",
                    "country": "'CA' when PROVINCE_ENG is a Canadian province or territory, 'US' when it is a US "
                               "state, else null",
                    "postal_code": "POSTAL_CODE-CODE_POSTAL as published (spaces collapsed, upper case); null when "
                                   "blank",
                    "postal_fsa": "forward sortation area: first three characters of the Canadian postal code; "
                                  "null outside Canada or when absent",
                    "hs6_codes": "sorted HS6 codes of chapter 88 / heading 8411 for which the firm is a major "
                                 "importer (from the HS6 file, plus the first six digits of its HS10 codes)",
                    "hs10_codes": "sorted HS10 codes of chapter 88 / heading 8411 for which the firm is a major "
                                  "importer (HS10 file)",
                    "products": "short labels for the HS6 codes (aircraft, aircraft parts, unmanned aircraft, "
                                "parachutes, turbojets, turboprops, other gas turbines, turbine parts ...)",
                    "listed_in": "which files list the firm for an aero code: 'hs6', 'hs10' or both",
                    "data_year": "DATA_YEAR of the files",
                    "as_of": "data year as text (= data_year)",
                    "individual": "1 when the name reads as a person's name (person_rule), else 0; derived, not in "
                                  "the source",
                    "individual_basis": "why individual is 1: the shared screen's reason (initial, given_name, "
                                        "given_first, ...); null when 0",
                },
            },
        },
        "web": {"file": "data/public/web/%s.json" % DATASET, "rows": len(web_rows),
                "rule": "importers located in Canada, listed by province then name; numbered companies with no trade "
                        "name left out (their name is a corporation number); a numbered company with a trade name "
                        "is shown under the trade name; trailing account-like numbers (6+ digits) cut from names; "
                        "capped at %d (%d over the cap)" % (WEB_MAX, over),
                "numbered_without_trade_name": numbered_only, "outside_canada": len(rows) - len(in_ca)},
        "keys": ["name", "city", "province", "postal_fsa"],
        "person_rule": ("Rows are kept and flagged, never dropped or blanked for being a person: every row carries "
                        "individual (0/1) and individual_basis. individual = 1 when the importer's name reads as an "
                        "individual's name under the shared screen sam_fpds_entities.person_name_basis (letters only, 2-4 words, no business word, and "
                        "a middle initial or common given names/surnames counted from the FAA registry's individual "
                        "registrants, loaded as fmc_oti.py loads them). A guard leaves names whose letters end in a "
                        "legal form glued to the previous word ('PROFESSIONALSINC.') at 0. fmc_oti's "
                        "'no_business_word' supplement is not used: Canadian importer names without an entity word "
                        "are mostly firms, divisions or public bodies ('DRONEPOINT CANADA', 'MINISTRY OF FINANCE'). "
                        "%d rows flagged: %s. Name, city and postal code stay as published. Filter individual = 0 to "
                        "narrow a list to organisations."
                        % (n_ind, ", ".join("%s %d" % kv for kv in sorted(person_reasons.items())) or "none")),
        "person_rows_dropped": 0,
        "individual_rows": {"importers": n_ind},
        "individual_reasons": dict(person_reasons),
        "rows_dropped": {"placeholder": stats["placeholder"]},
        "match": "none: a reference list of Canadian firms; it is not matched to the US company table and has no "
                 "match column",
        "gaps": [
            "Includes sole proprietors and individual registrants as published: importers named as individuals are "
            "staged with their name, city, province and postal code as ISED released them, flagged individual = 1 "
            "(%d of %d rows; %d web rows). Filter individual = 0 for organisations only."
            % (n_ind, len(rows), sum(r["individual"] for _dn, r in web_rows)),
            "Only major importers are listed (firms that together make up to 80% of each product's imports): small "
            "importers of aircraft parts are absent. No values, quantities or supplier names.",
            "Importers of record include customs brokers and carriers importing on others' behalf, so a listed firm "
            "is not always the buyer of the goods.",
            "One data year (%d), published about 21 months after it ended." % year,
            "The source cuts names at 60 characters and cities at 22; some names run words together "
            "('TRAININGINC.').",
            "Heading 8411 includes industrial gas turbines (841181/841182): pipeline, power and oil firms appear "
            "beside aerospace firms; products shows which.",
            "%d importers are located outside Canada (non-resident importers; US state in the province column); "
            "they stay in the stage table with country set and no postal FSA, and are left out of the web file."
            % (len(rows) - len(in_ca)),
            "The 'Major Importers by HS6, country' and 'by city' files were not used (the HS6 and HS10 files hold "
            "every importer of an aero code).",
            "No business number is published, so rows can be tied to Canadian registers only by name + city.",
            "The %d files carry no value range or size column per importer: a listed firm is a major importer of "
            "the code, nothing more." % year,
        ],
        "script": "data/public/fetch/%s.py" % DATASET,
    }
    with open(PROV_PATH, "w", encoding="utf-8") as f:
        json.dump(prov, f, ensure_ascii=False, indent=1)
        f.write("\n")

    if not a.keep_raw:
        shutil.rmtree(a.raw_dir, ignore_errors=True)
        log("raw folder deleted")
    print(json.dumps({"importers": len(rows), "in_canada": len(in_ca), "web_rows": len(web_rows),
                      "individual": n_ind, "individual_reasons": dict(person_reasons),
                      "placeholder": stats["placeholder"], "numbered_only": numbered_only, "data_year": year}))


if __name__ == "__main__":
    main()
