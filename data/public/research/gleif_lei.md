# gleif_lei: GLEIF Legal Entity Identifier Golden Copy (entity resolution, all tools)

Researched 2026-12-08. Sample pull in `<cache>/raw/gleif_lei/sample/` (stats.json, us_sample_rows.json, keyword_entities_active.json, us_parent_links.json, us_entities.jsonl.gz = all 390,719 US rows, 46 MB, a trial of the normaliser).

## Verdict
Fully usable. No key, no sign-up, CC0. One 490 MB download streams in about 1 minute. Value to the portal is as a join spine: LEI -> legal name, state registry entity number (links to the state_registries dataset), US address, and parent LEI. It is NOT an aviation or logistics universe: only about 2,200 active US names match the target keywords, many of them funds or shells.

## Sources (current as of 2026-12-08, publish 16:00 UTC)
Index API (JSON, no key): https://goldencopy.gleif.org/api/v2/golden-copies/publishes/latest (lists current URLs, so the fetcher should read URLs from this index, not hard-code them; the file name carries date and hour).
- Level 1 (who is who): `lei2` full CSV, 3,520,994 records, 514,204,771 bytes zipped (5.12 GB unzipped, one file), CDF 3.1. https://goldencopy.gleif.org/storage/golden-copy-files/2026/12/08/1310780/20261208-1600-gleif-goldencopy-lei2-golden-copy.csv.zip  sha256 bccf0dda617137bcb36bfa54e1bfc8d408254b701afc7679a3f21bd29919fa6b
- Level 2 (who owns whom): `rr` full CSV, 494,848 relationship records, 24,608,125 bytes zipped (246 MB unzipped), RR 2.1. https://goldencopy.gleif.org/storage/golden-copy-files/2026/12/08/1310825/20261208-1600-gleif-goldencopy-rr-golden-copy.csv.zip  sha256 827fc87496622fe50dc5b644021dbb7da392dd610426f864c1e456069dc8bf3e
- Level 2 reporting exceptions: `repex` CSV, 6,533,741 records, 60 MB zipped (reasons an entity has no parent, e.g. NATURAL_PERSONS, NO_KNOWN_PERSON). Not pulled; optional.
- Same files also as JSON (1.08 GB) and XML (1.03 GB); use CSV. Delta files (IntraDay ~3.6k rows, LastDay ~15k, LastWeek, LastMonth 295k rows) exist for the same three types.
- API alternative: https://api.gleif.org/api/v1/lei-records (JSON:API, no key, answered HTTP 200). Fine for single lookups by LEI or name, too slow for bulk.
- Page: https://www.gleif.org/en/lei-data/gleif-golden-copy/download-the-golden-copy

