# bts_tsi_freight: Transportation Services Index, freight (BTS)

Market context only. National series; no company or person rows.

## Source (re-fetched 2026-12-09, no key, User-Agent `ATL-public-data/1.0`)

| Source | URL | What we read |
|---|---|---|
| Socrata resource | https://data.bts.gov/resource/bw6n-ddqk.csv?$limit=1000 | 322 monthly rows (2000-01 to 2026-10), about 204 KB; `count(*)` checked |
| Metadata | https://data.bts.gov/api/views/bw6n-ddqk.json | column descriptions (used as labels), `rowsUpdatedAt` 2026-12-09T14:00Z |
| Landing page | https://data.bts.gov/d/bw6n-ddqk | |

## Table shape

Wide: one row per month (`obs_date` = first of the month, `id` e.g. `SATD202610`) with the freight, passenger and
total TSI, their monthly changes (`_c`), and inputs raw and seasonally adjusted (`_d11`).

## What was kept and why

- `tsi_freight`, `tsi_freight_c`, `tsi_total`, `tsi_total_c`; `truck_d11` (truck tonnage index); rail carloads
  and intermodal units; air revenue ton-miles of freight and mail; internal waterways tonnage (million short
  tons); pipeline movement (thousand barrels); natural gas (billion cubic feet), raw and seasonally adjusted.
- Left out: passenger inputs and TSI, and the undocumented `idx_*`, `ind_pro`, `manuf`, `inv_to_sales` columns.
- Stage `tsi`: 5,469 rows, long format (series x month), full history.
- Web: 17 rows, latest month per series and the same month a year earlier, with change and percent change
  (left blank for the `_c` monthly-change series).
- `source_as_of` = last day of the latest freight TSI month (2026-10-31). The freight TSI was 136.4 in 2026-10,
  up 2.2% on 2025-10. Seasonally adjusted air and pipeline end one month earlier (2026-09).

## Gaps

- BTS revises recent months; the latest months fill in component by component.
- Release cadence: monthly, about two months after the data month
  (https://www.bts.gov/newsroom/transportation-services-index-release-schedule).
- Licence: U.S. government work; Socrata licence field recorded in provenance.
