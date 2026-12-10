#!/usr/bin/env python3
"""fedreg_airworthiness_directives: FAA final-rule Airworthiness Directives (ADs) published in the Federal Register.

Source (Office of the Federal Register API v1, no key, no login, User-Agent "ATL-public-data/1.0", <= 1 request/s)
    https://www.federalregister.gov/api/v1/documents.json
        conditions[agencies][]=federal-aviation-administration, conditions[type][]=RULE,
        conditions[term]="airworthiness directives", conditions[publication_date][gte]=<today - 24 months>,
        order=newest, per_page=1000 (the API maximum), paged with next_page_url.
    Fields read: document_number, title, publication_date, effective_on, docket_ids, html_url, action, abstract,
    correction_of.

Filters
    * Kept: rules whose title starts "Airworthiness Directives;" (the term search also returns a few other FAA rules,
      e.g. technical amendments; those are counted and dropped).
    * The title is parsed into the type-certificate (TC) holder `name` and the `product`:
      "Airworthiness Directives; <Company> <Product>[; Correction]". Parenthetical TC-history notes
      ("Type Certificate Previously Held by ...", "Formerly Known as ...", "Part of ...") go to `tc_history`.
      The company ends at its last legal-form word (Inc., LLC, GmbH, S.A., Limited, AG, KG, ...); without one it ends
      before the first product word (Airplanes, Engines, Helicopters, Gliders, ...). Titles that name no company
      ("Various Airplanes", "Transport and Commuter Category Airplanes") keep name null.
    * Person flag: the shared sam_fpds_entities.person_name_basis is run on `name`. Every row is kept with its name as
      published; individual = 1 (reason in individual_basis) when the name reads as a person's (none expected: TC
      holders are companies).

Outputs
    <stage-dir>/ads.jsonl.gz                    one row per AD final rule (incl. corrections, flagged)
    data/public/web/fedreg_airworthiness_directives.json   every kept AD, newest first
    data/public/provenance/fedreg_airworthiness_directives.json
    <cache>/raw/fedreg_airworthiness_directives/page_NNN.json.gz   with --keep-raw: each API page as served (gzip)

Usage
    python3 data/public/fetch/fedreg_airworthiness_directives.py [--stage-dir DIR] [--retrieved YYYY-MM-DD]
        [--months 24] [--keep-raw]
"""
import argparse
import collections
import datetime as dt
import gzip
import json
import os
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request

DATASET = "fedreg_airworthiness_directives"
UA = "ATL-public-data/1.0"
HOME = os.path.expanduser("~")
FETCH_DIR = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.abspath(os.path.join(FETCH_DIR, "..", "..", ".."))
CACHE = os.path.join(HOME, "ATL", "public-data-cache")
DEFAULT_STAGE = os.path.join(CACHE, "stage", DATASET)
RAW_DIR = os.path.join(CACHE, "raw", DATASET)
FAA_AIRCRAFT = os.path.join(CACHE, "stage", "faa_registry", "aircraft.jsonl.gz")
WEB_PATH = os.path.join(REPO, "data", "public", "web", DATASET + ".json")
PROV_PATH = os.path.join(REPO, "data", "public", "provenance", DATASET + ".json")

API = "https://www.federalregister.gov/api/v1/documents.json"
LANDING = ("https://www.federalregister.gov/documents/search?conditions%5Bagencies%5D%5B%5D=federal-aviation-administration"
           "&conditions%5Btype%5D%5B%5D=RULE&conditions%5Bterm%5D=%22airworthiness+directives%22")
API_DOCS = "https://www.federalregister.gov/developers/documentation/api/v1"
FIELDS = ["document_number", "title", "publication_date", "effective_on", "docket_ids", "html_url", "action",
          "abstract", "correction_of"]
MIN_GAP_S = 1.0

sys.path.insert(0, FETCH_DIR)
import sam_fpds_entities as sfe  # noqa: E402  (standard library only)

LEGAL_RX = re.compile(
    r"(?:\bInc\.?|\bIncorporated\b|\bLLC\b|\bL\.L\.C\.|\bGmbH\b|\bS\.\s?A\.?(?=\s|,|$)|\bSAS\b|\bS\.A\.S\.|\bLimited\b|"
    r"\bLtd\.?|\bAG\b|\bKG\b|\bS\.?p\.?A\.?(?=\s|,|$)|\bCorp\.?(?=\s|,|$)|\bCorporation\b|\bCompany\b|\bULC\b|\bLP\b|"
    r"\bPartnership\b|\bo\.o\.(?=\s|,|$)|\bs\.r\.o\.|\ba\.s\.|\bAB\b|\bDivision\b|\bPLC\b|\bN\.V\.|\bB\.V\.)",
    re.I)
