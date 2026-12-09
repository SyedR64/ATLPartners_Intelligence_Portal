# bts_carrier_stats: BTS Form 41 carrier statistics (employees, operating revenue, fleet count and age)

## Source
Bureau of Transportation Statistics (US DOT), "Aviation Facts & Figures" (AFF) views on data.bts.gov (Socrata).
Three small CSV exports, keyless, fetched whole:

| Table | Socrata view | Form 41 schedule | CSV export |
|---|---|---|---|
| employees | AFF - P1a Employees Summary, https://data.bts.gov/d/em9t-xx9j | P-1(a), average annual employment | https://data.bts.gov/api/views/em9t-xx9j/rows.csv?accessType=DOWNLOAD |
| operating_revenue | AFF - P12 Operating Revenues by Carrier, https://data.bts.gov/d/9tn7-rkk2 | P-1.2 operating revenues | https://data.bts.gov/api/views/9tn7-rkk2/rows.csv?accessType=DOWNLOAD |
| fleet_age | AFF - Aircraft Fleet Age by Carrier, https://data.bts.gov/d/hinw-eisy | B-43 inventory summary | https://data.bts.gov/api/views/hinw-eisy/rows.csv?accessType=DOWNLOAD |

Each file's own as-of date is the view's `rowsUpdatedAt` from `https://data.bts.gov/api/views/<id>.json`.
At retrieval (2026-12-09): employees 2026-10-27, operating revenue 2026-10-27, fleet age 2024-12-12
(the fleet-age view's metadata was touched 2026-09-29, but its rows were last updated 2024-12-12 and the data ends in 2023).

## Schema (as published)
- employees: `YEAR, UNIQUE_CARRIER_NAME, Full Time Employees, Part Time Employees, Total Employees,
  Full-Time Equivalent Employees`. 799 rows, years 2014 to 2025 plus `2026M1-8`. No carrier code.
- operating_revenue: `YEAR, UNIQUE_CARRIER, Total, Atlantic (Scheduled), Domestic (Scheduled), International (Charter),
  Latin America (Scheduled), Pacific (Scheduled), Domestic (Charter), CARRIER_NAME`. 697 rows, 2014 to 2025 plus
  `2026Q1-2`. Units checked: US dollars, not thousands (a large network carrier's 2024 Total is about $61.8 billion,
  in line with its published annual revenue). Blank entity cells mean nothing reported for that entity; every row's
  entity columns add up to Total (checked in the script, 0 mismatches).
- fleet_age: `UNIQUE_CARRIER_NAME, YEAR, Number Of Aircraft, Average Year of Manufacture, Oldest Year of Manufacture,
  Youngest Year of Manufacture, Average Age, Oldest Age, Youngest Age`. 1,155 rows, 2006 to 2023. No carrier code.

`YEAR` is text and mixes full years with partial periods (`2026M1-8` = months 1 to 8, `2026Q1-2` = quarters 1 and 2).
The script stores `period` as published plus `year`, `months`, `partial_year` and `as_of` (last day of the period).
Partial periods must not be compared directly with full years.

## Terms
Socrata licence field: "Public Domain U.S. Government" (https://www.usa.gov/government-works). Attribution:
U.S. DOT/Bureau of Transportation Statistics.

## Cadence
Employees and revenue are refreshed as BTS releases Form 41 data (quarterly financials, monthly employment), last on
2026-10-27. Fleet age is nominally annual but has not been updated since 2024-12-12.

## What was kept and why
Every Form 41 filer is a certificated air carrier (NAICS 481xxx, inside the aviation sector), so all rows are kept
except rows with a blank or redacted carrier name (employees 3, fleet age 2) and rows whose name reads as a person's
name by the shared screen (0 in this run). No naics is staged because the source publishes none.

Stage tables (`<cache>/stage/bts_carrier_stats/`): `employees.jsonl.gz` (796 rows), `operating_revenue.jsonl.gz`
(697), `fleet_age.jsonl.gz` (1,153). Web file: 58 carriers with revenue or employee rows for 2024 or later, ranked by
latest full-year operating revenue then FTE, with the latest full-year and year-to-date figures and the latest fleet
count and average age.

## How it joins
- `unique_carrier`: the DOT carrier code. Published in operating_revenue. For employees and fleet_age (names only) it is
  bridged by name: exact name in the revenue table (same year, then any year), exact T-100 name, same `name_key`, then a
  looser legal-name key (part before d/b/a, AIRLINES read as AIRLINE), the last only for years the revenue table covers
  so a code later reused by a merged carrier is not pinned on an older filer. `carrier_link` records the method; rows
  with no unambiguous bridge keep `unique_carrier` null (employees 45 rows, fleet age 251, mostly carriers that ceased
  before 2014).
- T-100: `unique_carrier` equals the bts_t100 stage's `unique_carrier` (the code space is the same, UNIQUE_CARRIER), and
  `t100_airline_id` is that stage row's `airline_id`, the key of `<cache>/stage/bts_t100/carrier_year.jsonl.gz`.
  `name` also equals T-100 `name` (UNIQUE_CARRIER_NAME) for most current carriers. Every linked row's `name_key`
  agrees with its T-100 name's key (checked: 0 disagreements).
- Entity keys: the files carry no UEI, USDOT number, CAGE, ZIP or state, so `match` is null for every row.
  `name_key_hit` flags rows whose `name_key` exists in the layer's `name_state` keys for some state (a name-only hint
  for the resolver: employees 29 carriers, revenue 26, fleet age 34).

## Caveats
- Only Form 41 filers (large certificated carriers); Part 135 charter operators are absent.
- One large integrated cargo carrier's revenue steps up sharply in 2025, consistent with a corporate reorganisation
  folding other operations into the filing entity; read year-over-year jumps with that in mind.
- Fleet age ends in 2023 and is stale; the per-aircraft B-43 inventory is not available as a keyless bulk file.
- Carrier codes can be reused over time; check `t100_name` against `name` for older years.

## Could not be sourced
- Identifiers or addresses for these carriers (none in the files).
- The raw B-43 per-aircraft inventory as a keyless bulk download.
