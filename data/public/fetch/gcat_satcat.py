#!/usr/bin/env python3
"""gcat_satcat: US-owned payloads launched in the last 5 years (plus older US payloads still active), with owner and
manufacturer organisation names, from Jonathan McDowell's General Catalog of Artificial Space Objects (GCAT).

Citation (CC-BY 4.0 requires it): data from GCAT (J. McDowell, planet4589.org/space/gcat). Full: McDowell, Jonathan
C., 2020. General Catalog of Artificial Space Objects, https://planet4589.org/space/gcat

Sources (no key, no login, User-Agent "ATL-public-data/1.0", 1 request per second; robots.txt allows /space/gcat/)
    https://planet4589.org/space/gcat/tsv/cat/satcat.tsv        standard catalog (objects with a US satcat number)
    https://planet4589.org/space/gcat/tsv/cat/satcat100k.tsv    extended catalog (satcat numbers from 100000)
    https://planet4589.org/space/gcat/tsv/cat/tmpcat.tsv        temporary catalog (newly launched, not yet numbered)
    https://planet4589.org/space/gcat/tsv/derived/active.tsv    derived list of active payloads (with category)
    https://planet4589.org/space/gcat/tsv/tables/orgs.tsv       organisation codes -> names and state codes
    Columns used from the object catalogs: JCAT, Satcat, Launch_Tag, Type, Name, PLName, LDate, Status, Owner, State,
    Manufacturer, Bus, Mass, MassFlag, OpOrbit.

Filters
    * Payloads only (Type starting 'P') whose owner state (State) is US.
    * Launched within 5 years of the run date, or listed in active.tsv (older but still active).
    * GCAT names organisations, not people; owner and manufacturer names are still tested, and every row is kept as
      published: individual = 1 (reason in individual_basis) when the owner name reads as a person's name,
      manufacturer_individual = 1 when the manufacturer name does.
    GCAT publishes no planned (not yet launched) objects in these catalogs; tmpcat holds launched objects not yet
    numbered.

Outputs
    stage  <cache>/stage/gcat_satcat/objects.jsonl.gz     one row per kept object
           <cache>/stage/gcat_satcat/operators.jsonl.gz   one row per owner organisation code
    web    data/public/web/gcat_satcat.json               operators, most objects launched in 5 years first
    prov   data/public/provenance/gcat_satcat.json
    Raw TSVs go to <cache>/raw/gcat_satcat/<file>.tsv.gz (gzip of the bytes served) and are deleted after staging
    unless --keep-raw.

Usage
    python3 data/public/fetch/gcat_satcat.py [--raw-dir DIR] [--stage-dir DIR] [--retrieved YYYY-MM-DD] [--years 5]
                                             [--keep-raw]
"""
import argparse
import collections
import datetime as dt
import gzip
import hashlib
import json
import os
import re
import shutil
import sys
import time
import urllib.error
import urllib.request

DATASET = "gcat_satcat"
TITLE = "GCAT (J. McDowell): US-owned payloads of the last 5 years and active US payloads, with owners and makers"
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

BASE = "https://planet4589.org/space/gcat/"
LANDING = BASE
CATALOGS = [("satcat", "tsv/cat/satcat.tsv"), ("satcat100k", "tsv/cat/satcat100k.tsv"),
            ("tmpcat", "tsv/cat/tmpcat.tsv")]
ACTIVE = ("active", "tsv/derived/active.tsv")
ORGS = ("orgs", "tsv/tables/orgs.tsv")
CITATION = "data from GCAT (J. McDowell, planet4589.org/space/gcat)"
FULL_CITATION = ("McDowell, Jonathan C., 2020. General Catalog of Artificial Space Objects, "
                 "https://planet4589.org/space/gcat")
STATUS = {"O": "in orbit", "R": "reentered", "D": "deorbited", "L": "landed", "AR": "attached, reentered",
          "AO": "attached, in orbit", "OX": "in orbit, lost track", "DK": "docked", "DSO": "deep space, orbiting",
          "DSA": "deep space, arrived", "N": "no orbit / not tracked", "E": "exploded", "C": "catalogued in error",
          "GRP": "group", "TFR": "transferred", "ATT": "attached"}
MONTHS = {m: i for i, m in enumerate(["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov",
                                      "Dec"], 1)}

