# usaspending_contract_end_dates: prime contracts ending from 90 days ago to 24 months ahead

Publisher: U.S. Treasury, Bureau of the Fiscal Service (USAspending.gov); contract data from FPDS-NG.
Script: `data/public/fetch/usaspending_contract_end_dates.py`. Research id: `usaspending_subawards_pop_dates` (review
verdict wire_with_caveat; this dataset is its end-date half, the subaward half is `usaspending_subawards`).
Retrieved 2026-12-09.

## What it is

Federal prime contract awards (types A-D: BPA calls, purchase orders, delivery orders, definitive contracts; IDV
master vehicles excluded), any awarding agency, prime NAICS 3364xx, 336992, 3329xx, 332710, 332811-332813, 3345xx,
3344xx, 3341xx, 541330 or 541715, whose current period-of-performance end (`pop_end_date`, exercised options only) is
between the retrieval date minus 90 days and plus 24 months (2026-09-10 to 2028-12-09 on this run). Columns:
recipient `name`, `recipient_uei`, `city`, `state`, `zip5`, `award_id`, `award_key`, `agency`, `sub_agency`, `naics`,
`psc`, `amount_usd` (obligated to date), `start_date`, `pop_end_date`, `days_to_end`, `last_modified_date`,
`description` (160 chars).

The search API has no end-date filter. The script reads each NAICS x amount band sorted by End Date descending and
stops once a page passes below the window (706 requests on this run). The search reports `hasNext` false once a query
passes 10,000 rows, so a band that would pass 10,000 rows is split; none did on this run (largest read 7,100).

## What was kept (run of 2026-12-09)

- `contracts`: 60,214 awards with at least 100,000 USD obligated (46,429 still upcoming, the rest ended in the last 90
  days), 9,048 distinct recipient names (9,533 UEIs), 8.9 MB gz. DoD 44,448; VA 4,160; NASA 2,025; DHS 1,766.
- Dropped: 37 recipients whose name reads as a person's name (shared screen), 10 placeholder names.
- Smaller awards are not kept: about a million purchase orders under 25,000 USD exist in these NAICS since FY2022.
  `--min-usd 0` keeps them.

## True as-of

Newest transaction action date in these NAICS filters (spending_by_transaction, sorted by Action Date): **2026-12-07**.
Newest award Last Modified Date among kept rows: 2026-12-07. USAspending's own load date (awards/last_updated):
2026-12-09. DoD actions are published with a 90-day delay, so DoD is complete only to about early September 2026.

## Web file

The 500 soonest upcoming ends (pop_end_date on or after the retrieval date) among awards with at least 1,000,000 USD
obligated, soonest first. On this run they end between 2026-12-09 and 2026-12-23, which shows how many large
contracts reach their current end each week.

## Gaps

- `pop_end_date` is the current end. Options, extensions and the last date to order can move it. The ceiling and
  potential end date are only on each award's detail record and are not fetched for every row.
- IDV master vehicles are excluded; their orders are in.
- Awards with no transaction since FY2017 are not searched (rare for a contract still running).
- files.usaspending.gov bulk files answered 403 to this client; the search API is keyless but throttled, so calls are
  at least one second apart with backoff on 403/429/5xx.
- The review saw impossible dates only in subaward rows; contract end dates here were all plausible.

## Scheduled refresh

Re-run the script weekly with no arguments (`--retrieved` defaults to today, so the window moves). It takes about 20
minutes at one request per second and rewrites the stage table, provenance and web file.
