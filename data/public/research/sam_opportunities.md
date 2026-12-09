# sam_opportunities: SAM.gov Contract Opportunities (bid notices and award notices), keyless

Researched and built 2026-12-09. Fills the defense tool's bid-notice gap (hole 3) without an API key.
Research ids: `sam_contract_opps_full_csv`, `sam_contract_opps_archived_by_fy`.

## Source

Publisher: U.S. General Services Administration, SAM.gov Data Services. Public S3 bucket `falextracts`
(object metadata `privacy: Public`), no key, no login. Landing page:
https://sam.gov/data-services/Contract%20Opportunities/datagov?privacy=Public

| File | URL | Bytes | Rows | Kept | Publisher stamp |
|---|---|---|---|---|---|
| Current active notices | https://s3.amazonaws.com/falextracts/Contract%20Opportunities/datagov/ContractOpportunitiesFullCSV.csv | 227,543,706 | 73,040 | 17,137 | 2026-12-08 |
| FY2027 archive (partial year, Oct 2026 on) | https://s3.amazonaws.com/falextracts/Contract%20Opportunities/Archived%20Data/FY2027_archived_opportunities.csv | 74,424,771 | 29,622 | 6,336 | 2026-12-06 |
| FY2026 archive (most recent complete FY) | https://s3.amazonaws.com/falextracts/Contract%20Opportunities/Archived%20Data/FY2026_archived_opportunities.csv | 1,074,293,185 | 377,431 | 75,808 | 2026-12-06 |

Measured by full streaming passes on 2026-12-09 (no raw file written to disk; each file is read over HTTP with
byte-range resume and filtered row by row). The publisher stamp is the S3 object metadata `lastmodifieddate`.

Archive file names come from the keyless listing
https://sam.gov/api/prod/fileextractservices/v1/api/listfiles?domain=Contract%20Opportunities/Archived%20Data
(it returns HTTP 406 if the request sends `Accept: application/json`; send no Accept header). On 2026-12-09 it listed
FY1969 ... FY2027 plus tiny FY2029/FY2030 stubs; FY2020-FY2025 are each about 1.1 GB.

## Terms and cadence

- Public federal data (U.S. Government work, 17 U.S.C. 105). SAM.gov terms of use: https://sam.gov/about/terms-of-use
  (not read in full). The research notes' review rechecked the same URLs; both agree with what was fetched here.
- Current file: rewritten nightly (Last-Modified 2026-12-09 04:30 GMT, metadata date 2026-12-08).
  Archive files: rewritten periodically (all on 2026-12-06).

## Schema (47 columns, verified)

`NoticeId, Title, Sol#, Department/Ind.Agency, CGAC, Sub-Tier, FPDS Code, Office, AAC Code, PostedDate, Type, BaseType,
ArchiveType, ArchiveDate, SetASideCode, SetASide, ResponseDeadLine, NaicsCode, ClassificationCode, PopStreetAddress,
PopCity, PopState, PopZip, PopCountry, Active, AwardNumber, AwardDate, Award$, Awardee, PrimaryContactTitle,
PrimaryContactFullname, PrimaryContactEmail, PrimaryContactPhone, PrimaryContactFax, SecondaryContactTitle,
SecondaryContactFullname, SecondaryContactEmail, SecondaryContactPhone, SecondaryContactFax, OrganizationType, State,
City, ZipCode, CountryCode, AdditionalInfoLink, Link, Description`

- Encoding: UTF-8 with stray Windows-1252 bytes (smart quotes 0x91-0x97); decoded per byte as cp1252 when not valid UTF-8.
  Description holds long text with embedded newlines (quoted); `csv` handles it.
- Dates: PostedDate `YYYY-MM-DD HH:MM:SS`; ResponseDeadLine `YYYY-MM-DDTHH:MM:SS-07:00`, plain dates or blank;
  AwardDate mostly plain dates. All staged as the ISO calendar date as published (offset not applied).
- NaicsCode: usually 6 digits, a few notices give 2-5 digits. ClassificationCode (PSC): 4 characters, or only the
  2-character group on many notices.
- Award$: plain number in almost all award rows; a few have `$` and commas (parsed), one row is free text (null);
  the fill value 999999999999 is staged as null. Amounts include IDIQ / multiple-award ceilings in the tens of billions.
- Awardee: free text. Formats: name alone (older and archived rows, e.g. `ACME AEROSPACE INC`), `NAME City ST 12345 USA`,
  `NAME 123 STREET City ST 12345-6789 USA`, `NAME CITY 12345`. No UEI, CAGE or DUNS column.
