# faa_airport_5010: FAA 5010 airport master records (ADIP all-airport workbook)

## Source
- Publisher: Federal Aviation Administration, Office of Airports, Airport Data and Information Portal (ADIP).
- Landing page: https://adip.faa.gov/agis/public/
- Bulk file: https://adip.faa.gov/publishedAirports/all-airport-data.xlsx (GET, no key, no login, no registration).
  Re-checked 2026-12-09: HTTP 200, 16,684,476 bytes, Last-Modified 2026-12-03, written by Apache POI.
  robots.txt on adip.faa.gov disallows only `/myAccess`.
- Workbook sheets: `Airports` (one row per landing facility, 106 columns, 19,451 rows), `Runways`, `Airport Remarks`,
  `Airport Schedules`. Only `Airports` is read (located by name through `xl/workbook.xml` and its rels).
- Every row carries Effective Date 2026-11-26 (Excel serial 46352), the 28-day NASR cycle the workbook reflects;
  that is `source_as_of`.

## Terms
No licence text on the portal or with the file. US federal government work (17 U.S.C. 105), free public download.
FAA web policies: https://www.faa.gov/web_policies. No named open licence is claimed.

## Cadence
Republished with each 28-day NASR cycle (file last modified 2026-12-03 for the 2026-11-26 cycle).

## Schema (Airports sheet, relevant columns)
Site Id, Facility Type, Loc Id, Effective Date, Region, ADO, State Id, State Name, County, County State, City, Name,
Ownership, Use, Owner*, Owner Address*, Owner City/State/Zip*, Owner Phone*, Manager*, Manager Address*,
Manager City/State/Zip*, Manager Phone*, ARP latitude/longitude (DMS and decimal), Elevation, Land Area, ARTCC/FSS
blocks (FSS phone numbers*), Activation Date, Airport Status Code, Certification Type Date (FAR 139), Federal
Agreements, Customs and military flags, Inspection Method/Group, Last Inspection Date, Fuel Types, Airframe Repair,
Power Plant Repair, Bottled/Bulk Oxygen Type, Lighting/Beacon schedules, ATCT, UNICOM, CTAF, Non Commercial Landing
Fee, Medical Use, based-aircraft counts (Single Engine, Multi Engine, Jet Engine, Helicopters, Gliders, Military,
Ultralights), operations counts (Commercial, Commuter, Air Taxi, GA Local, GA Itin, Military), Operations Date,
Fuel Available, Transient Storage, Other Services, Wind Indicator, ICAO Id, NPIAS Hub, NPIAS Role.
Columns marked * are never staged. Dates are Excel serial numbers (1900 system) and are converted to ISO dates.

## What was kept and why
- Table `airports`, one row per facility: 11,855 of 19,451 source rows.
- Dropped: 144 facilities outside the US (Canada, Bahamas, Marshall Islands, Micronesia, Palau and others the FAA
  lists); 7,452 person rows (below); 0 blank or redacted names.
- Every facility is an aviation landing facility (airport operations, NAICS 4881 in the layer's sector list), so no
  further sector filter applies. No NAICS code is stored because the source has none.
- Person rule (counts only, no names anywhere):
  1. Private-use facilities (Use PR) that are privately owned (Ownership PR) are kept only when the owner text has an
     organisation word (shared BUSINESS_WORDS, legal forms, or public-body/institution words such as TOWN, PARISH,
     PORT, SHERIFF, TRIBE, MEDICAL, HOSP). Owners that are blank (20), read as a person's name under the shared screen
     `sam_fpds_entities.person_name_basis` (5,437), are a personal trust or estate (96), or carry no organisation word
     at all (1,839) are treated as an individual's private landing strip or helipad and dropped.
  2. The shared name screen runs on the facility name of every remaining privately owned facility; names with an
     aviation-facility or geographic word (MUNI, FLD, MEML, RGNL, INTL, AIRPORT, LAKE, ISLAND, PORT ...) count as place
     names. 60 flagged names were dropped.
  3. Facilities owned by a public body or the military (Ownership PU, MA, MN, MR, CG) cannot be an individual's record:
     they are kept whatever the owner text, and their names are not screened (many are memorials such as an airport
     named for FIRST M LAST, which would otherwise be dropped, including large public airports).
  Owner text is read in memory only for rule 1 and is never stored.
- Staged fields: identity (site_no, site_id, faa_id, icao_id, name, name_key, match), place (city, county, state,
  country, faa_region, ado, lat, lon, elevation, land area, distance/direction from the city centre), status
  (ownership, use, status, activation date, last 5010 inspection date, FAR 139 class and month, NPIAS hub/role,
  federal agreements code), services (fuel types, jet grades, sells_jet_fuel, military JP grades, fuel available
  flag, airframe and powerplant repair, bottled and bulk oxygen, transient storage, other services codes, tower,
  customs, military joint use and landing rights, medical use, landing fee), the based-aircraft and operations
  count columns and operations date (all null in this release, see caveats), and as_of (effective date).

## Caveats
- **The based-aircraft and annual-operations columns are empty for every facility in this release** (each column has
  only its header cell in the sheet XML). The research note expected them to be the new value of this source; they
  are not. The FAA Terminal Area Forecast figures already staged in `faa_airports_fuel` are the substitute, and the
  web file ranks by them.
- **No FBO or fuel-seller company names, no fuel prices and no fuel volumes** anywhere in the 5010 record. Fuel types
  only say which grades are available. "Fuel Available" is populated for 123 facilities only.
- Other Services and Transient Storage are FAA code lists (AFRT, AGRI, AMB, AVNCS, BCHGR, CARGO, CHTR, GLD, INSTR,
  PAJA, RNTL, SALES, SURV, TOW; HGR, TIE, BUOY), not free text.
- The private-use owner rule is conservative: some organisation-owned private strips whose owner text has no
  recognised organisation word are dropped with the individuals.
- name_state matches on facility names are few (117) and some are single-word place names that happen to equal a
  company key; treat them as weak.

## How it joins
- `faa_id` (FAA location id = NASR ARPT_ID = TAF locid) and `site_no` (NASR SITE_NO) join
  `<cache>/stage/faa_airports_fuel/airports.jsonl.gz`; 3,639 of the 11,855 kept facilities have a row there.
  faa_airports_fuel covers public-use operational US airports with fuel or TAF operations; this table adds heliports,
  seaplane bases, organisation-owned private-use facilities, closed facilities, oxygen, transient storage, NPIAS
  role/hub, FAR 139 class, medical use and military joint use.
- Entity keys: only `name_state` can match (no UEI, CAGE, DOT or ZIP for facilities): 117 kept facilities match.
  For information only (not staged): 445 kept facilities have an organisation owner whose normalised name plus state
  is a name_state key; the owner text is not stored, so that join is not available from this table.

## Web file
`data/public/web/faa_airport_5010.json`: public-use, operational US facilities whose fuel types list a civil jet grade
(2,233), ranked by TAF total annual operations joined from faa_airports_fuel (facilities with no TAF row follow by
state and name), top 1,000. Columns: faa_id, icao, name, city, state, facility type, ownership class, TAF operations,
year and estimate flag, TAF based aircraft, jet and other fuel grades, repair, oxygen, storage, services, NPIAS
hub/role, tower, customs entry, lat, lon. No owner or manager data, no person rows.

## Could not be sourced
- Based aircraft and operations from the 5010 itself (blank in the published workbook).
- FBO company names, fuel volumes, fuel prices (not in any 5010 field).
- Owner/manager organisations as join keys (deliberately not staged because the same columns name individuals).
- Runways, remarks and schedules sheets were not read (runway length is already in faa_airports_fuel).
