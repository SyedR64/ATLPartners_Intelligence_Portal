# faa_repair_stations: research note (researcher pass, 2026-12-08)

Feeds: Aero Accessories (Part 145 MRO acquisition targets). Replaces the illustrative 150-target list as the target universe.

## Verdict
The data is real, current and free, but the official export can only be obtained through a real browser session.
There is no scriptable download URL any more. A builder script written in plain Python3.9 stdlib cannot fetch it
(Akamai returns "Access Denied" to curl/urllib). The builder must be a two-step job: (1) get the crosstab file into
`~/ATL/public-data-cache/raw/faa_repair_stations/` with a browser, (2) a stdlib script normalises it. See "Build plan".

## Source (current, verified 2026-12-08)
- Official page: https://www.faa.gov/av-info/facility-dashboard ("AVInfo Find a Facility Dashboard", page last updated 2026-08-11).
  It embeds a Tableau workbook on the DOT server: https://explore.dot.gov/t/FAA/views/AV-Info_FindAFacility/FindaLocation
  (workbook `AV-Info_FindAFacility`, site `FAA`; sheets `FindaLocation`, `ContactInformation`, `Download`).
- The old bulk path (`av-info.faa.gov/dd_mainlevel.asp`, `dd_sublevel.asp?Folder=\RepairStations`, `repair.zip` tab-delimited files)
  returns HTTP 503 today (checked twice). The FAA data-downloads page (https://www.faa.gov/data_research/aviation_data_statistics/data_downloads)
  now points "Pilot Schools and Repair Stations" at the dashboard. Treat repair.zip as retired. A 2026 third-party write-up
  (jaymountconsulting.com/data-sources/faa-repair-station-search, checked 7 Oct 2026) says the same.
- Dashboard banner on 2026-12-08: "5,096 REPAIR STATION LOCATIONS", "Data updated 12/7/2026" (whole-file snapshot, includes foreign stations).
  A third party counted 5,072 on the 10/5/2026 snapshot, so the count drifts by tens between snapshots.
- Not usable: `explore.dot.gov/...FindaLocation.csv` and plain curl of the view both return Akamai "Access Denied" (HTTP 403).
  Do NOT try to spoof a browser User-Agent or script the Tableau vizql endpoints; that is bot-detection bypass and out of bounds.
  No API key is involved.

## How the export works (what I actually did)
1. Open `https://explore.dot.gov/t/FAA/views/AV-Info_FindAFacility/Download` in a normal browser (no login; guest).
   Click the refresh icon in the bottom toolbar if the table is empty or "Download Crosstab" is greyed.
2. Click "Download Crosstab". Dialog offers two sheets:
   - "Contacts (Download)"
   - "Repair Station Contacts with Ratings (Download)"   <- the one needed (has the rating columns)
   and a format: Excel or CSV. Pick CSV.
3. Result: one row per certificated station, header + ~5,096 rows (despite the "CSV" label the content is TAB-delimited text,
   a Tableau crosstab; open it as tab-separated, probably UTF-16 or UTF-8 with BOM: sniff the encoding, do not assume).
   Observed fact: the very first attempt through the embedded URL (`...?:embed=y`) gave a dialog "Access Denied: You don't have
   permission to download this dashboard"; loading the same view without `:embed=y` (the Tableau guest redirect) allowed the
   export. The export request returned HTTP 200 and the file body began as shown below.
4. The Browser pane I used does not save downloads to disk, so the full file is NOT in the cache. I captured the response
   header + first ~35 rows through the pane's network inspector (about 6 KB), and saved the business columns of 10 rows as the sample.

## Schema: real column names of "Repair Station Contacts with Ratings (Download)" (28 headed columns, tab-separated)
Saved at `~/ATL/public-data-cache/raw/faa_repair_stations/sample/crosstab_columns.txt`.

| # | Column (exact header) | Meaning / observed values | Maps to |
|---|---|---|---|
| 1 | `Agency Name` | legal name, upper case | `name` |
| 2 | `DSGN_CODE` | 4-char FAA designator (e.g. `1OVR`) | `faa_designator` |
| 3 | `DBA` | free text, usually starts "DBA " (also "DBA NONE", and quoted multi-line values exist) | `dba` (strip leading "DBA ", drop "NONE") |
| 4 | `Cert_No` | 8-char certificate number = designator + 3 digits + letter (e.g. `1OVR169C`); unique key | `faa_cert` |
| 5-7 | `Address Line 1/2/3` | street, suite, extra; some truncated at ~36 chars | `street` (join 1+2) |
| 8 | `City` | | `city` |
| 9 | `State/Province` | US: 2-letter. Foreign: foreign code (`ENG`, `RO`) or blank | `state` (US only) |
| 10 | `Country ` | note TRAILING SPACE in header. "UNITED STATES", "UNITED KINGDOM", ... | `country` |
| 11 | `Postal Code` | US usually 5 digits, a few blank; foreign free format | `zip5` (US only, left-pad 4-digit, take first 5) |
| 12-13 | `Agency Phone Number`, `Agency Email` | business contact, often blank | not for web file |
| 14-16 | `Accountable Manager`, `... Phone Number`, `... Email` | NAMED INDIVIDUAL | NEVER store (contract rule) |
| 17-19 | `Liaison`, `Liaison Phone Number`, `Liaison Email` | NAMED INDIVIDUAL | NEVER store |
| 20 | `Rating - Accessory` | `Class 1`, `Class 2`, `Class 3`, `Limited`, comma-joined, blank = none | `r_accessory` |
| 21 | `Rating - Airframe` | `Class 1..4`, `Limited` | `r_airframe` |
| 22 | `Rating - Instrument` | `Class 1..4`, `Limited` | `r_instrument` |
| 23 | `Rating - Limited` | specialities: `Equipment`, `Landing Gear`, `LandingGear`, `NonDestructiveTst`, `SpecializedService`, `AircraftFabric`, `Floats`, `RotorBlades` | `r_limited` |
| 24 | `Rating - Powerplant` | `Class 1..3`, `Limited` | `r_powerplant` |
| 25 | `Rating - Propeller` | `Class 1`, `Class 2`, `Limited`, but also bare `1, 2, Limited` variant | `r_propeller` |
| 26 | `Rating - Radio` | `Class 1..3`, `Limited` | `r_radio` |
| 27 | `Bilateral Agreements` | `EASA`, `United Kingdom`, `TCCA (Canada)`, `Brazil`, `Singapore`, comma-joined | `bilateral` |
| 28 | `Update_Date` | snapshot date, `12/7/2026` (m/d/yyyy) | `source_as_of` |
Quirk: many rows carry one extra unheaded 29th field (repeats the agency email). Parse by header position, ignore extras.

Not in the file: certificate issue date, FSDO/office, lat/lon, operations specs/capability list, headcount, revenue, parent company, or any
"active/inactive" flag (the list is current certificates only). So `cert_date` and `fsdo` are null for every row; say so in provenance gaps.

## Sample (business columns only, no individuals). File: `.../sample/crosstab_business_rows_sample.tsv`
| faa_cert | name | city, st zip | accessory | airframe | instrument | limited | powerplant | propeller | radio | bilateral |
|---|---|---|---|---|---|---|---|---|---|---|
| 1OVR169C | 1 VISION AVIATION, PLLC (DBA 1 VISION AVIATION) | SIOUX CITY, IA 51111 | Limited | Limited | Limited | | Limited | | Limited | TCCA (Canada) |
| 63DR713B | 3 D TECH INC | BERLIN, CT 06037 | Limited | Limited | | | Limited | | | |
| LD2R974K | 3M COMPANY | ST. PAUL, MN 55107 | Limited | Limited | Limited | | Limited | | Limited | |
| 360R933D | 360 AEROSPACE, LLC (DBA SATTO REPAIR CENTER USA) | MIAMI, FL 33122 | Limited | | | | | | | EASA |
| 5AXR435B | A PLUS AVIONICS CORP. | VAN NUYS, CA 91406 | | Limited | Limited | | | | Limited | |
| 79AR239B | A PROFESSIONAL AVIATION SERVICES CORP. | MIAMI, FL 33147 | Class 1, 2, 3 | Class 1-4, Limited | Limited | Landing Gear, NonDestructiveTst | | | Limited | EASA, United Kingdom |
| A0YR197L | A SYSTEM HYDRAULICS INC | MIAMI, FL 33166 | Class 1, Class 2 | | | | | | | EASA |
| AF4R048M | A. C. PROPELLER SERVICE INC | SEATTLE, WA 98108 | Limited | | | NonDestructiveTst | | 1, 2, Limited | | |
| V09R778Y | AAI AERO INC (DBA NONE) | DAPHNE, AL 36526 | Class 1, 2, 3 | | Class 1, 2, 4 | | | | | EASA, United Kingdom |
| LH6Y959J | 2EXCEL ENGINEERING LIMITED | LASHAM, ENG (GU34 5SP), UNITED KINGDOM | Limited | Limited | | NonDestructiveTst | | | | |

## Counts (secondary sources, to sanity-check the build)
About 5,096 total on 2026-12-08. Roughly 4,000 US and about 1,076 foreign (about 75 countries) per jaymountconsulting.com. Largest US states
about FL 641, CA 519, TX 401. These are third-party figures; the builder must report its own counts from the file.

## Terms / licence
- The dashboard and the faa.gov pages carry no explicit data licence statement that I could find (the faa.gov web-policies page has no
  reuse clause). The data is a US federal agency work, free, no login and no API key. Treat as public domain US-government data
  (17 U.S.C. 105) and cite as "FAA AVInfo Find a Facility dashboard, https://www.faa.gov/av-info/facility-dashboard". Write that in provenance
  `licence` verbatim as "No explicit licence published; US federal government work (public domain, 17 U.S.C. 105); see https://www.faa.gov/web_policies".
- Do not republish named individuals (Accountable Manager, Liaison) or their emails/phones. Contract rule: drop columns 14-19 at read time.
- explore.dot.gov robots.txt is Akamai-protected and gave no readable result; faa.gov robots.txt does not mention the dashboard. No automated crawling is
  needed or proposed: one manual export per refresh.

## Refresh cadence
The dashboard shows a single `Data updated` date (12/7/2026 today; the 10/5 and 10/26 snapshots seen elsewhere imply roughly weekly to monthly).
Plan for a monthly pull; record `Update_Date` as `source_as_of`.

## Size
5,096 rows x 28 columns. Estimated file about 2 to 3 MB (tab text; about 6 KB for 35 rows). Raw is trivial against the 3 GB cap.

## Geocoding (allowed by contract)
Source has no lat/lon. Use the US Census ZCTA gazetteer (public domain), downloaded and checked in the sample dir:
- https://www2.census.gov/geo/docs/maps-data/data/gazetteer/2025_Gazetteer/2025_Gaz_zcta_national.zip (952,026 bytes, Last-Modified 2025-09-10,
  sha256 51516a4283bab5cd2376eec75609ddc4b363a18297e8adeeaac7b03cf7c84dbe)
