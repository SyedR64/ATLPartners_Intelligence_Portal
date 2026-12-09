# fmcsa_all_carriers: interstate property carriers with 3+ power units, with operating authority

Researched and built 2026-12-09. Script: `data/public/fetch/fmcsa_all_carriers.py`. Stage:
`<cache>/stage/fmcsa_all_carriers/carriers.jsonl.gz`. Web: `data/public/web/fmcsa_all_carriers.json`.
Sample (first 50 lines of each pull): `<cache>/raw/fmcsa_all_carriers/sample/`.

Why: the layer's `fmcsa_census` keeps only for-hire carriers with 10+ power units. This dataset widens the carrier
universe to every active interstate property carrier (for-hire, exempt for-hire or private fleet) with 3 or more
power units, and adds every USDOT number the layer already resolved, whatever its size or status. It attaches
operating-authority status (common / contract / broker) and the first authority grant date, which stands in for
company age next to the USDOT add date.

## Sources (all data.transportation.gov, publisher FMCSA, Socrata SODA2, no key, token or login)
| Role | Socrata id | Rows (2026-12-09) | Cadence |
|---|---|---|---|
| Company Census File (base table) | `az4n-8mr2` https://data.transportation.gov/d/az4n-8mr2 | 4,541,497 | daily |
| Carrier - All With History (legacy authority status per docket) | `6eyk-hxee` https://data.transportation.gov/d/6eyk-hxee | 1,860,604 (1,701,464 with a USDOT) | frozen: "last refreshed on 05/14/2026 and will no longer be updated" |
| AuthHist - All With History (authority actions with served dates) | `9mw4-x3tu` https://data.transportation.gov/d/9mw4-x3tu | 4,941,925 (1,566,881 GRANTED rows with a USDOT and a date) | frozen on 05/14/2026 (same statement) |
| Motus Carrier - All With History (current authority) | `inys-ebih` https://data.transportation.gov/d/inys-ebih | about 230k authority rows | daily |

Research ids: `fmcsa_carrier_all_with_history` (6eyk-hxee; the "motus duplicate" is inys-ebih) and
`fmcsa_authority_history` (9mw4-x3tu). Re-checked here: 6eyk-hxee is an authority table (dockets, status flags,
insurance flags, business address); it has no power units, drivers, mileage or MCS-150 fields, so the census is the
base table and 6eyk-hxee is joined to it by USDOT number. Both legacy files say they were frozen on 2026-05-14 even
though Socrata's rowsUpdatedAt still moves daily; `source_as_of` for them is 2026-05-14. The research note's
"OP_AUTH_TYPE" column in 9mw4-x3tu does not exist: the authority type is `mod_col_1` (review correction confirmed).
Dates in 9mw4-x3tu are text `MM/DD/YYYY` (so SoQL min() cannot be used); census dates are text `YYYYMMDD`.

## Access
- `https://data.transportation.gov/resource/<id>.csv?$select=..&$where=..&$order=..&$limit=50000&$offset=..`
  (CSV is about a third the size of JSON). The legacy `/api/views/<id>/rows.csv` export carries a Sunset header for
  2026-12-22; it is not used.
- Unauthenticated calls are throttled ("Too many requests") after a few heavy pages; the script spaces calls >= 2 s
  apart and backs off 15/30/45 s. No app token was created or used.
- Census `dot_number` is a number column (lookups use `dot_number in (1,2,...)`, 300 per call); in the authority
  files it is zero-padded text (`'00085526'`), and `'00000000'` means no USDOT.
- SoQL: `power_units::number >= 3` works; `classdef like '%...%'` works.

## Terms
No licence text is published: Socrata metadata `license` is empty and the Common Core `Rights` field says public.
FMCSA is a US federal agency (17 U.S.C. 105). fmcsa.dot.gov answers scripts with HTTP 403, so FMCSA's own site
terms were not read.

