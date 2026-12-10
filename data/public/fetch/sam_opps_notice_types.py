#!/usr/bin/env python3
"""sam_opps_notice_types: SAM.gov Contract Opportunities by notice type (sources sought, special notice,
presolicitation, solicitation, combined synopsis/solicitation, award notice) for aviation, aircraft parts, metal
processing, fuel, refuelers, ground support and freight, posted in the last 18 months.

Source
    GSA, SAM.gov Data Services, public S3 bucket "falextracts" (object metadata privacy=Public), no key or login:
      https://s3.amazonaws.com/falextracts/Contract%20Opportunities/datagov/ContractOpportunitiesFullCSV.csv
    The same nightly full extract data/public/fetch/sam_opportunities.py reads (every active notice, about 228 MB,
    47 columns). The download is streamed with that script's RangeStream (byte-range resume) and filtered while
    reading. With --keep-raw the bytes are also written gzip-compressed to <cache>/raw/sam_opps_notice_types/
    ContractOpportunitiesFullCSV.csv.gz (plus a .meta.json sidecar with url, headers, bytes, sha256); --from-raw reads
    that copy instead of the network (sam_opportunities.py --keep-raw writes the same file and sidecar, which may be
    linked in). Its awardee parser, date/amount helpers and person screen are reused.

Filters (all must hold)
    type    Type is one of Sources Sought, Special Notice, Presolicitation, Solicitation,
            Combined Synopsis/Solicitation, Award Notice (as published in the Type column)
    posted  PostedDate on or after the retrieval date minus 18 months
    sector  NaicsCode starts with 3364, 3329, 3345 or equals 336992 332710 332811 332812 332813 488190 488119
            424720 324110 336212 333924 541330 541715; or ClassificationCode (PSC) starts with 15, 16, 28, V1, R4 or
            equals J015 J016 J028 1680 4930 3805 2320 9130 9140 6685 4210

segment_hint (first rule that holds, in this order)
    aero_parts   PSC 16xx or J016, or NAICS 3364xx or 3329xx
    processing   NAICS 332811-332813
    fuel         PSC 4930 9130 9140 3805 2320, or NAICS 324110 424720
    freight      PSC V1xx, or NAICS 488xxx
    electronics  NAICS 3345xx (not with a medical 65xx PSC), or PSC 58xx/59xx
    other        anything else. PSC R4xx is professional support services (program management, engineering
                 support, appraisals, medical coding ...), not freight, so R4xx alone gives 'other' and rows kept only
                 by an R4xx PSC are left out of the web file (R4_SEGMENT, R4_IN_WEB below).

Individual awardees and dropped fields
    Award notices are staged as published whatever the awardee is (owner decision 2026-12-09). Every row carries
    individual (0/1) and individual_basis: 1 when the parsed awardee reads as a person's name (shared screen
    sam_fpds_entities.person_name_basis, plus sam_opportunities.plain_name for unmatched two- or three-word names).
    Contact columns (titles, full names, e-mails, phones, faxes), the contracting office address, the place of
    performance street and the Description text are never read into the stage (they are not the awardee record).

Outputs
    stage  <stage-dir>/notices.jsonl.gz    one JSON object per kept notice
    stage  <stage-dir>/fetch_meta.json     source file, hash, counts (lets --from-stage rebuild web + provenance)
    web    data/public/web/sam_opps_notice_types.json   open notices, newest posted first, max 600
    prov   data/public/provenance/sam_opps_notice_types.json

Usage
    python3 data/public/fetch/sam_opps_notice_types.py [--stage-dir DIR] [--raw-dir DIR] [--retrieved YYYY-MM-DD]
        [--keep-raw | --from-raw] [--from-stage]
"""
import argparse
import collections
import csv
import datetime as dt
import gzip
import io
import json
import os
import re
import sys
import time
import urllib.parse

FETCH_DIR = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, FETCH_DIR)
import resolve  # noqa: E402  (imports build_db; nm())
import sam_fpds_entities as screen  # noqa: E402  (shared person-name screen)
import sam_opportunities as so  # noqa: E402  (download stream, awardee parser, helpers; not modified)

