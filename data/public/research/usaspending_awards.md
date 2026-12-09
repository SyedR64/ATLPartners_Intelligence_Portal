# usaspending_awards: USAspending.gov federal contract awards (feeds Trident Solutions)

Researched 2026-12-08. Sample files: `<cache>/raw/usaspending_awards/sample/` (sample_awards.json, award_detail.json, q*.json).

## Source
- API base: `https://api.usaspending.gov/api/v2/` (no key, no auth). Docs: https://api.usaspending.gov/docs/endpoints
- Freshness probe: `GET /api/v2/awards/last_updated/` returned `{"last_updated":"12/05/2026"}` on 2026-12-08.
- Data dictionary (JSON): `GET /api/v2/references/data_dictionary/` (rows of element, definition, download-file column names). Human version: https://www.usaspending.gov/data-dictionary
- Agency codes (toptier): DoD 097, DHS 070, NASA 080, DOT 069.
- Underlying system: FPDS-NG contract data via DATA Act broker. Awards are "prime award summaries"; one row per contract/IDV/order (not per modification).
- Not usable: `files.usaspending.gov/award_data_archive/` directory listing returns 403, and `bulk_download/list_monthly_files` returned an empty list for agency 97 / FY2026. The async `POST /api/v2/download/awards/` job (custom award download, CSV zip incl. parent fields) was accepted but stayed in status `ready` (queued) for 10+ minutes in testing and never produced a file. Do not depend on it; if it works later it is the only route that gives bulk CSV with parent UEI. Poll `GET /download/status?file_name=...` until `finished` (not `ready`).

