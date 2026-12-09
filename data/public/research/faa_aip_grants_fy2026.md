# faa_aip_grants_fy2026: FAA Airport Improvement Program grants, FY2026

Publisher: FAA Office of Airports. Script: `data/public/fetch/faa_aip_grants_fy2026.py`.
Retrieved 2026-12-09. Newest grant date: **2026-09-24** (workbook title: "As of 10/2/2026").

## Source

`https://www.faa.gov/airports/aip/grant_histories/2026` links one workbook,
`https://www.faa.gov/sites/faa.gov/files/2026-11/FY2026-AIP-grants.xlsx` (484,421 bytes, last modified
2026-11-04, unchanged from the review's URL). The script takes the .xlsx the page links and falls back to that
URL. One sheet; row 1 is the title, row 2 a 21-column header. Read with the standard-library xlsx reader in
`faa_airports_fuel.py`.

## What was kept

`grants` (3,717 rows, all): sponsor `name`, city, state, `faa_lid` (LocID), icao/lat/lon from the FAA 5010
stage table (3,355 matched), worksite, grant_number, grant_date, `amount_usd` (total), the twelve funding
buckets in `*_usd` columns, description (project summary), `fuel_farm` (81 rows: fuel farm, fuel storage,
fueling facility or fuel system), `equipment` (402 rows: equipment or vehicles, not equipment buildings alone),
`block_grant` (351 rows with a LocID starting `*`, state block-grant programmes).

## Caveats

- A grant often funds several projects; amount_usd is the whole grant, not the fuel-farm share.
- The sponsor is the airport owner; the FBO or fueler is not named.
- Most `equipment` hits are snow removal, ARFF and weather gear, not fuel trucks.

## People

Shared name screen on Sponsor: 0 rows dropped.

## Web file

The 81 fuel-related grants, largest first: faa_lid, worksite, city, state, name, amount_usd, grant_date,
description.

## Scheduled refresh

Yearly, after FAA posts the next fiscal year's workbook (about November); change FY and the landing page.
Rerunning in the meantime only picks up reposts of the FY2026 file.
