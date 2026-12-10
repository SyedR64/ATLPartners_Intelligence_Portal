#!/usr/bin/env python3
"""faa_repair_stations: FAA 14 CFR Part 145 certificated repair stations (US and foreign), with ratings.

Source
    FAA "AVInfo Find a Facility" dashboard, https://www.faa.gov/av-info/facility-dashboard, which embeds the
    Tableau workbook https://explore.dot.gov/t/FAA/views/AV-Info_FindAFacility/Download . The current official
    list is the crosstab sheet "Repair Station Contacts with Ratings (Download)" (labelled CSV; content is
    UTF-16 tab-delimited text, 28 headed columns, one row per certificate, Update_Date = publisher snapshot date).
    The older bulk file (av-info.faa.gov repair.zip) is retired (HTTP 503) and explore.dot.gov refuses scripted
    clients (Akamai 403), so THIS SCRIPT DOES NOT DOWNLOAD THE FAA FILE. A person exports it once per refresh:
    open the Download view (without ":embed=y"), "Download Crosstab", pick sheet "Repair Station Contacts with
    Ratings (Download)", format CSV, and save it into <raw-dir> (or pass --input). The file may be stored
    gzip-compressed (<name>.csv.gz); bytes and sha256 in provenance are those of the uncompressed export. If no
    file is found the script stops and writes nothing.
    ZIP centroids come from the US Census Gazetteer ZCTA file (latest <year>_Gazetteer listed on www2.census.gov),
    downloaded by this script with urllib. Both sources are US federal government works; no key or login.

Filters
    Every row of the crosstab is read. Rows without Cert_No are dropped (none on 2026-12-07). Rows are
    de-duplicated on Cert_No (first occurrence kept; the source lists one certificate at two addresses).
    Accountable Manager and Liaison columns (named individuals, their phones and emails) and Agency Email are
    never stored: they are discarded as each row is read. US = Country "UNITED STATES" (includes PR, GU, MP).
    state is kept only when it is a valid US state/territory code; zip5 is the first 5 digits of a US postal code
    (4-digit codes left-padded with 0, the leading zero having been lost upstream).

Derived (computed here, not published by the FAA; every derived field name ends in _calc)
    accessory_capable_calc = Accessory rating Class 1, 2 or 3, OR any Instrument rating, OR any Propeller rating,
    OR any Radio rating (class or "Limited"). An Accessory "Limited" rating alone does not set it.
    accessory_basis_calc = which of those matched, e.g. "accessory,instrument,radio".
    is_person_calc = the certificate holder's published name reads as an individual's name, not a firm's
    (see person_name()); individual = the same flag as 0/1. Those rows are kept whole (name, dba, street,
    agency_phone as published) in stage and in the web file. lat/lon = Census ZCTA internal point for zip5 (geo_precision "zip"), null when
    the ZIP has no ZCTA or the station is foreign.

Re-deriving without the FAA file
    --from-stage re-reads <stage-dir>/stations.jsonl.gz (written by an earlier full run), recomputes every
    derived field from the published columns, and rewrites stage, web and provenance. The FAA source entry and
    read counts are carried over from the existing provenance file. Use it when the crosstab has already been
    deleted from the raw folder.

Outputs
    stage  <stage-dir>/stations.jsonl.gz                 all certificates (US and foreign), one JSON object per line
    web    data/public/web/faa_repair_stations.json       all US certificates, compact rows, with individual
    prov   data/public/provenance/faa_repair_stations.json
    The raw crosstab and gazetteer zip in <raw-dir> are deleted afterwards (unless --keep-raw); sample/ is kept.

Usage
    python3 data/public/fetch/faa_repair_stations.py [--raw-dir DIR] [--stage-dir DIR] [--input FILE]
                                                     [--retrieved YYYY-MM-DD] [--keep-raw]
"""
import argparse
import codecs
import csv
import datetime as dt
import gzip
import hashlib
import io
import json
import os
import re
import sys
import urllib.request
import zipfile

