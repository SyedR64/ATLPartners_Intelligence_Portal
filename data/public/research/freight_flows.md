# freight_flows: FAF5 state-to-state freight by mode, and BTS inbound border freight crossings

Market context only. No company, facility or person rows. Research ids: `faf5_state_flows`,
`bts_border_crossing_entries`. Script: `data/public/fetch/freight_flows.py`.

## Sources (re-fetched 2026-12-09, no key, User-Agent `ATL-public-data/1.0`)

| Source | URL | What we read |
|---|---|---|
| FAF5.7.1 state database (mid-range) | https://faf.ornl.gov/faf5/data/download_files/FAF5.7.1_State.zip | HTTP 200, 145,261,207 bytes, Last-Modified 2025-08-07; members `FAF5.7.1_State.csv` (528,720,660 bytes, 1,198,666 data rows) and `FAF5_metadata.xlsx` |
| FAF5 landing page | https://faf.ornl.gov/faf5/ | names FAF5.7.1 as the current version: base year 2017, recent years 2018-2024, forecasts 2030-2050; units thousand tons, million dollars, million ton-miles |
| Border Crossing Entry Data (Socrata keg4-3bc2) | https://data.bts.gov/resource/keg4-3bc2.csv | 277,772 rows in all; 14,980 rows fetched (Trucks and Trains, 2017-01 onward) in one page; rowsUpdatedAt 2026-11-23; data through 2026-10 |

Version check: `FAF5.8_State.zip`, `FAF5.7.2_State.zip` and `FAF5.8.1_State.zip` return 404; the ORNL page
links only 5.7.1 files. The BTS FAF version page (https://www.bts.gov/faf/versions) answered HTTP 403 to this
client, so the release date is the file's Last-Modified header.

Border data: the research note's `rows.csv` export path still answers but carries `Deprecation` and a sunset of
2026-12-22, so the script uses the `/resource/` SODA endpoint with `$where`, `$order=:id`, `$limit=50000`,
`$offset` paging (one page sufficed) and checks the fetched row count against a server `count(*)`.

Licences: FAF5 is a U.S. DOT (BTS/FHWA) data product, public domain, free download with no terms on the ORNL
page. Border crossings: Socrata licence field "Public Domain", attribution U.S. Department of Homeland
Security, Customs and Border Protection.

Cadence: FAF5 point releases roughly yearly, each adding the latest annual estimate year (5.7.1 added 2024);
border crossings monthly, about one to two months after the data month.

## Schemas

FAF5.7.1_State.csv (confirmed from the file header; the research note's `dms_orig`/`dms_dest` are really
`dms_origst`/`dms_destst`): `fr_orig, dms_origst, dms_destst, fr_dest, fr_inmode, dms_mode, fr_outmode, sctg2,
trade_type, dist_band`, then `tons_<y>`, `value_<y>` (million 2017 dollars), `current_value_<y>` (2018-2024
only), `tmiles_<y>` for y = 2017-2024, 2030, 2035, 2040, 2045, 2050. Code lists from `FAF5_metadata.xlsx`:
State (FIPS 01-56, 50 states and DC), Mode (1 Truck, 2 Rail, 3 Water, 4 Air (include truck-air), 5 Multiple
modes & mail, 6 Pipeline, 7 Other and unknown, 8 No domestic mode), Trade Type (1 domestic, 2 import,
3 export). For imports `dms_origst` is the U.S. entry state; for exports `dms_destst` is the U.S. exit state.

Border Crossing Entry Data: `port_name, state (full name), port_code, border, date (month start), measure,
value, latitude, longitude, point`. A `$group=measure` query over all rows returns only eight measures:
Trucks, Trains, Buses, Bus Passengers, Personal Vehicles, Personal Vehicle Passengers, Pedestrians, Train
Passengers. All run 1996-01 to 2026-10.

## What was kept and why

| Table | Rows kept | Grain |
|---|---|---|
| `faf_state_mode` | 196,057 | origin state x destination state x trade type x mode x year (13 years) |
| `faf_state_totals` | 2,652 | state (51) x mode (truck, air, multiple_modes_mail, all_modes) x year (13) |
| `border_crossings` | 264 | port state (14) x border x year (2017-2026) x measure (trucks, trains) |

- FAF lane table: domestic modes 1 (truck), 4 (air incl. truck-air) and 5 (multiple modes and mail), the
  modes that matter for truckload/LTL, air cargo, forwarding and parcel theses. Summed over commodity,
  distance band and foreign region; trade type kept so domestic lanes can be separated from import/export legs.
  Rows: truck 59,723, air 71,954, multiple modes and mail 64,380; domestic 92,781, import 53,378, export 49,898.
  All 13 data years are kept (base year, every annual estimate, every forecast) because the table stays small.
- FAF state totals: outbound (domestic leg starts in the state), inbound (ends in the state) and within-state,
  in tons, constant-2017 value, current value (2018-2024) and ton-miles; plus an `all_modes` row so a mode's
  share of the state's freight can be computed.
- Border crossings: Trucks and Trains only (the freight measures still published), last 10 calendar years.
- Sanity: 2024 truck outbound summed over states is 12,843.9 million tons; all modes 20,011.5 million tons
  (FAF's national total, about 20 billion tons). 2025 inbound truck crossings: 12,856,774 (Texas 5,419,053,
  Michigan 2,222,245, California 1,497,440, New York 1,372,611).

Web file `data/public/web/freight_flows.json`: FAF 2024, 51 rows (50 states and DC), outbound and inbound
thousand tons and million current dollars for each of the three modes, ranked by the value of flows touching
the state over the three modes (out + in - within), largest first, with the all-modes value and the share.

## Caveats

- FAF is a model (2017 Commodity Flow Survey plus trade and other data), not a count. 2018-2024 are annual
  estimates; 2030-2050 are mid-range forecasts (high/low scenarios are a separate file, not loaded).
- Outbound and inbound both include within-state freight; do not add them without subtracting `within_*`.
- Air (mode 4) values are large relative to tons (high-value goods); for imports by air the U.S. entry state
  is the airport state, which inflates gateway states (e.g. CA, IL, NY).
- `value_musd_current` exists only for 2018-2024; 2017 and forecasts are constant 2017 dollars only.
- Border counts are inbound only; 2026 holds January-October; a few early-year rows cover fewer than 12 months
  for some states (`months_reported`).

## How it joins

No entity keys (no companies). Every table carries `state` (2-letter USPS code) and FAF tables also
`state_fips`; join on state (and year) to company tables, e.g. carrier counts by state from FMCSA or airport
activity by state, to size a target's home-state lanes and gateway volumes.

## What could not be sourced

- Loaded/empty truck containers and rail containers: no longer in the BTS border dataset (only the eight
  measures above), so only trucks and trains are staged.
- FAF metro (FAF-zone) and commodity (SCTG2) detail were not kept, by design, to keep the tables small; both
  are in the same zip (zone detail in the regional file) if needed later.
- FAF release date from BTS's version page (HTTP 403 to automated clients); file date used instead.
