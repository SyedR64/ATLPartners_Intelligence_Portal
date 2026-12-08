# bts_t100: BTS T-100 Segment (All Carriers)

Researched 2026-12-08. Feeds: SkyMark + Rampmaster (airport departures, seats, freight), SKY Leasing (airline health).

## Source
- Publisher: Bureau of Transportation Statistics (BTS), US DOT. Portal: TranStats.
- Table page: https://www.transtats.bts.gov/Tables.asp?QO_VQ=EEE (listing: "T-100 Segment (All Carriers)", internal id `gnoyr_VQ=FMG`)
- Field dictionary: https://www.transtats.bts.gov/Fields.asp?gnoyr_VQ=FMG
- Table profile: https://www.transtats.bts.gov/TableInfo.asp?gnoyr_VQ=FMG&QO_fu146_anzr=Nv4%20Pn44vr45&V0s1_b0yB=D
- Download form: https://www.transtats.bts.gov/DL_SelectFields.aspx?gnoyr_VQ=FMG&QO_fu146_anzr=Nv4+Pn44vr45
- Description (BTS): combines domestic and international T-100 segment data reported by U.S. and foreign carriers; non-stop segments by aircraft type and service class; "Flights with both origin and destination in a foreign country are not included." Last 3 months of US-carrier domestic data (from the separate Domestic Segment table) are excluded so the end date is uniform.
- Profile at retrieval: 14,229,484 rows, 50 fields, 1990-2026, monthly, **Latest Available Data: August 2026**. September 2026 returned an HTML page, not data (confirmed).

## No API key, no prezip file; use the form's download endpoint
There is no /PREZIP/ file for T-100 (the PREZIP directory only lists old ontime/F41 files). The download form is an ASP.NET page; it works with plain urllib, no login, no key:
1. GET the DL_SelectFields URL with a cookie jar; read hidden `__VIEWSTATE`, `__VIEWSTATEGENERATOR`, `__EVENTVALIDATION`.
2. POST (form-urlencoded) to the same URL with those three plus `cboGeography=All`, `cboYear=<YYYY>`, `cboPeriod=<1..12>`, `chkDownloadZip=on`, `btnDownload=Download`, and each wanted column name set to `on` (e.g. `PASSENGERS=on`). No "all vars" tick needed.
3. Response is `application/zip` (Content-Disposition `T_T100_SEGMENT_ALL_CARRIER_<timestamp>.zip`) holding `T_T100_SEGMENT_ALL_CARRIER.csv` and `Documentation.csv` (column name + description). If the data does not exist for that month the response is `text/html` (check Content-Type, do not trust status 200).
One month = ~1.5 MB zip, ~10.5 MB csv, ~48,650 rows with the 34 columns below. 24 months = ~36 MB zip, ~250 MB csv: trivial. A working pull function was prototyped (scratch only, not in repo); the builder should reimplement in `data/public/fetch/bts_t100.py`.

## Columns requested (verified present in the Aug 2026 sample, real names)
Measures: `DEPARTURES_SCHEDULED, DEPARTURES_PERFORMED, PAYLOAD (lb), SEATS (available seats, summed over departures), PASSENGERS, FREIGHT (lb), MAIL (lb), DISTANCE (statute miles between airports), RAMP_TO_RAMP (min), AIR_TIME (min)`.
Carrier: `UNIQUE_CARRIER` (use for analysis; suffix e.g. PA(1) for earlier users of a code), `AIRLINE_ID` (DOT id, one per certificate), `UNIQUE_CARRIER_NAME`, `CARRIER` (IATA code, not unique over time), `CARRIER_NAME`.
Origin: `ORIGIN_AIRPORT_ID, ORIGIN (3-letter code), ORIGIN_CITY_NAME ("City, ST"), ORIGIN_STATE_ABR, ORIGIN_COUNTRY (2-letter)`. Dest: same with `DEST_`.
Other: `AIRCRAFT_GROUP, AIRCRAFT_TYPE, AIRCRAFT_CONFIG, YEAR, QUARTER, MONTH, DISTANCE_GROUP, CLASS (F scheduled pax/cargo, G non-sched, L non-sched cargo, P non-sched pax per BTS class codes; sample mix F 92%), DATA_SOURCE (DU domestic US carrier, DF domestic foreign carrier, IU intl US carrier, IF intl foreign carrier)`.
Not in the data: lat/lon, airport names, aircraft type names (AIRCRAFT_TYPE is a numeric DOT code; lookup is a separate BTS table, L_AIRCRAFT_TYPE, not pulled). Airport state is in the city name field; there is no zip.

## Sample (Aug 2026, `/Users/syed/ATL/public-data-cache/raw/bts_t100/sample/`, zip kept; csv removed)
Total 48,649 rows; sum DEPARTURES_PERFORMED = 958,759; PASSENGERS = 95,959,352. Top origins by departures: ORD 40,948, ATL 33,884, DFW 31,808, DEN 30,737, LAX 22,946, CLT 21,013, SEA 20,338, MIA 19,201. Origin country US 44,062 rows, CA 864, MX 845.
First rows (business records; carrier/airport level, no individuals):
- 9K Hyannis Air Service dba Cape Air, VQS (Vieques PR) -> STT, distance 37, all measures 0.00 (scheduled-only/zero rows exist)
- 9K, BOS -> EWB, distance 47, zeros
- 9K, SJU -> VIJ (Virgin Gorda, BVI), distance 103, zeros
Note many rows are all-zero (route listed with no activity); drop rows where departures performed = 0 and passengers = 0 and freight = 0 as needed, but keep them out of counts consistently.