- State / City / ZipCode / CountryCode are the contracting office's address, not the awardee's.

## What was kept and why

A notice is kept when its NAICS is in the layer's sector list (prefixes 3364, 4811, 4812, 4881, 484, 4885, 4931, 492,
48832, 48833 and the exact codes listed in the provenance file), or its PSC starts with 15, 16, 17, 28, 29, J015,
J016, J017, J028, J029, K015, K016, L015, L016, V1 or V2 (aircraft, airframe parts and components, ground handling
equipment, engines and accessories, their maintenance/modification/technical support, transport of things and travel),
or it is an award notice whose parsed awardee name + ZIP5 or name + state is a resolved entity key.
Files are read current first, then FY2027, then FY2026; a notice id already seen is skipped (27 cross-file repeats).

Kept 99,281 notices of 480,093 rows read: by NAICS only 42,849, NAICS+PSC 27,152, PSC only 14,574, entity match only
10,419, NAICS+entity 3,067, NAICS+PSC+entity 979, PSC+entity 241. Biggest NAICS: 336413 (other aircraft parts),
541330 (engineering services), 334511, 811310, 336412, 334220, 541715, 332994, 561210, 336411.

Tables (stage):
- `notices` (99,281): notice id, title, solicitation number, type, base type, archive type, posted date, response
  deadline, archive date, active flag, department / sub-tier / office names, NAICS, PSC, set-aside, place-of-performance
  city / state / ZIP5 / country, award number / date / amount and parsed awardee name / city / state / ZIP5 / country
  (award notices), sam.gov link, `kept_by`, source file.
- `awards` (28,662): award notices with a company awardee: name, street, city, state, zip5, country, uei (always null),
  name_key = resolve.nm(name), match, name_key_known, awardee_parse, award amount / date / year, award number, NAICS, PSC,
  agency names, set-aside, title.

Entity match (awards): name_zip5 14,100, name_state 606, none 13,956 (51% matched). Among awards kept by sector
NAICS/PSC alone (18,243): name_zip5 4,148, name_state 139. 12,266 awards carry the name alone (no ZIP or state to match
on); `name_key_known` (name equals a resolved entity's normalised name anywhere) is true for 26,140 awards.

Web file: active Solicitation / Combined Synopsis/Solicitation / Presolicitation / Sources Sought notices in the sector
NAICS/PSC whose response deadline is on or after 2026-12-09, nearest deadline first, 1,500 of 2,736 (deadlines
2026-12-09 to 2026-12-28 in this cut). Columns: deadline, title, type, agency, naics, psc, set_aside, state, posted, link.
Notices whose title or department carries a topic the layer keeps out of web files are left out (10); a sub-tier name
carrying one is not shown.

## People

- Contact columns (titles, full names, e-mails, phones, faxes of contracting officers), the office street address
  and Description are never read into the stage.
- Award notices whose awardee reads as a person are not staged (112 dropped): shared screen
  `sam_fpds_entities.person_name_basis` (initial 8, given_name 31, given_first 6) plus an extra rule for this source,
  `plain_name_unmatched` (67): two or three letters-only words, no business or legal-form word, and no entity-key match.
  The extra rule was added because the shared screen missed `LAST, FIRST` forms and given names outside the FAA-derived
  list; it also drops a few short company names given without suffix or address (accepted loss).
- Blank, bare-ZIP or placeholder awardees (N/A, NONE, VARIOUS ..., MULTIPLE ..., REDACTED ...) give no awards row (278).

## How it joins

- `awards.name_key` + `zip5` / `state` -> entity keys (`name_zip5`, `name_state`); `match` records which.
- `award_number` = FPDS / USAspending PIID (joins `usaspending_awards`; that would add the awardee UEI).
- `naics`, `psc` for sector roll-ups; `notice_id` / `sol_number` for notice-level joins.

## Caveats and gaps

- No awardee UEI in this extract; matching is name-based. Awardee parsing splits name and city heuristically
  (`awardee_parse` = unsplit for 114 rows where the city may remain inside the name).
- The current file holds only active notices; archived notices come from the fiscal-year files. FY2020-FY2025 archives
  were not read (re-run with `--archive-fy 2025,2026,2027` to add them; about 1.1 GB each, streamed).
- Award amounts are as entered and include contract ceilings; sum with care.
- The SAM.gov Get Opportunities API needs a key and was not used.
- The web cut is the 1,500 nearest deadlines, so it covers about three weeks ahead; the stage holds all open notices.

Re-run: `python3 data/public/fetch/sam_opportunities.py` (about 2 minutes; nothing written to raw).
