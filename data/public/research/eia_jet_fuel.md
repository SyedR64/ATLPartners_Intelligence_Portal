# eia_jet_fuel: jet fuel volumes by state (EIA)

Market context only. No company, facility or person rows. Research ids: `eia_prime_supplier_jet_fuel_by_state`, `eia_seds_bulk`.

## Sources (re-fetched 2026-12-09, no key, User-Agent `ATL-public-data/1.0`)

| Source | URL | What we read |
|---|---|---|
| EIA bulk petroleum file | https://www.eia.gov/opendata/bulk/PET.zip | HTTP 200, 56,214,821 bytes, one `PET.txt` (368,701,259 bytes, 195,293 JSON lines), Last-Modified 2026-12-08 |
| EIA bulk SEDS file | https://www.eia.gov/opendata/bulk/SEDS.zip | HTTP 200, 9,467,055 bytes, one `SEDS.txt` (63,232,750 bytes), Last-Modified 2026-06-26 |
| Bulk manifest | https://www.eia.gov/opendata/bulk/manifest.txt | lists both files with `last_updated` (PET 2026-12-08, SEDS 2026-06-26) |
| Prime supplier table page | https://www.eia.gov/dnav/pet/pet_cons_prim_dcu_nus_m.htm | "Release Date: 5/19/2022, Next Release Date: TBD"; legend W = withheld to avoid disclosure of individual company data, NA = not available, - = no data reported |

The dnav "Download Series History" `.xls` (e.g. `PET_CONS_PRIM_DCU_NUS_M.xls`) is old BIFF Excel, which the
Python standard library cannot read, so the same series are taken from `PET.zip`. The EIA API v2 needs a
registered key and was not used.

Licence: EIA says U.S. government publications are public domain; attribution requested
(https://www.eia.gov/about/copyrights_reuse.php).

## Bulk file schema

Each line of `PET.txt` / `SEDS.txt` is one JSON object: either a category (`category_id`, `childseries`) or a
series with `series_id`, `name`, `units`, `f` (A/M/...), `geography` (`USA`, `USA-XX`, or `USA-XX+USA-YY` for
regions), `start`, `end`, `last_updated` (ISO datetime) and `data` = list of `[period, value]`, newest first.
Periods are `YYYYMM` (monthly) or `YYYY` (annual). Unpublished values are JSON `null`.

### (a) Prime supplier sales, kerosene-type jet fuel (EIA-782C)

- Series name pattern: `<area> Kerosene-Type Jet Fuel All Sales/Deliveries by Prime Supplier, Monthly|Annual`.
- Series ids: `PET.C5000<area code>1.M` and `.A`, e.g. `PET.C500000001.M` (U.S.), `PET.C500050061.M` (California),
  `PET.C500030481.A` (Texas). The category is "Prime Supplier Sales - Kerosene-Type Jet Fuel" (120 child series).
- 60 areas x 2 frequencies = 120 series: 50 states, DC, 8 PADD aggregates (PADD 1, 1A, 1B, 1C, 2, 3, 4, 5), U.S.
- Units: thousand gallons per day (daily average over the period).
- Coverage: monthly 1983-01 to 2022-03; annual 1983 to 2021. Series `last_updated` 2022-04-20 (annual) and
  2022-05-19 (monthly). Discontinued: no release since May 2022.
- 1,718 of 30,600 data points are null (not published); District of Columbia is null in 509 of 510.

### (b) SEDS jet fuel (MSN codes starting `JF`)

Series id `SEDS.<MSN>.<ST>.A`, annual, 50 states + DC + `US`, 1960-2024 (prices/expenditures from 1970).

| MSN | Meaning | Units | Kept |
|---|---|---|---|
| JFTCP | Jet fuel total consumption | Thousand barrels | yes |
| JFACP | Jet fuel consumed by the transportation sector | Thousand barrels | yes |
| JFTCB | Jet fuel total consumption | Billion Btu | yes |
| JFACB | Jet fuel consumed by the transportation sector | Billion Btu | yes |
| JFTCV | Jet fuel total expenditures | Million dollars | yes |
| JFACV | Jet fuel expenditures in the transportation sector | Million dollars | yes |
| JFTCD | Jet fuel average price, all sectors | Dollars per million Btu | yes |
| JFACD | Jet fuel price in the transportation sector | Dollars per million Btu | yes |
| JFTXP/JFTXB/JFTXV/JFTXD | Total end-use consumption, expenditures, price | as above | no |
| JFACE/JFTCE/JFEIE | CO2 emissions | Million metric tons CO2 | no |

Series `last_updated`: 2026-01-23 for most consumption/expenditure series, 2025-11-21 for prices and a few
others. The file holds no null values for these series. Latest data year: 2024. U.S. JFTCP 2024 = 618,600
thousand barrels.

## What was kept and why

- `prime_supplier_jet` (stage): every data point of the 120 kerosene-type series, nulls kept with
  `value_status = not_published`. It is the only monthly, state-level jet fuel volume EIA has published,
  useful for seasonality and the 2020 drop, but it ends in March 2022.
- `seds_jet` (stage): the eight JF series above for all states and years: current annual volumes (and dollars)
  by state, the market-size weight for the fueling sector.
- Web file: SEDS latest year (2024), 50 states + DC ranked by JFTCP, with derived million gallons
  (thousand barrels x 42 / 1000), share of U.S., change vs prior year and vs 2019, transport-sector volume,
  expenditure, average price, and the last 10 years of JFTCP. Fields derived here end in `_calc`.

No sector-NAICS or entity-key filter applies: there are no company rows. No person data exists in either source.

## Cadence

- Prime supplier: stopped (last release 2022-05-19; next release TBD).
- SEDS: annual. In this run the 2024 series were last updated 2025-11-21 (prices, a few others) and
  2026-01-23 (most consumption and expenditure series); the zip was rebuilt 2026-06-26. Re-run after each
  SEDS release.

## How it joins

`state` (2-letter USPS code) only. PADD regions carry `area` / `area_type = padd` and `state = null`; the U.S.
rows carry `area_type = us`. Use it to weight state-level fueling demand next to airport and company tables
that carry `state`.

## Caveats and gaps

- Neither source is airport-level or company-level.
- State figures are EIA estimates and allocations; see the SEDS technical notes
  (https://www.eia.gov/state/seds/sep_use/notes/use_petrol.pdf). States with large hub airports rank high;
  DC is 0 in recent SEDS years.
- Prime supplier volumes are sales and deliveries by prime suppliers into the state, not consumption; do not
  add them to SEDS figures.
- Jet fuel naphtha prime supplier series exist in PET.zip but were not kept (the task is kerosene-type).
- No territories in either source.
