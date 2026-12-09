#!/usr/bin/env python3
"""screening_list: trade.gov Consolidated Screening List, organisations only, as an exclusion flag.

Purpose
    A trade screening list used only to leave listed companies out of target lists. It is never shown in the portal and
    never published: there is no web file for this dataset. The stage table is read by the target-list builder only.

Source
    International Trade Administration (trade.gov), Consolidated Screening List, downloadable JSON file
    https://data.trade.gov/downloadable_consolidated_screening_list/v1/consolidated.json (no key, no login).
    The JSON has the same rows as the CSV variant (consolidated.csv) but gives each address as structured parts
    (address, city, state, postal_code, country) and lists every constituent list with its last-updated time.
    The file is rebuilt hourly by the publisher. HEAD requests return 404 on this host, so the script uses GET only.

Filters
    One stage row per list entry that is an organisation:
      * type "Entity" (the Treasury lists mark each entry as Entity, Individual, Vessel or Aircraft): kept, unless the
        name reads as a person's name by the shared screen (sam_fpds_entities.person_name_basis, tested for every
        country) or the entry carries a date of birth, place of birth, citizenship or nationality;
      * type blank (the Commerce and State lists leave type empty and mix organisations with people): kept only when
        the name carries an organisation word (company form or organisation noun, ORG_WORDS below) or a digit,
        the name does not read as a person's name, and no person column is filled. Blank-type entries without an
        organisation marker are not staged (they are counted as possible people);
      * type Individual, Vessel or Aircraft: never staged.
    Rows with a blank, redacted or placeholder name ('Address NN' location entries) are dropped. Alternate names that
    read as a person's name are left out of alt_names (counted). Nothing else is filtered: every organisation entry is kept, whatever its sector, because the
    table is an exclusion screen. Entity-key matches are reported, not used as a filter.

Fields never staged
    Dates of birth, places of birth, citizenships, nationalities, titles, ID documents and numbers (ids), remarks,
    programmes, notice citations, dates, licence text, vessel fields and source URLs.

Outputs
    stage  <stage-dir>/entities.jsonl.gz   one JSON object per kept list entry (fields in provenance)
    stage  <stage-dir>/fetch_meta.json     source file, hash, per-list last-updated dates and counts
    prov   data/public/provenance/screening_list.json
    The raw JSON is streamed to <raw-dir>, hashed, parsed and deleted (pass --keep-raw to keep it).

Usage
    python3 data/public/fetch/screening_list.py [--raw-dir DIR] [--stage-dir DIR] [--keep-raw]
"""
import argparse
import collections
import datetime as dt
import gzip
import hashlib
import json
import os
import re
import sys
import time
import urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import resolve  # noqa: E402  (imports build_db; used for nm, ztxt, us_state)
import sam_fpds_entities as sam  # noqa: E402  (shared person-name screen)

DATASET = "screening_list"
URL = "https://data.trade.gov/downloadable_consolidated_screening_list/v1/consolidated.json"
CSV_URL = "https://data.trade.gov/downloadable_consolidated_screening_list/v1/consolidated.csv"
LANDING = "https://www.trade.gov/consolidated-screening-list"
UA = "ATL-public-data/1.0"
HOME = os.path.expanduser("~")
CACHE = os.path.join(HOME, "ATL", "public-data-cache")
REPO = os.path.abspath(os.path.join(HERE, "..", "..", ".."))
DEFAULT_RAW = os.path.join(CACHE, "raw", DATASET)
DEFAULT_STAGE = os.path.join(CACHE, "stage", DATASET)
PROV_PATH = os.path.join(REPO, "data", "public", "provenance", DATASET + ".json")
FAA_AIRCRAFT = os.path.join(CACHE, "stage", "faa_registry", "aircraft.jsonl.gz")
ENTITY_KEYS = os.path.join(CACHE, "entity_keys.json.gz")

PERSON_COLS = ("dates_of_birth", "places_of_birth", "citizenships", "nationalities")

