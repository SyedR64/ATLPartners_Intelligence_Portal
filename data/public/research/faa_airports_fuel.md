# faa_airports_fuel: FAA airports, fuel and operations (feeds SkyMark + Rampmaster)

Researched 2026-12-08. Sample pulls in `~/ATL/public-data-cache/raw/faa_airports_fuel/` (about 322 MB incl. extracted files; builder deletes after staging).

## Headline finding (changes the plan)
The 28-day NASR subscription does NOT carry based-aircraft counts or annual operations any more. In both the CSV
(`APT_BASE.csv`, 90 columns, none for ops/based) and the legacy `APT.txt` (fixed-width, the fields at columns 1005-1071 exist in
the layout but are blank in all 19,451 records, checked) these are empty. So **operations and based aircraft come from the FAA
Terminal Area Forecast (TAF)**, a second official FAA file. Join key is the FAA location id (`ARPT_ID` in NASR = `LOCID` in TAF).
Also: NASR has no FBO or fuel-provider names, no fuel prices; the only fuel facts are grades (`FUEL_TYPES`) and a contract-fuel flag.

## Sources (all current as of 2026-12-08)
| Use | URL | Format | Size | As-of |
|---|---|---|---|---|
| NASR 28-day cycle landing page (current = 2026-11-26, next 2026-12-24) | https://www.faa.gov/air_traffic/flight_info/aeronav/aero_data/NASR_Subscription/ and `.../NASR_Subscription/2026-11-26` | HTML | | |
| Airport CSVs (APT_BASE, APT_RWY, APT_RWY_END, APT_CON, APT_ATT, APT_ARS, APT_RMK + layout PDF + CSV_DATA_STRUCTURE.csv) | https://nfdc.faa.gov/webContent/28DaySub/extra/26_Nov_2026_APT_CSV.zip (pattern `extra/<dd>_<Mon>_<yyyy>_APT_CSV.zip`, built from the cycle date) | zip of CSV, UTF-8 with BOM, quoted | 8.5 MB zip, 46 MB unzipped, APT_BASE 9.9 MB | EFF_DATE 2026/11/26 |
| Legacy fixed-width APT.zip | https://nfdc.faa.gov/webContent/28DaySub/2026-11-26/APT.zip | 230 MB txt | 10 MB zip | FAA says TXT subscriber files end with 2026, so do not build on it |
| TAF 2025 (published 2026-03-20, page updated 2026-02-27) | https://taf.faa.gov/Downloads/APO100_TAF_Final_2025.zip (linked from https://www.faa.gov/data_research/aviation/taf) | zip of 5 XLSX (Airports, AirportsOperations 98 MB sheet xml, BasedAircraft, Enplanements, Tracon) | 15.7 MB | scenario 0 = actuals through FY2024, scenario 1 = forecast FY2025-FY2055 |
| CY2025 enplanements, all airports | https://www.faa.gov/airports/planning_capacity/passenger_allcargo_stats/passenger/arp-cy2025-all-enplanements.xlsx | XLSX, 1 sheet | 152 KB | CY2025 vs CY2024 |
| CY2025 commercial service enplanements | .../passenger/arp-cy2025-commercial-service-enplanements.xlsx | XLSX | 58 KB | CY2025 |
| CY2025 all-cargo airports (landed weight lbs) | .../passenger/ARP-CY2025-all-cargo-airports.xlsx | XLSX | 29 KB | CY2025 |

