# usaspending_refueler_awards: federal awards for aircraft refuelers and fuel dispensing equipment

Publisher: U.S. Treasury, Bureau of the Fiscal Service (USAspending.gov); contract data from FPDS-NG.
Script: `data/public/fetch/usaspending_refueler_awards.py`. Research id: `usaspending-refueler-awards` (review verdict
wire_now). Retrieved 2026-12-09.

## What it is

Federal prime contract awards (types A-D: BPA calls, purchase orders, delivery orders, definitive contracts; IDV
master vehicles excluded) with a transaction since 1 October 2023 (FY2024), from the keyless USAspending search API:

- every award under PSC 4930 (lubrication and fuel dispensing equipment), and
- awards under PSC 2320 (wheeled trucks) or 3805 (earth moving equipment) returned by the API keyword search for
  `refuel`, `refueler`, `refuelers`, `fuel truck` or `fuel trucks` (each run separately, unioned).

Each award row: recipient `name`, `recipient_uei`, `city`, `state`, `zip5`, `award_id`, `agency`, `sub_agency` (the
buyer, mostly GSA's Federal Acquisition Service or Air Force units), `naics`, `psc`, `amount_usd` (obligated to date),
`start_date`, `pop_end_date`, `description` (160 chars), `match_basis`, `keywords_matched`, `keyword_in_description`.

## What was kept (run of 2026-12-09)

- `awards`: 3,792 rows (3,678 PSC 4930, 114 PSC 2320/3805 keyword), 383 distinct recipient names, about 0.26 MB gz.
- Dropped: 3 awards whose recipient name reads as a person's name (shared screen), 12 placeholder recipient names.
- True as-of: newest transaction action date in these filters **2026-12-03** (spending_by_transaction); newest award
  Last Modified Date 2026-12-07; USAspending's own load date 2026-12-09.
- Web file: every kept award, newest start date first (3,792 rows, about 0.85 MB).

## Findings against the research note

- The review's correction holds: PSC 2320 + `refuel` returns SkyMark Refuelers LLC awards. The reason is that the API
  keyword search also matches recipient names, so every PSC 2320 award to "SkyMark Refuelers" is returned, including
  septic pump trucks for the National Park Service. `keyword_in_description` separates real refueler descriptions
  (56 of the 114 keyword awards).
- PSC 4930 is broad (pumps, nozzles, adapters, fuel dispensers); its biggest recipients by award count are
  distributors (Atlantic Diving Supply), FBOs and fuel sellers (Epic Aviation, Signature Flight Support, City of Enid),
  so read it as fuel-equipment buying, not refuelers alone.
- The bulk download files on files.usaspending.gov answered 403 to this client (Akamai); the search API works keyless
  with spacing between calls.

## Gaps

- Unit counts are only in some descriptions (e.g. "100EA 6000GALLON REFUELERS") and are not parsed.
- DoD publishes contract actions with a 90-day delay.
- Refueler orders under other PSCs (e.g. 2330 trailers) or described without "refuel" / "fuel truck" are missed.

## Scheduled refresh

Re-run the script (no arguments; `--retrieved` defaults to today). It makes about 55 requests at one per second and
rewrites the stage table, provenance and web file. Weekly is enough.
