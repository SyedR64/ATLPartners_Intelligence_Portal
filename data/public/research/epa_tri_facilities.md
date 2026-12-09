# epa_tri_facilities: EPA Toxics Release Inventory plants, metal-finishing / machining / aerospace / metals NAICS

Publisher: US EPA, TRI Program. Script: `data/public/fetch/epa_tri_facilities.py`. Retrieved 2026-12-09.
Reporting year **2024** (the newest basic data file; 2025 and 2026 answer 404), as-of 2024-12-31.

## Source

`https://data.epa.gov/efservice/downloads/tri/mv_tri_basic_download/2024_US/csv` (60,550,684 bytes, 77,295
facility x chemical rows, 122 columns; keyless, public domain). The server answers HEAD with 500 and ignores Range,
so the script probes years with GET from the current year down and streams the first that answers. Landing page:
`https://www.epa.gov/toxics-release-inventory-tri-program/tri-basic-data-files-calendar-years-1987-present`.

## What was kept

Facilities whose PRIMARY NAICS or NAICS 2-6 has a target code (shared list), rolled up to one row per TRIFD:
12,247 chemical rows, **4,117 plants** (2,975 with a parent company). Groups: primary metals 1,404, coating/plating
877, other fabricated metal 563, electronic components 398, aerospace 275, machine shops 266, other misc. 183,
instruments 147. TRI does not cover air transportation or MRO. Biggest parents: Berkshire Hathaway 75 plants, AZZ 50,
Nucor 49, RTX 42, Parker Hannifin 35, GE 27, Honeywell 21, Cleveland-Cliffs 20, Hydro Extrusion 20, Howmet 20.

- `facilities` (4,117 rows, 0.4 MB gz): trifd, registry_id (FRS id, joins ECHO), name, parent_name,
  parent_standard_name, parent_key, foreign_parent_standard_name, parent_duns, city, county, state, zip5, lat, lon,
  naics, naics_primary, naics_list, naics_group, industry_sector, federal_facility, year, chemicals_reported.
- `facilities_diligence` (4,117 rows, 0.2 MB gz, **flagged**): total, on-site and off-site releases and production
  waste in pounds (gram-reported dioxin rows converted), chemicals and Form A counts. Environmental metric; never in
  the web file.

## Web file

Account map with parent (name, parent, city, state, naics, lat, lon), 3,000 rows: aerospace, machine shops (332710)
and coating/plating first (taken in turn), then the other codes, each by parent and name.

## People

TRI filers are plants with 10+ employees, so person names are rare: 2 plants not staged; 10 person-like names kept
because the plant reports a corporate parent or the name recurs (CURTISS-WRIGHT, ROCKWELL COLLINS, WYMAN-GORDON);
1 parent name blanked.

## Gaps

Only plants above TRI's employee and chemical thresholds report, so many small machine shops and platers are absent
(use ECHO and RCRAInfo for them). The review's row count (77,295) was right; its note that 2023 answered 500 does not
matter because 2024 is newest. Releases are chemical pounds, not freight or revenue.

## Scheduled refresh

Annual: data are due 1 July and EPA publishes from late July, with revisions later. Run each August and after
revision notices; the script picks the newest year automatically (one ~60 MB download, seconds to parse).
