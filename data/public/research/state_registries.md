# state_registries: state business-entity registries (entity enrichment, all tools)

Researched 2026-12-08. Sample pulls are in `~/ATL/public-data-cache/raw/state_registries/sample/` (ny/co/or/ct/tx `_sample.json`, `counts.txt`).

## Verdict
Five registries are open through Socrata SODA endpoints with no key needed: NY, CO, OR, CT and TX (Texas Comptroller active franchise taxpayers, which carries the Secretary of State file number). Iowa, Washington and Florida are not usable by the stdlib fetcher (details below). OpenCorporates needs a token, so it is a gap.

All five SODA endpoints answered unauthenticated with `User-Agent: ATL-public-data/1.0`. Socrata allows unauthenticated use but throttles by IP; stay at <= 1 request/second and page with `$limit=50000&$offset=` and `$order=:id`. (An app token would lift limits; do not use one, per contract.)

## Sources (verified 2026-12-08)

| St | Dataset | Resource URL | Rows (total) | Updated | Cadence (publisher) |
|---|---|---|---|---|---|
| NY | Active Corporations: Beginning 1800 (DOS) | https://data.ny.gov/resource/n9v6-gdp6.json | 4,293,506 | 2026-12-08 | Monthly ("accurate as of the last business day of the month"); the portal's rows-updated stamp was current, so treat as monthly-to-more-often |
| CO | Business Entities in Colorado (CDOS) | https://data.colorado.gov/resource/4ykn-tg5h.json | ~3.1M (all statuses, sum of status counts) | 2026-12-08 | Daily after midnight |
| OR | Active Businesses - ALL (SOS Corporation Division) | https://data.oregon.gov/resource/tckn-sxa6.json | ~1.6M rows (one row per associated name/address, see pitfalls) | 2026-12-08 | Weekly |
| CT | Connecticut Business Registry - Business Master (Sec. of the State) | https://data.ct.gov/resource/n7gp-d28j.json | ~1.3M (all statuses) | 2026-12-08 | Daily |
| TX | Active Franchise Taxpayers (Comptroller) | https://data.texas.gov/resource/9cir-efmm.json | ~3.5M | 2026-12-05 | Monthly (the Comptroller file FTACT is monthly; portal copy refreshed 2026-12-05) |

Metadata check: `https://<domain>/api/views/<id>.json` gives column list, update stamps and licence field.

