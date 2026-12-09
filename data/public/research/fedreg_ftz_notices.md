# fedreg_ftz_notices: Foreign-Trade Zones Board production and subzone notices (Federal Register)

Trigger feed: a company applying for, or getting, FTZ production authority or a subzone is building or expanding a
plant that handles foreign inputs. No person rows.

## Source (re-fetched 2026-12-09, no key, User-Agent `ATL-public-data/1.0`)

Federal Register API v1 documents search, agency `foreign-trade-zones-board`, notices from 5 years back
(925 documents, one page).

## What was kept

- Stage `notices`: 848 rows, 2021-12-09 to 2026-12-04, 75 KB gz. Columns: document_number, publication_date,
  action, `negative`, correction, ftz_number, subzone, `name`, name_key, activity (products in parentheses), city,
  state, docket, title, abstract, html_url.
- Actions kept: notification of proposed production activity (328), production authorized (193) and limited
  production authorized (31), production authority application (8), subzone application (103) and approval (86),
  subzone expansion application (38) and approval (30). Negative outcomes kept with `negative` true: production not
  authorized (14), withdrawals (14), denials (3). 77 zone-level notices (zone expansions, boundary changes) dropped.
- Titles mix semicolons, commas and colons; the parser handles "Company (Products), City, State" and "Company;
  (Products); City, State" forms. 6 rows lack a city (e.g. "Southern New Jersey"), 4 lack a state and 2 lack a company (zone-level withdrawals).
- Web: all 848 rows newest first, 241 KB. `source_as_of` = 2026-12-04.

## Gaps

- No volumes, values or inputs in the titles; those are in the notice body.
- Companies using a zone operator's general-purpose site without their own application do not appear.
- No company identifier; joins are by name + state.

## Scheduled refresh

Weekly: re-run; the 5-year window is one API page.
