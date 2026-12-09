# state_registries_ext: Iowa, Pennsylvania and Virginia business-entity registries

Extends `state_registries` (NY, CO, OR, CT, TX) with three more states, using the same keyword rule and the same
entity columns so `resolve.py` can read the table the way it reads `state_registries.entities`. Rows are also kept
when the name matches a company the layer already resolved, even without a keyword.

## Sources (all keyless; re-fetched and checked on 2026-12-09)

| State | Source | Access | Publisher date |
|---|---|---|---|
| IA | Active Iowa Business Entities, Iowa Data Hub dataset 554 (Iowa Secretary of State). Bulk: `https://idh-be.iowa.gov/api/v1/datasets/554/rows.csv`; metadata: `https://idh-be.iowa.gov/api/v1/datasets/554/` | ZIP (about 106 MB) with one CSV; the server ignores Range, so the whole ZIP is downloaded, read once, deleted | metadata `lastUpdated` (2026-12-08 at fetch) |
| PA | Registered Businesses in PA, Current by County (Department of State), `https://data.pa.gov/resource/xvd7-5r2c.csv` | SODA CSV pages of 50,000 rows, `$order=:id`, 1 request/s, entity columns only via `$select`; streamed, not saved | portal `rowsUpdatedAt` (2026-12-03 at fetch) |
| VA | Virginia State Corporation Commission entity files on data.virginia.gov (CKAN): `llc.csv` (420.7 MB), `corp.xlsx` (90.2 MB), `lp.xlsx` (2.3 MB), `bt.xlsx` (0.3 MB) | llc.csv streamed and filtered while reading, never saved; xlsx files downloaded, parsed with zipfile + iterparse, deleted | HTTP Last-Modified: corp/LP/BT 2024-11-14, LLC 2024-12-02 |

GLEIF registration-authority codes (from the keyless `https://api.gleif.org/api/v1/registration-authorities` list),
recorded in provenance so a GLEIF LEI's `reg_entity_id` can join to `entity_id`:

- IA `RA000606` Business Services Division (Secretary of State): Iowa corp_number.
- PA `RA000632` Pennsylvania Department of State: filing number. The registry pads to 10 digits (`0000368327`),
  GLEIF publishes without leading zeros (`368327`): compare with leading zeros stripped.
- VA `RA000639` State Corporation Commission: SCC EntityID (`05548722`, `L0181216`, `S8483689`), same form as GLEIF.

The script counts, per state, how many registry ids also appear as a GLEIF `reg_entity_id` under that authority
(`gleif_reg_id_in_registry` in provenance).

## Schema (columns read)

- IA CSV: corp_number, legal_name, corporation_type (`code - label`), effective_date, ho_address_1/2, ho_city,
  ho_state, ho_zip, ho_country, ho_latitude, ho_longitude (geocoded by the Data Hub). Not read: registered_agent,
  ra_* and home_office (a care-of name).
- PA SODA: business_name_source_ (name as entered), filing_number, address_line1/2, city, state, zip,
  typeofbusinessregistration, creationdate, shortcountyname, georeferenced_latitude__longitude. Never requested:
  party_type, last_name, middle_name, first_name (officers). One row per officer, so rows are grouped per filing_number.
- VA files (same header in all four): EntityID (tab-prefixed, space-padded), Name, Status, StatusReason, Status Date,
  IncorpDate, IncorpState, IndustryCode (SCC's own code list, not NAICS), Street1/2, City, State (full name), Zip.
  Dates are M/D/YYYY or ISO in the CSV and Excel serial numbers in the xlsx files. Not read: RA-* columns, share and
  series columns. The Officer file is never fetched.

## Stage table `entities`

Same columns as `state_registries.entities` (`registry_state` = state of registry, `entity_id` = registry id, `name`,
`type`, `status`, `formed`, `street`, `city`, `state`, `zip5`, `country`, `addr_kind`, `jurisdiction`, `kw`, `county`,
`lat`, `lon`) plus `name_key` (resolve.nm), `match`, `kept_by`, `status_reason`, `status_date`, `va_industry_code`.
Field meanings are in the provenance file.

## What was kept and why

1. Keyword: a whole-word token of the name is a variant of one of the 15 keywords in `state_registries.KEYWORD_VARIANTS`
   (imported, so the two datasets cannot drift apart).
2. Entity-key match: `nm(name)|zip5` in `name_zip5`, else `nm(name)|address state`, else `nm(name)|registry state`
   in `name_state` of `entity_keys.json.gz`. This keeps known companies registered in IA, PA or VA under names with
   no sector keyword.
3. Status: all statuses kept, as in `state_registries`, except Virginia filings whose StatusReason is `Rejected`
   (rejected filings, never entities). IA and PA publish active/current lists only.
4. People: candidates whose name reads as a person's name (shared `sam_fpds_entities.person_name_basis`) are not staged;
   blank or redacted names are dropped. Street lines lose care-of prefixes and name-like prefixes before the house
   number or PO box. Only counts go to provenance.

## Measured on the 2026-12-09 run

| State | Rows read | Distinct ids | Kept | Keyword | Entity key only | Matched name_zip5 | Matched name_state | GLEIF ids in registry |
|---|---|---|---|---|---|---|---|---|
| IA | 354,368 | 354,368 | 12,483 | 8,598 | 3,885 | 4,166 | 645 | 1,068 |
| PA | 4,221,176 (one row per officer) | 2,395,094 | 62,539 | 58,330 | 4,209 | 4,362 | 1,946 | 6,170 |
| VA | 1,528,657 (LLC 1,048,575; corp 465,855; LP 12,627; BT 1,600) | 1,506,229 | 47,158 | 36,766 | 10,392 | 8,941 | 2,954 | 3,167 |

Total staged: 122,180 entities; 23,014 match an entity key (17,469 name_zip5, 5,545 name_state). One PA candidate
was dropped by the person-name screen; 116 rejected VA filings were dropped; no blank or redacted names were found.

## Terms

- IA: CC BY 4.0 (Data Hub metadata); attribution to the Iowa Secretary of State / Iowa Data Hub.
- PA: Public Domain U.S. Government (portal licence field).
- VA: CKAN `license_id` is `notspecified`; no terms are published with the files, so redistribution terms are unconfirmed.

## Cadence

IA monthly; PA monthly; VA not stated (the portal files are static snapshots from late 2024).

## Caveats

- Virginia's portal files are about two years old; newer Virginia entities are missing and statuses may be stale.
- Virginia llc.csv holds exactly 1,048,575 data rows, Excel's row limit: the publisher's export looks truncated, so
  Virginia LLCs past that row are missing (the script reads every byte of the file).
- Iowa effective dates are kept as published; a few are future (delayed-effective filings).
- Pennsylvania has no status column, and the publisher says the list shows more active businesses than exist.
  Its single address is not labelled (often the registered office) and may not be the operating site.
- Iowa lists active entities only; some rows have no home-office address.
- No NAICS, UEI, CAGE or DOT number in any of the three, so sector filtering is by name keyword and matching is by
  name + ZIP or state. Keyword matching includes off-sector names ('air' in HVAC, 'defense' in legal services) and
  misses fused brand names.

## How it joins

- `name_key` + `zip5` / `state` to resolved entities (the `match` column says which key matched first).
- `entity_id` to GLEIF `reg_entity_id` under the RA codes above.
- `registry_state` + `entity_id` is unique in the table.

## Not sourced

- Virginia General Partnership, Officer, Name History, Amendment, Merger and Reserved Name files (not entity rows,
  or people).
- A fresher Virginia bulk file: the SCC's own data-sales download was not used.
