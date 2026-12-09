# sbir_awards: SBIR/STTR award data (no-abstract file)

## Source
- Publisher: U.S. Small Business Administration, SBIR/STTR program (sbir.gov). Landing page: https://www.sbir.gov/data-resources
- File: https://data.www.sbir.gov/mod_awarddatapublic_no_abstract/award_data_no_abstract.csv
  (one CSV, UTF-8 with BOM, 41 columns, 91,593,302 bytes, HTTP Last-Modified 2026-12-01, retrieved 2026-12-09,
  sha256 75a191fe...4ded). No key, login or account; a plain GET with User-Agent `ATL-public-data/1.0` works.
- 219,784 award rows (counted), award years 1983-2026.
- The larger `award_data.csv` (with abstracts, no UEI, staler) was not used.

## Schema (41 columns)
Company, Award Title, Agency, Branch, Phase, Program, Agency Tracking Number, Contract, Proposal Award Date, Contract
End Date, Solicitation Number, Solicitation Year, Solicitation Close Date, Proposal Receipt Date, Date of Notification,
Topic Code, Award Year, Award Amount, UEI, Duns, HUBZone Owned, Socially and Economically Disadvantaged, Woman Owned,
Number Employees, Company Website, Address1, Address2, City, State (full state name), Zip (ZIP or ZIP+4), then the
person columns Contact Name/Title/Phone/Email, PI Name/Title/Phone/Email, RI Name, RI POC Name, RI POC Phone.

Agency values seen: Department of Defense (105,822 rows), HHS (49,834), NASA (19,485), Energy (16,611), NSF (15,691),
Agriculture (4,212), EPA (2,060), Commerce (1,916), Education (1,456), Transportation (1,324), Homeland Security (1,190),
Nuclear Regulatory Commission (168), Interior (15). Phases: Phase I, Phase II, Phase II - Direct to Phase II.
Programs: SBIR, STTR. Dates are already ISO (YYYY-MM-DD) where given.

## Terms and cadence
U.S. federal government data published by SBA; no licence restriction or reuse terms were found. The file is refreshed
roughly monthly (Last-Modified is recorded as `source_as_of`). Re-run `data/public/fetch/sbir_awards.py` to re-pull the
whole file; it is small enough to download (streamed in 1 MB chunks), parse and delete in about a minute.

## What was kept and why
- Rows whose Agency is DOD, NASA, DOT, DHS or DOE (the agencies that fund aerospace, defense, transport and energy
  technology work), plus rows from any agency whose firm already matches a resolved entity of the layer (UEI; else
  normalised name + ZIP5; else normalised name + state). SBIR has no NAICS column, so the sector NAICS list cannot be
  applied. 155,703 rows passed this filter: 144,184 by agency and 11,268 by entity match only (HHS, NSF, USDA ...).
- Person screen: there is no individual / sole-proprietor flag in the source. Firm names that read as a person's name
  under the shared screen (`sam_fpds_entities.person_name_basis`, e.g. 'FIRST M LAST') were not staged: 251 rows
  (initial 94, given_name 132, given_first 25). No blank or redacted firm names were found.
- 155,452 award rows and 18,516 firms were staged.
- Never copied: every Contact / PI / RI person column (names, titles, phones, emails) and the ownership-demographic flags
  (HUBZone Owned, Socially and Economically Disadvantaged, Woman Owned). 272 Company Website values that held an email
  address or had no dot were set to null.

## Tables (stage)
- `awards.jsonl.gz`: one row per kept award. name, name_key (resolve.nm), uei, duns, street, street2, city, state
  (2-letter, converted from the full name), zip5, country, website, agency, agency_short, branch, program, phase,
  award_title, topic_code, contract, agency_tracking_number, solicitation_number, solicitation_year,
  proposal_award_date, contract_end_date, award_year, award_amount (USD), number_employees (as reported on that award),
  match.
- `firms.jsonl.gz`: rollup per UEI, else per name_key + zip5. awards, phase2_awards, total_amount,
  sector_agency_amount (DOD/NASA/DOT/DHS/DOE only), agencies, programs, first/latest award year, number_employees on
  the latest award that reports one and its year (number_employees_year), address of the latest award, match.

## Web file
`data/public/web/sbir_awards.json`: firms whose latest award year is 2015 or later, the 1,500 largest by award amount
from DOD, NASA, DOT, DHS and DOE. Columns: name, city, state, zip5, agencies, awards, phase2_awards, total_amount,
first/latest award year, number_employees, number_employees_year. No UEI, DUNS or contract numbers.

## How it joins (keys) and measured match rate
- Keys: uei (present on 121,793 of 155,452 kept awards), duns (older awards), name_key + zip5, name_key + state, website.
- Kept award rows matching an entity key of the layer (entity_keys.json.gz built 2026-12-09): uei 94,939,
  name_zip5 573, name_state 833, none 59,107 (62.0% matched).
- Firms: uei 5,790, name_zip5 123, name_state 109, none 12,494 of 18,516 (32.5% matched). Unmatched firms are not
  yet in the layer (not checked further here); they are candidates for new entities.

## Caveats
- Number Employees is self-reported at application time; firms whose latest award is old carry an old headcount (the
  year is kept beside it). 190 award rows report 0 employees; values run up to 6,275 (SBIR's size limit is 500
  including affiliates, so values above it may reflect a corporate family or an entry error; not checked).
- Awards before UEI (2022) often lack it; those firms group on name + ZIP5, so a renamed or moved firm can appear twice.
- Award Amount is the amount awarded, not obligated or spent. 22 rows have no amount.
- 2 rows give the Marshall Islands as State; state is null there.
- zip5 is null on 5,858 kept rows (blank or not a ZIP shape).

## Could not be sourced
- No NAICS per award or firm (use the SAM / USAspending join via UEI for that).
- Abstracts (only in the larger file) were not used.