### Licence / terms
- CO: portal licence field `Public Domain` (https://data.colorado.gov/api/views/4ykn-tg5h.json).
- CT: portal licence field `Public Domain` (https://data.ct.gov/api/views/n7gp-d28j.json).
- TX: portal licence field `Public Domain` (https://data.texas.gov/api/views/9cir-efmm.json). Comptroller says the file "includes taxpayer name, address, and other public business information".
- NY: portal licence field empty; dataset flagged `provenance: official`, public audience. Terms are the "OPEN-NY Terms Of Use" (https://data.ny.gov/dataset/OPEN-NY-Terms-Of-Use/77gx-ii52). I could not read the body text through the tools, so the builder/owner should read it once before publishing. Publisher disclaimer worth carrying into provenance: the service-of-process address "may not reflect the physical location of the corporation".
- OR: portal licence field empty (a sibling Oregon list shows usa.gov/government-works, unconfirmed for this one). Secretary of State page: https://sos.oregon.gov/business/public-Information-data lists the "Oregon Active Business Data List" as the public bulk product. Record licence as "no licence stated; SOS publishes it as the public data list".
- No source states a no-commercial-use clause that I could see, but NY and OR terms should be confirmed before relying on the licence line. Provenance `licence` text should say this plainly.

## Schema (real column names, confirmed by sample)

### NY n9v6-gdp6 (active only; no status column)
`dos_id` (entity id), `current_entity_name`, `initial_dos_filing_date` (formed), `county`, `jurisdiction` (state/country of formation), `entity_type` (e.g. DOMESTIC LIMITED LIABILITY COMPANY), `dos_process_name/_address_1/_address_2/_city/_state/_zip` (service-of-process address), `chairman_*` (CEO address, with a name field), `registered_agent_*`, `location_name/_address_1/_address_2/_city/_state/_zip` (physical location, often blank). Zip holds 5 or 9 digits.
Sample: `{"dos_id":"5213553","current_entity_name":"ABLE AEROSPACE SERVICES, INC.","entity_type":"FOREIGN BUSINESS CORPORATION","initial_dos_filing_date":"2017-10-05","jurisdiction":"Arizona","dos_process_address_1":"28 LIBERTY ST.","dos_process_city":"NEW YORK","dos_process_state":"NY","dos_process_zip":"10005"}`

### CO 4ykn-tg5h
`entityid` (number as text), `entityname`, `entitystatus` (Good Standing 1.03M, Delinquent 1.17M, Voluntarily Dissolved 609k, Administratively Dissolved 158k, Withdrawn, Noncompliant, Revoked, Judicially Dissolved, Exists, Merged, Converted...), `entitytype` (DLLC, DPC, DNC, FLLC, FPC, FNC, DLP...), `entityformdate`, `jurisdictonofformation` (sic, misspelt in source), `principaladdress1/2`, `principalcity`, `principalstate`, `principalzipcode`, `principalcountry`, `mailingaddress*`, `agent*` (agent person names, do not keep).
Sample: `{"entityid":"19871049968","entityname":"THE AEROSPACE CORPORATION","entitytype":"FNC","entitystatus":"Good Standing","entityformdate":"1972-02-10","principaladdress1":"14745 Lee Rd.","principalcity":"Chantilly","principalstate":"VA","principalzipcode":"20151-1774"}`

### OR tckn-sxa6 (active; multiple rows per business)
`registry_number`, `business_name`, `entity_type`, `registry_date` (formed), `associated_name_type` (PRINCIPAL PLACE OF BUSINESS 567k, REGISTERED AGENT 456k, MAILING ADDRESS 454k, AUTHORIZED REPRESENTATIVE 118k), `first_name/middle_name/last_name/suffix` (persons on agent/rep rows: never keep), `address`, `address_continued`, `city`, `state`, `zip`, `jurisdiction`, `business_details` (url).
Keep only rows where `associated_name_type='PRINCIPAL PLACE OF BUSINESS'`; fall back to MAILING ADDRESS for the address when no principal row exists. Sample: `{"registry_number":"72204887","business_name":"AEROSPACE INSTRUMENTATION RESEARCH, INC.","entity_type":"DOMESTIC BUSINESS CORPORATION","registry_date":"1999-11-23","address":"2244 SE AIRPORT WAY STE 100","city":"REDMOND","state":"OR","zip":"97756","jurisdiction":"OR"}`

### CT n7gp-d28j
`accountnumber` (business id; the `id` column is a Salesforce-style key), `name`, `business_type` (LLC, Stock...), `status` (Active 454k, Forfeited 373k, Dissolved 322k, Withdrawn, Revoked...), `date_registration` (formed), `billingstreet`, `billing_unit`, `billingcity`, `billingstate`, `billingpostalcode` (zip+4 form), `citizenship`, `naics_code` (text label with code in brackets), `dissolution_date`. Contains `business_email_address` and `category_survey_email_address` plus ownership survey flags: do NOT keep emails or survey flags. `billingstreet` can read "No information provided" (store null).
Sample: `{"accountnumber":"2727386","name":"STAX LOGISTICS LLC","business_type":"LLC","status":"Active","date_registration":"2023-02-20","billingstreet":"125 Glendale Ave","billingcity":"Hartford","billingstate":"CT","billingpostalcode":"06106-3005"}`

### TX 9cir-efmm
`taxpayer_number` (11-digit Comptroller id), `taxpayer_name`, `taxpayer_address`, `taxpayer_city`, `taxpayer_state`, `taxpayer_zip`, `taxpayer_county_code`, `taxpayer_organizational_type` (CL 2.34M, CT 335k, CI, CN, CF, PL, PF, AR, CM, CP, AP, PB, AF, TR, CU), `record_type_code` (U/V/X), `responsibility_beginning_date`, `secretary_of_state_sos_or_coa_file_number` (SOS file no.; blank for foreign/other), `sos_charter_date` (formed), `sos_status_date`, `sos_status_code` (A 2.89M, R 358k, blank 244k, F 57k, Y, C, W, V...), `right_to_transact_business_code` (A 3.03M, N 451k, U, D), `current_exempt_reason_code`, `exempt_begin_date`, `_621111` (a NAICS-code column whose header is a literal code; read it as is). Codes are defined only in the record layout inside the FTACT.zip request download (data-secure.comptroller.texas.gov, needs an account), so the builder keeps raw codes and must not translate them. Some codes carry trailing spaces ("A ").
Sample: `{"taxpayer_number":"32062674760","taxpayer_name":"ATLANTIS AEROSPACE FASTENERS, INC.","taxpayer_address":"907 MEDICAL CENTRE DR STE C","taxpayer_city":"ARLINGTON","taxpayer_state":"TX","taxpayer_zip":"76012","taxpayer_organizational_type":"CT","sos_status_code":"A","right_to_transact_business_code":"A","secretary_of_state_sos_or_coa_file_number":"0802632576","sos_charter_date":"2017-01-24"}`

## Sources that are not usable (gaps)
- **OpenCorporates**: `GET https://api.opencorporates.com/v0.4/companies/search?q=aviation&jurisdiction_code=us_ny` returned HTTP 401 "Invalid Api Token"; the "new API account" page redirects to /pricing/. Key required, paid tiers, so recorded as a gap. I could not locate their current share-alike licence text (the /legal pages I tried returned 404), so I make no claim about it.
- **Florida Sunbiz bulk** (https://dos.fl.gov/sunbiz/other-services/data-downloads/): free daily and quarterly fixed-width files (record length 1440, layout at .../corporate-data-file/) on an SFTP host that needs the login the page prints. Entering that login is a credential step I did not take, Python's stdlib has no SFTP client, and the file also holds the FEI (EIN) number, which the contract forbids storing. Gap unless the owner approves a manual download and the builder drops FEI and officer fields.
- **Iowa**: the old data.iowa.gov business-entity dataset (ez5t-3qay) now returns 404 and the catalogue search finds no replacement. Gap.
- **Washington**: data.wa.gov has no Secretary of State corporations dataset (only L&I contractor, licensing and an Asotin County UBI list). SOS bulk is not on Socrata. Gap.
- Delaware, Illinois, Ohio, Maryland, Vermont portals checked: no entity registry on Socrata.

## Keyword filter and sizing
Keywords: aviation, aerospace, aero, aircraft, avionics, air, jet, helicopter, logistics, freight, trucking, transport, cargo, defense, fuel.
Substring matching is far too loose for `air`, `aero`, `jet`, `fuel` (REPAIR, HAIR, FAIRFIELD, AEROBICS, JETTY). Use whole-word matching and report it that way. NY counts measured (`counts.txt`), substring vs whole-word (word = starts with, ends with or has space-delimited `KW`):

aviation 1,747/1,309; aerospace 216/167; aero 1,064/327; aircraft 326/287; avionics 33/21; air 40,474/4,134; jet 1,963/782; helicopter 93/44; logistics 13,016/11,058; freight 2,397/1,990; trucking 13,175/10,635; transport 26,067/8,394 (cargo, defense, fuel not finished). So NY alone gives roughly 40-60k whole-word hits; across five states expect 150-300k entities before status filtering, so the web file must be aggregates only.
Each count query takes 10-20 s on NY's 4.3M rows; the full fetch should push the filter server-side with `$where` (OR of `upper(col) like '%KW%'` clauses, one request per keyword per state to stay under URL limits) and re-test whole-word client side.

## Build plan for the builder (`data/public/fetch/state_registries.py`)
1. Per state, per keyword: `GET https://<domain>/resource/<id>.json?$select=<only needed cols>&$where=upper(<namecol>) like '%KW%' [and status/type clause]&$order=:id&$limit=50000&$offset=N`, URL-encoded via urllib, sleep >= 1 s between calls, retry 3x on 5xx/429. Stream to `~/ATL/public-data-cache/raw/state_registries/<st>_<kw>.jsonl`.
   - OR: add `and associated_name_type='PRINCIPAL PLACE OF BUSINESS'`; a second pass pulls MAILING ADDRESS rows for registry numbers that lack a principal row.
   - TX: `$where` also `taxpayer_state` unrestricted (foreign entities appear); do not filter on status, keep the raw codes.
2. Normalise to table `entities` with columns `state` (registry that issued the record, 2-letter), `entity_id`, `name`, `type`, `status`, `formed` (ISO date), `street`, `city`, `state_addr` (address state; the contract's field name `state` would clash with registry state, so write registry state as `registry_state` and address state as `state`), `zip5` (first 5 digits), plus `kw` (list of matched keywords), and `jurisdiction` where given.
   - NY: entity_id=dos_id, name=current_entity_name, type=entity_type, status=null with `status_note` in provenance ("dataset lists active corporations only"; do not invent "ACTIVE" per row unless stated as derived), formed=initial_dos_filing_date, address = `location_*` if present else `dos_process_*` and record which one in an `addr_kind` column (`physical|service_of_process|principal|billing|mailing`).
   - CO: entityid, entityname, entitytype, entitystatus, entityformdate, principal* fields. Strip the trailing ", Dissolved <date>" text only for matching, keep name as published.
   - OR: registry_number, business_name, entity_type, status=null (active list), registry_date, address/city/state/zip.
   - CT: accountnumber, name, business_type, status, date_registration, billing* ; drop "No information provided"; naics_code kept raw as `naics_label` only if wanted.
   - TX: taxpayer_number as entity_id, plus `sos_file_number`; type=taxpayer_organizational_type (raw code), status=sos_status_code (raw, trimmed), formed=sos_charter_date, address=taxpayer_address (a mailing address, `addr_kind=mailing`).
3. Never keep: agent/registered-agent names, chairman names, OR first/last names, CT emails and ownership-survey flags, FEI/EIN. Sole-proprietor style names are not in these feeds.
4. De-duplicate within a state on entity_id. Write `~/ATL/public-data-cache/stage/state_registries/entities.jsonl.gz`.
5. Web file `data/public/web/state_registries.json`: counts by state x keyword (whole-word, entity matched on each keyword it contains, plus an `any` row), also split `status_known_active` vs `unknown` so the NY/OR "active-only" lists are not compared unfairly with CO/CT/TX. Cols `["state","keyword","entities","active_or_good_standing"]`. Counts only; no entity rows needed (stays far below 2 MB).
6. Provenance: one `sources` entry per state with the resource URL, `retrieved`, bytes pulled and sha256 of the raw jsonl, `source_as_of` from the portal rows-updated stamp (`/api/views/<id>.json` `rowsUpdatedAt`, epoch seconds). `gaps`: OpenCorporates (token required), Florida (credentialed SFTP and FEI), Iowa, Washington, plus the "NY and OR terms not read in full" caveat and Texas code tables not public.
7. Keys for entity matching: name, street/city/state/zip5, state entity id, TX `sos_file_number`.
8. Disk: filtered pulls are tens of MB, well under the 3 GB limit; delete raw after staging.

## Pitfalls
- NY addresses are overwhelmingly the service-of-process address, often a registered-agent office (e.g. 28 Liberty St, New York), not the operating site. Use `location_*` when present and flag the kind.
- CO principal address state can disagree with the city (a Denver address shown with state CA in sample): treat the address as published and do not "fix" it.
- OR stores one row per role; counting rows overcounts entities by about 3x.
- Texas file is franchise-tax taxpayers, including foreign entities and non-SOS entities; it is not a registry of formation, and its code columns are undocumented in the open portal.
- Dissolved CO names carry a ", Dissolved <date>" suffix in the name field.
- Status vocabularies differ per state; keep raw values and only group into an "active" flag with a stated mapping (CO Good Standing/Exists, CT Active, TX right_to_transact_business_code = A).
- Socrata text matches with `like` are case-sensitive on some fields, so wrap in `upper()`.