- Inner file `2025_Gaz_zcta_national.txt`, pipe-delimited, 33,791 data rows. Columns: `GEOID|GEOIDFQ|ALAND|AWATER|ALAND_SQMI|AWATER_SQMI|INTPTLAT|INTPTLONG`.
  Join `zip5` = `GEOID`; `lat=INTPTLAT`, `lon=INTPTLONG`; set `geo_precision = "zip"`.
- Pitfall: ZCTA is not exactly USPS ZIP. PO-box, unique-ZIP and brand-new ZIPs may not match; leave lat/lon null for those and count them. Foreign stations: no geocode, null.

## Derived flag: accessory/component capability (`accessory_capable`)
Defined by the task and explained in `note`:
`accessory_capable = true` if ANY of these is non-blank: `Rating - Accessory` (Class 1, 2 or 3; "Limited" also counts but is recorded as `accessory_basis="limited"`),
`Rating - Instrument`, `Rating - Propeller`, `Rating - Radio`. Otherwise false.
Also emit `accessory_basis` (a short string listing which of accessory/instrument/propeller/radio matched) and keep the raw rating strings.
Meaning of ratings (14 CFR 145.59): Accessory classes 1-3 = mechanical, electrical, electronic accessories by size/type; Instrument 1-4;
Radio 1-3; Propeller 1-2; "Limited" = restricted to a named article/make. State in `note` that a rating says what the station is certificated for, not capacity or revenue.
Note `Rating - Propeller` has a bare "1, 2, Limited" spelling variant: normalise by prefixing "Class " to bare digits.

