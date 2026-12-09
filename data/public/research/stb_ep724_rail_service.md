# stb_ep724_rail_service: Class I rail service metrics (STB EP 724)

Market context only. Railroad aggregates; no person rows.

## Sources (re-fetched 2026-12-09, no key, User-Agent `ATL-public-data/1.0`)

| Source | URL | What we read |
|---|---|---|
| Rail service data page | https://www.stb.gov/reports-data/rail-service-data/ | about 1.85 MB HTML; link to the consolidated workbook |
| Consolidated workbook | https://www.stb.gov/wp-content/uploads/files/rsir/All%20Class%201%20Railroads/EP724%20Consolidated%20Data%20through%202026-12-02.xlsx | 7,875,077 bytes, XLSX (not old BIFF), Last-Modified 2026-12-03 |

The file name changes each week, so the script reads the newest "EP724 Consolidated Data through <date>.xlsx"
link from the page.

## Workbook shape

One sheet, 3,838 data rows. Columns: `Railroad/Region`, `Category No.`, `Sub-Category`, `Measure`, `Variable`,
`Sub-Variable`, then 506 weekly columns headed by Excel date serials (2017-03-29 to 2026-12-02). Blank cells are
written as a space. Railroads: BNSF, CN, CPKC, CSX, NS, UP; CP and KCS until the merged CPKC reporting began
(CPKC columns start in 2025); `Chicago` rows hold Chicago gateway metrics. Category 1 also holds yard car counts,
2 holds trains held for Chicago and 3 holds yard inventories, so rows are matched on both category and measure.

## What was kept and why

- Average Train Speed (MPH) by train type and System; Average Terminal Dwell Time (Excluding Cars on Run Through
  Trains) (Hours) by yard and System; Cars On Line (Count) by car type and Total. CN labels its system rows
  "System (U.S.)".
- Stage `weekly`: 8,849 rows (series x week) for the last 53 weeks (2025-12-03 to 2026-12-02), so each week has a
  year-earlier match.
- Web: one row per railroad (6), system-level values for the latest week and 52 weeks earlier, with changes.
  Values match BTS's copies (e.g. CN 24.16 mph, 16.49 h), which BTS dates to the Saturday before (2026-11-28).
- `source_as_of` = newest week column (2026-12-02).

## Gaps

- Each railroad uses its own measurement method (methodology PDFs on the page); compare within a railroad.
- Trains held, cars not moved, grain car orders and other EP 724 measures are not kept.
- Licence: U.S. government publication of docket filings; no licence statement.
