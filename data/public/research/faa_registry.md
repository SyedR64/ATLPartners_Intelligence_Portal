# faa_registry: FAA Releasable Aircraft Registry (research note, 2026-12-08)

Feeds: SKY Leasing (fleet view, lessor/airline owners), Aero Accessories (who operates which aircraft, where).

## Source
- Landing page (official, FAA): https://www.faa.gov/licenses_certificates/aircraft_certification/aircraft_registry/releasable_aircraft_download
- Direct download (no key, no login, plain GET works): https://registry.faa.gov/database/ReleasableAircraft.zip
  (HEAD returns 503; use GET. `curl -sL -A "ATL-public-data/1.0" URL -o file`.)
- Data dictionary (PDF, dated 5/8/2025): https://registry.faa.gov/database/ardata.pdf
- registry.faa.gov/robots.txt only disallows `/aircraftinquiry/*.asp`; the download path is not restricted.

## Format and size (verified 2026-12-08)
- ZIP, 73,287,764 bytes (sha256 `bac19785a19972b47868ae678af0c56c076cb7e54585c61e9f593a6d873e4053`). The page says "60MB".
- Members (comma-delimited, `.txt`, UTF-8 with BOM, CRLF, every line ends with a trailing comma so the header has an empty last column; Latin-1/cp1252 safe):

| Member | Bytes | Rows | Use |
|---|---|---|---|
| MASTER.txt | 196,339,794 | 319,771 (0 ragged rows, 0 duplicate N-numbers) | aircraft + registrant |
| ACFTREF.txt | 14,892,728 | 94,257 | make/model/type lookup by `CODE` |
| ENGINE.txt | 233,038 | 4,755 | engine make/model lookup by `CODE` |
| DEREG.txt | 278,342,521 | not counted | deregistered aircraft, 36 cols. NOT small: skip (see build plan) |
| DEALER.txt, DOCINDEX.txt, RESERVED.txt | 18 MB, 4 MB, 25 MB | | not needed |

- Member timestamps inside the zip: MASTER 2026-12-07 23:23, ACFTREF 22:51, ENGINE 22:55, DEREG 23:30 (use `2026-12-07` as `source_as_of`; zip does not carry a separate release date).
- Stream with `zipfile` + `csv` (UTF-8-sig); never extract to disk. Parse time for MASTER is a few seconds.

## Schema (real column names, verified against the headers)
MASTER.txt header (strip whitespace; note `KIT MODEL` has a leading space in the raw header, and the final empty column):
`N-NUMBER, SERIAL NUMBER, MFR MDL CODE, ENG MFR MDL, YEAR MFR, TYPE REGISTRANT, NAME, STREET, STREET2, CITY, STATE, ZIP CODE, REGION, COUNTY, COUNTRY, LAST ACTION DATE, CERT ISSUE DATE, CERTIFICATION, TYPE AIRCRAFT, TYPE ENGINE, STATUS CODE, MODE S CODE, FRACT OWNER, AIR WORTH DATE, OTHER NAMES(1..5), EXPIRATION DATE, UNIQUE ID, KIT MFR, KIT MODEL, MODE S CODE HEX`

ACFTREF.txt: `CODE, MFR, MODEL, TYPE-ACFT, TYPE-ENG, AC-CAT, BUILD-CERT-IND, NO-ENG, NO-SEATS, AC-WEIGHT, SPEED, TC-DATA-SHEET, TC-DATA-HOLDER`
ENGINE.txt: `CODE, MFR, MODEL, TYPE, HORSEPOWER, THRUST`

Joins: `MASTER."MFR MDL CODE"` = `ACFTREF.CODE` (0 misses of 319,771). `MASTER."ENG MFR MDL"` = `ENGINE.CODE`
(41,534 rows have a blank engine code, mostly gliders/balloons/homebuilts; 0 non-blank misses, so engine model is null when blank).
Values are fixed-width padded in places (ENGINE MFR/MODEL/TYPE have trailing spaces): always `.strip()`.

Mapping to the contract's normalised fields:

