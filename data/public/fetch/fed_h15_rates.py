#!/usr/bin/env python3
"""fed_h15_rates: Federal Reserve H.15 Selected Interest Rates, daily, last 3 years (model base rates; no company rows).

Source (keyless, Federal Reserve Board Data Download Program, DDP)
    https://www.federalreserve.gov/datadownload/Output.aspx?rel=H15&filetype=zip
        the whole H.15 release as one zip (H15_data.xml, SDMX-ML compact): every H.15 series, all observations.
        The DDP's CSV 'preformatted package' for H.15 holds only the Treasury constant maturities; the effective
        federal funds rate is only in the full release, so the zip is read and the CSV package is used as a check:
    https://www.federalreserve.gov/datadownload/Output.aspx?rel=H15&series=bf17364827e38702b42a58cf8eaa3f78
        &lastobs=10&filetype=csv&label=include&layout=seriescolumn
        (Treasury constant maturities, last 10 business days): its 3-month, 2-year and 10-year values must equal
        the zip's for the same dates or the run stops.
    The Board retired DDP 'Build Your Package' in 2026, will retire the preformatted packages on 2027-03-31 and
    remove the DDP pages on 2027-07-01 (notice in the file header); see the research note for the fallback.

Series kept (business-day frequency, percent per year)
    RIFLGFCM03_N.B  3-month Treasury constant maturity
    RIFLGFCY02_N.B  2-year Treasury constant maturity
    RIFLGFCY10_N.B  10-year Treasury constant maturity
    RIFSPFF_N.B     federal funds effective rate
    RIMLPBAAR_N.B   Moody's Baa seasoned corporate yield: kept only if it has observations in the window. H.15 stopped
                    publishing it after 2016-10-07, so it is normally absent (reported in gaps).
    Only observations with OBS_STATUS 'A' (available) are kept; 'ND' (no data, holidays) rows are skipped.

Outputs
    stage  <cache>/stage/fed_h15_rates/rates.jsonl.gz   date x series x value (last 3 years)
    web    data/public/web/fed_h15_rates.json           latest value and the value one year earlier per series
    prov   data/public/provenance/fed_h15_rates.json

Usage
    python3 data/public/fetch/fed_h15_rates.py [--raw-dir DIR] [--stage-dir DIR] [--retrieved YYYY-MM-DD]
                                               [--years 3] [--keep-raw]
"""
import argparse
import csv
import datetime as dt
import gzip
import hashlib
import io
import json
import os
import sys
import time
import urllib.request
import xml.etree.ElementTree as ET
import zipfile

