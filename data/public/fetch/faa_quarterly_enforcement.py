#!/usr/bin/env python3
"""faa_quarterly_enforcement: FAA quarterly case report, organisations only. DILIGENCE TABLE; no web file.

Source (FAA Office of the Chief Counsel; no key, no login, User-Agent "ATL-public-data/1.0")
    https://www.faa.gov/about/office_org/headquarters_offices/agc/practice_areas/enforcement/reports
    The page links one xlsx per quarter for the newest quarters (Q3 2025 to Q2 2026 on 2026-12-09) and PDFs for
    2006 to Q1 2021. Only the xlsx files are read; every xlsx link on the page is taken, so a new quarter is picked up on the
    next run. Columns (header row found by 'CASE NUMBER'; Q4 2025 adds INITIAL ACTION and drops SANCTION):
    CASE NUMBER, NAME, ENTITY TYPE, DATE KNOWN (Excel day serial), ACTION, SANCTION AMOUNT, SANCTION.

Filters
    * Organisations only. Rows whose entity type names an individual (airman, pilot, mechanic, individual, person)
      are dropped entirely, and the layer's shared person screen (sam_fpds_entities.person_name_basis) is run on every
      NAME; a name that reads as a person's drops the row.
    * Nothing goes to data/public/web/: this table is for diligence look-ups only and is staged as cases_diligence.

Outputs
    <stage-dir>/cases_diligence.jsonl.gz
    data/public/provenance/faa_quarterly_enforcement.json

Usage
    python3 data/public/fetch/faa_quarterly_enforcement.py [--stage-dir DIR] [--raw-dir DIR] [--retrieved YYYY-MM-DD]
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
import urllib.parse
import urllib.request

DATASET = "faa_quarterly_enforcement"
TABLE = "cases_diligence"
UA = "ATL-public-data/1.0"
HOME = os.path.expanduser("~")
FETCH_DIR = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.abspath(os.path.join(FETCH_DIR, "..", "..", ".."))
CACHE = os.path.join(HOME, "ATL", "public-data-cache")
DEFAULT_RAW = os.path.join(CACHE, "raw", DATASET)
DEFAULT_STAGE = os.path.join(CACHE, "stage", DATASET)
FAA_AIRCRAFT = os.path.join(CACHE, "stage", "faa_registry", "aircraft.jsonl.gz")
PROV_PATH = os.path.join(REPO, "data", "public", "provenance", DATASET + ".json")
LANDING = "https://www.faa.gov/about/office_org/headquarters_offices/agc/practice_areas/enforcement/reports"

sys.path.insert(0, FETCH_DIR)
import resolve  # noqa: E402  (imports build_db; standard library only)
import sam_fpds_entities as sfe  # noqa: E402
from faa_part135_operators import read_xlsx  # noqa: E402

PERSON_ENTITY_RX = re.compile(r"\b(INDIVIDUAL|AIRMAN|AIRMEN|PILOT|MECHANIC|PERSON|PASSENGER|CREWMEMBER|DISPATCHER)\b",
                              re.I)
QUARTER_RX = re.compile(r"Q([1-4])_(\d{4})", re.I)
ENTITY_TYPES = {"A/C or COMM OPER": "air carrier or commercial operator", "APPROVD REPAIR STA": "repair station",
                "ODA": "organization designation authorization holder", "CERTIFICATE SCHOOL": "certificated school",
                "CERT SCHOOL": "certificated school"}
_last = [0.0]


def log(msg):
    print("[%s] %s" % (DATASET, msg), file=sys.stderr, flush=True)


def http_get(url, tries=4):
    for i in range(tries):
        wait = 1.0 - (time.time() - _last[0])
        if wait > 0:
            time.sleep(wait)
        _last[0] = time.time()
        try:
            req = urllib.request.Request(url, headers={"User-Agent": UA})
            with urllib.request.urlopen(req, timeout=120) as r:
                return r.read()
        except urllib.error.HTTPError as e:
            if e.code not in (403, 429) and e.code < 500:
                raise RuntimeError("HTTP %s for %s" % (e.code, url))
            log("HTTP %s (%d/%d) %s" % (e.code, i + 1, tries, url))
        except Exception as e:  # noqa: BLE001
            log("fetch failed (%d/%d) %s: %s" % (i + 1, tries, url, e))
        time.sleep(5 * (i + 1))
    raise RuntimeError("giving up on " + url)


def excel_date(v):
    v = (v or "").strip()
    if re.match(r"^\d{4,5}(\.\d+)?$", v):
        return (dt.date(1899, 12, 30) + dt.timedelta(days=int(float(v)))).isoformat()
    m = re.match(r"^(\d{1,2})/(\d{1,2})/(\d{4})$", v)
    if m:
        return dt.date(int(m.group(3)), int(m.group(1)), int(m.group(2))).isoformat()
    return None


def quarter_bounds(q, y):
    start = dt.date(y, 3 * (q - 1) + 1, 1)
    end = (dt.date(y + (q == 4), (3 * q) % 12 + 1, 1) - dt.timedelta(days=1))
    return start.isoformat(), end.isoformat()


def clean(v):
    v = re.sub(r"\s+", " ", v or "").strip()
    return v or None


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--stage-dir", default=DEFAULT_STAGE)
    ap.add_argument("--raw-dir", default=DEFAULT_RAW)
    ap.add_argument("--retrieved", default=dt.date.today().isoformat(), help="retrieval date (ISO); default today")
    a = ap.parse_args()
    os.makedirs(a.stage_dir, exist_ok=True)
    os.makedirs(a.raw_dir, exist_ok=True)

    page = http_get(LANDING).decode("utf-8", "replace")
    upd = re.search(r'Last updated:.*?datetime="(\d{4}-\d{2}-\d{2})', page, re.S)
    page_updated = upd.group(1) if upd else None
    links = sorted(set(re.findall(r'href="([^"]+\.xlsx)"', page, re.I)))
    if not links:
        raise SystemExit("no xlsx links on %s; page layout changed, nothing written" % LANDING)
    log("page last updated %s; %d xlsx links" % (page_updated, len(links)))

    given, surnames = sfe.load_given_names(FAA_AIRCRAFT)
    stats = collections.Counter()
    person_reasons = collections.Counter()
    rows, sources = [], []
    for href in links:
        url = urllib.parse.urljoin(LANDING, href)
        fname = url.rsplit("/", 1)[-1]
        qm = QUARTER_RX.search(fname)
        if not qm:
            log("skip %s: no quarter in file name" % fname)
            continue
        q, y = int(qm.group(1)), int(qm.group(2))
        q_start, q_end = quarter_bounds(q, y)
        body = http_get(url)
        path = os.path.join(a.raw_dir, fname)
        with open(path, "wb") as f:
            f.write(body)
        table = list(read_xlsx(path))
        hi = next((i for i, r in enumerate(table) if r and "CASE NUMBER" in [clean(c) for c in r]), None)
        if hi is None:
            raise SystemExit("%s: no CASE NUMBER header row; nothing written" % fname)
        header = [clean(c) for c in table[hi]]
        n = kept = 0
        for r in table[hi + 1:]:
            if not r or not any(clean(c) for c in r):
                continue
            d = dict(zip(header, [clean(c) for c in r]))
            if not d.get("CASE NUMBER"):
                continue
            n += 1
            ent = d.get("ENTITY TYPE") or ""
            name = d.get("NAME")
            if PERSON_ENTITY_RX.search(ent):
                stats["person_entity_type"] += 1
                continue
            basis = sfe.person_name_basis(name, given, surnames) if name else "no_name"
            if basis:
                stats["person_name"] += 1
                person_reasons[basis] += 1
                continue
            amt = d.get("SANCTION AMOUNT")
            try:
                amt = int(float(amt.replace(",", "").replace("$", ""))) if amt else None
            except ValueError:
                amt = None
            sanction = d.get("SANCTION") or ("DOLLARS" if amt else ("REVOCATION" if "REVOC" in (d.get("ACTION") or "")
                                                                   else None))
            rows.append({
                "case_number": d["CASE NUMBER"],
                "name": name,
                "name_key": resolve.nm(name),
                "entity_type": ent or None,
                "entity_type_label": ENTITY_TYPES.get(ent),
                "known_date": excel_date(d.get("DATE KNOWN")),
                "action": d.get("ACTION"),
                "sanction_amount_usd": amt,
                "sanction": sanction,
                "initial_action_note": d.get("INITIAL ACTION"),
                "report_quarter": "%d-Q%d" % (y, q),
                "quarter_start_date": q_start,
                "quarter_end_date": q_end,
                "source_file": fname,
            })
            kept += 1
        sources.append({"url": url, "file": fname, "retrieved": a.retrieved, "bytes": len(body),
                        "sha256": hashlib.sha256(body).hexdigest(), "rows": n, "rows_kept": kept,
                        "columns": header, "source_as_of": q_end})
        stats["rows_source"] += n
        log("%s: %d rows, %d kept" % (fname, n, kept))
        os.remove(path)
    shutil.rmtree(a.raw_dir, ignore_errors=True)

    rows.sort(key=lambda r: (r["quarter_end_date"], r["known_date"] or "", r["case_number"]), reverse=True)
    stage_path = os.path.join(a.stage_dir, TABLE + ".jsonl.gz")
    with gzip.open(stage_path, "wt", encoding="utf-8") as g:
        for r in rows:
            g.write(json.dumps(r, ensure_ascii=False, separators=(",", ":")) + "\n")
    gz = os.path.getsize(stage_path)
    as_of = max(s["source_as_of"] for s in sources)
    max_known = max((r["known_date"] for r in rows if r["known_date"]), default=None)
    by_ent = collections.Counter(r["entity_type_label"] or r["entity_type"] for r in rows)
    by_sanction = collections.Counter(r["sanction"] for r in rows)
    log("kept %d of %d rows; stage %d bytes; as of %s" % (len(rows), stats["rows_source"], gz, as_of))

    prov = {
        "dataset": DATASET,
        "title": "FAA quarterly case report (organisations), diligence table",
        "publisher": "Federal Aviation Administration, Office of the Chief Counsel",
        "source_url": LANDING,
        "sources": sources,
        "page_last_updated": page_updated,
        "source_as_of": as_of,
        "source_as_of_note": ("End of the newest quarter published (%s). DATE KNOWN is when the FAA learned of the "
                              "matter, not when the case closed; the newest DATE KNOWN in the rows is %s."
                              % (as_of, max_known)),
        "licence": "U.S. Government work, not subject to copyright (17 U.S.C. 105). Public download, no key or login.",
        "refresh": ("Quarterly. The FAA adds one xlsx per quarter, usually a few weeks after it ends (the page was last "
                    "updated %s). Re-running reads every xlsx linked from the page, rebuilds the table and deletes the "
                    "downloads." % page_updated),
        "filters": ("All xlsx quarters linked on the page (%s). Organisation rows only: rows with an individual entity "
                    "type (%d) or a name that reads as a person (%d) dropped. Older quarters are PDFs and are not read."
                    % (", ".join(s["file"] for s in sources), stats["person_entity_type"], stats["person_name"])),
        "use": "Diligence look-up only. Not used in any web file, title, note or score.",
        "tables": {
            TABLE: {
                "rows_source": stats["rows_source"], "rows_kept": len(rows), "gz_bytes": gz,
                "level": "one row per closed case listed in a quarterly report",
                "fields": {
                    "case_number": "FAA case number as published (year, region office, sequence)",
                    "name": "organisation named in the case", "name_key": "resolve.nm(name)",
                    "entity_type": "ENTITY TYPE as published",
                    "entity_type_label": "plain reading of entity_type",
                    "known_date": "DATE KNOWN converted from the Excel day serial to ISO",
                    "action": "ACTION as published (e.g. ORD ASSESS CIVIL PENALTY, CERTIFICATE REVOCATION)",
                    "sanction_amount_usd": "SANCTION AMOUNT in US dollars, null when not a money sanction",
                    "sanction": "SANCTION as published (DOLLARS, REVOCATION); derived from ACTION for Q4 2025, "
                                "whose file has no SANCTION column",
                    "initial_action_note": "INITIAL ACTION text (Q4 2025 file only)",
                    "report_quarter": "quarter of the report the row appears in",
                    "quarter_start_date": "first day of that quarter", "quarter_end_date": "last day of that quarter",
                    "source_file": "xlsx file name",
                },
            },
        },
        "keys": ["name", "name_key"],
        "summary": {"rows": len(rows), "by_entity_type": dict(by_ent), "by_sanction": dict(by_sanction),
                    "quarters": [s["file"] for s in sources]},
        "person_rule": ("Rows with an individual entity type are dropped entirely (%d), and "
                        "sam_fpds_entities.person_name_basis is run on every NAME (%d dropped). No individual is "
                        "staged." % (stats["person_entity_type"], stats["person_name"])),
        "person_rows_dropped": stats["person_entity_type"] + stats["person_name"],
        "gaps": [
            "Only four quarters are published as xlsx (Q3 2025 to Q2 2026). Quarters from 2006 to Q1 2021 are PDFs "
            "and are not read; Q2 2021 to Q2 2025 are not on the page.",
            "The files carry no violation category or regulation cited; only the action and sanction.",
            "The report lists closed cases above the FAA's reporting threshold; a missing name is weak evidence of a "
            "clean record.",
            "The Q3 2025 file's title row reads 07/01/2025 - 9/30/2024 (a typo in the source); the quarter is taken "
            "from the file name.",
        ],
        "script": "data/public/fetch/%s.py" % DATASET,
    }
    with open(PROV_PATH, "w", encoding="utf-8") as f:
        json.dump(prov, f, ensure_ascii=False, indent=1)
        f.write("\n")
    print(json.dumps({"rows": len(rows), "rows_source": stats["rows_source"], "gz_bytes": gz, "as_of": as_of,
                      "max_known": max_known, "person": [stats["person_entity_type"], stats["person_name"]],
                      "by_entity": dict(by_ent)}))


if __name__ == "__main__":
    main()
