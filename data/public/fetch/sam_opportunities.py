#!/usr/bin/env python3
"""sam_opportunities: SAM.gov Contract Opportunities (solicitations, pre-solicitations, sources sought, award notices)
for aerospace, aviation, MRO, logistics and fuel work, from the keyless public extracts on SAM.gov Data Services.

Source
    GSA, SAM.gov Data Services, public S3 bucket "falextracts" (object metadata privacy=Public), no key or login:
      current  https://s3.amazonaws.com/falextracts/Contract%20Opportunities/datagov/ContractOpportunitiesFullCSV.csv
               every active notice, rewritten nightly (about 228 MB, 47 columns)
      archive  https://s3.amazonaws.com/falextracts/Contract%20Opportunities/Archived%20Data/FY<yyyy>_archived_opportunities.csv
               notices archived in that fiscal year, same 47 columns. File names come from the keyless listing
               https://sam.gov/api/prod/fileextractservices/v1/api/listfiles?domain=Contract%20Opportunities/Archived%20Data
               By default this script reads the most recent complete fiscal year (FY<current-1>, about 1.07 GB) and the
               current partial fiscal year file when it is listed.
    Every file is streamed over HTTP (with byte-range resume on a dropped connection) and filtered while reading.
    With --keep-raw the bytes read are also written, gzip-compressed as they arrive, to <cache>/raw/sam_opportunities/
    <file>.gz with a <file>.gz.meta.json sidecar (url, HTTP headers, bytes, sha256 of the uncompressed bytes);
    --from-raw reads those files instead of the network. Text is UTF-8 with stray Windows-1252 bytes; those bytes are
    decoded as cp1252.

Filters (a notice is kept when any one holds)
    naics   NaicsCode starts with 3364, 4811, 4812, 4881, 484, 4885, 4931, 492, 48832, 48833, or equals one of
            336992 332992 332993 332994 334511 334220 333924 811310 811219 424710 424720 454310 447190 457110 457120
            457210 532411 522220 532490 541330 541715 541712 561210 (the layer's five sectors)
    psc     ClassificationCode starts with 15, 16, 17, 28, 29 (aircraft, airframe parts, aircraft components, ground
            handling equipment, engines, engine accessories), J015 J016 J017 J028 J029 (maintenance of those),
            K015 K016 (modification), L015 L016 (technical representative), V1, V2 (transport of things, travel)
    entity  an award notice whose parsed awardee name + ZIP5 or name + state is a key the layer already resolved
            (<cache>/entity_keys.json.gz)
    A notice id seen in an earlier file is not read again (order: current, current-FY archive, prior-FY archive).

Individual awardees and dropped fields
    Award notices are staged as published whatever the awardee is (owner decision 2026-12-09). Every row of both
    tables carries individual (0/1) and individual_basis: 1 when the parsed awardee name reads as a person's name
    (shared screen sam_fpds_entities.person_name_basis, or plain_name below for an unmatched two- or three-word
    name). The awardee field has no business-type column, so the name test is the only person test.
    The contracting-officer contact columns (titles, full names, e-mails, phones, faxes), the contracting office's
    street address and the long Description text are never read into the stage (they are not the awardee record).
    Awardee values that are blank, a bare ZIP, or a placeholder (N/A, NONE, TBD, VARIOUS ..., REDACTED ...) give
    no awards row; the notice itself is kept.

Outputs
    stage  <stage-dir>/notices.jsonl.gz   one JSON object per kept notice
    stage  <stage-dir>/awards.jsonl.gz    one JSON object per kept award notice with a company awardee
    stage  <stage-dir>/fetch_meta.json    source files, hashes, counts (lets --from-stage rebuild the web/provenance)
    web    data/public/web/sam_opportunities.json      open sector solicitations, nearest response deadline first
    prov   data/public/provenance/sam_opportunities.json

Usage
    python3 data/public/fetch/sam_opportunities.py [--stage-dir DIR] [--raw-dir DIR] [--retrieved YYYY-MM-DD]
        [--archive-fy 2026,2027 | --no-archive] [--keep-raw | --from-raw] [--from-stage]
"""
import argparse
import codecs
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

FETCH_DIR = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, FETCH_DIR)
import resolve  # noqa: E402  (imports build_db; used for nm())
import sam_fpds_entities as screen  # noqa: E402  (shared person-name screen)

DATASET = "sam_opportunities"
UA = "public-data-fetch/1.0"
HOME = os.path.expanduser("~")
CACHE = os.path.join(HOME, "ATL", "public-data-cache")
REPO = os.path.abspath(os.path.join(FETCH_DIR, "..", "..", ".."))
DEFAULT_STAGE = os.path.join(CACHE, "stage", DATASET)
DEFAULT_RAW = os.path.join(CACHE, "raw", DATASET)
ENTITY_KEYS = os.path.join(CACHE, "entity_keys.json.gz")
FAA_AIRCRAFT = os.path.join(CACHE, "stage", "faa_registry", "aircraft.jsonl.gz")
WEB_PATH = os.path.join(REPO, "data", "public", "web", DATASET + ".json")
PROV_PATH = os.path.join(REPO, "data", "public", "provenance", DATASET + ".json")

S3 = "https://s3.amazonaws.com/falextracts/"
CURRENT_KEY = "Contract Opportunities/datagov/ContractOpportunitiesFullCSV.csv"
ARCHIVE_KEY = "Contract Opportunities/Archived Data/FY%d_archived_opportunities.csv"
LISTFILES = ("https://sam.gov/api/prod/fileextractservices/v1/api/listfiles?domain="
             "Contract%20Opportunities/Archived%20Data")