## Terms / licence
TranStats pages carry no explicit licence text. The Data.gov entry for the related BTS T-100 NTAD dataset states: "not protected by any U.S. copyrights ... available for unrestricted public use" (https://catalog.data.gov/dataset/t-100-domestic-market-and-segment-data). US-government work. The BTS/DOT policy pages (bts.gov/ntl/policies, transportation.gov/web-policies) returned HTTP 403 to automated clients, so the site's own terms could not be quoted; record this under gaps. BTS withholds foreign-to-foreign segments for 3 years (so none present). Cite "Source: BTS T-100 Segment (All Carriers)" in the web file.

## Cadence
Monthly; BTS publishes ~10 weeks after the month (Aug 2026 data available by Dec 8 2026; Sept expected roughly mid-December). Builder should auto-detect the latest month by probing (HTML response means not yet published) rather than hard-coding.

## Pitfalls
- A 200 response with `text/html` means no data / form error. Check Content-Type and zip magic bytes.
- Needs the viewstate round-trip each pull; reuse one cookie jar per request, sleep 2 s between months, plain User-Agent.
- Rows are segment x aircraft type x service class, so SEATS and DEPARTURES must be summed, not averaged. Passengers are per segment (connecting passengers count at each leg).
- Origin includes foreign airports (US -> foreign flights counted at the US origin; foreign -> US counted at the foreign origin). For "US airports" rank, filter `ORIGIN_COUNTRY = US` (include PR, VI, GU etc. which report as US; keep ORIGIN_STATE_ABR).
- Departures at an airport are origin-only; arrivals would need DEST. Use origin departures as the contract states.
- Airport codes can be reused; key on ORIGIN_AIRPORT_ID, display ORIGIN.
- Carrier codes are non-unique; key on AIRLINE_ID, display UNIQUE_CARRIER_NAME. Same carrier can appear under several UNIQUE_CARRIER/region entities; aggregate by AIRLINE_ID.
- Cargo-only carriers (class L/G, AIRCRAFT_CONFIG freight) have seats 0; freight comes from FREIGHT. Do not add MAIL into freight silently.
- Foreign carriers (DF, IF) are included; a carrier's US-touching flights only, not its full network.
- All values are floats with ".00"; cast to int.
- The 12 months: latest window = 2025-09..2026-08; prior-year window = 2024-09..2025-08.

## Build plan (for `data/public/fetch/bts_t100.py`, python3.9 stdlib)
1. Probe for latest available month (start from current month, step back until a zip is returned). Define window W1 = latest 12 months, W0 = same 12 months a year earlier. Pull 24 months into `~/ATL/public-data-cache/raw/bts_t100/<YYYY>_<MM>.zip`, unzip streaming, 2 s pause, retry x3.
2. Stream each csv with csv.DictReader; aggregate on the fly (no full load): 
   - `airport_month`: key (ORIGIN_AIRPORT_ID, ORIGIN, ORIGIN_CITY_NAME, ORIGIN_STATE_ABR, ORIGIN_COUNTRY, YEAR, MONTH) -> departures_performed, departures_scheduled, seats, passengers, freight_lbs, mail_lbs.
   - `carrier_year`: key (AIRLINE_ID, UNIQUE_CARRIER_NAME, UNIQUE_CARRIER, window W0/W1) -> departures, seats, passengers, freight_lbs, mail_lbs, `asm_calc = sum(seats*DISTANCE)`, `rpm_calc = sum(passengers*DISTANCE)`, `load_factor_calc = rpm/asm` (null if asm 0); also payload_lbs, air_time_min. Use full float values, round at output. Per row, seats and passengers are already totals over the row's departures, so multiply by DISTANCE only (do not multiply by departures).
   - Compute YoY pct (`yoy_*`) only when the prior value is > 0, else null. Include a split of departures by DATA_SOURCE if cheap.
3. Stage: `~/ATL/public-data-cache/stage/bts_t100/airport_month.jsonl.gz`, `carrier_year.jsonl.gz` (and optional `airport_year`). Delete raw zips after staging.
4. Web file `data/public/web/bts_t100.json` (<= 2 MB): two tables or two files (`bts_t100_airports`, `bts_t100_airlines` if contract allows one file per dataset, use one JSON with `tables`; otherwise two row sets in `note`). Airports: top 300 US-origin airports by W1 departures with cols code, name (city, state), departures, seats, passengers, freight_lbs, yoy_departures, yoy_seats, yoy_passengers, yoy_freight. Airlines: all carriers ranked by W1 departures (cap ~250) with departures, seats, passengers, asm_calc, rpm_calc, load_factor_calc and YoY. Maybe add a 12-value monthly departures array per airport for sparklines if size allows.
5. Provenance `data/public/provenance/bts_t100.json`: sources = the 24 monthly pulls (url = DL_SelectFields, file name, retrieved 2026-12-08, bytes, sha256, source_as_of = "August 2026"); licence text above; refresh "monthly, ~10 weeks lag"; fields documented; keys: airport code and ID, airline_id, unique_carrier; gaps: TranStats/BTS policy page 403 to automated clients (terms not quoted from the source), no airport names/lat-lon (join to FAA/OurAirports dataset), AIRCRAFT_TYPE codes undecoded, ASM/RPM are derived (*_calc) from seats x distance, not the BTS-reported figures; foreign-to-foreign segments not published.
6. Entity matching: airport `ORIGIN` code (join to faa_nasr/airports), carrier by name and AIRLINE_ID; no dot_number etc. in this source.