## Licence / terms
- Repo licence is CC0-1.0 (https://github.com/fedspendingtransparency/usaspending-api); README: data "open source and provided to the public as part of the DATA Act". US federal data, no key, no stated attribution requirement. I could not retrieve a standalone terms page text (usaspending.gov is a JS app); builder should record the licence line as "CC0-1.0 per repository; data published under the DATA Act" and cite https://www.usaspending.gov/about.
- API etiquette: no published rate limit found; contract says <= 2 req/s. Use User-Agent `ATL-public-data/1.0`.

## Refresh cadence
Source updates daily-ish (last_updated 12/05/2026 seen on Tuesday 12/08). DoD awards are published with a 90-day delay by DoD policy (DoD transactions appear ~3 months after action date in FPDS public view), so DoD "to date" lags; say this in provenance `gaps`. Recommend monthly rebuild.

## Size
Count endpoint (`POST /search/spending_by_award_count/`) for awarding agency DoD, award types A,B,C,D, all 13 NAICS below, 2023-10-01 to 2026-09-30: **410,654 contract awards**. FY24-FY26-to-date for DoD alone is therefore roughly 4,100 pages at limit=100 (~35-70 min at 1-2 req/s). DHS and NASA are far smaller (not yet counted: run the count endpoint per agency first).

## NAICS to pull
Task list: 336411, 336412, 336413, 336414, 336415, 336419, 334511, 488190, 541330, 541715, 541512, 811310.
Trident tool page (tools/trident-solutions.html) filters on 334220, 334511, 336414, 541715 and shows fields: id, agency, program_office, naics, vehicle_type, value_m, period_of_performance, incumbent, award_history (yr/who/amt), solicitation_number, sam_notice_id/url, due_date, fit_score, pursuit_recommendation, trident_role. So **add 334220** (Radio/TV/wireless communications equipment manufacturing). `incumbent`, `award_history` and `period_of_performance` map directly onto real award data; `due_date`/`solicitation_number`/`sam_notice_*` need SAM.gov (key).

## Endpoints the builder needs
1. **Awards list**: `POST /search/spending_by_award/`
   Body: `{"filters":{"award_type_codes":["A","B","C","D"],"agencies":[{"type":"awarding","tier":"toptier","name":"Department of Defense"}],"naics_codes":{"require":["336414",...]},"time_period":[{"start_date":"2023-10-01","end_date":"2026-12-05"}]},"fields":[...],"sort":"Award Amount","order":"desc","limit":100,"page":N}`
   - `limit` max 100. `fields` MUST include the sort field (`Award Amount`) or you get a 4xx `detail`.
   - Agency names: "Department of Defense", "Department of Homeland Security", "National Aeronautics and Space Administration". Run one pass per agency (and per FY or per quarter to keep each window small).
   - **Deep paging pitfall**: `page_metadata.hasNext` returned `False` on pages 100/101/300/301 even though 100 rows came back, so it is unreliable deep in. Do not stop on `hasNext`; stop when a page returns fewer than `limit` rows or 0 rows. Elasticsearch-style offset cap risk: slice by month (`time_period` windows) so each slice is well under 10,000 rows and page to exhaustion. `page_metadata` also gives `last_record_unique_id` and `last_record_sort_value` (search-after cursor) which can be passed back as `last_record_unique_id`/`last_record_sort_value` request fields.
   - `award_type_codes` A=BPA call, B=purchase order, C=delivery order, D=definitive contract. IDVs use separate codes (IDV_A..IDV_E); IDVs are ceiling vehicles, not obligations: include them in a separate pass only if wanted for recompete signals (their `Award Amount` is obligated-to-date).
   - Verified working with `time_period` `date_type:"new_awards_only"` (new awards in window) or default (action date). Use default plus local filtering on End Date for "expiring".
2. **Recipient parent**: `GET /recipient/{recipient_id}/` returns `name, uei, duns, parent_name, parent_uei, parent_id, business_types, total_transaction_amount`. Use for the top ~500 recipients only. Note: the search endpoint's `Recipient Parent Name/UEI` came back null in every sample row, so parent must come from this endpoint (or the single-award endpoint `GET /awards/{generated_unique_award_id}/` which has `recipient.parent_recipient_name/uei`, 1 call per award: too many).
3. **Single award detail** (optional, top 300 expiring only): `GET /awards/{generated_internal_id}/` gives `base_and_all_options`, `period_of_performance.potential_end_date`, `latest_transaction_contract_data` (extent_competed, type_set_aside, number_of_offers_received, naics, product_or_service_code, dod_acquisition_program + description, multi_year_contract), `awarding_agency.office_agency_name`, `recipient.business_categories`.

## Schema: real column names from the sample (spending_by_award result row)
Requested and confirmed present:

| API field | Meaning | Our field |
|---|---|---|
| `Award ID` | PIID (contract number) | award_id |
| `generated_internal_id` | unique key, e.g. `CONT_AWD_N0001926C1010_9700_-NONE-_-NONE-` (use as primary key; PIIDs are not unique across agencies/IDVs) | award_key |
| `Recipient Name` | recipient legal name | name |
| `recipient_id` | USAspending hash, e.g. `01c4a3a3-...-C` (suffix C child, P parent) | recipient_hash |
| `Recipient UEI` | SAM UEI | uei |
| `Recipient Location` (dict) | `city_name, state_code, zip5, zip4, address_line1, county_name, congressional_code, country_name` | city, state, zip5, street |
| `Primary Place of Performance` (dict) | `city_name, state_code, zip5, zip4, county_name` | pop_city, pop_state, pop_zip5 |
| `Awarding Agency` / `Awarding Sub Agency` | e.g. Department of Defense / Department of the Navy, Missile Defense Agency | agency, sub_agency |
| `Funding Agency` / `Funding Sub Agency` | | funding_agency |
| `Award Amount` | **total obligated to date** (USD), not ceiling | obligated |
| `Total Outlays` | often 0/null | drop |
| `Description` | free-text award description (business description) | description |
| `Contract Award Type` | DEFINITIVE CONTRACT / DELIVERY ORDER / PURCHASE ORDER / BPA CALL | vehicle_type |
| `Start Date`, `End Date` | period of performance start / current end (YYYY-MM-DD) | pop_start, pop_end |
| `Last Date to Order` | IDV order cutoff, mostly null | last_date_to_order |
| `Base Obligation Date` | | base_obligation_date |
| `NAICS` (dict) | `{code, description}` | naics, naics_desc |
| `PSC` (dict) | `{code, description}` (e.g. 1410 Guided Missiles) | psc, psc_desc |
| `def_codes` | disaster/emergency codes, list or null | drop |
| `Last Modified Date` | | last_modified |

Requested but **returned null for all 5 sample rows** (do not rely on them; the single-award endpoint has them): `Base and All Options Value`, `Number of Offers Received`, `Extent Competed`, `Type of Set Aside`, `Parent Award ID`, `Recipient Parent Name`, `Recipient Parent UEI`, `Award Type`.
**CAGE code: not provided** by any USAspending API endpoint tested (search, award detail, recipient). Set `cage` = null; CAGE is in SAM entity data (needs key; see gaps). DUNS appears only on `/recipient/` (legacy); contract says store only if published, fine but optional.

## Sample business records (first rows, NAICS 336414, DoD, new awards FY26 to 2026-12-05, sorted by obligation)
| PIID | Recipient | UEI | City, ST | Sub-agency | Obligated | PoP start - end | Type |
|---|---|---|---|---|---|---|---|
| W31P4Q26C0013 | LOCKHEED MARTIN CORPORATION | XFJMYSYFJEK4 | Grand Prairie, TX | Dept of the Army | $4,761,000,000 | 2026-04-09 - 2030-08-31 | Definitive contract (PAC-3 missile production) |
| N0001926C1010 | RAYTHEON COMPANY (parent RTX CORPORATION, PPLZG8J3N9D4) | VTEWM5QSE598 | Tucson, AZ | Dept of the Navy (NAVAIR) | $1,608,971,605 | 2026-08-14 - 2030-09-30 | Definitive contract (Tactical Tomahawk) |
| HQ085326CE003 | LOCKHEED MARTIN CORPORATION | XFJMYSYFJEK4 | Grand Prairie, TX | Missile Defense Agency | $842,871,672 | 2026-06-24 - 2036-06-30 | Definitive contract (THAAD) |
| W31P4Q26F0067 | DYNETICS, INC. | FH7ML8E9EWJ7 | (see sample file) | Dept of the Army | $617,164,135 | 2026-04-14 - 2029-11-30 | Delivery order (IDV W31P4Q25D0003) |
| HQ085126CE002 | RAYTHEON COMPANY | VTEWM5QSE598 | Tucson, AZ | Missile Defense Agency | $553,301,945 | 2026-08-07 - 2031-02-28 | Definitive contract |

Single-award check (N0001926C1010): `total_obligation` $1.61B vs `base_and_all_options` $22.9B. Always label `obligated` as obligations to date, and show ceiling separately only where fetched.

## Build plan for the builder (`data/public/fetch/usaspending_awards.py`)
1. Config: agencies = DoD, DHS, NASA; NAICS = the 12 task codes + 334220; award types A,B,C,D; window 2023-10-01 (FY24 start; note FY24 = Oct 2023-Sep 2024) to today. Pull by agency x month window x (all NAICS in one filter), page by `page` until a page returns < 100 rows; sleep 0.6 s between calls; retry 429/5xx with backoff. Raw page JSON streamed to `raw/usaspending_awards/` (deleted after normalising; est. 410k DoD rows x ~1.5 KB = ~600 MB raw, within 3 GB). Make resumable per window (write each window as a .jsonl.part then rename).
2. De-duplicate on `generated_internal_id`. Note an award active in several months appears once per action window if filtering on action date; de-dup keeps latest `Last Modified Date`.
3. Normalise to the contract field names (name, street, city, state, zip5, uei, cage=null, naics, plus the table above). Keep recipient individuals out: sole proprietors in contracts are rare but names are business-registered; drop rows where `Recipient Name` is redacted ("MULTIPLE RECIPIENTS", null) from recipients/web tables (keep in awards, flag).
4. Tables (stage `*.jsonl.gz`):
   - `awards`: all fields above + fiscal_year of Start Date (Oct-Sep FY), `obligated`.
   - `recipients`: group by `uei` (fallback recipient_hash): name, city/state/zip5 (most recent), obligated by FY2024/FY2025/FY2026, award count, agencies, top NAICS. Then enrich top 500 by value via `GET /recipient/{hash}/` for `parent_name`, `parent_uei` (1 req each, ~4 min).
   - `expiring_awards`: `pop_end` between 2026-12-08 and 2028-06-08 (next 18 months), sorted by `obligated` desc. Caveat: `End Date` is the current end including exercised options only; potential end (`potential_end_date`) is only in the detail endpoint: fetch detail for the top 300 only to add `potential_end_date`, `extent_competed`, `type_set_aside`, `number_of_offers_received`, `dod_acquisition_program`, `base_and_all_options`.
   - Exclude IDV master contracts (A-D only), so ceilings aren't confused with obligations.
5. Web file `web/usaspending_awards.json` (<= 2 MB): two row sets or two files. Preferred: one file with `note` explaining rule, `cols` for the 300 expiring awards (award_id, recipient, uei, parent, state, agency, sub_agency, naics, psc, obligated, pop_start, pop_end, vehicle_type, description truncated to 160 chars) and a second block `recipients_top200` (uei, name, parent, state, obligated_fy24/25/26, awards, top naics). If the contract's single `cols/rows` shape is required, emit two files (`usaspending_awards.json` expiring, `usaspending_recipients.json`).
6. Provenance: sources = API endpoints with retrieved date and `source_as_of` = last_updated value; `filters` text above; gaps below.
7. FY semantics: FY2026 = 2025-10-01 to 2026-09-30; "FY2026 to date" ends at the API's `last_updated` date; DoD data lags ~90 days.

## Pitfalls
- `fields` must include the sort key. `NAICS`/`PSC`/locations are dicts, not strings.
- `hasNext` false is not trustworthy for deep pages.
- Parent fields null in search results; CAGE absent everywhere.
- `Award Amount` = obligations to date; ceiling is `base_and_all_options` (detail endpoint only).
- Delivery orders under one IDV share the parent PIID: group by `generated_internal_id`, not PIID.
- `Start Date` may precede or follow `Base Obligation Date`; fiscal year should be derived from the action date used in the filter if precision matters.
- Async download endpoint stalled; treat as unavailable.
- Large DoD windows: keep each slice < 10k rows (monthly x agency x NAICS group) to avoid offset caps.

## SAM.gov (API routes need a key: record in `gaps`, do not fetch)
- Update 2026-12-08: the SAM public monthly entity extract needs no key. The sam_fpds_entities dataset fetches it through the SAM.gov Data Services page's public download endpoint and carries CAGE codes; only the API routes below need a key.
- **Entity Management API / public extract** (https://open.gsa.gov/api/entity-api/): needs a SAM.gov `api_key`. Public data (name, UEI, CAGE, addresses, business types, NAICS, PSC, registration/expiration dates) via a Personal API key from a SAM.gov account or a System Account key with "Read Public". Extract (CSV/JSON) download URLs also require an API key with extract privileges; a plain key may be rejected as not authorised for extracts. Limits: non-federal personal key without role 10 requests/day; with a role 1,000/day; non-federal system account 1,000/day. FOUO (hierarchy, POC email/phone) needs a federal key: out of scope.
  What the API routes need: a SAM.gov Public API Key (free with a SAM.gov account). CAGE does not need it (see the update above); SAM parent/child hierarchy is FOUO and needs a federal system account.
- **Opportunities API** (https://open.gsa.gov/api/get-opportunities-public-api/): `api_key` required on every call; `postedFrom`/`postedTo` (MM/dd/yyyy) required, max one year apart; `limit` max 1000; returns `noticeId, solicitationNumber, title, responseDeadLine, naicsCode, classificationCode, type, active, award, placeOfPerformance, officeAddress, uiLink`. Daily limits depend on account role (numbers not on the page; same table as Entity API, 10/day without a role, 1,000/day with one). This is what would populate Trident's `due_date`, `solicitation_number`, `sam_notice_id/url`. Set those fields null until a key exists.
- Neither source fetched; no key typed, printed or stored.

## Gaps for provenance
- CAGE not published by USAspending; needs SAM Entity extract (key).
- Parent entity only for the top ~500 recipients (via /recipient/), else null.
- DoD awards lag ~90 days; FY2026 to date is incomplete for DoD.
- Potential end date/competition/set-aside only for top 300 expiring (detail endpoint).
- SAM.gov opportunities (open recompete notices, due dates, solicitation numbers) need an API key.
- Bulk download route (async CSV, `files.usaspending.gov/award_data_archive`) not working at time of research.
