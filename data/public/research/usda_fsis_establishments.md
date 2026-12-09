# usda_fsis_establishments: USDA FSIS Meat, Poultry and Egg Product Inspection Directory

Account list of federally inspected meat, poultry and egg plants (refrigerated shippers) for Arrive.

## Source (re-fetched 2026-12-09, no key, User-Agent `ATL-public-data/1.0`)

| Source | URL | What we read |
|---|---|---|
| Directory CSV | https://www.fsis.usda.gov/sites/default/files/media_file/documents/MPI_Directory_by_Establishment_Name.csv | 7,259 rows, 1,780,678 bytes, Last-Modified 2026-12-07 |
| Landing page | https://www.fsis.usda.gov/inspection/establishment/meat-poultry-and-egg-product-inspection-directory | |

Columns: establishment_id, establishment_number, establishment_name, duns_number, street, city, state, zip, phone,
grant_date, activities, dbas, district, circuit, size, latitude, longitude, county, fips_code.

## What was kept

- Stage `establishments`: 7,244 rows (one per establishment), about 0.5 MB gz. Name, dba (brands), DUNS where given,
  street, city, state, zip5, county, FIPS, lat/lon, size class, activities plus flags (slaughter, processing, export
  certification, egg products), grant_date. Phone, district and circuit are never staged.
- Person screen: 15 establishments whose name reads as a person's name were dropped and 81 person-like dba entries
  removed. The shared screen alone would also have dropped real plants ('Jennie-O Turkey Store', 'Bar-S Foods',
  'In-N-Out Burger'), so names with a food-trade word (FOOD_WORDS in the script) are never treated as people.
- Web: all 7,244 plants; Texas first, then NM, AZ, CA, then the rest; within each group Large, Small, Very Small,
  then no size. Size classes: Large 516, Small 2,917, Very Small 3,001, N/A 716, blank 94.
- `source_as_of` 2026-12-04 = newest grant_date (file dated 2026-12-07).

## Gaps

- grant_date is the date of the current grant of inspection; FSIS re-grants on a change of ownership, so it marks
  ownership or registration changes, not new plants (Cargill Friona shows 2021).
- Size is the FSIS HACCP size class, not shipping volume. No UEI or EIN; DUNS mostly blank.
- State-inspected and custom-exempt plants are not in the file.

## Scheduled refresh

Weekly: `python3 data/public/fetch/usda_fsis_establishments.py` (1 request, about 2 seconds). If FSIS moves the file
the script stops and names the landing page; diff `establishment_number` + `grant_date` to spot new grants.