DATASET = "fed_h15_rates"
TITLE = "Federal Reserve H.15 selected interest rates, daily (Treasury 3-month, 2-year, 10-year; effective fed funds)"
UA = "ATL-public-data/1.0"
HOME = os.path.expanduser("~")
REPO = os.path.abspath(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", ".."))
DEFAULT_RAW = os.path.join(HOME, "ATL", "public-data-cache", "raw", DATASET)
DEFAULT_STAGE = os.path.join(HOME, "ATL", "public-data-cache", "stage", DATASET)
WEB_PATH = os.path.join(REPO, "data", "public", "web", DATASET + ".json")
PROV_PATH = os.path.join(REPO, "data", "public", "provenance", DATASET + ".json")

ZIP_URL = "https://www.federalreserve.gov/datadownload/Output.aspx?rel=H15&filetype=zip"
CSV_URL = ("https://www.federalreserve.gov/datadownload/Output.aspx?rel=H15&series=bf17364827e38702b42a58cf8eaa3f78"
           "&lastobs=10&from=&to=&filetype=csv&label=include&layout=seriescolumn")
LANDING = "https://www.federalreserve.gov/releases/h15/"
DDP = "https://www.federalreserve.gov/datadownload/Choose.aspx?rel=H15"
SERIES = {
    "RIFLGFCM03_N.B": "treasury_3m",
    "RIFLGFCY02_N.B": "treasury_2y",
    "RIFLGFCY10_N.B": "treasury_10y",
    "RIFSPFF_N.B": "fed_funds_effective",
    "RIMLPBAAR_N.B": "moodys_baa",
}
CHECKED = ("RIFLGFCM03_N.B", "RIFLGFCY02_N.B", "RIFLGFCY10_N.B")


def log(msg):
    print("[%s] %s" % (DATASET, msg), file=sys.stderr, flush=True)


def get(url, tries=4):
    for attempt in range(1, tries + 1):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": UA})
            with urllib.request.urlopen(req, timeout=180) as r:
                return r.read(), dict(r.headers.items())
        except Exception as e:  # noqa: BLE001
            log("GET %s attempt %d failed: %s" % (url, attempt, e))
            if attempt == tries:
                raise
            time.sleep(10 * attempt)


def main():
    t0 = time.time()
    ap = argparse.ArgumentParser()
    ap.add_argument("--raw-dir", default=DEFAULT_RAW)
    ap.add_argument("--stage-dir", default=DEFAULT_STAGE)
    ap.add_argument("--retrieved", default=dt.date.today().isoformat())
    ap.add_argument("--years", type=int, default=3)
    ap.add_argument("--keep-raw", action="store_true")
    a = ap.parse_args()
    os.makedirs(a.raw_dir, exist_ok=True)
    os.makedirs(a.stage_dir, exist_ok=True)
    retrieved = dt.date.fromisoformat(a.retrieved)
    start = retrieved.replace(year=retrieved.year - a.years).isoformat()

    body, hdr = get(ZIP_URL)
    raw = os.path.join(a.raw_dir, "FRB_H15.zip")
    with open(raw, "wb") as f:
        f.write(body)
    sha = hashlib.sha256(body).hexdigest()
    log("zip %d bytes" % len(body))

    obs, meta, prepared, all_series = {}, {}, None, 0
    with zipfile.ZipFile(raw) as z:
        member = [n for n in z.namelist() if n.endswith("_data.xml")][0]
        member_date = "%04d-%02d-%02d" % z.getinfo(member).date_time[:3]
        for ev, el in ET.iterparse(z.open(member)):
            tag = el.tag.rsplit("}", 1)[-1]
            if tag == "Prepared" and prepared is None:
                prepared = (el.text or "")[:10]
            elif tag == "Series":
                all_series += 1
                name = el.get("SERIES_NAME")
                if name in SERIES:
                    ann = [x.text for x in el.iter() if x.tag.endswith("AnnotationText")]
                    meta[name] = {"short": ann[0] if ann else None, "long": " ".join((ann[1] if len(ann) > 1 else
                                                                                      "").split()) or None,
                                  "unit": el.get("UNIT"), "freq": el.get("FREQ"),
                                  "last_any": None}
                    rows = {}
                    for o in el:
                        if not o.tag.endswith("Obs"):
                            continue
                        d, v, stt = o.get("TIME_PERIOD"), o.get("OBS_VALUE"), o.get("OBS_STATUS")
                        if stt == "A":
                            meta[name]["last_any"] = d
                            if d >= start:
                                rows[d] = float(v)
                    obs[name] = rows
                el.clear()
    missing = [s for s in SERIES if s not in obs]
    if [s for s in missing if s != "RIMLPBAAR_N.B"]:
        raise SystemExit("series missing from the H.15 zip: %s" % missing)

    # cross-check against the DDP CSV package (Treasury constant maturities, last 10 obs)
    cbody, chdr = get(CSV_URL)
    lines = cbody.decode("utf-8-sig").splitlines()
    hi = next(i for i, ln in enumerate(lines) if ln.startswith('"Time Period"'))
    rdr = csv.DictReader(io.StringIO("\n".join(lines[hi:])))
    checked = 0
    for r in rdr:
        d = r["Time Period"]
        for s in CHECKED:
            v = r.get(s)
            if v in (None, "", "ND"):
                continue
            if d in obs[s] and abs(obs[s][d] - float(v)) > 1e-9:
                raise SystemExit("CSV package %s %s = %s differs from zip %s" % (s, d, v, obs[s][d]))
            checked += 1 if d in obs[s] else 0
    log("cross-check: %d values agree with the CSV package" % checked)

    out = []
    for s, rows in obs.items():
        for d in sorted(rows):
            out.append({"date": d, "series": SERIES[s], "series_id": s, "value": rows[d], "unit": "percent per year"})
    out.sort(key=lambda r: (r["series"], r["date"]))
    path = os.path.join(a.stage_dir, "rates.jsonl.gz")
    with gzip.open(path + ".tmp", "wt", encoding="utf-8") as f:
        for r in out:
            f.write(json.dumps(r, separators=(",", ":")) + "\n")
    os.replace(path + ".tmp", path)
    log("rates: %d rows" % len(out))
    if not out:
        raise SystemExit("no observations in the window")
    newest = max(r["date"] for r in out)

    web_rows, kept_series = [], []
    for s, key in SERIES.items():
        rows = obs.get(s) or {}
        if not rows:
            continue
        kept_series.append(s)
        ld = max(rows)
        target = dt.date.fromisoformat(ld)
        target = target.replace(year=target.year - 1).isoformat()
        prior_dates = [d for d in rows if d <= target]
        pd = max(prior_dates) if prior_dates else None
        lv, pv = rows[ld], (rows[pd] if pd else None)
        web_rows.append([key, meta[s]["short"], ld, lv, pd, pv,
                         round(lv - pv, 2) if pv is not None else None])
    cols = ["series", "label", "latest_date", "latest_pct", "year_ago_date", "year_ago_pct", "change_pp_calc"]
    baa_gap = ("Moody's Baa corporate yield is not in H.15 after %s (the Board stopped publishing Moody's series), "
               "so it is not shown." % (meta.get("RIMLPBAAR_N.B", {}).get("last_any") or "2016"))
    note = ("Dated snapshot of the Federal Reserve H.15 release (Data Download Program, whole-release file prepared "
            "%s), not a running feed; newest business day in the data %s. Percent per year. year_ago is the last "
            "business day on or before the same date one year earlier; change_pp_calc is computed here in "
            "percentage points. Treasury yields are constant-maturity market yields; fed funds is the effective "
            "rate. Base rates only, not leveraged-loan spreads. %s Daily history for the last %d years is in the "
            "stage table rates." % (prepared, newest, baa_gap if "RIMLPBAAR_N.B" not in kept_series else "", a.years))
    web = {"dataset": DATASET, "title": "Base interest rates: Treasury yields and effective fed funds, latest and "
                                         "a year earlier (Federal Reserve H.15 snapshot)",
           "source_url": LANDING, "retrieved": a.retrieved, "source_as_of": newest, "note": note, "cols": cols,
           "rows": web_rows}
    with open(WEB_PATH, "w") as f:
        json.dump(web, f, separators=(",", ":"), ensure_ascii=False)
    log("web rows %d" % len(web_rows))

    gaps = ["Baa: " + baa_gap] if "RIMLPBAAR_N.B" not in kept_series else []
    gaps += [
        "The Board will retire DDP preformatted packages on 2027-03-31 and remove the DDP pages on 2027-07-01 (notice "
        "in the file header). After that this script needs a new source: the H.15 release page's data files, or "
        "FRED (fredgraph.csv failed from a plain client in the research check and the FRED API needs a key).",
        "No credit spreads or leveraged-loan rates; Treasuries and fed funds only.",
        "H.15 can revise recent days; re-run to refresh.",
    ]
    prov = {
        "dataset": DATASET,
        "title": TITLE,
        "publisher": "Board of Governors of the Federal Reserve System",
        "source_url": LANDING,
        "source_as_of": newest,
        "source_as_of_note": "newest business day with a value in the kept series",
        "sources": [
            {"url": ZIP_URL, "file": "FRB_H15.zip", "member": member, "retrieved": a.retrieved, "bytes": len(body),
             "sha256": sha, "source_as_of": newest,
             "source_as_of_note": "file prepared %s; member stamp %s; %d series in the release" %
                                  (prepared, member_date, all_series)},
            {"url": CSV_URL, "file": "FRB_H15.csv", "retrieved": a.retrieved, "bytes": len(cbody),
             "sha256": hashlib.sha256(cbody).hexdigest(), "source_as_of": newest,
             "note": "DDP CSV package (Treasury constant maturities, last 10 obs) used only as a cross-check: %d "
                     "values matched the zip" % checked},
        ],
        "licence": "Federal Reserve Board public data; the Board's data are free to use with attribution "
                   "(https://www.federalreserve.gov/disclaimer.htm). No key or login.",
        "refresh": "Daily (business days); H.15 is posted each business afternoon.",
        "filters": "Series %s, observations with status 'A' dated on or after %s (last %d years)."
                   % (", ".join(kept_series), start, a.years),
        "tables": {"rates": {
            "rows_kept": len(out), "gz_bytes": os.path.getsize(path),
            "rows_by_series": {SERIES[s]: len(obs[s]) for s in kept_series},
            "fields": {"date": "business day, ISO", "series": "short key (treasury_3m, treasury_2y, treasury_10y, "
                                                              "fed_funds_effective)",
                       "series_id": "H.15 SERIES_NAME", "value": "percent per year (OBS_VALUE)",
                       "unit": "'percent per year'"},
            "series_labels": {SERIES[s]: meta[s]["long"] for s in kept_series}}},
        "web": {"file": "data/public/web/%s.json" % DATASET, "rule": "one row per series: latest and a year earlier",
                "rows": len(web_rows)},
        "keys": ["date", "series"],
        "gaps": gaps,
        "person_rule": "Not applicable: market rates, no organisation or person rows.",
        "person_rows_dropped": 0,
        "runtime_s": round(time.time() - t0, 1),
        "script": "data/public/fetch/%s.py" % DATASET,
    }
    with open(PROV_PATH, "w") as f:
        json.dump(prov, f, indent=1, ensure_ascii=False)
        f.write("\n")
    if not a.keep_raw:
        os.remove(raw)
    log("done in %.0fs" % (time.time() - t0))


if __name__ == "__main__":
    main()