DATASET = "sam_opps_notice_types"
HOME = os.path.expanduser("~")
CACHE = os.path.join(HOME, "ATL", "public-data-cache")
REPO = os.path.abspath(os.path.join(FETCH_DIR, "..", "..", ".."))
DEFAULT_STAGE = os.path.join(CACHE, "stage", DATASET)
DEFAULT_RAW = os.path.join(CACHE, "raw", DATASET)
FAA_AIRCRAFT = os.path.join(CACHE, "stage", "faa_registry", "aircraft.jsonl.gz")
WEB_PATH = os.path.join(REPO, "data", "public", "web", DATASET + ".json")
PROV_PATH = os.path.join(REPO, "data", "public", "provenance", DATASET + ".json")
SOURCE_URL = so.S3 + urllib.parse.quote(so.CURRENT_KEY)
SOURCE_FILE = "ContractOpportunitiesFullCSV.csv"

TYPES = ("Sources Sought", "Special Notice", "Presolicitation", "Solicitation", "Combined Synopsis/Solicitation",
         "Award Notice")
MONTHS_BACK = 18
NAICS_PREFIX = ("3364", "3329", "3345")
NAICS_EXACT = {"336992", "332710", "332811", "332812", "332813", "488190", "488119", "424720", "324110", "336212",
               "333924", "541330", "541715"}
PSC_PREFIX = ("15", "16", "28", "V1", "R4")
PSC_EXACT = {"J015", "J016", "J028", "1680", "4930", "3805", "2320", "9130", "9140", "6685", "4210"}
R4_SEGMENT = "other"   # R4xx is professional support services, not freight
R4_IN_WEB = False      # rows kept only by an R4xx PSC stay out of the web file
WEB_MAX = 600
WEB_RECENT_DAYS = 60
TITLE_MAX = 200


def log(msg):
    print("[%s] %s" % (DATASET, msg), file=sys.stderr, flush=True)


def months_back(iso, n):
    d = dt.date.fromisoformat(iso)
    y, m = d.year, d.month - n
    while m <= 0:
        m += 12
        y -= 1
    day = min(d.day, [31, 29 if (y % 4 == 0 and (y % 100 or y % 400 == 0)) else 28, 31, 30, 31, 30, 31, 31, 30,
                      31, 30, 31][m - 1])
    return dt.date(y, m, day).isoformat()


def by_naics(code):
    return bool(code) and (code.startswith(NAICS_PREFIX) or code in NAICS_EXACT)


def by_psc(code):
    return bool(code) and (code.startswith(PSC_PREFIX) or code in PSC_EXACT)


def r4_only(naics, psc):
    return bool(psc) and psc.startswith("R4") and not by_naics(naics) and psc not in PSC_EXACT


def segment_hint(naics, psc):
    n, p = naics or "", psc or ""
    if p.startswith("16") or p == "J016" or n.startswith(("3364", "3329")):
        return "aero_parts"
    if n in ("332811", "332812", "332813"):
        return "processing"
    if p in ("4930", "9130", "9140", "3805", "2320") or n in ("324110", "424720"):
        return "fuel"
    if p.startswith("V1") or n.startswith("488") or (p.startswith("R4") and R4_SEGMENT == "freight"):
        return "freight"
    if (n.startswith("3345") and not p.startswith("65")) or p.startswith(("58", "59")):
        return "electronics"
    return "other"


def write_jsonl(path, rows):
    tmp = path + ".tmp"
    with gzip.open(tmp, "wt", encoding="utf-8") as f:
        for r in rows:
            f.write(json.dumps(r, ensure_ascii=False, separators=(",", ":")) + "\n")
    os.replace(tmp, path)


def read_jsonl(path):
    with gzip.open(path, "rt", encoding="utf-8") as f:
        return [json.loads(x) for x in f]