sys.path.insert(0, FETCH_DIR)
import sam_fpds_entities as sfe  # noqa: E402  (shared person screen; standard library only)

_last = [0.0]


def log(msg):
    print("[%s] %s" % (DATASET, msg), file=sys.stderr, flush=True)


def http_get(url, tries=4, timeout=300):
    for i in range(tries):
        wait = 1.0 - (time.time() - _last[0])
        if wait > 0:
            time.sleep(wait)
        _last[0] = time.time()
        try:
            req = urllib.request.Request(url, headers={"User-Agent": UA})
            with urllib.request.urlopen(req, timeout=timeout) as r:
                return r.read()
        except urllib.error.HTTPError as e:
            log("HTTP %s (%d/%d) %s" % (e.code, i + 1, tries, url))
            if e.code not in (403, 429) and e.code < 500:
                break
        except Exception as e:  # noqa: BLE001
            log("GET failed (%d/%d) %s: %s" % (i + 1, tries, url, e))
        time.sleep(10 * (i + 1))
    raise SystemExit("could not download %s; stopping" % url)


def parse_tsv(text):
    """(rows as dicts, 'Updated' stamp) for a GCAT TSV: first '#' line is the header, '# Updated ...' the stamp."""
    hdr, stamp, rows = None, None, []
    for line in text.splitlines():
        if line.startswith("#"):
            if hdr is None:
                hdr = [h.strip() for h in line[1:].split("\t")]
            elif "Updated" in line:
                stamp = line[1:].strip()
            continue
        if not line.strip():
            continue
        v = [x.strip() for x in line.split("\t")]
        rows.append(dict(zip(hdr, v)))
    return rows, stamp


def stamp_date(stamp):
    m = re.search(r"(\d{4})\s+(\w{3})\s+(\d{1,2})", stamp or "")
    if m and m.group(2) in MONTHS:
        return dt.date(int(m.group(1)), MONTHS[m.group(2)], int(m.group(3))).isoformat()
    return None


def ldate(v):
    """GCAT date '2026 Jul 11 0402:25' -> ('2026-07-11', '2026-07', exact); '2026 Jul' -> (None, '2026-07', False)."""
    v = (v or "").strip().rstrip("?")
    m = re.match(r"^(\d{4})(?:\s+(\w{3})(?:\s+(\d{1,2}))?)?", v)
    if not m:
        return None, None, False
    y = int(m.group(1))
    mo = MONTHS.get(m.group(2) or "")
    if not mo:
        return None, None, False
    if m.group(3):
        try:
            return dt.date(y, mo, int(m.group(3))).isoformat(), "%04d-%02d" % (y, mo), True
        except ValueError:
            pass
    return None, "%04d-%02d" % (y, mo), False


def num(v):
    try:
        f = float(v)
    except (TypeError, ValueError):
        return None
    return int(f) if f == int(f) else round(f, 1)


def nz(v):
    v = (v or "").strip()
    return None if v in ("", "-") else v


def person_basis(name, given, surnames):
    """Shared screen sam_fpds_entities.person_name_basis, then the narrow two-word supplement used by
    exim_authorizations. GCAT abbreviates University as 'U.' ('U. Alaska Fairbanks') and writes site qualifiers in
    parentheses ('Astrium (F) Toulouse'); neither marks a person, so such names skip the single-initial test."""
    if re.match(r"^\s*U\.\s", name or "") or "(F)" in (name or "") or re.search(r"\([A-Z]{1,3}\)", name or ""):
        return None
    basis = sfe.person_name_basis(name, given, surnames)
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