LANDING = "https://sam.gov/data-services/Contract%20Opportunities/datagov?privacy=Public"
TERMS = "https://sam.gov/about/terms-of-use"

NAICS_PREFIX = ("3364", "4811", "4812", "4881", "484", "4885", "4931", "492", "48832", "48833")
NAICS_EXACT = {"336992", "332992", "332993", "332994", "334511", "334220", "333924", "811310", "811219", "424710",
               "424720", "454310", "447190", "457110", "457120", "457210", "532411", "522220", "532490", "541330",
               "541715", "541712", "561210"}
PSC_PREFIX = ("15", "16", "17", "28", "29", "J015", "J016", "J017", "J028", "J029", "K015", "K016", "L015", "L016",
              "V1", "V2")
# notice types that still take responses (web file)
OPEN_TYPES = {"Solicitation", "Combined Synopsis/Solicitation", "Presolicitation", "Sources Sought"}
WEB_MAX = 1500
# titles carrying topics the layer keeps out of web files are left out of the web table
WEB_TITLE_EXCLUDE = re.compile(r"\b(court|legal|law\b|enforcement|violation|penalt|citation|injur|sanction|litigat|"
                               r"attorney|prosecut|forensic|prison|detention|jail|justice)", re.I)
PLACEHOLDER = re.compile(r"^(N/?A|NONE|NULL|TBD|TBA|UNKNOWN|NOT APPLICABLE|NOT AVAILABLE|REDACTED.*|WITHHELD.*|"
                         r"VARIOUS.*|MULTIPLE.*|SEE .*|.*\bAWARDEES\b.*|MISC.*|NO AWARD.*|CANCEL.*)$")
LEGAL_TOKENS = {"INC", "INCORPORATED", "LLC", "LC", "CORP", "CORPORATION", "CO", "COMPANY", "LTD", "LIMITED", "LP",
                "LLP", "PLLC", "PC", "PLC", "GMBH", "AG", "SA", "BV", "NV", "SRL", "SARL", "ULC", "PTY", "LTDA", "LLLP"}
ADDR_TAIL = re.compile(r"^(?P<pre>.*?\S)\s+(?:(?P<st>[A-Z]{2})\s+)?(?P<zip>\d{5})(?:-?\d{4})?(?:\s+(?P<cc>[A-Z]{3}))?\s*$")


def log(msg):
    print("[sam_opportunities] " + msg, file=sys.stderr, flush=True)


def _cp1252_fallback(e):
    b = e.object[e.start:e.start + 1]
    try:
        return b.decode("cp1252"), e.start + 1
    except UnicodeDecodeError:
        return b.decode("latin-1"), e.start + 1


codecs.register_error("cp1252fallback", _cp1252_fallback)


def http_json(url, tries=4):
    for attempt in range(1, tries + 1):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": UA})
            with urllib.request.urlopen(req, timeout=120) as r:
                return json.loads(r.read().decode("utf-8"))
        except (urllib.error.URLError, OSError, ValueError) as e:
            if attempt == tries:
                raise
            log("listing error %s, retry %d" % (e, attempt))
            time.sleep(5 * attempt)


def head(url):
    req = urllib.request.Request(url, method="HEAD", headers={"User-Agent": UA})
    with urllib.request.urlopen(req, timeout=120) as r:
        return {k.lower(): v for k, v in r.headers.items()}


class RangeStream(io.RawIOBase):
    """Read-only byte stream over an HTTP object; reopens with a Range header after a dropped connection.
    Keeps a running SHA-256 and byte count of exactly the bytes handed to the reader."""

    def __init__(self, url, tries=8, tee=None):
        self.url, self.tries, self.pos, self.sha, self.resp, self.headers = url, tries, 0, hashlib.sha256(), None, {}
        self.tee = tee  # optional binary file (e.g. a gzip writer) that receives a copy of every byte read
        self._open()

    def _open(self):
        hdr = {"User-Agent": UA}
        if self.pos:
            hdr["Range"] = "bytes=%d-" % self.pos
        req = urllib.request.Request(self.url, headers=hdr)
        self.resp = urllib.request.urlopen(req, timeout=300)
        if self.pos and self.resp.status != 206:
            raise IOError("server ignored Range on resume")
        if not self.headers:
            self.headers = {k.lower(): v for k, v in self.resp.headers.items()}

    def readable(self):
        return True

    def readinto(self, b):
        for attempt in range(1, self.tries + 1):
            try:
                data = self.resp.read(len(b))
                break
            except (urllib.error.URLError, OSError, ConnectionError) as e:
                if attempt == self.tries:
                    raise
                log("stream error at byte %d (%s), resuming in %ds" % (self.pos, e, 5 * attempt))
                time.sleep(5 * attempt)
                try:
                    self.resp.close()
                except Exception:
                    pass
                self._open()
        n = len(data)
        b[:n] = data
        self.pos += n
        self.sha.update(data)
        if self.tee is not None and n:
            self.tee.write(data)
        return n

    def close(self):
        try:
            if self.resp:
                self.resp.close()
        finally:
            super().close()