# Organisation markers for entries whose type the source leaves blank. A name counts as an organisation when one of its
# words is a company form (INC, LTD, OOO ...) or organisation noun (the shared BUSINESS_WORDS and LEGAL_FORM_ABBREV
# lists plus the words below, including common transliterated company forms), when a word of six or more letters
# starts with one of ORG_PREFIX or ends with one of ORG_SUFFIX, or when the name contains a digit.
ORG_WORDS = set("""
MINISTRY BUREAU DEPARTMENT AGENCY ORGANIZATION ORGANISATION ADMINISTRATION COMMITTEE COUNCIL BANK FACTORY PLANT WORKS
BRIGADE REGIMENT ARMY FORCE FORCES NAVY CORPS GUARD DIVISION BRANCH OFFICE FIRM TRADING TRADE TRADERS IMPORT EXPORT
SHIPPING AUTHORITY COMMISSION DIRECTORATE INSTITUTION EXCHANGE MARKET STORE SHOP HOTEL AIRLINE AIRPORT PORT REFINERY
PETROCHEMICAL PETROLEUM CHEMICAL CHEMICALS PHARMACEUTICAL PHARMACEUTICALS INVESTMENT INVESTMENTS CAPITAL FUND FINANCE
FINANCIAL INSURANCE STATION BASE SHIPYARD YARD DOCKYARD MINE MINING PROJECT PROJECTS SOCIETY UNION PARTY FRONT
MOVEMENT BATTALION ARMED MILITARY POLICE INTELLIGENCE NUCLEAR MISSILE SPACE OPTICS OPTICAL PHOTONICS SEMICONDUCTOR
SEMICONDUCTORS MICROELECTRONICS INSTRUMENT INSTRUMENTS EQUIPMENT IMPEX TEXTILE TEXTILES TELECOM TELECOMMUNICATIONS
INFORMATION INNOVATION INNOVATIONS DEVELOPMENT INDUSTRY MANUFACTURER ELECTRONIQUE COMPONENTS PARTS SUPPLIER SUPPLIERS
OOO OAO ZAO PAO TOO JSC OJSC CJSC PJSC NPO NPP OKB FGUP FSUE SFTUE UE RUE OAA KB NII TSNII GNTS GNPP
FZE FZCO FZC FZLLC DMCC LLC SDN BHD PVT PTE GMBH ESTABLISHMENT SPZOO SARL EURL SNC SAS
SAC SRL SLU ASA OYJ APS KFT ZRT DOO SRO SPOL EAD EOOD OOD LTDA EIRELI CIA CIE
AKTSIONERNOE OBSHCHESTVO OBSCHESTVO TOVARISHCHESTVO PREDPRIYATIE KOMPANIYA KOMPANIA OBEDINENIE OBYEDINENIE ZAVOD
KONTSERN KORPORATSIYA FIRMA KOMBINAT INSTITUT TSENTR UPRAVLENIE GRUPPA PROIZVODSTVENNOE NAUCHNO KONSTRUKTORSKOE
BYURO TEKHNOLOGII SISTEMY ANONIM SIRKETI LIMITED TICARET SANAYI SANAYII DIS SIRKETLERI KOLLEKTIF EMPRESA SOCIEDAD
SOCIEDADE COMPANIA COMPAGNIE SOCIETE SOCIETA INDUSTRIA INDUSTRIAS COMERCIAL COMERCIALIZADORA DISTRIBUIDORA
SERVICIOS CONSTRUCTORA INMOBILIARIA GRUPO CORPORACION ASOCIACION FUNDACION CENTRO LABORATORIO TALLER TALLERES
SHERKAT TEJARAT SANAT SANATI MOASSESEH MOASSESE BONYAD GOSTARESH TOLID SAZEH SAZI ZAKHIREH KESHTIRANI
YOUXIAN GONGSI JITUAN KEJI MAOYI SHIYE ZONGGONGSI YANJIUSUO DAXUE
""".split())
ORG_PREFIX = ("TECHNO", "TEKHNO", "ELECTRO", "ELEKTRO", "AERO", "AVIA", "AVTO", "AUTO", "PETROL", "PETROCHEM", "NEFTE",
              "GAZPROM", "ROSTEC", "ROSOBORON", "SPETS", "TRANS", "RADIOAVTO", "RADIOELEKTR", "RADIOELECTR", "MICRO",
              "MIKRO", "OPTO", "NANO", "INFO", "TELECOM", "TELEKOM", "TELEMETR", "CHEM", "KHIM", "SINO", "INTER", "EURO", "CYBER", "DIGI", "ENERGO", "STROY", "LOGIST", "EXPORT",
              "IMPORT")