def write_jsonl(path, rows):
    with gzip.open(path, "wt", encoding="utf-8") as g:
        for r in rows:
            g.write(json.dumps(r, ensure_ascii=False, separators=(",", ":")) + "\n")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--raw-dir", default=DEFAULT_RAW)
    ap.add_argument("--stage-dir", default=DEFAULT_STAGE)
    ap.add_argument("--retrieved", default=dt.date.today().isoformat())
    ap.add_argument("--years", type=int, default=5)
    ap.add_argument("--keep-raw", action="store_true")
    a = ap.parse_args()
    os.makedirs(a.raw_dir, exist_ok=True)
    os.makedirs(a.stage_dir, exist_ok=True)
    run = dt.date.fromisoformat(a.retrieved)
    cutoff = run.replace(year=run.year - a.years) if not (run.month == 2 and run.day == 29) else \
        run.replace(year=run.year - a.years, day=28)
    given, surnames = sfe.load_given_names(FAA_AIRCRAFT)

    sources, texts = [], {}
    for tag, path in CATALOGS + [ACTIVE, ORGS]:
        url = BASE + path
        body = http_get(url)
        with gzip.open(os.path.join(a.raw_dir, os.path.basename(path) + ".gz"), "wb") as f:
            f.write(body)
        texts[tag] = body.decode("utf-8", "replace")
        sources.append({"url": url, "file": os.path.basename(path), "retrieved": a.retrieved, "bytes": len(body),
                        "sha256": hashlib.sha256(body).hexdigest()})
        log("%s: %d bytes" % (tag, len(body)))

    org_rows, org_stamp = parse_tsv(texts["orgs"])
    orgs = {}
    for o in org_rows:
        nm = nz(o.get("EName")) or nz(o.get("Name")) or nz(o.get("ShortName"))
        orgs[o.get("Code")] = {"name": nm, "state": nz(o.get("StateCode")), "parent": nz(o.get("Parent"))}
    active_rows, active_stamp = parse_tsv(texts["active"])
    active = {r["JCAT"]: r for r in active_rows}

    def org_name(code):
        """Names for a code as published ('LOFT/EDA' -> 'Loft Orbital / EarthDaily Analytics'); '?' marks doubt."""
        code = nz(code)
        if not code:
            return None, False, False
        unsure = code.endswith("?")
        parts = [p.strip().rstrip("?") for p in code.rstrip("?").split("/") if p.strip()]
        names = [orgs.get(p, {}).get("name") for p in parts]
        known = all(names)
        return " / ".join(n or p for n, p in zip(names, parts)), unsure or "?" in code, known

    stats = collections.Counter()
    reasons = collections.Counter()
    stamps = {}
    objects = []
    for tag, _p in CATALOGS:
        rows, stamp = parse_tsv(texts[tag])
        stamps[tag] = stamp
        for r in rows:
            stats["rows_" + tag] += 1
            if not (r.get("Type") or "").startswith("P") or r.get("State") != "US":
                continue
            stats["us_payloads"] += 1
            day, month, exact = ldate(r.get("LDate"))
            recent = bool(month and ((day and day >= cutoff.isoformat()) or
                                     (not day and month >= cutoff.isoformat()[:7])))
            is_active = r["JCAT"] in active
            if not (recent or is_active):
                continue
            owner_code = nz(r.get("Owner"))
            owner, owner_unsure, owner_known = org_name(owner_code)
            owner_b = person_basis(owner, given, surnames) if owner else None
            if owner_b:
                stats["individual_rows"] += 1
                reasons["owner_" + owner_b] += 1
            man_code = nz(r.get("Manufacturer"))
            man, man_unsure, man_known = org_name(man_code)
            man_b = person_basis(man, given, surnames) if man else None
            if man_b:
                stats["manufacturer_individual"] += 1
                reasons["manufacturer_" + man_b] += 1
            act = active.get(r["JCAT"]) or {}
            sat = nz(r.get("Satcat"))
            objects.append({
                "jcat": r["JCAT"],
                "satcat": int(sat) if sat and sat.isdigit() else None,
                "launch_tag": nz(r.get("Launch_Tag")),
                "object_name": nz(r.get("Name")),
                "payload_name": nz(r.get("PLName")),
                "launch_date": day,
                "launch_month": month,
                "launch_date_exact": exact,
                "name": owner,
                "owner_code": owner_code,
                "owner_code_known": owner_known,
                "manufacturer_code": man_code,
                "manufacturer_name": man,
                "manufacturer_uncertain": man_unsure if man_code else None,
                "manufacturer_country": (orgs.get((man_code or "").rstrip("?").split("/")[0], {}).get("state")
                                         if man_code else None),
                "bus": nz(r.get("Bus")),
                "country": r.get("State"),
                "orbit_class": nz(r.get("OpOrbit")),
                "mass_kg": num(r.get("Mass")),
                "mass_uncertain": (r.get("MassFlag") or "").strip() == "?",
                "status": nz(r.get("Status")),
                "status_desc": STATUS.get((r.get("Status") or "").rstrip("?")),
                "in_orbit": (r.get("Status") or "").rstrip("?") in ("O", "AO", "OX", "DK", "ATT"),
                "active": is_active,
                "active_category": nz(act.get("Category")),
                "launched_in_window": recent,
                "catalog": tag,
                "individual": 1 if owner_b else 0,
                "individual_basis": owner_b,
                "manufacturer_individual": 1 if man_b else 0,
            })
    objects.sort(key=lambda o: (o["launch_date"] or o["launch_month"] or "", o["jcat"]), reverse=True)
    newest = max((o["launch_date"] for o in objects if o["launch_date"]), default=None)
    log("objects %d (recent %d, active %d); newest launch %s"
        % (len(objects), sum(o["launched_in_window"] for o in objects), sum(o["active"] for o in objects), newest))

    # ---- operators: one row per owner code
    grp = collections.OrderedDict()
    for o in objects:
        k = o["owner_code"] or "-"
        g = grp.setdefault(k, {"name": o["name"], "individual": o["individual"],
                               "individual_basis": o["individual_basis"], "n5": 0, "active": 0, "dates": [], "mass": 0.0, "makers": collections
                               .Counter(), "buses": collections.Counter(), "orbits": collections.Counter(), "all": 0})
        g["all"] += 1
        if o["active"]:
            g["active"] += 1
        if o["launched_in_window"]:
            g["n5"] += 1
            if o["launch_date"] or o["launch_month"]:
                g["dates"].append(o["launch_date"] or o["launch_month"])
            g["mass"] += o["mass_kg"] or 0
            if o["manufacturer_name"]:
                g["makers"][o["manufacturer_name"]] += 1
            if o["bus"]:
                g["buses"][o["bus"]] += 1
            if o["orbit_class"]:
                g["orbits"][o["orbit_class"]] += 1

    def top(c, n=3):
        return [k for k, _v in sorted(c.items(), key=lambda kv: (-kv[1], kv[0]))[:n]]

    operators = []
    for code, g in grp.items():
        operators.append({
            "name": g["name"], "owner_code": None if code == "-" else code,
            "objects_5y": g["n5"], "active_objects": g["active"], "objects_kept": g["all"],
            "latest_launch_date": max(g["dates"]) if g["dates"] else None,
            "first_launch_date_5y": min(g["dates"]) if g["dates"] else None,
            "mass_kg_5y": int(round(g["mass"])),
            "top_manufacturers": top(g["makers"]), "top_buses": top(g["buses"]), "top_orbits": top(g["orbits"]),
            "country": "US",
            "individual": g["individual"], "individual_basis": g["individual_basis"],
        })
    operators.sort(key=lambda r: (-r["objects_5y"], -r["active_objects"], r["name"] or ""))
    log("operators %d" % len(operators))

    p_obj = os.path.join(a.stage_dir, "objects.jsonl.gz")
    p_op = os.path.join(a.stage_dir, "operators.jsonl.gz")
    write_jsonl(p_obj, objects)
    write_jsonl(p_op, operators)
    gz_obj, gz_op = os.path.getsize(p_obj), os.path.getsize(p_op)
    file_date = stamp_date(stamps.get("satcat"))
    for s in sources:
        s["source_as_of"] = newest if s["file"] in ("satcat.tsv", "satcat100k.tsv", "tmpcat.tsv") else (
            stamp_date(active_stamp) if s["file"] == "active.tsv" else stamp_date(org_stamp))

    cols = ["name", "owner_code", "objects_5y", "active_objects", "latest_launch_date", "top_manufacturers",
            "top_buses", "individual"]
    web = {
        "dataset": DATASET,
        "title": "US satellite owners by payloads launched in the last 5 years (GCAT snapshot, J. McDowell)",
        "source_url": LANDING,
        "retrieved": a.retrieved,
        "source_as_of": newest,
        "note": ("US-owned payloads launched %s to %s (catalog updated %s), grouped by owner organisation. Rule: most "
                 "payloads launched in the 5 years first, then most active payloads; all %d owners. active_objects "
                 "counts payloads GCAT lists as active (including older ones). top_manufacturers and top_buses are "
                 "the most frequent makers and satellite buses among the owner's payloads of the 5 years; a '?' in "
                 "GCAT's code marks an uncertain maker. Citation (CC-BY 4.0): %s."
                 % (cutoff.isoformat(), newest, file_date, len(operators), CITATION)),
        "cols": cols,
        "rows": [[r["name"], r["owner_code"], r["objects_5y"], r["active_objects"], r["latest_launch_date"],
                  "; ".join(r["top_manufacturers"]), "; ".join(r["top_buses"]), r["individual"]] for r in operators],
    }
    with open(WEB_PATH, "w", encoding="utf-8") as f:
        json.dump(web, f, ensure_ascii=False, separators=(",", ":"))

    prov = {
        "dataset": DATASET,
        "title": TITLE,
        "publisher": "Jonathan C. McDowell (Harvard-Smithsonian Center for Astrophysics), GCAT at planet4589.org",
        "source_url": LANDING,
        "citation": CITATION,
        "full_citation": FULL_CITATION,
        "sources": sources,
        "catalog_updated": {k: v for k, v in stamps.items()},
        "source_as_of": newest,
        "source_as_of_note": ("Newest launch date among kept objects (%s). GCAT stamps the catalog files 'Updated' %s "
                              "(UTC); GCAT is updated several times a week." % (newest, file_date)),
        "licence": ("CC-BY 4.0: 'GCAT is released under the Creative Commons CC-BY licence. You are free to use the "
                    "data in GCAT as long as you include a citation to it.' Cite as: %s (%s)." % (CITATION, BASE)),
        "refresh": ("Several times a week. Re-running downloads 5 files (about 23 MB) at 1 request per second and "
                    "rewrites every output."),
        "filters": ("Payloads (Type starting 'P') with owner state US in satcat, satcat100k and tmpcat, launched on or "
                    "after %s (%d of %d US payload rows) or listed in GCAT's active list. Rows whose owner name reads "
                    "as a person's name are kept and flagged individual = 1 (%d); manufacturer names that read as a "
                    "person's name are kept and flagged manufacturer_individual = 1 (%d)."
                    % (cutoff.isoformat(), sum(o["launched_in_window"] for o in objects), stats["us_payloads"],
                       stats["individual_rows"], stats["manufacturer_individual"])),
        "tables": {
            "objects": {
                "rows_source": sum(v for k, v in stats.items() if k.startswith("rows_")), "rows_kept": len(objects),
                "gz_bytes": gz_obj, "level": "one row per catalogued payload (JCAT)",
                "individual_rows": stats["individual_rows"],
                "fields": {
                    "jcat": "GCAT catalog id (JCAT)", "satcat": "US Space Force satcat number, null if none",
                    "launch_tag": "launch id (COSPAR style)", "object_name": "object name (Name)",
                    "payload_name": "payload name (PLName)",
                    "launch_date": "ISO launch date when GCAT gives the day", "launch_month": "YYYY-MM of launch",
                    "launch_date_exact": "false when GCAT gives only month or year",
                    "name": "owner organisation name from orgs.tsv (English name if given); 'A / B' for joint codes",
                    "owner_code": "GCAT owner code as published (Owner)",
                    "owner_code_known": "false when a code is not in orgs.tsv (the code is then shown as the name)",
                    "manufacturer_code": "GCAT manufacturer code as published ('?' marks uncertain attribution)",
                    "manufacturer_name": "manufacturer organisation name from orgs.tsv",
                    "manufacturer_uncertain": "true when GCAT marks the manufacturer with '?'",
                    "manufacturer_country": "state code of the (first) manufacturer in orgs.tsv",
                    "bus": "satellite bus as published", "country": "owner state code (State), always US here",
                    "orbit_class": "operational orbit class (OpOrbit, e.g. LLEO/I, GEO/S)",
                    "mass_kg": "launch mass, kg (Mass)", "mass_uncertain": "true when MassFlag is '?'",
                    "status": "GCAT status code (O, R, D, L, AO ...)", "status_desc": "plain-English status",
                    "in_orbit": "true when status says the object is (attached) in orbit",
                    "active": "true when the object is in GCAT's derived active-payload list",
                    "active_category": "mission category from the active list (COM, IMG, NAV, SIG, TECH ...)",
                    "launched_in_window": "true when launched within the 5-year window",
                    "catalog": "GCAT catalog the row came from (satcat, satcat100k, tmpcat)",
                    "individual": "1 when the owner name reads as a person's name (shared screen plus the two-word "
                                  "supplement), else 0; the row is kept either way",
                    "individual_basis": "reason for individual = 1, else null",
                    "manufacturer_individual": "1 when the manufacturer name reads as a person's name, else 0; the "
                                               "manufacturer code and name are kept as published either way",
                },
            },
            "operators": {
                "rows_source": len(grp), "rows_kept": len(operators), "gz_bytes": gz_op,
                "individual_rows": sum(r["individual"] for r in operators),
                "level": "one row per owner organisation code among kept objects",
                "fields": {
                    "name": "owner organisation name", "owner_code": "GCAT owner code",
                    "objects_5y": "payloads launched in the 5-year window",
                    "active_objects": "kept payloads in GCAT's active list (any launch year)",
                    "objects_kept": "all kept payloads (window or active)",
                    "latest_launch_date": "newest launch date (or month) in the window",
                    "first_launch_date_5y": "oldest launch date (or month) in the window",
                    "mass_kg_5y": "sum of launch mass of window payloads, kg (unknown masses count 0)",
                    "top_manufacturers": "up to 3 most frequent manufacturer names in the window",
                    "top_buses": "up to 3 most frequent buses in the window",
                    "top_orbits": "up to 3 most frequent orbit classes in the window",
                    "country": "US",
                    "individual": "1 when the owner name reads as a person's name, else 0",
                    "individual_basis": "reason for individual = 1, else null",
                },
            },
        },
        "keys": ["name", "owner_code", "manufacturer_code", "manufacturer_name", "jcat", "satcat"],
        "counts": {"us_payload_rows": stats["us_payloads"],
                   "kept_launched_in_window": sum(o["launched_in_window"] for o in objects),
                   "kept_active_only": sum(1 for o in objects if o["active"] and not o["launched_in_window"]),
                   "by_catalog": dict(collections.Counter(o["catalog"] for o in objects))},
        "person_rule": ("GCAT codes organisations, not people. Owner and manufacturer names are screened with the "
                        "shared sam_fpds_entities.person_name_basis plus the narrow two-word supplement used by "
                        "exim_authorizations. Rows are kept and flagged, never dropped or blanked, for being a person "
                        "(owner decision 2026-12-09): individual = 1 when the owner name reads as a person's (reason in "
                        "individual_basis), manufacturer_individual = 1 when the manufacturer name does; names and "
                        "codes stay as published. %d objects flagged individual, %d manufacturer_individual. Filter "
                        "individual = 0 for organisations only." % (stats["individual_rows"],
                                                                    stats["manufacturer_individual"])),
        "person_rows_dropped": 0,
        "individual_rows": {"objects": stats["individual_rows"],
                            "operators": sum(r["individual"] for r in operators)},
        "manufacturer_individual_rows": stats["manufacturer_individual"],
        "person_reasons": dict(reasons),
        "gaps": [
            "Includes sole proprietors and individual registrants as published: payloads whose owner name reads as a "
            "person's name are kept and flagged individual = 1 (%d objects, %d operators), and manufacturer names that "
            "read as one are kept and flagged manufacturer_individual = 1 (%d). The flag is a name-shape test, so it "
            "can miss individuals and flag an organisation named after a person; filter individual = 0 for "
            "organisations." % (stats["individual_rows"], sum(r["individual"] for r in operators),
                                stats["manufacturer_individual"]),
            "No planned (not yet launched) objects: GCAT's public catalogs hold launched objects only.",
            "The 5-year count is dominated by SpaceX Starlink and Amazon Kuiper, which build their own satellites; "
            "for buyer lists exclude vertically integrated makers.",
            "Classified payloads carry thin descriptions and 'unknown US manufacturer' codes.",
            "Owner and manufacturer codes resolve through orgs.tsv; joint codes ('A/B') list both names, unknown codes "
            "are kept as the code.",
            "Only US-owned (State US) payloads; US makers building for foreign owners are not counted here.",
        ],
        "script": "data/public/fetch/%s.py" % DATASET,
    }
    with open(PROV_PATH, "w", encoding="utf-8") as f:
        json.dump(prov, f, ensure_ascii=False, indent=1)
        f.write("\n")
    if not a.keep_raw:
        shutil.rmtree(a.raw_dir, ignore_errors=True)
    print(json.dumps({"objects": len(objects), "operators": len(operators), "gz": [gz_obj, gz_op],
                      "individual_rows": stats["individual_rows"], "source_as_of": newest,
                      "web_bytes": os.path.getsize(WEB_PATH)}))


if __name__ == "__main__":
    main()