class RawFileStream(io.RawIOBase):
    """Same interface as RangeStream (pos, sha, headers) over a raw file kept by --keep-raw (<file>.gz plus its
    .meta.json sidecar). sha is the SHA-256 of the uncompressed bytes, i.e. of the file as published."""

    def __init__(self, gz_path):
        meta = json.load(open(gz_path + ".meta.json"))
        self.url, self.headers, self.pos, self.sha = meta["url"], meta.get("headers") or {}, 0, hashlib.sha256()
        self.expect_sha = meta.get("sha256")
        self.f = gzip.open(gz_path, "rb")

    def readable(self):
        return True

    def readinto(self, b):
        data = self.f.read(len(b))
        n = len(data)
        b[:n] = data
        self.pos += n
        self.sha.update(data)
        return n

    def close(self):
        try:
            self.f.close()
        finally:
            super().close()


def raw_paths(raw_dir, label):
    gz = os.path.join(raw_dir, label + ".gz")
    return gz, gz + ".meta.json"


def open_source(url, label, raw_dir=None, keep_raw=False, from_raw=False):
    """Return (stream, finish). stream reads the file as published (network, or the kept raw copy with --from-raw);
    finish() closes it and, with --keep-raw, moves the gzip copy into place and writes its sidecar."""
    if from_raw:
        gz, _ = raw_paths(raw_dir, label)
        if not os.path.exists(gz):
            raise SystemExit("--from-raw: %s is missing (run once with --keep-raw)" % gz)
        rs = RawFileStream(gz)

        def finish():
            if rs.expect_sha and rs.sha.hexdigest() != rs.expect_sha:
                raise SystemExit("%s: sha256 differs from its sidecar" % gz)
        return rs, finish
    tee = None
    if keep_raw:
        os.makedirs(raw_dir, exist_ok=True)
        gz, side = raw_paths(raw_dir, label)
        tee = gzip.open(gz + ".part", "wb", compresslevel=6)
    rs = RangeStream(url, tee=tee)

    def finish():
        if tee is None:
            return
        tee.close()
        os.replace(gz + ".part", gz)
        with open(side, "w") as f:
            json.dump({"url": url, "file": label, "bytes": rs.pos, "sha256": rs.sha.hexdigest(),
                       "headers": rs.headers, "gzip_bytes": os.path.getsize(gz)}, f, indent=1)
        log("raw kept: %s (%d bytes gzip of %d)" % (gz, os.path.getsize(gz), rs.pos))
    return rs, finish


def iso_date(s):
    """First 10 characters when they form a valid YYYY-MM-DD date (the source gives dates, datetimes and
    datetimes with UTC offsets; the calendar date as published is kept, the offset is not applied)."""
    s = (s or "").strip()
    if len(s) >= 10 and re.match(r"^\d{4}-\d{2}-\d{2}", s):
        try:
            dt.date(int(s[:4]), int(s[5:7]), int(s[8:10]))
            return s[:10]
        except ValueError:
            return None
    return None


def money(s):
    s = (s or "").strip().replace("$", "").replace(",", "")
    if re.match(r"^-?\d+(\.\d+)?$", s):
        v = round(float(s), 2)
        return None if v >= 999999999999 else v  # 999,999,999,999 is a fill value, not an amount
    return None


def zip5(s):
    m = re.match(r"^\s*(\d{5})(?:-?\d{4})?\s*$", s or "")
    return m.group(1) if m else None


def sector_naics(code):
    return bool(code) and (code.startswith(NAICS_PREFIX) or code in NAICS_EXACT)


def sector_psc(code):
    return bool(code) and code.upper().startswith(PSC_PREFIX)


def _plain(tok):
    return re.sub(r"[^A-Z]", "", tok.upper())


def parse_awardee(raw):
    """Split the free-text Awardee into name / street / city / state / zip5 / country.
    Formats seen: 'NAME' alone; 'NAME City ST 12345 USA'; 'NAME 123 STREET City ST 12345-6789 USA'; 'NAME CITY 12345'.
    The name ends before a street number (digits followed by a word), else at the last legal-form word (INC, LLC,
    CORP ...), else before a trailing run of mixed-case city words after an upper-case name. When none applies the
    name may still contain the city: parse='unsplit'."""
    s = re.sub(r"\s+", " ", (raw or "")).strip()
    out = {"name": None, "street": None, "city": None, "state": None, "zip5": None, "country": None, "parse": None}
    if not s:
        return out
    m = ADDR_TAIL.match(s)
    if not m:
        out["name"], out["parse"] = s, "name_only"
        return out
    out["state"], out["zip5"], out["country"] = m.group("st"), m.group("zip"), m.group("cc")
    toks = m.group("pre").split(" ")
    # street number: an all-digit token after the first token that is followed by a non-digit word
    for i in range(1, len(toks) - 1):
        if toks[i].isdigit() and not toks[i + 1].isdigit():
            out["name"] = " ".join(toks[:i])
            rest = toks[i:]
            j = len(rest)
            while j > 1 and re.match(r"^[A-Z][a-z][A-Za-z.'-]*$", rest[j - 1]):
                j -= 1
            if j < len(rest):
                out["street"], out["city"], out["parse"] = " ".join(rest[:j]), " ".join(rest[j:]), "name_street_city"
            else:
                out["street"], out["parse"] = " ".join(rest), "name_street"
            return out
    legal = [i for i, t in enumerate(toks) if _plain(t) in LEGAL_TOKENS or re.sub(r"[^A-Z]", "", t.upper()) == "LLC"]
    if legal and legal[-1] < len(toks) - 1 and legal[-1] > 0:
        j = legal[-1]
        out["name"], out["city"], out["parse"] = " ".join(toks[:j + 1]), " ".join(toks[j + 1:]), "name_city"
        return out
    j = len(toks)
    while j > 1 and re.match(r"^[A-Z][a-z][A-Za-z.'-]*$", toks[j - 1]):
        j -= 1
    if 0 < j < len(toks) and not any(re.search(r"[a-z]", t) for t in toks[:j]):
        out["name"], out["city"], out["parse"] = " ".join(toks[:j]), " ".join(toks[j:]), "name_city"
        return out
    out["name"], out["parse"] = " ".join(toks), "unsplit"
    return out