PRODUCT_START = re.compile(
    r"\b(Airplanes?|Helicopters?|Engines?|Turbofan|Turboprop|Turboshaft|Turbojet|Reciprocating|Gliders?|Balloons?|"
    r"Propellers?|Rotorcraft|Airships?|Appliances?|Seats?|Cabin|Pilot|Medical|Digital|Fuel|Portable|Emergency|Life|"
    r"Oxygen|Air Data|Autopilots?|Batteries|Restraint|Parachutes?|Model)\b")
HISTORY_RX = re.compile(r"Previously Held|Formerly|Part of|Type Certificate", re.I)
NO_COMPANY_RX = re.compile(r"^(Various|Transport and Commuter|Transport Category|Normal Category|Restricted Category)\b",
                           re.I)

_last = [0.0]


def log(msg):
    print("[%s] %s" % (DATASET, msg), file=sys.stderr, flush=True)


def http_json(url, tries=5, timeout=120, raw_path=None):
    """GET JSON with the plain client name, <= 1 request/s, backoff on 429/403/5xx and network errors. With raw_path
    the bytes as served are also written there (gzip)."""
    for i in range(tries):
        wait = MIN_GAP_S - (time.time() - _last[0])
        if wait > 0:
            time.sleep(wait)
        _last[0] = time.time()
        try:
            req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept": "application/json"})
            with urllib.request.urlopen(req, timeout=timeout) as r:
                body = r.read()
            if raw_path:
                with gzip.open(raw_path + ".part", "wb") as g:
                    g.write(body)
                os.replace(raw_path + ".part", raw_path)
            return json.loads(body.decode("utf-8"))
        except urllib.error.HTTPError as e:
            if e.code not in (403, 429) and e.code < 500:
                raise RuntimeError("HTTP %s for %s" % (e.code, url))
            log("HTTP %s (%d/%d)" % (e.code, i + 1, tries))
        except Exception as e:  # noqa: BLE001
            log("GET failed (%d/%d): %s" % (i + 1, tries, e))
        time.sleep(5 * (2 ** i))
    raise RuntimeError("giving up on " + url)


def api_url(since):
    q = [("conditions[agencies][]", "federal-aviation-administration"), ("conditions[type][]", "RULE"),
         ("conditions[term]", '"airworthiness directives"'), ("conditions[publication_date][gte]", since),
         ("order", "newest"), ("per_page", "1000")] + [("fields[]", f) for f in FIELDS]
    return API + "?" + urllib.parse.urlencode(q)


def fetch_all(since, raw_dir=None):
    url, out, count, pages = api_url(since), [], None, 0
    while url:
        d = http_json(url, raw_path=os.path.join(raw_dir, "page_%03d.json.gz" % (pages + 1)) if raw_dir else None)
        pages += 1
        if count is None:
            count = d.get("count")
        out.extend(d.get("results") or [])
        url = d.get("next_page_url")
        log("page %d: %d results so far of %s" % (pages, len(out), count))
    return out, count, pages


def split_parens(s):
    """Remove top-level parenthetical groups that carry TC history; return (rest, [history notes])."""
    out, notes, depth, buf, start = [], [], 0, [], 0
    i = 0
    while i < len(s):
        ch = s[i]
        if ch == "(":
            if depth == 0:
                start = i
            depth += 1
        elif ch == ")" and depth:
            depth -= 1
            if depth == 0:
                grp = s[start:i + 1]
                if HISTORY_RX.search(grp):
                    notes.append(grp[1:-1].strip())
                else:
                    out.append(grp)
                i += 1
                continue
        if depth == 0:
            out.append(ch)
        i += 1
    rest = "".join(out)
    return re.sub(r"\s+", " ", rest).strip(), notes