## Terms
GLEIF states its LEI data is open under the Creative Commons CC0 1.0 public-domain dedication (https://www.gleif.org/en/about/open-data and the Terms of Use link on the download page). No attribution needed; we will still cite GLEIF in provenance.

## Cadence
Golden Copy files are republished several times a day (latest publish stamp 2026-12-08 16:00 UTC; GLEIF describes an 8-hour cycle, which I did not re-verify on its page). Weekly or monthly full refresh is plenty for the portal; the nightly job can use the LastDay delta if it wants freshness.

## Schema (lei2 CSV: 338 columns, header row, UTF-8, quoted, 0-based index in brackets)
Repeating groups (other names 1-5, transliterated names 1-5, other addresses 1-5, successor entities, events, validation authorities) are flattened to columns, mostly empty. Columns we use:
- LEI [0]; Entity.LegalName [1]; Entity.OtherEntityNames.OtherEntityName.1..5 [3,6,..] with `.type` (PREVIOUS_LEGAL_NAME, TRADING_OR_OPERATING_NAME, ...)
- Entity.LegalAddress.{FirstAddressLine, AdditionalAddressLine.1-3, City, Region [42], Country [43], PostalCode [44]}; Entity.HeadquartersAddress.* [45-56]. Region is `US-XX` (ISO 3166-2).
- Entity.RegistrationAuthority.RegistrationAuthorityID [187] (e.g. RA000602 = Delaware Division of Corporations, RA000665 = SEC fund series, RA000603 = Florida, RA999999 = none/other) and ...RegistrationAuthorityEntityID [189] (the state registry file number: DE 2114688, FL L25000014789, TX 0803206531). Entity.LegalJurisdiction [190] (US or US-TX).
- Entity.EntityCategory [191] (GENERAL, FUND, BRANCH, SOLE_PROPRIETOR, RESIDENT_GOVERNMENT_ENTITY, INTERNATIONAL_ORGANIZATION); EntitySubCategory [192]
- Entity.LegalForm.EntityLegalFormCode [193] (ISO 20275 ELF code, e.g. HZEH = Delaware LLC, XTIQ = Delaware corporation) + OtherLegalForm [194]
- Entity.EntityStatus [199] (ACTIVE / INACTIVE / NULL), EntityCreationDate [200], EntityExpirationDate/Reason [201-202], SuccessorEntity.1.SuccessorLEI [203]
- Registration.InitialRegistrationDate [313], LastUpdateDate [314], RegistrationStatus [315] (ISSUED / LAPSED / RETIRED / DUPLICATE / ANNULLED / PENDING_*), NextRenewalDate [316], ManagingLOU [317], ValidationSources [318] (FULLY_CORROBORATED, PARTIALLY_CORROBORATED, ENTITY_SUPPLIED_ONLY); ConformityFlag [337]
- No phone, website, email, NAICS, or officer names. EIN is not a column (a few sole-proprietor/plan rows put a tax id in the registration entity id with RA888888; drop RA888888 and RA999999 ids from web files and never store them as `ein`).

rr CSV: Relationship.StartNode.NodeID (child LEI) [0], EndNode.NodeID (parent LEI) [2], RelationshipType [4] (IS_DIRECTLY_CONSOLIDATED_BY, IS_ULTIMATELY_CONSOLIDATED_BY, IS_FUND-MANAGED_BY, IS_SUBFUND_OF, IS_INTERNATIONAL_BRANCH_OF, IS_FEEDER_TO), RelationshipStatus [5] (ACTIVE/INACTIVE/NULL), period dates, Registration.* of the relationship. Whole file: 134,075 active ultimate-parent and 127,898 active direct-parent links.

## Measured (full pass over today's file, filter: legal OR headquarters address country = US)
- Source 3,520,994 -> US kept 390,719 (11.1%): both addresses US 364,136; legal US only 3,083; HQ US only 23,500 (foreign legal entity headquartered here).
- Status: ACTIVE 367,658; INACTIVE 21,401; NULL 1,660. Registration status: LAPSED 214,699 (renewal overdue but entity still ACTIVE; LEI data may be stale), ISSUED 152,999, RETIRED 21,402.
- Category: GENERAL 334,494; FUND 55,021; government 827; sole proprietor 224; branch 141.
- Active by state (legal state, else HQ state): DE 154,241; NY 25,693; CA 22,741; FL 14,201; TX 13,621; MA 13,593; PA 9,663; OH 9,399; IL 9,176; NJ 7,028; MI 6,619; MD 6,311; GA 5,292; NC 4,435; WI 4,293; CT 4,217; VA 4,213; WA 3,473; CO 3,138; no US state 1,222. Full table in stats.json.
- Name keyword hits, whole-word, active US: logistics 542; aviation 386; air 369; fuel 319; transport 116; aircraft 111; aerospace 83; trucking 74; defense 66; jet 64; freight 41; cargo 37; avionics 7 (2,167 distinct rows after overlap). Substring counts (loose, active): leasing 608, airport 273, aero 221, transportation 219, airline 49, airways 44, airlines 35. Substring matching is needed for "transportation", "aeronautical", "airlines".
- Parents: 37,237 active direct/ultimate parent links start at a US LEI; only 30,050 of those parents are themselves in the US file (parent LEI is foreign for the rest, so keep the parent LEI and name lookup separate from the US filter; stage the full parent chain by joining rr against the whole lei2 name column, not just US rows).
- Normalised US file: 390,719 rows, 46 MB gzipped JSONL, built in about 2 minutes with the stdlib csv module reading `unzip -p` through a pipe (no 5 GB extraction on disk; peak raw data on disk 540 MB).

## Sample business rows (active, from the pull; lei | name | legal city, state | registry id)
- 1SG18OX4VFRPUPOX8B07 | GE AVIATION SYSTEMS LLC | Wilmington, DE | RA000602 / 2114688
- 213800ZUAQRBYL67JS90 | HONEYWELL AEROSPACE INC. | Wilmington, DE | RA000602 / 10214632
- 254900O6CSHHXFVXAB50 | PANASONIC AVIONICS CORPORATION | Wilmington, DE | RA000602 / 2237608
- 54930004G7JGHLMV6N60 | Hawaiian Airlines, Inc. | Wilmington, DE | RA000602 / 2583732
- 254900K8YO9RAAU45N73 | TRM AVIONICS LOGISTICS LTD. | Beavercreek, OH | RA000629 / 1053421
- 21380033RB9NEHG23Z51 | KINGDOM LOGISTICS, LLC | Irving, TX | RA000644 / 2015-000696980
- 2549000QD5W4ND8J2O61 | RED BEARD TRUCKING, LLC | Miami, FL | RA000603 / L25000014789
- <lei> | <person> Trucking Company | Akron, OH | RA000629 / <registry id> (a person-named company; its identifiers are left out here too)
- 2549000T5CFDH9S64739 | Sagaponack Aircraft, LLC | East Hartford, CT | RA000600 / 1133844
- 2549002CN90B4NRG6365 | UMMAH AEROSPACE LLC | Tacoma, WA | RA000641 / 605 999 951
Full normalised rows (all fields, both addresses, other names) are in us_sample_rows.json.

## Pitfalls
1. Delaware dominates (about 42% of active US rows) because the registered address is often a registered-agent address (1209 Orange St, Wilmington). The HQ address of a fund can also be a care-of address in another state while Region shows the sponsor's state: the first sample row has city WILMINGTON, zip 19801, region US-MA. Treat state from the address whose Country is US and never combine city from one address with state from another (my first-pass keyword file mixed legal city with HQ state, e.g. a Swiss legal address labelled NJ; the build script must carry a state per address).
2. About 55k US rows are funds, ETFs and trusts, plus 401(k) plans and securitisation vehicles ("Oakstar Cargo Opportunities", "WisdomTree Global Defense Fund", "ATLAS AVIATION LLC 401K PLAN"). Keyword hits include these; keep `category` and drop FUND and RA000665 (SEC fund series) from any business view.
3. LEI is paid for and renewed yearly, so coverage is skewed to larger or financially active companies (lessors, SPVs, banks, public companies); small repair stations and small truckers are mostly absent. 214,699 US rows are LAPSED: the entity may be alive but details are not re-validated. Use for resolution, not as a company census.
4. ConformityFlag NON_CONFORMING for 242,666 US rows: names and addresses are as filed, may be upper/lower mixed and carry c/o lines. Normalise names (upper-case, strip punctuation and suffixes) for matching.
5. Postal codes can be zip+4 or non-numeric; take the leading 5 digits only, else null. 1,222 active US rows have no `US-XX` region (state null).
6. Word-boundary matching of "air" is noisy (Air Liquide, "Air" in names of funds); substring matching is far noisier ("repair", "fair"). Do not use bare "air" as a business signal without an aviation co-term or an FAA/DOT key.
7. Legal-form codes are ISO 20275 and need the ELF code list for human names (not pulled; the code alone is fine for the tool). Registration authority codes map via the GLEIF RA list (https://www.gleif.org/en/about-lei/code-lists/gleif-registration-authorities-list); not pulled.
8. Registration ids from RA888888/RA999999 (other / no registry) are free text and may be tax ids: exclude them from web files.
9. Keep individuals out: SOLE_PROPRIETOR (224 US) rows are people; drop from web files per contract.

## Build plan (for `data/public/fetch/gleif_lei.py`, python3.9 stdlib only)
1. GET the latest index, read lei2 and rr CSV URLs and publish_date; download both zips to `raw/gleif_lei/` with a plain User-Agent (about 540 MB); record bytes and sha256.
2. Stream `unzip -p` (or zipfile.ZipFile.open) into csv.reader (set csv.field_size_limit high); map columns by header name, not index.
3. Stage tables in `stage/gleif_lei/`: `entities.jsonl.gz` (the 390,719 US rows; fields: lei, name, other_names[], legal_form_code, category, entity_status, registration_status, jurisdiction, reg_authority_id, reg_entity_id, legal{street,city,state,zip5,country}, hq{...}, initial_registration_date, last_update, next_renewal, managing_lou, validation_sources); `parents.jsonl.gz` (child_lei, parent_lei, parent_name, parent_country, type direct/ultimate, only ACTIVE); `keyword_hits.jsonl.gz` (flag columns per keyword). Parent names come from a second pass keeping `LEI -> name,country` for only the parent LEIs that are needed (a 37k-entry dict, fits memory).
4. `ein` and `duns` are never present; leave out RA888888/RA999999 ids and sole proprietors from web files.
5. Web file (<= 2 MB): `counts_by_state` (active, general-category, non-fund) and the top keyword entities ranked by active status, non-fund category, ISSUED registration, then name; cols: lei, name, city, state, zip5, reg_authority_id, reg_entity_id, parent_lei, keywords. State the rule in `note`.
6. Provenance: sources with sha256 and `source_as_of` = publish_date 2026-12-08 16:00 UTC; licence CC0; refresh "several times daily, rebuild weekly"; gaps: repex not used, no phone/web/NAICS, RA name list not pulled, 55k funds filtered from the web view only (kept in stage).
7. Join keys for entity resolution: `lei`, normalised `name` + `other_names`, (`reg_authority_id`,`reg_entity_id`) to state_registries file numbers (observed: RA000602 = Delaware, RA000603 = Florida; Texas rows appear under both RA000637 and RA000644, so map via the RA list), `zip5` and street for address matching. After the run delete `raw/gleif_lei/*.zip`.
