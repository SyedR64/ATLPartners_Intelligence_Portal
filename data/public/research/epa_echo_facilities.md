# epa_echo_facilities: EPA ECHO facility register, metal-finishing / machining / aerospace / metals NAICS

Publisher: US EPA, Enforcement and Compliance History Online (ECHO). Script: `data/public/fetch/epa_echo_facilities.py`.
Retrieved 2026-12-09 from the weekly export dated 2026-12-06; newest date in the kept rows **2026-12-04**.

## Source

`https://echo.epa.gov/files/echodownloads/echo_exporter.zip` (448,811,657 bytes, keyless, public domain), one CSV
`ECHO_EXPORTER.csv` (2.17 GB unzipped, 3,246,314 facilities, 133 columns). Column notes:
`https://echo.epa.gov/tools/data-downloads/echo-exporter-summary`. The zip is streamed to disk and the CSV is read row
by row from inside it; the zip is deleted after staging.

## What was kept

Facilities with any NAICS code (FAC_NAICS_CODES plus the CAA, CWA and RCRA program NAICS lists) in the target list:
3327xx machine shops/turned products, 332811-332813 heat treating, coating and plating, 3329xx, 3364xx aerospace,
336992, 3344xx, 3345xx, 331xxx metal mills and foundries, 3399xx, 488190 aircraft support/MRO, 481xxx air
transportation (4-5 digit codes count when every child code is a target, e.g. 33271, 3328, 48819).
59,604 facilities matched; **59,081 staged** (39,343 active; all have ECHO coordinates).
Largest groups: other miscellaneous manufacturing 14,136 (3399xx is broad: jewelry, signs, sporting goods),
coating/plating/heat treating 9,715, primary metals 8,399, other fabricated metal 6,166, electronic components 5,989,
machine shops 5,156, instruments 3,300, aerospace 3,088, air transportation 1,627, MRO 1,195.

- `facilities` (59,081 rows, 4.7 MB gz): registry_id, name, name_key, city, county, state, zip5, lat, lon, naics
  (first listed code when it is a target, else first target code; ECHO marks no primary), naics_list, naics_group,
  sic, sic_list, active, federal/major flags, program flags (air, water, RCRA, TRI, GHG), rcra_ids and tri_ids for
  joins to the two sibling datasets. No street, no report URL, no demographic fields.
- `facilities_diligence` (59,081 rows, 3.3 MB gz, **flagged**): inspection, informal/formal action, penalty and
  compliance-status counts and dates, overall and per program (CAA, CWA, RCRA, SDWA), plus federal case counts,
  last date and penalty total. No narrative, no case ids. Never used in the web file.
- `portfolio_sites` (18 rows): the portfolio companies' own plants found by name in the whole register (any NAICS),
  the centre list for "within driving distance".

## Portfolio sites found

Valence Surface Technologies (16 rows): VALENCE SURFACE TECHNOLOGIES in Wichita KS, Gardena CA (two rows plus
COAST PLATING DBA VALENCE LOS ANGELES, two of them inactive) and Lynwood CA; VALENCE EVERETT, Everett WA;
VALANCE (sic) SURFACE TECHNOLOGIES DBA FOUNTAIN PLATING and FOUNTAIN PLATING CO, West Springfield MA; CAMETOID
TECHNOLOGIES in Manchester CT and South Windsor CT; add-ons under their own names: H&W GLOBAL INDUSTRIES (Blairsville
PA), B&M PAINTING (Camden AR, one active, one inactive), CIL METAL FINISHING (Lawrence MA), FORESIGHT FINISHING
(Tempe AZ, one active, one inactive). Not found: C.I.L. Electroplating by that name, and Valence sites that web search results place in Eastman GA,
Grove OK and Seattle WA (not checked on Valence's own site; ECHO may carry them under predecessor names).
Precise Aerospace & Defense (2 rows): PRECISE METAL PRODUCTS, Phoenix AZ (one active at NAICS 336413, one inactive),
the company ATL acquired to form the platform. The brief's search terms PRECISE AEROSPACE / PRECISE MACHINING match
only other companies (Yorba Linda/Corona CA aerospace plastics, a Tulsa OK machine shop, a Cedar Park TX etcher);
they are listed in provenance and not staged.

## Web file

Account map only (name, city, state, zip5, naics, lat, lon), 3,000 rows: active facilities first; within them
aerospace (3364xx), machine shops (332710) and coating/plating (3328xx) taken in turn (1,000 each), ordered by the
number of EPA programs the site is in. No compliance fields, titles or notes mention compliance.

## People

Shared screen (`sam_fpds_entities.person_name_basis` + the exim two-word supplement), skipped for names with an
industrial/trade word (plating, foundry, mfg ...), a spaced legal form ("L P") or a single hyphenated token
(CURTISS-WRIGHT). 523 facilities not staged; 22 'OWNER DBA TRADE NAME' rows keep only the trade name; 13 person-like
names recurring at 3+ sites or in 2+ states (e.g. ROCKWELL COLLINS) were kept as companies. Some small businesses
named after a founder are still dropped.

## Gaps

Plants outside every EPA program are missing; NAICS is often missing or stale; no parent company (TRI has it);
inactive flag lags reality. Facility names differ from legal entities.

## Scheduled refresh

Weekly: run the script after ECHO's weekend rebuild (one HEAD plus one 450 MB download, about a minute of parsing);
it rewrites stage, web and provenance and deletes the raw zip.
