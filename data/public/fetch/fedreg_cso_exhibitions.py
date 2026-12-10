#!/usr/bin/env python3
"""fedreg_cso_exhibitions: State Department "Culturally Significant Objects Imported for Exhibition" notices.

Each notice is a determination under 22 U.S.C. 2459 (immunity from seizure) for objects lent from abroad to a US
exhibition. It names the exhibition and, in the abstract, the host venue(s) with city and state, and in older notices
(roughly to 2019) the opening and closing dates at each venue. Fine-art and museum loans only.

Source (Office of the Federal Register API v1, no key, no login, User-Agent "ATL-public-data/1.0", <= 1 request/s)
    https://www.federalregister.gov/api/v1/documents.json
        conditions[term]="Culturally Significant Objects", conditions[agencies][]=state-department and
        united-states-information-agency (which made these determinations until October 1999), order=newest,
        per_page=1000 (API maximum), paged with next_page_url. Every year the API returns (from 1994).
    Fields read: document_number, title, publication_date, html_url, abstract, type.

Parsing (abstract only; the full text is not fetched)
    * exhibition: the quoted title in the notice title (curly or straight quotes), else the text after
      'Determinations:' with a trailing 'Exhibition' removed.
    * venues: the abstract's venue clause (after 'exhibit objects at', or after the exhibition title's 'at'/'in',
      up to 'and at possible additional exhibitions'). Each venue is '<venue>, [in|at] <City>, <State>' with an
      optional 'from on or about <date> until on or about <date>'. State full names, 2-letter codes and D.C. are
      recognised.
    * notice_kind: 'determination', or 'correction' / 'amendment' / 'other' from the title and abstract wording.

Filters
    * Kept: Federal Register documents from the State Department (or USIA before October 1999) of type Notice whose
      title mentions culturally significant objects or importation for exhibition, or whose abstract determines objects
      to be "of cultural significance". One stage row per (notice, venue); a notice with no venue found keeps one row
      with name null.
    * Person screen: the shared sam_fpds_entities.person_name_basis on the venue name, skipped when the name holds an
      institution word (museum, gallery, library, foundation, ...; museums are often named after people). Every venue
      is kept as published; one that still reads as a person's name gets individual = 1 (reason in individual_basis).

Outputs
    <stage-dir>/notices.jsonl.gz          one row per notice x venue
    data/public/web/fedreg_cso_exhibitions.json   last 10 years, newest first
    data/public/provenance/fedreg_cso_exhibitions.json
    <cache>/raw/fedreg_cso_exhibitions/page_NNN.json.gz   with --keep-raw: each API page as served (gzip)

Usage
    python3 data/public/fetch/fedreg_cso_exhibitions.py [--stage-dir DIR] [--retrieved YYYY-MM-DD] [--web-years 10]
        [--keep-raw]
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

DATASET = "fedreg_cso_exhibitions"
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
LANDING = "https://www.federalregister.gov/documents/search?conditions%5Bterm%5D=%22Culturally+Significant+Objects%22"
API_DOCS = "https://www.federalregister.gov/developers/documentation/api/v1"
FIELDS = ["document_number", "title", "publication_date", "html_url", "abstract", "type"]
MIN_GAP_S = 1.0

sys.path.insert(0, FETCH_DIR)
import resolve  # noqa: E402  (imports build_db; standard library only)
import sam_fpds_entities as sfe  # noqa: E402

STATES = dict(resolve.STATE_NAMES)
STATES.update({"HAWAI'I": "HI", "HAWAIʻI": "HI", "HAWAI‘I": "HI", "MASSACHUSSETTS": "MA", "D.C.": "DC",
               "D.C": "DC", "DC": "DC"})
_ST_NAMES = sorted({k.title() for k in STATES if len(k) > 3} | {"District of Columbia", "Hawai'i", "Hawaiʻi",
                                                               "Hawai‘i"}, key=len, reverse=True)
ST_ALT = "|".join(re.escape(k) for k in _ST_NAMES) + r"|D\.C\.?|[A-Z]{2}"
MONTHS = "January|February|March|April|May|June|July|August|September|October|November|December"
DATE = r"(?:%s)\.?\s+\d{1,2},?\s+\d{4}" % MONTHS
DATES_RX = re.compile(r"^[^;]{0,40}?\b(?:from|beginning)\s+(?:on or )?(?:about\s+)?(?P<d1>%s),?\s*"
                      r"(?:and\s+)?(?:until|to|through),?\s+"
                      r"(?:on or )?(?:about\s+)?(?P<d2>%s)" % (DATE, DATE), re.I)
VENUE_RX = re.compile(r"(?:[,;]\s+(?:in\s+|at\s+)?|\s+in\s+)(?P<city>[A-Z][^,;()]{1,40}?),\s+(?:the\s+)?"
                      r"(?P<state>%s)(?![A-Za-z])" % ST_ALT)
INSTITUTION_RX = re.compile(
    r"\b(MUSEUMS?|MUSEO|MUSÉE|GALLERY|GALLERIES|LIBRARY|LIBRARIES|INSTITUTE|INSTITUTION|CENTER|CENTRE|COLLECTIONS?|"
    r"FOUNDATION|ARTS?|UNIVERSITY|COLLEGE|SOCIETY|EMBASSY|CATHEDRAL|CHURCH|BASILICA|SHRINE|PALACE|HALL|HOUSE|PARK|"
    r"GARDENS?|ZOO|AQUARIUM|ARCHIVES?|MEMORIAL|ESTATE|MANSION|TRUST|ACADEMY|ATHENAEUM|CONSERVATORY|THEATER|THEATRE|"
    r"PAVILION|PLANETARIUM|OBSERVATORY|STUDIO|ANNEX|INSTITUTO|SMITHSONIAN|KUNSTHALLE)\b", re.I)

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


def api_url():
    q = [("conditions[term]", '"Culturally Significant Objects"'), ("conditions[agencies][]", "state-department"),
         ("conditions[agencies][]", "united-states-information-agency"), ("order", "newest"),
         ("per_page", "1000")] + [("fields[]", f) for f in FIELDS]
    return API + "?" + urllib.parse.urlencode(q)


def fetch_all(raw_dir=None):
    url, out, count, pages = api_url(), [], None, 0
    while url:
        d = http_json(url, raw_path=os.path.join(raw_dir, "page_%03d.json.gz" % (pages + 1)) if raw_dir else None)
        pages += 1
        if count is None:
            count = d.get("count")
        out.extend(d.get("results") or [])
        url = d.get("next_page_url")
        log("page %d: %d results so far of %s" % (pages, len(out), count))
    return out, count, pages


def iso(d):
    d = re.sub(r"\s+", " ", (d or "").replace(".", "")).strip()
    m = re.match(r"^(%s) (\d{1,2}),? (\d{4})$" % MONTHS, d, re.I)
    if not m:
        return None
    try:
        return dt.datetime.strptime("%s %s %s" % (m.group(1).title(), m.group(2), m.group(3)), "%B %d %Y").date() \
            .isoformat()
    except ValueError:
        return None


def exhibition_title(title, abstract=None):
    t = re.sub(r"\s+", " ", title or "").strip()
    m = re.search(r"[“\"]([^”\"]+)[”\"]", t) or re.search(r"``(.+?)''", t)
    if m:
        return m.group(1).strip(" ,")
    m = re.search(r"(?:Determinations?|Importation for Exhibition)\s*[:;]\s*(.+)$", t)
    if m:
        return re.sub(r"\s*Exhibitions?\.?$", "", m.group(1)).strip(" ,") or None
    m = re.search(r"exhibition(?: entitled)?\s*[“\"]([^”\"]+)[”\"]", abstract or "")
    return m.group(1).strip(" ,") if m else None


def notice_kind(title, abstract):
    t, ab = (title or "").lower(), (abstract or "").lower()
    if "correction" in t or "hereby corrected" in ab:
        return "correction"
    if "amendment" in t or "hereby amended" in ab:
        return "amendment"
    if "culturally significant" in t and "determin" in t + ab:
        return "determination"
    return "other"


def segment(ab):
    ab = re.sub(r"\s+", " ", ab or "")
    i = ab.find("exhibit objects at ")
    if i >= 0:
        s = ab[i + len("exhibit objects "):]
    else:
        m = re.search(r"(?:exhibition|display|exhibited)\s*\"[^\"]*\"\s*,?\s*(?:by [^,]*?)?\s*(at|in)\s", ab)
        if m:
            s = ab[m.start(1):]
        else:
            m = re.search(r"\b(at|in) (?=the |The )", ab)
            if not m:
                return None
            s = ab[m.start():]
    end = len(s)
    for pat in (r",?\s*and at possible additional", r",?\s*and possible additional",
                r",?\s*are of cultural significance", r",?\s*is in the national interest"):
        mm = re.search(pat, s)
        if mm:
            end = min(end, mm.start())
    return s[:end]


def state_code(raw):
    up = (raw or "").upper().strip()
    if up in STATES:
        return STATES[up]
    if up.startswith("D.C"):
        return "DC"
    return up if len(up) == 2 and up in resolve.US_STATES else None


def clean_venue(v):
    """Trim the clause text in front of a venue name: preambles ('... the aforesaid exhibition at the X'), a leading
    date clause, 'and', 'at', 'in', 'the'."""
    v = re.sub(r"\s+", " ", v or "")
    v = re.sub(r"^.*\bsimultaneously,\s*", "", v)
    if '"' in v or "“" in v or len(v) > 90 or re.search(r"\b(?:determine|exhibition|display|entitled)\b", v):
        cut = [x.end() for x in re.finditer(r"\b(?:at|in|by)\s+(?=(?:the\s+|The\s+)?[A-Z])", v)]
        if cut:
            v = v[cut[-1]:]
    dates = list(re.finditer(DATE + r"\s*[,;]?\s*", v))
    if dates:  # a date clause of the previous venue left in front ('... until on or about May 1, 2009, the X')
        v = v[dates[-1].end():]
    v = re.sub(r"^\W*(?:and/or|and|then|or)\s+", "", v)
    v = re.sub(r"^[\s,;]*(?:and\s+)?(?:part\s+)?(?:at|in)?\s+", "", " " + v).strip(" ,;")
    v = re.sub(r"^(?:and\s+)?(?:part\s+)?at\s+", "", v).strip()
    v = re.sub(r"^and\s+", "", v)
    v = re.sub(r"^the\s+(?=The\s)", "", v)
    v = re.sub(r"^(?:the|its)\s+(?:future\s+)?", "", v)
    return v.strip(" ,;")


def venues(seg):
    out, pos, vstart = [], 0, 0
    while True:
        m = VENUE_RX.search(seg, pos)
        if not m:
            break
        st = state_code(m.group("state"))
        if st is None:  # a 2-letter word that is not a state: keep looking, same venue start
            pos = m.start() + 1
            continue
        v = clean_venue(seg[vstart:m.start()])
        city, end = m.group("city").strip(), m.end()
        dc = re.match(r",?\s*(?:D\.?\s?C\.?|District of Columbia)(?![A-Za-z])", seg[end:])
        if m.group("state") == "Washington" and dc:  # '<venue>, <part>, Washington, D.C.': the city is Washington
            v = clean_venue(seg[vstart:m.start("state")].rstrip(" ,"))
            city, st, end = "Washington", "DC", end + dc.end()
        dm = DATES_RX.match(seg[end:])
        d1 = d2 = None
        if dm:
            d1, d2 = iso(dm.group("d1")), iso(dm.group("d2"))
            end = end + dm.end()
        if not v:  # "<venue>, <state>" with no city: the matched city is the venue
            v, city = city, None
        out.append({"name": v or None, "city": city, "state": st, "open_date": d1,
                    "close_date": d2})
        pos = vstart = end
    return out


def person_venue(name, given, surnames):
    if not name or INSTITUTION_RX.search(name):
        return None
    return sfe.person_name_basis(name, given, surnames)


def write_jsonl(path, rows):
    with gzip.open(path, "wt", encoding="utf-8") as g:
        for r in rows:
            g.write(json.dumps(r, ensure_ascii=False, separators=(",", ":")) + "\n")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--stage-dir", default=DEFAULT_STAGE)
    ap.add_argument("--retrieved", default=dt.date.today().isoformat(), help="retrieval date (ISO); default today")
    ap.add_argument("--web-years", type=int, default=10)
    ap.add_argument("--keep-raw", action="store_true",
                    help="keep each API page as served (gzip) under <cache>/raw/%s/" % DATASET)
    a = ap.parse_args()
    if a.keep_raw:
        os.makedirs(RAW_DIR, exist_ok=True)
    os.makedirs(a.stage_dir, exist_ok=True)
    today = dt.date.fromisoformat(a.retrieved)

    given, surnames = sfe.load_given_names(FAA_AIRCRAFT)
    log("person screen: %d given names, %d surnames" % (len(given), len(surnames)))
    results, count, pages = fetch_all(RAW_DIR if a.keep_raw else None)
    log("API count %s, %d results in %d pages" % (count, len(results), pages))

    stats = collections.Counter()
    person_reasons = collections.Counter()
    rows, seen = [], set()
    for x in results:
        stats["results"] += 1
        dn = x.get("document_number")
        if dn in seen:
            stats["duplicate"] += 1
            continue
        seen.add(dn)
        title = re.sub(r"\s+", " ", x.get("title") or "").strip()
        abstract = re.sub(r"\s+", " ", x.get("abstract") or "").strip()
        cso = ("culturally significant" in title.lower() or "importation for exhibition" in title.lower()
               or "of cultural significance" in abstract.lower())
        if (x.get("type") or "").lower() != "notice" or not cso:
            stats["not_cso_notice"] += 1
            continue
        stats["notices"] += 1
        vs = venues(segment(abstract) or "")
        kept = []
        for v in vs:
            basis = person_venue(v["name"], given, surnames)
            if basis:
                stats["individual_rows"] += 1
                person_reasons[basis] += 1
            kept.append(dict(v, individual=1 if basis else 0, individual_basis=basis))
        if vs:
            stats["notices_with_venue"] += 1
        if any(v["open_date"] for v in vs):
            stats["notices_with_dates"] += 1
        base = {
            "document_number": dn,
            "publication_date": x.get("publication_date"),
            "exhibition": exhibition_title(title, abstract),
            "notice_kind": notice_kind(title, abstract),
            "title": title,
        }
        if not kept:
            rows.append(dict(base, venue_seq=None, venue_count=0, name=None, name_key=None, city=None, state=None,
                             open_date=None, close_date=None, html_url=x.get("html_url"), individual=0,
                             individual_basis=None))
            continue
        for i, v in enumerate(kept, 1):
            rows.append(dict(base, venue_seq=i, venue_count=len(kept), name=v["name"], name_key=resolve.nm(v["name"]),
                             city=v["city"], state=v["state"], open_date=v["open_date"], close_date=v["close_date"],
                             html_url=x.get("html_url"), individual=v["individual"],
                             individual_basis=v["individual_basis"]))
    rows.sort(key=lambda r: (r["publication_date"] or "", r["document_number"] or "", -(r["venue_seq"] or 0)),
              reverse=True)
    as_of = max(r["publication_date"] for r in rows)
    first = min(r["publication_date"] for r in rows)
    log("notices %d (%s to %s), %d with a venue, %d with dates; %d stage rows; %d venues flagged individual"
        % (stats["notices"], first, as_of, stats["notices_with_venue"], stats["notices_with_dates"], len(rows),
           stats["individual_rows"]))

    stage_path = os.path.join(a.stage_dir, "notices.jsonl.gz")
    write_jsonl(stage_path, rows)
    gz = os.path.getsize(stage_path)

    cutoff = dt.date(today.year - a.web_years, today.month, min(today.day, 28)).isoformat()
    pick = [r for r in rows if r["publication_date"] >= cutoff]
    by_year = collections.Counter(r["publication_date"][:4] for r in rows if r["venue_seq"] in (None, 1))
    recent = [r for r in rows if r["publication_date"] >= cutoff and r["venue_seq"] in (None, 1)]
    recent_v = sum(1 for r in recent if r["name"])
    web = {
        "dataset": DATASET,
        "title": "Foreign loans to US exhibitions: State Department culturally significant objects notices "
                 "(snapshot)",
        "source_url": LANDING,
        "retrieved": a.retrieved,
        "source_as_of": as_of,
        "note": ("State Department notices in the Federal Register that objects lent from abroad to a US exhibition "
                 "are culturally significant (immunity from seizure), published %s to %s, newest first: one row per "
                 "notice and named venue (%d rows, %d notices, %d with a venue parsed from the summary). Fine-art and "
                 "museum loans only: it does not cover domestic tours, gallery or auction moves. Opening and closing "
                 "dates are filled only where the summary states them (most notices up to 2019; recent notices "
                 "name the venue without dates). A notice often appears weeks before opening, so later venues on a "
                 "tour are the stronger lead. Snapshot retrieved %s." %
                 (cutoff, as_of, len(pick), len(recent), recent_v, a.retrieved)),
        "cols": ["publication_date", "exhibition", "name", "city", "state", "open_date", "close_date", "notice_kind",
                 "html_url", "individual"],
        "rows": [[r["publication_date"], r["exhibition"], r["name"], r["city"], r["state"], r["open_date"],
                  r["close_date"], r["notice_kind"], r["html_url"], r["individual"]] for r in pick],
    }
    with open(WEB_PATH, "w", encoding="utf-8") as f:
        json.dump(web, f, ensure_ascii=False, separators=(",", ":"))
    log("web: %d rows, %d bytes" % (len(pick), os.path.getsize(WEB_PATH)))

    prov = {
        "dataset": DATASET,
        "title": "State Department notices: culturally significant objects imported for exhibition (all years)",
        "publisher": "U.S. Department of State, Bureau of Educational and Cultural Affairs (United States "
                     "Information Agency before October 1999), via the Office of the Federal Register",
        "source_url": API,
        "sources": [{"url": api_url(), "retrieved": a.retrieved, "api_count": count, "pages": pages,
                     "rows": len(results), "source_as_of": as_of}],
        "api_documentation": API_DOCS,
        "source_as_of": as_of,
        "source_as_of_note": "Newest publication date among the kept notices.",
        "licence": "U.S. Government work, not subject to copyright (17 U.S.C. 105). The Federal Register API is "
                   "public and keyless; no key, login or registration was used.",
        "refresh": "Several notices a month. Re-running the script re-reads every notice (3 API pages, about 4 MB) "
                   "and rewrites the table; a weekly run is enough.",
        "filters": ("State Department (and, before October 1999, USIA) Federal Register notices matching "
                    "\"Culturally Significant Objects\" whose title mentions culturally significant objects or "
                    "importation for exhibition, or whose abstract determines objects to be 'of cultural "
                    "significance' (%d of %d results; %d others dropped). One row per "
                    "notice and venue parsed from the abstract; notices with no venue found keep one row with name "
                    "null. Fine art and museum loans only." % (stats["notices"], len(results),
                                                                stats["not_cso_notice"])),
        "tables": {
            "notices": {
                "rows_source": len(results), "rows_kept": len(rows), "notices": stats["notices"], "gz_bytes": gz,
                "individual_rows": stats["individual_rows"],
                "level": "one row per notice x venue",
                "fields": {
                    "document_number": "Federal Register document number",
                    "publication_date": "ISO date the notice was published",
                    "exhibition": "exhibition title parsed from the notice title (quoted text)",
                    "notice_kind": "'determination', 'correction', 'amendment' or 'other' (title/abstract wording)",
                    "title": "notice title as published",
                    "venue_seq": "order of the venue in the notice (1 = first named), null when none was found",
                    "venue_count": "venues kept for the notice",
                    "name": "venue (host museum or institution) as written in the abstract",
                    "name_key": "resolve.nm(name)",
                    "city": "venue city as written", "state": "2-letter state",
                    "open_date": "ISO date the display opens at this venue ('from on or about'), when stated",
                    "close_date": "ISO date the display closes at this venue ('until on or about'), when stated",
                    "html_url": "Federal Register page of the notice",
                    "individual": "1 when the venue name (with no institution word) reads as a person's name under "
                                  "the shared screen, else 0; the row and venue are kept either way",
                    "individual_basis": "reason for individual = 1 (e.g. initial, given_first), else null",
                },
            },
        },
        "keys": ["name", "name_key", "city", "state"],
        "summary": {"notices": stats["notices"], "notices_with_venue": stats["notices_with_venue"],
                    "notices_with_dates": stats["notices_with_dates"], "stage_rows": len(rows),
                    "web_rows": len(pick), "notices_by_year": dict(sorted(by_year.items()))},
        "person_rule": ("sam_fpds_entities.person_name_basis (the layer's shared screen) is run on each venue name "
                        "unless the name holds an institution word (museum, gallery, library, foundation, center, "
                        "university, ...), because museums are often named after people (e.g. a founder's name + "
                        "'Museum'). Rows are kept and flagged, never dropped, for being a person (owner decision "
                        "2026-12-09): a venue that reads as a person's name is staged as published with "
                        "individual = 1 (reason in individual_basis). %d flagged. Filter individual = 0 for "
                        "organisations only." % stats["individual_rows"]),
        "person_rows_dropped": 0,
        "individual_rows": {"notices": stats["individual_rows"]},
        "person_reasons": dict(person_reasons),
        "gaps": [
            "Includes sole proprietors and individual registrants as published: a venue whose name reads as a "
            "person's name (e.g. a private collection or residence) is kept with its city and state and flagged "
            "individual = 1 (%d rows), not dropped. The flag is a name-shape test, so it can miss individuals and "
            "flag an institution named after a person; filter individual = 0 for organisations."
            % stats["individual_rows"],
            "Fine art and museum loans only: the notices cover objects borrowed from abroad for which immunity from "
            "seizure was sought, not domestic tours, private sales, gallery or auction shipments.",
            "Venues and dates come from the abstract only. Notices since about 2020 name the venue(s) but give no "
            "dates in the abstract (dates are in the full text, which is not fetched); older notices state "
            "'from on or about ... until on or about ...'.",
            "Notices published before about 1998 have short abstracts with no venue; those keep one row with name "
            "null. Some notices name galleries inside a museum, or several objects with different dates; the venue "
            "text is kept as written.",
            "The notice can appear shortly before the opening, after the shipping contract is let; later venues on "
            "a tour and the same lenders' next loans are the stronger leads.",
            "Lenders (foreign owners or custodians) are not named in the abstract.",
        ],
        "script": "data/public/fetch/%s.py" % DATASET,
    }
    with open(PROV_PATH, "w", encoding="utf-8") as f:
        json.dump(prov, f, ensure_ascii=False, indent=1)
        f.write("\n")
    print(json.dumps({"notices": stats["notices"], "rows": len(rows), "gz_bytes": gz, "source_as_of": as_of,
                      "first": first, "with_venue": stats["notices_with_venue"],
                      "with_dates": stats["notices_with_dates"], "individual_rows": stats["individual_rows"],
                      "web_rows": len(pick), "not_cso": stats["not_cso_notice"]}))


if __name__ == "__main__":
    main()
