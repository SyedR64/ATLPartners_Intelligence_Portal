# uk_hmrc_traders: UK importers and exporters of aircraft, aircraft parts and gas turbines

Publisher: HM Revenue & Customs, on www.uktradeinfo.com. Script: `data/public/fetch/uk_hmrc_traders.py`.
Retrieved 2026-12-09. Trade month: **September 2026** (files `importers2609.zip`, `exporters2609.zip`, last modified
10 Nov 2026).

**A reference list of UK firms, not US targets.** It is not matched to the US company table and has no `match` column.

## Source

The page `https://www.uktradeinfo.com/trade-data/latest-bulk-data-sets/` links, under "Importer and exporter details",
one zip of importers and one of exporters for the latest month. The folder in the link changes every month
(`/media/abnk2thi/importers2609.zip`, `/media/r1ibub35/exporters2609.zip`), so the script reads the links from the page
on every run. The OData interface is not used. Three requests per run, under 10 seconds.

Each zip holds one tab-separated text file, no header, 59 columns: month (`202609`), a line number, trader name, five
address lines, postcode, then up to 50 commodity codes (CN8). The line number is a continuation counter: a trader with
more than 50 codes continues on lines 2, 3, ... (merged by the script). Checked on 2026-12-09: 115,453 import lines
(114,081 traders) and 50,867 export lines (50,366 traders). A few code cells are 2-digit chapter numbers (`88`, `84`)
with no 8-digit code. The page says the lists cover UK traders trading with non-EU countries and GB traders trading
with EU countries. No values, volumes, partner countries or company numbers.

## What was kept

- Traders with any code starting `88` (HS chapter 88: aircraft, drones, parachutes, parts) or `8411` (turbojets,
  turboprops, other gas turbines and parts), including the bare chapter entry `88`: 917 importers and 918 exporters.
  No logistics filter: the files list goods codes only.
- Dropped and counted, names never stored: 1 placeholder (`GBNONEU`) and **25 person names** (sole traders):
  14 by the shared screen `sam_fpds_entities.person_name_basis` (11 given_name, 3 given_first), 9 by this dataset's
  supplement `given_any` (HMRC often prints sole traders surname first, `SURNAME GIVEN MIDDLE`; the FAA-derived name
  list is extended with a short UK/female given-name list), 2 by `joint_names` (`A & B`, both people). A guard keeps
  names whose legal form was split by HMRC's fixed-width wrapping (`HAMBLE AEROSTRUCTURES LIMITE D`) or is foreign
  (`SP. Z O.O.`). fmc_oti's `no_business_word` supplement is not used: it would drop firms such as `RYANAIR DAC`,
  `ORSCHELN EUROPE`, `Safran Nacelles`.
- Address: only `town` (one address part chosen by rule: the lowest part that is not a country, county or street-like
  line, trailing county removed) and `postcode_district` (outward code, e.g. `RG14`). Streets and full postcodes are
  never written; raw zips are deleted after staging.

Stage `<cache>/stage/uk_hmrc_traders/traders.jsonl.gz`: **1,809 rows** (897 import, 912 export; 1,300 distinct
traders), 42.5 KB. Fields: name, town, postcode_district, postcode_area, region (postcode-area name), direction,
aero_codes (8-digit), aero_chapter_only_entry, products, n_codes_month, month, as_of.

Product mix (rows): aircraft parts 1,365; turbojet/turboprop parts 362; gas turbine parts 296; turbojets 77; other
gas turbines 74; unmanned aircraft 70; parachutes 60; turboprops 19; aircraft 14; chapter-only 18.

## Web file

`data/public/web/uk_hmrc_traders.json`: one row per trader (both directions combined), traders with an aircraft (8802),
aircraft-part (8807) or turbine (8411) code: 1,211 eligible, first 1,000 by number of aero codes, then both directions,
then aero share of the trader's codes; listed by name. Columns: name, town, district, region, direction,
commodity_codes, products, month. Drone-only and parachute-only traders stay in stage.

## Terms

Open Government Licence v3.0; site footer: "All content is available under the Open Government Licence v3.0, except
where otherwise stated". Attribution carried in provenance and the web note: *Contains public sector information
licensed under the Open Government Licence v3.0.* No key, login or registration.

## Caveats

- One month only; traders absent in September 2026 are missing. Code breadth is not size.
- Heading 8411 brings in power, oil and gas firms (industrial turbines); chapter 88 brings in drone retailers and
  skydiving clubs. `products` tells them apart.
- Some names are foreign firms with UK addresses (EU airlines, overseas online sellers), kept as published.
- 14 rows have no town (the address has no usable town line). Names keep HMRC's wrapping spaces.
- No Companies House, VAT or EORI number, so ties to UK registers are by name + district only.
