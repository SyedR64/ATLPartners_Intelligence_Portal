# census_port_hs6_exports_monthly: aerospace exports and air cargo by port (Census Port HS6)

Statistics only. No company, facility or person rows. Script: `data/public/fetch/census_port_hs6.py` (writes this
dataset and `census_port_hs6_imports_monthly`; see that note for the shared code lists and the API gap).

## Sources (fetched 2026-12-09, no key, User-Agent `ATL-public-data/1.0`)

| Source | URL | What we read |
|---|---|---|
| Port HS6 exports, October 2026 | https://www.census.gov/trade/downloads/2026/Port/ex_hs6_m/PORTHS6XM2610.ZIP | HTTP 200, 18,664,970 bytes, Last-Modified 2026-12-08; one member `PORTHS6XM2610.TXT` (256,385,056 bytes, 1,105,108 lines of 230 characters + CRLF, dated 2026-11-30) |
| Record layout | https://www.census.gov/foreign-trade/reference/products/layouts/dporths6e.html | fixed width, record length 230; same positions as imports |
| Product list | https://www.census.gov/foreign-trade/data/dataproducts.html | "Port Exports HS6": exports of domestic and foreign merchandise by district and port of exportation, 6-digit Schedule B code, country of destination, air / vessel / containerised vessel, value and shipping weight |
| Schedule C and D | https://www.census.gov/foreign-trade/schedules/c/country.txt, https://www.census.gov/foreign-trade/schedules/d/dist.txt, `dist2.txt` | country and port names (see the imports note) |

`PORTHS6XM2611.ZIP` answers HTTP 404 on 2026-12-09, so October 2026 is the newest month.

## Record layout (exports)

Positions 1-6 commodity (Schedule B HS6), 7-10 country of destination, 11-14 port of export, 15-18 year,
19-20 month, then seven 15-digit month fields (total value, air value, air shipping weight, vessel value, vessel
weight, containerised value, containerised weight) and the same seven year to date. Values are f.a.s. US
dollars; weights are kilograms.

## Checks on the October 2026 file

- Every line is 230 characters and carries 2026 / 10.
- Air + vessel <= total, containerised <= vessel, month <= year to date: no line fails.
- 715,948 lines have zero value in October and are present only for their year-to-date value.
- All lines summed: 227,158,932,035 USD in the month (air 79.7 bn, vessel 80.9 bn, containerised 28.0 bn);
  year to date 2,074,689,660,709 USD.
- Houston is 0% air (vessel port); JFK 99.0% air; Los Angeles Intl Airport 99.2% air.

## What was kept

- `aero_hs6` (stage, 11,607 rows): lines with HS chapter 88 or heading 8411 (by heading: 8800 4,546;
  8411 2,584; 8801 42; 8802 29; 8804 394; 8805 356; 8806 704; 8807 2,952).
- `port_mode` (stage, 392 rows) and `aero_port` (stage, 1,435 rows), as for imports.
- Web file: 166 ports with aerospace exports in October 2026. U.S. aerospace exports: 17.24 bn USD, 71.0% by air.

Top five: Cleveland, OH 1,596.7 M USD (100% air); Atlanta, GA 1,322.6 M (99.7%); Chicago, IL 1,297.4 M (100%);
Miami Intl Airport 1,249.5 M (100%); New Orleans 1,042.8 M (100%).

## Caveats and gaps

- Civil aircraft, engines, equipment and parts are exported mostly under Census code 8800.00.0000 (HS6
  880000: 14.77 bn USD in October 2026), so the aircraft / engine / parts split is not visible for civil
  exports, and export heading 8411 is mainly non-civil and non-aircraft turbines.
- Aerospace exports at Everett, WA (0.9% air), Charleston, SC (0.3%) and Seattle-Tacoma (28.5%) are mostly
  neither air nor vessel; they sit in the `aero_other_value_usd_calc` remainder.
- Port codes 6000 and 8000 are not in Schedule D and take the district name (vessels under own power; mail).
  Code 7010 is named from the by-name list (CANADIAN LATE RECEIPTS ESTIMATE). Districts 60, 70 and 80 are Census
  categories, not ports.
- No company names; the file does not flag withheld cells. HS6 descriptions are not included.

## How it joins

`state` and `port_code`; `hs6`; `country_iso`; `period`. Pair with the imports dataset on `port_code` and
`period` for two-way aerospace flows per port.