def parse_title(title):
    """'Airworthiness Directives; <Company> <Product>[; Correction]' -> (name, product, tc_history, correction)."""
    t = re.sub(r"\s+", " ", title or "").strip()
    body = t.split(";", 1)[1].strip() if ";" in t else t
    correction = False
    m = re.search(r";\s*Correction\s*$", body, re.I)
    if m:
        correction = True
        body = body[:m.start()].strip()
    rest, notes = split_parens(body)
    rest = rest.strip(" ,;")
    if NO_COMPANY_RX.match(rest):
        return None, rest, "; ".join(notes) or None, correction
    name = product = None
    last = None
    for m in LEGAL_RX.finditer(rest):
        last = m
    if last is not None:
        name = rest[:last.end()].strip(" ,")
        product = rest[last.end():].strip(" ,")
        pm = re.match(r"^(\([^)]*\))\s*(.*)$", product)
        if pm:  # e.g. 'Airbus Helicopters Deutschland GmbH (AHD) Helicopters'
            name, product = name + " " + pm.group(1), pm.group(2)
    else:
        pm = next((x for x in PRODUCT_START.finditer(rest) if x.start() > 0), None)
        if pm is None:
            name, product = rest, None
        elif " " not in rest[:pm.start()].strip(" ,"):
            # one word before the product word: the whole phrase is the maker's name ('Airbus Helicopters',
            # 'Lycoming Engines'), and the product word is the product
            name, product = rest, pm.group(1)
        else:
            name, product = rest[:pm.start()].strip(" ,"), rest[pm.start():].strip(" ,")
    return name or None, product or None, "; ".join(notes) or None, correction


def docket_parts(ids):
    docket = ad = amend = project = None
    for x in ids or []:
        x = (x or "").strip()
        m = re.match(r"^Docket No\.?\s*(.+)$", x, re.I)
        if m and not docket:
            docket = m.group(1).strip()
            continue
        m = re.match(r"^AD\s+(\d{4}-\d{2}-\d{2}\S*)", x)
        if m and not ad:
            ad = m.group(1)
            continue
        m = re.match(r"^Amendment\s+(39-\d+)", x)
        if m and not amend:
            amend = m.group(1)
            continue
        m = re.match(r"^Project Identifier\s+(.+)$", x, re.I)
        if m and not project:
            project = m.group(1).strip()
    return docket, ad, amend, project


def product_class(product, name=None):
    p = (product or name or "").lower()
    for k, rx in (("airplanes", r"airplane"), ("helicopters", r"helicopter|rotorcraft"), ("engines", r"engine"),
                  ("gliders", r"glider"), ("balloons", r"balloon"), ("propellers", r"propeller")):
        if re.search(rx, p):
            return k
    return "appliance" if product else None


