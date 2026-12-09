# fmcsa_census: FMCSA Company Census + operating authority (brokers)

Researched 2026-12-08. Feeds: Arrive Logistics (carrier universe, broker list). Sample files: `<cache>/raw/fmcsa_census/sample/`.

## Sources (all data.transportation.gov, publisher: FMCSA, no key needed for modest use)
| Role | Socrata id | Landing page | Notes |
|---|---|---|---|
| Carrier census | `az4n-8mr2` "Company Census File" | https://data.transportation.gov/d/az4n-8mr2 | ~4.54M rows (A 2,249,654; I 2,289,769; P 1,455), data_updated 2026-12-08 07:05Z. Daily. |
| Authority, current (Motus) | `inys-ebih` "Motus Carrier - All With History" | https://data.transportation.gov/d/inys-ebih | 219,598 rows only; one row per docket/operating authority (OA). Daily. Companion `nakq-58th` = daily-difference file (tiny; skip). |
| Authority, legacy | `6eyk-hxee` "Carrier - All With History" | https://data.transportation.gov/d/6eyk-hxee | 1.82M rows. FROZEN: description says "last refreshed on 05/14/2026 and will no longer be updated". |
| Authority history | `9mw4-x3tu` AuthHist (also frozen 05/14/2026); Motus equivalent `yu5v-wbh6` | | Not needed for stage. |

Data dictionaries (PDF attachments, downloaded to sample/): census `.../api/views/az4n-8mr2/files/05274d1b-8109-4409-a4ef-237e12f870c9?download=true` ("MCMIS Company Census Data Dictionary(Rev08)2026-01-23.pdf", 89 pages; text not extractable with stdlib, so census meanings below come from live value checks); Motus `.../api/views/nakq-58th/files/fdde335b-c3e5-401d-a484-aca88a8f63e8` (as of 5/18/2026, extracted OK); legacy `.../api/views/6eyk-hxee/files/cc83097f-ce48-43e6-8150-71093c3072c9`.

