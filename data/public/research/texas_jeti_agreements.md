# texas_jeti_agreements: Texas JETI applications and executed agreements

Watch list of large planned Texas plants (Jobs, Energy, Technology and Innovation Act school-district value
limitations), for Arrive, Precise, Aero Accessories and Valence.

## Sources (re-fetched 2026-12-09, no key, User-Agent `ATL-public-data/1.0`, 3 requests)

| Source | URL | What we read |
|---|---|---|
| Current agreements page | https://comptroller.texas.gov/economy/development/prop-tax/jeti/current-agreements.php | HTML table, 26 executed agreements: applicant, district, project type, investment, limitation %, minimum jobs; no dates |
| Open-data API behind the applications page | https://api.comptroller.texas.gov/open-data/v1/tables/jeti | JSON, 42 applications: district and district number, negative-recommendation flag, posted documents with posted dates |
| Census 2020 Texas county codes | https://www2.census.gov/geo/docs/reference/codes2020/cou/st48_tx_cou2020.txt | county names for the district's county number |

Terms: robots.txt on comptroller.texas.gov allows `/economy/`; the API host has no robots file. The Comptroller's
privacy policy says information on its sites is public domain and may be copied and used as permitted by law. The
posted PDFs (applications, agreements, contact lists) are not downloaded.

## What was kept

- Stage `agreements`: 42 rows (26 `agreement_executed`, 16 `application_posted`), about 3 KB gz. Application number,
  applicant (`name`), school district, district number, district county, project type, investment (USD, parsed from
  '$1.7 billion'), limitation %, minimum jobs, negative-recommendation flag, application and agreement posted dates,
  counts of amendments and biennial reports.
- Person screen: no applicant reads as a person's name.
- Web: all 42 rows, executed agreements first, newest date first.
- `source_as_of` 2026-12-08 = newest posted document date (Saronic Technologies' four agreements).

## Gaps

- No project city is published; `district_county` comes from the district number (Texas county numbers are
  alphabetical with spaces ignored and 'Mc' sorted as written, so they do not follow FIPS order in the M range). One
  record (Toyota, Southwest ISD) has an invalid district number in the API, so no county.
- Investment, jobs and limitation are only given for executed agreements. Dates are posting dates, not signing dates.
- The API's own `lastUpdated` (2023) and its CSV download link (403) are stale and not used.
- Several rows are phases of one project (TeraFab AI 8 rows, Saronic 4, Sister 1 LLC 5).

## Scheduled refresh

Monthly (or weekly): run the script and diff `application_number` (new applications) and `status` (newly executed).
