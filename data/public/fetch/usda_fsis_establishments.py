#!/usr/bin/env python3
"""usda_fsis_establishments: USDA FSIS Meat, Poultry and Egg Product Inspection (MPI) Directory, one row per plant.

Source (USDA Food Safety and Inspection Service, no key, no login, User-Agent "ATL-public-data/1.0")
    https://www.fsis.usda.gov/sites/default/files/media_file/documents/MPI_Directory_by_Establishment_Name.csv
    Landing page: https://www.fsis.usda.gov/inspection/establishment/meat-poultry-and-egg-product-inspection-directory
    One CSV (about 1.8 MB) of every establishment under federal inspection: establishment id and number, name, DUNS
    (mostly blank), street, city, state, zip, phone, grant date, activities, dbas (brand names), district, circuit,
    size (Large / Small / Very Small / N / A), latitude, longitude, county, FIPS code. The file path has changed before
    (the 2021-07 path answers 403); the script stops with a clear message if this one stops answering.

Filters
    * Every establishment with a name is kept as published, dba list included. individual = 1 (reason in
      individual_basis) when the establishment name reads as a person's name (shared screen
      sam_fpds_entities.person_name_basis plus the narrow two-word supplement used by exim_authorizations);
      dba_individual = 1 when any dba entry does.
    * Not staged for any row (column selection, not a person rule): phone, district, circuit.
    * grant_date marks the date the current grant of inspection was issued; FSIS re-grants on a change of ownership, so a
      recent grant_date on an old plant is an ownership or registration change, not a newly built plant.

Outputs
    stage  <cache>/stage/usda_fsis_establishments/establishments.jsonl.gz
    web    data/public/web/usda_fsis_establishments.json  every establishment: TX, NM, AZ, CA first, then by size
    prov   data/public/provenance/usda_fsis_establishments.json
    The raw CSV goes to <cache>/raw/usda_fsis_establishments/<file>.csv.gz (gzip of the bytes served) and is deleted
    after staging unless --keep-raw.

Usage
    python3 data/public/fetch/usda_fsis_establishments.py [--raw-dir DIR] [--stage-dir DIR] [--retrieved YYYY-MM-DD]
                                                          [--keep-raw]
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
import sys
import time
import urllib.error
import urllib.request

DATASET = "usda_fsis_establishments"
TITLE = "USDA FSIS Meat, Poultry and Egg Product Inspection Directory: inspected establishments"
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

URL = "https://www.fsis.usda.gov/sites/default/files/media_file/documents/MPI_Directory_by_Establishment_Name.csv"
LANDING = "https://www.fsis.usda.gov/inspection/establishment/meat-poultry-and-egg-product-inspection-directory"
BORDER = ("TX", "NM", "AZ", "CA")
SIZE_RANK = {"Large": 0, "Small": 1, "Very Small": 2}
# Food-trade words that mark a business in this directory (the shared screen's business-word list has none of them, so
# plants such as 'Jennie-O Turkey Store' or 'Bar-S Foods' would otherwise read as people). A name holding one is never
# treated as a person's name.
FOOD_WORDS = set("""
MEAT MEATS MEATWORX FOOD FOODS FOODSERVICE PROVISION PROVISIONS POULTRY TURKEY TURKEYS CHICKEN BEEF PORK HAM HAMS BACON
SAUSAGE SAUSAGES JERKY SMOKEHOUSE SMOKED PACKING PACKERS PACKER PACKAGING PROCESSING PROCESSORS PROCESSOR SLAUGHTER
ABATTOIR BUTCHER BUTCHERS BUTCHERY LOCKER LOCKERS DELI DELICATESSEN BAKERY BAKERIES KITCHEN KITCHENS CATERING CATERERS
BBQ BARBECUE BURGER BURGERS GRILL CAFE RESTAURANT RESTAURANTS FACTORY PLANT STORE STORES MARKET MARKETS MARKETPLACE
SHOPPE MERCHANTS SPECIALTY SPECIALTIES FROZEN FARMS FARM RANCH RANCHES CREAMERY DAIRY EGG EGGS MOZZARELLA CHEESE PIZZA
PASTA SOUP SOUPS SALADS FRESH BRAND BRANDS BROTHERS BROS SONS BUILDING WAREHOUSE STORAGE COLD DISTRIBUTING DISTRIBUTOR
IMPORTS IMPORT EXPORT EXPORTS TRADING PET PETS GAME
""".split())

NEED = ["establishment_id", "establishment_number", "establishment_name", "duns_number", "street", "city", "state",
        "zip", "grant_date", "activities", "dbas", "size", "latitude", "longitude", "county", "fips_code"]

sys.path.insert(0, FETCH_DIR)
import sam_fpds_entities as sfe  # noqa: E402  (shared person screen; standard library only)


def log(msg):
    print("[%s] %s" % (DATASET, msg), file=sys.stderr, flush=True)


def http_get(url, tries=4, timeout=300):
    """GET with the plain client name; retries 429/403/5xx and network errors with backoff."""
    for i in range(tries):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": UA})
            with urllib.request.urlopen(req, timeout=timeout) as r:
                return r.status, r.read(), r.headers.get("Last-Modified")
        except urllib.error.HTTPError as e:
            log("HTTP %s (%d/%d) %s" % (e.code, i + 1, tries, url))
            if e.code not in (403, 429) and e.code < 500:
                return e.code, b"", None
            last = e.code
        except Exception as e:  # noqa: BLE001
            log("GET failed (%d/%d) %s: %s" % (i + 1, tries, url, e))
            last = None
        if i < tries - 1:
            time.sleep(10 * (i + 1))
    return last, b"", None


def person_basis(name, given, surnames):
    """Shared screen sam_fpds_entities.person_name_basis, then the narrow two-word supplement used by
    exim_authorizations ('Surname, Given' or two words that are both common given names or surnames)."""
    up = (name or "").upper()
    words = set(re.split(r"[^A-Z]+", up.replace("'", "")))
    if words & FOOD_WORDS or "N" in words:  # food-trade word, or 'N' as in 'Buck N Bull'
        return None
    basis = sfe.person_name_basis(name, given, surnames)
    if basis:
        return basis
    if not up or re.search(r"[0-9&@/]", up):
        return None
    toks = [t for t in re.split(r"[^\w]+", up.replace(".", "").replace("'", "")) if t]
    if not toks or not all(t.isalpha() and t.isascii() for t in toks):
        return None
    if set(toks) & (sfe.BUSINESS_WORDS | sfe.LEGAL_FORM_ABBREV):
        return None
    toks = [t for t in toks if t not in sfe.NAME_SUFFIXES]
    if len(toks) != 2:
        return None
    if "," in name and (toks[0] in given or toks[1] in given):
        return "surname_comma_given"
    if all(t in given or t in surnames for t in toks):
        return "two_name_words"
    return None


EMAIL_RX = re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+")
_emails = [0]


def clean(v):
    """Whitespace-normalised text with any email address removed (one street value carries a person's email)."""
    v = v or ""
    if EMAIL_RX.search(v):
        _emails[0] += 1
        v = EMAIL_RX.sub("", v)
    v = re.sub(r"\s+", " ", v).strip()
    return v or None


def num(v):
    try:
        return round(float(v), 6)
    except (TypeError, ValueError):
        return None


def iso(v):
    v = (v or "").strip()
    try:
        return dt.date.fromisoformat(v[:10]).isoformat()
    except ValueError:
        m = re.match(r"^(\d{1,2})/(\d{1,2})/(\d{4})$", v)
        if m:
            return dt.date(int(m.group(3)), int(m.group(1)), int(m.group(2))).isoformat()
    return None


def write_jsonl(path, rows):
    with gzip.open(path, "wt", encoding="utf-8") as g:
        for r in rows:
            g.write(json.dumps(r, ensure_ascii=False, separators=(",", ":")) + "\n")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--raw-dir", default=DEFAULT_RAW)
    ap.add_argument("--stage-dir", default=DEFAULT_STAGE)
    ap.add_argument("--retrieved", default=dt.date.today().isoformat())
    ap.add_argument("--keep-raw", action="store_true")
    a = ap.parse_args()
    os.makedirs(a.raw_dir, exist_ok=True)
    os.makedirs(a.stage_dir, exist_ok=True)

    given, surnames = sfe.load_given_names(FAA_AIRCRAFT)
    log("person screen: %d given names, %d surnames" % (len(given), len(surnames)))

    status, body, last_mod = http_get(URL)
    if status != 200 or not body:
        raise SystemExit("FSIS directory answered HTTP %s at %s; the path may have moved (check %s)"
                         % (status, URL, LANDING))
    raw_path = os.path.join(a.raw_dir, URL.rsplit("/", 1)[1] + ".gz")
    with gzip.open(raw_path, "wb") as f:
        f.write(body)
    file_date = None
    if last_mod:
        try:
            file_date = dt.datetime.strptime(last_mod, "%a, %d %b %Y %H:%M:%S %Z").date().isoformat()
        except ValueError:
            file_date = None
    log("downloaded %d bytes (last-modified %s)" % (len(body), file_date))
    try:
        text = body.decode("utf-8-sig")
    except UnicodeDecodeError:
        text = body.decode("cp1252", "replace")
    rd = csv.DictReader(io.StringIO(text, newline=""))
    rd.fieldnames = [h.strip() for h in rd.fieldnames]
    missing = [h for h in NEED if h not in rd.fieldnames]
    if missing:
        raise SystemExit("missing columns: %s" % missing)

    stats = collections.Counter()
    reasons = collections.Counter()
    rows = []
    for rec in rd:
        stats["rows_source"] += 1
        name = clean(rec.get("establishment_name"))
        if not name:
            stats["blank_name"] += 1
            continue
        basis = person_basis(name, given, surnames)
        if basis:
            stats["individual_rows"] += 1
            reasons[basis] += 1
        dbas, dba_person = [], False
        for d in (rec.get("dbas") or "").split(";"):
            d = clean(d)
            if not d:
                continue
            if person_basis(d, given, surnames):
                stats["dba_entries_reads_as_person"] += 1
                dba_person = True
            dbas.append(d)
        if dba_person:
            stats["dba_individual_rows"] += 1
        acts = [x for x in (clean(s) for s in (rec.get("activities") or "").split(";")) if x]
        size = clean(rec.get("size"))
        if size and size.replace(" ", "").upper() == "N/A":
            size = "N/A"
        z = re.sub(r"[^0-9]", "", rec.get("zip") or "")
        st = (clean(rec.get("state")) or "").upper() or None
        rows.append({
            "establishment_id": clean(rec.get("establishment_id")),
            "establishment_number": clean(rec.get("establishment_number")),
            "name": name,
            "dba": "; ".join(dbas) or None,
            "duns": clean(rec.get("duns_number")),
            "street": clean(rec.get("street")),
            "city": clean(rec.get("city")),
            "state": st,
            "zip5": z[:5] if len(z) >= 5 else None,
            "county": clean(rec.get("county")),
            "fips_code": clean(rec.get("fips_code")),
            "lat": num(rec.get("latitude")),
            "lon": num(rec.get("longitude")),
            "size": size,
            "activities": "; ".join(acts) or None,
            "slaughter": any("Slaughter" in x for x in acts),
            "processing": any("Processing" in x for x in acts),
            "export_certification": any(x == "Certification - Export" for x in acts),
            "egg_products": any("Egg" in x for x in acts),
            "grant_date": iso(rec.get("grant_date")),
            "individual": 1 if basis else 0,
            "individual_basis": basis,
            "dba_individual": 1 if dba_person else 0,
        })
    newest_grant = max((r["grant_date"] for r in rows if r["grant_date"]), default=None)
    log("kept %d of %d (individual %d, blank %d); newest grant %s"
        % (len(rows), stats["rows_source"], stats["individual_rows"], stats["blank_name"], newest_grant))

    rows.sort(key=lambda r: (0 if r["state"] == "TX" else (1 if r["state"] in BORDER else 2),
                             SIZE_RANK.get(r["size"], 3), r["state"] or "", (r["name"] or "").upper()))
    stage_path = os.path.join(a.stage_dir, "establishments.jsonl.gz")
    write_jsonl(stage_path, rows)
    gz_bytes = os.path.getsize(stage_path)

    sizes = collections.Counter(r["size"] or "blank" for r in rows)
    border_n = sum(1 for r in rows if r["state"] in BORDER)
    cols = ["establishment_number", "name", "dba", "city", "state", "zip5", "size", "activities", "grant_date",
            "lat", "lon", "individual"]
    web = {
        "dataset": DATASET,
        "title": "USDA FSIS inspected meat, poultry and egg plants (directory snapshot)",
        "source_url": LANDING,
        "retrieved": a.retrieved,
        "source_as_of": newest_grant,
        "note": ("Every establishment in the USDA FSIS Meat, Poultry and Egg Product Inspection Directory (file dated %s; "
                 "newest grant of inspection %s). Rule: Texas first, then the other border states (NM, AZ, CA) (%d "
                 "plants in the four states), then all others; within each group Large, Small, Very Small, then size not given, then state and "
                 "name. %d rows. grant_date is the date of the current grant of inspection; FSIS re-grants on a change "
                 "of ownership, so a recent date on an established plant usually means new ownership, not a new "
                 "plant. dba lists brand names. individual = 1 marks a plant whose name reads as a person's name "
                 "(kept as published)."
                 % (file_date, newest_grant, border_n, len(rows))),
        "cols": cols,
        "rows": [[r[c] for c in cols] for r in rows],
    }
    with open(WEB_PATH, "w", encoding="utf-8") as f:
        json.dump(web, f, ensure_ascii=False, separators=(",", ":"))
    log("web: %d rows, %d bytes" % (len(rows), os.path.getsize(WEB_PATH)))

    prov = {
        "dataset": DATASET,
        "title": TITLE,
        "publisher": "U.S. Department of Agriculture, Food Safety and Inspection Service (FSIS)",
        "source_url": LANDING,
        "sources": [{"url": URL, "file": os.path.basename(raw_path), "retrieved": a.retrieved, "bytes": len(body),
                     "sha256": hashlib.sha256(body).hexdigest(), "last_modified": file_date,
                     "rows": stats["rows_source"], "source_as_of": newest_grant}],
        "source_as_of": newest_grant,
        "source_as_of_note": ("Newest grant_date in the file (%s). The file itself is dated %s (HTTP Last-Modified); "
                              "FSIS publishes no other as-of date." % (newest_grant, file_date)),
        "licence": ("U.S. Government work, public domain (17 U.S.C. 105); published by FSIS for public download. "
                    "No key, login or registration was used."),
        "refresh": ("FSIS replaces the file as establishments are granted, withdrawn or changed (in practice weekly). "
                    "Re-running the script downloads the one CSV again (1 request, about 1.8 MB)."),
        "filters": ("All establishments kept except %d with a blank name. Establishments whose name reads as a "
                    "person's name are kept and flagged individual = 1 (%d); dba entries that read as a person's name "
                    "are kept as published (%d entries, flagged dba_individual = 1 on %d rows). %d email "
                    "address(es) found in text fields (e.g. appended to a street) were removed. Phone, district and "
                    "circuit are not staged for any row (column selection)."
                    % (stats["blank_name"], stats["individual_rows"], stats["dba_entries_reads_as_person"],
                       stats["dba_individual_rows"], _emails[0])),
        "tables": {
            "establishments": {
                "rows_source": stats["rows_source"], "rows_kept": len(rows), "gz_bytes": gz_bytes,
                "individual_rows": stats["individual_rows"],
                "level": "one row per establishment (establishment_id)",
                "fields": {
                    "establishment_id": "FSIS establishment id (establishment_id)",
                    "establishment_number": "FSIS establishment number as published, e.g. 'M669+P669' (M meat, P "
                                            "poultry, V voluntary, G egg products)",
                    "name": "establishment (plant legal) name as published (establishment_name)",
                    "dba": "brand / doing-business-as names, '; '-separated (dbas), as published",
                    "duns": "DUNS number when published (mostly blank)",
                    "street": "plant street address", "city": "city", "state": "2-letter state",
                    "zip5": "first 5 digits of zip", "county": "county name", "fips_code": "5-digit county FIPS",
                    "lat": "latitude as published", "lon": "longitude as published",
                    "size": "FSIS size class: Large, Small, Very Small, N/A or null",
                    "activities": "inspection activities, '; '-separated (e.g. Meat Slaughter; Poultry Processing; "
                                  "Certification - Export)",
                    "slaughter": "true when any activity is a slaughter activity",
                    "processing": "true when any activity is a processing activity",
                    "export_certification": "true when activities include Certification - Export",
                    "egg_products": "true when any activity concerns egg products",
                    "grant_date": "ISO date of the current grant of inspection (resets on change of ownership)",
                    "individual": "1 when the establishment name reads as a person's name (shared screen plus the "
                                  "two-word supplement; food-trade words never count), else 0; the row is kept",
                    "individual_basis": "reason for individual = 1 (e.g. initial, given_first), else null",
                    "dba_individual": "1 when any dba entry reads as a person's name, else 0; dba is kept as published",
                },
            },
        },
        "keys": ["establishment_number", "name", "dba", "street", "city", "state", "zip5", "lat", "lon", "duns"],
        "counts": {"size": dict(sizes), "border_states": border_n},
        "person_rule": ("An establishment name or dba entry is treated as a person's name under the shared screen "
                        "sam_fpds_entities.person_name_basis (letters only, 2-4 words, no business word, and a middle "
                        "initial or common given name/surname counted from the FAA registry's individual registrants) "
                        "plus the narrow two-word supplement used by exim_authorizations. Names holding a food-trade "
                        "word (FOOD_WORDS in the script: meats, foods, provisions, poultry, sausage, locker, kitchen, "
                        "brothers ...) or a standalone 'N' ('Buck N Bull') are never treated as people; without this "
                        "the shared screen flagged plants such as 'Jennie-O Turkey Store' and 'Bar-S Foods'. Rows are "
                        "kept and flagged, never dropped or blanked, for being a person (owner decision 2026-12-09): "
                        "such establishments are staged as published with individual = 1 (reason in individual_basis), "
                        "and dba entries that read as a person's name stay in dba (dba_individual = 1). %d rows "
                        "flagged. Filter individual = 0 for organisations only. Phone, district and circuit are not "
                        "staged for any row (column selection); email addresses are removed from every text field."
                        % stats["individual_rows"]),
        "person_rows_dropped": 0,
        "individual_rows": {"establishments": stats["individual_rows"]},
        "dba_individual_rows": stats["dba_individual_rows"],
        "person_reasons": dict(reasons),
        "gaps": [
            "Includes sole proprietors and individual registrants as published: plants whose name reads as a person's "
            "name are kept with name, dba, street, city, state, ZIP and coordinates and flagged individual = 1 (%d "
            "rows). The flag is a name-shape test, so it can miss individuals and flag a firm named after a person; "
            "filter individual = 0 for organisations. Phone is not staged for any row." % stats["individual_rows"],
            "grant_date is not an opening date: FSIS issues a new grant on a change of ownership or re-grant, so many "
            "long-established plants carry recent dates.",
            "Size is FSIS's HACCP size class (by employees and sales), not shipment volume; %d rows give N/A or no size."
            % (sizes.get("N/A", 0) + sizes.get("blank", 0)),
            "Only federally inspected plants (and some Talmadge-Aiken / cooperative plants listed by FSIS); state-"
            "inspected and custom-exempt plants are not in this file.",
            "The establishment name is the plant's legal name and often differs from the brand; dba carries brands.",
            "DUNS is blank for most rows; there is no UEI or EIN, so plants join other tables by name, city and state.",
            "The FSIS file path has changed before; if it moves the script stops and names the landing page.",
        ],
        "script": "data/public/fetch/%s.py" % DATASET,
    }
    with open(PROV_PATH, "w", encoding="utf-8") as f:
        json.dump(prov, f, ensure_ascii=False, indent=1)
        f.write("\n")

    if not a.keep_raw:
        shutil.rmtree(a.raw_dir, ignore_errors=True)
        log("raw folder deleted")
    print(json.dumps({"rows_source": stats["rows_source"], "rows_kept": len(rows),
                      "individual_rows": stats["individual_rows"],
                      "dba_individual_rows": stats["dba_individual_rows"], "gz_bytes": gz_bytes,
                      "source_as_of": newest_grant, "file_date": file_date, "web_bytes": os.path.getsize(WEB_PATH)}))


if __name__ == "__main__":
    main()
