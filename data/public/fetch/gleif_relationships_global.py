#!/usr/bin/env python3
"""gleif_relationships_global: GLEIF Level 2 parent links worldwide, sized per parent, joined to the US LEI stage.

Purpose
    A subsidiary of a large group must not be ranked as a small independent. GLEIF Level 2 relationship records
    (accounting-consolidation parents, reported by the child entity) say which LEI consolidates which, including
    FOREIGN parents of US companies. This dataset counts, for every parent LEI, its children worldwide and in the US,
    and lists the parent links of every US LEI already staged by gleif_lei (which this script reads, never rebuilds).

Source
    GLEIF Golden Copy, Level 2 relationship records (RR 2.1), CSV zip (about 25 MB), open data under CC0 1.0. The file
    URL changes with every publish, so it is read from the index API each run:
        https://goldencopy.gleif.org/api/v2/golden-copies/publishes/latest   (data.rr.full_file.csv)
    Parent names for parents that are NOT in the US stage come from the keyless GLEIF API, 200 LEIs per call,
    at most 2 calls per second:
        https://api.gleif.org/api/v1/lei-records?filter[lei]=<lei>,<lei>,...&page[size]=200
    Legal-form codes are named with GLEIF's ISO 20275 ELF code list (CSV link found on its page, as gleif_lei does).

Method
    1. Download the RR zip to <cache>/raw/gleif_relationships_global/ (reused when the size matches the index).
    2. Stream it (zipfile + csv.reader, nothing extracted). Keep links whose type is IS_DIRECTLY_CONSOLIDATED_BY or
       IS_ULTIMATELY_CONSOLIDATED_BY and whose relationship status is ACTIVE. Fund-management, sub-fund, feeder and
       branch links are not ownership-consolidation links and are not used.
    3. Read the US LEI set (legal or headquarters address in the US) from <cache>/stage/gleif_lei/entities.jsonl.gz.
    4. Per parent: distinct children worldwide, distinct US children (all, and excluding category FUND), distinct
       direct and ultimate children.
    5. us_children: one row per ACTIVE consolidation link whose child is a US LEI, with the parent's counts.
    6. parent_names: every parent of a US child that is not in the US stage, named from the GLEIF API.
    7. Individuals are kept as published and flagged: individual = 1 when the entity a row describes is category
       SOLE_PROPRIETOR (GLEIF's flag for natural persons trading) or its name reads as a person's name (shared screen
       sam_fpds_entities.person_name_basis, which tests US names only); individual_basis gives the reason.
       us_children rows also carry parent_individual / parent_individual_basis.

Outputs
    stage  <cache>/stage/gleif_relationships_global/parents.jsonl.gz, us_children.jsonl.gz, parent_names.jsonl.gz
    web    data/public/web/gleif_relationships_global.json   (largest groups by US non-fund subsidiaries; no LEIs)
    prov   data/public/provenance/gleif_relationships_global.json
    Raw zip deleted after staging unless --keep-raw.

Usage
    python3 data/public/fetch/gleif_relationships_global.py [--raw-dir DIR] [--stage-dir DIR] [--keep-raw]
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
import urllib.parse
import urllib.request
import zipfile

DATASET = "gleif_relationships_global"
UA = "ATL-public-data/1.0"
HOME = os.path.expanduser("~")
FETCH_DIR = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.abspath(os.path.join(FETCH_DIR, "..", "..", ".."))
CACHE = os.path.join(HOME, "ATL", "public-data-cache")
DEFAULT_RAW = os.path.join(CACHE, "raw", DATASET)
DEFAULT_STAGE = os.path.join(CACHE, "stage", DATASET)
US_STAGE = os.path.join(CACHE, "stage", "gleif_lei", "entities.jsonl.gz")
ENTITY_KEYS = os.path.join(CACHE, "entity_keys.json.gz")
FAA_AIRCRAFT = os.path.join(CACHE, "stage", "faa_registry", "aircraft.jsonl.gz")
WEB_PATH = os.path.join(REPO, "data", "public", "web", DATASET + ".json")
PROV_PATH = os.path.join(REPO, "data", "public", "provenance", DATASET + ".json")
SCRIPT_REL = "data/public/fetch/" + DATASET + ".py"

INDEX_URL = "https://goldencopy.gleif.org/api/v2/golden-copies/publishes/latest"
API_URL = "https://api.gleif.org/api/v1/lei-records"
LANDING = "https://www.gleif.org/en/lei-data/gleif-golden-copy/download-the-golden-copy"
LICENCE_URL = "https://www.gleif.org/en/about/open-data"
API_BATCH = 200
API_MIN_INTERVAL = 0.6  # seconds between API calls (< 2 per second)
WEB_TOP = 1500

CONSOLIDATION = {"IS_DIRECTLY_CONSOLIDATED_BY": "direct", "IS_ULTIMATELY_CONSOLIDATED_BY": "ultimate"}

sys.path.insert(0, FETCH_DIR)
import resolve  # noqa: E402  (imports build_db; standard library only)
import sam_fpds_entities as sfe  # noqa: E402
import gleif_lei as gl  # noqa: E402  (helpers only: download, code-list readers; its main() is not run)

csv.field_size_limit(1 << 30)


def log(msg):
    print(time.strftime("%H:%M:%S"), msg, flush=True)


def s(v):
    v = (v or "").strip()
    return v or None


def d10(v):
    v = s(v)
    return v[:10] if v else None


_last_call = [0.0]


def api_get(url, tries=4):
    for i in range(tries):
        wait = API_MIN_INTERVAL - (time.time() - _last_call[0])
        if wait > 0:
            time.sleep(wait)
        _last_call[0] = time.time()
        try:
            req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept": "application/vnd.api+json"})
            with urllib.request.urlopen(req, timeout=120) as r:
                return json.loads(r.read())
        except Exception as e:  # noqa: BLE001
            if i == tries - 1:
                raise
            log(f"retry api: {e}")
            time.sleep(5 * (i + 1))


def load_us_stage(path):
    """LEI -> compact info for every US LEI staged by gleif_lei."""
    us = {}
    with gzip.open(path, "rt", encoding="utf-8") as f:
        for line in f:
            d = json.loads(line)
            us[d["lei"]] = {
                "name": d.get("name"), "category": d.get("category"), "entity_status": d.get("entity_status"),
                "registration_status": d.get("registration_status"),
                "state": d.get("state"), "zip5": d.get("zip5"), "city": d.get("city"), "country": d.get("country"),
                "legal_state": d.get("legal_state"), "legal_zip5": d.get("legal_zip5"),
                "legal_form_code": d.get("legal_form_code"), "legal_form_name": d.get("legal_form_name"),
            }
    return us


def match_key(nk, zips, states, keys):
    if not nk:
        return None
    for z in zips:
        if z and (nk + "|" + z) in keys["name_zip5"]:
            return "name_zip5"
    for st in states:
        if st and (nk + "|" + st) in keys["name_state"]:
            return "name_state"
    return None


# A name-screen hit is overridden only when GLEIF records a registered ISO 20275 legal form (not 8888 'other' or
# 9999 'not applicable') whose name is a company form: a natural person cannot hold one (e.g. a company named after
# its founders registered as a Delaware Corporation). Sole-proprietor category is never overridden.
COMPANY_FORM = re.compile(r"CORPORATION|COMPANY|LIMITED|PARTNERSHIP|TRUST|CREDIT UNION|BANK|COOPERATIVE|ASSOCIATION|"
                          r"GESELLSCHAFT|AKTIEN|SOCIETE|SOCIEDAD|SOCIETA|NAAMLOZE|BESLOTEN|AKTIEBOLAG|AKSJESELSKAP|"
                          r"OSAKEYHTIO|KABUSHIKI|PUBLIC LIMITED", re.I)
OVERRIDES = collections.Counter()


def person_reason(name, category, country, elf_code=None, elf_name=None):
    if category == "SOLE_PROPRIETOR":
        return "sole_proprietor_category"
    r = None if not name else sfe.person_name_basis(name, GIVEN, SURNAMES, country)
    if r and elf_code and elf_code not in ("8888", "9999") and elf_name and COMPANY_FORM.search(elf_name) \
            and not re.search(r"SOLE|PROPRIET|INDIVIDUAL|NATURAL PERSON|EINZEL", elf_name, re.I):
        OVERRIDES[r] += 1
        return None
    return r


GIVEN, SURNAMES = set(), set()


def main():
    global GIVEN, SURNAMES
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--raw-dir", default=DEFAULT_RAW)
    ap.add_argument("--stage-dir", default=DEFAULT_STAGE)
    ap.add_argument("--retrieved", default=dt.date.today().isoformat())
    ap.add_argument("--keep-raw", action="store_true")
    a = ap.parse_args()
    os.makedirs(a.raw_dir, exist_ok=True)
    os.makedirs(a.stage_dir, exist_ok=True)

    # ---- 1. index + download
    idx = json.loads(gl.http_get(INDEX_URL))["data"]
    meta = idx["rr"]["full_file"]["csv"]
    rr_url = meta["url"]
    rr_file = rr_url.rsplit("/", 1)[1]
    rr_path = os.path.join(a.raw_dir, rr_file)
    rr_bytes, rr_sha = gl.download(rr_url, rr_path, meta.get("size"))
    rr_publish = idx["rr"].get("publish_date")
    as_of = rr_publish[:10] if rr_publish else None
    log(f"rr {rr_file}: {rr_bytes:,} bytes, index records {meta.get('record_count'):,}, published {rr_publish}")

    # ---- 2. stream rr
    zf, fh, rd = gl.open_zip_csv(rr_path)
    h = next(rd)
    ix = {c: i for i, c in enumerate(h)}
    for c in ("Relationship.StartNode.NodeID", "Relationship.EndNode.NodeID", "Relationship.EndNode.NodeIDType",
              "Relationship.RelationshipType", "Relationship.RelationshipStatus", "Registration.RegistrationStatus",
              "Registration.ValidationSources"):
        if c not in ix:
            raise SystemExit(f"rr column missing: {c}")
    src_rows = 0
    type_counts = collections.Counter()
    links = []  # (child, parent, kind, period_start, rr_reg_status, validation_sources, accounting_std, ownership_pct)
    for row in rd:
        src_rows += 1
        g = lambda c: row[ix[c]]  # noqa: E731
        typ, st = g("Relationship.RelationshipType"), g("Relationship.RelationshipStatus")
        type_counts[(typ, st)] += 1
        kind = CONSOLIDATION.get(typ)
        if not kind or st != "ACTIVE" or g("Relationship.EndNode.NodeIDType") != "LEI":
            continue
        start = None
        for k in range(1, 6):
            pt = ix.get(f"Relationship.Period.{k}.periodType")
            if pt is not None and row[pt] == "RELATIONSHIP_PERIOD":
                start = d10(row[ix[f"Relationship.Period.{k}.startDate"]])
                break
        acc = None
        for k in range(1, 6):
            dim = ix.get(f"Relationship.Qualifiers.{k}.QualifierDimension")
            if dim is not None and row[dim] == "ACCOUNTING_STANDARD":
                acc = s(row[ix[f"Relationship.Qualifiers.{k}.QualifierCategory"]])
                break
        pct = None
        for k in range(1, 6):
            un = ix.get(f"Relationship.Quantifiers.{k}.QuantifierUnits")
            if un is not None and row[un] == "PERCENTAGE":
                try:
                    pct = float(row[ix[f"Relationship.Quantifiers.{k}.QuantifierAmount"]])
                except ValueError:
                    pct = None
                break
        links.append((g("Relationship.StartNode.NodeID"), g("Relationship.EndNode.NodeID"), kind, start,
                      s(g("Registration.RegistrationStatus")), s(g("Registration.ValidationSources")), acc, pct))
    fh.close()
    zf.close()
    log(f"rr rows {src_rows:,}; active consolidation links {len(links):,}")
    if meta.get("record_count") and src_rows != meta["record_count"]:
        log(f"WARNING rr rows {src_rows:,} != index record_count {meta['record_count']:,}")

    # ---- 3. US stage, screens, entity keys
    us = load_us_stage(US_STAGE)
    log(f"US LEIs in gleif_lei stage: {len(us):,}")
    GIVEN, SURNAMES = sfe.load_given_names(FAA_AIRCRAFT)
    kj = json.load(gzip.open(ENTITY_KEYS, "rt"))
    keys = {"name_zip5": set(kj.get("name_zip5", [])), "name_state": set(kj.get("name_state", []))}
    keys_built = kj.get("built")
    log(f"given {len(GIVEN)}, surnames {len(SURNAMES)}; entity keys built {keys_built}")

    # ---- 4. parent counts
    ch_all = collections.defaultdict(set)
    ch_direct = collections.defaultdict(set)
    ch_ult = collections.defaultdict(set)
    for c, p, kind, *_ in links:
        ch_all[p].add(c)
        (ch_direct if kind == "direct" else ch_ult)[p].add(c)
    log(f"distinct parents {len(ch_all):,}")

    # parents of US children that are not themselves in the US stage -> GLEIF API
    us_links = [l for l in links if l[0] in us]
    foreign_parents = sorted({l[1] for l in us_links if l[1] not in us})
    log(f"links with a US child {len(us_links):,}; parents of US children outside the US stage {len(foreign_parents):,}")

    # ---- 5. API names
    elf_url = gl.find_csv_link(gl.ELF_PAGE, "elf-code-list")
    elf_text, elf_bytes, elf_sha = gl.fetch_code_list(elf_url)
    elf = gl.load_elf_list(elf_text)
    api_info = {}
    api_calls = 0
    api_publish = None
    for i in range(0, len(foreign_parents), API_BATCH):
        batch = foreign_parents[i:i + API_BATCH]
        q = urllib.parse.urlencode({"filter[lei]": ",".join(batch), "page[size]": str(API_BATCH)})
        d = api_get(API_URL + "?" + q)
        api_calls += 1
        api_publish = api_publish or ((d.get("meta") or {}).get("goldenCopy") or {}).get("publishDate")
        for rec in d.get("data", []):
            at = rec.get("attributes") or {}
            ent, reg = at.get("entity") or {}, at.get("registration") or {}
            la, ha = ent.get("legalAddress") or {}, ent.get("headquartersAddress") or {}
            translit = next((o.get("name") for o in (ent.get("transliteratedOtherNames") or [])
                             if o.get("type") == "AUTO_ASCII_TRANSLITERATED_LEGAL_NAME"), None)
            lf = (ent.get("legalForm") or {}).get("id")
            api_info[at.get("lei") or rec.get("id")] = {
                "name": s((ent.get("legalName") or {}).get("name")),
                "name_ascii": s(translit),
                "country": s(la.get("country")), "city": s(la.get("city")),
                "hq_country": s(ha.get("country")), "hq_city": s(ha.get("city")),
                "jurisdiction": s(ent.get("jurisdiction")),
                "entity_status": s(ent.get("status")), "category": s(ent.get("category")),
                "legal_form_code": s(lf),
                "legal_form_name": (elf.get(lf) or {}).get("name") if lf else None,
                "legal_form_other": s((ent.get("legalForm") or {}).get("other")),
                "registration_status": s(reg.get("status")),
            }
        if api_calls % 10 == 0:
            log(f"  api {api_calls} calls, {len(api_info):,} records")
    missing_api = [p for p in foreign_parents if p not in api_info]
    log(f"api calls {api_calls}; records {len(api_info):,}; not returned {len(missing_api)}")

    def pinfo(lei):
        if lei in us:
            u = us[lei]
            return {"name": u["name"], "country": "US", "category": u["category"], "entity_status": u["entity_status"],
                    "legal_form_code": u["legal_form_code"], "legal_form_name": u["legal_form_name"],
                    "state": u["state"], "zip5": u["zip5"], "legal_state": u["legal_state"],
                    "legal_zip5": u["legal_zip5"], "source": "gleif_lei_stage", "is_us": True}
        if lei in api_info:
            x = api_info[lei]
            return {"name": x["name"], "country": x["country"], "category": x["category"],
                    "legal_form_code": x["legal_form_code"], "legal_form_name": x["legal_form_name"],
                    "entity_status": x["entity_status"], "state": None, "zip5": None, "legal_state": None,
                    "legal_zip5": None, "source": "gleif_api", "is_us": False}
        return None

    # ---- 6. person flag of known parents (kept and flagged, never dropped)
    drops = collections.Counter()
    person_reasons = collections.Counter()
    parent_basis = {}
    for p in ch_all:
        pi = pinfo(p)
        if not pi:
            continue
        r = person_reason(pi["name"], pi["category"], pi["country"], pi["legal_form_code"], pi["legal_form_name"])
        if r:
            parent_basis[p] = r
            person_reasons["parent_" + r] += 1
    ind_rows = collections.Counter()

    match_counts = collections.defaultdict(collections.Counter)

    # ---- 7a. parents table
    parents_rows = 0
    with gzip.open(os.path.join(a.stage_dir, "parents.jsonl.gz"), "wt", encoding="utf-8") as f:
        for p in sorted(ch_all, key=lambda k: (-len(ch_all[k]), k)):
            pb = parent_basis.get(p)
            ind_rows["parents"] += 1 if pb else 0
            kids = ch_all[p]
            us_kids = [c for c in kids if c in us]
            pi = pinfo(p) or {}
            nk = resolve.nm(pi.get("name")) if pi.get("name") else None
            m = match_key(nk, [pi.get("zip5"), pi.get("legal_zip5")], [pi.get("state"), pi.get("legal_state")], keys) \
                if pi.get("is_us") else None
            match_counts["parents"][str(m)] += 1
            f.write(json.dumps({
                "parent_lei": p,
                "n_children_global": len(kids),
                "n_children_us": len(us_kids),
                "n_children_us_nonfund": sum(1 for c in us_kids if us[c]["category"] != "FUND"),
                "n_direct": len(ch_direct.get(p, ())),
                "n_ultimate": len(ch_ult.get(p, ())),
                "n_direct_us": sum(1 for c in ch_direct.get(p, ()) if c in us),
                "n_ultimate_us": sum(1 for c in ch_ult.get(p, ()) if c in us),
                "parent_is_us": p in us,
                "name": pi.get("name"), "name_key": nk, "country": pi.get("country"),
                "state": pi.get("state"), "zip5": pi.get("zip5"),
                "entity_status": pi.get("entity_status"), "category": pi.get("category"),
                "name_source": pi.get("source"), "match": m, "as_of": as_of,
                "individual": 1 if pb else 0, "individual_basis": pb,
            }, ensure_ascii=False, separators=(",", ":")) + "\n")
            parents_rows += 1
    log(f"parents staged {parents_rows:,}")

    # ---- 7b. us_children table
    child_rows = 0
    us_child_set = set()
    child_match = {}
    child_basis = {}
    by_country = collections.defaultdict(lambda: {"children": set(), "children_nonfund": set(), "parents": set()})
    with gzip.open(os.path.join(a.stage_dir, "us_children.jsonl.gz"), "wt", encoding="utf-8") as f:
        for c, p, kind, start, rrs, vs, acc, pct in sorted(us_links, key=lambda l: (l[0], l[2])):
            u = us[c]
            if not s(u["name"]):
                drops["children_blank_name"] += 1
                continue
            if c not in child_basis:
                child_basis[c] = person_reason(u["name"], u["category"], "US", u["legal_form_code"],
                                               u["legal_form_name"])
                if child_basis[c]:
                    person_reasons["child_" + child_basis[c]] += 1
            r = child_basis[c]
            pb = parent_basis.get(p)
            ind_rows["us_children"] += 1 if r else 0
            ind_rows["us_children_parent"] += 1 if pb else 0
            pi = pinfo(p) or {}
            nk = resolve.nm(u["name"])
            if c not in child_match:
                child_match[c] = match_key(nk, [u["zip5"], u["legal_zip5"]], [u["state"], u["legal_state"]], keys)
            m = child_match[c]
            match_counts["us_children_rows"][str(m)] += 1
            us_child_set.add(c)
            pc = pi.get("country")
            if kind == "ultimate" and pc:
                bc = by_country[pc]
                bc["children"].add(c)
                bc["parents"].add(p)
                if u["category"] != "FUND":
                    bc["children_nonfund"].add(c)
            f.write(json.dumps({
                "child_lei": c, "name": u["name"], "name_key": nk, "city": u["city"], "state": u["state"],
                "zip5": u["zip5"], "country": u["country"], "category": u["category"],
                "entity_status": u["entity_status"],
                "relationship_type": "IS_DIRECTLY_CONSOLIDATED_BY" if kind == "direct" else "IS_ULTIMATELY_CONSOLIDATED_BY",
                "relationship_kind": kind,
                "parent_lei": p, "parent_name": pi.get("name"), "parent_country": pc, "parent_is_us": p in us,
                "parent_state": pi.get("state"), "parent_entity_status": pi.get("entity_status"),
                "parent_name_source": pi.get("source"),
                "parent_n_children_global": len(ch_all[p]),
                "parent_n_children_us": sum(1 for x in ch_all[p] if x in us),
                "period_start": start, "accounting_standard": acc, "ownership_pct": pct,
                "rr_registration_status": rrs, "validation_sources": vs,
                "match": m, "as_of": as_of,
                "individual": 1 if r else 0, "individual_basis": r,
                "parent_individual": 1 if pb else 0, "parent_individual_basis": pb,
            }, ensure_ascii=False, separators=(",", ":")) + "\n")
            child_rows += 1
    for m in child_match.values():
        match_counts["us_children_distinct_children"][str(m)] += 1
    log(f"us_children staged {child_rows:,} rows, {len(us_child_set):,} distinct US children")

    # ---- 7c. parent_names table
    pn_rows = 0
    with gzip.open(os.path.join(a.stage_dir, "parent_names.jsonl.gz"), "wt", encoding="utf-8") as f:
        for p in foreign_parents:
            x = api_info.get(p)
            if not x:
                continue
            pb = parent_basis.get(p)
            if not x["name"]:
                drops["parent_names_blank_name"] += 1
                continue
            nk = resolve.nm(x["name_ascii"] or x["name"])
            match_counts["parent_names"]["None"] += 1
            ind_rows["parent_names"] += 1 if pb else 0
            f.write(json.dumps(dict(parent_lei=p, **x, name_key=nk, n_children_global=len(ch_all[p]),
                                    n_children_us=sum(1 for c in ch_all[p] if c in us), match=None,
                                    as_of=(api_publish or "")[:10] or None,
                                    individual=1 if pb else 0, individual_basis=pb),
                               ensure_ascii=False, separators=(",", ":")) + "\n")
            pn_rows += 1
    log(f"parent_names staged {pn_rows:,}")

    # ---- 8. web file (no LEIs; worded without legal/court vocabulary: GLEIF's "legal address" is called the
    # registered address here)
    us_stage_prov = os.path.join(REPO, "data", "public", "provenance", "gleif_lei.json")
    us_stage_asof = None
    if os.path.exists(us_stage_prov):
        us_stage_asof = (json.load(open(us_stage_prov)).get("sources") or [{}])[0].get("source_as_of")
    web_par = []
    for p, kids in ch_all.items():
        us_kids = [c for c in kids if c in us_child_set]
        nonfund = [c for c in us_kids if us[c]["category"] != "FUND"]
        if not nonfund:
            continue
        pi = pinfo(p)
        if not pi or not pi["name"]:
            continue
        web_par.append((len(nonfund), len(us_kids), len(kids), p, pi))
    web_par.sort(key=lambda t: (-t[0], -t[2], (t[4]["name"] or "").upper()))
    n_groups_with_us = len(web_par)
    cols = ["parent_name", "parent_country", "parent_state", "parent_status", "us_subsidiaries_nonfund",
            "us_subsidiaries_all", "subsidiaries_worldwide", "direct_children_worldwide", "ultimate_children_worldwide",
            "individual"]
    rows = []
    for nf, nus, nall, p, pi in web_par[:WEB_TOP]:
        disp = pi["name"]
        if pi["source"] == "gleif_api" and api_info[p].get("name_ascii") and not disp.isascii():
            disp = f"{disp} ({api_info[p]['name_ascii']})"
        rows.append([disp, pi["country"], pi["state"], pi["entity_status"], nf, nus, nall,
                     len(ch_direct.get(p, ())), len(ch_ult.get(p, ())), 1 if p in parent_basis else 0])
    cc_cols = ["parent_country", "us_lei_children_nonfund", "us_lei_children_all", "ultimate_parents"]
    cc_rows = sorted(([k, len(v["children_nonfund"]), len(v["children"]), len(v["parents"])]
                      for k, v in by_country.items()), key=lambda r: (-r[1], r[0]))
    n_us_with_parent = len(us_child_set)
    n_us_foreign_ult = len({c for k, v in by_country.items() if k != "US" for c in v["children"]})
    web = {
        "dataset": DATASET,
        "title": "GLEIF parent groups: which corporate groups own US LEI holders (including foreign parents)",
        "source_url": rr_url,
        "retrieved": a.retrieved,
        "source_as_of": as_of,
        "note": (f"GLEIF Level 2 relationship records (golden copy published {rr_publish} UTC): ACTIVE accounting-"
                 "consolidation links (IS_DIRECTLY_CONSOLIDATED_BY, IS_ULTIMATELY_CONSOLIDATED_BY) reported by the child "
                 "entity. Rows: the " + f"{len(rows):,}" + " parent groups (of " + f"{n_groups_with_us:,}" + " with at "
                 "least one US non-fund child) with the most US subsidiaries that hold an LEI, ranked by "
                 "us_subsidiaries_nonfund, then subsidiaries_worldwide. A US subsidiary is an LEI whose registered or "
                 "headquarters address is in the US (GLEIF golden copy of " + str(us_stage_asof) + " as staged by gleif_lei); "
                 "'nonfund' leaves out GLEIF category FUND. Counts are distinct child LEIs with a direct or ultimate link "
                 "to the parent, so they count only subsidiaries that hold an LEI and report their parent: a floor, not "
                 "a full subsidiary list. Parent names of non-US parents come from the GLEIF API; non-Latin names carry "
                 "GLEIF's ASCII transliteration in brackets. Sole proprietors and person-named parents are listed as "
                 "published and flagged individual = 1 (" + str(sum(1 for x in rows if x[-1])) + " rows here); filter "
                 "individual = 0 for organisations only. "
                 f"{n_us_with_parent:,} US LEIs report an active consolidation parent; {n_us_foreign_ult:,} of them have "
                 "an ultimate parent outside the US. Table 'us_children_by_ultimate_parent_country' counts US LEI "
                 "children by the country of the ultimate parent's registered address. parent_country is the parent's "
                 "registered-address country."),
        "cols": cols,
        "rows": rows,
        "tables": {"us_children_by_ultimate_parent_country": {
            "cols": cc_cols, "rows": cc_rows,
            "note": "distinct US LEI children with an ACTIVE IS_ULTIMATELY_CONSOLIDATED_BY link, by the ultimate parent's "
                    "registered-address country; ultimate_parents = distinct parents"}},
    }
    os.makedirs(os.path.dirname(WEB_PATH), exist_ok=True)
    with open(WEB_PATH, "w", encoding="utf-8") as f:
        json.dump(web, f, ensure_ascii=False, separators=(",", ":"))
    web_bytes = os.path.getsize(WEB_PATH)
    log(f"web rows {len(rows):,}; {web_bytes:,} bytes")
    if web_bytes > 1_000_000:
        raise SystemExit("web file over 1 MB")

    # ---- 9. provenance
    n_cons_active = len(links)
    prov = {
        "dataset": DATASET,
        "title": "GLEIF Level 2 relationship records: accounting-consolidation parents worldwide, sized, joined to US LEIs",
        "publisher": "Global Legal Entity Identifier Foundation (GLEIF)",
        "sources": [
            {"url": rr_url, "file": rr_file, "retrieved": a.retrieved, "bytes": rr_bytes, "sha256": rr_sha,
             "source_as_of": as_of, "source_as_of_note": f"GLEIF golden copy published {rr_publish} UTC.",
             "what": f"Level 2 relationship records full file, CSV ({meta.get('cdf_version')}), "
                     f"{meta.get('record_count'):,} records per the index", "index_url": INDEX_URL},
            {"url": API_URL + "?filter[lei]=<200 LEIs>&page[size]=200", "file": None, "retrieved": a.retrieved,
             "bytes": None, "sha256": None, "source_as_of": (api_publish or "")[:10] or None,
             "source_as_of_note": f"API meta.goldenCopy.publishDate {api_publish}",
             "what": f"GLEIF API lei-records, {api_calls} keyless calls naming {len(api_info):,} parents of US children "
                     "that are not in the US stage"},
            {"url": elf_url, "file": elf_url.rsplit("/", 1)[1] if elf_url else None, "retrieved": a.retrieved,
             "bytes": elf_bytes, "sha256": elf_sha,
             "source_as_of": (re.search(r"(\d{4}-\d{2}-\d{2})", elf_url.rsplit("/", 1)[1]).group(1)
                              if elf_url and re.search(r"\d{4}-\d{2}-\d{2}", elf_url.rsplit("/", 1)[1]) else None),
             "what": "ISO 20275 Entity Legal Forms code list (names legal_form_code)", "page": gl.ELF_PAGE},
            {"url": None, "file": "<cache>/stage/gleif_lei/entities.jsonl.gz", "retrieved": None, "bytes": None,
             "sha256": None, "source_as_of": us_stage_asof,
             "what": f"US LEI set ({len(us):,} LEIs, legal or HQ address in the US) staged by gleif_lei; read, not rebuilt"},
        ],
        "licence": "GLEIF: LEI data, including Level 2 relationship data, is free of charge under the Creative Commons CC0 1.0 "
                   "public domain dedication (" + LICENCE_URL + "). The GLEIF API is keyless.",
        "refresh": "Golden Copy republished three times a day (the file URL changes each publish; read from the index API). "
                   "Weekly rebuild is enough for the portal; rerun after gleif_lei so the US set matches.",
        "filters": ("RR file: only links of type IS_DIRECTLY_CONSOLIDATED_BY or IS_ULTIMATELY_CONSOLIDATED_BY with "
                    "Relationship.RelationshipStatus ACTIVE (fund-management, sub-fund, feeder and international-branch "
                    "links are not ownership consolidation and are left out; INACTIVE/NULL links left out). Relationship "
                    "records with registration status LAPSED are kept (the yearly renewal is overdue; the link is still "
                    "reported ACTIVE) and flagged in rr_registration_status. parents: every parent LEI with at least one such "
                    "child, worldwide. us_children: every such link whose child LEI is in the gleif_lei US stage. "
                    "parent_names: every parent of a US child that is not itself in the US stage. No sector or entity-key "
                    "filter: GLEIF carries no NAICS, and the purpose is parent detection for any company the layer "
                    "resolves; all rows are kept and the entity-key match is reported per row (match). Sole proprietors "
                    "and person-named entities are kept and flagged (person_rule)."),
        "tables": {
            "parents": {
                "rows_source": len(ch_all), "rows_kept": parents_rows, "level": "parent LEI",
                "individual_rows": ind_rows["parents"],
                "fields": {
                    "parent_lei": "Relationship.EndNode.NodeID (LEI of the consolidating parent)",
                    "n_children_global": "distinct child LEIs worldwide with an ACTIVE direct or ultimate consolidation link to this parent",
                    "n_children_us": "of those, child LEIs in the US stage (legal or HQ address in the US)",
                    "n_children_us_nonfund": "n_children_us excluding GLEIF category FUND",
                    "n_direct": "distinct children whose IS_DIRECTLY_CONSOLIDATED_BY parent is this LEI",
                    "n_ultimate": "distinct children whose IS_ULTIMATELY_CONSOLIDATED_BY parent is this LEI",
                    "n_direct_us": "n_direct restricted to US-stage children",
                    "n_ultimate_us": "n_ultimate restricted to US-stage children",
                    "parent_is_us": "true when the parent LEI is in the US stage",
                    "name": "legal name: from the US stage, or the GLEIF API for parents of US children; null for "
                            "non-US parents with no US child (not looked up)",
                    "name_key": "resolve.nm(name)",
                    "country": "legal-address country ('US' for US-stage parents); null when not looked up",
                    "state": "US parents: state of the primary address in the US stage",
                    "zip5": "US parents: ZIP of the primary address in the US stage",
                    "entity_status": "GLEIF Entity.EntityStatus (ACTIVE / INACTIVE) where known",
                    "category": "GLEIF Entity.EntityCategory where known (GENERAL, FUND, BRANCH, ...)",
                    "name_source": "gleif_lei_stage, gleif_api or null",
                    "match": "first entity key the parent matches (US parents only): name_zip5, name_state or null",
                    "as_of": "RR golden copy publish date (ISO)",
                    "individual": "1 when the parent is category SOLE_PROPRIETOR or its name reads as a person's name "
                                  "(person_rule), else 0; derived",
                    "individual_basis": "why individual is 1: sole_proprietor_category or the shared screen's reason; "
                                        "null when 0",
                }},
            "us_children": {
                "rows_source": len(us_links), "rows_kept": child_rows, "level": "US child LEI x parent link",
                "individual_rows": ind_rows["us_children"],
                "parent_individual_rows": ind_rows["us_children_parent"],
                "fields": {
                    "child_lei": "Relationship.StartNode.NodeID, a US-stage LEI",
                    "name": "child legal name (US stage)", "name_key": "resolve.nm(name)",
                    "city": "child city (US stage primary address)", "state": "child state (2-letter)",
                    "zip5": "child ZIP5", "country": "child primary-address country",
                    "category": "child GLEIF category", "entity_status": "child GLEIF entity status",
                    "relationship_type": "IS_DIRECTLY_CONSOLIDATED_BY or IS_ULTIMATELY_CONSOLIDATED_BY",
                    "relationship_kind": "direct or ultimate",
                    "parent_lei": "Relationship.EndNode.NodeID",
                    "parent_name": "parent legal name (US stage or GLEIF API)",
                    "parent_country": "parent legal-address country ('US' when the parent is in the US stage)",
                    "parent_is_us": "parent LEI is in the US stage", "parent_state": "US parent's state",
                    "parent_entity_status": "parent GLEIF entity status",
                    "parent_name_source": "gleif_lei_stage or gleif_api",
                    "parent_n_children_global": "parents.n_children_global of the parent",
                    "parent_n_children_us": "parents.n_children_us of the parent",
                    "period_start": "start of the first RELATIONSHIP_PERIOD (ISO date) or null",
                    "accounting_standard": "Qualifier ACCOUNTING_STANDARD category (IFRS, US_GAAP, ...) or null",
                    "ownership_pct": "QuantifierAmount where units are PERCENTAGE (ACCOUNTING_CONSOLIDATION), else null",
                    "rr_registration_status": "relationship record's Registration.RegistrationStatus (PUBLISHED, LAPSED, ...)",
                    "validation_sources": "Registration.ValidationSources of the relationship record",
                    "match": "first entity key the child matches: name_zip5 (name_key|zip5, primary then legal address) or "
                             "name_state; null when none",
                    "as_of": "RR golden copy publish date (ISO)",
                    "individual": "1 when the child is category SOLE_PROPRIETOR or its name reads as a person's name "
                                  "(person_rule), else 0; derived",
                    "individual_basis": "why individual is 1; null when 0",
                    "parent_individual": "parents.individual of the parent",
                    "parent_individual_basis": "parents.individual_basis of the parent",
                }},
            "parent_names": {
                "rows_source": len(foreign_parents), "rows_kept": pn_rows, "level": "parent LEI (non-US)",
                "individual_rows": ind_rows["parent_names"],
                "fields": {
                    "parent_lei": "LEI", "name": "entity.legalName.name (API)",
                    "name_ascii": "GLEIF auto ASCII transliteration of the legal name, where published",
                    "country": "legal-address country", "city": "legal-address city",
                    "hq_country": "headquarters-address country", "hq_city": "headquarters-address city",
                    "jurisdiction": "entity.jurisdiction", "entity_status": "entity.status",
                    "category": "entity.category", "legal_form_code": "entity.legalForm.id (ISO 20275 ELF code)",
                    "legal_form_name": "ELF code-list name (English where available)",
                    "legal_form_other": "entity.legalForm.other", "registration_status": "registration.status",
                    "name_key": "resolve.nm(name_ascii or name)",
                    "n_children_global": "as parents.n_children_global", "n_children_us": "as parents.n_children_us",
                    "match": "always null: these parents have no US address, so no US entity key applies",
                    "as_of": "API golden-copy publish date (ISO)",
                    "individual": "1 when the parent is category SOLE_PROPRIETOR (the name screen tests US names "
                                  "only), else 0; derived",
                    "individual_basis": "why individual is 1; null when 0",
                }},
        },
        "rr_link_counts": {f"{t}|{st}": v for (t, st), v in sorted(type_counts.items())},
        "counts": {
            "rr_rows": src_rows, "active_consolidation_links": n_cons_active, "distinct_parents": len(ch_all),
            "us_stage_leis": len(us), "us_leis_with_active_parent_link": n_us_with_parent,
            "us_leis_with_foreign_ultimate_parent": n_us_foreign_ult,
            "parents_of_us_children_outside_us_stage": len(foreign_parents),
            "api_calls": api_calls, "api_records": len(api_info), "api_not_returned": len(missing_api),
            "parent_groups_with_us_nonfund_child": n_groups_with_us,
            "rows_dropped": dict(drops),
        },
        "match_counts": {k: dict(v) for k, v in match_counts.items()},
        "entity_keys_built": keys_built,
        "keys": ["parent_lei", "child_lei", "name", "name_key", "state", "zip5", "country"],
        "person_rule": ("Rows are kept and flagged, never dropped or blanked for being a person: every row carries "
                        "individual (0/1) and individual_basis, and us_children rows also parent_individual. individual = 1 "
                        "when the entity a row describes has GLEIF category SOLE_PROPRIETOR (natural person "
                        "trading) or its name reads as an individual's name under the shared screen "
                        "sam_fpds_entities.person_name_basis (US names only; letters only, 2-4 words, no business word, and "
                        "a middle initial or common given name/surname counted from the FAA registry's individual "
                        "registrants). A name-screen hit is overridden (kept) only when GLEIF records a registered ISO "
                        "20275 legal form (not 8888/9999) whose name is a company form (Corporation, LLC, partnership, "
                        "trust, bank, credit union, ...): a natural person cannot hold one, e.g. a group named after its "
                        "founders registered as a Delaware Corporation (counts in person_screen_overrides) and left "
                        "at 0. Non-US parents with no US child are not named and so not tested by name (GLEIF Level 2 "
                        "only records parents that prepare consolidated accounts, i.e. legal entities). Names stay as "
                        "published. Filter individual = 0 to narrow a list to organisations."),
        "person_rows_dropped": 0,
        "individual_rows": {"parents": ind_rows["parents"], "us_children": ind_rows["us_children"],
                            "us_children_parent_individual": ind_rows["us_children_parent"],
                            "parent_names": ind_rows["parent_names"]},
        "individual_reasons": dict(person_reasons),
        "person_screen_overrides": dict(OVERRIDES),
        "gaps": [
            "Includes sole proprietors and individual registrants as published: entities of GLEIF category "
            "SOLE_PROPRIETOR and person-named entities are staged with their names as GLEIF released them, flagged "
            "individual = 1 (parents %d, us_children %d rows plus %d rows whose parent is flagged, parent_names %d, "
            "web %d). Filter individual = 0 for organisations only."
            % (ind_rows["parents"], ind_rows["us_children"], ind_rows["us_children_parent"],
               ind_rows["parent_names"], sum(1 for x in rows if x[-1])),
            "Level 2 covers only LEI holders that report a parent; many US private companies hold no LEI, so a missing "
            "parent link does not prove independence. The reporting-exceptions file (repex, about 63 MB zip, reasons a "
            "parent is not reported) is not staged.",
            "Non-US parents that have no US-stage child are counted but not named (no API lookup); their country and "
            "category are null.",
            f"The US set is the gleif_lei stage (golden copy of {us_stage_asof}); the RR file is from {as_of}. LEIs "
            "registered in between are treated as non-US.",
            "Entity keys hold no LEI, so matching to the layer is by name + ZIP / name + state of the child (or US "
            "parent) only; the US-stage entities themselves are already resolved by gleif_lei.",
            f"{len(missing_api)} parent LEIs of US children were not returned by the GLEIF API." if missing_api else
            "All parents of US children outside the US stage were returned by the GLEIF API.",
        ],
        "script": SCRIPT_REL,
    }
    with open(PROV_PATH, "w", encoding="utf-8") as f:
        json.dump(prov, f, ensure_ascii=False, indent=1)
    log("provenance written")
    print(json.dumps({"counts": prov["counts"], "match_counts": prov["match_counts"],
                      "individual_rows": prov["individual_rows"], "individual_reasons": prov["individual_reasons"]},
                     indent=1))

    if not a.keep_raw:
        os.remove(rr_path)
        log("raw zip deleted")


if __name__ == "__main__":
    main()