PLAIN_BLOCK = screen.BUSINESS_WORDS | screen.LEGAL_FORM_ABBREV | resolve.LEGAL


def plain_name(name):
    """Extra screen on top of the shared one: two or three letters-only words (a 'LAST, FIRST' comma form counts),
    no digit or &, and no business or legal-form word. Such an awardee is treated as a person unless its name + ZIP5
    or name + state is a resolved entity key (the free-text Awardee has no business-type column to tell)."""
    if re.search(r"[0-9&@/]", name or ""):
        return False
    toks = [t for t in re.split(r"[^\w]+", (name or "").upper().replace(".", "").replace("'", "")) if t]
    return 2 <= len(toks) <= 3 and all(t.isalpha() and t.isascii() for t in toks) and not (set(toks) & PLAIN_BLOCK)


def blank_name(name):
    if not name or not re.search(r"[A-Za-z]{2}", name):
        return True
    return bool(PLACEHOLDER.match(name.strip().upper().rstrip(".")))


def load_entity_keys():
    d = json.load(gzip.open(ENTITY_KEYS, "rt"))
    names = {k.rsplit("|", 1)[0] for k in d["name_state"]} | {k.rsplit("|", 1)[0] for k in d["name_zip5"]}
    return set(d["name_zip5"]), set(d["name_state"]), names, d.get("built")


def stream_file(url, label, seen, keys, given, surnames, notices, awards, counts, raw_dir=None, keep_raw=False,
                from_raw=False):
    """Read one CSV (network, or the kept raw copy), keep sector / matched notices not seen before. Returns source
    info."""
    nz, ns, names = keys
    rs, finish = open_source(url, label, raw_dir, keep_raw, from_raw)
    hdr_meta = rs.headers
    text = io.TextIOWrapper(io.BufferedReader(rs, buffer_size=1 << 20), encoding="utf-8",
                            errors="cp1252fallback", newline="")
    rd = csv.reader(text)
    header = next(rd)
    ix = {h: i for i, h in enumerate(header)}
    need = ["NoticeId", "Title", "Sol#", "Department/Ind.Agency", "Sub-Tier", "Office", "PostedDate", "Type",
            "BaseType", "ArchiveType", "ArchiveDate", "SetASideCode", "SetASide", "ResponseDeadLine", "NaicsCode",
            "ClassificationCode", "PopCity", "PopState", "PopZip", "PopCountry", "Active", "AwardNumber",
            "AwardDate", "Award$", "Awardee", "Link"]
    missing = [c for c in need if c not in ix]
    if missing:
        raise SystemExit("%s: columns missing from header: %s" % (label, missing))
    c = collections.Counter()
    t0 = time.time()
    for row in rd:
        c["rows"] += 1
        if c["rows"] % 100000 == 0:
            log("%s: %d rows, %.0f MB, %ds" % (label, c["rows"], rs.pos / 1e6, time.time() - t0))
        if len(row) != len(header):
            c["bad_width"] += 1
            continue
        g = lambda k: row[ix[k]].strip()  # noqa: E731
        nid = g("NoticeId")
        if not nid:
            c["no_id"] += 1
            continue
        if nid in seen:
            c["dup_notice"] += 1
            continue
        naics, psc = g("NaicsCode"), g("ClassificationCode").upper()
        by_naics, by_psc = sector_naics(naics), sector_psc(psc)
        is_award = g("Type") == "Award Notice" or g("BaseType") == "Award Notice" or bool(g("Awardee").strip())
        aw = parse_awardee(g("Awardee")) if g("Awardee").strip() else None
        match, nk = None, None
        if aw and not blank_name(aw["name"]):
            nk = resolve.nm(aw["name"])
            if nk:
                us = (aw["country"] or "USA") == "USA"
                if aw["zip5"] and (nk + "|" + aw["zip5"]) in nz:
                    match = "name_zip5"
                elif us and aw["state"] and (nk + "|" + aw["state"]) in ns:
                    match = "name_state"
        if not (by_naics or by_psc or match):
            continue
        c["kept_candidate"] += 1
        person = None
        if aw and not blank_name(aw["name"]):
            person = screen.person_name_basis(aw["name"], given, surnames, "USA" if (aw["country"] or "USA") == "USA" else aw["country"])
            if not person and not match and plain_name(aw["name"]):
                person = "plain_name_unmatched"
        if person:
            counts["individual_basis_" + person] += 1
            c["individual"] += 1
        seen.add(nid)
        basis = "+".join(b for b, ok in (("naics", by_naics), ("psc", by_psc), ("entity", bool(match))) if ok)
        active = {"Yes": True, "No": False}.get(g("Active"))
        rec = {
            "notice_id": nid, "title": g("Title") or None, "sol_number": g("Sol#") or None,
            "notice_type": g("Type") or None, "base_type": g("BaseType") or None,
            "archive_type": g("ArchiveType") or None,
            "posted_date": iso_date(g("PostedDate")), "response_deadline": iso_date(g("ResponseDeadLine")),
            "archive_date": iso_date(g("ArchiveDate")), "active": active,
            "department": g("Department/Ind.Agency") or None, "sub_tier": g("Sub-Tier") or None,
            "office": g("Office") or None,
            "naics": naics or None, "psc": psc or None,
            "set_aside_code": g("SetASideCode") or None, "set_aside": g("SetASide") or None,
            "pop_city": g("PopCity") or None, "pop_state": g("PopState") or None, "pop_zip5": zip5(g("PopZip")),
            "pop_country": g("PopCountry") or None,
            "is_award": is_award,
            "award_number": g("AwardNumber") or None if is_award else None,
            "award_date": iso_date(g("AwardDate")) if is_award else None,
            "award_amount": money(g("Award$")) if is_award else None,
            "awardee_name": None, "awardee_city": None, "awardee_state": None, "awardee_zip5": None,
            "awardee_country": None,
            "link": g("Link") or None, "kept_by": basis, "source_file": label,
            "individual": 1 if person else 0, "individual_basis": person,
        }
        if aw and not blank_name(aw["name"]):
            rec.update({"awardee_name": aw["name"], "awardee_city": aw["city"], "awardee_state": aw["state"],
                        "awardee_zip5": aw["zip5"], "awardee_country": aw["country"]})
        elif aw:
            c["awardee_blank_or_placeholder"] += 1
        notices.append(rec)
        if is_award and aw and not blank_name(aw["name"]):
            ad = rec["award_date"]
            awards.append({
                "notice_id": nid, "name": aw["name"], "street": aw["street"], "city": aw["city"],
                "state": aw["state"], "zip5": aw["zip5"], "country": aw["country"], "uei": None,
                "name_key": nk, "match": match, "name_key_known": bool(nk and nk in names),
                "awardee_parse": aw["parse"],
                "award_amount": rec["award_amount"], "award_date": ad, "year": int(ad[:4]) if ad else None,
                "award_number": rec["award_number"], "naics": rec["naics"], "psc": rec["psc"],
                "department": rec["department"], "sub_tier": rec["sub_tier"], "office": rec["office"],
                "set_aside": rec["set_aside"], "notice_type": rec["notice_type"], "title": rec["title"],
                "kept_by": basis, "source_file": label,
                "individual": rec["individual"], "individual_basis": person,
            })
    text.close()
    finish()
    info = {"url": url, "file": label, "bytes": rs.pos, "sha256": rs.sha.hexdigest(),
            "source_as_of": iso_date(hdr_meta.get("x-amz-meta-lastmodifieddate", "")),
            "last_modified_http": hdr_meta.get("last-modified"), "rows_source": c["rows"],
            "counts": dict(c)}
    log("%s done: %s" % (label, json.dumps(dict(c))))
    return info