ORG_SUFFIX = ("TECH", "TEKH", "TRONIC", "TRONICS", "TRONIKA", "TELECOM", "SATCOM", "SOFT", "CHIP", "PROM", "MASH",
              "EKSPORT", "EXPORT", "IMPORT", "IMPEX", "STROY", "SYSTEMS", "LOGISTICS", "TRADING", "NEFT", "ENERGO",
              "TRANS", "SERVICE", "SERVIS", "INVEST", "HOLDING", "GROUP")
ORG_ALL = set(sam.BUSINESS_WORDS) | set(sam.LEGAL_FORM_ABBREV) | ORG_WORDS
SHORT_NOT_ORG = {"DE", "AS", "AO", "ME", "IP", "AL", "EL", "LA", "DA", "DO", "DI", "DU", "LE", "EN", "BIN", "BEN", "US"}
# Blank, redacted or placeholder names ('Address 01' entries list a location, not an organisation).
REDACTED = re.compile(r"^(?:REDACTED|WITHHELD|N/?A|NONE|UNKNOWN|-+|\*+|X+|ADDRESS\s*\d+)$", re.I)


def log(msg):
    print("[%s] %s" % (DATASET, msg), file=sys.stderr, flush=True)


def http_get(url, timeout=300):
    return urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": UA}), timeout=timeout)


def download(url, dest, tries=3):
    """Stream url to dest; return (bytes, sha256, last_modified header)."""
    for attempt in range(1, tries + 1):
        try:
            h, n = hashlib.sha256(), 0
            with http_get(url) as r, open(dest, "wb") as f:
                lm = r.headers.get("Last-Modified")
                expected = r.headers.get("Content-Length")
                while True:
                    chunk = r.read(1 << 20)
                    if not chunk:
                        break
                    h.update(chunk)
                    f.write(chunk)
                    n += len(chunk)
            if expected and int(expected) != n:
                raise IOError("short read %d of %s bytes" % (n, expected))
            return n, h.hexdigest(), lm
        except Exception as e:  # noqa: BLE001 - retry any network error
            log("download attempt %d failed: %s" % (attempt, e))
            if os.path.exists(dest):
                os.remove(dest)
            if attempt == tries:
                raise
            time.sleep(10 * attempt)


def iso(v):
    """ISO date (YYYY-MM-DD) from an ISO datetime string or an HTTP date header."""
    if not v:
        return None
    m = re.match(r"^(\d{4}-\d{2}-\d{2})", v)
    if m:
        return m.group(1)
    try:
        return dt.datetime.strptime(v, "%a, %d %b %Y %H:%M:%S %Z").date().isoformat()
    except ValueError:
        return None


def txt(v):
    if v is None:
        return None
    v = re.sub(r"\s+", " ", str(v)).strip(" ,;")
    return v or None


def list_code(source_title):
    """Short code from the list title, e.g. 'Entity List (EL) - Bureau of ...' -> 'EL'; 'NS-MBS List' -> 'NS-MBS'."""
    m = re.search(r"\(([^)]+)\)", source_title or "")
    code = m.group(1) if m else (source_title or "?")
    return re.sub(r"\s+List$", "", code.strip())


def words(name):
    return [t for t in re.split(r"[^A-Z0-9]+", (name or "").upper().replace(".", "").replace("'", "")) if t]