## Pitfalls
- Full download is browser-only; guest embed link may show "Access Denied" on download, the non-embedded view worked. Grey button: use refresh.
- Header `Country ` has a trailing space; DBA field may contain quoted embedded newlines (use csv module with delimiter="\t", newline="" and quoting handling, not split on lines).
- Rows with an extra trailing field; ignore beyond header width.
- Encoding unknown for the saved file (Tableau crosstab CSV is often UTF-16 LE with BOM). Detect by BOM, fall back to utf-8-sig.
- Non-ASCII names exist (e.g. "SÉRGIO SOUSA" in contact fields), so do not force ASCII.
- US `State/Province` is a 2-letter code but foreign provinces also appear (`ENG`, `RO`); only accept 2-letter when Country is UNITED STATES. Territories (PR, GU, VI) come as UNITED STATES or their own country: check the sample of the full file.
- Address Line 1 is truncated at about 36 characters on some rows. Keep as published.
- Names are not unique across sites; `faa_cert` is. Multi-site groups appear as separate certificates (no parent field).
- Some US rows have blank zip5; geo null for them.
- "Limited" accessory rating is very common (small shops) and is a weaker signal than Class 1-3; expose both.
- Phones and emails: agency phone only is a business fact, but contract wants minimal fields; omit from the web file and keep only in stage if useful.

