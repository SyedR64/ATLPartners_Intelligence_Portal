#!/usr/bin/env python3
"""faa_registry_changes: aircraft registrants that took on aircraft in the last 12 months (FAA registry).

Source
    No download. Reads the FAA Aircraft Registry stage table that data/public/fetch/faa_registry.py already built
    from the FAA releasable database (https://registry.faa.gov/database/ReleasableAircraft.zip):
        <cache>/stage/faa_registry/aircraft.jsonl.gz      one row per registered aircraft (MASTER joined to ACFTREF)
    The registry's own as-of date is read from data/public/provenance/faa_registry.json (source_as_of).

Filters
    * Every registrant type except government (5) is kept, people included, as published; rows with no published
      name are left out. Each row carries individual (0/1): 1 when the registry's own person rule (aircraft.is_person,
      reason in person_basis) or the layer's shared person screen (sam_fpds_entities.person_name_basis, run on the
      other names) says the registrant is a person or sole proprietor. individual_basis keeps the reason. Nothing is
      dropped because it reads as a person; filter individual = 0 for organisations only.
    * An aircraft counts as "added" when its certificate issue date falls in the 12 months up to the registry as-of
      date, and as "acted on" when either the certificate issue date or the last action date does.
    * One row per registrant name key (resolve.nm) and state; city and ZIP are the most common among its aircraft.

Outputs
    <stage-dir>/adds.jsonl.gz            one row per registrant with any aircraft acted on in 12 months
    <stage-dir>/snapshot_index.jsonl.gz  every registrant now: name key, state, valid aircraft count and a
                                         hash of its sorted N-numbers, kept so a weekly run can diff against it
    data/public/web/faa_registry_changes.json   top 500 registrants by aircraft added
    data/public/provenance/faa_registry_changes.json

Usage
    python3 data/public/fetch/faa_registry_changes.py [--stage-dir DIR] [--retrieved YYYY-MM-DD] [--as-of YYYY-MM-DD]
        [--previous-index PATH]
    --previous-index points at an earlier snapshot_index.jsonl.gz; when given, each adds row also carries
    fleet_change_since_previous (aircraft now minus aircraft then) and the provenance records the previous date.
"""
import argparse
import collections
import datetime as dt
import gzip
import hashlib
import json
import os
import sys

DATASET = "faa_registry_changes"
HOME = os.path.expanduser("~")
FETCH_DIR = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.abspath(os.path.join(FETCH_DIR, "..", "..", ".."))
CACHE = os.path.join(HOME, "ATL", "public-data-cache")
DEFAULT_STAGE = os.path.join(CACHE, "stage", DATASET)
AIRCRAFT = os.path.join(CACHE, "stage", "faa_registry", "aircraft.jsonl.gz")
REG_PROV = os.path.join(REPO, "data", "public", "provenance", "faa_registry.json")
WEB_PATH = os.path.join(REPO, "data", "public", "web", DATASET + ".json")
PROV_PATH = os.path.join(REPO, "data", "public", "provenance", DATASET + ".json")
WEB_MAX = 500

sys.path.insert(0, FETCH_DIR)
import resolve  # noqa: E402  (imports build_db; standard library only)
import sam_fpds_entities as sfe  # noqa: E402

REG_TYPES = {"1": "Individual", "2": "Partnership", "3": "Corporation", "4": "Co-owned", "7": "LLC",
             "8": "Non-citizen corporation", "9": "Non-citizen co-owned"}
OUT_OF_SCOPE_TYPES = {"5"}        # government bodies: out of scope (not a person rule)
CLASSES = ("jet", "turboprop", "piston", "rotorcraft")


def log(msg):
    print("[%s] %s" % (DATASET, msg), file=sys.stderr, flush=True)


def write_jsonl(path, rows):
    with gzip.open(path, "wt", encoding="utf-8") as g:
        for r in rows:
            g.write(json.dumps(r, ensure_ascii=False, separators=(",", ":")) + "\n")


