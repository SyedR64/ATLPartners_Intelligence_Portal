# faa_sdr: FAA Service Difficulty Reports, accessory and system components

Trigger feed: part makers whose components keep showing up in failure reports, by ATA chapter. Operators, aircraft
registrations and serial numbers are not kept. No person rows.

## Source (re-fetched 2026-12-09, no key, User-Agent `ATL-public-data/1.0`)

Yearly CSVs linked from https://www.faa.gov/av-info/download_SDR:
`https://external.apic4e.faa.gov/sdrs/retrieve/SDR-2026.csv` (26.3 MB, 56,052 rows) and `SDR-2025.csv`
(33.2 MB, 67,655 rows). 76 columns. The server ignores Range requests, so both files are pulled whole, read once
and deleted.

## What was kept

- Stage `reports`: 18,619 rows, 1.07 MB gz. ATA/JASC chapters 24, 28, 29, 31, 32, 34, 36, 49 (8,039, basis `ata`)
  plus accessory, instrument and avionics part names in other chapters (10,580, basis `part_name`; mostly emergency
  light battery packs, actuators, sensors, valves). Columns: difficulty_date, submission_date, jasc_code,
  ata_chapter, aircraft make/model, engine make/model, `name` (part maker, else component maker), part name, part
  number, part condition, part location, part times, component fields, nature of condition codes, and
  `discrepancy_short` (kept only when 200 characters or less with no email, phone or employee number; 11,019
  dropped).
- Never staged: operator and submitter designators, operator control number, FAA office, N-number, serial numbers.
- Web: part maker x ATA chapter, reports with a difficulty date in the last 12 months, top 300 of 442 pairs, with
  latest date, distinct part numbers, top parts, aircraft and conditions. 38 KB.
- `source_as_of` = newest submission date (2026-12-08).

## Gaps

- 74% of kept reports name no part or component maker; makers are FAA codes (HNYWL, HMLTNSNSTRND) not expanded.
- Reports come mostly from large air carriers, so counts track fleet size as much as reliability.
- No operator column by design, so this is not an operator lead list.

## Scheduled refresh

Weekly: re-run; it downloads the current and previous year files (about 60 MB), rebuilds and deletes them.