def write_jsonl(path, rows):
    tmp = path + ".tmp"
    with gzip.open(tmp, "wt", encoding="utf-8") as f:
        for r in rows:
            f.write(json.dumps(r, ensure_ascii=False, separators=(",", ":")) + "\n")
    os.replace(tmp, path)


def read_jsonl(path):
    with gzip.open(path, "rt", encoding="utf-8") as f:
        return [json.loads(x) for x in f]


def pick_archive_fys(retrieved):
    d = dt.date.fromisoformat(retrieved)
    cur_fy = d.year + 1 if d.month >= 10 else d.year
    listing = http_json(LISTFILES)
    have = {o["displayKey"] for o in listing["_embedded"]["customS3ObjectSummaryList"]}
    fys = [fy for fy in (cur_fy - 1, cur_fy) if "FY%d_archived_opportunities.csv" % fy in have]
    return fys, sorted(have)


def build_outputs(notices, awards, meta):
    retrieved = meta["retrieved"]
    # ---------------- web: open sector solicitations ----------------
    web_rows, excluded_title = [], 0
    cand = [n for n in notices if (("naics" in n["kept_by"]) or ("psc" in n["kept_by"]))
            and n["notice_type"] in OPEN_TYPES and n["active"] is not False
            and n["response_deadline"] and n["response_deadline"] >= retrieved]
    cand.sort(key=lambda n: (n["response_deadline"], -(int((n["posted_date"] or "0000-00-00").replace("-", "")))))
    for n in cand:
        if WEB_TITLE_EXCLUDE.search(n["title"] or ""):
            excluded_title += 1
            continue
        # a sub-tier whose name carries an excluded topic word is not shown (department only)
        sub = n["sub_tier"] if not WEB_TITLE_EXCLUDE.search(n["sub_tier"] or "") else None
        agency = " / ".join(x for x in (n["department"], sub) if x)
        if WEB_TITLE_EXCLUDE.search(agency):
            excluded_title += 1
            continue
        web_rows.append([n["response_deadline"], (n["title"] or "")[:160], n["notice_type"], agency, n["naics"],
                         n["psc"], n["set_aside"], n["pop_state"], n["posted_date"], n["link"]])
        if len(web_rows) >= WEB_MAX:
            break
    src_as_of = min(s["source_as_of"] for s in meta["sources"] if s.get("source_as_of"))
    cur = [s for s in meta["sources"] if s["file"] == "ContractOpportunitiesFullCSV.csv"][0]
    web = {
        "dataset": DATASET,
        "title": "Open federal solicitations in the aerospace, MRO, logistics and fuel sectors (SAM.gov Contract Opportunities)",
        "source_url": S3 + urllib.parse.quote(CURRENT_KEY),
        "retrieved": retrieved,
        "source_as_of": cur["source_as_of"],
        "note": ("Active SAM.gov notices of type Solicitation, Combined Synopsis/Solicitation, Presolicitation or "
                 "Sources Sought whose NAICS or PSC is in the layer's sector list and whose response deadline is on "
                 "or after the retrieval date; nearest deadline first (ties: most recently posted first), first %d "
                 "of %d. Deadline is the calendar date as published (time and UTC offset dropped). Titles cut at 160 "
                 "characters; %d notices whose title or department name carries a topic the layer keeps out of web files are left out. "
                 "Agency is department / sub-tier (department only where the sub-tier name carries such a topic word). State is the place of performance. Source file as of %s."
                 % (WEB_MAX, len(cand), excluded_title, cur["source_as_of"])),
        "cols": ["deadline", "title", "type", "agency", "naics", "psc", "set_aside", "state", "posted", "link"],
        "rows": web_rows,
    }
    os.makedirs(os.path.dirname(WEB_PATH), exist_ok=True)
    with open(WEB_PATH, "w", encoding="utf-8") as f:
        json.dump(web, f, ensure_ascii=False, separators=(",", ":"))
    meta["web_rows"] = len(web_rows)
    meta["web_candidates"] = len(cand)
    meta["web_title_excluded"] = excluded_title

    # ---------------- provenance ----------------
    mc = collections.Counter(a["match"] for a in awards)
    kb = collections.Counter(n["kept_by"] for n in notices)
    sf = collections.Counter(n["source_file"] for n in notices)
    parse_c = collections.Counter(a["awardee_parse"] for a in awards)
    known = sum(1 for a in awards if a["name_key_known"])
    rows_source = sum(s["rows_source"] for s in meta["sources"])
    nf = {
        "notice_id": "SAM.gov notice id (NoticeId, 32 hex characters); unique per row of this table",
        "title": "notice title as published (Title)",
        "sol_number": "solicitation number (Sol#) as published",
        "notice_type": "notice type (Type): Solicitation, Combined Synopsis/Solicitation, Presolicitation, Sources Sought, "
                       "Special Notice, Award Notice, Justification, Modification/Amendment/Cancel, ...",
        "base_type": "type of the original notice (BaseType)",
        "archive_type": "archiving rule (ArchiveType): auto15, autocustom, manual ...",
        "posted_date": "date posted (PostedDate), ISO date",
        "response_deadline": "response due date (ResponseDeadLine), ISO date; the time of day and UTC offset are dropped",
        "archive_date": "date the notice is or was archived (ArchiveDate), ISO date",
        "active": "Active flag (true for every row of the current file; archived rows carry the source value)",
        "department": "department or independent agency name (Department/Ind.Agency)",
        "sub_tier": "sub-tier agency name (Sub-Tier)",
        "office": "contracting office name (Office)",
        "naics": "NAICS code as published (NaicsCode); usually 6 digits, a few notices give 2 to 5 digits",
        "psc": "product/service code (ClassificationCode), upper case; some notices give only the 2-character group",
        "set_aside_code": "set-aside code (SetASideCode)", "set_aside": "set-aside description (SetASide)",
        "pop_city": "place of performance city (PopCity)", "pop_state": "place of performance state (PopState)",
        "pop_zip5": "place of performance ZIP, first 5 digits (PopZip)",
        "pop_country": "place of performance country code (PopCountry)",
        "is_award": "true when Type or BaseType is Award Notice or an awardee is given",
        "award_number": "award / contract number (AwardNumber), award notices only; joins to USAspending PIID",
        "award_date": "award date (AwardDate), ISO date, award notices only",
        "award_amount": "award amount in US dollars (Award$) as published when it is a plain number, else null (the fill "
                        "value 999999999999 is null); award notices only. Amounts are as entered by the contracting "
                        "office and include IDIQ/multiple-award ceilings (tens of billions), so do not sum blindly",
        "awardee_name": "awardee company name parsed from the free-text Awardee (see awards.awardee_parse); null when "
                        "blank or a placeholder",
        "awardee_city": "awardee city parsed from Awardee, when separable", "awardee_state": "awardee state parsed from Awardee",
        "awardee_zip5": "awardee ZIP5 parsed from Awardee", "awardee_country": "awardee country code parsed from Awardee",
        "link": "public sam.gov page for the notice (Link)",
        "kept_by": "which filter kept the row: naics, psc, entity, joined with +",
        "source_file": "source file name the row came from",
        "individual": "1 when the parsed awardee name reads as a person's name (see person_rule), else 0; 0 on notices "
                      "with no awardee. The row is kept as published either way",
        "individual_basis": "why individual is 1: initial, given_name, given_first (sam_fpds_entities.person_name_basis) "
                            "or plain_name_unmatched; null when individual is 0",
    }
    af = {
        "notice_id": "SAM.gov notice id of the award notice (joins notices.notice_id)",
        "name": "awardee company name parsed from Awardee", "street": "awardee street when the Awardee text carries one",
        "city": "awardee city when separable from the name", "state": "awardee state (2-letter) from Awardee",
        "zip5": "awardee ZIP5 from Awardee", "country": "awardee country code from Awardee (USA, ...)",
        "uei": "always null: the public extract has no awardee UEI column",
        "name_key": "resolve.nm(name)",
        "match": "first entity key the row matches: name_zip5, name_state or null (no uei/dot/cage in this source)",
        "name_key_known": "true when name_key equals the normalised name of any resolved entity, whatever its ZIP "
                          "or state (looser than match; for integration triage only)",
        "awardee_parse": "how the Awardee text was split: name_only (no address in the text), name_city, name_street, "
                         "name_street_city, unsplit (city may still be inside name)",
        "award_amount": "award amount in US dollars (Award$), null when not a plain number",
        "award_date": "award date, ISO date", "year": "calendar year of award_date (int)",
        "award_number": "award / contract number (AwardNumber)", "naics": "NAICS code of the notice",
        "psc": "product/service code of the notice", "department": "department or independent agency name",
        "sub_tier": "sub-tier agency name", "office": "contracting office name", "set_aside": "set-aside description",
        "notice_type": "notice type", "title": "notice title", "kept_by": "naics, psc, entity joined with +",
        "source_file": "source file name",
        "individual": "1 when the awardee name reads as a person's name (see person_rule), else 0; kept as published",
        "individual_basis": "initial, given_name, given_first or plain_name_unmatched; null when individual is 0",
    }
    gaps = [
        "Includes sole proprietors and individual registrants as published: award notices whose awardee is a person are "
        "staged with the awardee name and any street, city, state and ZIP the Awardee text carries, flagged individual=1 "
        "(owner decision 2026-12-09). The awardee field has no business-type column, so the flag rests on the name "
        "screen alone: a person whose name the screen does not recognise stays individual=0, and a short company name "
        "can be flagged (plain_name_unmatched). Filter individual=0 for organisations only.",
        "No awardee UEI, CAGE or DUNS in the public extract: awards.uei is always null and matching uses the parsed "
        "awardee name + ZIP5 / state only. Joining award_number to USAspending PIID would add the UEI (not done here).",
        "Awardee is free text. In the archived and older rows it is often the name alone (no address), which gives no "
        "ZIP or state to match on; name_key_known flags a name-only hit for triage.",
        "Description text and point-of-contact columns are deliberately not staged.",
        "Only the most recent complete fiscal year archive and the current partial-year archive are read; FY2020-FY2025 "
        "archives (about 1.1 GB each) are listed keyless and can be added with --archive-fy.",
        "The SAM.gov Get Opportunities API (which carries more fields) needs an API key and was not used.",
    ]
    gaps += meta.get("extra_gaps", [])
    prov = {
        "dataset": DATASET,
        "title": "SAM.gov Contract Opportunities (current active notices and archived notices by fiscal year)",
        "publisher": "U.S. General Services Administration (GSA), SAM.gov Data Services",
        "sources": [{"url": s["url"], "file": s["file"], "retrieved": retrieved, "bytes": s["bytes"],
                     "sha256": s["sha256"], "source_as_of": s["source_as_of"]} for s in meta["sources"]],
        "source_as_of_note": "source_as_of is the object metadata lastmodifieddate the publisher stamps on each file "
                             "(the current file is rewritten nightly; archives were last rewritten on that date).",
        "listing_url": LISTFILES,
        "landing_url": LANDING,
        "licence": "Public federal data on SAM.gov Data Services (object metadata privacy=Public); U.S. Government work, "
                   "not subject to U.S. copyright (17 U.S.C. 105). SAM.gov terms of use: " + TERMS + " (not read in full).",
        "refresh": "current file nightly; fiscal-year archive files rewritten periodically (last %s)"
                   % max(s["source_as_of"] or "" for s in meta["sources"] if s["file"] != "ContractOpportunitiesFullCSV.csv")
                   if len(meta["sources"]) > 1 else "current file nightly",
        "filters": ("Every row of each file is streamed and a notice is kept when (a) NaicsCode starts with 3364, 4811, "
                    "4812, 4881, 484, 4885, 4931, 492, 48832 or 48833 or equals one of 336992 332992 332993 332994 "
                    "334511 334220 333924 811310 811219 424710 424720 454310 447190 457110 457120 457210 532411 "
                    "522220 532490 541330 541715 541712 561210; or (b) ClassificationCode (PSC) starts with 15, 16, "
                    "17, 28, 29, J015, J016, J017, J028, J029, K015, K016, L015, L016, V1 or V2 (aircraft, airframe "
                    "and aircraft components, ground handling equipment, engines and engine accessories, their "
                    "maintenance/modification/technical support, transport of things and travel); or (c) it is an "
                    "award notice whose parsed awardee name + ZIP5 or name + state is a resolved entity key. Files are "
                    "read in the order current, current-FY archive, prior-FY archive and a notice id already kept is "
                    "skipped later. Award notices are kept whatever the awardee is; individual flags an awardee "
                    "that reads as a person. awards holds the kept award notices whose awardee is named (not blank or "
                    "a placeholder)."),
        "tables": {
            "notices": {"rows_source": rows_source, "rows_kept": len(notices), "fields": nf,
                        "individual_rows": sum(n.get("individual", 0) for n in notices),
                        "kept_by_counts": dict(kb), "rows_by_source_file": dict(sf)},
            "awards": {"rows_source": sum(1 for n in notices if n["is_award"]), "rows_kept": len(awards),
                       "individual_rows": sum(a.get("individual", 0) for a in awards),
                       "fields": af, "match_counts": {str(k): v for k, v in mc.items()},
                       "name_key_known": known, "awardee_parse_counts": dict(parse_c),
                       "rows_source_note": "rows_source here = kept notices flagged is_award; rows_kept leaves out "
                                           "award notices whose awardee is blank or a placeholder"},
        },
        "keys": ["notice_id", "award_number (USAspending PIID)", "name + zip5 / state (awardee)", "naics", "psc"],
        "entity_keys_built": meta.get("entity_keys_built"),
        "person_rule": ("Rows are kept as published and flagged, never dropped or blanked (owner decision "
                        "2026-12-09). individual = 1 on a notice and its awards row when the parsed awardee name "
                        "reads as an individual's name (sam_fpds_entities.person_name_basis with given names and "
                        "surnames counted from the FAA registry stage table), or is two or three plain words with no "
                        "business or legal-form word and no entity-key match (basis plain_name_unmatched; catches "
                        "'LAST, FIRST' and given names the FAA-derived list lacks, at the cost of some short company "
                        "names); individual_basis gives the reason. The contracting-officer contact columns, the "
                        "contracting office street address and Description are not the awardee record and are never "
                        "staged."),
        "person_rows_dropped": 0,
        "individual_rows": {"notices": sum(n.get("individual", 0) for n in notices),
                            "awards": sum(a.get("individual", 0) for a in awards)},
        "individual_basis_counts": {k[len("individual_basis_"):]: v for k, v in meta["counts"].items()
                                    if k.startswith("individual_basis_")},
        "source_counts": {s["file"]: s["counts"] for s in meta["sources"]},
        "web": {"rows": len(web_rows), "candidates": len(cand), "title_excluded": excluded_title,
                "rule": "open solicitation-type notices in the sector NAICS/PSC with response deadline >= retrieved, "
                        "nearest deadline first, max %d" % WEB_MAX},
        "gaps": gaps,
        "script": "data/public/fetch/%s.py" % DATASET,
    }
    with open(PROV_PATH, "w", encoding="utf-8") as f:
        json.dump(prov, f, ensure_ascii=False, indent=1)
    log("web rows %d of %d candidates; awards %d (match %s); notices %d"
        % (len(web_rows), len(cand), len(awards), dict(mc), len(notices)))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--stage-dir", default=DEFAULT_STAGE)
    ap.add_argument("--retrieved", default=dt.date.today().isoformat())
    ap.add_argument("--archive-fy", default="auto", help="comma list of fiscal years, or auto")
    ap.add_argument("--no-archive", action="store_true")
    ap.add_argument("--raw-dir", default=DEFAULT_RAW)
    ap.add_argument("--keep-raw", action="store_true",
                    help="also write each file read, gzip-compressed, to --raw-dir (with a .meta.json sidecar)")
    ap.add_argument("--from-raw", action="store_true",
                    help="read the files kept by an earlier --keep-raw run instead of the network")
    ap.add_argument("--from-stage", action="store_true", help="rebuild web + provenance from the stage files")
    a = ap.parse_args()
    os.makedirs(a.stage_dir, exist_ok=True)
    meta_path = os.path.join(a.stage_dir, "fetch_meta.json")
    if a.from_stage:
        meta = json.load(open(meta_path))
        build_outputs(read_jsonl(os.path.join(a.stage_dir, "notices.jsonl.gz")),
                      read_jsonl(os.path.join(a.stage_dir, "awards.jsonl.gz")), meta)
        return

    given, surnames = screen.load_given_names(FAA_AIRCRAFT)
    log("person screen: %d given names, %d surnames" % (len(given), len(surnames)))
    nz, ns, names, built = load_entity_keys()
    log("entity keys: %d name_zip5, %d name_state (built %s)" % (len(nz), len(ns), built))

    extra_gaps = []
    files = [(S3 + urllib.parse.quote(CURRENT_KEY), "ContractOpportunitiesFullCSV.csv")]
    if not a.no_archive:
        if a.archive_fy == "auto" and a.from_raw:
            fys = sorted(int(m.group(1)) for m in (re.match(r"^FY(\d{4})_archived_opportunities\.csv\.gz$", x)
                                                   for x in os.listdir(a.raw_dir)) if m)
        elif a.archive_fy == "auto":
            fys, _ = pick_archive_fys(a.retrieved)
        else:
            fys = [int(x) for x in a.archive_fy.split(",") if x.strip()]
        for fy in sorted(fys, reverse=True):
            files.append((S3 + urllib.parse.quote(ARCHIVE_KEY % fy), "FY%d_archived_opportunities.csv" % fy))

    seen, notices, awards, counts, sources = set(), [], [], collections.Counter(), []
    for url, label in files:
        log("streaming %s" % label)
        try:
            sources.append(stream_file(url, label, seen, (nz, ns, names), given, surnames, notices, awards, counts,
                                       a.raw_dir, a.keep_raw, a.from_raw))
        except Exception as e:  # one archive failing must not lose the rest
            if label == "ContractOpportunitiesFullCSV.csv":
                raise
            log("%s failed: %s (skipped)" % (label, e))
            extra_gaps.append("%s could not be streamed on %s (%s); skipped." % (label, a.retrieved, type(e).__name__))

    write_jsonl(os.path.join(a.stage_dir, "notices.jsonl.gz"), notices)
    write_jsonl(os.path.join(a.stage_dir, "awards.jsonl.gz"), awards)
    meta = {"retrieved": a.retrieved, "sources": sources, "counts": dict(counts), "extra_gaps": extra_gaps,
            "entity_keys_built": built,
            "raw_kept": {s["file"]: os.path.join(a.raw_dir, s["file"] + ".gz") for s in sources}
            if (a.keep_raw or a.from_raw) else None}
    with open(meta_path, "w") as f:
        json.dump(meta, f, indent=1)
    build_outputs(notices, awards, meta)


if __name__ == "__main__":
    main()