def write_jsonl(path, rows):
    with gzip.open(path, "wt", encoding="utf-8") as g:
        for r in rows:
            g.write(json.dumps(r, ensure_ascii=False, separators=(",", ":")) + "\n")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--stage-dir", default=DEFAULT_STAGE)
    ap.add_argument("--retrieved", default=dt.date.today().isoformat(), help="retrieval date (ISO); default today")
    ap.add_argument("--months", type=int, default=24)
    ap.add_argument("--keep-raw", action="store_true",
                    help="keep each API page as served (gzip) under <cache>/raw/%s/" % DATASET)
    a = ap.parse_args()
    if a.keep_raw:
        os.makedirs(RAW_DIR, exist_ok=True)
    os.makedirs(a.stage_dir, exist_ok=True)
    today = dt.date.fromisoformat(a.retrieved)
    y, m = today.year, today.month - a.months
    while m <= 0:
        y, m = y - 1, m + 12
    since = dt.date(y, m, min(today.day, 28)).isoformat()

    given, surnames = sfe.load_given_names(FAA_AIRCRAFT)
    log("person screen: %d given names, %d surnames" % (len(given), len(surnames)))
    results, count, pages = fetch_all(since, RAW_DIR if a.keep_raw else None)
    log("API count %s, %d results in %d pages" % (count, len(results), pages))

    stats = collections.Counter()
    rows, seen = [], set()
    for x in results:
        stats["results"] += 1
        dn = x.get("document_number")
        if dn in seen:
            stats["duplicate"] += 1
            continue
        seen.add(dn)
        title = re.sub(r"\s+", " ", x.get("title") or "").strip()
        if not title.lower().startswith("airworthiness directives;"):
            stats["not_ad_title"] += 1
            continue
        name, product, hist, corr = parse_title(title)
        basis = sfe.person_name_basis(name, given, surnames) if name else None
        if basis:
            stats["individual_rows"] += 1
        docket, ad_no, amend, project = docket_parts(x.get("docket_ids"))
        abstract = re.sub(r"\s+", " ", x.get("abstract") or "").strip() or None
        rows.append({
            "document_number": dn,
            "publication_date": x.get("publication_date"),
            "effective_date": x.get("effective_on"),
            "title": title,
            "name": name,
            "product": product,
            "product_class": product_class(product, name),
            "tc_history": hist,
            "correction": corr or bool(x.get("correction_of")),
            "action": (x.get("action") or "").strip() or None,
            "ad_number": ad_no,
            "amendment": amend,
            "docket": docket,
            "project_identifier": project,
            "abstract": abstract,
            "html_url": x.get("html_url"),
            "individual": 1 if basis else 0,
            "individual_basis": basis,
        })
    rows.sort(key=lambda r: (r["publication_date"] or "", r["document_number"] or ""), reverse=True)
    as_of = max(r["publication_date"] for r in rows)
    first = min(r["publication_date"] for r in rows)
    named = sum(1 for r in rows if r["name"])
    log("kept %d ADs (%s to %s), %d with a named TC holder; dropped %d non-AD titles"
        % (len(rows), first, as_of, named, stats["not_ad_title"]))

    stage_path = os.path.join(a.stage_dir, "ads.jsonl.gz")
    write_jsonl(stage_path, rows)
    gz = os.path.getsize(stage_path)

    by_name = collections.Counter(r["name"] for r in rows if r["name"])
    by_class = collections.Counter(r["product_class"] or "none" for r in rows)
    web = {
        "dataset": DATASET,
        "title": "FAA Airworthiness Directives (final rules), Federal Register snapshot",
        "source_url": LANDING,
        "retrieved": a.retrieved,
        "source_as_of": as_of,
        "note": ("Every FAA final-rule Airworthiness Directive published in the Federal Register from %s to %s "
                 "(%d rules, newest first; corrections included and marked). name is the type-certificate holder and "
                 "product the product type, both parsed from the title: the title names the airframe, engine or "
                 "appliance maker, not the operators who must comply, so fleet exposure needs the aircraft registry "
                 "and the AD text (applicability and compliance times are in the linked document). effective_date "
                 "is the date the rule takes effect. Snapshot retrieved %s." % (first, as_of, len(rows), a.retrieved)),
        "cols": ["publication_date", "effective_date", "name", "product", "ad_number", "docket", "correction",
                 "html_url", "individual"],
        "rows": [[r["publication_date"], r["effective_date"], r["name"], r["product"], r["ad_number"], r["docket"],
                  r["correction"], r["html_url"], r["individual"]] for r in rows],
    }
    with open(WEB_PATH, "w", encoding="utf-8") as f:
        json.dump(web, f, ensure_ascii=False, separators=(",", ":"))
    log("web: %d rows, %d bytes" % (len(rows), os.path.getsize(WEB_PATH)))

    prov = {
        "dataset": DATASET,
        "title": "FAA Airworthiness Directives (final rules) published in the Federal Register, last %d months"
                 % a.months,
        "publisher": "Office of the Federal Register (National Archives) / Federal Aviation Administration",
        "source_url": API,
        "sources": [{"url": api_url(since), "retrieved": a.retrieved, "api_count": count, "pages": pages,
                     "rows": len(results), "source_as_of": as_of}],
        "api_documentation": API_DOCS,
        "source_as_of": as_of,
        "source_as_of_note": "Newest publication date among the kept ADs.",
        "licence": "U.S. Government work, not subject to copyright (17 U.S.C. 105). The Federal Register API is "
                   "public and keyless (see the API documentation); no key, login or registration was used.",
        "refresh": "The Federal Register publishes each federal business day. Re-running the script re-queries the "
                   "last 24 months (one or two API pages, about 1 MB) and rewrites the table; a weekly run is enough.",
        "filters": ("FAA documents of type RULE matching the term \"airworthiness directives\", published %s or later. "
                    "Kept: titles starting 'Airworthiness Directives;' (%d). Dropped: %d other FAA rules returned by "
                    "the term search. Corrections are kept and flagged." % (since, len(rows), stats["not_ad_title"])),
        "tables": {
            "ads": {
                "rows_source": len(results), "rows_kept": len(rows), "gz_bytes": gz,
                "individual_rows": stats["individual_rows"],
                "level": "one row per AD final rule document",
                "fields": {
                    "document_number": "Federal Register document number",
                    "publication_date": "ISO date published in the Federal Register",
                    "effective_date": "ISO date the rule takes effect (effective_on)",
                    "title": "title as published",
                    "name": "type-certificate holder parsed from the title (organisation); null when the title "
                            "names no company (e.g. 'Various Airplanes')",
                    "product": "product type parsed from the title (e.g. Airplanes, Engines, Helicopters, or an "
                               "appliance such as 'Digital Air Data Computers'); null when the title gives none",
                    "product_class": "derived: airplanes, helicopters, engines, gliders, balloons, propellers or "
                                     "appliance, from product (or from the company name when the title gives no "
                                     "product, e.g. 'Airbus Helicopters Deutschland GmbH')",
                    "tc_history": "parenthetical type-certificate history from the title (previous holders)",
                    "correction": "true for a correction to an earlier AD",
                    "action": "action line as published (e.g. 'Final rule.', 'Final rule; request for comments.')",
                    "ad_number": "AD number (e.g. 2026-24-10) from the docket identifiers",
                    "amendment": "14 CFR part 39 amendment number (e.g. 39-23534)",
                    "docket": "regulations.gov docket (e.g. FAA-2026-15288)",
                    "project_identifier": "FAA project identifier (e.g. AD-2026-00143-E, MCAI-...)",
                    "abstract": "summary as published (affected models, reason, required action)",
                    "html_url": "Federal Register page of the rule (full text, applicability, compliance times)",
                    "individual": "1 when the parsed TC holder name reads as a person's name under the shared screen "
                                  "sam_fpds_entities.person_name_basis, else 0; the row and name are kept either way",
                    "individual_basis": "reason for individual = 1 (e.g. initial, given_first), else null",
                },
            },
        },
        "keys": ["name", "document_number", "ad_number", "docket"],
        "summary": {"ads": len(rows), "with_name": named, "top_tc_holders": by_name.most_common(10),
                    "by_product_class": dict(by_class)},
        "person_rule": ("Rows are kept and flagged, never dropped or blanked, for being a person (owner decision "
                        "2026-12-09). sam_fpds_entities.person_name_basis (the layer's shared screen) is run on the "
                        "parsed TC holder name; individual = 1 when it reads as a person's name (reason in "
                        "individual_basis), and the name stays as published. %d flagged. Filter individual = 0 for "
                        "organisations only." % stats["individual_rows"]),
        "person_rows_dropped": 0,
        "individual_rows": {"ads": stats["individual_rows"]},
        "gaps": [
            "Includes sole proprietors and individual registrants as published: a TC holder name that reads as a "
            "person's name is kept and flagged individual = 1 (%d rows), not blanked. The flag is a name-shape test, "
            "so it can miss individuals and flag a firm named after a person; filter individual = 0 for "
            "organisations." % stats["individual_rows"],
            "Titles name the airframe, engine or appliance type-certificate holder, never the operators, owners or "
            "repair stations who must comply; fleet exposure needs the FAA registry (make/model) and the AD text.",
            "Applicability (models, serial ranges) and compliance times are in the document body, not API fields; "
            "only the abstract is staged.",
            "Covers final rules only: proposed ADs (NPRMs) and emergency ADs sent directly to owners before Federal "
            "Register publication are not included. The FAA Dynamic Regulatory System is not used (it refused an "
            "automated client in research).",
            "Company names are parsed from free-text titles and are not normalised across spelling variants "
            "(e.g. 'Leonardo S.p.A.' and 'Leonardo S.p.a.', 'Bombardier Inc.' and 'Bombardier, Inc.').",
            "Appliance-level ADs (seats, oxygen, air data computers) are a small minority; most ADs are on "
            "airplanes, helicopters and engines.",
        ],
        "script": "data/public/fetch/%s.py" % DATASET,
    }
    with open(PROV_PATH, "w", encoding="utf-8") as f:
        json.dump(prov, f, ensure_ascii=False, indent=1)
        f.write("\n")
    print(json.dumps({"ads": len(rows), "gz_bytes": gz, "source_as_of": as_of, "first": first, "named": named,
                      "not_ad": stats["not_ad_title"], "individual_rows": stats["individual_rows"]}))


if __name__ == "__main__":
    main()
