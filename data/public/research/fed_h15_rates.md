# fed_h15_rates: Federal Reserve H.15 selected interest rates, daily

Base rates for screening-model leverage and debt-service assumptions. Market data only; no company or person rows.

## Source (fetched 2026-12-09, no key, User-Agent `ATL-public-data/1.0`)

| What | URL | Notes |
|---|---|---|
| Whole H.15 release (DDP) | https://www.federalreserve.gov/datadownload/Output.aspx?rel=H15&filetype=zip | 4.29 MB zip, `H15_data.xml` (SDMX-ML, 263 series, all history), prepared 2026-12-08 |
| DDP CSV package, Treasury constant maturities | https://www.federalreserve.gov/datadownload/Output.aspx?rel=H15&series=bf17364827e38702b42a58cf8eaa3f78&lastobs=10&filetype=csv&label=include&layout=seriescolumn | cross-check only |
| Release page | https://www.federalreserve.gov/releases/h15/ | |

The researcher's CSV link is the DDP 'Treasury Constant Maturities' preformatted package: it has no fed funds and
no Baa. The H.15 DDP page offers only four packages (Treasury CMT daily, weekly and monthly averages), and
'Build Your Package' has been retired, so a daily fed funds CSV cannot be built. The script therefore reads the
whole-release zip from the same DDP and checks its 3-month, 2-year and 10-year values against the CSV package
(27 values matched on this run).

## What was kept

- Stage `rates` (2,987 rows, 12.5 KB gz): date, series, series_id, value (percent per year) for
  `treasury_3m` (RIFLGFCM03_N.B), `treasury_2y` (RIFLGFCY02_N.B), `treasury_10y` (RIFLGFCY10_N.B) and
  `fed_funds_effective` (RIFSPFF_N.B), business days from 2023-12-09 to 2026-12-07; 'ND' holiday rows skipped.
- Web: 4 rows, latest value (2026-12-07) and the last business day on or before a year earlier (2025-12-05), with the
  change in percentage points. 10-year 5.01 on 2026-12-07 matches the review.

## Gaps

- **Moody's Baa is not available**: H.15 carries RIMLPBAAR_N.B only to 2016-10-07 (the Board stopped publishing
  Moody's yields), so there is no Baa in the window. The script keeps it automatically if it ever reappears.
- No credit spreads or leveraged-loan rates.
- **DDP retirement**: the file header says the preformatted packages end 2027-03-31 and the DDP pages are removed
  2027-07-01. Before then the source must move (H.15 release-page data files, or FRED, which needs a key for its
  API and failed from a plain client in the research check).

## Scheduled refresh

Daily or weekly: `python3 data/public/fetch/fed_h15_rates.py` (about 2 s, one 4.3 MB download, deleted after
staging). `--years` changes the window.