def top(counter, n):
    return "; ".join("%s (%d)" % (k, v) for k, v in sorted(counter.items(), key=lambda kv: (-kv[1], kv[0]))[:n])


def mode(counter):
    return sorted(counter.items(), key=lambda kv: (-kv[1], kv[0]))[0][0] if counter else None


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--stage-dir", default=DEFAULT_STAGE)
    ap.add_argument("--retrieved", default=dt.date.today().isoformat(), help="run date (ISO); default today")
    ap.add_argument("--as-of", default=None, help="registry as-of date; default faa_registry provenance source_as_of")
    ap.add_argument("--previous-index", default=None, help="earlier snapshot_index.jsonl.gz to diff against")
    a = ap.parse_args()
    os.makedirs(a.stage_dir, exist_ok=True)

    with open(REG_PROV, encoding="utf-8") as f:
        reg_prov = json.load(f)
    reg_src = (reg_prov.get("sources") or [{}])[0]
    as_of = a.as_of or reg_prov.get("source_as_of") or reg_src.get("source_as_of")
    reg_retrieved = reg_prov.get("retrieved") or reg_src.get("retrieved")
    if not as_of:
        raise SystemExit("no registry as-of date in faa_registry provenance; pass --as-of")
    cutoff = (dt.date.fromisoformat(as_of) - dt.timedelta(days=365)).isoformat()
    log("registry as of %s; window %s .. %s" % (as_of, cutoff, as_of))

    given, surnames = sfe.load_given_names(AIRCRAFT)
    stats = collections.Counter()
    person_reasons = collections.Counter()
    screened = {}
    groups = {}
    max_date = ""
    with gzip.open(AIRCRAFT, "rt", encoding="utf-8") as f:
        for line in f:
            r = json.loads(line)
            stats["aircraft"] += 1
            rt = r.get("registrant_type")
            name = (r.get("name") or "").strip()
            if rt in OUT_OF_SCOPE_TYPES or not name:
                stats["out_of_scope"] += 1
                continue
            if r.get("is_person"):
                basis = "registry:" + (r.get("person_basis") or "person")
            else:
                if name not in screened:
                    screened[name] = sfe.person_name_basis(name, given, surnames)
                basis = ("screen:" + screened[name]) if screened[name] else None
            if basis:
                stats["individual_aircraft"] += 1
                person_reasons[basis] += 1
            key = (resolve.nm(name), r.get("state"))
            g = groups.get(key)
            if g is None:
                g = groups[key] = {"names": collections.Counter(), "cities": collections.Counter(),
                                   "zips": collections.Counter(), "types": collections.Counter(), "valid": 0,
                                   "nnums": [], "added": 0, "acted": 0, "class_added": collections.Counter(),
                                   "models_added": collections.Counter(), "new_builds": 0, "fractional_added": 0,
                                   "latest_cert": "", "latest_action": "", "first_cert": "",
                                   "bases": collections.Counter()}
            g["names"][name] += 1
            if basis:
                g["bases"][basis] += 1
            if r.get("city"):
                g["cities"][r["city"]] += 1
            if r.get("zip5"):
                g["zips"][r["zip5"]] += 1
            g["types"][rt] += 1
            if r.get("status_code") == "V":
                g["valid"] += 1
                g["nnums"].append(r.get("n_number") or "")
            cert = r.get("cert_issue_date") or ""
            act = r.get("last_action_date") or ""
            in_cert = cutoff < cert <= as_of
            in_act = cutoff < act <= as_of
            if in_cert or in_act:
                g["acted"] += 1
                g["latest_action"] = max(g["latest_action"], act if in_act else "", cert if in_cert else "")
            if in_cert:
                g["added"] += 1
                g["latest_cert"] = max(g["latest_cert"], cert)
                g["first_cert"] = min(g["first_cert"] or cert, cert)
                g["class_added"][r.get("class") or "other"] += 1
                g["models_added"][("%s %s" % (r.get("mfr") or "", r.get("model") or "")).strip()] += 1
                if r.get("year_mfr") and r["year_mfr"] >= int(as_of[:4]) - 1:
                    g["new_builds"] += 1
                if r.get("fractional"):
                    g["fractional_added"] += 1
            for d in (cert, act):
                if d and d <= as_of and d > max_date:
                    max_date = d

    previous = {}
    prev_date = None
    if a.previous_index:
        with gzip.open(a.previous_index, "rt", encoding="utf-8") as f:
            for line in f:
                p = json.loads(line)
                previous[(p["name_key"], p["state"])] = p["n_aircraft"]
                prev_date = prev_date or p.get("as_of")
        log("previous index: %d registrants as of %s" % (len(previous), prev_date))

    adds, index = [], []
    for (key, state), g in groups.items():
        name = mode(g["names"])
        indiv = 1 if g["bases"] else 0
        indiv_basis = mode(g["bases"])
        index.append({"name_key": key, "state": state, "name": name, "n_aircraft": g["valid"],
                      "nnum_hash": hashlib.sha1(",".join(sorted(g["nnums"])).encode()).hexdigest()[:16],
                      "as_of": as_of, "individual": indiv, "individual_basis": indiv_basis})
        if not g["acted"]:
            continue
        row = {
            "name": name, "name_key": key, "city": mode(g["cities"]), "state": state, "zip5": mode(g["zips"]),
            "registrant_type": REG_TYPES.get(mode(g["types"])),
            "individual": indiv, "individual_basis": indiv_basis,
            "aircraft_added_12m": g["added"], "aircraft_acted_12m": g["acted"], "fleet_now": g["valid"],
            "jets_added_12m": g["class_added"]["jet"], "turboprops_added_12m": g["class_added"]["turboprop"],
            "pistons_added_12m": g["class_added"]["piston"], "rotorcraft_added_12m": g["class_added"]["rotorcraft"],
            "new_builds_added_12m": g["new_builds"], "fractional_added_12m": g["fractional_added"],
            "models_added": top(g["models_added"], 5) or None,
            "first_added_date": g["first_cert"] or None, "latest_added_date": g["latest_cert"] or None,
            "latest_action_date": g["latest_action"] or None,
            "name_variants": len(g["names"]),
        }
        if a.previous_index:
            row["fleet_change_since_previous"] = g["valid"] - previous.get((key, state), 0)
        adds.append(row)
    adds.sort(key=lambda r: (-r["aircraft_added_12m"], -r["aircraft_acted_12m"], r["name"]))
    index.sort(key=lambda r: (r["name_key"], r["state"] or ""))

    adds_path = os.path.join(a.stage_dir, "adds.jsonl.gz")
    idx_path = os.path.join(a.stage_dir, "snapshot_index.jsonl.gz")
    write_jsonl(adds_path, adds)
    write_jsonl(idx_path, index)
    gz_adds, gz_idx = os.path.getsize(adds_path), os.path.getsize(idx_path)
    with_adds = sum(1 for r in adds if r["aircraft_added_12m"])
    total_added = sum(r["aircraft_added_12m"] for r in adds)
    adds_individual = sum(r["individual"] for r in adds)
    index_individual = sum(r["individual"] for r in index)
    log("registrants %d (individual %d); acted on in 12m %d; with adds %d (%d aircraft); stage %d + %d bytes"
        % (len(index), index_individual, len(adds), with_adds, total_added, gz_adds, gz_idx))

    pick = [r for r in adds if r["aircraft_added_12m"]][:WEB_MAX]
    cols = ["name", "city", "state", "registrant_type", "individual", "aircraft_added_12m", "fleet_now", "jets_added_12m",
            "turboprops_added_12m", "pistons_added_12m", "rotorcraft_added_12m", "new_builds_added_12m",
            "models_added", "latest_added_date"]
    web = {
        "dataset": DATASET,
        "title": "FAA aircraft registry: registrants adding aircraft, last 12 months (snapshot)",
        "source_url": "https://registry.faa.gov/database/ReleasableAircraft.zip",
        "retrieved": reg_retrieved or a.retrieved,
        "source_as_of": as_of,
        "note": ("Registrants on the FAA aircraft registry (all registrant types except government), ranked by "
                 "aircraft whose registration certificate was issued to them between %s and %s (top %d of %d "
                 "registrants with at least one). A certificate is issued on a new registration, a change of owner "
                 "and also a renewal (every 7 years), so aircraft_added_12m can include renewals of aircraft already "
                 "held; fleet_now counts aircraft with a valid registration today. new_builds_added_12m counts "
                 "added aircraft built in %s or later. Registered drones (delivery, crop-spraying) count as aircraft and "
                 "multirotor types fall under rotorcraft; names ending TRUSTEE are trust companies holding aircraft "
                 "for owners who are not named. Includes sole proprietors and individual registrants as "
                 "published; individual is 1 for a person or sole proprietor (filter individual = 0 for "
                 "organisations only). Government bodies are not shown. Registry snapshot as of %s."
                 % (cutoff, as_of, len(pick), with_adds, int(as_of[:4]) - 1, as_of)),
        "cols": cols,
        "rows": [[r[c] for c in cols] for r in pick],
    }
    with open(WEB_PATH, "w", encoding="utf-8") as f:
        json.dump(web, f, ensure_ascii=False, separators=(",", ":"))
    log("web: %d rows, %d bytes" % (len(pick), os.path.getsize(WEB_PATH)))

    prov = {
        "dataset": DATASET,
        "title": "FAA aircraft registry: registrants adding aircraft in the last 12 months",
        "publisher": "Federal Aviation Administration, Civil Aviation Registry (AFS-750)",
        "source_url": "https://registry.faa.gov/database/ReleasableAircraft.zip",
        "sources": [{"url": "https://registry.faa.gov/database/ReleasableAircraft.zip",
                     "via": "<cache>/stage/faa_registry/aircraft.jsonl.gz (built by data/public/fetch/faa_registry.py; "
                            "no new download)",
                     "retrieved": reg_retrieved, "source_as_of": as_of}],
        "retrieved": a.retrieved,
        "source_as_of": max_date or as_of,
        "source_as_of_note": "Newest certificate issue or last action date in the registry stage table (%s); the "
                             "registry file itself is dated %s." % (max_date, as_of),
        "licence": "U.S. Government work, not subject to copyright (17 U.S.C. 105). Public download, no key or login.",
        "refresh": ("Weekly: re-run faa_registry.py (the FAA rebuilds the releasable database every business day), "
                    "keep the previous snapshot_index.jsonl.gz, then run this script with --previous-index pointing "
                    "at it. Each adds row then carries fleet_change_since_previous, and a registrant whose nnum_hash "
                    "changed while its count did not has swapped aircraft. No extra download."),
        "filters": ("All registrant types except government (type 5); people included and flagged individual. "
                    "%d of %d aircraft rows left out as government or with no published name. %d kept aircraft rows "
                    "read as a person or sole proprietor (flagged, not dropped). adds keeps registrants with at "
                    "least one aircraft whose certificate issue date or last action date falls in (%s, %s]."
                    % (stats["out_of_scope"], stats["aircraft"], stats["individual_aircraft"], cutoff, as_of)),
        "tables": {
            "adds": {
                "rows_kept": len(adds), "gz_bytes": gz_adds, "individual_rows": adds_individual,
                "level": "one row per registrant (name key + state) with aircraft acted on in 12 months",
                "fields": {
                    "name": "registrant name as most often written on its aircraft",
                    "name_key": "resolve.nm(name)", "city": "most common registrant city", "state": "registrant state",
                    "zip5": "most common registrant ZIP", "registrant_type": "most common FAA registrant type",
                    "individual": "1 when any of the registrant's aircraft reads as a person or sole proprietor "
                                  "(registry person rule or shared person screen), else 0",
                    "individual_basis": "most common reason: registry:<person_basis> or screen:<person_name_basis>; "
                                        "null when individual is 0",
                    "aircraft_added_12m": "aircraft whose certificate issue date is in the window",
                    "aircraft_acted_12m": "aircraft whose certificate issue or last action date is in the window",
                    "fleet_now": "aircraft with registration status V (valid) today",
                    "jets_added_12m": "added aircraft by class (registry class field)",
                    "turboprops_added_12m": "", "pistons_added_12m": "", "rotorcraft_added_12m": "",
                    "new_builds_added_12m": "added aircraft with year built >= as-of year minus 1",
                    "fractional_added_12m": "added aircraft flagged fractional ownership",
                    "models_added": "up to 5 make/model strings among added aircraft with counts",
                    "first_added_date": "earliest certificate issue date in the window",
                    "latest_added_date": "latest certificate issue date in the window",
                    "latest_action_date": "latest certificate issue or last action date in the window",
                    "name_variants": "distinct spellings folded into this name key",
                    "fleet_change_since_previous": "only with --previous-index: fleet_now minus the earlier count",
                },
            },
            "snapshot_index": {
                "rows_kept": len(index), "gz_bytes": gz_idx, "individual_rows": index_individual,
                "level": "one row per registrant now (name key + state), for the weekly diff",
                "fields": {"name_key": "resolve.nm(name)", "state": "registrant state", "name": "registrant name",
                           "n_aircraft": "aircraft with a valid registration",
                           "nnum_hash": "first 16 hex of SHA-1 over the sorted N-numbers (detects swaps)",
                           "as_of": "registry as-of date of this snapshot",
                           "individual": "as adds.individual", "individual_basis": "as adds.individual_basis"},
            },
        },
        "keys": ["name", "name_key", "state", "zip5"],
        "summary": {"registrants": len(index), "individual_registrants": index_individual, "acted_12m": len(adds), "with_adds_12m": with_adds,
                    "aircraft_added_12m": total_added, "web_rows": len(pick), "window": [cutoff, as_of],
                    "previous_index": prev_date},
        "person_rule": ("Rows are kept and flagged, not dropped: individual = 1 when the registry stage marks the "
                        "registrant as a person (aircraft.is_person: individuals, co-owners, partnerships named after "
                        "a partner, persons named as trustees) or, for the other names, when "
                        "sam_fpds_entities.person_name_basis reads the name as a person's. %d aircraft rows flagged "
                        "(%s); %d adds rows and %d snapshot_index rows carry individual = 1."
                        % (stats["individual_aircraft"], dict(person_reasons), adds_individual, index_individual)),
        "person_rows_dropped": 0,
        "web_individual_rows": sum(1 for r in pick if r["individual"]),
        "gaps": [
            "Includes sole proprietors and individual registrants as published (name, city, state, ZIP); they are "
            "flagged individual = 1, not removed. Filter individual = 0 for organisations only.",
            "The registry has no 'date added' field. A certificate is reissued on a change of owner and on renewal "
            "(registrations now run 7 years), so aircraft_added_12m mixes real acquisitions with renewals. A true "
            "add needs two snapshots: run weekly with --previous-index and use fleet_change_since_previous and "
            "nnum_hash.",
            "Deregistered aircraft (sold abroad, scrapped) leave the releasable file, so disposals are only visible by "
            "diffing snapshots.",
            "Registrants are grouped by normalised name and state; one company registering under several LLCs shows "
            "as several rows, and aircraft held by trustee banks for a beneficial owner show under the bank.",
            "Government bodies (registrant type 5) are left out by brief.",
        ],
        "script": "data/public/fetch/%s.py" % DATASET,
    }
    with open(PROV_PATH, "w", encoding="utf-8") as f:
        json.dump(prov, f, ensure_ascii=False, indent=1)
        f.write("\n")
    print(json.dumps({"adds": len(adds), "gz_adds": gz_adds, "index": len(index), "gz_index": gz_idx,
                      "with_adds": with_adds, "aircraft_added": total_added, "web_rows": len(pick),
                      "individual_aircraft": stats["individual_aircraft"], "adds_individual": adds_individual,
                      "index_individual": index_individual, "as_of": as_of, "max_date": max_date}))


if __name__ == "__main__":
    main()
