# census_port_hs6_imports_monthly: aerospace imports and air cargo by port (Census Port HS6)

Statistics only. No company, facility or person rows. Script: `data/public/fetch/census_port_hs6.py` (writes this
dataset and `census_port_hs6_exports_monthly`).

## Sources (fetched 2026-12-09, no key, User-Agent `ATL-public-data/1.0`)

| Source | URL | What we read |
|---|---|---|
| Port HS6 imports, October 2026 | https://www.census.gov/trade/downloads/2026/Port/im_hs6_m/PORTHS6MM2610.ZIP | HTTP 200, 20,528,007 bytes, Last-Modified 2026-12-08; one member `PORTHS6MM2610.TXT` (271,621,192 bytes, 1,170,781 lines of 230 characters + CRLF, dated 2026-11-20) |
| Record layout | https://www.census.gov/foreign-trade/reference/products/layouts/dporths6i.html | fixed width, record length 230 (below) |
| Product list | https://www.census.gov/foreign-trade/data/dataproducts.html | "Port Imports HS6": district and port of unlading, 6-digit HTSUSA code, country of origin, air / vessel / containerised vessel, value and shipping weight; links January-October 2026, November and December listed but not linked |
| Schedule C countries | https://www.census.gov/foreign-trade/schedules/c/country.txt | 241 codes with name and ISO code; header "Produced: 31JAN14", Last-Modified 2026-08-19; every code in the file is listed |
| Schedule D districts and ports | https://www.census.gov/foreign-trade/schedules/d/dist.txt and `dist2.txt` (by name) | 46 districts, 430 ports; header "Produced APRIL25" |

`PORTHS6MM2611.ZIP` answers HTTP 404 on 2026-12-09, so October 2026 is the newest month. The script tries YYMM
from the current month downward each run. The Census trade API (`api.census.gov/data/timeseries/intltrade`)
redirects keyless calls to a missing-key page and was not used.

Licence: Census data products are U.S. government works in the public domain; Census asks for a source line
(https://www.census.gov/about/policies/citation.html).

## Record layout (imports)

| Positions | Field | Meaning |
|---|---|---|
| 1-6 | commodity | HS6 code (HTSUSA) |
| 7-10 | cty_code | Schedule C country (country of origin) |
| 11-14 | port_code | port of unlading (district + port) |
| 15-18, 19-20 | year, month | statistical year and month |
| 21-125 | value_mo ... cnt_swt_mo | month: total value, air value, air shipping weight, vessel value, vessel weight, containerised vessel value, containerised weight (15 digits each) |
| 126-230 | value_yr ... cnt_swt_yr | the same seven fields year to date |

Values are general imports, customs value in US dollars; weights are kilograms. The exports layout
(`dporths6e.html`) has the same positions.

## Checks on the October 2026 file

- Every line is 230 characters and carries 2026 / 10.
- Air + vessel <= total, containerised <= vessel, month <= year to date: no line fails.
- 706,815 lines have zero value in October and are present only for their year-to-date value.
- All lines summed: 387,158,857,026 USD in the month (air 153.0 bn, vessel 126.8 bn, containerised 93.9 bn);
  year to date 3,156,105,876,266 USD. The port table adds up to the same month total.
- Biggest ports by air share look right: Los Angeles Intl Airport 99.8% air, San Francisco Intl 99.9%,
  JFK 99.6%, Laredo 0.1% (truck border crossing).

## What was kept

- `aero_hs6` (stage, 7,305 rows): every line with HS chapter 88 or heading 8411 (lines by heading: 8411 2,643;
  8801 119; 8802 299; 8804 206; 8805 310; 8806 467; 8807 3,261), with port and country names.
- `port_mode` (stage, 367 rows): all goods per port, by method, month and year to date, with chapter 88 and
  heading 8411 subtotals.
- `aero_port` (stage, 1,407 rows): the aerospace lines summed per port x HS6.
- Web file: 135 ports with aerospace imports in October 2026, ranked by value, with air share, top origin
  country and the port's all-goods totals. U.S. aerospace imports: 6.67 bn USD, 57.7% by air.

Top five: Atlanta, GA 675.6 M USD (100% air, mostly 8411); JFK 382.4 M (100%); Dallas/Fort Worth 343.3 M
(59.4%); Miami Intl Airport 322.3 M (100%); New Orleans 288.9 M (98.2%).

## Caveats and gaps

- No company names: Census publishes aggregates only. The file does not flag withheld cells.
- Seven port codes are not in Schedule D (April 2025 list): 1105, 1107, 1791, 2707, 3279, 6000, 7070. They are
  labelled "Other port, <district> district" (district 60 and 70 codes use the district name). Code 7070 holds
  3.84 bn USD, the same amount as HS chapter 99 in the file: the Census low-value estimate, not a real port.
- Heading 8411 at HS6 mixes aircraft engines with industrial gas turbines; the split is only at 10 digits.
- Only air and vessel have their own value and weight; truck, rail and other methods are the remainder
  (`*_calc`).
- HS6 descriptions are not in the file; `hs4_label` is a short heading label written here.

## How it joins

`state` (from the port name, else the district name) and `port_code`; `hs6`; `country_iso`; `period`.
