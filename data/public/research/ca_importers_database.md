# ca_importers_database: Canadian importers of aircraft, aircraft parts and gas turbines

Publisher: Innovation, Science and Economic Development Canada (ISED), from Canada Border Services Agency data;
catalogued on open.canada.ca. Script: `data/public/fetch/ca_importers_database.py`. Retrieved 2026-12-09.
Data year: **2024** (package "Canadian Importers Database (2024)", published 2026-09-24; 2025 not yet listed).

**A reference list of Canadian firms, not US targets.** It is not matched to the US company table and has no `match`
column.

## Source

The keyless CKAN search `https://open.canada.ca/data/api/action/package_search?q=Canadian+Importers+Database` returns
one package per data year (2012 to 2024). The script takes the newest and reads two resources:

| Resource | File | Rows | Aero rows |
|---|---|---|---|
| Major Importers by HS6 | `cid-bdic-majorimportersbyhs62024.xls` (10.6 MB) | 261,371 | 840 |
| Major Importers by HS10 | `cid-bdic-majorimportersbyhs102024.xls` (13.8 MB) | 344,228 | 948 |

Columns: HS code (text), COMPANY-ENTREPRISE, CITY-VILLE, PROVINCE_ENG, PROVINCE_FRA, POSTAL_CODE-CODE_POSTAL,
DATA_YEAR. The catalogue calls the 2024 files XLSX, but they are Excel binary workbooks (xlsb) named `.xls`; the
script carries a small standard-library BIFF12 reader (strings in these files are rich-string records, type 62) and
also reads xlsx (2023) and CSV (2012-2022). ISED's page defines major importers as "the businesses which
collectively account for up to 80% of all imports of a specific product"; importers include customs brokers and their
clients, and non-resident importers. The files carry no value range or size column. Three requests per run, under 10 seconds.

## What was kept

- Rows with an HS code starting `88` or `8411`, grouped on name + postal code into **795 importers**.
- Dropped and counted, names never stored: 3 CBSA placeholder accounts ("release prior to payment", "one-time
  importer") and **1 person-name match** under the shared screen `sam_fpds_entities.person_name_basis` (rule
  `initial`; on inspection it is a business, a known false positive of the shared rule, left out to keep the rule
  uniform). A guard keeps names whose legal form is glued to the previous word (`PROFESSIONALSINC.`). fmc_oti's
  `no_business_word` supplement is not used: Canadian names without an entity word here are firms, divisions or
  public bodies.
- Address: city and province as published, `postal_fsa` (first three characters) only; the full postal code is never
  written. Raw workbooks are deleted after staging.

Stage `<cache>/stage/ca_importers_database/importers.jsonl.gz`: **791 rows**, 19.2 KB (727 in Canada, 64 non-resident
importers in the US). Fields: name, city, province, province_published, country, postal_fsa, hs6_codes, hs10_codes,
products, listed_in, data_year, as_of. 563 importers are in both files, 127 only in HS10, 101 only in HS6.

Product mix (importers): gas turbine parts 423; turbojet/turboprop parts 255; aircraft 100; parachutes 98; unmanned
aircraft 77; other gas turbines 53; aircraft parts 53; turboprops 16; balloons/gliders 4; launch gear/simulators 2.

## Web file

`data/public/web/ca_importers_database.json`: the **714** importers located in Canada, by province then name. Left
out: 64 located outside Canada and 13 numbered companies with no trade name (their name is a corporation number). A
numbered company with a `DBA` name is shown under the trade name; a trailing account-like number (6+ digits) is cut.
Columns: name, city, province, postal_fsa, hs_codes (HS6), products, year.

## Terms

Open Government Licence - Canada (catalogue licence `ca-ogl-lgo`). Attribution carried in provenance and the web
note: *Contains information licensed under the Open Government Licence – Canada.* No key, login or registration.

## Caveats

- Major importers only (up to 80% of each product); small importers are absent. No values or suppliers.
- Importers of record include brokers and carriers, so a listed firm is not always the buyer.
- Heading 8411 brings in pipeline, power and oil-sands firms (industrial turbines and parts); `products` shows which.
- Names are cut at 60 characters, cities at 22, and some words run together in the source.
- Annual, about 21 months behind. No business number, so ties to Canadian registers are by name + city only.