def org_marker(name):
    """The reason a name reads as an organisation, or None."""
    toks = words(name)
    n = len(toks)
    for i, t in enumerate(toks):
        if t not in ORG_ALL:
            continue
        # Words of one or two letters (CO, SA, AB, PT ...) count only near the end of a name of two or more words,
        # where company forms sit, and never the particles that also occur inside personal names.
        if len(t) <= 2 and (n < 2 or i < n - 3 or t in SHORT_NOT_ORG):
            continue
        return "org_word"
    if re.search(r"[0-9]", name or ""):
        return "digit"
    for t in toks:
        if len(t) >= 6 and (t.startswith(ORG_PREFIX) or t.endswith(ORG_SUFFIX)):
            return "org_stem"
    return None


def person_basis(name, given, surnames):
    return sam.person_name_basis(name, given, surnames, None)


def norm_address(a):
    country = txt(a.get("country"))
    country = country.upper() if country else None
    us = country in ("US", "USA")
    state_raw = txt(a.get("state"))
    return {
        "street": txt(a.get("address")),
        "city": txt(a.get("city")),
        "state": resolve.us_state(state_raw) if us else None,
        "region": None if us else state_raw,
        "zip5": resolve.ztxt(a.get("postal_code")) if us else None,
        "postal_code": None if us else txt(a.get("postal_code")),
        "country": "US" if us else country,
    }


