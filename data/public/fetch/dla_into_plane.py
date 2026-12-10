#!/usr/bin/env python3
"""dla_into_plane: DLA Energy Into-Plane contracts at US airports (fuel vendor, into-plane refueling operator,
contract period and estimated quantity), from the Into-Plane Contract Information System (IPCIS).

Source (Defense Logistics Agency Energy, no key, no login, no form, User-Agent "ATL-public-data/1.0")
    The "Download spreadsheet" link of https://cis.energy.dla.mil/ipcis/Ipcis with a blank search returns the
    whole contracts table as one CSV:
        https://cis.energy.dla.mil/ipcis/Download?searchValue=&field=Location&recordType=Contracts
    One plain GET (the server sets session and firewall cookies but answers a cookieless GET in full); typed search
    values hit the site's firewall, so the script downloads once and filters locally. No robots.txt is published;
    the landing page links only the DoD privacy and security notice, which does not restrict reading public pages.
    Layout: line 1 is a banner ("Source Selection Information - See FAR 2.101 and 3.104"), line 2 blank, line 3 an
    18-column header (with an empty first and last column): LOCATION, ICAO, COUNTRY/STATE, VENDOR NAME, REFUELING
    OPERATOR NAME, REFUELING OPERATOR ADDR, REFUELING OPERATOR PHONE, CONTRACT/SOLICIT NO/PR NO, CONTRACT PERIOD,
    LINE ITEM, PURCHASE PROGRAM, PRODUCT, ADDITIVES, MODE ID, QUANTITY, AWARD PRICE, TOTAL DOLLAR VALUE; a last row
    reads "TOTAL RECORDS: n".
    Never staged: REFUELING OPERATOR PHONE, AWARD PRICE, TOTAL DOLLAR VALUE (unit prices are what the banner marks
    as source selection information).

Filters
    * Kept: lines at US airports: COUNTRY/STATE a US state, DC, or a US territory (PR, GU, VI, AS, MP).
      Freely associated states (Palau, Marshall Islands) and foreign airports are dropped.
    * Person flag: every US line is kept with vendor, operator and operator address as published. individual = 1
      (reason in individual_basis) when the fuel vendor name reads as a person's name; operator_individual = 1
      (reason in operator_individual_basis) when the refueling operator name does.
    * gallons = QUANTITY on fuel product lines only (PRODUCT starts "TURBINE FUEL"); fee, tax and additive lines
      repeat the fuel quantity and get gallons null so sums do not double count.
    * Airport city, FAA LocID, lat and lon come from the FAA 5010 stage table (<cache>/stage/faa_airport_5010)
      matched on ICAO; the DLA file gives only the airport name.

Outputs
    stage  <stage-dir>/contracts.jsonl.gz      one row per contract line item at a US airport
    web    data/public/web/dla_into_plane.json  one row per US airport with a current contract, soonest end first
    prov   data/public/provenance/dla_into_plane.json
    The raw CSV goes to <cache>/raw/dla_into_plane/ipcis_contracts.csv.gz (gzip of the bytes served) and is deleted
    after staging unless --keep-raw.

Usage
    python3 data/public/fetch/dla_into_plane.py [--raw-dir DIR] [--stage-dir DIR] [--retrieved YYYY-MM-DD] [--keep-raw]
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

DATASET = "dla_into_plane"
UA = "ATL-public-data/1.0"
HOME = os.path.expanduser("~")
FETCH_DIR = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.abspath(os.path.join(FETCH_DIR, "..", "..", ".."))
CACHE = os.path.join(HOME, "ATL", "public-data-cache")
DEFAULT_RAW = os.path.join(CACHE, "raw", DATASET)
DEFAULT_STAGE = os.path.join(CACHE, "stage", DATASET)
FAA_AIRCRAFT = os.path.join(CACHE, "stage", "faa_registry", "aircraft.jsonl.gz")
FAA_5010 = os.path.join(CACHE, "stage", "faa_airport_5010", "airports.jsonl.gz")
WEB_PATH = os.path.join(REPO, "data", "public", "web", DATASET + ".json")
PROV_PATH = os.path.join(REPO, "data", "public", "provenance", DATASET + ".json")

LANDING = "https://cis.energy.dla.mil/ipcis/Ipcis"
URL = "https://cis.energy.dla.mil/ipcis/Download?searchValue=&field=Location&recordType=Contracts"
US_STATES = set("""AL AK AZ AR CA CO CT DE DC FL GA HI ID IL IN IA KS KY LA ME MD MA MI MN MS MO MT NE NV NH NJ NM NY NC
ND OH OK OR PA RI SC SD TN TX UT VT VA WA WV WI WY""".split())
TERRITORIES = {"PR": "PR", "GU": "GU", "VI": "VI", "AS": "AS", "MP": "MP", "PUERTO RICO(USA)": "PR", "PUERTO RICO": "PR",
               "GUAM": "GU", "GUAM(USA)": "GU", "VIRGIN ISLANDS": "VI", "AMERICAN SAMOA": "AS",
               "NORTHERN MARIANA ISLANDS": "MP"}
STATE_NAMES = {"ALABAMA": "AL", "ALASKA": "AK", "ARIZONA": "AZ", "ARKANSAS": "AR", "CALIFORNIA": "CA", "COLORADO": "CO",
               "CONNECTICUT": "CT", "DELAWARE": "DE", "FLORIDA": "FL", "GEORGIA": "GA", "HAWAII": "HI", "IDAHO": "ID",
               "ILLINOIS": "IL", "INDIANA": "IN", "IOWA": "IA", "KANSAS": "KS", "KENTUCKY": "KY", "LOUISIANA": "LA",
               "MAINE": "ME", "MARYLAND": "MD", "MASSACHUSETTS": "MA", "MICHIGAN": "MI", "MINNESOTA": "MN",
               "MISSISSIPPI": "MS", "MISSOURI": "MO", "MONTANA": "MT", "NEBRASKA": "NE", "NEVADA": "NV",
               "NEW HAMPSHIRE": "NH", "NEW JERSEY": "NJ", "NEW MEXICO": "NM", "NEW YORK": "NY",
               "NORTH CAROLINA": "NC", "NORTH DAKOTA": "ND", "OHIO": "OH", "OKLAHOMA": "OK", "OREGON": "OR",
               "PENNSYLVANIA": "PA", "RHODE ISLAND": "RI", "SOUTH CAROLINA": "SC", "SOUTH DAKOTA": "SD",
               "TENNESSEE": "TN", "TEXAS": "TX", "UTAH": "UT", "VERMONT": "VT", "VIRGINIA": "VA",
               "WASHINGTON": "WA", "WEST VIRGINIA": "WV", "WISCONSIN": "WI", "WYOMING": "WY"}
FUEL_RX = re.compile(r"^TURBINE FUEL", re.I)
NAME_WIDTH = 25  # vendor/operator names are cut at 25 characters in the source
PERIOD_RX = re.compile(r"^\s*(\d{2})/(\d{2})/(\d{4})\s*-\s*(\d{2})/(\d{2})/(\d{4})\s*(.*)$")

sys.path.insert(0, FETCH_DIR)
import resolve  # noqa: E402  (imports build_db; nm())
import sam_fpds_entities as sfe  # noqa: E402  (shared person-name screen)


def log(msg):
    print("[%s] %s" % (DATASET, msg), file=sys.stderr, flush=True)


def http_get(url, tries=4, timeout=180):
    for i in range(tries):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": UA})
            with urllib.request.urlopen(req, timeout=timeout) as r:
                return r.status, {k.lower(): v for k, v in r.headers.items()}, r.read()
        except urllib.error.HTTPError as e:
            if e.code not in (403, 429) and e.code < 500:
                raise
            log("HTTP %s (%d/%d)" % (e.code, i + 1, tries))
        except Exception as e:  # noqa: BLE001
            log("GET failed (%d/%d): %s" % (i + 1, tries, e))
        if i == tries - 1:
            raise RuntimeError("giving up on " + url)
        time.sleep(10 * (i + 1))


def person_basis(name, given, surnames):
    """Shared screen sam_fpds_entities.person_name_basis, then the exim_authorizations supplement for two-word names
    with no business word ('Surname, Given' with a common given name, or two common given names / surnames)."""
    basis = sfe.person_name_basis(name, given, surnames)
    if basis == "initial" and len(name) >= NAME_WIDTH and re.search(r"\s[A-Z]$", name.strip()):
        basis = None  # the source cuts names at 25 characters: 'HAMPTON ROADS EXECUTIVE A' is not a middle initial
    if basis:
        return basis
    up = (name or "").upper()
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


def us_state(v):
    v = (v or "").strip().upper()
    if v in US_STATES:
        return v
    return TERRITORIES.get(v)


def period(v):
    m = PERIOD_RX.match(v or "")
    if not m:
        return None, None, (v or "").strip() or None
    try:
        s = dt.date(int(m.group(3)), int(m.group(1)), int(m.group(2))).isoformat()
        e = dt.date(int(m.group(6)), int(m.group(4)), int(m.group(5))).isoformat()
    except ValueError:
        return None, None, v.strip()
    return s, e, (m.group(7).strip(" ()") or None)


def parse_addr(a):
    """'STREET  CITY  ST 12345' (double spaces) or 'STREET CITY STATENAME 12345'. Returns street, city, state, zip5;
    city only when the double-space layout makes it separable."""
    a = re.sub(r"\s*-\s*US\s*$", "", (a or "").strip())
    out = {"street": None, "city": None, "state": None, "zip5": None}
    if not a:
        return out
    m = re.match(r"^(?P<pre>.*?)[\s,]+(?P<st>[A-Z]{2}|[A-Z][A-Z ]+?)\s+(?P<zip>\d{5})(?:-?\d{4})?$", a)
    if not m:
        out["street"] = a
        return out
    st = m.group("st").strip()
    st = st if st in US_STATES or st in TERRITORIES else STATE_NAMES.get(st)
    if not st:
        out["street"] = a
        return out
    out["state"], out["zip5"] = TERRITORIES.get(st, st), m.group("zip")
    parts = [p.strip() for p in re.split(r"\s{2,}", m.group("pre")) if p.strip()]
    if len(parts) >= 2:
        out["street"], out["city"] = " ".join(parts[:-1]), parts[-1]
    else:
        out["street"] = m.group("pre").strip() or None
    return out


def to_int(v):
    v = (v or "").replace(",", "").strip()
    return int(v) if re.fullmatch(r"\d+", v) else None


def load_5010():
    out = {}
    if not os.path.exists(FAA_5010):
        return out, None
    as_of = None
    with gzip.open(FAA_5010, "rt") as f:
        for line in f:
            d = json.loads(line)
            as_of = as_of or d.get("as_of")
            k = d.get("icao_id")
            if k and (k not in out or (d.get("facility_type") == "AIRPORT" and out[k].get("facility_type") != "AIRPORT")):
                out[k] = d
    return out, as_of


def write_jsonl(path, rows):
    tmp = path + ".tmp"
    with gzip.open(tmp, "wt", encoding="utf-8") as g:
        for r in rows:
            g.write(json.dumps(r, ensure_ascii=False, separators=(",", ":")) + "\n")
    os.replace(tmp, path)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--raw-dir", default=DEFAULT_RAW)
    ap.add_argument("--stage-dir", default=DEFAULT_STAGE)
    ap.add_argument("--retrieved", default=dt.date.today().isoformat())
    ap.add_argument("--keep-raw", action="store_true")
    a = ap.parse_args()
    os.makedirs(a.raw_dir, exist_ok=True)
    os.makedirs(a.stage_dir, exist_ok=True)

    status, hdr, body = http_get(URL)
    if "text/csv" not in hdr.get("content-type", "") or b"LOCATION" not in body[:3000]:
        raise SystemExit("unexpected answer (%s, %s): the endpoint may now need a session; stopping"
                         % (status, hdr.get("content-type")))
    raw_path = os.path.join(a.raw_dir, "ipcis_contracts.csv.gz")
    with gzip.open(raw_path, "wb") as f:
        f.write(body)
    sha, nbytes = hashlib.sha256(body).hexdigest(), len(body)
    log("downloaded %d bytes" % nbytes)

    given, surnames = sfe.load_given_names(FAA_AIRCRAFT)
    apt, apt_as_of = load_5010()
    log("person screen: %d given, %d surnames; FAA 5010 ICAO airports %d" % (len(given), len(surnames), len(apt)))

    text = body.decode("utf-8", "replace")
    rows = list(csv.reader(io.StringIO(text, newline="")))
    hi = next(i for i, r in enumerate(rows) if "LOCATION" in r and "ICAO" in r)
    header = [h.strip() for h in rows[hi]]
    ix = {h: i for i, h in enumerate(header) if h}
    need = ["LOCATION", "ICAO", "COUNTRY/STATE", "VENDOR NAME", "REFUELING OPERATOR NAME", "REFUELING OPERATOR ADDR",
            "CONTRACT/SOLICIT NO/PR NO", "CONTRACT PERIOD", "LINE ITEM", "PURCHASE PROGRAM", "PRODUCT", "ADDITIVES",
            "MODE ID", "QUANTITY"]
    miss = [k for k in need if k not in ix]
    if miss:
        raise SystemExit("columns missing: %s" % miss)
    banner = rows[0][0].strip() if rows and rows[0] else None
    total_line = next((c for r in rows[hi + 1:] for c in r if "TOTAL RECORDS" in c), None)

    stats = collections.Counter()
    person_reasons = collections.Counter()
    out = []
    for r in rows[hi + 1:]:
        if len(r) < len(header) - 1 or not (r[ix["ICAO"]].strip() or r[ix["LOCATION"]].strip()):
            continue
        g = lambda k: r[ix[k]].strip() if ix[k] < len(r) else ""  # noqa: E731
        stats["lines_source"] += 1
        st = us_state(g("COUNTRY/STATE"))
        if not st:
            stats["not_us"] += 1
            continue
        vendor = re.sub(r"\s+", " ", g("VENDOR NAME")) or None
        operator = re.sub(r"\s+", " ", g("REFUELING OPERATOR NAME")) or None
        vb = person_basis(vendor, given, surnames) if vendor else None
        if vb:
            stats["individual_rows"] += 1
            person_reasons["vendor_" + vb] += 1
        addr = parse_addr(g("REFUELING OPERATOR ADDR"))
        ob = person_basis(operator, given, surnames) if operator else None
        if ob:
            stats["operator_individual_rows"] += 1
            person_reasons["operator_" + ob] += 1
        start, end, period_note = period(g("CONTRACT PERIOD"))
        product = re.sub(r"\s+", " ", g("PRODUCT")) or None
        qty = to_int(g("QUANTITY"))
        is_fuel = bool(product and FUEL_RX.match(product))
        icao = g("ICAO").upper() or None
        fa = apt.get(icao) if icao else None
        out.append({
            "icao": icao, "faa_lid": fa.get("faa_id") if fa else None,
            "airport": re.sub(r"\s+", " ", g("LOCATION")) or None,
            "city": fa.get("city") if fa else None, "state": st,
            "lat": fa.get("lat") if fa else None, "lon": fa.get("lon") if fa else None,
            "name": vendor, "name_key": resolve.nm(vendor) if vendor else None,
            "operator": operator, "operator_key": resolve.nm(operator) if operator else None,
            "operator_street": addr["street"], "operator_city": addr["city"], "operator_state": addr["state"],
            "operator_zip5": addr["zip5"],
            "contract_number": g("CONTRACT/SOLICIT NO/PR NO") or None,
            "start_date": start, "end_date": end, "period_note": period_note,
            "current": bool(end and end >= a.retrieved),
            "line_item": g("LINE ITEM") or None, "purchase_program": g("PURCHASE PROGRAM") or None,
            "product": product, "fuel_line": is_fuel, "additives": g("ADDITIVES") or None,
            "mode": g("MODE ID") or None, "quantity": qty, "gallons": qty if is_fuel else None,
            "individual": 1 if vb else 0, "individual_basis": vb,
            "operator_individual": 1 if ob else 0, "operator_individual_basis": ob,
        })
        stats["kept"] += 1
    out.sort(key=lambda x: (x["state"], x["icao"] or "", x["contract_number"] or "", x["line_item"] or ""))
    write_jsonl(os.path.join(a.stage_dir, "contracts.jsonl.gz"), out)
    gz_bytes = os.path.getsize(os.path.join(a.stage_dir, "contracts.jsonl.gz"))
    log("kept %d US lines of %d (not US %d, vendor individual %d, operator individual %d)"
        % (stats["kept"], stats["lines_source"], stats["not_us"], stats["individual_rows"],
           stats["operator_individual_rows"]))

    # true as-of: newest contract start date in the file (the publisher gives no file date)
    # (a few lines start after the retrieval date; those are future periods, not an as-of)
    starts = [x["start_date"] for x in out if x["start_date"] and x["start_date"] <= a.retrieved]
    source_as_of = max(starts) if starts else None
    future_starts = sum(1 for x in out if x["start_date"] and x["start_date"] > a.retrieved)

    # ---------------- web: one row per US airport with a current contract ----------------
    by = collections.OrderedDict()
    for x in out:
        if not x["current"]:
            continue
        b = by.setdefault(x["icao"], {"airport": x["airport"], "state": x["state"], "ops": [], "vendors": [],
                                      "gallons": 0, "has_gal": False, "ends": [], "ind": 0})
        if x["operator"] and x["operator"] not in b["ops"]:
            b["ops"].append(x["operator"])
        if x["name"] and x["name"] not in b["vendors"]:
            b["vendors"].append(x["name"])
        if x["gallons"] is not None:
            b["gallons"] += x["gallons"]
            b["has_gal"] = True
        if x["end_date"]:
            b["ends"].append(x["end_date"])
        if x["individual"] or x["operator_individual"]:
            b["ind"] = 1
    web_rows = []
    for icao, b in by.items():
        web_rows.append([icao, b["airport"], b["state"], "; ".join(b["ops"]) or None, "; ".join(b["vendors"]) or None,
                         b["gallons"] if b["has_gal"] else None, min(b["ends"]) if b["ends"] else None, b["ind"]])
    web_rows.sort(key=lambda r: (r[6] or "9999", -(r[5] or 0), r[0]))
    airports_any = len({x["icao"] for x in out})
    web = {
        "dataset": DATASET,
        "title": "DLA Energy into-plane fuel contracts at US airports: fuel vendor and refueling operator (snapshot)",
        "source_url": URL,
        "retrieved": a.retrieved,
        "source_as_of": source_as_of,
        "note": ("Snapshot of DLA Energy's Into-Plane Contract Information System contract list, retrieved %s; the "
                 "newest US contract period start up to that date is %s (the file carries no publication date). One row per "
                 "US airport (states, DC and territories) with a contract line whose period ends on or after the "
                 "retrieval date: %d airports of %d US airports listed. operator is the into-plane refueling "
                 "operator, vendor the fuel supplier on the contract (several are joined with ';'). gallons sums the "
                 "contracts' estimated quantity on turbine fuel lines over each full contract period (fee, tax and "
                 "additive lines repeat the quantity and are not counted). end_date is the soonest contract period "
                 "end at the airport; sorted soonest first, then larger gallons. individual = 1 when a current "
                 "vendor or operator name at the airport reads as a person's name (kept as published). Prices are "
                 "not shown."
                 % (a.retrieved, source_as_of, len(web_rows), airports_any)),
        "cols": ["icao", "airport", "state", "operator", "vendor", "gallons", "end_date", "individual"],
        "rows": web_rows,
    }
    with open(WEB_PATH, "w", encoding="utf-8") as f:
        json.dump(web, f, ensure_ascii=False, separators=(",", ":"))

    # ---------------- provenance ----------------
    ends = collections.Counter((x["end_date"] or "")[:4] for x in out if x["fuel_line"])
    fields = {
        "icao": "airport ICAO code (ICAO)", "faa_lid": "FAA location identifier from the FAA 5010 stage table, matched on ICAO",
        "airport": "airport name as published (LOCATION)",
        "city": "airport city from the FAA 5010 stage table, matched on ICAO (null when no match)",
        "state": "2-letter state or territory (COUNTRY/STATE; Puerto Rico and Guam mapped to PR, GU)",
        "lat": "airport latitude from FAA 5010", "lon": "airport longitude from FAA 5010",
        "name": "fuel vendor on the contract (VENDOR NAME); null when blank",
        "name_key": "resolve.nm(name)",
        "operator": "into-plane refueling operator (REFUELING OPERATOR NAME) as published; null when blank",
        "operator_key": "resolve.nm(operator)",
        "operator_street": "operator business address before the city (REFUELING OPERATOR ADDR); the whole address "
                           "text when city is not separable",
        "operator_city": "operator city, when the address separates it with double spaces",
        "operator_state": "operator state (2-letter; full state names mapped)", "operator_zip5": "operator ZIP5",
        "contract_number": "contract, solicitation or purchase request number (CONTRACT/SOLICIT NO/PR NO)",
        "start_date": "contract period start (CONTRACT PERIOD), ISO date",
        "end_date": "contract period end (CONTRACT PERIOD), ISO date",
        "period_note": "any text after the period (e.g. an effective-date note); null when none",
        "current": "end_date on or after the retrieval date",
        "line_item": "contract line item number (LINE ITEM)", "purchase_program": "DLA purchase program code (PURCHASE PROGRAM)",
        "product": "line product (PRODUCT): turbine fuel grade, federal excise tax, FSII additive, fees ...",
        "fuel_line": "true when PRODUCT starts 'TURBINE FUEL'",
        "additives": "additives on the line (ADDITIVES)", "mode": "delivery mode id (MODE ID): AIR, AIRWF, TRUCK ...",
        "quantity": "estimated quantity for the line over the contract period (QUANTITY), integer as published",
        "gallons": "quantity on fuel lines only (null on fee, tax and additive lines, which repeat the fuel quantity); "
                   "the file prints no unit, DLA into-plane quantities are US gallons",
        "individual": "1 when the fuel vendor name reads as a person's name (shared screen plus the two-word "
                      "supplement), else 0; the row is kept either way",
        "individual_basis": "reason for individual = 1, else null",
        "operator_individual": "1 when the refueling operator name reads as a person's name, else 0; operator and "
                               "its address are kept as published either way",
        "operator_individual_basis": "reason for operator_individual = 1, else null",
    }
    prov = {
        "dataset": DATASET,
        "title": "DLA Energy Into-Plane Contract Information System: contracts at US airports",
        "publisher": "Defense Logistics Agency (DLA) Energy",
        "source_url": URL,
        "sources": [{"url": URL, "file": "ipcis_contracts.csv", "retrieved": a.retrieved, "bytes": nbytes,
                     "sha256": sha, "source_as_of": source_as_of}],
        "landing_url": LANDING,
        "source_as_of": source_as_of,
        "source_as_of_note": "the file has no publication date; source_as_of is the newest contract period start "
                             "date on or before the retrieval date among the kept US lines (%d US lines start later). "
                             "Page build stamp seen on the landing page: 2026.05.28." % future_starts,
        "file_banner": banner,
        "file_total_line": total_line,
        "licence": ("U.S. Government work on a public DoD web page, no login. The CSV's first line reads 'Source "
                    "Selection Information - See FAR 2.101 and 3.104'; unit prices and dollar values are therefore "
                    "not staged, and republishing beyond internal use should be confirmed. Landing page links the "
                    "DoD privacy and security notice (https://www.defense.gov/Resources/Privacy); no robots.txt."),
        "refresh": "rolling as DLA Energy awards or modifies into-plane contracts (cadence not published); rerun "
                   "monthly, one GET",
        "filters": ("Kept contract lines whose COUNTRY/STATE is a US state, DC or a US territory (PR, GU, VI, AS, "
                    "MP); %d foreign or freely-associated-state lines dropped. Vendor names reading as a person's "
                    "name are kept and flagged individual = 1 (%d); operator names reading as a person's name are kept "
                    "with their address and flagged operator_individual = 1 (%d). Phone, award price and total dollar "
                    "value are never staged." % (stats["not_us"], stats["individual_rows"],
                                                 stats["operator_individual_rows"])),
        "tables": {"contracts": {"rows_source": stats["lines_source"], "rows_kept": stats["kept"],
                                 "gz_bytes": gz_bytes, "fields": fields,
                                 "individual_rows": stats["individual_rows"],
                                 "operator_individual_rows": stats["operator_individual_rows"],
                                 "airports": airports_any,
                                 "airports_with_current_contract": len(web_rows),
                                 "fuel_lines": sum(1 for x in out if x["fuel_line"]),
                                 "fuel_line_end_years": dict(sorted(ends.items())),
                                 "faa_5010_matched_lines": sum(1 for x in out if x["faa_lid"]),
                                 "faa_5010_as_of": apt_as_of}},
        "keys": ["icao", "faa_lid", "name (fuel vendor) + name_key", "operator + operator_key", "operator_zip5",
                 "contract_number"],
        "person_rule": ("Shared screen sam_fpds_entities.person_name_basis (FAA-registry given names and surnames) "
                        "plus the exim_authorizations two-word supplement (an 'initial' hit on a 25-character name ending in one "
                        "letter is a cut-off word, not a middle initial), on VENDOR NAME and REFUELING OPERATOR NAME. "
                        "Rows are kept and flagged, never dropped or blanked, for being a person (owner decision "
                        "2026-12-09): individual = 1 for a person-like vendor, operator_individual = 1 for a "
                        "person-like operator (reasons in individual_basis, operator_individual_basis); vendor, "
                        "operator and operator address stay as published. %d vendor and %d operator flags. Filter "
                        "individual = 0 and operator_individual = 0 for organisations only. Phone numbers, award "
                        "prices and dollar values are not staged for any row (column selection; the file is bannered "
                        "source selection information)." % (stats["individual_rows"],
                                                            stats["operator_individual_rows"])),
        "person_rows_dropped": 0,
        "individual_rows": {"contracts": stats["individual_rows"]},
        "operator_individual_rows": {"contracts": stats["operator_individual_rows"]},
        "person_counts": dict(person_reasons),
        "stats": dict(stats),
        "web": {"rows": len(web_rows), "rule": "one row per US airport with a current contract line; soonest "
                                               "end_date first"},
        "gaps": [
            "Includes sole proprietors and individual registrants as published: vendors and refueling operators whose "
            "name reads as a person's name are kept, with the operator's address, and flagged individual = 1 (%d "
            "lines) or operator_individual = 1 (%d lines). The flag is a name-shape test on names the source cuts at "
            "25 characters, so it can miss individuals and flag a firm named after a person; filter on the flags for "
            "organisations only. Operator phone is not staged for any row."
            % (stats["individual_rows"], stats["operator_individual_rows"]),
            "No publication date in the file; source_as_of is the newest US contract start date up to the retrieval date.",
            "Quantity unit is not printed; DLA into-plane quantities are US gallons. Quantities are estimates for "
            "the full contract period, not annual volumes.",
            "Award price and total dollar value are left out (the file is bannered as source selection information).",
            "Airport city comes from the FAA 5010 table by ICAO; %d lines had no ICAO match."
            % sum(1 for x in out if not x["faa_lid"]),
            "Operator addresses written with single spaces do not separate street from city; operator_street then "
            "holds both.",
            "Chain operators (Signature, Atlantic, Million Air, Sheltair ...) appear under several spellings and "
            "station suffixes; name_key / operator_key normalise only case and punctuation.",
            "Some lines have no operator or vendor name in the source.",
        ],
        "script": "data/public/fetch/%s.py" % DATASET,
    }
    with open(PROV_PATH, "w", encoding="utf-8") as f:
        json.dump(prov, f, ensure_ascii=False, indent=1)
    log("web rows %d; stage gz %d bytes; as of %s" % (len(web_rows), gz_bytes, source_as_of))
    if not a.keep_raw:
        shutil.rmtree(a.raw_dir, ignore_errors=True)


if __name__ == "__main__":
    main()
