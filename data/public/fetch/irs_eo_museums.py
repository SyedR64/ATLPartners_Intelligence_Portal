#!/usr/bin/env python3
"""irs_eo_museums: museums, visual-arts and performing-arts nonprofits with revenue above $10 million, from the IRS
Exempt Organizations Business Master File (EO BMF).

Source (IRS Statistics of Income, no key, no login, User-Agent "ATL-public-data/1.0")
    The EO BMF extract in four regional CSVs, streamed and filtered while reading (nothing is written to disk raw):
        https://www.irs.gov/pub/irs-soi/eo1.csv  (Northeast)          https://www.irs.gov/pub/irs-soi/eo2.csv
        https://www.irs.gov/pub/irs-soi/eo3.csv                        https://www.irs.gov/pub/irs-soi/eo4.csv
    Landing page: https://www.irs.gov/charities-non-profits/exempt-organizations-business-master-file-extract-eo-bmf
    Columns used: EIN, NAME, CITY, STATE, ZIP, SUBSECTION, RULING, TAX_PERIOD, ASSET_AMT, INCOME_AMT, REVENUE_AMT,
    NTEE_CD, SORT_NAME. ICO (in-care-of name) and STREET are never read into the stage.

Filters
    * NTEE code A40 (visual arts organisations), any A5x (museums: A50 museums, A51 art, A52 children's, A54 history,
      A56 natural history, A57 science and technology) or any A6x (performing arts: A60, A61 centres, A62 dance,
      A63 ballet, A65 theatre, A68 music, A69 orchestras, A6A opera, A6B choral, A6C bands, A6E schools).
    * REVENUE_AMT above 10,000,000 (US dollars, from the organisation's latest filed return).
    * Organisations whose name reads as a person's name are not staged (shared screen); a SORT_NAME (secondary name)
      that reads as one is blanked.

Outputs
    stage  <cache>/stage/irs_eo_museums/orgs.jsonl.gz
    web    data/public/web/irs_eo_museums.json   every kept organisation, largest revenue first (no EIN in the web file)
    prov   data/public/provenance/irs_eo_museums.json

Usage
    python3 data/public/fetch/irs_eo_museums.py [--stage-dir DIR] [--retrieved YYYY-MM-DD] [--min-revenue 10000000]
"""
import argparse
import calendar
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
import urllib.request

DATASET = "irs_eo_museums"
TITLE = "IRS Exempt Organizations Business Master File: museums, visual-arts and performing-arts nonprofits over $10M"
UA = "ATL-public-data/1.0"
HOME = os.path.expanduser("~")
FETCH_DIR = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.abspath(os.path.join(FETCH_DIR, "..", "..", ".."))
CACHE = os.path.join(HOME, "ATL", "public-data-cache")
DEFAULT_STAGE = os.path.join(CACHE, "stage", DATASET)
FAA_AIRCRAFT = os.path.join(CACHE, "stage", "faa_registry", "aircraft.jsonl.gz")
WEB_PATH = os.path.join(REPO, "data", "public", "web", DATASET + ".json")
PROV_PATH = os.path.join(REPO, "data", "public", "provenance", DATASET + ".json")

BASE = "https://www.irs.gov/pub/irs-soi/"
FILES = ["eo1.csv", "eo2.csv", "eo3.csv", "eo4.csv"]
LANDING = "https://www.irs.gov/charities-non-profits/exempt-organizations-business-master-file-extract-eo-bmf"
NTEE_DESC = {
    "A40": "Visual arts organisations",
    "A50": "Museums & museum activities", "A51": "Art museums", "A52": "Children's museums",
    "A54": "History museums", "A56": "Natural history & natural science museums",
    "A57": "Science & technology museums",
    "A60": "Performing arts", "A61": "Performing arts centres", "A62": "Dance", "A63": "Ballet",
    "A65": "Theatre", "A68": "Music", "A69": "Symphony orchestras", "A6A": "Opera",
    "A6B": "Singing & choral groups", "A6C": "Bands & ensembles", "A6E": "Performing arts schools",
}

sys.path.insert(0, FETCH_DIR)
import sam_fpds_entities as sfe  # noqa: E402  (shared person screen; standard library only)


def log(msg):
    print("[%s %s] %s" % (DATASET, time.strftime("%H:%M:%S"), msg), file=sys.stderr, flush=True)