def stream(retrieved, cutoff, given, surnames, keys, raw_dir=None, keep_raw=False, from_raw=False):
    nz, ns, _names = keys
    rs, finish = so.open_source(SOURCE_URL, SOURCE_FILE, raw_dir, keep_raw, from_raw)
    hdr = rs.headers
    text = io.TextIOWrapper(io.BufferedReader(rs, buffer_size=1 << 20), encoding="utf-8",
                            errors="cp1252fallback", newline="")
    rd = csv.reader(text)
    header = next(rd)
    ix = {h: i for i, h in enumerate(header)}
    need = ["NoticeId", "Title", "Sol#", "Department/Ind.Agency", "Sub-Tier", "Office", "AAC Code", "PostedDate",
            "Type", "BaseType", "SetASideCode", "SetASide", "ResponseDeadLine", "NaicsCode", "ClassificationCode",
            "PopCity", "PopState", "PopZip", "PopCountry", "Active", "AwardNumber", "AwardDate", "Award$",
            "Awardee", "Link"]
    missing = [k for k in need if k not in ix]
    if missing:
        raise SystemExit("columns missing from header: %s" % missing)
    c, person_basis, seen, out = collections.Counter(), collections.Counter(), set(), []
    t0 = time.time()
    for row in rd:
        c["rows_source"] += 1
        if c["rows_source"] % 100000 == 0:
            log("%d rows, %.0f MB, %ds" % (c["rows_source"], rs.pos / 1e6, time.time() - t0))
        if len(row) != len(header):
            c["bad_width"] += 1
            continue
        g = lambda k: row[ix[k]].strip()  # noqa: E731
        nid = g("NoticeId")
        if not nid or nid in seen:
            c["no_id_or_dup"] += 1
            continue
        ntype = g("Type")
        if ntype not in TYPES:
            c["type_other"] += 1
            continue
        posted = so.iso_date(g("PostedDate"))
        if not posted or posted < cutoff:
            c["posted_before_cutoff_or_blank"] += 1
            continue
        naics, psc = g("NaicsCode"), g("ClassificationCode").upper()
        bn, bp = by_naics(naics), by_psc(psc)
        if not (bn or bp):
            continue
        c["sector_candidates"] += 1
        is_award = ntype == "Award Notice"
        aw = so.parse_awardee(g("Awardee")) if (is_award and g("Awardee")) else None
        has_name = bool(aw and not so.blank_name(aw["name"]))
        basis = None
        if has_name:
            country = "USA" if (aw["country"] or "USA") == "USA" else aw["country"]
            basis = screen.person_name_basis(aw["name"], given, surnames, country)
            if not basis and so.plain_name(aw["name"]):
                nk = resolve.nm(aw["name"])
                matched = bool(nk) and ((aw["zip5"] and (nk + "|" + aw["zip5"]) in nz) or
                                        (aw["state"] and (nk + "|" + aw["state"]) in ns))
                if not matched:
                    basis = "plain_name_unmatched"
            if basis:
                c["individual_rows"] += 1
                person_basis[basis] += 1
        elif aw:
            c["awardee_blank_or_placeholder"] += 1
        seen.add(nid)
        kept_by = "+".join(k for k, ok in (("naics", bn), ("psc", bp)) if ok)
        rec = {
            "notice_id": nid, "notice_type": ntype, "base_type": g("BaseType") or None,
            "posted_date": posted, "response_deadline_date": so.iso_date(g("ResponseDeadLine")),
            "title": (g("Title") or "")[:TITLE_MAX] or None, "sol_number": g("Sol#") or None,
            "department": g("Department/Ind.Agency") or None, "sub_tier": g("Sub-Tier") or None,
            "office": g("Office") or None, "aac_code": g("AAC Code") or None,
            "naics": naics or None, "psc": psc or None,
            "set_aside_code": g("SetASideCode") or None, "set_aside": g("SetASide") or None,
            "pop_city": g("PopCity") or None, "pop_state": g("PopState") or None,
            "pop_zip5": so.zip5(g("PopZip")), "pop_country": g("PopCountry") or None,
            "active": {"Yes": True, "No": False}.get(g("Active")),
            "segment_hint": segment_hint(naics, psc), "kept_by": kept_by, "r4_only": r4_only(naics, psc),
            "award_number": (g("AwardNumber") or None) if is_award else None,
            "award_date": so.iso_date(g("AwardDate")) if is_award else None,
            "award_amount_usd": so.money(g("Award$")) if is_award else None,
            "name": None, "city": None, "state": None, "zip5": None, "country": None, "awardee_parse": None,
            "link": g("Link") or None,
            "individual": 1 if basis else 0, "individual_basis": basis,
        }
        if has_name:
            rec.update({"name": aw["name"], "city": aw["city"], "state": aw["state"], "zip5": aw["zip5"],
                        "country": aw["country"], "awardee_parse": aw["parse"]})
        out.append(rec)
    text.close()
    finish()
    info = {"url": SOURCE_URL, "file": SOURCE_FILE, "bytes": rs.pos, "sha256": rs.sha.hexdigest(),
            "source_as_of_http": so.iso_date(hdr.get("x-amz-meta-lastmodifieddate", "")),
            "last_modified_http": hdr.get("last-modified")}
    log("done: %s" % json.dumps(dict(c)))
    return out, info, dict(c), dict(person_basis)