## Schema kept (table `carriers`, one row per USDOT number)
Identity: `dot_number`, `name` (legal name), `dba`, `street`, `city`, `state`, `zip5`, `postal_code`, `country`,
`mc_number`, `dockets`, `name_key`, `match`. Operation: `status`, `carrier_operation` (+`_desc`), `classdef`,
`for_hire`, `exempt_for_hire`, `private_property`, `entity_types`, `business_org`, `hazmat`, `cargo`,
`passenger_operator`. Size (self-reported MCS-150): `power_units`, `truck_units`, `bus_units`, `drivers`,
`cdl_drivers`, `mcs150_date`, `mcs150_miles`, `mcs150_miles_year`, `fleet_figures_plausible`. Age: `add_date`
(USDOT registration), `first_authority_granted`, `first_authority_type`, `latest_authority_granted`,
`authority_grants`. Authority: `auth_common`, `auth_contract`, `auth_broker` (active / inactive / none, best over the
USDOT's dockets), `auth_application_pending`, `auth_property`, `auth_household_goods`, `auth_passenger`,
`auth_private`, `auth_dockets`, `auth_carrier_active`, `motus_active_authority`, `motus_pending_authority`. Dates:
`as_of` (census), `legacy_authority_as_of`, `authority_history_as_of`, `motus_as_of`. Every field's meaning is in the
provenance file.

Never requested: census `company_officer_1/2`, `phone`, `cell_phone`, `fax`, `email_address`, `dun_bradstreet_no`;
authority-file `bus_telno`, `bus_fax`, `mail_*`. Safety rating, review, crash and revocation-pending columns are not
staged. The authority history is read only for GRANTED actions (served date and type).

## What was kept and why
1. Scope (server side): census `status_code='A' AND carrier_operation='A' AND classdef` contains AUTHORIZED FOR HIRE,
   EXEMPT FOR HIRE or PRIVATE PROPERTY `AND power_units >= 3` (220,021 rows of 4,541,497). Passenger operators (more
   buses than trucks, or passengers the only cargo) are then left out.
2. Plus every USDOT number in `<cache>/entity_keys.json.gz` (63,445). 22,955 were not in the scope pull and were
   looked up in the census by number (any status, any size), so companies the layer already knows get fleet size,
   registration date and authority even when they are small, intrastate or inactive (`in_scope` = false).
3. People are not staged (see below). Blank or redacted names are dropped.
Counts measured on the 2026-12-09 run are in the provenance file (`tables.carriers`, `counts`).

## People
A row is dropped (counted, never staged) when census `business_org_desc` is INDIVIDUAL, or when the legal name reads
as a person's name under the shared screen `sam_fpds_entities.person_name_basis` (given names and surnames counted
from the FAA registry's individual registrants). The screen runs on every row whatever the country. A DBA that reads
as a person's name is set to null while the company row stays. `business_org_desc` is blank on about 80% of scope
rows, so most of the screening rests on the name test; names such as `FIRST LAST TRUCKING` are kept because they
carry a business word.

## How it joins
- `dot_number` -> layer entity key `dot` (and `fmcsa_census.carriers.dot_number`).
- `mc_number` / `auth_dockets` -> MC/FF/MX dockets (fmcsa_census brokers, FMC/OTI cross-checks).
- `name_key|zip5`, `name_key|state` -> layer name keys (`match` gives the first key hit: dot, name_zip5,
  name_state).
- `naics` is always null: FMCSA does not publish NAICS; every row is a motor carrier (NAICS 484 by activity).

## Caveats
- Power units, drivers and mileage are self-reported on the MCS-150 and may be years old (`mcs150_date`);
  `fleet_figures_plausible` flags filings that do not add up. The web file ranks only plausible rows.
- Legacy authority status and authority history stop on 2026-05-14. The Motus file is current but covers far fewer
  dockets (about 154k active property-carrier authorities), so an absent Motus row does not mean no authority.
- `first_authority_granted` is the earliest served date of any GRANTED authority action for the USDOT in the legacy
  history; authorities granted after 2026-05-14 are missing, and very old dockets can predate the USDOT link.

## Could not be sourced
- Revenue, lanes, freight spend, customers, NAICS: not published by FMCSA.
- Post-May-2026 authority history (Motus AuthHist `yu5v-wbh6` / `p9yb-q9bt`) was not read in this round.
- SAFER per-carrier snapshots: single-lookup site, not scraped.