DATASET = "faa_repair_stations"
TITLE = "FAA Part 145 certificated repair stations (with ratings)"
DASHBOARD_URL = "https://www.faa.gov/av-info/facility-dashboard"
EXPORT_URL = "https://explore.dot.gov/t/FAA/views/AV-Info_FindAFacility/Download"
GAZ_INDEX = "https://www2.census.gov/geo/docs/maps-data/data/gazetteer/"
UA = "ATL-public-data/1.0"
HOME = os.path.expanduser("~")
REPO = os.path.abspath(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", ".."))
DEFAULT_RAW = os.path.join(HOME, "ATL", "public-data-cache", "raw", DATASET)
DEFAULT_STAGE = os.path.join(HOME, "ATL", "public-data-cache", "stage", DATASET)
WEB_PATH = os.path.join(REPO, "data", "public", "web", DATASET + ".json")
PROV_PATH = os.path.join(REPO, "data", "public", "provenance", DATASET + ".json")
INPUT_NAMES = ["repair_station_contacts_with_ratings.csv", "Repair Station Contacts with Ratings (Download).csv",
               "repair_station_contacts_with_ratings.csv.gz", "Repair Station Contacts with Ratings (Download).csv.gz"]

# Columns that hold named individuals or personal contact details: never kept.
DROP_COLS = {"Accountable Manager", "Accountable Manager Phone Number", "Accountable Manager Email",
             "Liaison", "Liaison Phone Number", "Liaison Email", "Agency Email"}
REQUIRED = ["Agency Name", "DSGN_CODE", "DBA", "Cert_No", "Address Line 1", "Address Line 2", "Address Line 3",
            "City", "State/Province", "Country", "Postal Code", "Agency Phone Number",
            "Rating - Accessory", "Rating - Airframe", "Rating - Instrument", "Rating - Limited",
            "Rating - Powerplant", "Rating - Propeller", "Rating - Radio", "Bilateral Agreements", "Update_Date"]
RATING_COLS = [("r_accessory", "Rating - Accessory"), ("r_airframe", "Rating - Airframe"),
               ("r_instrument", "Rating - Instrument"), ("r_limited", "Rating - Limited"),
               ("r_powerplant", "Rating - Powerplant"), ("r_propeller", "Rating - Propeller"),
               ("r_radio", "Rating - Radio")]
US_CODES = set("""AL AK AZ AR CA CO CT DE DC FL GA HI ID IL IN IA KS KY LA ME MD MA MI MN MS MO MT NE NV NH NJ NM NY
NC ND OH OK OR PA RI SC SD TN TX UT VT VA WA WV WI WY PR GU VI MP AS AA AE AP""".split())
WEB_COLS = ["faa_cert", "name", "dba", "street", "city", "state", "zip5", "lat", "lon",
            "r_accessory", "r_airframe", "r_instrument", "r_limited", "r_powerplant", "r_propeller", "r_radio",
            "bilateral", "accessory_capable_calc", "accessory_basis_calc", "individual"]
STAGE_ORDER = ["faa_cert", "faa_designator", "name", "dba", "street", "city", "state", "province", "zip5",
               "postal_code", "country", "is_us", "lat", "lon", "geo_precision", "agency_phone",
               "r_accessory", "r_airframe", "r_instrument", "r_limited", "r_powerplant", "r_propeller", "r_radio",
               "bilateral", "accessory_capable_calc", "accessory_basis_calc", "is_person_calc", "individual",
               "cert_date", "fsdo", "source_as_of"]
DASHBOARD_NOTE = "Data updated 12/7/2026"  # text the dashboard showed for the snapshot this build read

# Person-name screen (is_person_calc). A firm's name nearly always carries a legal form or a trade word; a
# certificate held by an individual is published as "LAST, FIRST M." or "FIRST M. LAST" (often with a DBA).
BUSINESS_WORDS = re.compile(
    r"\b(INC|INCORPORATED|INCORPORTED|LLC|L\.?L\.?C|LC|CORP|CORPORATION|CO|COMPANY|LTD|LIMITED|LP|L\.P|LLP|PLLC|"
    r"PC|GMBH|SA|S\.A|AG|BV|PT|PTE|PTY|PLC|SRL|SPA|AB|OY|AS|A\.S|KK|SDN|BHD|LDA|LTDA|CV|DE|USA|"
    r"AVIATION|AERO\w*|AIR\w*|SERVICES?|TECH\w*|GROUP|INDUSTRIES|ENTERPRISES?|SYSTEMS?|INTERNATIONAL|HELI\w*|"
    r"AVIONICS|UNIVERSITY|COLLEGE|STATE|COUNTY|CITY|DEPT|DEPARTMENT|ENGINES?|PROPELLERS?|INSTRUMENTS?|"
    r"COMPONENTS?|MAINTENANCE|REPAIR|ASSOCIATES|PARTNERS|TRUST|HOLDINGS?|FOUNDATION|BALLOON\w*|SHOP|WORKS|"
    r"CENTER|CENTRE|JET\w*|FLIGHT\w*|WINGS?|SKY\w*|AIRWAYS|LINES|MRO|PARTS|ELECTRONICS|ENGINEER\w*|"
    r"MANUFACTURING|DIVISION|SOLUTIONS|SUPPLY|LABS?|LABORATOR\w*|NAVY|ARMY|FORCE|GOVERNMENT|AUTHORITY|"
    r"WELDING|TESTING|METROLOGY|CALIBRATIONS?|TURBINES|UPHOLSTERY|PRECISION|CONTROLS?|EXPRESS|CHEMICAL|"
    r"GRID|PUMP|SPRAY|FINISHING|BENDING|CLIMATE|RESEARCH|DEVELOPMENT|CONNECTION|APPLICANT|INTERIORS)\b",
    re.I)
NAME_TOKEN = re.compile(r"^(?:[A-Z][A-Z'\-]*|[A-Z]\.)$")
INITIAL = re.compile(r"^[A-Z]\.?$")
SUFFIX = {"JR", "SR", "II", "III", "IV"}
# Names the screen flags that were checked by hand and are firms (a plant or division named after a place).
NOT_PERSON_REVIEWED = {"CELESTICA MAPLE GROVE", "GTC COSTA RICA"}


def log(msg):
    print("[%s] %s" % (DATASET, msg), file=sys.stderr, flush=True)


def http_get(url, timeout=120):
    return urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": UA}), timeout=timeout)


def sha256_file(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def open_bin(path):
    """Open a raw file for reading bytes; .gz files are read decompressed."""
    return gzip.open(path, "rb") if path.endswith(".gz") else open(path, "rb")


def content_size_sha(path):
    """(bytes, sha256) of the file's content, uncompressed for .gz, so a gzip-stored export keeps its export hash."""
    h, n = hashlib.sha256(), 0
    with open_bin(path) as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
            n += len(chunk)
    return n, h.hexdigest()


def s(v):
    """Strip; empty -> None."""
    if v is None:
        return None
    v = v.strip()
    return v or None


# ---------------------------------------------------------------- FAA crosstab
def find_input(raw_dir, explicit):
    if explicit:
        return explicit if os.path.isfile(explicit) else None
    for n in INPUT_NAMES:
        p = os.path.join(raw_dir, n)
        if os.path.isfile(p):
            return p
    return None


def sniff_encoding(path):
    with open_bin(path) as f:
        head = f.read(4)
    if head.startswith(codecs.BOM_UTF16_LE) or head.startswith(codecs.BOM_UTF16_BE):
        return "utf-16"
    if head.startswith(codecs.BOM_UTF8):
        return "utf-8-sig"
    return "utf-8"


def clean_dba(v):
    """DBA as published, minus the leading 'DBA ' tag and 'NONE'. The source wraps long values onto an
    indented continuation line that repeats the last word of the previous line; that repeat is removed.
    Several separate DBA names (each line starting 'DBA ') are joined with '; '."""
    if not v or not v.strip():
        return None
    names = []
    for line in re.split(r"\r\n|\r|\n", v):
        if not line.strip():
            continue
        if re.match(r"^\s*DBA\b", line, re.I) or not names:
            names.append(re.sub(r"^\s*DBA\s*", "", line, flags=re.I).strip())
        else:  # continuation of a wrapped name
            prev = names[-1].split()
            cont = line.strip().split()
            if prev and cont and prev[-1].upper() == cont[0].upper():
                cont = cont[1:]
            names[-1] = " ".join(prev + cont)
    out = []
    for n in names:  # drop NONE and exact repeats (some rows list the same DBA several times)
        if n and n.upper() not in ("NONE", "N/A", "NA") and n not in out:
            out.append(n)
    return "; ".join(out) or None


def norm_rating(v):
    v = s(v)
    if v is None:
        return None
    parts = [p.strip() for p in v.split(",") if p.strip()]
    parts = ["Class " + p if p.isdigit() else p for p in parts]  # Propeller column has bare "1, 2"
    return ", ".join(parts)


def has_class(v, classes):
    return bool(v) and any(("Class %d" % c) in v for c in classes)


def us_zip5(v):
    v = s(v)
    if not v:
        return None
    m = re.match(r"^(\d{3,5})(?:[-\s]?\d{4})?$", v)
    if not m:
        return None
    return m.group(1).zfill(5)


def us_date(v):
    v = s(v)
    if not v:
        return None
    try:
        return dt.datetime.strptime(v, "%m/%d/%Y").date().isoformat()
    except ValueError:
        return None


def read_crosstab(path, stats):
    enc = sniff_encoding(path)
    stats["encoding"] = enc
    with io.TextIOWrapper(open_bin(path), encoding=enc, newline="") as f:
        rdr = csv.reader(f, delimiter="\t")
        header = [h.strip() for h in next(rdr)]
        missing = [c for c in REQUIRED if c not in header]
        if missing:
            raise SystemExit("crosstab is missing expected columns %s; wrong sheet? (need 'Repair Station "
                             "Contacts with Ratings (Download)')" % missing)
        ix = {h: i for i, h in enumerate(header) if h and h not in DROP_COLS}
        width = len(header)
        for raw in rdr:
            if not any(x.strip() for x in raw):
                continue
            stats["rows_source"] += 1
            raw = raw[:width] + [""] * (width - len(raw))
            row = {k: raw[i] for k, i in ix.items()}  # drops individuals' columns at read time
            del raw
            yield row


def person_name(name, dba):
    """True when a published holder name reads as an individual's: 'LAST, FIRST [M.]' (also two people joined
    with & or AND), 'FIRST M. LAST' (a middle initial), or two or three plain name words alongside a DBA that
    does not start with the same word. Names with any legal form or trade word never count."""
    n = re.sub(r"\s+", " ", (name or "").upper()).strip()
    if not n or n in NOT_PERSON_REVIEWED or BUSINESS_WORDS.search(n) or re.search(r"\d", n):
        return False
    if "," in n:
        head = n.split(",", 1)[0].split()
        if head and len([w for w in head if w not in SUFFIX]) == 1 and all(NAME_TOKEN.match(w) for w in head):
            rest = [w for w in re.split(r"[\s,&]+", n.split(",", 1)[1]) if w and w != "AND"]
            return bool(rest) and all(NAME_TOKEN.match(w) for w in rest)
        return False
    words = [w for w in n.split() if w not in SUFFIX]
    if not 2 <= len(words) <= 4 or not all(NAME_TOKEN.match(w) for w in words):
        return False
    if INITIAL.match(words[0]) or INITIAL.match(words[-1]):
        return False
    if any(INITIAL.match(w) for w in words[1:-1]):
        return True
    d = re.sub(r"\s+", " ", (dba or "").upper()).strip()
    return len(words) <= 3 and bool(d) and not d.startswith(words[0])


def derive(rec):
    """(Re)compute every derived field from the published columns; return the record in STAGE_ORDER."""
    basis = []
    if has_class(rec.get("r_accessory"), (1, 2, 3)):
        basis.append("accessory")
    for f, lab in (("r_instrument", "instrument"), ("r_propeller", "propeller"), ("r_radio", "radio")):
        if rec.get(f):
            basis.append(lab)
    rec["accessory_capable_calc"] = bool(basis)
    rec["accessory_basis_calc"] = ",".join(basis) or None
    rec["is_person_calc"] = person_name(rec.get("name"), rec.get("dba"))
    rec["individual"] = 1 if rec["is_person_calc"] else 0  # flag only: name, dba, street and phone stay as published
    rec.pop("accessory_capable", None)
    rec.pop("accessory_basis", None)
    return {k: rec.get(k) for k in STAGE_ORDER}


def normalise(row):
    country_up = (s(row["Country"]) or "").upper()
    is_us = country_up == "UNITED STATES"
    st = (s(row["State/Province"]) or "").upper()
    street = ", ".join(p for p in (s(row["Address Line 1"]), s(row["Address Line 2"]), s(row["Address Line 3"])) if p)
    rec = {
        "faa_cert": s(row["Cert_No"]).upper(),
        "faa_designator": s(row["DSGN_CODE"]),
        "name": s(row["Agency Name"]),
        "dba": clean_dba(row["DBA"]),
        "street": street or None,
        "city": s(row["City"]),
        "state": st if (is_us and st in US_CODES) else None,
        "province": (st or None) if not is_us else None,
        "zip5": us_zip5(row["Postal Code"]) if is_us else None,
        "postal_code": s(row["Postal Code"]),
        "country": country_up.title() if country_up else None,
        "is_us": is_us,
        "lat": None,
        "lon": None,
        "geo_precision": None,
        "agency_phone": s(row["Agency Phone Number"]),
    }
    for f, c in RATING_COLS:
        rec[f] = norm_rating(row[c])
    rec["bilateral"] = s(row["Bilateral Agreements"])
    rec["cert_date"] = None  # not published in the source
    rec["fsdo"] = None       # not published in the source
    rec["source_as_of"] = us_date(row["Update_Date"])
    return derive(rec)


# ---------------------------------------------------------------- Census ZCTA gazetteer
def gazetteer(raw_dir):
    html = http_get(GAZ_INDEX).read().decode("utf-8", "replace")
    years = sorted({int(y) for y in re.findall(r"(20\d\d)_Gazetteer/", html)})
    if not years:
        raise SystemExit("could not list Census gazetteer years at " + GAZ_INDEX)
    last_err = None
    for y in reversed(years):
        url = "%s%d_Gazetteer/%d_Gaz_zcta_national.zip" % (GAZ_INDEX, y, y)
        dest = os.path.join(raw_dir, os.path.basename(url))
        try:
            resp = http_get(url)
        except Exception as e:  # noqa: BLE001 - try the previous vintage
            last_err = e
            continue
        lm = resp.headers.get("Last-Modified")
        with open(dest, "wb") as out:
            while True:
                b = resp.read(1 << 20)
                if not b:
                    break
                out.write(b)
        as_of = dt.datetime.strptime(lm, "%a, %d %b %Y %H:%M:%S %Z").date().isoformat() if lm else None
        cent = {}
        with zipfile.ZipFile(dest) as z:
            name = [n for n in z.namelist() if n.lower().endswith(".txt")][0]
            with z.open(name) as fh:
                lines = io.TextIOWrapper(fh, encoding="utf-8-sig").read().splitlines()
        sep = "|" if "|" in lines[0] else "\t"
        hdr = [h.strip() for h in lines[0].split(sep)]
        gi, la, lo = hdr.index("GEOID"), hdr.index("INTPTLAT"), hdr.index("INTPTLONG")
        for ln in lines[1:]:
            p = [x.strip() for x in ln.split(sep)]
            if len(p) > max(gi, la, lo) and p[gi]:
                cent[p[gi].zfill(5)] = (round(float(p[la]), 6), round(float(p[lo]), 6))
        src = {"url": url, "file": os.path.basename(url), "bytes": os.path.getsize(dest),
               "sha256": sha256_file(dest), "source_as_of": as_of,
               "note": "US Census Bureau %d Gazetteer ZCTA file (%d ZCTAs); source_as_of is the server "
                       "Last-Modified date of the zip." % (y, len(cent))}
        return cent, src, dest
    raise SystemExit("no Census ZCTA gazetteer could be downloaded: %s" % last_err)


# ---------------------------------------------------------------- main
def read_stats_from_prov(prev):
    """Read counts and the FAA source entry from an earlier provenance file (for --from-stage)."""
    st = prev["tables"]["stations"]
    rd = st.get("read") or {}
    filt = prev.get("filters", "")
    m_blank = re.search(r"(\d+) rows had no Cert_No", filt)
    m_dupes = re.search(r"(\d+) duplicate\s+Cert_No", filt)
    m_certs = re.search(r"first occurrence kept \(([^:)]*)", filt)
    faa_prev = prev["sources"][0]
    stats = {
        "rows_source": rd.get("rows_source", st["rows_source"]),
        "blank_cert": rd.get("blank_cert", int(m_blank.group(1)) if m_blank else 0),
        "dupes": rd.get("dupes", int(m_dupes.group(1)) if m_dupes else 0),
        "encoding": rd.get("encoding") or ("utf-16" if "utf-16" in faa_prev.get("note", "") else None),
    }
    dupe_certs = rd.get("dupe_certs")
    if dupe_certs is None:
        dupe_certs = [c.strip() for c in m_certs.group(1).split(",")] if m_certs and m_certs.group(1) != "none" else []
    gaz = [s_ for s_ in prev["sources"][1:] if "gazetteer" in (s_.get("url") or "").lower()]
    return stats, dupe_certs, faa_prev, (gaz[0] if gaz else None)


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--raw-dir", default=DEFAULT_RAW)
    ap.add_argument("--stage-dir", default=DEFAULT_STAGE)
    ap.add_argument("--input", help="path of the saved crosstab (default: <raw-dir>/%s)" % INPUT_NAMES[0])
    ap.add_argument("--retrieved", default=dt.date.today().isoformat(),
                    help="date the crosstab was exported (YYYY-MM-DD)")
    ap.add_argument("--keep-raw", action="store_true")
    ap.add_argument("--from-stage", action="store_true",
                    help="re-derive from the existing stage file and provenance instead of the FAA crosstab")
    a = ap.parse_args()

    os.makedirs(a.raw_dir, exist_ok=True)
    stage_path = os.path.join(a.stage_dir, "stations.jsonl.gz")
    src_path = gaz_path = None
    if a.from_stage:
        if not (os.path.isfile(stage_path) and os.path.isfile(PROV_PATH)):
            log("--from-stage needs %s and %s; nothing was written." % (stage_path, PROV_PATH))
            sys.exit(2)
        with open(PROV_PATH, encoding="utf-8") as f:
            prev = json.load(f)
        stats, dupe_certs, faa_prev, gaz_src = read_stats_from_prov(prev)
        with gzip.open(stage_path, "rt", encoding="utf-8") as g:
            recs = [derive(json.loads(line)) for line in g if line.strip()]
        retrieved = faa_prev.get("retrieved") or a.retrieved
        faa_bytes, faa_sha, faa_file = faa_prev.get("bytes"), faa_prev.get("sha256"), faa_prev.get("file")
        log("re-deriving from %s (%d rows); FAA source entry carried over from %s" % (stage_path, len(recs), PROV_PATH))
    else:
        src_path = find_input(a.raw_dir, a.input)
        if not src_path:
            log("No crosstab found (looked for --input or %s in %s)." % (" / ".join(INPUT_NAMES), a.raw_dir))
            log("The FAA file cannot be fetched by script. Export it in a browser: %s -> Download Crosstab -> "
                "'Repair Station Contacts with Ratings (Download)' -> CSV, save it to %s, and re-run "
                "(or re-derive from an existing stage file with --from-stage). Nothing was written."
                % (EXPORT_URL, a.raw_dir))
            sys.exit(2)
        log("reading %s" % src_path)
        faa_bytes, faa_sha = content_size_sha(src_path)
        faa_file = re.sub(r"\.gz$", "", os.path.basename(src_path))
        retrieved = a.retrieved
        stats = {"rows_source": 0, "blank_cert": 0, "dupes": 0}
        recs, seen, dupe_certs = [], set(), []
        for row in read_crosstab(src_path, stats):
            if not s(row["Cert_No"]):
                stats["blank_cert"] += 1
                continue
            r = normalise(row)
            if r["faa_cert"] in seen:
                stats["dupes"] += 1
                dupe_certs.append(r["faa_cert"])
                continue
            seen.add(r["faa_cert"])
            recs.append(r)
        cent, gaz_src, gaz_path = gazetteer(a.raw_dir)
        gaz_src["retrieved"] = dt.date.today().isoformat()
        for r in recs:
            if r["is_us"] and r["zip5"] and r["zip5"] in cent:
                r["lat"], r["lon"] = cent[r["zip5"]]
                r["geo_precision"] = "zip"

    as_of_vals = sorted({r["source_as_of"] for r in recs if r["source_as_of"]})
    source_as_of = as_of_vals[-1] if as_of_vals else None
    log("rows_source=%d kept=%d blank_cert=%d dupes=%d as_of=%s encoding=%s" % (
        stats["rows_source"], len(recs), stats["blank_cert"], stats["dupes"], as_of_vals, stats.get("encoding")))
    geo_hit = sum(1 for r in recs if r["is_us"] and r["geo_precision"] == "zip")
    geo_miss = sum(1 for r in recs if r["is_us"] and r["geo_precision"] != "zip")

    # ---- stage
    os.makedirs(a.stage_dir, exist_ok=True)
    tmp = stage_path + ".tmp"
    with gzip.open(tmp, "wt", encoding="utf-8") as g:
        for r in recs:
            g.write(json.dumps(r, ensure_ascii=False, separators=(",", ":")) + "\n")
    os.replace(tmp, stage_path)

    us = [r for r in recs if r["is_us"]]
    us.sort(key=lambda r: (r["state"] or "~", r["city"] or "", r["name"] or "", r["faa_cert"]))
    us_people = [r for r in us if r["is_person_calc"]]
    web_us = us  # individuals are kept and flagged (individual = 1), not left out
    n_person_all = sum(1 for r in recs if r["is_person_calc"])
    n_cap = sum(1 for r in us if r["accessory_capable_calc"])
    n_cap_web = sum(1 for r in web_us if r["accessory_capable_calc"])
    n_acc_lim_only = sum(1 for r in us if r["r_accessory"] and not has_class(r["r_accessory"], (1, 2, 3))
                         and not r["accessory_capable_calc"])
    basis_counts = {k: sum(1 for r in us if r["accessory_basis_calc"] and k in r["accessory_basis_calc"].split(","))
                    for k in ("accessory", "instrument", "propeller", "radio")}
    bad_state = sum(1 for r in us if r["state"] is None)
    no_zip = sum(1 for r in us if r["zip5"] is None)
    no_country = sum(1 for r in recs if not r["country"])
    web_geo_miss = sum(1 for r in web_us if r["geo_precision"] != "zip")

    note = (
        "%d of the %d US certificated Part 145 repair stations in the FAA list (Country 'UNITED STATES', incl. "
        "PR/GU/MP; %d certificates worldwide), as of %s. Includes the %d US certificates whose holder is named as "
        "an individual (individual = 1; filter individual = 0 for firms only). One row per certificate; names and addresses as published "
        "(Address Line 1 is truncated at ~36 chars in the source). Ratings (r_*) are the FAA rating strings "
        "(14 CFR 145.59): Accessory Class 1-3 (mechanical/electrical/electronic), Airframe 1-4, Instrument 1-4, "
        "Powerplant 1-3, Propeller 1-2, Radio 1-3, 'Limited' = limited to named articles; r_limited lists limited "
        "specialities (NDT, landing gear, specialized service...). A rating says what a station is certificated "
        "to do, not its size, capacity or revenue. accessory_capable_calc is derived here, not published by the "
        "FAA: true when the station holds Accessory Class 1, 2 or 3, or any Instrument, Propeller or Radio rating "
        "(class or Limited); an Accessory 'Limited' rating alone does not count. accessory_basis_calc (also "
        "derived) lists which of those matched. %d of the %d rows are accessory_capable_calc. lat/lon are "
        "Census ZCTA centroids for zip5 (approximate: ZIP-level, not the station's location), null for %d rows "
        "whose ZIP has no ZCTA or is blank. Certificate issue date, FSDO, headcount, revenue and parent company "
        "are not published in this list. Named individuals (accountable manager, liaison) are excluded."
    ) % (len(web_us), len(us), len(recs), source_as_of, len(us_people), n_cap_web, len(web_us), web_geo_miss)
    web = {
        "dataset": DATASET, "title": TITLE, "source_url": DASHBOARD_URL, "retrieved": retrieved,
        "source_as_of": source_as_of, "note": note, "cols": WEB_COLS,
        "rows": [[r[c] for c in WEB_COLS] for r in web_us],
    }
    os.makedirs(os.path.dirname(WEB_PATH), exist_ok=True)
    with open(WEB_PATH, "w", encoding="utf-8") as f:
        json.dump(web, f, ensure_ascii=False, separators=(",", ":"))
    web_bytes = os.path.getsize(WEB_PATH)
    if web_bytes > 2 * 1024 * 1024:
        raise SystemExit("web file is %d bytes (> 2 MB); trim columns" % web_bytes)

    fields = {
        "faa_cert": "FAA air agency (repair station) certificate number, 8 chars; source Cert_No; unique key",
        "faa_designator": "4-char FAA designator; source DSGN_CODE",
        "name": "agency legal name as published; source Agency Name",
        "dba": "doing-business-as name(s); source DBA minus the 'DBA ' tag and 'NONE'; wrapped continuation lines "
               "re-joined (the repeated wrap word removed); several DBAs joined with '; '",
        "street": "Address Line 1, 2 and 3 joined with ', ' as published",
        "city": "source City",
        "state": "US only: 2-letter State/Province when it is a valid US state/territory code, else null",
        "province": "non-US only: State/Province as published (foreign region code), else null",
        "zip5": "US only: first 5 digits of Postal Code; 4-digit codes left-padded with 0",
        "postal_code": "Postal Code as published (US and foreign)",
        "country": "source Country, title-cased",
        "is_us": "true when Country is UNITED STATES",
        "lat": "latitude, decimal degrees: Census ZCTA internal point for zip5 (US only), else null; approximate "
               "(ZIP-level, not the station's own location)",
        "lon": "longitude, decimal degrees: Census ZCTA internal point for zip5 (US only), else null; approximate",
        "geo_precision": "'zip' when lat/lon come from the ZCTA centroid, else null",
        "agency_phone": "station's phone as published; source Agency Phone Number (stage only, not in web file), "
                        "including certificates held by individuals",
        "r_accessory": "source Rating - Accessory (e.g. 'Class 1, Class 2, Class 3', 'Limited')",
        "r_airframe": "source Rating - Airframe",
        "r_instrument": "source Rating - Instrument",
        "r_limited": "source Rating - Limited (limited specialities, e.g. NonDestructiveTst, Landing Gear)",
        "r_powerplant": "source Rating - Powerplant",
        "r_propeller": "source Rating - Propeller; bare digits normalised to 'Class n'",
        "r_radio": "source Rating - Radio",
        "bilateral": "source Bilateral Agreements (EASA, United Kingdom, TCCA (Canada), Brazil, Singapore)",
        "accessory_capable_calc": "DERIVED here (not an FAA field): true when r_accessory has Class 1/2/3, or "
                                  "r_instrument, r_propeller or r_radio is set (class or Limited)",
        "accessory_basis_calc": "DERIVED here (not an FAA field): comma list of which of accessory/instrument/"
                                "propeller/radio set accessory_capable_calc; null when none",
        "is_person_calc": "DERIVED here (not an FAA field): true when the holder name reads as an individual's "
                          "('LAST, FIRST M.', 'FIRST M. LAST', or two-three plain name words with a different "
                          "DBA) and carries no legal-form or trade word; such rows are kept whole in stage and web",
        "individual": "1 when is_person_calc is true (holder is an individual or sole proprietor), else 0",
        "cert_date": "always null: certificate issue date is not published in this list",
        "fsdo": "always null: the overseeing FSDO/office is not published in this list",
        "source_as_of": "publisher snapshot date; source Update_Date (m/d/yyyy -> ISO)",
    }
    faa_src = {"url": DASHBOARD_URL, "export_url": EXPORT_URL, "file": faa_file or INPUT_NAMES[1],
               "retrieved": retrieved, "bytes": faa_bytes, "sha256": faa_sha, "source_as_of": source_as_of,
               "source_as_of_note": "the export's Update_Date; the dashboard showed '%s'" % DASHBOARD_NOTE,
               "note": "Public page (url) embeds the Tableau workbook at export_url. The crosstab was exported "
                       "manually in a browser (Download view, Download Crosstab, CSV); content is %s tab-delimited "
                       "text. Scripted download is refused by the export host (HTTP 403), so the script reads the "
                       "saved file." % (stats.get("encoding") or "utf-16")}
    if gaz_src is not None:
        gaz_src = dict(gaz_src)
        gaz_src.setdefault("source_as_of_note", "server Last-Modified date of the zip")
    prov = {
        "dataset": DATASET,
        "title": TITLE,
        "publisher": "Federal Aviation Administration (AVInfo Find a Facility dashboard, hosted on explore.dot.gov)",
        "sources": [faa_src] + ([gaz_src] if gaz_src else []),
        "licence_short": "US federal government work (public domain, 17 U.S.C. 105); no explicit licence published",
        "licence": "No explicit licence published; US federal government work (public domain, 17 U.S.C. 105); "
                   "see https://www.faa.gov/web_policies . Census Gazetteer files are likewise US government works.",
        "refresh": "Whole-list snapshot; dashboard shows '%s'. Snapshots seen 2026-10-05, "
                   "2026-10-26 and 2026-12-07 suggest weekly to monthly updates; plan a monthly manual export."
                   % DASHBOARD_NOTE,
        "filters": (
            "All %d data rows of the crosstab were read. %d rows had no Cert_No and were dropped. %d duplicate "
            "Cert_No row(s) dropped, first occurrence kept (%s: the same certificate listed at two addresses). "
            "Stage keeps all %d certificates (US and foreign). Web file keeps all %d US certificates (Country "
            "'UNITED STATES'), including %d held by individuals (individual = 1), sorted by state, city, name. "
            "Columns Accountable Manager, Liaison (with their phones and emails), Agency Email and the unheaded "
            "trailing column are discarded at read time for every row; name, dba, street and agency_phone are "
            "kept as published for every certificate, individuals included."
            % (stats["rows_source"], stats["blank_cert"], stats["dupes"], ", ".join(dupe_certs) or "none",
               len(recs), len(web_us), len(us_people))),
        "tables": {"stations": {"rows_source": stats["rows_source"], "rows_kept": len(recs),
                                "rows_us": len(us), "rows_foreign": len(recs) - len(us),
                                "rows_person_calc": n_person_all, "rows_us_person_calc": len(us_people),
                                "individual_rows": n_person_all,
                                "us_accessory_capable_calc": n_cap, "us_accessory_basis_calc_counts": basis_counts,
                                "us_accessory_limited_only_not_capable": n_acc_lim_only,
                                "us_geo_matched": geo_hit, "us_geo_unmatched": geo_miss,
                                "us_invalid_state_code": bad_state, "us_no_zip5": no_zip,
                                "read": {"rows_source": stats["rows_source"], "blank_cert": stats["blank_cert"],
                                         "dupes": stats["dupes"], "dupe_certs": dupe_certs,
                                         "encoding": stats.get("encoding")},
                                "stage_path": "~/ATL/public-data-cache/stage/%s/stations.jsonl.gz" % DATASET,
                                "fields": fields}},
        "web": {"path": "data/public/web/%s.json" % DATASET, "rows": len(web_us), "bytes": web_bytes,
                "cols": WEB_COLS, "individual_rows": len(us_people),
                "rule": "all US certificates, individuals included and flagged (individual)"},
        "person_rule": ("Rows are kept and flagged, never dropped or blanked: is_person_calc / individual = 1 when "
                        "the holder name reads as an individual's ('LAST, FIRST M.', 'FIRST M. LAST', or two-three "
                        "plain name words with a different DBA) and carries no legal-form or trade word (person_name "
                        "in the script). Name, dba, street and agency_phone stay as published for those rows, and "
                        "they are in the web file with individual = 1."),
        "person_rows_dropped": 0,
        "derived": ["accessory_capable_calc", "accessory_basis_calc", "is_person_calc", "individual",
                    "lat/lon (ZIP centroid, geo_precision zip)"],
        "keys": ["faa_cert", "faa_designator", "name", "dba", "street", "city", "state", "zip5", "country"],
        "gaps": [
            "Includes sole proprietors and individual registrants as published: %d certificates (%d US) are held by "
            "individuals and carry individual = 1 with their name, DBA, address and phone as the FAA publishes them. "
            "Filter individual = 0 for firms only." % (n_person_all, len(us_people)),
            "No scriptable bulk download: the only current official export is the Tableau dashboard on "
            "explore.dot.gov, which refuses non-browser clients (HTTP 403); the legacy av-info.faa.gov repair.zip "
            "returns 503. Each refresh needs one manual browser export (about a minute) saved to the raw folder.",
            "Certificate issue date is not published in the list: cert_date is null for every row.",
            "Overseeing FSDO / certificate-holding office is not published: fsdo is null for every row.",
            "The source has no coordinates; lat/lon are ZIP (ZCTA) centroids, null for %d US stations whose ZIP "
            "has no Census ZCTA (PO-box/unique ZIPs) or is missing, and for all foreign stations." % geo_miss,
            "%d US row(s) carry a State/Province value that is not a US state code (e.g. 'US'); state left null "
            "rather than inferred from the ZIP." % bad_state,
            "No headcount, revenue, ownership/parent company, capability list (operations specifications) or "
            "active/inactive flag in this list; multi-site groups appear as separate certificates.",
            "%d certificate(s) have a blank Country (most also have no address). They are kept in stage with "
            "country null and are NOT treated as US, so they are not in the web file, even where city/ZIP suggest "
            "Puerto Rico or the US mainland: the country is not inferred." % no_country,
            "The list has no holder-type field, so certificates held by individuals are found from the shape of "
            "the published name (is_person_calc): %d in all, %d of them US. The screen can miss an individual "
            "whose name looks like a firm's, or flag a firm whose name looks like a person's." % (
                n_person_all, len(us_people)),
            "Accountable Manager and Liaison (named staff contacts, with their phones and emails) and agency emails "
            "are not stored for any certificate.",
            "Foreign stations (%d) are in the stage table only, not in the web file." % (len(recs) - len(us)),
        ],
        "script": "data/public/fetch/%s.py" % DATASET,
    }
    with open(PROV_PATH, "w", encoding="utf-8") as f:
        json.dump(prov, f, ensure_ascii=False, indent=2)
        f.write("\n")

    log("stage %s (%d rows); web %s (%d rows, %d bytes); prov %s" % (
        stage_path, len(recs), WEB_PATH, len(web_us), web_bytes, PROV_PATH))
    log("US=%d (individual holders, flagged: %d) foreign=%d accessory_capable_calc(US)=%d "
        "geo hit/miss=%d/%d" % (len(us), len(us_people), len(recs) - len(us), n_cap, geo_hit, geo_miss))

    if not a.keep_raw:
        for p in (src_path, gaz_path):
            if not p:
                continue
            if os.path.abspath(os.path.dirname(p)) == os.path.abspath(a.raw_dir) and os.path.exists(p):
                os.remove(p)
                log("deleted raw %s" % p)
            elif os.path.exists(p):
                log("left %s in place (outside raw dir; contains named individuals, delete it yourself)" % p)


if __name__ == "__main__":
    main()