class Hashing(io.RawIOBase):
    """Wraps a response: counts bytes and updates sha256 as the CSV is read."""

    def __init__(self, resp):
        self.resp, self.h, self.n = resp, hashlib.sha256(), 0

    def readable(self):
        return True

    def readinto(self, b):
        chunk = self.resp.read(len(b))
        self.h.update(chunk)
        self.n += len(chunk)
        b[:len(chunk)] = chunk
        return len(chunk)


def segment(code):
    if code.startswith("A40"):
        return "visual_arts"
    if code.startswith("A5"):
        return "museum"
    if code.startswith("A6"):
        return "performing_arts"
    return None


def person_basis(name, given, surnames):
    """Shared screen sam_fpds_entities.person_name_basis, then the narrow two-word supplement used by
    exim_authorizations. Arts words (MUSEUM, THEATRE, SYMPHONY ...) mark an organisation."""
    up = (name or "").upper()
    if re.search(r"\b(MUSEUM|MUSEUMS|THEATRE|THEATER|SYMPHONY|ORCHESTRA|OPERA|BALLET|DANCE|ARTS?|GALLERY|"
                 r"CHORUS|CHORALE|PHILHARMONIC|PLAYHOUSE|FESTIVAL|FRIENDS|HISTORICAL|PRESERVATION|ZOO|"
                 r"AQUARIUM|EXPLORATORIUM|PLANETARIUM)\b", up):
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


def amt(v):
    v = (v or "").strip()
    try:
        return int(v)
    except ValueError:
        return None


def ym(v):
    v = (v or "").strip()
    if re.match(r"^\d{6}$", v) and 1 <= int(v[4:]) <= 12:
        return "%s-%s" % (v[:4], v[4:])
    return None


def clean(v):
    v = re.sub(r"\s+", " ", (v or "")).strip()
    return v or None


def stream_file(fn, keep_row, tries=3):
    """Stream one regional CSV, returning (kept rows, stats dict). Restarts the file on a network error."""
    url = BASE + fn
    for attempt in range(tries):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": UA})
            with urllib.request.urlopen(req, timeout=600) as resp:
                last_mod = resp.headers.get("Last-Modified")
                hz = Hashing(resp)
                text = io.TextIOWrapper(io.BufferedReader(hz, 1 << 20), encoding="utf-8", errors="replace",
                                        newline="")
                rd = csv.DictReader(text)
                kept, n = [], 0
                for rec in rd:
                    n += 1
                    r = keep_row(rec, fn)
                    if r is not None:
                        kept.append(r)
                return kept, {"url": url, "file": fn, "bytes": hz.n, "sha256": hz.h.hexdigest(), "rows": n,
                              "last_modified": last_mod, "header": rd.fieldnames}
        except (urllib.error.URLError, OSError, ConnectionError) as e:
            log("%s failed (%d/%d): %s" % (fn, attempt + 1, tries, e))
            time.sleep(20 * (attempt + 1))
    raise SystemExit("could not read %s" % url)


def http_date(v):
    try:
        return dt.datetime.strptime(v, "%a, %d %b %Y %H:%M:%S %Z").date().isoformat()
    except (TypeError, ValueError):
        return None


