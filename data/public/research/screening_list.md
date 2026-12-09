# screening_list: Consolidated Screening List (organisations only), exclusion flag

Trade screening list used only to leave listed companies out of target lists. It is never shown in the portal and
never published: this dataset has no web file. The stage table is read by the target-list builder only.

## Source
- Publisher: International Trade Administration, U.S. Department of Commerce (trade.gov).
- Landing page: https://www.trade.gov/consolidated-screening-list
- File used: https://data.trade.gov/downloadable_consolidated_screening_list/v1/consolidated.json (keyless GET;
  34,267,380 bytes on 2026-12-09). The CSV variant (`consolidated.csv`, 16,991,267 bytes) holds the same 26,307 rows;
  the JSON is used because it gives each address as structured parts (address, city, state, postal_code, country)
  and lists every constituent list with its last-updated time (`sources_used`).
- HEAD requests on this host return 404; GET works (checked 2026-12-09).
- The trade.gov search API needs a subscription key and is not used.

## Schema (source)
`results[]`: id, source (list title), entity_number, type (Entity / Individual / Vessel / Aircraft, or blank), programs,
name, title, addresses[] {address, city, state, postal_code, country}, federal_register_notice, start_date, end_date,
standard_order, license_requirement, license_policy, call_sign, vessel fields, remarks, source_list_url, alt_names[],
citizenships, dates_of_birth, nationalities, places_of_birth, source_information_url, ids[].
Top level: `search_performed_at` (file build time), `sources_used[]` {source, source_last_updated, import_rate},
`total`.

Constituent lists in the 2026-12-09 file (rows): SDN 19,600; EL 3,426; DPL 1,599; DTC 801; UVL 222; SSI 286;
ACN 100; PLC 78; MEU 70; CMIC 68; NS-MBS 56; CAP 1; FSE 0. The Treasury lists fill `type`; the Commerce and State lists
(EL, DPL, DTC, UVL, MEU, ACN) leave it blank and mix organisations with people.

## Terms and cadence
U.S. Government work, offered openly with no key or login. The page describes the files as an aid for electronic
screening and points to the official lists as the reference. The publisher re-imports each list hourly; the file's
Last-Modified changes daily or more often. Re-run the script before each target-list build.

## What was kept and why
One stage row per organisation list entry (`<cache>/stage/screening_list/entities.jsonl.gz`, 14,121 rows):
- type Entity: 10,480 kept (27 Treasury Entity rows whose name reads as a person's name were not staged).
- type blank: 3,641 kept, only when the name carries an organisation marker: a company form or organisation word
  (CO, LTD, LLC, OOO, GMBH, COMPANY, INSTITUTE, transliterated forms such as AKTSIONERNOE OBSHCHESTVO or ANONIM
  SIRKETI), an organisation stem on a word of six or more letters (TECHNO-, -TECH, -TRONIC ...) or a digit; one- and
  two-letter forms count only near the end of the name. 1,820 blank-type entries without a marker were not staged
  (treated as possible people), and 19 placeholder 'Address NN' location entries were dropped.
- Not staged: 7,676 Individual entries, 1,906 Vessel and Aircraft entries, and any entry whose name reads as a person's
  name by the shared screen (`sam_fpds_entities.person_name_basis`, tested for every country; 765 in all). 74 alternate
  names that read as a person's name were left out of `alt_names`. 10,261 person rows in all were not staged.
- No sector filter: an exclusion screen should cover every listed organisation.

Stage fields: name, alt_names (list), street, city, state (US 2-letter), zip5 (US), country (primary address: first
US address, else first address), addresses (all, structured), list_code (EL, SDN, MEU ...), entry_id (file row id),
kept_basis, name_key and alt_name_keys (`resolve.nm`), match, name_key_hit, as_of (list last-updated date).
Never staged: dates or places of birth, citizenships, nationalities, titles, ids (registration numbers, ID documents,
websites, contact details), remarks, programmes, notices, dates, licence text, vessel fields.

## How it joins
No UEI, CAGE, DUNS or DOT number is published. `match` tests name_key and every alt_name_key against the layer's
entity keys with every US address: `name_zip5` then `name_state`. On 2026-12-09: 1 row matches (name_state 1,
name_zip5 0). Most entries have only non-US addresses (RU, CN, IR, AE, MX lead), so place-based matches are rare.
`name_key_hit` marks rows whose name or alternate name equals the normalised name of a resolved company in any place
(199 rows); these are name-only and can be false positives, so a reviewer should confirm before excluding.

## Caveats and gaps
- An organisation can appear once per list it is on (e.g. SDN and SSI); rows are list entries, not de-duplicated.
- Blank-type entries with brand-only names (no organisation word) are missing from the flag.
- Name-only matching is a screen, not a conclusion.
- The keyed search API was not used.