## Build plan for the builder (`data/public/fetch/faa_repair_stations.py`)
1. Raw acquisition (cannot be done by the script). Provide an `--input PATH` argument. The raw file is produced by the browser steps above and saved as
   `~/ATL/public-data-cache/raw/faa_repair_stations/repair_station_contacts_with_ratings.csv`. Ways to get it:
   a) ask Syed or a person to click through the 3 steps (about 1 minute; this is the reliable path), or
   b) a builder with a browser tool can run the same clicks in the Browser pane, but the pane did not save the download, so use option (a)
      unless the builder has a browser that writes downloads to disk (claude-in-chrome or a normal Chrome profile saves to ~/Downloads; then move the file).
   If the file is absent the script must exit with a clear message and write nothing (never fabricate rows).
2. Also fetch the ZCTA gazetteer with urllib (plain UA "ATL-public-data/1.0"), keep zip+txt in raw, compute sha256 for provenance.
3. Parse: sniff BOM (utf-16 / utf-8-sig), `csv.reader(delimiter="\t")`, header row mapping by name (strip header whitespace), skip blank lines,
   ignore columns beyond the header, require `Cert_No` non-empty; de-duplicate on `faa_cert` and count dupes.
4. Normalise per the schema table. Drop Accountable Manager and Liaison columns immediately (do not hold in memory, do not write to stage).
   `state` only for UNITED STATES; `zip5` first 5 digits for US; `country` title-cased from source; `dba` cleaned.
5. Stage: `~/ATL/public-data-cache/stage/faa_repair_stations/stations.jsonl.gz` with fields
   `faa_cert, faa_designator, name, dba, street, city, state, zip5, country, lat, lon, geo_precision, r_accessory, r_airframe, r_instrument, r_limited,
   r_powerplant, r_propeller, r_radio, bilateral, accessory_capable, accessory_basis, cert_date(null), fsdo(null), source_as_of`.
6. Web file `data/public/web/faa_repair_stations.json`: US stations only (country == United States), all about 4,000 rows, compact array rows
   `[faa_cert, name, dba, city, state, zip5, lat, lon, accessory, airframe, instrument, limited, powerplant, propeller, radio, accessory_capable]`
   (drop street unless it fits; estimate about 120 bytes/row, so about 0.5 MB, under the 2 MB cap; if over, drop dba then street). `note` states the
   accessory_capable rule, that lat/lon are ZIP centroids (`geo_precision` zip), that ratings are as published, and that cert date/FSDO are not published.
7. Provenance `data/public/provenance/faa_repair_stations.json`: sources = the dashboard URL (file = the crosstab name, retrieved date, bytes, sha256, source_as_of = Update_Date)
   plus the Census gazetteer (url, bytes, sha256, source_as_of 2025-09-10); licence text above; refresh "weekly to monthly snapshot; plan monthly";
   keys `["faa_cert","name","address","zip5"]`; gaps: no scriptable bulk download (browser-only export), no cert date, no FSDO, no lat/lon in source,
   no headcount/revenue/parent, named individuals deliberately excluded, foreign stations not in web file, ZCTA non-matches have null geo.
8. Report counts: rows_source, US rows kept, foreign rows, with accessory_capable true/false, geo matched/unmatched, duplicates dropped.
9. Delete the raw crosstab file after staging (it contains named individuals).
