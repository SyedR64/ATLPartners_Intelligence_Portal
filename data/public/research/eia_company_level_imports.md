# eia_company_level_imports: EIA company-level petroleum imports (Form EIA-814)

Publisher: U.S. Energy Information Administration (EIA). Script: `data/public/fetch/eia_company_level_imports.py`.
Retrieved 2026-12-09. Data month of the newest file: **2026-09 (September 2026, released 30 November 2026)**.

## Source

One XLSX per month, keyless: `https://www.eia.gov/petroleum/imports/companylevel/archive/YYYY/YYYY_MM/data/import.xlsx`
(landing page `https://www.eia.gov/petroleum/imports/companylevel/`). The script probes the archive path downward from
the current month (2026-12, 2026-11 and 2026-10 answered 404; 2026-09 answered 200) and fetches the 12 months ending
with the newest: 2025-10 to 2026-09, about 160 KB each. The host can answer 503 to a first request; the script
retries after 5 s.

Each row is importer of record x product x port of entry x origin country x receiving site, with the quantity in
thousand barrels. The receiving company and site (a refinery or terminal) are published mainly for crude oil.

## What was staged

- `imports` (18,252 rows, 19 columns): period, importer, product code and name, jet_fuel flag (product contains
  "Jet Fuel": kerosene-type and kerosene-type bonded), port code, port ("CITY, ST" as published), port state and
  PADD, origin country, quantity_kbbl, sulfur and API gravity, receiving company, site, state and PADD, plus
  normalised name keys. LINE_NUM, PCOMP_SITEID and GCTRY_CODE are not staged.
- `companies` (257 rows, 25 columns): one row per normalised company name appearing as importer and/or receiver,
  with role, 12-month jet-fuel and all-product barrels (overall, as importer, as receiver), ports, products, origin
  countries, receiving sites and states, first/last month, and the match to the company table.
- 2,342 rows name EIA's placeholder receiver "UNKNOWN PROCESSOR-<state>": kept as published, no company row.

12-month totals in these files: 2.90 billion barrels (2.28 billion crude oil); jet fuel 39.2 million barrels on 231
rows from 22 companies. No jet-fuel row names a receiving company, so for jet fuel the importer of record is the
only company named.

## People

The shared name screen (`sam_fpds_entities.person_name_basis`, as in fmc_oti) plus a narrow two-word supplement was
applied to importer and receiver names: 0 rows dropped, 0 receivers blanked. One flagged name ("KINDER MORGAN") was
kept because it is the short form of another published business name. Receiving-site names are plant locations
("PORT ARTHUR", "LAKE CHARLES") and are not screened, because the shared screen reads them as people.

## How it joins

Importer rows carry no address. Receivers match on `name_key|state` of the receiving site; importers may match on
name alone only when the normalised name maps to exactly one entity key and is specific (2+ words, or one 5+ letter
non-generic word). Measured 2026-12-09 (entity keys built 2026-12-09): of 257 companies, 3 match `name_state`, 16
`name_unique`, 238 none; of the 22 jet-fuel companies, 3 `name_state`, 1 `name_unique`. Most importers are oil
majors, traders and Canadian suppliers that are not in the aviation-focused company table.

## Web file

`data/public/web/eia_company_level_imports.json`: the 22 jet-fuel importers and receivers ranked by 12-month jet-fuel
barrels; columns name, role, jet_fuel_kbbl_12m, all_products_kbbl_12m, ports, origin_countries, latest_month. No
site ids or other identifiers.

## Caveats

- EIA leaves estimated volumes out of the company-level files and withholds some data, so totals do not add to EIA's
  national import aggregates.
- Petroleum imports only: no domestic production, pipeline movements, exports or separate renewable/SAF volumes.
- A name-only importer match can pick the wrong company when another firm with the same name is the only one in the
  company table.
- 12-month window only; the EIA archive goes back further.

Licence: EIA content is public domain (`https://www.eia.gov/about/copyrights_reuse.php`). Refresh monthly.