def load_keys():
    if not os.path.exists(ENTITY_KEYS):
        log("entity keys file missing: matches not computed")
        return None
    with gzip.open(ENTITY_KEYS, "rt") as f:
        d = json.load(f)
    keys = {k: set(d.get(k) or []) for k in ("uei", "dot", "cage", "name_zip5", "name_state")}
    names = {k.rsplit("|", 1)[0] for k in keys["name_zip5"]} | {k.rsplit("|", 1)[0] for k in keys["name_state"]}
    return keys, names, d.get("built")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--raw-dir", default=DEFAULT_RAW)
    ap.add_argument("--stage-dir", default=DEFAULT_STAGE)
    ap.add_argument("--keep-raw", action="store_true")
    a = ap.parse_args()
    os.makedirs(a.raw_dir, exist_ok=True)
    os.makedirs(a.stage_dir, exist_ok=True)
    retrieved = dt.date.today().isoformat()

    raw = os.path.join(a.raw_dir, "consolidated.json")
    log("downloading " + URL)
    nbytes, sha, last_mod = download(URL, raw)
    log("got %d bytes" % nbytes)
    with open(raw, encoding="utf-8") as f:
        doc = json.load(f)
    results = doc.get("results") or []
    total = doc.get("total")
    if total is not None and total != len(results):
        raise SystemExit("file says total=%s but holds %d rows" % (total, len(results)))
    built = iso(doc.get("search_performed_at")) or iso(last_mod) or retrieved
    lists = {}
    for s in doc.get("sources_used") or []:
        lists[list_code(s.get("source"))] = {"title": s.get("source"),
                                             "source_last_updated": iso(s.get("source_last_updated")),
                                             "import_rate": s.get("import_rate")}

    given, surnames = sam.load_given_names(FAA_AIRCRAFT)
    log("person screen: %d given names, %d surnames" % (len(given), len(surnames)))
    ek = load_keys()

    c = collections.Counter()
    by_list = collections.defaultdict(collections.Counter)
    match_counts = collections.Counter()
    name_only = 0
    alt_dropped = 0
    out_path = os.path.join(a.stage_dir, "entities.jsonl.gz")
    tmp = out_path + ".tmp"
    with gzip.open(tmp, "wt", encoding="utf-8") as out:
        for x in results:
            code = list_code(x.get("source"))
            typ = x.get("type") or None
            bl = by_list[code]
            bl["rows_source"] += 1
            c["rows_source"] += 1
            if typ in ("Individual",):
                c["drop_individual"] += 1
                bl["drop_individual"] += 1
                continue
            if typ in ("Vessel", "Aircraft"):
                c["drop_vessel_aircraft"] += 1
                bl["drop_vessel_aircraft"] += 1
                continue
            name = txt(x.get("name"))
            if not name or REDACTED.match(name):
                c["drop_blank_name"] += 1
                bl["drop_blank_name"] += 1
                continue
            if any(x.get(k) for k in PERSON_COLS):
                c["drop_person_columns"] += 1
                bl["drop_person_columns"] += 1
                continue
            if person_basis(name, given, surnames):
                c["drop_person_name"] += 1
                bl["drop_person_name"] += 1
                continue
            if typ is None:
                if not org_marker(name):
                    c["drop_blank_type_no_org_marker"] += 1
                    bl["drop_blank_type_no_org_marker"] += 1
                    continue
                basis = "blank_type_org_marker"
            elif typ == "Entity":
                basis = "type_entity"
            else:
                c["drop_other_type"] += 1
                bl["drop_other_type"] += 1
                continue

            alts = []
            for alt in x.get("alt_names") or []:
                alt = txt(alt)
                if not alt or REDACTED.match(alt) or alt.upper() == name.upper():
                    continue
                if person_basis(alt, given, surnames):
                    alt_dropped += 1
                    continue
                if alt not in alts:
                    alts.append(alt)
            addrs = [norm_address(ad) for ad in (x.get("addresses") or []) if isinstance(ad, dict)]
            addrs = [ad for ad in addrs if any(ad.values())]
            us_addrs = [ad for ad in addrs if ad["country"] == "US"]
            primary = (us_addrs or addrs or [{}])[0]
            name_key = resolve.nm(name)
            alt_keys = []
            for alt in alts:
                k = resolve.nm(alt)
                if k and k != name_key and k not in alt_keys:
                    alt_keys.append(k)
            all_keys = [k for k in [name_key] + alt_keys if k]

            match = None
            hit_name = False
            if ek:
                keys, names, _ = ek
                for kind, field in (("name_zip5", "zip5"), ("name_state", "state")):
                    vals = {ad[field] for ad in us_addrs if ad.get(field)}
                    if any("%s|%s" % (k, v) in keys[kind] for k in all_keys for v in vals):
                        match = kind
                        break
                hit_name = any(k in names for k in all_keys)
            if match:
                match_counts[match] += 1
            if hit_name:
                name_only += 1

            row = {
                "name": name,
                "alt_names": alts,
                "street": primary.get("street"),
                "city": primary.get("city"),
                "state": primary.get("state"),
                "zip5": primary.get("zip5"),
                "country": primary.get("country"),
                "addresses": addrs,
                "list_code": code,
                "entry_id": txt(x.get("id")),
                "kept_basis": basis,
                "name_key": name_key,
                "alt_name_keys": alt_keys,
                "match": match,
                "name_key_hit": hit_name,
                "as_of": (lists.get(code) or {}).get("source_last_updated") or built,
            }
            out.write(json.dumps(row, ensure_ascii=False, separators=(",", ":")) + "\n")
            c["rows_kept"] += 1
            c["kept_" + basis] += 1
            bl["rows_kept"] += 1
    os.replace(tmp, out_path)
    person_dropped = (c["drop_individual"] + c["drop_person_columns"] + c["drop_person_name"]
                      + c["drop_blank_type_no_org_marker"])
    log("rows %d, kept %d, matches %s, name-key hits %d" % (c["rows_source"], c["rows_kept"], dict(match_counts),
                                                             name_only))
    meta = {"url": URL, "retrieved": retrieved, "bytes": nbytes, "sha256": sha, "last_modified": iso(last_mod),
            "file_built": built, "lists": lists, "counts": dict(c), "by_list": {k: dict(v) for k, v in by_list.items()},
            "alt_names_dropped_person": alt_dropped, "matches": dict(match_counts), "name_key_hits": name_only,
            "entity_keys_built": ek[2] if ek else None, "person_rows_dropped": person_dropped}
    with open(os.path.join(a.stage_dir, "fetch_meta.json"), "w") as f:
        json.dump(meta, f, indent=1, sort_keys=True)
    if not a.keep_raw:
        os.remove(raw)
        log("raw file deleted")
    write_provenance(meta)