| Output field | Source | Notes |
|---|---|---|
| n_number | `"N" + N-NUMBER` | file omits the leading N; no duplicates |
| serial | SERIAL NUMBER | manufacturer serial (MSN) |
| mfr, model | ACFTREF MFR, MODEL | manufacturer names are inconsistent (see pitfalls) |
| type_aircraft | MASTER TYPE AIRCRAFT (4 mismatches vs ACFTREF; prefer ACFTREF TYPE-ACFT) | 1 Glider, 2 Balloon, 3 Blimp, 4 Fixed wing single, 5 Fixed wing multi, 6 Rotorcraft, 7 Weight-shift, 8 Powered parachute, 9 Gyroplane, H Hybrid lift, O Other |
| type_engine | ACFTREF TYPE-ENG (same values as MASTER TYPE ENGINE) | 0 None, 1 Reciprocating, 2 Turbo-prop, 3 Turbo-shaft, 4 Turbo-jet, 5 Turbo-fan, 6 Ramjet, 7 2-cycle, 8 4-cycle, 9 Unknown, 10 Electric, 11 Rotary |
| engine_model | ENGINE MFR + MODEL | e.g. "GE CF34-8E5"; thrust (lbf) in ENGINE.THRUST, hp in HORSEPOWER, 0 means n/a so store null |
| year_mfr | YEAR MFR | 72,500 rows blank (null) |
| registrant_type | TYPE REGISTRANT | 1 Individual, 2 Partnership, 3 Corporation, 4 Co-owned, 5 Government, 7 LLC, 8 Non-citizen corporation, 9 Non-citizen co-owned, blank (1,305 rows) |
| name | NAME | as published |
| street, city, state, zip5, country | STREET, CITY, STATE, ZIP CODE[:5], COUNTRY | mailing address; ZIP is 9 digits for 288,688 rows, so truncate to 5; COUNTRY blank on 5,135 rows (null) |
| status_code | STATUS CODE | `V` valid (304,365), `R` pending, `M` manufacturer dealer; numeric codes 2-29 are notices/cancelled/expired (dictionary in ardata.pdf p.7-8) |
| cert_issue_date, expiration_date | CERT ISSUE DATE, EXPIRATION DATE | YYYYMMDD, convert to ISO |
| mode_s_hex | MODE S CODE HEX | 6 hex chars, e.g. A00705 |
| fractional | FRACT OWNER | `Y` or blank |
| other_names | OTHER NAMES(1..5) | co-owners: for individuals do NOT keep; for orgs stage only |
| faa_cert | none | the registry has no repair-station cert numbers (that is a separate FAA dataset) |

Never store: STREET/STREET2/COUNTY/OTHER NAMES for registrant type 1 (individual), and in the web file nothing about individuals at all.
Registrant names that appear as "TRUSTEE" are business trust companies and are fine for the web file.

