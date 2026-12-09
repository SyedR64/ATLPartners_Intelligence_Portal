# fmcsa_authority_history: FMCSA operating-authority grants and status changes (Motus)

Recruiting and market list of newly authorised for-hire truck carriers for Arrive, plus 18 months of authority
status history for diligence.

## Sources (re-fetched 2026-12-09, no key, User-Agent `ATL-public-data/1.0`, 1 request/s, 269 requests)

| Source | URL | What we read |
|---|---|---|
| Motus AuthHist - All With History (yu5v-wbh6) | https://data.transportation.gov/resource/yu5v-wbh6.csv | 202,645 status changes dated 2025-06-09 to 2026-12-09 (`$where status_change_date >= '20250609'`, `$order=:id`, pages of 50,000); rows updated 2026-12-09 |
| Company Census File (az4n-8mr2) | https://data.transportation.gov/resource/az4n-8mr2.csv | looked up by `dot_number in (...)` in 261 batches of 400 for 104,035 USDOT numbers: legal name, DBA, registered (physical) street, city, state, zip, country, phone, business_org_desc, power units, drivers |

The Motus file carries no names; everything about the carrier comes from the census join. Fax, cell phone, email,
officer and mailing-address columns are never requested.

## What was kept

- The free-text `reason` is mapped to a neutral `action` (granted, reinstated, application_pending,
  application_published, voluntary_suspension, withdrawn, dismissed ...) and never stored: about 6,600 rows read
  'Withdrawn by <email address or user id>'. 17,219 administrative rows (status adjustments, corrections, Motus
  system-issue reinstatements) are not staged.
- Stage `events`: 160,896 neutral status changes, about 9.8 MB gz. Stage `events_diligence` (flagged, never used for
  lead lists or the web file): 24,530 involuntary suspensions, inactivations, revocations, out-of-service and bond
  shortfall changes, about 1.5 MB gz.
- Columns: dot_number, docket_number, mc_number, name, dba, individual, street, city, state, zip5, country, phone,
  authority_type, authority_class, broker, for_hire_freight_carrier, status, action, action_date, power_units,
  drivers.
- People (rule set by the user, 2026-12-09): no row is dropped or masked. `individual` = 1 when the census says
  INDIVIDUAL / sole proprietor or the legal name reads as a person's name (shared screen), else 0; null for the 456
  rows whose USDOT number has no census record. individual = 1 on 3,262 event rows and 886 diligence rows (2,520
  USDOT numbers): the rows the old screen would have removed.
- Web: new for-hire property / household-goods carrier grants (US or Mexico-domiciled, no brokers, freight
  forwarders, passenger, private or 'Enterprise' authorities) in the 90 days to 2026-12-09: 16,031 grants, newest
  first then larger fleets, capped at 1,000 rows (34 with individual = 1). Columns include street and phone.
- `source_as_of` 2026-12-09 = newest status_change_date.

## Gaps

- Includes sole-proprietor carriers under their registered legal names, as published by FMCSA.
- `individual` is a flag from business_org_desc and a name test; it misses some individuals and can flag a company
  named after a person.
- Name, address, phone and fleet size are today's census values, not values at the time of the change.
- Motus starts in 2025; older history is in the legacy AuthHist file (frozen 2026-05-14), not read.
- Many grants go to new owner-operators who never haul a load; 'Pending' rows are applications that may never be
  granted.
- The web file's 1,000-row cap covers only the newest few days of the 90-day window; the stage table has all.

## Scheduled refresh

Daily or weekly: `python3 data/public/fetch/fmcsa_authority_history.py --keep-raw` (about 270 requests, about 18
minutes at 1 request per second). For a rule change with no new data, `--reuse-raw` rebuilds every output from the
saved pages under `<cache>/raw/fmcsa_authority_history/` with no requests.