def write_jsonl(path, rows):
    with gzip.open(path, "wt", encoding="utf-8") as g:
        for r in rows:
            g.write(json.dumps(r, ensure_ascii=False, separators=(",", ":")) + "\n")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--stage-dir", default=DEFAULT_STAGE)
    ap.add_argument("--retrieved", default=dt.date.today().isoformat())
    ap.add_argument("--min-revenue", type=int, default=10000000)
    a = ap.parse_args()
    os.makedirs(a.stage_dir, exist_ok=True)

    given, surnames = sfe.load_given_names(FAA_AIRCRAFT)
    stats = collections.Counter()
    reasons = collections.Counter()

    def keep_row(rec, fn):
        code = (rec.get("NTEE_CD") or "").strip().upper()
        seg = segment(code)
        if not seg:
            return None
        stats["ntee_match"] += 1
        stats["ntee_match_" + seg] += 1
        rev = amt(rec.get("REVENUE_AMT"))
        if rev is None or rev <= a.min_revenue:
            return None
        stats["over_threshold"] += 1
        name = clean(rec.get("NAME"))
        if not name:
            stats["blank_name"] += 1
            return None
        b = person_basis(name, given, surnames)
        if b:
            stats["person_name"] += 1
            reasons[b] += 1
            return None
        alt = clean(rec.get("SORT_NAME"))
        if alt and person_basis(alt, given, surnames):
            stats["alt_name_blanked"] += 1
            alt = None
        z = re.sub(r"\D", "", rec.get("ZIP") or "")
        ruling = (rec.get("RULING") or "").strip()
        return {
            "ein": re.sub(r"\D", "", rec.get("EIN") or "") or None,
            "name": name,
            "alt_name": alt,
            "city": clean(rec.get("CITY")),
            "state": (clean(rec.get("STATE")) or "").upper() or None,
            "zip5": z[:5] if len(z) >= 5 else None,
            "ntee_cd": code,
            "ntee_desc": NTEE_DESC.get(code[:3]),
            "segment": seg,
            "revenue_usd": rev,
            "income_usd": amt(rec.get("INCOME_AMT")),
            "asset_usd": amt(rec.get("ASSET_AMT")),
            "tax_period": ym(rec.get("TAX_PERIOD")),
            "subsection": clean(rec.get("SUBSECTION")),
            "ruling_year": int(ruling[:4]) if ruling[:4].isdigit() and ruling[:4] != "0000" else None,
            "source_file": fn,
        }

    rows, sources = [], []
    for fn in FILES:
        kept, src = stream_file(fn, keep_row)
        need = {"EIN", "NAME", "CITY", "STATE", "ZIP", "TAX_PERIOD", "REVENUE_AMT", "NTEE_CD"}
        if not need.issubset(set(src.pop("header") or [])):
            raise SystemExit("%s: expected columns missing" % fn)
        log("%s: %d rows read, %d kept, %d bytes" % (fn, src["rows"], len(kept), src["bytes"]))
        rows.extend(kept)
        src["retrieved"] = a.retrieved
        src["last_modified"] = http_date(src["last_modified"])
        sources.append(src)
        stats["rows_source"] += src["rows"]

    rows.sort(key=lambda r: (-r["revenue_usd"], r["name"]))
    newest = max((r["tax_period"] for r in rows if r["tax_period"]), default=None)
    as_of = None
    if newest:
        y, m = int(newest[:4]), int(newest[5:])
        as_of = dt.date(y, m, calendar.monthrange(y, m)[1]).isoformat()
    for src in sources:
        src["source_as_of"] = as_of
    seg_counts = collections.Counter(r["segment"] for r in rows)
    log("kept %d %s; newest tax period %s" % (len(rows), dict(seg_counts), newest))

    stage_path = os.path.join(a.stage_dir, "orgs.jsonl.gz")
    write_jsonl(stage_path, rows)
    gz_bytes = os.path.getsize(stage_path)
    file_dates = sorted({s["last_modified"] for s in sources if s["last_modified"]})

    cols = ["name", "city", "state", "zip5", "ntee_cd", "ntee_desc", "revenue_usd", "asset_usd", "tax_period"]
    web = {
        "dataset": DATASET,
        "title": "Museums and arts nonprofits with revenue over $10 million (IRS EO BMF snapshot)",
        "source_url": LANDING,
        "retrieved": a.retrieved,
        "source_as_of": as_of,
        "note": ("Tax-exempt museums (NTEE A5x), visual-arts organisations (A40) and performing-arts organisations "
                 "(A6x) whose revenue on their latest return filed with the IRS is above $%s, from the IRS Exempt "
                 "Organizations Business Master File (files dated %s). Rule: largest revenue first, all %d such "
                 "organisations (%d museums, %d performing arts, %d visual arts). Amounts are from each "
                 "organisation's own latest return (tax_period, newest %s, so the as-of date is the end of that "
                 "month); many are a year or more old. Names that read as a person's name are left out."
                 % ("{:,}".format(a.min_revenue), ", ".join(file_dates), len(rows), seg_counts.get("museum", 0),
                    seg_counts.get("performing_arts", 0), seg_counts.get("visual_arts", 0), newest)),
        "cols": cols,
        "rows": [[r[c] for c in cols] for r in rows],
    }
    with open(WEB_PATH, "w", encoding="utf-8") as f:
        json.dump(web, f, ensure_ascii=False, separators=(",", ":"))

    prov = {
        "dataset": DATASET,
        "title": TITLE,
        "publisher": "Internal Revenue Service, Statistics of Income (Tax Exempt / Government Entities)",
        "source_url": LANDING,
        "sources": sources,
        "source_as_of": as_of,
        "source_as_of_note": ("End of the newest tax period among kept organisations (%s; the file gives only "
                              "year and month). The regional files are dated %s (HTTP Last-Modified)."
                              % (newest, ", ".join(file_dates))),
        "licence": "U.S. Government work, public domain (17 U.S.C. 105); IRS public extract, no key or login used.",
        "refresh": ("Monthly: the IRS replaces the four regional files about the second Monday of each month. "
                    "Re-running streams the four files (about 345 MB in total, 4 requests), keeps only the matching "
                    "rows in memory and writes no raw file."),
        "filters": ("NTEE code A40, A5x or A6x (%d organisations in the four files) and REVENUE_AMT above %d (%d). "
                    "Not staged: %d organisations whose name reads as a person's name, %d with a blank name. %d "
                    "secondary names (SORT_NAME) that read as a person's name were blanked. ICO (in-care-of) and "
                    "STREET are never read into the stage."
                    % (stats["ntee_match"], a.min_revenue, stats["over_threshold"], stats["person_name"],
                       stats["blank_name"], stats["alt_name_blanked"])),
        "tables": {
            "orgs": {
                "rows_source": stats["rows_source"], "rows_kept": len(rows), "gz_bytes": gz_bytes,
                "level": "one row per exempt organisation (EIN)",
                "fields": {
                    "ein": "Employer Identification Number of the exempt organisation (EIN), kept for joins to Form "
                           "990 data; never shown in the web file",
                    "name": "organisation name (NAME)",
                    "alt_name": "secondary / sort name (SORT_NAME), blanked when it reads as a person's name",
                    "city": "city (CITY)", "state": "2-letter state (STATE)", "zip5": "first 5 digits of ZIP",
                    "ntee_cd": "NTEE code as published (NTEE_CD)", "ntee_desc": "short NTEE description",
                    "segment": "museum (A5x), visual_arts (A40) or performing_arts (A6x)",
                    "revenue_usd": "total revenue on the latest return, US dollars (REVENUE_AMT)",
                    "income_usd": "income amount on the latest return, US dollars (INCOME_AMT)",
                    "asset_usd": "total assets on the latest return, US dollars (ASSET_AMT)",
                    "tax_period": "tax period of the latest return, YYYY-MM (TAX_PERIOD)",
                    "subsection": "IRC 501(c) subsection code (03 = 501(c)(3))",
                    "ruling_year": "year of the IRS ruling (RULING)",
                    "source_file": "regional file the row came from (eo1..eo4)",
                },
            },
        },
        "keys": ["ein", "name", "alt_name", "city", "state", "zip5"],
        "counts": {"ntee_matches": {k[len("ntee_match_"):]: v for k, v in stats.items() if k.startswith("ntee_match_")},
                   "over_threshold": stats["over_threshold"], "kept_by_segment": dict(seg_counts)},
        "contract_note": ("CONTRACT.md says an `ein` is never stored; this round's brief asks to keep source "
                          "identifiers including ein for joins. Here the EIN is that of a tax-exempt organisation, "
                          "which the IRS publishes; it is kept in the stage table only and never in the web file."),
        "person_rule": ("The organisation name is screened with the shared sam_fpds_entities.person_name_basis (given "
                        "names and surnames counted from the FAA registry's individual registrants) plus the narrow "
                        "two-word supplement used by exim_authorizations; names holding an arts word (museum, theatre, "
                        "symphony, opera, ballet, arts, gallery ...) are never treated as people. The in-care-of (ICO) "
                        "field, which names people, is never read."),
        "person_rows_dropped": stats["person_name"],
        "person_reasons": dict(reasons),
        "gaps": [
            "Amounts come from each organisation's latest return processed by the IRS; tax periods range over "
            "several years, so revenue is not a same-year comparison.",
            "Organisations filing under a group exemption or as part of a university or city (e.g. a university art "
            "museum, a city-run museum) are not listed separately or carry the parent's figures.",
            "NTEE codes are assigned by the IRS/NCCS and can be wrong or missing; museums coded outside A5x (e.g. "
            "zoos D50, historical societies A80) are not included.",
            "The file has no indicator of touring exhibitions, collections moves or logistics spend.",
        ],
        "script": "data/public/fetch/%s.py" % DATASET,
    }
    with open(PROV_PATH, "w", encoding="utf-8") as f:
        json.dump(prov, f, ensure_ascii=False, indent=1)
        f.write("\n")
    print(json.dumps({"rows_source": stats["rows_source"], "kept": len(rows), "segments": dict(seg_counts),
                      "person_dropped": stats["person_name"], "gz_bytes": gz_bytes, "source_as_of": as_of,
                      "web_bytes": os.path.getsize(WEB_PATH)}))


if __name__ == "__main__":
    main()
