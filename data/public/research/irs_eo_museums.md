# irs_eo_museums: museums and arts nonprofits over $10 million (IRS EO BMF)

Sized account list of museums, visual-arts and performing-arts organisations for Rock-It (fine art, exhibitions,
touring productions).

## Source (re-fetched 2026-12-09, no key, User-Agent `ATL-public-data/1.0`)

| File | Rows | Bytes | Last-Modified |
|---|---|---|---|
| https://www.irs.gov/pub/irs-soi/eo1.csv | 281,984 | 49,306,430 | 2026-12-07 |
| https://www.irs.gov/pub/irs-soi/eo2.csv | 730,311 | 127,588,127 | 2026-12-07 |
| https://www.irs.gov/pub/irs-soi/eo3.csv | 972,661 | 167,509,257 | 2026-12-07 |
| https://www.irs.gov/pub/irs-soi/eo4.csv | 5,103 | 894,682 | 2026-12-07 |

Streamed and filtered in memory; no raw file is written. Landing page:
https://www.irs.gov/charities-non-profits/exempt-organizations-business-master-file-extract-eo-bmf

## What was kept

- NTEE A40 (visual arts), A5x (museums: A50, A51 art, A52 children's, A54 history, A56 natural history, A57 science)
  and A6x (performing arts; the brief named A60 and A65, all A6x were kept because orchestras, opera and dance tour),
  with REVENUE_AMT above $10,000,000: 521 organisations, 520 kept (245 museums, 272 performing arts, 3 visual arts).
- Stage `orgs`: ein, name, alt_name (SORT_NAME), city, state, zip5, ntee_cd, ntee_desc, segment, revenue_usd,
  income_usd, asset_usd, tax_period (YYYY-MM), subsection, ruling_year, source_file. About 29 KB gz.
- ICO (in-care-of) and STREET are never read into the stage. The EIN is kept in the stage only (brief: keep source
  identifiers for joins), never in the web file; CONTRACT.md says EIN is never stored, so this needs a decision.
- Person screen: 1 drop ('HENRY FORD ESTATE', a historic-house museum whose name reads as a person's). Names with an
  arts word (museum, theatre, symphony, opera ...) are never treated as people.
- Web: all 520, largest revenue first (Smithsonian, Met, Kennedy Center, National Gallery, MoMA ...).
- `source_as_of` 2026-06-30: newest tax period among kept rows is 2026-06 (month only, so month end).

## Gaps

- Revenue is from each organisation's latest processed return; periods span several years.
- University, city and state museums filing under a parent do not appear on their own.
- NTEE coding is imperfect; zoos (D50) and historical societies (A80) are outside the filter.

## Scheduled refresh

Monthly, after the IRS posts new files (about the second Monday): run the script (4 streamed requests, about 345 MB,
under a minute on a fast link). Diff on `ein`.
