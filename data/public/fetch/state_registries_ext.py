#!/usr/bin/env python3
"""state_registries_ext: Iowa, Pennsylvania and Virginia business-entity registries, filtered to aerospace, transport and
logistics names (same whole-word keyword rule as state_registries.py) plus any entity whose name matches a company the
layer already resolved.

Source
    IA  Active Iowa Business Entities (Iowa Secretary of State via the Iowa Data Hub, dataset 554)
        bulk export https://idh-be.iowa.gov/api/v1/datasets/554/rows.csv (a ZIP holding one CSV; no key). The server
        ignores Range requests, so the whole ZIP (about 106 MB) is downloaded to <cache>/raw/, read once, then deleted.
        Metadata (row count, lastUpdated, licence) from https://idh-be.iowa.gov/api/v1/datasets/554/.
    PA  Registered Businesses in PA, Current by County (Pennsylvania Department of State, data.pa.gov xvd7-5r2c)
        SODA CSV pages https://data.pa.gov/resource/xvd7-5r2c.csv, 50,000 rows a page, $order=:id, <= 1 request/s.
        Only entity columns are requested ($select); the officer columns (party_type, last/middle/first name) are never
        requested. The dataset has one row per officer, so rows are grouped per filing_number. Streamed; with
        --keep-raw each page is also saved to <cache>/raw/pa_pages/NNNN.csv.gz and reused on a later run.
    VA  Virginia State Corporation Commission entity files on data.virginia.gov (CKAN, no key):
        llc.csv (about 420 MB, streamed and filtered while reading; with --keep-raw downloaded to <cache>/raw/ first),
        corp.xlsx, lp.xlsx, bt.xlsx (downloaded to <cache>/raw/, read with zipfile + xml.etree iterparse).
        The registered-agent columns (RA-*) are skipped while reading; the Officer file is never fetched.
        The CKAN metadata API (/api/) is not called: data.virginia.gov's robots.txt disallows /api/.

Filters (per state; the keyword rule is imported from state_registries.py so the two stay identical)
    1. Whole-word keyword: the name is split into tokens on any non-letter/non-digit character and an entity is a
       keyword hit when one token is a variant of one of the 15 keywords in state_registries.KEYWORD_VARIANTS.
    2. Entity-key match: resolve.nm(name) + '|' + zip5 in entity_keys name_zip5, else resolve.nm(name) + '|' + state in
       entity_keys name_state, where state is the address state and then the registry state (IA, PA or VA).
       An entity is kept when 1 or 2 holds.
    3. Status: all statuses are kept, as in state_registries.py (IA and PA publish active/current lists only; VA files
       carry ACTIVE, PENDINACT and INACTIVE records). VA rows whose StatusReason is 'Rejected' are dropped: they are
       filings the SCC rejected, never entities.
    4. People: kept candidates are staged as published. individual = 1 when the name reads as a person's name
       (sam_fpds_entities.person_name_basis with given names and surnames counted from the FAA registry stage table),
       with the reason in individual_basis. Blank or redacted names are dropped. Street lines are kept as published.
    5. De-duplicated within each state on the registry id (PA: one row per officer -> one row per filing_number;
       VA: the same EntityID in two files keeps the first, LLC file read first).

Outputs
    stage  <cache>/stage/state_registries_ext/entities.jsonl.gz (same columns as state_registries entities plus
           name_key, match, kept_by, status_reason, status_date, va_industry_code, county, lat, lon, individual,
           individual_basis)
    web    data/public/web/state_registries_ext.json  counts by state x keyword, with an individual count (no entity rows)
    prov   data/public/provenance/state_registries_ext.json

Usage
    python3 data/public/fetch/state_registries_ext.py [--raw-dir DIR] [--stage-dir DIR] [--retrieved YYYY-MM-DD]
                                                      [--states IA,PA,VA] [--keep-raw]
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
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
import zipfile

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import resolve  # noqa: E402  (imports build_db; used for nm() and STATE_NAMES only)
import sam_fpds_entities as samf  # noqa: E402  (shared person-name screen)
import state_registries as sr  # noqa: E402  (KEYWORD_VARIANTS, match_keywords, field helpers)

csv.field_size_limit(10 * 1024 * 1024)

DATASET = "state_registries_ext"
UA = "ATL-public-data/1.0"
HOME = os.path.expanduser("~")
CACHE = os.path.join(HOME, "ATL", "public-data-cache")
REPO = os.path.abspath(os.path.join(HERE, "..", "..", ".."))
DEFAULT_RAW = os.path.join(CACHE, "raw", DATASET)
DEFAULT_STAGE = os.path.join(CACHE, "stage", DATASET)
ENTITY_KEYS = os.path.join(CACHE, "entity_keys.json.gz")
FAA_AIRCRAFT = os.path.join(CACHE, "stage", "faa_registry", "aircraft.jsonl.gz")
GLEIF_ENTITIES = os.path.join(CACHE, "stage", "gleif_lei", "entities.jsonl.gz")
WEB_PATH = os.path.join(REPO, "data", "public", "web", DATASET + ".json")
PROV_PATH = os.path.join(REPO, "data", "public", "provenance", DATASET + ".json")
MIN_GAP_S = 1.0
PA_PAGE = 50000

IA_META = "https://idh-be.iowa.gov/api/v1/datasets/554/"
IA_URL = "https://idh-be.iowa.gov/api/v1/datasets/554/rows.csv"
PA_DOMAIN, PA_ID = "data.pa.gov", "xvd7-5r2c"
PA_SELECT = ["business_name_source_", "filing_number", "address_line1", "address_line2", "city", "state", "zip",
             "typeofbusinessregistration", "creationdate", "shortcountyname", "georeferenced_latitude__longitude"]
VA_CKAN = "https://data.virginia.gov/api/3/action/package_show?id="
VA_FILES = [  # (key, CKAN package, download URL, file label used as entity type)
    ("llc", "llc-limited-liability-company",
     "https://data.virginia.gov/dataset/cdb25eb3-b177-42c6-97e9-be2b170fd778/resource/6d55efe1-1784-414a-a38e-ce1f6b4be5fe/download/llc.csv",
     "Limited Liability Company"),
    ("corp", "corporation",
     "https://data.virginia.gov/dataset/3c73d9b4-a544-4cd5-a25f-f522d32815f1/resource/9d79f14f-86cd-4ce2-b2da-2df005958e0d/download/corp.xlsx",
     "Corporation"),
    ("lp", "limited-partnership",
     "https://data.virginia.gov/dataset/032a3586-c5b3-4ab2-a473-dac26df96256/resource/77a2ff90-e9f8-401a-8a90-5970d48fdbd2/download/lp.xlsx",
     "Limited Partnership"),
    ("bt", "business-trusts",
     "https://data.virginia.gov/dataset/173dad49-cd3f-4bc2-9492-1edcaa47c6e3/resource/12e41bcc-f4aa-496e-bfd3-bc2329dad3c8/download/bt.xlsx",
     "Business Trust"),
]
# GLEIF registration authorities (https://api.gleif.org/api/v1/registration-authorities, keyless) for these registries
GLEIF_RA = {
    "IA": {"ra": "RA000606", "org": "Business Services Division (Secretary of State), Iowa",
           "joins": "entity_id = Iowa corp_number (GLEIF reg_entity_id published without leading zeros, e.g. '173851')"},
    "PA": {"ra": "RA000632", "org": "Pennsylvania Department of State (Business Search)",
           "joins": "entity_id = PA filing_number; the registry pads to 10 digits ('0000368327'), GLEIF publishes without "
                    "leading zeros ('368327'), so compare with leading zeros stripped"},
    "VA": {"ra": "RA000639", "org": "State Corporation Commission, Virginia",
           "joins": "entity_id = SCC EntityID (e.g. '05548722', 'L0181216', 'S8483689'), same form as GLEIF reg_entity_id"},
}
ORDER = ["IA", "PA", "VA"]
REDACTED = re.compile(r"^(?:\W*|REDACTED|WITHHELD|NOT PUBLIC|PRIVATE|N/?A|NONE|UNKNOWN|\*+|X+)$", re.I)
XNS = "{http://schemas.openxmlformats.org/spreadsheetml/2006/main}"

_last_call = [0.0]


def log(msg):
    print("[%s] %s" % (DATASET, msg), file=sys.stderr, flush=True)


def _gap():
    wait = MIN_GAP_S - (time.time() - _last_call[0])
    if wait > 0:
        time.sleep(wait)
    _last_call[0] = time.time()


class _Redirect(urllib.request.HTTPRedirectHandler):
    """data.virginia.gov answers 302 to a presigned S3 URL written as https://s3.amazonaws.com:443/...; urllib would
    send 'Host: s3.amazonaws.com:443', which breaks the signature (403), so the default port is dropped."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return super().redirect_request(req, fp, code, msg, headers, re.sub(r"^(https://[^/:]+):443/", r"\1/", newurl))


_OPENER = urllib.request.build_opener(_Redirect)


def open_url(url, timeout=600, tries=5):
    for attempt in range(1, tries + 1):
        _gap()
        try:
            req = urllib.request.Request(url, headers={"User-Agent": UA})
            return _OPENER.open(req, timeout=timeout)
        except urllib.error.HTTPError as e:
            if e.code in (429, 500, 502, 503, 504) and attempt < tries:
                log("HTTP %s, retry %d in %ds" % (e.code, attempt, 10 * attempt))
                time.sleep(10 * attempt)
                continue
            raise
        except (urllib.error.URLError, TimeoutError, ConnectionError, OSError) as e:
            if attempt < tries:
                log("network error %s, retry %d in %ds" % (e, attempt, 10 * attempt))
                time.sleep(10 * attempt)
                continue
            raise


def get_bytes(url, tries=5):
    for attempt in range(1, tries + 1):
        try:
            with open_url(url) as r:
                return r.read()
        except (urllib.error.URLError, TimeoutError, ConnectionError, OSError) as e:
            if isinstance(e, urllib.error.HTTPError) or attempt == tries:
                raise
            log("read error %s, retry %d" % (e, attempt))
            time.sleep(10 * attempt)


def get_json(url):
    return json.loads(get_bytes(url).decode("utf-8"))


def download(url, dest):
    """Download url to dest (reuse a complete earlier download); return (bytes, sha256, last_modified ISO date)."""
    lm = None
    if not os.path.exists(dest):
        with open_url(url) as r, open(dest + ".part", "wb") as out:
            lm = r.headers.get("Last-Modified")
            while True:
                b = r.read(1 << 20)
                if not b:
                    break
                out.write(b)
        os.replace(dest + ".part", dest)
        with open(dest + ".lastmod", "w") as f:
            f.write(lm or "")
    elif os.path.exists(dest + ".lastmod"):
        with open(dest + ".lastmod") as f:
            lm = f.read().strip() or None
    h = hashlib.sha256()
    with open(dest, "rb") as f:
        for b in iter(lambda: f.read(1 << 20), b""):
            h.update(b)
    return os.path.getsize(dest), h.hexdigest(), http_date(lm)


def http_date(v):
    if not v:
        return None
    try:
        return dt.datetime.strptime(v, "%a, %d %b %Y %H:%M:%S GMT").strftime("%Y-%m-%d")
    except ValueError:
        return None


class HashReader(io.RawIOBase):
    """Wrap an HTTP response so the bytes read through it are counted and hashed."""

    def __init__(self, resp):
        self.r, self.h, self.n = resp, hashlib.sha256(), 0

    def readable(self):
        return True

    def readinto(self, b):
        data = self.r.read(len(b))
        n = len(data)
        b[:n] = data
        self.h.update(data)
        self.n += n
        return n


# ---------- normalisation helpers ----------
def s(v):
    v = sr.s(v)
    return v.strip("\t ") if isinstance(v, str) else v


def iso_any(v):
    """ISO date from 'YYYY-MM-DD...', 'M/D/YYYY' or an Excel serial day number; None otherwise."""
    v = s(v)
    if not v:
        return None
    m = re.match(r"^(\d{4})-(\d{2})-(\d{2})", v)
    if m:
        return "%s-%s-%s" % m.groups()
    m = re.match(r"^(\d{1,2})/(\d{1,2})/(\d{4})$", v)
    if m:
        try:
            return dt.date(int(m.group(3)), int(m.group(1)), int(m.group(2))).isoformat()
        except ValueError:
            return None
    if re.match(r"^\d+(?:\.0+)?$", v):
        n = int(float(v))
        if 1 <= n < 2958465:  # 2958465 = 9999-12-31, the SCC's 'no end' placeholder
            return (dt.date(1899, 12, 30) + dt.timedelta(days=n)).isoformat()
    return None


# ---------- street lines: kept as published (both lines joined) ----------


def street(a, b, st=None):
    a, b = s(a), s(b)
    return (a + " " + b) if (a and b) else (a or b)


def point(v):
    m = re.match(r"^POINT\s*\(\s*(-?\d+(?:\.\d+)?)\s+(-?\d+(?:\.\d+)?)\s*\)$", s(v) or "")
    return (float(m.group(2)), float(m.group(1))) if m else (None, None)


def fnum(v):
    try:
        return float(v) if s(v) else None
    except ValueError:
        return None


def state2(v):
    v = s(v)
    if not v:
        return None
    u = v.upper()
    if u in resolve.STATE_NAMES:
        return resolve.STATE_NAMES[u]
    return u if len(u) == 2 and u.isalpha() else None


def dom_foreign(text):
    u = (text or "").upper()
    if "FOREIGN" in u:
        return "Foreign"
    if "DOMESTIC" in u:
        return "Domestic"
    return None


def base(st, eid, name, typ, status, formed):
    e = sr.base(st, eid, name, typ, status, formed)
    e.update({"status_reason": None, "status_date": None, "county": None, "va_industry_code": None,
              "lat": None, "lon": None})
    return e


class Keys:
    def __init__(self, path):
        with gzip.open(path, "rt") as f:
            d = json.load(f)
        self.built = d.get("built")
        self.nz, self.ns = set(d["name_zip5"]), set(d["name_state"])

    def match(self, nk, zip5, addr_state, reg_state):
        """Return (match, registry_state_hit): first entity key the record matches."""
        if not nk:
            return None, False
        if zip5 and nk + "|" + zip5 in self.nz:
            return "name_zip5", nk + "|" + reg_state in self.ns
        if addr_state and nk + "|" + addr_state in self.ns:
            return "name_state", addr_state == reg_state
        if nk + "|" + reg_state in self.ns:
            return "name_state", True
        return None, False


class Screen:
    """Candidate filter: keyword or entity-key match and the blank-name screen; the person test only flags."""

    def __init__(self, keys, given, surnames, gleif_ids):
        self.keys, self.given, self.surnames, self.gleif_ids = keys, given, surnames, gleif_ids
        self.c = collections.defaultdict(collections.Counter)

    def consider(self, e):
        """Return the record when it is kept, else None. Counts go to self.c[state]."""
        st = e["registry_state"]
        c = self.c[st]
        c["entities_seen"] += 1
        name = e["name"]
        if not name or REDACTED.match(name):
            c["dropped_blank_or_redacted_name"] += 1
            return None
        eid = (e["entity_id"] or "").lstrip("0").upper()
        if eid and eid in self.gleif_ids.get(st, ()):
            c["gleif_reg_id_in_registry"] += 1
        kws = sr.match_keywords(name)
        nk = resolve.nm(name)
        m, reg_hit = self.keys.match(nk, e["zip5"], e["state"], st)
        if not kws and not m:
            return None
        basis = samf.person_name_basis(name, self.given, self.surnames)
        e["individual"] = 1 if basis else 0
        e["individual_basis"] = basis
        if basis:
            c["individual_rows"] += 1
            c["individual_basis_" + basis] += 1
        e["kw"] = kws
        e["name_key"] = nk
        e["match"] = m
        e["kept_by"] = "keyword+entity_key" if (kws and m) else ("keyword" if kws else "entity_key")
        c["kept"] += 1
        c["kept_by_" + e["kept_by"]] += 1
        if m:
            c["match_" + m] += 1
        if reg_hit:
            c["name_key_plus_registry_state_hit"] += 1
        return e


# ---------- Iowa ----------
def run_ia(a, screen, out):
    meta = get_json(IA_META)["data"]
    as_of = (meta.get("lastUpdated") or "")[:10] or None
    total = meta.get("numRows")
    lic = (meta.get("metadata") or {}).get("metadatafield15")
    dest = os.path.join(a.raw_dir, "ia_554_rows.zip")
    nbytes, sha, _ = download(IA_URL, dest)
    z = zipfile.ZipFile(dest)
    member = z.namelist()[0]
    rows = no_addr = 0
    ents = {}
    with z.open(member) as raw:
        rd = csv.reader(io.TextIOWrapper(raw, encoding="utf-8-sig", newline=""))
        h = next(rd)
        ix = {k: i for i, k in enumerate(h)}
        need = ["corp_number", "legal_name", "corporation_type", "effective_date", "ho_address_1", "ho_address_2",
                "ho_city", "ho_state", "ho_zip", "ho_country", "ho_latitude", "ho_longitude"]
        miss = [k for k in need if k not in ix]
        if miss:
            raise SystemExit("IA header changed, missing %s" % miss)
        for row in rd:  # registered_agent, ra_* and home_office (a care-of name) columns are never read
            rows += 1
            g = lambda k: row[ix[k]] if ix[k] < len(row) else None  # noqa: E731
            eid = s(g("corp_number"))
            if not eid or eid in ents:
                continue
            typ = s(g("corporation_type"))
            e = base("IA", eid, s(g("legal_name")), typ, None, iso_any(g("effective_date")))
            e["jurisdiction"] = dom_foreign(typ)
            if s(g("ho_address_1")) or s(g("ho_city")):
                e["addr_kind"] = "home_office"
                e["street"] = street(g("ho_address_1"), g("ho_address_2"), "IA")
                e["city"] = s(g("ho_city"))
                e["state"] = state2(g("ho_state"))
                e["zip5"] = sr.zip5(g("ho_zip"))
                e["country"] = s(g("ho_country"))
                e["lat"], e["lon"] = fnum(g("ho_latitude")), fnum(g("ho_longitude"))
            if not e["addr_kind"]:
                no_addr += 1
            ents[eid] = screen.consider(e)
    kept = {k: v for k, v in ents.items() if v}
    out["IA"] = kept
    src = {"url": IA_URL, "file": "active_iowa_business_entities_554_rows.zip (%s)" % member, "retrieved": a.retrieved,
           "bytes": nbytes, "sha256": sha, "source_as_of": as_of, "state": "IA",
           "title": meta.get("title"), "publisher": "Iowa Secretary of State, published on the Iowa Data Hub",
           "metadata_url": IA_META, "licence": "CC BY 4.0 (dataset metadata field: %s)" % lic,
           "refresh": meta.get("updateFrequency") or "Monthly", "gleif_ra": GLEIF_RA["IA"]["ra"]}
    stats = {"rows_source": total, "rows_read": rows, "entities_read": len(ents), "entities_without_address": no_addr}
    log("IA: %d rows read, %d ids, %d kept" % (rows, len(ents), len(kept)))
    return [src], stats, as_of


# ---------- Pennsylvania ----------
def run_pa(a, screen, out):
    m = get_json("https://%s/api/views/%s.json" % (PA_DOMAIN, PA_ID))
    as_of = dt.datetime.utcfromtimestamp(m["rowsUpdatedAt"]).strftime("%Y-%m-%d") if m.get("rowsUpdatedAt") else None
    lic = (m.get("license") or {}).get("name")
    base_url = "https://%s/resource/%s.csv" % (PA_DOMAIN, PA_ID)
    cnt = list(csv.reader(io.StringIO(get_bytes(base_url + "?" + urllib.parse.urlencode(
        {"$select": "count(*)"})).decode("utf-8"))))
    total = int(cnt[1][0])
    h = hashlib.sha256()
    nbytes, rows, offset, pages = 0, 0, 0, 0
    seen = set()
    kept = {}
    t0 = time.time()
    page_dir = os.path.join(a.raw_dir, "pa_pages")
    if a.keep_raw:
        os.makedirs(page_dir, exist_ok=True)
    reused = 0
    while True:
        url = base_url + "?" + urllib.parse.urlencode({"$select": ",".join(PA_SELECT), "$order": ":id",
                                                      "$limit": str(PA_PAGE), "$offset": str(offset)})
        page_fn = os.path.join(page_dir, "%04d.csv.gz" % (pages + 1))
        if a.keep_raw and os.path.exists(page_fn):
            with gzip.open(page_fn, "rb") as f:
                body = f.read()
            reused += 1
        else:
            body = get_bytes(url)
            if a.keep_raw:
                with gzip.open(page_fn + ".part", "wb") as f:
                    f.write(body)
                os.replace(page_fn + ".part", page_fn)
        h.update(body)
        nbytes += len(body)
        pages += 1
        rd = csv.reader(io.StringIO(body.decode("utf-8")))
        hdr = next(rd)
        if hdr != PA_SELECT:
            raise SystemExit("PA header changed: %s" % hdr)
        n = 0
        for row in rd:
            n += 1
            d = dict(zip(hdr, row))
            eid = s(d["filing_number"])
            if not eid:
                continue
            if eid in seen:
                # later officer rows of a kept filing: fill an empty address only
                e = kept.get(eid)
                if e and not e["street"] and (s(d["address_line1"]) or s(d["city"])):
                    pa_addr(e, d)
                continue
            seen.add(eid)
            typ = s(d["typeofbusinessregistration"])
            e = base("PA", eid, s(d["business_name_source_"]), typ, None, iso_any(d["creationdate"]))
            e["jurisdiction"] = dom_foreign(typ)
            e["county"] = s(d["shortcountyname"])
            if s(d["address_line1"]) or s(d["city"]):
                pa_addr(e, d)
            e = screen.consider(e)
            if e:
                kept[eid] = e
        rows += n
        if pages % 10 == 0:
            log("PA: %d pages, %d rows, %d filings, %d kept, %.0fs" % (pages, rows, len(seen), len(kept),
                                                                       time.time() - t0))
        if n < PA_PAGE:
            break
        offset += PA_PAGE
    out["PA"] = kept
    src = {"url": base_url, "file": "%d SODA CSV pages, $select=%s, $order=:id, $limit=%d (%s)"
                                    % (pages, ",".join(PA_SELECT), PA_PAGE,
                                       ("saved to raw/%s/pa_pages/, %d reused from an earlier run" % (DATASET, reused))
                                       if a.keep_raw else "streamed, not saved"),
           "retrieved": a.retrieved, "bytes": nbytes, "sha256": h.hexdigest(), "source_as_of": as_of, "state": "PA",
           "sha256_note": "sha256 of the page bodies concatenated in request order",
           "title": m.get("name"), "publisher": "Pennsylvania Department of State, Bureau of Corporations and Charitable Organizations",
           "metadata_url": "https://%s/api/views/%s.json" % (PA_DOMAIN, PA_ID),
           "licence": "%s (portal licence field; terms https://www.usa.gov/government-works)" % lic,
           "refresh": "Monthly (dataset Update Frequency field)", "gleif_ra": GLEIF_RA["PA"]["ra"]}
    stats = {"rows_source": total, "rows_read": rows, "entities_read": len(seen)}
    log("PA: %d rows, %d filings, %d kept (%.0fs)" % (rows, len(seen), len(kept), time.time() - t0))
    return [src], stats, as_of


def pa_addr(e, d):
    e["addr_kind"] = "published_address"
    e["street"] = street(d["address_line1"], d["address_line2"], "PA")
    e["city"] = s(d["city"])
    e["state"] = state2(d["state"])
    e["zip5"] = sr.zip5(d["zip"])
    e["lat"], e["lon"] = point(d["georeferenced_latitude__longitude"])


# ---------- Virginia ----------
VA_NEED = ["EntityID", "Name", "Status", "StatusReason", "Status Date", "IncorpDate", "IncorpState", "IndustryCode",
           "Street1", "Street2", "City", "State", "Zip"]


def va_record(d, label, screen, kept, seen, c):
    eid = s(d.get("EntityID"))
    if not eid:
        return
    eid = eid.upper()
    if eid in seen:
        c["duplicate_ids"] += 1
        return
    seen.add(eid)
    reason = s(d.get("StatusReason"))
    if reason and reason.upper() == "REJECTED":
        c["rejected_filings_dropped"] += 1
        return
    e = base("VA", eid, s(d.get("Name")), label, s(d.get("Status")), iso_any(d.get("IncorpDate")))
    e["status_reason"] = reason
    e["status_date"] = iso_any(d.get("Status Date"))
    e["jurisdiction"] = state2(d.get("IncorpState")) or s(d.get("IncorpState"))
    e["va_industry_code"] = s(d.get("IndustryCode"))
    if s(d.get("Street1")) or s(d.get("City")):
        e["addr_kind"] = "principal_office"
        e["street"] = street(d.get("Street1"), d.get("Street2"), "VA")
        e["city"] = s(d.get("City"))
        e["state"] = state2(d.get("State"))
        e["zip5"] = sr.zip5(d.get("Zip"))
    e = screen.consider(e)
    if e:
        kept[eid] = e


def xlsx_rows(path):
    """Yield each sheet1 row as a list of cell strings (shared strings resolved; dates stay Excel serials)."""
    z = zipfile.ZipFile(path)
    ss = []
    if "xl/sharedStrings.xml" in z.namelist():
        for _, el in ET.iterparse(z.open("xl/sharedStrings.xml")):
            if el.tag == XNS + "si":
                ss.append("".join(t.text or "" for t in el.findall(XNS + "t")) +
                          "".join(t.text or "" for t in el.findall(XNS + "r/" + XNS + "t")))
                el.clear()
    sheet_data = None
    for ev, el in ET.iterparse(z.open("xl/worksheets/sheet1.xml"), events=("start", "end")):
        if ev == "start":
            if el.tag == XNS + "sheetData":
                sheet_data = el
            continue
        if el.tag != XNS + "row":
            continue
        vals = []
        for cell in el.findall(XNS + "c"):
            ref = cell.get("r") or ""
            col = 0
            for ch in re.match(r"[A-Z]*", ref).group(0):
                col = col * 26 + (ord(ch) - 64)
            col = col - 1 if col else len(vals)
            t = cell.get("t")
            v = cell.find(XNS + "v")
            if t == "s" and v is not None:
                val = ss[int(v.text)]
            elif t == "inlineStr":
                val = "".join(x.text or "" for x in cell.iter(XNS + "t"))
            else:
                val = v.text if v is not None else ""
            while len(vals) < col:
                vals.append("")
            vals.append(val)
        yield vals
        if sheet_data is not None:
            sheet_data.clear()
    ss.clear()


def va_meta(pkg):
    """CKAN package metadata is not fetched: data.virginia.gov's robots.txt disallows /api/ (checked 2026-12-09)."""
    return None, None


def run_va(a, screen, out):
    kept, seen = {}, set()
    c = collections.Counter()
    srcs, stats_files = [], {}
    as_ofs = []
    for key, pkg, url, label in VA_FILES:
        if key not in a.va_files:
            continue
        lic, ckan_mod = va_meta(pkg)
        rows = 0
        if url.endswith(".csv"):
            if a.keep_raw:
                # --keep-raw: download to raw/ first (an earlier complete download is reused), then read from disk
                dest = os.path.join(a.raw_dir, "va_%s.csv" % key)
                nbytes, sha, lm = download(url, dest)
                resp = open(dest, "rb")
                hr = None
            else:
                # one pass; an interrupted stream stops the run (rerun it: the counts must come from one complete pass)
                resp = open_url(url, timeout=900)
                lm = http_date(resp.headers.get("Last-Modified"))
                hr = HashReader(resp)
            rd = csv.reader(io.TextIOWrapper(io.BufferedReader(hr, 1 << 20) if hr else resp, encoding="utf-8-sig",
                                             newline=""))
            hdr = [x.strip() for x in next(rd)]
            ix = {k: i for i, k in enumerate(hdr)}
            miss = [k for k in VA_NEED if k not in ix]
            if miss:
                raise SystemExit("VA %s header changed, missing %s" % (key, miss))
            for row in rd:  # RA-* columns are never read
                rows += 1
                d = {k: (row[ix[k]] if ix[k] < len(row) else None) for k in VA_NEED}
                va_record(d, label, screen, kept, seen, c)
                if rows % 250000 == 0:
                    log("VA %s: %d rows, %d kept" % (key, rows, len(kept)))
            resp.close()
            if hr:
                nbytes, sha = hr.n, hr.h.hexdigest()
                fname = os.path.basename(url) + " (streamed, not saved)"
            else:
                fname = os.path.basename(url) + " (saved to raw/%s/va_%s.csv)" % (DATASET, key)
        else:
            dest = os.path.join(a.raw_dir, "va_%s.xlsx" % key)
            nbytes, sha, lm = download(url, dest)
            it = xlsx_rows(dest)
            hdr = [x.strip() for x in next(it)]
            ix = {k: i for i, k in enumerate(hdr)}
            miss = [k for k in VA_NEED if k not in ix]
            if miss:
                raise SystemExit("VA %s header changed, missing %s" % (key, miss))
            for row in it:
                rows += 1
                d = {k: (row[ix[k]] if ix[k] < len(row) else None) for k in VA_NEED}
                va_record(d, label, screen, kept, seen, c)
            fname = os.path.basename(url)
        stats_files[key] = rows
        as_ofs.append(lm)
        log("VA %s: %d rows, last-modified %s, %d kept so far" % (key, rows, lm, len(kept)))
        srcs.append({"url": url, "file": fname, "retrieved": a.retrieved, "bytes": nbytes, "sha256": sha,
                     "source_as_of": lm, "source_as_of_note": "HTTP Last-Modified of the file (the SCC states no extract date)",
                     "state": "VA", "title": "SCC %s file" % label,
                     "publisher": "Virginia State Corporation Commission, Clerk's Office (data.virginia.gov)",
                     "metadata_url": VA_CKAN + pkg, "ckan_metadata_modified": ckan_mod,
                     "licence": "CKAN license_id 'notspecified' when last read (no licence named); the CKAN API is not "
                                "called because data.virginia.gov's robots.txt disallows /api/",
                     "refresh": "not stated; static snapshots",
                     "gleif_ra": GLEIF_RA["VA"]["ra"]})
    out["VA"] = kept
    for k, v in c.items():
        screen.c["VA"][k] += v
    stats = {"rows_source": sum(stats_files.values()), "rows_read": sum(stats_files.values()),
             "rows_by_file": stats_files, "entities_read": len(seen)}
    ok = [x for x in as_ofs if x]
    return srcs, stats, (min(ok) if ok else None)


# ---------- main ----------
FIELD_ORDER = ["registry_state", "entity_id", "name", "name_key", "type", "status", "status_reason", "status_date",
               "formed", "street", "city", "state", "zip5", "country", "addr_kind", "jurisdiction", "kw", "kept_by",
               "match", "county", "va_industry_code", "lat", "lon", "individual", "individual_basis"]


def is_active(e):
    if e["registry_state"] in ("IA", "PA"):
        return True
    return (e["status"] or "").upper() in ("ACTIVE", "PENDINACT")


ACTIVE_BASIS = {"IA": "dataset lists active entities only (per its title and description); no per-row status",
                "PA": "dataset lists current registrations only; no status column (the publisher notes it overstates "
                      "businesses still operating)",
                "VA": "Status is ACTIVE or PENDINACT (pending inactivation)"}


def load_gleif_ids():
    ids = collections.defaultdict(set)
    want = {v["ra"]: k for k, v in GLEIF_RA.items()}
    if not os.path.exists(GLEIF_ENTITIES):
        return ids
    with gzip.open(GLEIF_ENTITIES, "rt") as f:
        for line in f:
            if '"RA0006' not in line:
                continue
            d = json.loads(line)
            st = want.get(d.get("reg_authority_id"))
            if st and d.get("reg_entity_id"):
                ids[st].add(str(d["reg_entity_id"]).strip().lstrip("0").upper())
    return ids


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--raw-dir", default=DEFAULT_RAW)
    ap.add_argument("--stage-dir", default=DEFAULT_STAGE)
    ap.add_argument("--retrieved", default=dt.date.today().isoformat())
    ap.add_argument("--states", default=",".join(ORDER))
    ap.add_argument("--keep-raw", action="store_true")
    ap.add_argument("--va-files", default="llc,corp,lp,bt", help="subset of llc,corp,lp,bt (testing)")
    a = ap.parse_args()
    a.va_files = [x.strip() for x in a.va_files.split(",") if x.strip()]
    states = [x.strip().upper() for x in a.states.split(",") if x.strip()]
    os.makedirs(a.raw_dir, exist_ok=True)
    os.makedirs(a.stage_dir, exist_ok=True)

    keys = Keys(ENTITY_KEYS)
    given, surnames = samf.load_given_names(FAA_AIRCRAFT)
    gleif_ids = load_gleif_ids()
    log("entity keys built %s: %d name_zip5, %d name_state; given %d, surnames %d; GLEIF ids %s"
        % (keys.built, len(keys.nz), len(keys.ns), len(given), len(surnames),
           {k: len(v) for k, v in gleif_ids.items()}))
    screen = Screen(keys, given, surnames, gleif_ids)
    out, stats, srcs, as_of = {}, {}, [], {}
    runners = {"IA": run_ia, "PA": run_pa, "VA": run_va}
    for st in states:
        ck = os.path.join(a.raw_dir, "%s_done.json.gz" % st)   # checkpoint so a failed later state does not redo PA
        if os.path.exists(ck):
            with gzip.open(ck, "rt") as f:
                c = json.load(f)
            sl, stt, ao, out[st] = c["src"], c["stats"], c["as_of"], c["kept"]
            screen.c[st].update(c["counts"])
            log("%s: reused checkpoint (%d kept)" % (st, len(out[st])))
        else:
            sl, stt, ao = runners[st](a, screen, out)
            with gzip.open(ck + ".tmp", "wt") as f:
                json.dump({"src": sl, "stats": stt, "as_of": ao, "kept": out[st], "counts": dict(screen.c[st])}, f)
            os.replace(ck + ".tmp", ck)
        srcs += sl
        for k in ("kept", "individual_rows", "dropped_blank_or_redacted_name", "match_name_zip5", "match_name_state"):
            stt.setdefault(k, 0)
        stt.update({k: v for k, v in screen.c[st].items()})
        stt["person_rows_dropped"] = 0
        stats[st] = stt
        as_of[st] = ao

    # ---------- stage ----------
    stage_fn = os.path.join(a.stage_dir, "entities.jsonl.gz")
    tmp = stage_fn + ".tmp"
    n_out = 0
    match_by = collections.Counter()
    match_by_state = collections.defaultdict(collections.Counter)
    with gzip.open(tmp, "wt", encoding="utf-8") as f:
        for st in states:
            for eid in sorted(out[st]):
                e = out[st][eid]
                rec = {k: e.get(k) for k in FIELD_ORDER}
                f.write(json.dumps(rec, ensure_ascii=False, separators=(",", ":")) + "\n")
                n_out += 1
                match_by[e["match"] or "none"] += 1
                match_by_state[st][e["match"] or "none"] += 1
    os.replace(tmp, stage_fn)
    log("stage: %d rows -> %s; match %s" % (n_out, stage_fn, dict(match_by)))

    # ---------- web: counts by state x keyword ----------
    rows = []
    for st in states:
        ents = list(out[st].values())
        for kw in ["any"] + sr.KEYWORDS + ["entity_key_only"]:
            if kw == "any":
                sel = [e for e in ents if e["kw"]]
            elif kw == "entity_key_only":
                sel = [e for e in ents if not e["kw"]]
            else:
                sel = [e for e in ents if kw in e["kw"]]
            rows.append([st, kw, len(sel), sum(1 for e in sel if is_active(e)), sum(1 for e in sel if e["match"]),
                         sum(1 for e in sel if e.get("individual")), ACTIVE_BASIS[st]])
    web = {
        "dataset": DATASET,
        "title": "State business registries (Iowa, Pennsylvania, Virginia): aerospace, transport and logistics entity counts",
        "source_url": "; ".join([IA_URL, "https://%s/resource/%s.csv" % (PA_DOMAIN, PA_ID)] + [x[2] for x in VA_FILES]),
        "retrieved": a.retrieved,
        "source_as_of": min(v for v in as_of.values() if v),
        "note": ("Counts of registry entities whose name contains the keyword as a whole word (the same variants as the "
                 "state_registries table). 'any' = entities matching at least one keyword; an entity matching several "
                 "keywords is counted under each. 'entity_key_only' = entities kept only because their name matches a "
                 "company already resolved in the layer (name + ZIP or name + state), with no keyword. 'matched' = "
                 "entities whose name matches a resolved company. Iowa and Pennsylvania publish active/current lists "
                 "only; Virginia files include inactive records and 'active' uses the stated basis. source_as_of is the "
                 "oldest publisher date: " + ", ".join("%s %s" % (st, as_of[st]) for st in states) +
                 " (Virginia's files were last modified in late 2024). Entities whose name reads as a person's name "
                 "(sole proprietors and individual registrants) are counted as published; 'individual' is how many of "
                 "the counted entities carry individual = 1. No entity rows are published here; the full table is in "
                 "the stage file."),
        "cols": ["state", "keyword", "entities", "active", "matched", "individual", "active_basis"],
        "rows": rows,
    }
    with open(WEB_PATH, "w", encoding="utf-8") as f:
        json.dump(web, f, ensure_ascii=False, indent=1)
    log("web: %d rows -> %s (%d bytes)" % (len(rows), WEB_PATH, os.path.getsize(WEB_PATH)))

    # ---------- provenance ----------
    variants_txt = "; ".join("%s = %s" % (k, ", ".join(v)) for k, v in sr.KEYWORD_VARIANTS.items())
    indiv_total = sum(1 for st in states for e in out[st].values() if e.get("individual"))
    prov = {
        "dataset": DATASET,
        "title": "State business-entity registries (IA, PA, VA), aerospace/transport/logistics names and resolved-company matches",
        "publisher": "IA: Iowa Secretary of State (Iowa Data Hub); PA: Pennsylvania Department of State (data.pa.gov); "
                     "VA: Virginia State Corporation Commission (data.virginia.gov)",
        "sources": srcs,
        "licence": ("IA: CC BY 4.0 (https://creativecommons.org/licenses/by/4.0/), attribution to the Iowa Secretary of "
                    "State / Iowa Data Hub required | PA: Public Domain U.S. Government (portal licence field, "
                    "https://www.usa.gov/government-works) | VA: CKAN license_id 'notspecified'; no terms published "
                    "with the files, so redistribution terms are unconfirmed"),
        "refresh": "IA monthly (Data Hub updateFrequency); PA monthly (dataset Update Frequency field); VA not stated "
                   "(files last modified 2024-11/2024-12)",
        "filters": ("An entity is kept when (a) a name token (split on any character other than A-Z/0-9) is a listed "
                    "variant of one of the 15 keywords of state_registries.py: %s; or (b) its name matches a company the "
                    "layer already resolved (entity_keys.json.gz built %s): resolve.nm(name)|zip5 in name_zip5, else "
                    "resolve.nm(name)|address state, else resolve.nm(name)|registry state (IA, PA or VA) in name_state. "
                    "All statuses are kept (IA and PA are active/current-only lists; VA keeps ACTIVE, PENDINACT and "
                    "INACTIVE records) except VA rows whose StatusReason is 'Rejected' (filings the SCC rejected; never "
                    "entities). PA has one row per officer: rows are grouped per filing_number and the first row's "
                    "address is used (a later row fills an empty address). VA files are read LLC, Corporation, Limited "
                    "Partnership, Business Trust; an EntityID already seen is skipped. Rows with a blank or redacted name "
                    "are not staged; rows whose name reads as a person's name are staged as published and flagged "
                    "(person_rule). Registered-agent columns (IA "
                    "registered_agent/ra_*, VA RA-*), the IA home_office care-of name column and the PA officer columns "
                    "are never read or stored; the PA officer columns are never requested. Street lines are kept as "
                    "published (line 1 and line 2 joined with a space), including any care-of or name prefix."
                    % (variants_txt, keys.built)),
        "person_rule": ("Rows are kept as published and flagged, never dropped, blanked or masked for reading as a "
                        "person. A kept candidate gets individual = 1 when sam_fpds_entities.person_name_basis(name, "
                        "given, surnames) returns a reason ('initial', 'given_name' or 'given_first'; stored in "
                        "individual_basis); given names and surnames are counted in memory from the FAA registry stage "
                        "table's individual registrants. None of these sources marks sole proprietors or individuals "
                        "(Iowa says sole proprietorships are not registered), so the flag is name-based. Only candidates "
                        "(keyword or entity-key hits) are tested and counted. Street lines are not altered."),
        "person_rows_dropped": 0,
        "individual_rows": {"entities": indiv_total},
        "gleif_registration_authorities": GLEIF_RA,
        "tables": {"entities": {
            "rows_source": sum((stats[st].get("rows_source") or 0) for st in states),
            "rows_kept": n_out,
            "individual_rows": indiv_total,
            "rows_source_note": ("rows_source sums IA numRows (Data Hub metadata), PA count(*) (one row per officer; "
                                 "entities_read is the distinct filing_number count) and the rows read from the four VA "
                                 "files. by_state gives rows read, distinct ids, keep reasons, individual flags, blank-name drops, "
                                 "match counts and gleif_reg_id_in_registry (registry ids that are also a GLEIF "
                                 "reg_entity_id under the state's registration authority, leading zeros stripped)."),
            "by_state": stats,
            "match": dict(match_by),
            "match_by_state": {k: dict(v) for k, v in match_by_state.items()},
            "fields": {
                "registry_state": "state whose registry issued the record (IA, PA, VA): the state of registry",
                "entity_id": "registry id: IA corp_number, PA filing_number (10 digits, zero-padded as published), VA SCC EntityID (tab and padding stripped)",
                "name": "entity name as published (whitespace trimmed): IA legal_name, PA 'Business Name (Source)', VA Name",
                "name_key": "resolve.nm(name): normalised matching name",
                "type": "entity type as published: IA corporation_type (code - label), PA Type of Business Registration; VA has no type column, so the file the row came from: Limited Liability Company, Corporation, Limited Partnership or Business Trust",
                "status": "VA Status as published (ACTIVE, PENDINACT, INACTIVE); null for IA and PA (active/current-only lists without a status column)",
                "status_reason": "VA StatusReason as published (e.g. Active, Merged, Automatically Canceled - ...); null for IA and PA",
                "status_date": "VA Status Date, ISO; null for IA and PA",
                "formed": "ISO date: IA effective_date, PA creationdate, VA IncorpDate (Excel serials converted)",
                "street": "street line(s) of the address named in addr_kind as published (line 1 and line 2 joined with a space)", "city": "city of that address",
                "state": "2-letter state of that address (VA full state names converted); null when not a US state",
                "zip5": "first five digits of the published ZIP",
                "country": "IA ho_country as published (USA, CAN ...); null for PA and VA",
                "addr_kind": "which address street/city/state/zip5 come from: home_office (IA principal office), published_address (PA: the dataset's single address, not labelled further by the publisher), principal_office (VA)",
                "jurisdiction": "IA and PA: Domestic or Foreign from the entity type; VA: IncorpState (2-letter state of incorporation)",
                "kw": "list of the 15 keywords matched as whole words in the name (empty when kept only by entity-key match)",
                "kept_by": "keyword, entity_key or keyword+entity_key",
                "match": "first entity key matched in entity_keys.json.gz: name_zip5, else name_state (address state, then registry state); null when none. uei, dot and cage are not published by these registries",
                "county": "PA only: County Name as published",
                "va_industry_code": "VA only: SCC IndustryCode as published (SCC's own code list, e.g. '0 - General'; not NAICS)",
                "lat": "IA ho_latitude (geocoded by the Iowa Data Hub) or PA georeferenced point latitude (geocoded by the portal from the address); null for VA",
                "lon": "longitude, same basis as lat",
                "individual": "1 when the name reads as a person's name (person_rule), else 0",
                "individual_basis": "person_name_basis reason (initial, given_name, given_first); null when individual = 0",
            }}},
        "keys": ["name", "name_key", "street", "city", "state", "zip5", "entity_id (per registry_state; GLEIF reg_entity_id under the RA codes in gleif_registration_authorities)"],
        "gaps": [
            "Includes sole proprietors and individual registrants as published (name and registered address, street lines unaltered). individual = 1 marks entities whose name reads as a person's name; the test is name-based only (no registry flags individuals), so it can miss people with uncommon names and flag a few businesses named like a person. Filter on individual = 0 for organisations only.",
            "Virginia: the data.virginia.gov files are static snapshots last modified 2024-11-14 (corp, LP, BT xlsx) and 2024-12-02 (llc.csv); no newer bulk file was found on the portal, and the SCC's own data-sales download was not used. Licence is 'notspecified' on CKAN.",
            "Virginia llc.csv holds exactly 1,048,575 data rows (1,048,576 lines with the header), which is Excel's row limit: the publisher's export looks truncated, so Virginia LLCs past that row are missing. The script reads the whole file (all 420,668,445 bytes); nothing is cut on our side.",
            "Iowa effective_date is kept as published; a few are future dates (delayed-effective filings, e.g. 2027-01-01).",
            "Virginia General Partnership file (gp.xlsx) was not loaded: general partnerships are mostly unnamed or person-named partnerships. The Officer, Name History, Amendment, Merger and Reserved Name files were not loaded (Officer is people).",
            "Pennsylvania has no status column and the publisher notes the list overstates businesses still operating; the address is the dataset's single unlabelled address (often the registered office) and may not be the operating site.",
            "Iowa lists active entities only, so dissolved Iowa entities cannot be matched; %s Iowa entities publish no home-office address (by_state.IA.entities_without_address)." % (stats.get("IA", {}).get("entities_without_address"),),
            "None of the three registries publishes NAICS, UEI, CAGE or DOT numbers, so the sector filter is the name keyword rule only and matching is by name + ZIP/state.",
            "Whole-word keyword matching misses fused brand names and includes off-sector names ('air' in HVAC names, 'defense' in legal or self-defense names, 'fuel' in nutrition names), as in state_registries.",
            "The bulk files carry registered-agent (IA, VA) and care-of (IA home_office) columns; they are skipped while reading and never stored. The Iowa and Virginia downloads cannot exclude them server-side.",
        ],
        "script": "data/public/fetch/state_registries_ext.py",
    }
    with open(PROV_PATH, "w", encoding="utf-8") as f:
        json.dump(prov, f, ensure_ascii=False, indent=1)
    log("provenance -> %s" % PROV_PATH)

    for st in states:  # checkpoints only guard an interrupted run; a finished run must not be reused next time
        ck = os.path.join(a.raw_dir, "%s_done.json.gz" % st)
        if os.path.exists(ck):
            os.remove(ck)
    if not a.keep_raw:
        for fn in os.listdir(a.raw_dir):
            p = os.path.join(a.raw_dir, fn)
            if os.path.isfile(p):
                os.remove(p)
        log("raw files deleted")


if __name__ == "__main__":
    main()