def write_provenance(m):
    c = m["counts"]
    lists_note = "; ".join("%s %s" % (k, v["source_last_updated"]) for k, v in sorted(m["lists"].items()))
    by_list_kept = ", ".join("%s %d" % (k, v.get("rows_kept", 0)) for k, v in sorted(m["by_list"].items())
                             if v.get("rows_kept"))
    prov = {
        "dataset": DATASET,
        "title": "Consolidated Screening List (organisations only) - exclusion flag",
        "publisher": "International Trade Administration, U.S. Department of Commerce (trade.gov)",
        "purpose": "Trade screening list used only to leave listed companies out of target lists. Never shown in the "
                   "portal and never published; no web file is written for this dataset.",
        "summary": "%d list rows read; %d organisation rows staged (%d typed Entity, %d blank-type with an organisation "
                   "marker); %d person rows not staged; %d vessel/aircraft rows not staged; %d staged row(s) match an "
                   "entity key (name_zip5 %d, name_state %d)." % (
                       c.get("rows_source", 0), c.get("rows_kept", 0), c.get("kept_type_entity", 0),
                       c.get("kept_blank_type_org_marker", 0), m["person_rows_dropped"],
                       c.get("drop_vessel_aircraft", 0), sum(m["matches"].values()),
                       m["matches"].get("name_zip5", 0), m["matches"].get("name_state", 0)),
        "sources": [{
            "url": m["url"], "file": "consolidated.json", "retrieved": m["retrieved"], "bytes": m["bytes"],
            "sha256": m["sha256"], "source_as_of": m["file_built"],
            "source_as_of_note": "Date the publisher compiled the file (search_performed_at; HTTP Last-Modified %s). "
                                 "The file combines constituent lists, each with its own last-updated date: %s."
                                 % (m["last_modified"], lists_note),
            "landing_url": LANDING,
            "alternate_formats": [CSV_URL],
        }],
        "licence": "U.S. Government work published by the International Trade Administration; the downloadable files "
                   "are offered openly with no key or login on " + LANDING + ". The page notes the files are an aid "
                   "for electronic screening and that the official lists are the reference.",
        "refresh": "Publisher re-imports the constituent lists hourly and rebuilds the file (Last-Modified changes "
                   "daily or more often). Re-run this script before each target-list build.",
        "filters": "Organisation entries only. Kept: type 'Entity' entries, and blank-type entries (the Commerce and "
                   "State lists do not fill type) whose name carries an organisation marker (a company form or "
                   "organisation word such as CO, LTD, LLC, OOO, GMBH, COMPANY, INSTITUTE, a transliterated company "
                   "form, an organisation stem such as TECHNO- or -TECH, or a digit). Not staged: type Individual, "
                   "Vessel and Aircraft entries; any entry with a date of birth, place of birth, citizenship or "
                   "nationality; any entry whose name reads as a person's name by the shared screen; blank-type "
                   "entries without an organisation marker; blank or redacted names. Alternate names that read as "
                   "a person's name are left out of alt_names (%d left out). No sector filter: every organisation "
                   "is kept because the table is an exclusion screen; entity-key matches are reported, not used to "
                   "filter. Kept rows per list: %s." % (m["alt_names_dropped_person"], by_list_kept),
        "person_rule": "Rows that are people are not staged at all: every type 'Individual' entry; every entry with a "
                       "date of birth, place of birth, citizenship or nationality; every entry whose name reads as a "
                       "person's name by sam_fpds_entities.person_name_basis (given names and surnames counted from "
                       "the FAA registry stage, tested for all countries); and every blank-type entry without an "
                       "organisation marker (those lists mix people and organisations, so an unmarked name is "
                       "treated as a possible person). Counted in person_rows_dropped; names are never written.",
        "person_rows_dropped": m["person_rows_dropped"],
        "person_rows_dropped_detail": {
            "type_individual": c.get("drop_individual", 0),
            "person_columns_filled": c.get("drop_person_columns", 0),
            "person_name_screen": c.get("drop_person_name", 0),
            "blank_type_no_org_marker": c.get("drop_blank_type_no_org_marker", 0),
        },
        "rows_not_staged_other": {
            "vessel_or_aircraft": c.get("drop_vessel_aircraft", 0),
            "blank_or_redacted_name": c.get("drop_blank_name", 0),
            "other_type": c.get("drop_other_type", 0),
        },
        "lists": {k: {"title": v["title"], "source_last_updated": v["source_last_updated"],
                      "rows_source": m["by_list"].get(k, {}).get("rows_source", 0),
                      "rows_kept": m["by_list"].get(k, {}).get("rows_kept", 0)}
                  for k, v in sorted(m["lists"].items())},
        "tables": {"entities": {
            "rows_source": c.get("rows_source", 0),
            "rows_kept": c.get("rows_kept", 0),
            "level": "list entry (an organisation may appear once per list it is on)",
            "fields": {
                "name": "Entry name as published (source field name).",
                "alt_names": "List of alternate names as published (source field alt_names), de-duplicated; "
                             "alternate names that read as a person's name are left out.",
                "street": "Street of the primary address: the first US address if the entry has one, else the "
                          "first address (addresses[].address).",
                "city": "City of the primary address (addresses[].city).",
                "state": "2-letter US state of the primary address; null outside the US (addresses[].state).",
                "zip5": "5-digit ZIP of the primary address, US only (addresses[].postal_code; 4-digit codes "
                        "zero-padded).",
                "country": "ISO 3166 alpha-2 country of the primary address (addresses[].country).",
                "addresses": "Every published address as {street, city, state (US 2-letter), region (non-US state or "
                             "province text), zip5 (US), postal_code (non-US), country}.",
                "list_code": "Short code of the constituent list the entry comes from (e.g. EL, SDN, MEU, UVL, SSI, "
                             "CMIC, DPL, DTC, ACN, NS-MBS, CAP), taken from the list title in the source field.",
                "entry_id": "The file's row id for the entry (source field id); a list-entry reference, not a "
                            "company identifier.",
                "kept_basis": "'type_entity' (source type Entity) or 'blank_type_org_marker' (source type blank, "
                              "name carries an organisation marker).",
                "name_key": "resolve.nm(name): the layer's normalised matching name.",
                "alt_name_keys": "resolve.nm() of each alternate name, de-duplicated, excluding name_key.",
                "match": "First entity key the entry matches, testing name_key and alt_name_keys with every US "
                         "address: 'name_zip5' then 'name_state'; null when none. The source carries no UEI, "
                         "DOT or CAGE.",
                "name_key_hit": "True when name_key or an alternate name key equals the normalised name of a "
                                "company the layer resolved, in any place (name-only; needs review before use).",
                "as_of": "ISO date the constituent list was last updated (sources_used.source_last_updated).",
            }}},
        "keys": ["name_key", "alt_name_keys", "zip5", "state", "country", "street", "city"],
        "match_rate": {"rows_kept": c.get("rows_kept", 0), "name_zip5": m["matches"].get("name_zip5", 0),
                       "name_state": m["matches"].get("name_state", 0), "uei": 0, "dot": 0, "cage": 0,
                       "name_key_hit_any_place": m["name_key_hits"], "entity_keys_built": m["entity_keys_built"]},
        "gaps": [
            "The Commerce and State lists in the file leave the entry type blank and mix people with organisations; "
            "blank-type entries without an organisation marker in the name (%d) are not staged, so some "
            "organisations with brand-only names are missing from the flag." % c.get("drop_blank_type_no_org_marker", 0),
            "The source publishes no UEI, CAGE, DUNS or DOT number; matching is by normalised name plus US ZIP or "
            "state only. Most entries have only non-US addresses, so place-based matches are rare; name-only hits "
            "are flagged separately (name_key_hit) and can be false positives.",
            "The trade.gov search API needs a subscription key, so it is not used; the keyless downloadable file "
            "carries the same rows.",
            "ID documents and registration numbers in the source (ids) are not staged.",
        ],
        "script": "data/public/fetch/%s.py" % DATASET,
    }
    with open(PROV_PATH, "w") as f:
        json.dump(prov, f, indent=1, ensure_ascii=False)
        f.write("\n")
    log("wrote " + os.path.relpath(PROV_PATH, REPO))


if __name__ == "__main__":
    main()