## Terms and licence
- The download page and PDF state no copyright or licence text. Statement on the page: "The data in the download is refreshed daily at 11:30 pm central time." The FAA is a US federal agency and the registry is a public record; no key or registration is required, and robots.txt permits the download path.
- One privacy rule applies (quote, page text): "The FAA has established a procedure in accordance with 49 U.S.C. § 44114(b) by which private aircraft owners can request certain personally identifiable information, such as names and addresses, be withheld from broad dissemination or display on a publicly available FAA website." Owners who opted out are simply absent or redacted, which supports the plan to keep individuals out of the web file.
- Provenance `licence` text to use: "No licence stated by the FAA. US federal public record, free download without key. Privacy rule per 49 U.S.C. 44114(b) noted on https://www.faa.gov/licenses_certificates/aircraft_certification/aircraft_registry/releasable_aircraft_download" (also link https://www.faa.gov/web_policies).

## Cadence
Daily at 23:30 US Central (page text). The portal needs no more than a weekly or monthly rebuild; record `source_as_of` from the zip member date.

## Sample pull (done)
- Full ZIP downloaded (it is only 73 MB) to `/Users/syed/ATL/public-data-cache/raw/faa_registry/ReleasableAircraft.zip` (builder should delete it after staging).
- First 300 lines of MASTER, ACFTREF, ENGINE, DEREG in `/Users/syed/ATL/public-data-cache/raw/faa_registry/sample/` (the MASTER lines are mostly individuals, so they stay in the cache only).
- Business sample records (current valid aircraft, after joins; individuals excluded):

| n_number | serial | mfr / model | type_acft/eng | engine | year | reg type | name | city, state, zip5 | status | cert issue | expires | mode S hex |
|---|---|---|---|---|---|---|---|---|---|---|---|---|
| N10156 | 145786 | EMBRAER EMB-145XR | 5/5 | ROLLS-ROYC AE3007 SER | 2004 | 3 | UNITED AIRLINES INC | CHICAGO, IL, 60606 | V | 20190531 | 20290531 | A00B91 |
| N101NN | 5834 | AIRBUS INDUSTRIE A321-231 | 5/5 | IAE V2500SERIES | 2013 | 3 | WILMINGTON TRUST CO TRUSTEE | WILMINGTON, DE, 19890 | V | 20210222 | 20280229 | A009A4 |
| N103SY | 17000390 | EMBRAER S A ERJ 170-200 LL | 5/5 | GE CF34-8E5 | 2014 | 3 | SKYWEST AIRLINES INC | SAINT GEORGE, UT, 84790 | V | 20140327 | 20300331 | A01180 |
| N100ZT | 525C0392 | TEXTRON AVIATION INC 525C | 5/5 | WILLIAMS FJ44-4A | 2022 | 3 | BANK OF UTAH TRUSTEE | SALT LAKE CITY, UT, 84111 | V | 20221004 | 20291031 | A00705 |
| N102FX | 87007 | GULFSTREAM AEROSPACE CORP GVIII-G700 | 5/5 | ROLLS DEUT BR700-730B214 | 2020 | 4 | FLEXJET LLC | CLEVELAND, OH, 44143 | V | 20261008 | 20331031 | A00CB5 |

## Profile numbers measured on this release (for the builder to sanity-check against)
- MASTER rows 319,771; status V 304,365. Registrant type counts (all statuses): 1=130,200; 7=88,615; 3=62,700; 4=25,765; 5=5,761; 2=3,081; 8=2,327; blank=1,305; 9=17.
- Class by ACFTREF (all statuses): piston 228,050; rotorcraft 29,473; jet 29,346; turboprop 14,064; other (gliders, balloons, LSA, etc.) 18,838. (Jet = TYPE-ENG 4/5 on fixed wing; turboprop = TYPE-ENG 2 on fixed wing; piston = TYPE-ENG 1/7/8/11; rotorcraft = TYPE-ACFT 6.)
- Top non-individual jet+turboprop registrants (status V): Bank of Utah Trustee UT 1,519; United Airlines IL 1,205; Delta GA 1,115; TVPX Aircraft Solutions Trustee UT 1,083; American TX 1,003; Southwest TX 733; Wilmington Trust Co Trustee DE 604; UMB Bank NA Trustee UT 592; FedEx TN 577 (+163 under "FEDERAL EXPRESS CORPORATION"); SkyWest UT 554; Anduril CA 322; JetBlue NY 265; Flexjet OH 245; Alaska WA 234; UPS KY 221. 19,278 distinct (name, state) pairs.
- Registered counts for the commercial families (status V, regexes in build plan step 8, applied to ACFTREF MODEL regardless of MFR): A320 family 2,020 (incl. neo/NX); 737 family 2,805; E-Jets 849; CRJ 895; ATR 60; Dash 8 87; A220 236. My first draft regexes over-matched (737 caught 757/767/777/787; CL-600-2B16 is a Challenger), so use only the step 8 patterns.
  These are US-register (N-number) counts, NOT world fleet counts. Label them "US-registered".

## Pitfalls
1. No leading "N" in N-NUMBER; trailing comma on every line; BOM on the header; header names for DEREG differ (hyphens) from MASTER (spaces).
2. Lessor and trust ownership: many leased jets are registered to trustees (Wilmington Trust, Bank of Utah, UMB, TVPX, Wells Fargo Trust, US Bank Trust). The registrant is the trustee, not the lessor or operator, so "owners" is not "operators". Say so in the web `note`; do not map a trustee to a lessor name without a source.
3. Name variants split counts ("FEDERAL EXPRESS CORP" vs "FEDERAL EXPRESS CORPORATION"). Normalise only for the aggregation key (uppercase, strip punctuation, expand trailing CORP/CORPORATION, INC/INCORPORATED, CO/COMPANY, LLC/L L C); keep the published `name` as the display value. Group by (normalised name, state) per the brief.
4. 1,306 valid jet/turboprop rows have blank NAME and STATE (type registrant blank); exclude them from owner lists, not from fleet counts.
5. Manufacturer strings are inconsistent (AIRBUS / AIRBUS S A S / AIRBUS INDUSTRIE; EMBRAER / EMBRAER S A / EMBRAER-EMPRESA BRASILEIRA DE; BOMBARDIER INC / CANADAIR LTD). Classify families by MODEL regex only, not MFR.
6. CL-600-2B16 is the Challenger 600/601/604 business jet, not a CRJ. CRJ = CL-600-2B19 (CRJ100/200), 2C10 (CRJ700), 2D15 and 2D24 (CRJ900), 2E25 (CRJ1000). A220 appears as `BD-500-1A10/1A11` (AIRBUS CANADA LP), a separate family worth adding.
7. Status: use `V` for "active registered" counts; other codes include expired/cancelled/pending rows that are still in MASTER.
8. Dates are YYYYMMDD; some CERT ISSUE DATE values are recent (to 2026-10); EXPIRATION DATE can be blank.
9. FAA regional/territory country codes appear (RQ = Puerto Rico, VI, etc.): keep as published, `state` for US only (2-letter).
10. Individuals: 122k valid rows. Stage them with only the fields needed for matching (no street, no other names); never in the web file.
11. ZIP CODE mixes 5 and 9 digit forms (and 5,179 blanks): `zip5 = digits[:5]` or null.

## Build plan for the builder (`data/public/fetch/faa_registry.py`, python3.9 stdlib only)
1. Download `ReleasableAircraft.zip` to `~/ATL/public-data-cache/raw/faa_registry/` with `urllib.request` (plain User-Agent, stream to file, GET not HEAD); record bytes and sha256; skip the download if the file exists and `--no-download` is passed.
2. Read members straight from the zip: `io.TextIOWrapper(z.open(name), encoding="utf-8-sig", newline="")` into `csv.reader`; strip every value; drop the empty trailing column.
3. Load ACFTREF into `{code: row}` and ENGINE into `{code: row}`. Skip DEREG, DEALER, DOCINDEX, RESERVED (DEREG alone is 278 MB for a history the tools do not show; say that in `gaps`).
4. Stage `stage/faa_registry/aircraft.jsonl.gz`: every MASTER row (319,771) with fields `n_number, serial, mfr, model, type_aircraft, type_engine, class` (jet / turboprop / piston / rotorcraft / other, from the rules above), `engine_mfr, engine_model, thrust_lbf` (null when 0 or blank), `year_mfr, registrant_type, name, street, city, state, zip5, country, status_code, cert_issue_date, expiration_date, mode_s_hex, fractional, seats, mtow_class, family` (see 8) and `other_names` only when registrant_type is not 1. For registrant_type 1 set `street` and `other_names` to null.
5. Stage `owners.jsonl.gz`: group status-V rows with registrant_type != 1 by (normalised name, state); fields `name` (most common published form), `state`, `registrant_type`, `aircraft` (total), `jets`, `turboprops`, `pistons`, `rotorcraft`, `other`, `first_cert_date_min` optional. Optionally add a second owners table including individuals as counts only is NOT allowed in web; keep individuals out of owners entirely (aggregate them into an "individuals" total row with name null if needed for context).
6. Stage `models.jsonl.gz`: counts by (mfr, model, class) for status V, plus `family` when the regex below matches.
7. Web file `web/faa_registry.json` (<= 2 MB): contract header fields plus
   - `cols` = [name, state, registrant_type, aircraft, jets, turboprops, pistons, rotorcraft, top_models] and `rows` = top 300 owners ranked by jets+turboprops (status V, registrant_type != 1, name not blank); `top_models` = up to 3 "model x count" strings or leave it out to stay small.
   - A second block `families` (allowed in the same file as an extra key, keep the contract header keys): `[{"family","models":[{"model","count"}],"total"}]` with US-registered status-V counts for A320 family, 737 family, E-Jets, CRJ, ATR, Dash 8 (optionally A220), `note` stating they are US-register counts only.
   - `note` must state: rule (top 300 by jets+turboprops, status V), trustees are registrants not operators, individuals excluded.
8. Family regexes on `ACFTREF.MODEL` (case-insensitive, after strip), status V, class jet/turboprop:
   - A320 family: `^A3(18|19|20|21)-`
   - 737 family: `^737-` (MFR contains BOEING)
   - E-Jets: `^(ERJ ?|EMB-?)1(70|75|90|95)-` plus `^E1(70|75|90|95)`
   - CRJ: `^CL-600-2(B19|C10|D15|D24|E25)`
   - ATR: `^(ATR|AEROSPATIALE.*ATR)` on model starting `ATR` (e.g. `ATR 72-212A`, `ATR42-500`)
   - Dash 8: `^DHC-?8`
   Print the matched distinct models per family into provenance `filters` or the run log so a human can eyeball them.
9. Provenance `data/public/provenance/faa_registry.json` per the contract: source URL + file, `retrieved` = run date, bytes, sha256, `source_as_of` = "2026-12-07" (zip member timestamps; re-read from `ZipInfo.date_time` of MASTER.txt at run time), licence text from above, refresh "daily 11:30 pm US Central", `filters`, tables with `rows_source`/`rows_kept` (aircraft 319,771 / 319,771; owners; models), fields dictionary, `keys` = ["n_number","serial","mode_s_hex","name","state","zip5"], `gaps`: ["no repair-station or air-agency certificate numbers in this dataset", "registrants that are trustees hide the beneficial lessor/operator", "deregistered history (DEREG) not staged", "US register only, not world fleet", "owners that opted out of publication under 49 USC 44114(b) are absent"].
10. Delete the raw ZIP when staging is done (contract rule). `ein` is not in the data; never store anything resembling one.
11. Acceptance checks: MASTER rows == 319,771 +/- daily drift; zero join misses on ACFTREF; web file < 2 MB and contains no registrant_type 1 names; spot-check that United/Delta/American/Southwest appear in the top 10 and FedEx variants merge.