def build_outputs(notices, meta):
    retrieved = meta["retrieved"]
    newest_posted = max((n["posted_date"] for n in notices if n["posted_date"]), default=None)
    recent = (dt.date.fromisoformat(retrieved) - dt.timedelta(days=WEB_RECENT_DAYS)).isoformat()
    cand, excluded_title, excluded_r4 = [], 0, 0
    for n in notices:
        if n["notice_type"] == "Award Notice":
            continue
        dl = n["response_deadline_date"]
        if not ((dl and dl >= retrieved) or (not dl and n["posted_date"] >= recent)):
            continue
        if n["r4_only"] and not R4_IN_WEB:
            excluded_r4 += 1
            continue
        if so.WEB_TITLE_EXCLUDE.search(n["title"] or "") or so.WEB_TITLE_EXCLUDE.search(n["department"] or "") \
                or so.WEB_TITLE_EXCLUDE.search(n["office"] or ""):
            excluded_title += 1
            continue
        cand.append(n)
    cand.sort(key=lambda n: (n["posted_date"], n["response_deadline_date"] or ""), reverse=True)
    cols = ["notice_type", "posted_date", "response_deadline_date", "title", "department", "office", "naics", "psc",
            "segment_hint", "place_state"]
    rows = [[n["notice_type"], n["posted_date"], n["response_deadline_date"], n["title"], n["department"],
             n["office"], n["naics"], n["psc"], n["segment_hint"], n["pop_state"]] for n in cand[:WEB_MAX]]
    seg_web = collections.Counter(r[8] for r in rows)
    web = {
        "dataset": DATASET,
        "title": "Open federal notices for aviation, aircraft parts, metal processing, fuel, ground support and freight "
                 "(SAM.gov Contract Opportunities snapshot)",
        "source_url": SOURCE_URL,
        "retrieved": retrieved,
        "source_as_of": newest_posted,
        "note": ("Snapshot of the SAM.gov Contract Opportunities full extract as of %s (newest posted date in the "
                 "file). Notices of type Sources Sought, Special Notice, Presolicitation, Solicitation or Combined "
                 "Synopsis/Solicitation in the sector NAICS/PSC list that are open: response deadline on or after "
                 "%s, or no deadline and posted in the %d days before it. Newest posted first, %d of %d open "
                 "notices. Award notices are in the stage table only. segment_hint is a rule on NAICS/PSC "
                 "(aero_parts, processing, fuel, freight, electronics, other), not a reading of the notice. "
                 "Deadline is the calendar date as published (time and UTC offset dropped); titles cut at %d "
                 "characters. %d notices kept only by a professional-support PSC (R4xx) and %d whose title or "
                 "agency name carries a topic the layer keeps out of web files are not listed. State is the place "
                 "of performance."
                 % (newest_posted, retrieved, WEB_RECENT_DAYS, len(rows), len(cand), TITLE_MAX, excluded_r4,
                    excluded_title)),
        "cols": cols,
        "rows": rows,
    }
    with open(WEB_PATH, "w", encoding="utf-8") as f:
        json.dump(web, f, ensure_ascii=False, separators=(",", ":"))

    tc = collections.Counter(n["notice_type"] for n in notices)
    sc = collections.Counter(n["segment_hint"] for n in notices)
    kb = collections.Counter(n["kept_by"] for n in notices)
    awards_named = sum(1 for n in notices if n["name"])
    fields = {
        "notice_id": "SAM.gov notice id (NoticeId); unique per row",
        "notice_type": "notice type (Type) as published: one of " + ", ".join(TYPES),
        "base_type": "type of the original notice (BaseType)",
        "posted_date": "date posted (PostedDate), ISO date",
        "response_deadline_date": "response due date (ResponseDeadLine), ISO date; time of day and UTC offset dropped",
        "title": "notice title (Title), cut at %d characters" % TITLE_MAX,
        "sol_number": "solicitation number (Sol#)",
        "department": "department or independent agency (Department/Ind.Agency)",
        "sub_tier": "sub-tier agency (Sub-Tier)", "office": "contracting office name (Office)",
        "aac_code": "activity address code of the office (AAC Code)",
        "naics": "NAICS code as published (NaicsCode)", "psc": "product/service code (ClassificationCode), upper case",
        "set_aside_code": "set-aside code (SetASideCode)", "set_aside": "set-aside description (SetASide)",
        "pop_city": "place of performance city (PopCity)", "pop_state": "place of performance state (PopState)",
        "pop_zip5": "place of performance ZIP, first 5 digits (PopZip)",
        "pop_country": "place of performance country code (PopCountry)",
        "active": "Active flag as published (the full extract holds active notices)",
        "segment_hint": "rule on NAICS/PSC: aero_parts (PSC 16xx/J016, NAICS 3364xx/3329xx), processing (NAICS "
                        "332811-332813), fuel (PSC 4930/9130/9140/3805/2320, NAICS 324110/424720), freight (PSC "
                        "V1xx, NAICS 488xxx), electronics (NAICS 3345xx without a 65xx medical PSC, PSC 58xx/59xx), "
                        "other; first match in that order",
        "kept_by": "which sector filter kept the row: naics, psc or naics+psc",
        "r4_only": "true when the only qualifying code is an R4xx PSC (professional support services)",
        "award_number": "award / contract number (AwardNumber), award notices only",
        "award_date": "award date (AwardDate), ISO date, award notices only",
        "award_amount_usd": "award amount in US dollars (Award$) when a plain number, else null (fill value "
                            "999999999999 is null); includes IDIQ ceilings, do not sum blindly",
        "name": "awardee company name parsed from the free-text Awardee (award notices only); null when blank or a "
                "placeholder",
        "city": "awardee city parsed from Awardee, when separable", "state": "awardee state (2-letter) from Awardee",
        "zip5": "awardee ZIP5 from Awardee", "country": "awardee country code from Awardee",
        "awardee_parse": "how Awardee was split (sam_opportunities.parse_awardee): name_only, name_city, "
                         "name_street, name_street_city, unsplit",
        "link": "public sam.gov page for the notice (Link)",
        "individual": "1 when the parsed awardee name reads as a person's name (see person_rule), else 0; 0 on "
                      "notices with no awardee. The row is kept as published either way",
        "individual_basis": "why individual is 1: initial, given_name, given_first (sam_fpds_entities.person_name_basis) "
                            "or plain_name_unmatched; null when individual is 0",
    }
    prov = {
        "dataset": DATASET,
        "title": "SAM.gov Contract Opportunities by notice type: aviation, parts, processing, fuel, ground support "
                 "and freight (last 18 months)",
        "publisher": "U.S. General Services Administration (GSA), SAM.gov Data Services",
        "source_url": SOURCE_URL,
        "sources": [{"url": meta["source"]["url"], "file": SOURCE_FILE, "retrieved": retrieved,
                     "bytes": meta["source"]["bytes"], "sha256": meta["source"]["sha256"],
                     "source_as_of": newest_posted,
                     "object_lastmodifieddate": meta["source"]["source_as_of_http"]}],
        "source_as_of": newest_posted,
        "source_as_of_note": "newest PostedDate among all rows of the file read; the S3 object metadata "
                             "lastmodifieddate is also given",
        "landing_url": so.LANDING,
        "licence": "Public federal data on SAM.gov Data Services (object metadata privacy=Public); U.S. Government "
                   "work, not subject to U.S. copyright (17 U.S.C. 105). SAM.gov terms of use: " + so.TERMS,
        "refresh": "the full extract is rewritten nightly; rerun the script (daily or weekly) to refresh",
        "filters": ("Streamed the whole current extract. Kept a notice when Type is Sources Sought, Special Notice, "
                    "Presolicitation, Solicitation, Combined Synopsis/Solicitation or Award Notice; PostedDate is on "
                    "or after %s (retrieval date minus 18 months); and NaicsCode starts with 3364, 3329 or 3345 or "
                    "equals 336992 332710 332811 332812 332813 488190 488119 424720 324110 336212 333924 541330 "
                    "541715, or the PSC starts with 15, 16, 28, V1 or R4 or equals J015 J016 J028 1680 4930 3805 "
                    "2320 9130 9140 6685 4210. Award notices are kept whatever the awardee is; individual flags an "
                    "awardee that reads as a person."
                    % meta["cutoff"]),
        "tables": {"notices": {"rows_source": meta["counts"].get("rows_source"), "rows_kept": len(notices),
                               "fields": fields, "notice_type_counts": dict(tc), "segment_hint_counts": dict(sc),
                               "kept_by_counts": dict(kb), "award_notices_with_named_awardee": awards_named,
                               "individual_rows": sum(n.get("individual", 0) for n in notices),
                               "r4_only_rows": sum(1 for n in notices if n["r4_only"])}},
        "keys": ["notice_id", "award_number (USAspending PIID)", "name + zip5 / state (awardee)", "naics", "psc",
                 "aac_code"],
        "person_rule": ("Rows are kept as published and flagged, never dropped or blanked (owner decision "
                        "2026-12-09). individual = 1 when the parsed awardee name reads as an individual's name "
                        "(sam_fpds_entities.person_name_basis with given names and surnames counted from the FAA "
                        "registry stage table), or is two or three plain words with no business word and no "
                        "entity-key match (sam_opportunities.plain_name, basis plain_name_unmatched); "
                        "individual_basis gives the reason. Contact columns (names, e-mails, phones, faxes), the "
                        "office address and Description are not the awardee record and are never read into the stage."),
        "person_rows_dropped": 0,
        "individual_rows": {"notices": sum(n.get("individual", 0) for n in notices)},
        "individual_basis_counts": meta["person_basis"],
        "source_counts": meta["counts"],
        "web": {"rows": len(rows), "open_candidates": len(cand), "r4_only_excluded": excluded_r4,
                "title_excluded": excluded_title, "segment_hint_counts": dict(seg_web),
                "rule": "non-award notices with deadline >= retrieved or (no deadline and posted within %d days); "
                        "newest posted first; max %d" % (WEB_RECENT_DAYS, WEB_MAX)},
        "gaps": [
            "Includes sole proprietors and individual registrants as published: award notices whose awardee is a "
            "person are staged with the awardee name and any city, state and ZIP the Awardee text carries, flagged "
            "individual=1 (owner decision 2026-12-09). The extract has no business-type column for the awardee, so "
            "the flag rests on the name screen alone; the web file lists no award notices. Filter individual=0 for "
            "organisations only.",
            "The full extract holds only active notices; notices archived in the last 18 months are in the yearly "
            "archive files (about 1.1 GB each) that sam_opportunities.py reads, not here.",
            "No awardee UEI or CAGE in the extract; awardee matching is by parsed name + ZIP5 / state only.",
            "Awardee is free text; city/state/ZIP are parsed when the text carries them (see awardee_parse).",
            "PSC R4xx (named in the brief as freight) is professional support services; R4xx-only rows are staged "
            "with segment_hint 'other' and left out of the web file.",
            "NAICS 3345xx includes many VA medical-equipment buys; those with a 65xx PSC get segment_hint 'other'.",
            "segment_hint is a code rule, not a reading of the notice text.",
            "The SAM.gov Get Opportunities API (more fields) needs an API key and was not used.",
        ],
        "script": "data/public/fetch/%s.py" % DATASET,
    }
    with open(PROV_PATH, "w", encoding="utf-8") as f:
        json.dump(prov, f, ensure_ascii=False, indent=1)
    log("notices %d; web %d of %d open (r4 excluded %d, title excluded %d)"
        % (len(notices), len(rows), len(cand), excluded_r4, excluded_title))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--stage-dir", default=DEFAULT_STAGE)
    ap.add_argument("--retrieved", default=dt.date.today().isoformat())
    ap.add_argument("--raw-dir", default=DEFAULT_RAW)
    ap.add_argument("--keep-raw", action="store_true",
                    help="also write the file read, gzip-compressed, to --raw-dir (with a .meta.json sidecar)")
    ap.add_argument("--from-raw", action="store_true",
                    help="read the copy kept by an earlier --keep-raw run instead of the network")
    ap.add_argument("--from-stage", action="store_true", help="rebuild web + provenance from the stage files")
    a = ap.parse_args()
    os.makedirs(a.stage_dir, exist_ok=True)
    meta_path = os.path.join(a.stage_dir, "fetch_meta.json")
    if a.from_stage:
        meta = json.load(open(meta_path))
        build_outputs(read_jsonl(os.path.join(a.stage_dir, "notices.jsonl.gz")), meta)
        return
    cutoff = months_back(a.retrieved, MONTHS_BACK)
    given, surnames = screen.load_given_names(FAA_AIRCRAFT)
    log("person screen: %d given names, %d surnames; posted cutoff %s" % (len(given), len(surnames), cutoff))
    nz, ns, names, built = so.load_entity_keys()
    notices, info, counts, pb = stream(a.retrieved, cutoff, given, surnames, (nz, ns, names), a.raw_dir, a.keep_raw,
                                       a.from_raw)
    write_jsonl(os.path.join(a.stage_dir, "notices.jsonl.gz"), notices)
    meta = {"retrieved": a.retrieved, "cutoff": cutoff, "source": info, "counts": counts, "person_basis": pb,
            "entity_keys_built": built,
            "raw_kept": os.path.join(a.raw_dir, SOURCE_FILE + ".gz") if (a.keep_raw or a.from_raw) else None}
    with open(meta_path, "w") as f:
        json.dump(meta, f, indent=1)
    build_outputs(notices, meta)


if __name__ == "__main__":
    main()
