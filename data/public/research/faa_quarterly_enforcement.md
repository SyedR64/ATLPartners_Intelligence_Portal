# faa_quarterly_enforcement: FAA quarterly case report (organisations), diligence table

Diligence only. Staged as `cases_diligence`; no web file and nothing used in titles, notes or scores. Organisation
rows only.

## Source (re-fetched 2026-12-09, no key, User-Agent `ATL-public-data/1.0`)

https://www.faa.gov/about/office_org/headquarters_offices/agc/practice_areas/enforcement/reports (last updated
2026-07-17) links four xlsx files, Q3 2025 to Q2 2026 (12-14 KB each), and PDFs for 2006 to Q1 2021. The script
takes every xlsx link on the page.

## What was kept

- Stage `cases_diligence`: 110 rows (27 + 15 + 30 + 38), 3.8 KB gz. Columns: case_number, name, name_key,
  entity_type, entity_type_label, known_date (Excel serial to ISO), action, sanction_amount_usd, sanction,
  initial_action_note (Q4 2025 only), report_quarter, quarter_start_date, quarter_end_date, source_file.
- Entity types: 77 air carrier or commercial operator, 30 repair station, 2 certificated school, 1 ODA holder.
  No individual rows appear in these files; the screen (entity type and shared person-name screen) dropped 0.
- `source_as_of` = end of the newest quarter, 2026-06-30 (newest DATE KNOWN 2026-02-27).

## Gaps

- No violation category or regulation column in the files.
- PDF quarters (2006 to Q1 2021) are not read; Q2 2021 to Q2 2025 are not published on the page.
- The Q4 2025 file has an INITIAL ACTION column and no SANCTION column; sanction is derived from ACTION there.

## Scheduled refresh

Quarterly: re-run after the FAA posts a new xlsx; the script rebuilds from every linked file and deletes downloads.
