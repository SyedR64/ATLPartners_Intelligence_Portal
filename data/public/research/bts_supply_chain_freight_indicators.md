# bts_supply_chain_freight_indicators: BTS Supply Chain and Freight Indicators

Market context only. National, port and railroad aggregates; no company or person rows.

## Source (re-fetched 2026-12-09, no key, User-Agent `ATL-public-data/1.0`)

| Source | URL | What we read |
|---|---|---|
| Socrata resource | https://data.bts.gov/resource/y5ut-ibwt.csv | 27,521 rows in all; 11,578 since 2023-12-01 fetched in one page with `$where`, `$order=:id`, `$limit=50000`; count checked |
| Metadata | https://data.bts.gov/api/views/y5ut-ibwt.json | `rowsUpdatedAt` 2026-12-08T20:38Z, licence field |
| Landing page | https://data.bts.gov/d/y5ut-ibwt | |

The legacy `/api/views/<id>/rows.csv` export carries a Sunset header (2026-12-22); the `/resource/` endpoint is used.
The full CSV is about 12.2 MB; the three-year window is about 5 MB.

## Table shape

Long format: `id, date, year, indicator, measure1, measure2, measure1_description, measure2_description, value1,
units, note, source`. Indicator names contain non-breaking spaces, so names are whitespace-normalised before
matching. Dates are week-ending (Saturday) for rail, Monday for diesel, month-start for monthly series.

## What was kept and why

40 indicators useful for freight-market context, grouped as ports (containership queues and capacity, loaded
and empty TEUs at nine ports, containerized imports/exports), port-area trucking (speed and planning-time index
around LA-LB and NY-NJ, by time of day), trucking (10 bottlenecks, spot rates by trailer type, PPI trucking, new
carriers, employment), fuel (retail diesel, PPI diesel), rail (Class I carloads, intermodal, containers and
trailers on flatcars, train speed, terminal dwell by railroad and by yard, cars online, employment), ocean rates
(Shanghai-LA and U.S.-Shanghai per 40 ft), grain barge rates, warehousing employment and demand (goods imports,
inventory-to-sales, freight TSI).

Left out: JOLTS labour turnover, personal consumption of durable goods, vehicle miles travelled (mostly passenger)
and "Average Dwell Time at Major Terminals by Railroad" (published without dates). The `note` column is not copied.

- Stage `indicators`: 11,263 rows, 129 series (indicator x measure), last three years, with a frequency inferred
  from date gaps. 72 rows without a numeric value are skipped.
- Web: 117 rows, one per series with its latest value and the value about a year earlier (nearest within 4 days
  of 364 days before for weekly series, same month for monthly). 12 CP and KCS series that ended before the CPKC
  reporting are left out of the web file but kept in stage.
- `source_as_of` is the newest observation (2026-12-08, containership counts); series end on different dates, the
  oldest latest date in the web file being 2026-09-01 (monthly port and trade series).

## Gaps

- Mixed cadences and lags: weekly series lag days, monthly series one to three months.
- Some rows come from private sources BTS cites (spot rates, container rates); see each row's `source`.
- Railroad series duplicate STB EP 724 data (see `stb_ep724_rail_service`), dated to the Saturday before STB's
  column date.
