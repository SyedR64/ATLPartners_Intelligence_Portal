#!/usr/bin/env python3
"""gleif_lei: GLEIF Legal Entity Identifier Golden Copy, US-registered and US-headquartered entities.

Source
    GLEIF Golden Copy (open data, CC0 1.0). The current file URLs and publish stamp are read from the index API
        https://goldencopy.gleif.org/api/v2/golden-copies/publishes/latest
    and never hard-coded (the file names carry the publish date and hour). Files used:
        lei2  Level 1 full file, CSV (CDF 3.1), about 490 MB zipped / 5 GB unzipped, one row per LEI
        rr    Level 2 relationship records, CSV (RR 2.1), about 25 MB zipped, one row per child -> parent link
    Two small GLEIF code lists are read to name codes (the CSV link is found on each list's page):
        Registration Authorities list   https://www.gleif.org/en/lei-data/code-lists/gleif-registration-authorities-list
        ISO 20275 Entity Legal Forms    https://www.gleif.org/en/about-lei/code-lists/iso-20275-entity-legal-forms-code-list
    The reporting-exceptions file (repex) is not used.

Method (stream, never hold the golden copy in memory, never extract it to disk)
    1. Download the two zips to --raw-dir (reused when already present with the size the index states); record bytes
       and sha256. Peak raw on disk about 540 MB.
    2. Read rr (246 MB unzipped) through zipfile streaming into csv.reader; keep each relationship as a small tuple and
       collect the set of LEIs that appear in any relationship.
    3. Stream lei2 through zipfile + csv.reader (columns mapped by header name). For every row: if its LEI is in the
       relationship set, remember (name, country, status) for parent naming. Keep the row as a US entity when the legal
       address country is US OR the headquarters address country is US. Kept rows are normalised and written straight
       to the stage file.
    4. Relationships are kept when the child or the parent is a kept US entity; parent and child names come from step 3.
       Each US entity gets direct_parent_lei / ultimate_parent_lei from ACTIVE IS_DIRECTLY_CONSOLIDATED_BY /
       IS_ULTIMATELY_CONSOLIDATED_BY links (looked up from rr before the lei2 pass, so no second pass is needed).
    5. Keyword hits: whole-word match of the legal name and other names against KEYWORD_VARIANTS (same list as the
       state_registries dataset, so counts are comparable). Bare AIR is noisy (AIR LIQUIDE, air conditioning) and DEFENSE
       catches legal-defense names; no further exclusion is applied, the keyword is carried per row.

Outputs
    stage  <stage-dir>/entities.jsonl.gz       one row per US LEI (fields documented in provenance)
           <stage-dir>/relationships.jsonl.gz  rr rows whose child or parent is a US LEI, with names
           <stage-dir>/keyword_hits.jsonl.gz   US LEIs whose name matches a target keyword
    web    data/public/web/gleif_lei.json     keyword entities (active, non-fund, non-sole-proprietor) + counts by state
    prov   data/public/provenance/gleif_lei.json
    Raw zips are deleted after staging (the sample/ folder is kept) unless --keep-raw is given.

Privacy and identifiers
    No EIN or DUNS is published by GLEIF. Registration-authority entity ids under RA888888 (temporary/other) and RA999999
    (no registry) are free text and can be tax ids: they are withheld (null) in stage and web files. Sole proprietors
    (category SOLE_PROPRIETOR, natural persons trading) stay in stage for matching only and are never in the web file.

Usage
    python3 data/public/fetch/gleif_lei.py [--raw-dir DIR] [--stage-dir DIR] [--retrieved YYYY-MM-DD] [--keep-raw]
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
import urllib.request
import zipfile

DATASET = "gleif_lei"
UA = "ATL-public-data/1.0"
HOME = os.path.expanduser("~")
REPO = os.path.abspath(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", ".."))
DEFAULT_RAW = os.path.join(HOME, "ATL", "public-data-cache", "raw", DATASET)
DEFAULT_STAGE = os.path.join(HOME, "ATL", "public-data-cache", "stage", DATASET)
WEB_PATH = os.path.join(REPO, "data", "public", "web", DATASET + ".json")
PROV_PATH = os.path.join(REPO, "data", "public", "provenance", DATASET + ".json")
SCRIPT_REL = "data/public/fetch/gleif_lei.py"

INDEX_URL = "https://goldencopy.gleif.org/api/v2/golden-copies/publishes/latest"
DOWNLOAD_PAGE = "https://www.gleif.org/en/lei-data/gleif-golden-copy/download-the-golden-copy"
RA_PAGE = "https://www.gleif.org/en/lei-data/code-lists/gleif-registration-authorities-list"
ELF_PAGE = "https://www.gleif.org/en/about-lei/code-lists/iso-20275-entity-legal-forms-code-list"
LICENCE_URL = "https://www.gleif.org/en/about/open-data"

WITHHELD_RA = {"RA888888", "RA999999"}  # free-text ids, may be tax ids: never stored
SEC_FUND_RA = "RA000665"                # SEC fund-series register: funds, not operating companies
CONSOLIDATION = {"IS_DIRECTLY_CONSOLIDATED_BY": "direct", "IS_ULTIMATELY_CONSOLIDATED_BY": "ultimate"}

KEYWORD_VARIANTS = {
    "aviation": ["AVIATION", "AVIATIONS"],
    "aerospace": ["AEROSPACE"],
    "aero": ["AERO", "AEROS", "AERONAUTIC", "AERONAUTICS", "AERONAUTICAL", "AEROMOTIVE", "AEROSTRUCTURE",
             "AEROSTRUCTURES", "AEROSYSTEMS"],
    "aircraft": ["AIRCRAFT", "AIRCRAFTS"],
    "avionics": ["AVIONICS", "AVIONIC"],
    "air": ["AIR", "AIRLINE", "AIRLINES", "AIRWAY", "AIRWAYS", "AIRPORT", "AIRPORTS", "AIRFIELD", "AIRFIELDS",
            "AIRFRAME", "AIRFRAMES", "AIRCARGO", "AIRFREIGHT", "AIRMOTIVE", "AIRPARK", "AIRSTRIP", "AIRLIFT",
            "AIRSHIP", "AIRSHIPS"],
    "jet": ["JET", "JETS"],
    "helicopter": ["HELICOPTER", "HELICOPTERS"],
    "logistics": ["LOGISTICS", "LOGISTIC", "LOGISTICAL"],
    "freight": ["FREIGHT", "FREIGHTS", "FREIGHTWAY", "FREIGHTWAYS", "FREIGHTLINE", "FREIGHTLINES"],
    "trucking": ["TRUCKING", "TRUCKINGS"],
    "transport": ["TRANSPORT", "TRANSPORTS", "TRANSPORTATION", "TRANSPORTATIONS", "TRANSPORTER", "TRANSPORTERS",
                  "TRANSPORTING"],
    "cargo": ["CARGO", "CARGOS", "CARGOES"],
    "defense": ["DEFENSE"],
    "fuel": ["FUEL", "FUELS", "FUELING", "FUELLING", "FUELER", "FUELERS"],
}
KEYWORDS = list(KEYWORD_VARIANTS)
TOKEN_TO_KW = {t: kw for kw, toks in KEYWORD_VARIANTS.items() for t in toks}

# legal suffixes dropped from name_norm (a derived matching key, not a published value)
SUFFIXES = {"LLC", "L L C", "INC", "INCORPORATED", "CORP", "CORPORATION", "CO", "COMPANY", "LTD", "LIMITED", "LP",
            "L P", "LLP", "LLLP", "PLLC", "PC", "PA", "NA", "N A", "THE", "LC", "SA", "AG", "GMBH", "PLC", "BV", "NV"}

csv.field_size_limit(1 << 30)


def log(msg):
    print(time.strftime("%H:%M:%S"), msg, flush=True)


def http_get(url, tries=4):
    for i in range(tries):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": UA})
            with urllib.request.urlopen(req, timeout=120) as r:
                return r.read()
        except Exception as e:  # noqa: BLE001
            if i == tries - 1:
                raise
            log(f"retry {url}: {e}")
            time.sleep(3 * (i + 1))


def download(url, path, expect_size):
    """Stream url to path (via .part); reuse an existing file of the expected size. Returns (bytes, sha256)."""
    if os.path.exists(path) and (expect_size is None or os.path.getsize(path) == expect_size):
        log(f"reuse {os.path.basename(path)}")
    else:
        part = path + ".part"
        log(f"download {url}")
        req = urllib.request.Request(url, headers={"User-Agent": UA})
        with urllib.request.urlopen(req, timeout=300) as r, open(part, "wb") as f:
            while True:
                b = r.read(1 << 20)
                if not b:
                    break
                f.write(b)
        if expect_size is not None and os.path.getsize(part) != expect_size:
            raise SystemExit(f"size mismatch for {url}: {os.path.getsize(part)} != {expect_size}")
        os.replace(part, path)
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for b in iter(lambda: f.read(1 << 20), b""):
            h.update(b)
    return os.path.getsize(path), h.hexdigest()


def find_csv_link(page_url, must_contain):
    html = http_get(page_url).decode("utf-8", "replace")
    links = sorted(set(re.findall(r'https?://[^"\'\s>]+\.csv', html)))
    links = [u for u in links if must_contain in u]
    return links[-1] if links else None


def open_zip_csv(path):
    zf = zipfile.ZipFile(path)
    names = [n for n in zf.namelist() if n.lower().endswith(".csv")]
    if len(names) != 1:
        raise SystemExit(f"expected one CSV in {path}, got {names}")
    fh = io.TextIOWrapper(zf.open(names[0]), encoding="utf-8-sig", newline="")
    return zf, fh, csv.reader(fh)


def s(v):
    v = (v or "").strip()
    return v or None


def d10(v):
    v = s(v)
    return v[:10] if v else None


def zip5(v):
    m = re.match(r"\s*(\d{5})", v or "")
    return m.group(1) if m else None


def state_of(region, country):
    r = s(region)
    if country == "US" and r and r.startswith("US-") and len(r) == 5:
        return r[3:]
    return None


def name_norm(name):
    if not name:
        return None
    t = re.sub(r"[^A-Z0-9 ]+", " ", name.upper().replace("&", " AND "))
    toks = t.split()
    while toks and toks[-1] in SUFFIXES:
        toks.pop()
    j = " ".join(toks)
    for suf in ("L L C", "L P", "N A"):
        if j.endswith(" " + suf):
            j = j[: -len(suf) - 1]
    return j or None


def match_keywords(*names):
    found = []
    for n in names:
        if not n:
            continue
        for tok in re.split(r"[^A-Z0-9]+", n.upper()):
            kw = TOKEN_TO_KW.get(tok)
            if kw and kw not in found:
                found.append(kw)
    return [k for k in KEYWORDS if k in found]


def fetch_code_list(url):
    """Return (text, bytes, sha256) for a small code-list CSV, or (None, None, None)."""
    if not url:
        return None, None, None
    b = http_get(url)
    return b.decode("utf-8-sig", "replace"), len(b), hashlib.sha256(b).hexdigest()


def load_ra_list(text):
    out = {}
    if not text:
        return out
    for r in csv.DictReader(io.StringIO(text)):
        code = s(r.get("Registration Authority Code"))
        if not code:
            continue
        # a code can repeat across countries (RA000665 SEC EDGAR is listed for US, GU, PR, VI): prefer the US row
        if code in out and (out[code]["country_code"] == "US" or s(r.get("Country Code")) != "US"):
            continue
        out[code] = {
            "register": s(r.get("International name of Register")) or s(r.get("Local name of Register")),
            "organisation": s(r.get("International name of organisation responsible for the Register"))
            or s(r.get("Local name of organisation responsible for the Register")),
            "jurisdiction": s(r.get("Jurisdiction (country or region)")),
            "country_code": s(r.get("Country Code")),
        }
    return out


def load_elf_list(text):
    out = {}
    if not text:
        return out
    for r in csv.DictReader(io.StringIO(text)):
        code = s(r.get("ELF Code"))
        if not code:
            continue
        name = s(r.get("Entity Legal Form name Transliterated name (per ISO 01-140-10)")) or \
            s(r.get("Entity Legal Form name Local name"))
        lang = s(r.get("Language Code (ISO 639-1)"))
        if code not in out or lang == "en":
            out[code] = {"name": name, "jurisdiction": s(r.get("Jurisdiction of formation")),
                         "subdivision": s(r.get("Country sub-division code (ISO 3166-2)")),
                         "status": s(r.get("ELF Status ACTV/INAC"))}
    return out


def ra_label(info):
    """'<jurisdiction>: <register or organisation>' from the RA list, e.g. 'Delaware: Division of Corporations, ...'."""
    if not info:
        return None
    who = info.get("register") or info.get("organisation")
    j = info.get("jurisdiction")
    return f"{j}: {who}" if j and who else (who or j)


def addr(row, ix, prefix):
    g = lambda k: row[ix[prefix + k]] if (prefix + k) in ix else ""  # noqa: E731
    parts = [g("FirstAddressLine"), g("AdditionalAddressLine.1"), g("AdditionalAddressLine.2"),
             g("AdditionalAddressLine.3")]
    street = ", ".join(p.strip() for p in parts if p and p.strip()) or None
    country = s(g("Country"))
    return {
        "street": street,
        "city": s(g("City")),
        "state": state_of(g("Region"), country),
        "region_raw": s(g("Region")),
        "zip5": zip5(g("PostalCode")) if country == "US" else None,
        "postal_raw": s(g("PostalCode")),
        "country": country,
    }


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--raw-dir", default=DEFAULT_RAW)
    ap.add_argument("--stage-dir", default=DEFAULT_STAGE)
    ap.add_argument("--retrieved", default=dt.date.today().isoformat())
    ap.add_argument("--keep-raw", action="store_true")
    a = ap.parse_args()
    os.makedirs(a.raw_dir, exist_ok=True)
    os.makedirs(a.stage_dir, exist_ok=True)
    t0 = time.time()

    # ---- 1. index + downloads
    idx = json.loads(http_get(INDEX_URL))["data"]
    files = {}
    for typ in ("lei2", "rr"):
        meta = idx[typ]["full_file"]["csv"]
        url = meta["url"]
        path = os.path.join(a.raw_dir, url.rsplit("/", 1)[1])
        nbytes, sha = download(url, path, meta.get("size"))
        files[typ] = {"url": url, "path": path, "bytes": nbytes, "sha256": sha,
                      "record_count": meta.get("record_count"), "publish_date": idx[typ].get("publish_date"),
                      "version": meta.get("cdf_version") or meta.get("rr_version")}
        log(f"{typ}: {nbytes:,} bytes sha256 {sha[:12]}.. records(index) {meta.get('record_count'):,}")

    ra_url = find_csv_link(RA_PAGE, "ra-list")
    elf_url = find_csv_link(ELF_PAGE, "elf-code-list")
    ra_text, ra_bytes, ra_sha = fetch_code_list(ra_url)
    elf_text, elf_bytes, elf_sha = fetch_code_list(elf_url)
    ra = load_ra_list(ra_text)
    elf = load_elf_list(elf_text)
    log(f"RA list {len(ra)} codes ({ra_url}); ELF list {len(elf)} codes ({elf_url})")

    # ---- 2. rr pass
    zf, fh, rd = open_zip_csv(files["rr"]["path"])
    h = next(rd)
    ix = {c: i for i, c in enumerate(h)}
    need = ["Relationship.StartNode.NodeID", "Relationship.StartNode.NodeIDType", "Relationship.EndNode.NodeID",
            "Relationship.EndNode.NodeIDType", "Relationship.RelationshipType", "Relationship.RelationshipStatus",
            "Relationship.Period.1.startDate", "Relationship.Period.1.endDate", "Relationship.Period.1.periodType",
            "Registration.RegistrationStatus", "Registration.ValidationSources",
            "Registration.InitialRegistrationDate", "Registration.LastUpdateDate"]
    for c in need:
        if c not in ix:
            raise SystemExit(f"rr column missing: {c}")
    rels = []
    rel_leis = set()
    rr_rows = 0
    for row in rd:
        rr_rows += 1
        g = lambda c: row[ix[c]]  # noqa: E731
        # first RELATIONSHIP_PERIOD start/end (other period types are accounting/filing periods)
        start = end = None
        for k in range(1, 6):
            pt = ix.get(f"Relationship.Period.{k}.periodType")
            if pt is not None and row[pt] == "RELATIONSHIP_PERIOD":
                start, end = d10(row[ix[f"Relationship.Period.{k}.startDate"]]), d10(row[ix[f"Relationship.Period.{k}.endDate"]])
                break
        rec = (g("Relationship.StartNode.NodeID"), g("Relationship.EndNode.NodeID"), g("Relationship.RelationshipType"),
               s(g("Relationship.RelationshipStatus")), start, end, s(g("Registration.RegistrationStatus")),
               s(g("Registration.ValidationSources")), d10(g("Registration.InitialRegistrationDate")),
               d10(g("Registration.LastUpdateDate")), g("Relationship.EndNode.NodeIDType"))
        rels.append(rec)
        rel_leis.add(rec[0])
        if rec[10] == "LEI":
            rel_leis.add(rec[1])
    fh.close()
    zf.close()
    log(f"rr rows {rr_rows:,}; LEIs in relationships {len(rel_leis):,}")
    # active consolidation parents per child
    parent_of = collections.defaultdict(dict)  # child -> {"direct": lei, "ultimate": lei}
    for r in rels:
        kind = CONSOLIDATION.get(r[2])
        if kind and r[3] == "ACTIVE" and r[10] == "LEI":
            parent_of[r[0]][kind] = r[1]

    # ---- 3. lei2 pass
    zf, fh, rd = open_zip_csv(files["lei2"]["path"])
    h = next(rd)
    ix = {c: i for i, c in enumerate(h)}
    for c in ["LEI", "Entity.LegalName", "Entity.LegalAddress.Country", "Entity.HeadquartersAddress.Country",
              "Entity.RegistrationAuthority.RegistrationAuthorityID", "Entity.EntityStatus",
              "Registration.RegistrationStatus", "Entity.EntityCategory", "Entity.LegalForm.EntityLegalFormCode"]:
        if c not in ix:
            raise SystemExit(f"lei2 column missing: {c}")
    G = lambda row, c: row[ix[c]] if c in ix else ""  # noqa: E731
    on_cols = [(f"Entity.OtherEntityNames.OtherEntityName.{k}", f"Entity.OtherEntityNames.OtherEntityName.{k}.type")
               for k in range(1, 6)]
    lei_info = {}  # LEI -> (name, legal country, entity status) for LEIs that appear in relationships
    us_leis = set()
    kw_rows = []
    src_rows = 0
    kept = 0
    cnt = collections.Counter()
    by_state = collections.defaultdict(collections.Counter)
    ent_tmp = os.path.join(a.stage_dir, "entities.jsonl.gz.tmp")
    out = gzip.open(ent_tmp, "wt", encoding="utf-8")
    for row in rd:
        src_rows += 1
        if src_rows % 500000 == 0:
            log(f"  lei2 {src_rows:,} rows, kept {kept:,}")
        lei = row[0]
        lc = G(row, "Entity.LegalAddress.Country")
        hc = G(row, "Entity.HeadquartersAddress.Country")
        if lei in rel_leis:
            lei_info[lei] = (s(G(row, "Entity.LegalName")), s(lc), s(G(row, "Entity.EntityStatus")))
        if lc != "US" and hc != "US":
            continue
        kept += 1
        us_leis.add(lei)
        legal = addr(row, ix, "Entity.LegalAddress.")
        hq = addr(row, ix, "Entity.HeadquartersAddress.")
        prim, basis = (hq, "hq") if hq["country"] == "US" else (legal, "legal")
        others = []
        for nc, tc in on_cols:
            n = s(G(row, nc))
            if n:
                others.append({"name": n, "type": s(G(row, tc))})
        dba = next((o["name"] for o in others if o["type"] == "TRADING_OR_OPERATING_NAME"), None)
        ra_id = s(G(row, "Entity.RegistrationAuthority.RegistrationAuthorityID"))
        reg_eid = s(G(row, "Entity.RegistrationAuthority.RegistrationAuthorityEntityID"))
        withheld = ra_id in WITHHELD_RA and reg_eid is not None
        if ra_id in WITHHELD_RA:
            reg_eid = None
        elf_code = s(G(row, "Entity.LegalForm.EntityLegalFormCode"))
        name = s(G(row, "Entity.LegalName"))
        cat = s(G(row, "Entity.EntityCategory"))
        est = s(G(row, "Entity.EntityStatus"))
        rst = s(G(row, "Registration.RegistrationStatus"))
        kws = match_keywords(name, *[o["name"] for o in others])
        par = parent_of.get(lei, {})
        rec = {
            "lei": lei,
            "name": name,
            "name_norm": name_norm(name),
            "dba": dba,
            "other_names": others,
            "street": prim["street"], "city": prim["city"], "state": prim["state"], "zip5": prim["zip5"],
            "country": prim["country"], "address_basis": basis,
            "legal_street": legal["street"], "legal_city": legal["city"], "legal_state": legal["state"],
            "legal_zip5": legal["zip5"], "legal_postal_raw": legal["postal_raw"], "legal_region_raw": legal["region_raw"],
            "legal_country": legal["country"],
            "hq_street": hq["street"], "hq_city": hq["city"], "hq_state": hq["state"], "hq_zip5": hq["zip5"],
            "hq_postal_raw": hq["postal_raw"], "hq_region_raw": hq["region_raw"], "hq_country": hq["country"],
            "jurisdiction": s(G(row, "Entity.LegalJurisdiction")),
            "legal_form_code": elf_code,
            "legal_form_name": (elf.get(elf_code) or {}).get("name") if elf_code else None,
            "legal_form_other": s(G(row, "Entity.LegalForm.OtherLegalForm")),
            "category": cat,
            "subcategory": s(G(row, "Entity.EntitySubCategory")),
            "entity_status": est,
            "registration_status": rst,
            "reg_authority_id": ra_id,
            "reg_authority_name": ra_label(ra.get(ra_id)) if ra_id else None,
            "reg_authority_jurisdiction": ((ra.get(ra_id) or {}).get("jurisdiction") if ra_id else None),
            "reg_authority_other": s(G(row, "Entity.RegistrationAuthority.OtherRegistrationAuthorityID")),
            "reg_entity_id": reg_eid,
            "reg_entity_id_withheld": withheld,
            "entity_creation_date": d10(G(row, "Entity.EntityCreationDate")),
            "entity_expiration_date": d10(G(row, "Entity.EntityExpirationDate")),
            "entity_expiration_reason": s(G(row, "Entity.EntityExpirationReason")),
            "successor_lei": s(G(row, "Entity.SuccessorEntity.1.SuccessorLEI")),
            "initial_registration_date": d10(G(row, "Registration.InitialRegistrationDate")),
            "last_update": d10(G(row, "Registration.LastUpdateDate")),
            "next_renewal": d10(G(row, "Registration.NextRenewalDate")),
            "managing_lou": s(G(row, "Registration.ManagingLOU")),
            "validation_sources": s(G(row, "Registration.ValidationSources")),
            "conformity": s(G(row, "ConformityFlag")),
            "direct_parent_lei": par.get("direct"),
            "ultimate_parent_lei": par.get("ultimate"),
            "keywords": kws,
        }
        out.write(json.dumps(rec, ensure_ascii=False, separators=(",", ":")) + "\n")
        # counters
        cnt["kept"] += 1
        cnt["both_us" if lc == "US" and hc == "US" else ("legal_us_only" if lc == "US" else "hq_us_only")] += 1
        cnt["status_" + str(est)] += 1
        cnt["reg_" + str(rst)] += 1
        cnt["cat_" + str(cat)] += 1
        active = est == "ACTIVE"
        business = cat not in ("FUND", "SOLE_PROPRIETOR") and ra_id != SEC_FUND_RA
        if withheld:
            cnt["reg_entity_id_withheld"] += 1
        for basis_key, st in (("legal", legal["state"] if legal["country"] == "US" else None),
                              ("hq", hq["state"] if hq["country"] == "US" else None)):
            if (basis_key == "legal" and legal["country"] != "US") or (basis_key == "hq" and hq["country"] != "US"):
                continue
            k = st or "--"
            by_state[k][basis_key + "_all"] += 1
            if active:
                by_state[k][basis_key + "_active"] += 1
                if business:
                    by_state[k][basis_key + "_active_business"] += 1
                    if kws:
                        by_state[k][basis_key + "_active_business_keyword"] += 1
        if kws:
            kw_rows.append({k: rec[k] for k in (
                "lei", "name", "name_norm", "dba", "keywords", "street", "city", "state", "zip5", "country",
                "address_basis", "legal_city", "legal_state", "hq_city", "hq_state", "category", "entity_status",
                "registration_status", "legal_form_code", "legal_form_name", "reg_authority_id", "reg_authority_name",
                "reg_entity_id", "initial_registration_date", "entity_creation_date", "direct_parent_lei",
                "ultimate_parent_lei")})
    out.close()
    fh.close()
    zf.close()
    os.replace(ent_tmp, os.path.join(a.stage_dir, "entities.jsonl.gz"))
    log(f"lei2 rows {src_rows:,}; US kept {kept:,}; keyword hits {len(kw_rows):,}")
    if files["lei2"]["record_count"] and src_rows != files["lei2"]["record_count"]:
        log(f"WARNING lei2 rows {src_rows:,} != index record_count {files['lei2']['record_count']:,}")

    # ---- 4. relationships
    rel_out = gzip.open(os.path.join(a.stage_dir, "relationships.jsonl.gz"), "wt", encoding="utf-8")
    rel_kept = 0
    rel_types = collections.Counter()
    for r in rels:
        cu, pu = r[0] in us_leis, (r[10] == "LEI" and r[1] in us_leis)
        if not (cu or pu):
            continue
        ci = lei_info.get(r[0], (None, None, None))
        pi = lei_info.get(r[1], (None, None, None)) if r[10] == "LEI" else (None, None, None)
        rel_out.write(json.dumps({
            "child_lei": r[0], "child_name": ci[0], "child_country": ci[1], "child_is_us": cu,
            "parent_lei": r[1] if r[10] == "LEI" else None, "parent_node_type": r[10],
            "parent_name": pi[0], "parent_country": pi[1], "parent_is_us": pu,
            "relationship_type": r[2], "relationship_status": r[3], "period_start": r[4], "period_end": r[5],
            "registration_status": r[6], "validation_sources": r[7], "initial_registration_date": r[8],
            "last_update": r[9]}, ensure_ascii=False, separators=(",", ":")) + "\n")
        rel_kept += 1
        rel_types[(r[2], r[3], "child_us" if cu else "parent_us_only")] += 1
    rel_out.close()
    log(f"relationships kept {rel_kept:,} of {len(rels):,}")

    # ---- keyword hits stage
    with gzip.open(os.path.join(a.stage_dir, "keyword_hits.jsonl.gz"), "wt", encoding="utf-8") as f:
        for r in kw_rows:
            f.write(json.dumps(r, ensure_ascii=False, separators=(",", ":")) + "\n")

    # ---- 5. web file
    def pname(lei):
        return lei_info.get(lei, (None,))[0] if lei else None

    web_rows = []
    for r in kw_rows:
        if r["entity_status"] != "ACTIVE" or r["category"] in ("FUND", "SOLE_PROPRIETOR") or \
                r["reg_authority_id"] == SEC_FUND_RA or r["country"] != "US":
            continue
        web_rows.append(r)
    rank = {"ISSUED": 0, "PENDING_TRANSFER": 1, "PENDING_ARCHIVAL": 1, "LAPSED": 2}
    # ISSUED first; then names with a keyword other than the noisy 'air' family (AIRPORT ROAD LLC etc.); then name
    web_rows.sort(key=lambda r: (rank.get(r["registration_status"], 3), r["keywords"] == ["air"],
                                 (r["name"] or "").upper()))
    cols = ["lei", "name", "dba", "keywords", "city", "state", "zip5", "address_basis", "legal_state", "legal_form",
            "reg_authority", "reg_entity_id", "registration_status", "initial_registration_date", "formed",
            "direct_parent_lei", "parent_name", "ultimate_parent_lei", "ultimate_parent_name"]
    rows = []
    for r in web_rows:
        rows.append([r["lei"], r["name"], r["dba"], r["keywords"], r["city"], r["state"], r["zip5"], r["address_basis"],
                     r["legal_state"], r["legal_form_name"] or r["legal_form_code"],
                     r["reg_authority_name"] or r["reg_authority_id"], r["reg_entity_id"], r["registration_status"],
                     r["initial_registration_date"], r["entity_creation_date"], r["direct_parent_lei"],
                     pname(r["direct_parent_lei"]), r["ultimate_parent_lei"], pname(r["ultimate_parent_lei"])])
    st_cols = ["state", "legal_active", "legal_active_business", "legal_active_business_keyword", "hq_active",
               "hq_active_business", "hq_active_business_keyword", "legal_all", "hq_all"]
    st_rows = []
    for st in sorted(by_state, key=lambda k: (-by_state[k]["hq_active_business"], k)):
        c = by_state[st]
        st_rows.append([None if st == "--" else st] + [c[k] for k in st_cols[1:]])
    kw_counts = collections.Counter(k for r in web_rows for k in r["keywords"])
    as_of = files["lei2"]["publish_date"]
    web = {
        "dataset": DATASET,
        "title": "GLEIF Legal Entity Identifiers: US aerospace, transport and logistics names",
        "source_url": files["lei2"]["url"],
        "retrieved": a.retrieved,
        "source_as_of": (as_of + " UTC") if as_of else None,
        "note": ("Entities in the GLEIF LEI Golden Copy whose legal or headquarters address is in the US and whose legal "
                 "or other name contains one of the keywords as a whole word (variants in the provenance file). Kept: "
                 "entity status ACTIVE, not a fund (category FUND or SEC fund register RA000665) and not a sole "
                 "proprietor; all " + f"{len(rows):,}" + " such entities are listed, ISSUED registrations first (LAPSED "
                 "means the yearly LEI renewal is overdue, not that the company closed), then names matching a keyword "
                 "other than 'air' alone, then by name. City/state/zip "
                 "are from the headquarters address when it is in the US, else the legal address ('address_basis'); "
                 "legal_state is the state of the legal (often registered-agent) address. 'air' also matches names "
                 "such as AIR LIQUIDE or air-conditioning firms and 'defense' matches non-military names; no further "
                 "exclusion is applied. LEIs are held mainly by larger or financially active firms, so this is a "
                 "join key list, not a census. reg_entity_id is the state registry file number where the registration "
                 "authority is a state register; ids from RA888888/RA999999 are withheld. Parent LEIs come from GLEIF "
                 "Level 2 ACTIVE accounting-consolidation links. Table 'counts_by_state' counts every US LEI by the state "
                 "of its legal address and of its headquarters address (state null = US address without a state code)."),
        "cols": cols,
        "rows": rows,
        "keyword_counts": dict(sorted(kw_counts.items(), key=lambda kv: -kv[1])),
        "tables": {"counts_by_state": {"cols": st_cols, "rows": st_rows,
                                       "note": "active = entity status ACTIVE; business = not FUND, not SOLE_PROPRIETOR, "
                                               "not SEC fund register RA000665; keyword = name matches a target keyword"}},
    }
    os.makedirs(os.path.dirname(WEB_PATH), exist_ok=True)
    with open(WEB_PATH, "w", encoding="utf-8") as f:
        json.dump(web, f, ensure_ascii=False, separators=(",", ":"))
    web_bytes = os.path.getsize(WEB_PATH)
    log(f"web rows {len(rows):,}; {web_bytes:,} bytes")
    if web_bytes > 2_000_000:
        raise SystemExit("web file over 2 MB")

    # ---- 6. provenance
    us_rel_child_active = sum(v for (t, st, side), v in rel_types.items() if side == "child_us" and st == "ACTIVE"
                              and t in CONSOLIDATION)
    ra_used = sorted({r["reg_authority_id"] for r in kw_rows if r["reg_authority_id"]})
    prov = {
        "dataset": DATASET,
        "title": "GLEIF Legal Entity Identifier (LEI) Golden Copy: US-registered and US-headquartered entities",
        "publisher": "Global Legal Entity Identifier Foundation (GLEIF)",
        "sources": [
            {"url": files["lei2"]["url"], "file": os.path.basename(files["lei2"]["path"]), "retrieved": a.retrieved,
             "bytes": files["lei2"]["bytes"], "sha256": files["lei2"]["sha256"],
             "source_as_of": (files["lei2"]["publish_date"] + " UTC") if files["lei2"]["publish_date"] else None,
             "what": f"Level 1 LEI-CDF full file, CSV ({files['lei2']['version']}), {files['lei2']['record_count']:,} "
                     "records per the index", "index_url": INDEX_URL},
            {"url": files["rr"]["url"], "file": os.path.basename(files["rr"]["path"]), "retrieved": a.retrieved,
             "bytes": files["rr"]["bytes"], "sha256": files["rr"]["sha256"],
             "source_as_of": (files["rr"]["publish_date"] + " UTC") if files["rr"]["publish_date"] else None,
             "what": f"Level 2 relationship records full file, CSV, {files['rr']['record_count']:,} records per the index",
             "index_url": INDEX_URL},
            {"url": ra_url, "file": ra_url.rsplit("/", 1)[1] if ra_url else None, "retrieved": a.retrieved,
             "bytes": ra_bytes, "sha256": ra_sha, "source_as_of": (re.search(r"(\d{4}-\d{2}-\d{2})", ra_url or "") or [None, None])[1]
             if ra_url else None, "what": "GLEIF Registration Authorities list (names RA codes)", "page": RA_PAGE},
            {"url": elf_url, "file": elf_url.rsplit("/", 1)[1] if elf_url else None, "retrieved": a.retrieved,
             "bytes": elf_bytes, "sha256": elf_sha, "source_as_of": (re.search(r"(\d{4}-\d{2}-\d{2})", elf_url or "") or [None, None])[1]
             if elf_url else None, "what": "ISO 20275 Entity Legal Forms code list (names ELF codes)", "page": ELF_PAGE},
        ],
        "licence": "GLEIF: LEI data is available free of charge under the Creative Commons CC0 1.0 public domain "
                   "dedication (" + LICENCE_URL + "); no attribution required, GLEIF cited anyway.",
        "refresh": "Golden Copy republished several times a day (this build used the "
                   + (as_of or "?") + " UTC publish); delta files (IntraDay, LastDay, LastWeek, LastMonth) also exist. "
                   "Weekly rebuild is sufficient for the portal.",
        "filters": ("lei2: every row whose Entity.LegalAddress.Country or Entity.HeadquartersAddress.Country is 'US' "
                    "(all entity and registration statuses, all categories, funds included) -> entities. rr: every "
                    "relationship whose child (StartNode) or parent (EndNode) is one of those US LEIs, all types and "
                    "statuses -> relationships. keyword_hits: US entities whose legal name or any other name has a "
                    "whole-word token in KEYWORD_VARIANTS. Web file: keyword hits that are entity status ACTIVE, not "
                    "category FUND or SOLE_PROPRIETOR, not registration authority RA000665 (SEC fund series), with a US "
                    "primary address; plus counts by state for all US entities. Registration-authority entity ids "
                    "under RA888888/RA999999 are withheld everywhere (free text, may be tax ids)."),
        "tables": {
            "entities": {
                "rows_source": src_rows, "rows_kept": kept,
                "fields": {
                    "lei": "Legal Entity Identifier (LEI)",
                    "name": "Entity.LegalName as published",
                    "name_norm": "derived matching key: upper-case, & -> AND, punctuation removed, trailing legal "
                                 "suffixes (LLC, INC, CORP, CO, LTD, LP, ...) dropped",
                    "dba": "first other name of type TRADING_OR_OPERATING_NAME, else null",
                    "other_names": "Entity.OtherEntityNames 1-5 as [{name, type}] (type e.g. PREVIOUS_LEGAL_NAME)",
                    "street, city, state, zip5, country": "primary address: the headquarters address when its country is "
                                                          "US, else the legal address (see address_basis); never mixed",
                    "address_basis": "'hq' or 'legal': which address the primary fields come from",
                    "legal_*": "Entity.LegalAddress: street = FirstAddressLine + AdditionalAddressLine 1-3; state = "
                               "Region 'US-XX' -> XX (US only); zip5 = first 5 digits of PostalCode (US only); "
                               "postal_raw/region_raw as published",
                    "hq_*": "Entity.HeadquartersAddress, same rules",
                    "jurisdiction": "Entity.LegalJurisdiction (US or US-XX)",
                    "legal_form_code": "Entity.LegalForm.EntityLegalFormCode (ISO 20275 ELF code)",
                    "legal_form_name": "ELF code list name (English row where present) for legal_form_code",
                    "legal_form_other": "Entity.LegalForm.OtherLegalForm",
                    "category / subcategory": "Entity.EntityCategory (GENERAL, FUND, BRANCH, SOLE_PROPRIETOR, "
                                              "RESIDENT_GOVERNMENT_ENTITY, ...) / Entity.EntitySubCategory",
                    "entity_status": "Entity.EntityStatus (ACTIVE / INACTIVE / NULL)",
                    "registration_status": "Registration.RegistrationStatus (ISSUED, LAPSED = renewal overdue, RETIRED, "
                                           "DUPLICATE, ANNULLED, PENDING_*)",
                    "reg_authority_id": "Entity.RegistrationAuthority.RegistrationAuthorityID (GLEIF RA code)",
                    "reg_authority_name / reg_authority_jurisdiction": "from the GLEIF RA list: '<jurisdiction>: <register name, else responsible organisation>' / jurisdiction (US row preferred when a code repeats)",
                    "reg_authority_other": "Entity.RegistrationAuthority.OtherRegistrationAuthorityID",
                    "reg_entity_id": "Entity.RegistrationAuthority.RegistrationAuthorityEntityID: the entity's number in "
                                     "that register (state file number for state registers); null when RA is "
                                     "RA888888/RA999999",
                    "reg_entity_id_withheld": "true when a RA888888/RA999999 id was present and withheld",
                    "entity_creation_date / entity_expiration_date / entity_expiration_reason": "Entity.* (YYYY-MM-DD)",
                    "successor_lei": "Entity.SuccessorEntity.1.SuccessorLEI",
                    "initial_registration_date / last_update / next_renewal": "Registration.* (YYYY-MM-DD)",
                    "managing_lou": "Registration.ManagingLOU (LEI of the issuing organisation)",
                    "validation_sources": "Registration.ValidationSources",
                    "conformity": "ConformityFlag",
                    "direct_parent_lei / ultimate_parent_lei": "parent LEI from an ACTIVE rr link of type "
                                                               "IS_DIRECTLY_CONSOLIDATED_BY / IS_ULTIMATELY_CONSOLIDATED_BY",
                    "keywords": "target keywords matched as whole words in name or other names",
                },
            },
            "relationships": {
                "rows_source": rr_rows, "rows_kept": rel_kept,
                "fields": {
                    "child_lei / parent_lei": "Relationship.StartNode.NodeID / EndNode.NodeID (parent null when the "
                                              "end node is not an LEI)",
                    "child_name / parent_name, child_country / parent_country": "legal name and legal-address country "
                                                                                 "of that LEI from the lei2 file",
                    "child_is_us / parent_is_us": "the LEI is in the entities table",
                    "relationship_type": "IS_DIRECTLY_CONSOLIDATED_BY, IS_ULTIMATELY_CONSOLIDATED_BY, "
                                         "IS_FUND-MANAGED_BY, IS_SUBFUND_OF, IS_INTERNATIONAL_BRANCH_OF, IS_FEEDER_TO",
                    "relationship_status": "Relationship.RelationshipStatus",
                    "period_start / period_end": "the RELATIONSHIP_PERIOD start/end date",
                    "registration_status / validation_sources / initial_registration_date / last_update":
                        "Registration.* of the relationship record",
                },
            },
            "keyword_hits": {
                "rows_source": kept, "rows_kept": len(kw_rows),
                "fields": {"(subset of entities fields)": "lei, name, name_norm, dba, keywords, primary address, "
                                                          "legal/hq city and state, category, statuses, legal form, "
                                                          "registration authority and id, dates, parent LEIs"},
            },
        },
        "keyword_variants": KEYWORD_VARIANTS,
        "stats": {
            "us_kept": kept,
            "address_basis": {k: cnt[k] for k in ("both_us", "legal_us_only", "hq_us_only")},
            "entity_status": {k[7:]: v for k, v in cnt.items() if k.startswith("status_")},
            "registration_status": {k[4:]: v for k, v in cnt.items() if k.startswith("reg_") and k != "reg_entity_id_withheld"},
            "category": {k[4:]: v for k, v in cnt.items() if k.startswith("cat_")},
            "reg_entity_id_withheld": cnt["reg_entity_id_withheld"],
            "active_consolidation_links_from_us_children": us_rel_child_active,
            "relationships_by_type_status": {f"{t}|{st}|{side}": v for (t, st, side), v in sorted(rel_types.items(),
                                                                                                  key=lambda kv: -kv[1])},
            "keyword_hits_all": len(kw_rows),
            "web_rows": len(rows),
            "web_keyword_counts": dict(kw_counts),
            "registration_authorities_in_keyword_hits": len(ra_used),
        },
        "keys": ["lei", "name", "name_norm", "dba", "other_names", "reg_authority_id + reg_entity_id (state registry "
                 "file number; joins state_registries)", "street", "city", "state", "zip5", "legal_* and hq_* "
                 "addresses", "direct_parent_lei", "ultimate_parent_lei"],
        "gaps": [
            "No phone, website, NAICS, officers, revenue or employee counts in LEI data; no EIN or DUNS (none stored).",
            "Coverage: an LEI is paid for and renewed yearly, so the file favours larger or financially active firms "
            "(lessors, SPVs, banks, listed companies, funds); most small repair stations and trucking firms have no LEI.",
            f"{cnt['reg_LAPSED']:,} US rows have registration status LAPSED (renewal overdue): the company may still "
            "operate, but its record has not been re-validated.",
            "Delaware legal addresses are often registered-agent addresses; use hq_* (address_basis) for location.",
            "Reporting-exceptions file (repex: why an entity reports no parent) not used.",
            "Registration-authority entity ids under RA888888/RA999999 withheld (free text, may be tax ids).",
            "Keyword matching is on names only; 'air' and 'defense' include unrelated names (air conditioning, "
            "legal defense). Funds, SPVs and plans remain in stage keyword_hits (filtered from the web file only).",
            "Parent names are GLEIF legal names; only parents that themselves hold an LEI are linked.",
        ],
        "script": SCRIPT_REL,
    }
    with open(PROV_PATH, "w", encoding="utf-8") as f:
        json.dump(prov, f, ensure_ascii=False, indent=1)

    # ---- cleanup
    if not a.keep_raw:
        for typ in ("lei2", "rr"):
            try:
                os.remove(files[typ]["path"])
                log(f"deleted {files[typ]['path']}")
            except FileNotFoundError:
                pass
    log(f"done in {time.time() - t0:.0f}s")


if __name__ == "__main__":
    sys.exit(main())