## Access
- SODA2: `https://data.transportation.gov/resource/<id>.json?$select=..&$where=..&$order=..&$limit=50000&$offset=..`. All columns are lowercase. Nearly every field is TEXT (including power_units, dot_number-as-text in some files).
- Unauthenticated calls get `{"message":"Too many requests"}` quickly (hit it after 2-3 calls inside a few seconds). Space calls >= 6 s apart and back off 10/20/30 s on that message. The needed pulls are only ~3-6 requests, so no token is needed. Do not create an app token.
- The `rows.csv?accessType=DOWNLOAD` endpoint answers 200 but with a Link header marking it deprecated/sunset (https://support.socrata.com/hc/en-us/articles/43491231777047 - behind a bot check, unreadable). Do not rely on it; use server-side filtered `/resource/` queries (SODA2 also carries a deprecation notice header: re-check if calls start failing).
- SoQL tips verified: `power_units::number >= 10` works (`to_number()` does not); `classdef like '%AUTHORIZED FOR HIRE%'` works; `$order=dot_number` for stable paging. `$limit` max 50,000.
- fmcsa.dot.gov and ai.fmcsa.dot.gov return HTTP 403 to scripts (Akamai). Do not try to bypass. FMCSA's monthly census zip on ai.fmcsa.dot.gov (SMS downloads) therefore could not be checked; the Socrata API is the route.

## Terms
- Socrata metadata: `license: null`; custom field `Rights: public`; Publisher FMCSA (the metadata lists an FMCSA data office contact). No licence text is published; it is a US federal government dataset flagged public. Provenance `licence` string to use: "data.transportation.gov dataset az4n-8mr2 (FMCSA); publisher rights field = 'public'; no licence restriction stated (federal government data)".
- SAFER (https://safer.fmcsa.dot.gov/CompanySnapshot.aspx): "available via an ad-hoc query (one carrier at a time) free of charge"; search by USDOT, MC/MX or name. Per carrier it shows identity, company size (power units, drivers, MCS-150 mileage), commodity/cargo, operation classification, safety rating, out-of-service inspection summary, crash counts. No bulk/scraping terms are stated on the page, but it is built for single lookups: do NOT scrape in bulk. The census file already carries the same size/cargo/rating fields. Use SAFER only as a deep-link per carrier: `https://safer.fmcsa.dot.gov/query.asp?searchtype=ANY&query_type=queryCarrierSnapshot&query_param=USDOT&query_string=<dot_number>` (format from memory of SAFER, unverified; link only, never fetch).

## Cadence
Census and Motus authority files: updated daily (Motus dictionary: "targeted to be updated daily by 9:30AM US Eastern"). Legacy authority: frozen. Plan a weekly or nightly rebuild; `source_as_of` = the dataset's `data_updated_at` (read from `https://data.transportation.gov/api/views/az4n-8mr2.json` field `rowsUpdatedAt`, epoch seconds; or catalog API `data_updated_at`).

## Schema: Company Census `az4n-8mr2` columns to use
| Column | Meaning / observed values |
|---|---|
| dot_number | USDOT number (unpadded in census). Key. |
| legal_name, dba_name | Business name as filed (sole proprietors file personal names: see pitfalls). |
| status_code | A active, I inactive, P pending (observed). |
| carrier_operation | A = interstate, C = intrastate non-hazmat, B = intrastate hazmat (counts 2.50M / 1.86M / 207; 186k null). |
| classdef | Semicolon list: AUTHORIZED FOR HIRE (2.03M alone), PRIVATE PROPERTY, EXEMPT FOR HIRE, PRIVATE PASSENGER..., OTHER-*, government. For-hire = contains "AUTHORIZED FOR HIRE". Private = PRIVATE PROPERTY w/o it. |
| business_org_desc | CORPORATION, PARTNERSHIP, etc. (only 708k populated). |
| docket1prefix/docket1/docket1_status_code (and 2, 3) | MC / FF / MX prefix and number, with status A/I. `mc_number` = prefix+number of the MC docket (docket1 MC for 1.75M rows). Census does not say broker vs carrier authority. |
| hm_ind | Y/N hazmat. |
| power_units, truck_units, bus_units, total_drivers, total_cdl | Fleet and driver counts, text. power_units is self-reported on MCS-150 and often junk (see pitfalls). |
| mcs150_date | YYYYMMDD of last MCS-150 filing. |
| mcs150_mileage, mcs150_mileage_year | Annual miles reported and the year (miles, text; 0 common). |
| phy_street, phy_city, phy_state, phy_zip, phy_country | Physical address. phy_zip may be ZIP+4 ("22310-1244"): keep first 5 as zip5. |
| add_date | YYYYMMDD record created. |
| safety_rating, safety_rating_date | S satisfactory (C conditional, U unsatisfactory by FMCSA convention; only S seen in sample). Only ~54k rows rated. |
| recordable_crash_rate | Present for ~920k rows. |
| crgo_genfreight, crgo_produce, crgo_coldfood, crgo_intermodal, crgo_metalsheet, crgo_motoveh, crgo_bldgmat, crgo_machlrg, crgo_grainfeed, ... (crgo_* family), crgo_cargoothr_desc | Cargo flags: value "X" when carried (null otherwise). Map to Arrive's van/reefer/flatbed: general freight + paper/beverages = van; coldfood/meat/produce = reefer; metalsheet/bldgmat/machlrg/logpole = flatbed. |
| carship | Shipper/carrier role codes, e.g. "C", "F;C", "C;B" (C carrier, F shipper-facility?, B broker per FMCSA codes; unverified: check dictionary p.~ before relying). |
| interstate_beyond_100_miles, interstate_within_100_miles, ... | Driver counts by operating radius. |
| undeliv_phy | Mail returned undeliverable flag. |
| phone, email_address, company_officer_1/2, cell_phone, fax | EXIST but personal/contact data: do NOT store officers; phone/email not needed (never surface). |
Many other columns (own*/trm*/trp* equipment counts, review_*, mcsip*, mail address) exist; ignore.

## Schema: Motus authority `inys-ebih` (current broker source)
docket_number (e.g. MC565515, or new 10-digit MC80955154), usdot_number (unpadded), op_auth_type ("Broker of Property (Except Household Goods)", "Broker of Household Goods", "Motor Carrier of Property (Except Household Goods)", "Enterprise Motor Carrier ...", "Freight Forwarder ...", "Emergency Temporary Authority"), op_auth_status (Active / Inactive / Pending / Withdrawn), min_cov_amount, bipd_file (BI&PD insurance on file; text like "1000000.00..."; dictionary says thousands for legacy: units ambiguous, keep raw and note), cargo_req, bond_req, cargo_file, bond_file, dba_name, legal_name, bus_street_po, bus_city, bus_state_code, bus_ctry_code, bus_zip_code, bus_telno, mail_* equivalents, bus_undeliverable_mail.
Active property brokers in Motus: 6,135 (+300 household goods), all with legal_name. In the daily-diff file `nakq-58th` many rows lack names; do not use it.

## Schema: legacy authority `6eyk-hxee`
docket_number (MC009153: 6-digit, zero padded to the "MC" prefix), dot_number (8-digit zero padded, e.g. "00107080"), common_stat / contract_stat / broker_stat (A active, I inactive, N none), *_app_pend, *_rev_pend, bipd_file, bond_file, legal_name, dba_name, bus_* address, bus_telno. Broker_stat counts: A 25,081; I 91,652; N 1,743,871.

## Findings that change the build
1. The legacy authority feed died 2026-05-14 (FMCSA moved to the Motus registration system). The new Motus file holds only 219,598 rows. Spot check: of 60 legacy active brokers (offset 5000 by dot), only 11 appear in Motus. So a broker list = union of (legacy broker_stat='A') and (Motus Active broker), with Motus taking precedence per usdot_number, and legacy-only rows labelled `authority_as_of` 2026-05-14 (they may since have lapsed). Report both counts in provenance `gaps`. Estimated ceiling ~25-30k brokers; unverified whether Motus will eventually carry all.
2. Brokers in both files can also hold carrier authority (common_stat A / Motor Carrier rows). Classify: `is_broker` = active broker authority; `is_carrier_authority` = active common/contract/motor carrier authority.
3. Carrier universe size (server-side filter, verified): active + interstate (A) + for-hire = 532,645; with power_units >= 10 = 45,435 (as of 2026-12-08). 
4. Legacy docket numbers are zero padded differently from Motus and the census: normalise `dot_number` with `str(int(x))` everywhere before joining, and `mc_number` to `MC` + digits without padding (e.g. MC009153 -> MC9153; keep Motus 10-digit MC as published).

## Sample (business records only; individuals omitted; from sample/census_sample_300.json, ordered by dot_number, filter below)
| dot | name | state | zip | power units | drivers | MCS-150 miles (yr) | MC | cargo | classdef |
|---|---|---|---|---|---|---|---|---|---|
| 198 | TRANSPORTATION SERVICES INC | MI | 48174 | 534 | 619 | 99,240,000 (2025) | MC147039 | general freight | AUTHORIZED FOR HIRE |
| 206 | C & K TRANSFER LLC | IA | 50112 | 12 | 7 | 880,000 (2025) | MC540568 | other: INTRASTATE HHG | AUTHORIZED FOR HIRE |
Large real carriers seen: FEDERAL EXPRESS CORPORATION (dot 86876, 138,481 PU, 129,131 drivers), UNITED PARCEL SERVICE INC (21800), J B HUNT TRANSPORT INC (80806, 25,280 PU / 24,116 drivers / 1.63B mi), XPO LOGISTICS FREIGHT INC (241829, PU 20,208 vs truck_units 10,104), FEDEX FREIGHT INC (239039), AMAZON LOGISTICS INC (2881058), WAL-MART TRANSPORTATION LLC (63585), SWIFT TRANSPORTATION COMPANY (54283). Broker rows (Motus, verified shape): DREAMLINER TRANSPORTATION SERVICES INC (dot 1001271, TN 37189, MC565515, Broker of Property, Active, BMC-84 bond Y); KREILKAMP TRUCKING INC (dot 100139, WI); BLACK HILLS TRUCKING LLC (dot 100351, WY).
Files: `census_sample_300.json` (300 rows), `census_sample_top5.json`, `big.json` (132 rows with PU>=3000), `legacy_broker_sample.json`, `motus_all_broker_sample.json`, `view_*.json` (column lists), dictionary PDFs.

## Pitfalls
- JUNK power_units: top of a raw descending sort is garbage (K&S TOWING 858,001 PU with 1 truck_unit; a carrier filed under a person's name ('FIRST LAST') with 599,996 PU and 8 drivers; many "x0,000/x,001" values with 1-8 drivers and 0 mileage). Never rank on raw power_units. Plausibility rule for the web top-500 (and a `pu_plausible` flag in stage): total_drivers >= 1 AND power_units <= 3 * total_drivers AND mcs150_mileage > 0 AND power_units <= 150,000. Checked by eye on the 132 big rows: keeps FedEx, UPS, JB Hunt, XPO, Amazon, Walmart, Swift, Nutrien; drops Valencia USA (40,000 PU / 1,502 drivers), DRIVERDO (25,011 / 5,709), K&S Towing, etc. Also note school-bus/passenger operators (First Student, Durham) have classdef AUTHORIZED FOR HIRE: exclude rows where bus_units > truck_units or crgo_passengers = X.
- XPO shows PU 20,208 = 2x truck_units: PU may double count tractors+trucks; keep as published, expose truck_units too.
- Sole proprietors file personal names as legal_name (e.g. owner-operators). Per contract: keep for stage matching only; web file excludes rows where business_org_desc is INDIVIDUAL or the name has no company suffix (INC, LLC, LP, CORP, CO, LTD, LLP, TRUCKING, TRANSPORT, EXPRESS, LOGISTICS, FREIGHT ...) is not reliable, so prefer `business_org_desc` in (CORPORATION, LIMITED LIABILITY COMPANY/LLC, PARTNERSHIP...) for the web top 500 (check actual codes in stage; only 708k rows populated, newer rows blank, so fallback to name suffix).
- Never store company_officer_1/2, phone, cell_phone, fax, email_address (contract: no personal data; ein never).
- mcs150_date can be years old (e.g. 2016): carry it as a freshness field; the portal shows "MCS-150 YYYY: NNN mi".
- All numbers are text; blank fields are absent from JSON; null them, never default to 0 (but mcs150_mileage "0" means filed-as-zero: treat 0 as null for the mileage signal).
- docket2 can equal docket1 (duplicate, seen RS-TRUCKIN). De-duplicate.
- Rate limiting (see Access). Two calls inside ~5 s triggers it.

## Build plan (data/public/fetch/fmcsa_census.py, python3.9 stdlib)
1. `fetch(params)` helper: urllib, User-Agent `ATL-public-data/1.0`, sleep 6 s between calls, on body containing "too-many-requests" sleep 10*n and retry (max 6).
2. Read `/api/views/az4n-8mr2.json` -> `rowsUpdatedAt` -> `source_as_of`. Record url, bytes, sha256 of each saved raw page in provenance `sources`.
3. Carriers: `$select=<column list above>` `$where=status_code='A' AND carrier_operation='A' AND classdef like '%AUTHORIZED FOR HIRE%' AND power_units::number >= 10` `$order=dot_number` `$limit=50000` (page until short page; ~1 page expected, 45.4k rows). Save raw JSON pages to `<cache>/raw/fmcsa_census/` (a few tens of MB).
4. Brokers: from `inys-ebih` `$where=op_auth_type like 'Broker%' AND op_auth_status='Active'` (~6.4k rows, page 50k); from `6eyk-hxee` `$where=broker_stat='A'` (25,081 rows, one page). Union by `str(int(dot))`, Motus wins. Brokers lacking a name/address in either file: look up in census via `dot_number in (...)` chunks of ~200 only if needed (the files already carry names and addresses; expect few gaps).
5. Normalise to contract fields: name, dba, street, city, state, zip5 (first 5 of phy_zip / bus_zip_code), country, dot_number (unpadded string), mc_number, plus table-specific fields: carriers table: carrier_operation, classdef, for_hire(bool), private(bool), hm_ind, power_units(int), truck_units, bus_units, drivers(int), cdl_drivers, mcs150_date (ISO), mcs150_miles(int|null), mcs150_year, safety_rating, safety_rating_date, cargo (list of crgo_* names flagged X, plus crgo_cargoothr_desc), pu_plausible(bool), add_date, status. Brokers table: dot_number, mc_number (docket), authority_type, authority_status, authority_source ('motus'|'legacy'), authority_as_of, bipd_on_file, bond_on_file(bool), carrier_authority_active(bool), name, dba, address fields.
6. Stage: `<cache>/stage/fmcsa_census/carriers.jsonl.gz`, `brokers.jsonl.gz`.
7. Web file `data/public/web/fmcsa_census.json`: top 500 carriers by power_units among pu_plausible, non-individual, non-passenger rows (state the rule in `note`), cols e.g. [dot_number,name,city,state,zip5,mc_number,power_units,drivers,mcs150_miles,mcs150_year,safety_rating,cargo_flags]; plus `by_state` counts of active for-hire carriers (>=10 PU) and active brokers per state (broker state = bus state) as a second object (put in the same JSON under extra key `state_counts`, keeping <= 2 MB; 500 rows ~ 150 KB). Also include totals (45,435-type counts computed from stage) in `note`.
8. Provenance: licence string as above; refresh "daily (census, Motus authority); legacy authority frozen 2026-05-14"; filters in plain English; `gaps`: legacy brokers not in Motus may be stale since 2026-05-14; census dictionary PDF not machine-read; SAFER not scraped (link only); company officers/phones/emails deliberately dropped; power_units unreliable (flag); no revenue (any `*_est` such as PU x $200K must be named `_est` and explained, or left to the tool page).
9. Delete raw pages after stage is written. Disk use is tiny (<100 MB).