Notes on URLs: the old `faa.gov/airports/airport_safety/airportdata_5010` page is a 404 now. The ADIP portal
(https://adip.faa.gov/agis/public/) holds the 5010 forms with ops and based aircraft but it is a login/registration app with no
bulk download, so it is a gap, not a source. The TAF download link name is year-based (`..._TAF_Final_2025.zip`): the builder
should re-read https://www.faa.gov/data_research/aviation/taf for the current link each run. The enplanement file names are also
year-based (`arp-cy2025-...`); CY2026 will not appear until about late 2027.

SHA-256 (sample files): APT_CSV.zip eef99c93e896073f2f8634232346de44ff833cc0a5113ca89cae15daab5a854b; TAF.zip
ff3b7048a56ef580fb33a307240c45bc42a189717c3c52b22005719508c2ae12; all-enplanements.xlsx
c4496b4071316b60585fe43a93a0ab05c55f71416c7c707cceb19e636e28fb35; all-cargo xlsx
61b3ade9f8d823fe334d1137463f076014a03bb9d60facc06d8c6f151e76e265. Bytes: 8,513,519 / 15,670,789 / 152,014 / 28,698.

## Terms / licence
No licence or terms-of-use statement appears on the NASR, TAF or passenger-stats pages (checked 2026-12-08), and the FAA web
policies page (https://www.faa.gov/web_policies) only lists disclaimer/linking/privacy policies. These are FAA (US federal)
works, openly downloadable without registration or a key; US federal government works are not copyrightable (17 U.S.C. 105).
Provenance `licence` text should say exactly that: "No licence text on the pages; US federal government work, free public download;
FAA disclaimer at https://www.faa.gov/web_policies". Do not claim a named open licence. The CSV readme (CSV_README.pdf in the zip)
says the data "is valid data and operationally usable" and that file structure may change with advance notice.

## Refresh cadence
- NASR: every 28 days (next 2026-12-24, then about 2027-01-21). TXT subscriber files end after 2026; CSV is the future format.
- TAF: annual, published about Feb-Mar (the "2025 TAF" came March 2026); FY2024 is the last actual year in it.
- Enplanements: annual by calendar year, released about autumn the following year (CY2025 is out by Dec 2026).

## Schema actually verified

### NASR `APT_BASE.csv` (19,451 rows, one per landing facility; 90 columns). Columns to use
`EFF_DATE` (cycle date, yyyy/mm/dd), `SITE_NO` (FAA site number e.g. "03640.*A"; a string, keep as is), `SITE_TYPE_CODE`
(A airport 13,012, H heliport 5,720, C seaplane base 563, U ultralight 108, G gliderport 36, B balloonport 12),
`STATE_CODE`, `ARPT_ID` (FAA ident, the TAF join key), `ICAO_ID` (e.g. KTEB, may be blank), `ARPT_NAME`, `CITY`,
`COUNTY_NAME`, `OWNERSHIP_TYPE_CODE` (PU publicly owned, PR privately owned, MA/MR/MN Air Force/Army/Navy),
`FACILITY_USE_CODE` (PU open to public 5,156, PR private 14,295), `ARPT_STATUS` (O operational), `LAT_DECIMAL`, `LONG_DECIMAL`
(decimal degrees, NAD83), `ELEV`, `FUEL_TYPES` (comma list, e.g. `100LL,A`; blank if none; 15,574 rows blank),
`CONTR_FUEL_AVBL` (Y/N/blank, tiny coverage: 6 jet-fuel airports), `OTHER_SERVICES` (comma codes e.g. AFRT, AMB, AVNCS, BCHGR, CARGO,
CHTR, INSTR, RNTL, SALES, SURV), `AIRFRAME_REPAIR_SER_CODE`, `PWR_PLANT_REPAIR_SER`, `TWR_TYPE_CODE` (NON-ATCT, ATCT, ATCT-TRACON, ...),
`FAR_139_TYPE_CODE` (Part 139 class e.g. "IV A"), `LAST_INSPECTION` (yyyy/mm/dd, last 5010 physical inspection), `LAST_INFO_RESPONSE`,
`ACTIVATION_DATE`, `LNDG_FEE_FLAG`, `MEDICAL_USE_FLAG`, `ACREAGE`, `CTA`, `CUST_FLAG` (customs).
Fuel codes (from the layout): 100LL/100/80/100R/G100UL/UL91/UL94/MOGAS are piston; **jet = A, A+, A++, A++10 (Jet A), A1, A1+ (Jet A-1), B, B+ (Jet B), J (jet, type unknown)**; J4/J5/J8/J8+10 are military JP grades (J8 17 rows, J5 8, J8+10 1 in this cycle; keep them out of the "sells jet fuel" rule but record a `military_jet` flag). H is hydrogen.
Not present: based aircraft, annual operations, FBO names/operators, prices, fuel-farm or truck data.

Other NASR tables worth keeping small: `APT_RWY.csv` (runway length/width/surface/weight capacity: useful to say whether jets can use the field), `APT_CON.csv`
(airport manager/owner contacts: these are people, so do NOT use except possibly owner organisation names; not for web files).

### TAF (`AirportsOperations.xlsx`, `BasedAircraft.xlsx`, `Enplanements.xlsx`, `Airports.xlsx`)
Sheets are XLSX with `inlineStr` cells and the `x:` namespace prefix (no sharedStrings), so a stdlib `zipfile` + `iterparse` reader that
handles `t="inlineStr"` is required (AirportsOperations sheet XML is 98 MB unzipped, stream it). LOCID values carry trailing spaces: strip. Airports.xlsx names carry long space padding.
- `AirportsOperations`: `locid, scenario, ayear, itn_Ac, itn_at, itn_ga, itn_mil, loc_ga, loc_mil, tot_overs`. itn_Ac = itinerant air carrier, itn_at = air taxi and commuter, itn_ga = itinerant general aviation, itn_mil = itinerant military, loc_ga / loc_mil = local general aviation / military. `tot_overs` is TRACON overflight counts, NOT airport operations (exclude from totals). Annual operations = itn_Ac + itn_at + itn_ga + itn_mil + loc_ga + loc_mil. 3,383 airports; FY2024 actuals exist for 3,319.
- `BasedAircraft`: `locid, scenario, ayear, single, jet, multi, helo, other` (based aircraft by type; total = sum). FY2024 actuals present.
- `Enplanements` (TAF version): `locid, scenario, ayear, aac, aat, commuter, us_flag, frgn_flag`. Prefer the CY2025 FAA file below for the headline number.
- `Airports`: `LOCID, REGION, APORT_NAME, CITY, STATE, SITE, NASPNO, LATITUDE, LONGITUDE, FAC_CLASS, FAC_LEVEL, ATCT_FLAG, PUBLISHED, SER_VOL, HUB_SIZE (0 non-hub/other, 1..3 = L/M/S as FAA code?), ...`. Do not rely on HUB_SIZE coding; take hub class from the enplanements file.
- `ayear` is a federal fiscal year (Oct-Sep). `scenario` 0 = historical actual, 1 = forecast. Use scenario 0 and the latest ayear (2024 in this release). Ops are TAF estimates for non-towered fields (often derived from 5010 counts), so label them "FAA TAF FY2024".

### CY2025 enplanements (`arp-cy2025-all-enplanements.xlsx`, sheet1, header row 1)
Columns: `Rank, RO (FAA region), ST, Locid, City, Airport Name, S/L (service level: P primary, CS commercial service non-primary, GA/other), Hub (L large, M medium, S small, N nonhub; blank for non-primary), CY 25 Enplanements, CY 24 Enplanements, % Change`. 1,676 airport rows + 6 footer rows (footer rows have a non-airport value in Locid, e.g. "30","35","79","258","114","1160"; drop rows whose Rank/Locid are not an airport id). Hub counts in file: L 30, M 35, S 79, N 258. Cargo file: `Rank, RO, ADO, ST, Locid, Airport Name, City, Svc Lvl, Hub, 2025 Landed Weight (lbs.), 2024 Landed Weight (lbs.), % Change` (155 airports).

## Sample (business records, no individuals)
Sample files: `~/ATL/public-data-cache/raw/faa_airports_fuel/sample/{APT_BASE_head.csv, TAF_AirportsOperations_head.csv, CY2025_all_enplanements_head.csv}`.
Joined rows from the real files (FY2024 TAF actuals, ops = sum of six categories; hub from CY2025 file):
| ident | airport | city, st | use/own | fuel types | ops FY24 | based FY24 (single/jet/multi/helo/other) | hub | last 5010 insp. | services |
|---|---|---|---|---|---|---|---|---|---|
| ATL | HARTSFIELD/JACKSON ATLANTA INTL | ATLANTA, GA | PU/PU | 100,100LL,A | 791,067 | 0/0/0/3/0 | L | 2026/03/13 | AMB,CARGO,CHTR |
| ORD | CHICAGO O'HARE INTL | CHICAGO, IL | PU/PU | 100LL,A | 757,750 | 0 | L | 2025/07/18 | |
| LAS | HARRY REID INTL | LAS VEGAS, NV | PU/PU | 100,100LL,A1+ | 613,675 | 2/138/3/45/0 | L | 2024/03/25 | AFRT,AMB,AVNCS,CARGO,CHTR,INSTR,RNTL,SALES,SURV |
| TEB | TETERBORO | TETERBORO, NJ | PU/PU | 100LL,A | 175,461 (air carrier 65, air taxi 99,527, itinerant GA 75,420, mil 449) | 5/111/2/5/0 | none (not a commercial-service field) | 2025/10/28 | AVNCS,CARGO,CHTR,SALES |
| VNY | VAN NUYS | VAN NUYS, CA | PU/PU | 100LL,A,UL94 | not extracted in the sample (builder computes) | not extracted | none | 2025/10/15 | AMB,AVNCS,CHTR,INSTR,RNTL,SALES,SURV |
| BFZ | ALBERTVILLE RGNL/THOMAS J BRUMLIK FLD | ALBERTVILLE, AL | PU/PU | 100LL,A+ | null (not in TAF) | null | none | 2026/07/16 | INSTR,RNTL |
(Caution: ATL/ORD/DFW/DEN show 0 based aircraft because TAF counts only GA based aircraft there; that is a published zero, keep it.)

Verified counts in the sample (builder must reproduce): NASR rows 19,451; use=PU airports (site type A) 4,867 of 5,156 PU facilities
(the rest are heliports/seaplane bases etc.); of those 4,867, 3,254 list any fuel and **2,307 list a jet grade** (A/A+/A++/A++10/A1/A1+/B/B+/J);
of those 2,307, **2,165 have TAF FY2024 ops** (142 are not in the TAF, mostly small non-NPIAS fields, e.g. BFZ, DGL, A20) and 1,219 appear in the CY2025 enplanements file; 4 have a TAF row with 0 ops.

## Pitfalls
1. Ops and based aircraft are not in NASR (see headline). Do not read APT.txt hoping for them; they are blank.
2. TAF LOCID has trailing spaces; strip both sides before joining. A few NASR idents are numeric-letter (e.g. 1O3) and match as strings only.
3. TAF ops are FY2024 estimates (not a count of fuel gallons). Never call them gallons; if the tool wants a fuel proxy, derive a clearly named `*_est` and explain it in provenance, or leave the column to the model data.
4. `FUEL_TYPES` is "fuel available for public use": it does not say who sells it, how many FBOs, or whether self-serve. No FBO names exist in this dataset. SkyMark/Rampmaster's `fueling_provider` therefore cannot be filled from FAA data: put it in `gaps` (a commercial or per-airport source such as AirNav would be needed; AirNav terms forbid scraping, not tried).
5. Hub class: use the enplanement file (L/M/S/N). For fields not in that file the hub is null, not "non-hub". Compare with the model page's `classifyHub` which uses CY2023 NPIAS designations; mark ours CY2025.
6. XLSX parsing: stdlib only. The TAF files use `inlineStr` with an `x:` prefix. AirportsOperations is large: parse with `iterparse` and keep only scenario 0 and the latest ayear (about 3,300 rows).
7. NASR CSV has a UTF-8 BOM (`utf-8-sig`) and every field quoted. `EFF_DATE` is yyyy/mm/dd. Dates in LAST_INSPECTION are yyyy/mm/dd too.
8. The enplanement XLSX has 6 footer rows with non-airport keys; filter by `Locid` being 3-4 alphanumerics and Rank numeric.
9. Persons: `APT_CON.csv` lists managers/owners by person name and phone; keep those out of everything. `APT_BASE` itself has FSS phone numbers only, drop them.
10. The NASR CSV zip name embeds the cycle date: `26_Nov_2026_APT_CSV.zip`. The builder should read the NASR landing page (or compute cycle dates from the 2026-11-26 anchor + 28 days) and fall back to the previous cycle if the new one 404s. The server returned a 503 to a HEAD request but 200 to GET, so use GET.
11. Disk: everything here is under 400 MB raw; delete the 230 MB `APT.txt` (not needed) and the xlsx after staging.

## Build plan for the builder (`data/public/fetch/faa_airports_fuel.py`, python 3.9 stdlib only)
1. Read NASR landing page, take the current cycle date, download `extra/<dd>_<Mon>_<yyyy>_APT_CSV.zip`; unzip `APT_BASE.csv`, `APT_RWY.csv` (optional: longest runway length ft + surface), and `APT_CSV_DATA_STRUCTURE.csv` into the raw cache. Record url, bytes, sha256, `source_as_of` = EFF_DATE.
2. Read https://www.faa.gov/data_research/aviation/taf for the TAF zip link; download; stream `AirportsOperations.xlsx` and `BasedAircraft.xlsx` with an inlineStr-aware `iterparse` reader (the 30-line reader used here handles `t="inlineStr"`, `t="s"` and numbers). Keep scenario 0, latest ayear per locid. Read https://www.faa.gov/airports/planning_capacity/passenger_allcargo_stats/passenger for the `arp-cyYYYY-all-enplanements.xlsx` and `ARP-CYYYYY-all-cargo-airports.xlsx` links; download; parse.
3. Table `airports` (stage jsonl.gz): all NASR rows with FACILITY_USE_CODE=PU, SITE_TYPE_CODE=A, ARPT_STATUS=O and any non-blank FUEL_TYPES or any TAF ops (task wording: "all public-use US airports with any fuel or operations"; about 3,300-3,700 rows). Fields: `faa_id, icao_id, site_no, name, city, state, county, lat, lon, ownership, use, status, elev_ft, fuel_types (list), sells_jet_a (bool), jet_grades (list), military_jet (bool), contract_fuel (Y/N/null), services (list), tower_type, far139_class, last_inspection, last_info_response, ops_air_carrier, ops_air_taxi, ops_ga_itinerant, ops_mil_itinerant, ops_ga_local, ops_mil_local, ops_total, ops_year ("FY2024"), ops_source ("FAA TAF 2025"), based_single, based_jet, based_multi, based_helo, based_other, based_total, longest_runway_ft, hub (L/M/S/N or null), enplanements_cy25, enplanements_cy24, cargo_landed_lbs_cy25, uei/cage/dot null (not published)`. Missing ops/based = null, never 0 (a published 0 stays 0).
4. Table `enplanements`: every airport row from the CY2025 all-enplanements file (locid, city, state, name, service level, hub, cy25, cy24, pct change) plus cargo landed weight where present.
5. Web file `data/public/web/faa_airports_fuel.json`: **rule: public-use, operational airports whose NASR FUEL_TYPES lists a jet grade (A, A+, A++, A++10, A1, A1+, B, B+, J), ranked by FY2024 TAF total operations descending, airports with no TAF ops after the ranked ones (ordered by state then name)**. 2,307 rows fit well under 2 MB with short columns (about 200 bytes a row, roughly 450 KB), so keep all of them rather than a top N. cols suggestion: `faa_id, icao, name, city, state, lat, lon, jet_grades, other_fuel, ops_total, ops_ga, ops_air_taxi, ops_air_carrier, ops_mil, based_total, based_jet, hub, enpl_cy25, tower, rwy_ft, last_5010_insp, services`. `note` must state the rule, "ops = FAA TAF FY2024 actuals (sum of six categories), not NASR (NASR no longer publishes them)", fuel = grades listed for public use, no provider or price data.
6. Provenance: list all four downloaded files with url, retrieved 2026-12-08 (or run date), bytes, sha256, source_as_of (NASR EFF_DATE 2026/11/26; TAF "FY2025-FY2055, actuals to FY2024, published 2026-03-20"; enplanements CY2025). Filters in plain English as in step 3 and the jet rule above. Row counts to expect (this cycle): rows_source 19,451; PU airports with status O and jet fuel about 2,307 (re-check status filter); TAF FY2024 matches 2,165; enplanement joins 1,219.
7. `keys`: faa_id (LOCID), icao_id, site_no, name, city/state, lat/lon. NASR/TAF carry no UEI, CAGE, DOT number or FAA repair-station certificate, so SkyMark/Rampmaster entity matching to operators/FBOs must join on name or location later.
8. `gaps` to record: no FBO or fuel-provider names, no fuel price, no fuel volume (gallons) in any FAA file; based aircraft/ops not in NASR (TAF substitutes, FY2024, estimates for many non-towered fields); 142 jet-fuel airports not in TAF so ops null; ADIP (5010 forms, has ops/based) needs a login so not used; TAF is annual so ops lag by 1-2 years.
9. Do not add the `APT_CON` person names. Ownership organisation names (e.g. "CITY OF ABBEVILLE") are business/government entities, allowed in the stage table only if wanted, never needed for the web file.

## Sample-pull check
Columns needed all exist and were read from real files on 2026-12-08: APT_BASE (ARPT_ID, ARPT_NAME, CITY, STATE_CODE, LAT_DECIMAL, LONG_DECIMAL, FUEL_TYPES, FACILITY_USE_CODE, OWNERSHIP_TYPE_CODE, LAST_INSPECTION, TWR_TYPE_CODE, OTHER_SERVICES, CONTR_FUEL_AVBL); TAF AirportsOperations / BasedAircraft; CY2025 enplanements and cargo. Annual operations and based-aircraft are NOT in NASR (verified blank in APT.txt and absent from the CSV) and come from the TAF.
