# epa_rcra_generators: EPA RCRAInfo waste-handler sites, metal-finishing / machining / aerospace / metals NAICS

Publisher: US EPA (RCRAInfo, via ECHO data downloads). Script: `data/public/fetch/epa_rcra_generators.py`.
Retrieved 2026-12-09 from the weekly download dated 2026-12-06; newest date in the data **2026-12-04**.

## Source

`https://echo.epa.gov/files/echodownloads/rcra_downloads.zip` (118,976,970 bytes, keyless, public domain) holding
RCRA_FACILITIES (1,640,818 handler ids), RCRA_NAICS (436,337 rows, 389,590 ids), RCRA_VIOLATIONS, RCRA_ENFORCEMENTS,
RCRA_EVALUATIONS and RCRA_VIOSNC_HISTORY. Column list: `https://echo.epa.gov/tools/data-downloads/rcrainfo-download-summary`
(names and types only; code values are not documented there). Streamed from inside the zip; the zip is deleted after.

## What was kept

Handlers with any RCRA_NAICS code in the shared target list (same as epa_echo_facilities): 27,483 matched,
**27,377 staged** (14,694 active by the ACTIVE_SITE 'H' flag; 26,679 with coordinates). Generator class: LQG 3,689,
SQG 4,883, VSQG 5,874, not a generator/unknown 12,931. Groups: coating/plating 5,296, other misc. manufacturing
5,172, electronic components 3,295, primary metals 3,170, other fabricated metal 3,158, machine shops 2,355,
aerospace 1,887, instruments 1,479, air transportation 872, MRO 592.

- `handlers` (27,377 rows, 1.5 MB gz): handler_id, name, name_key, city, state, zip5, lat, lon, naics, naics_list,
  naics_group, generator_size (LQG/SQG/VSQG), generator_code, biennial_report_universe, transporter, operating_tsdf,
  active, active_site_flags. No street.
- `handlers_diligence` (27,377 rows, 0.8 MB gz, **flagged**): violation count, last violation date, violations with
  no return-to-compliance date, enforcement count, last enforcement date. No descriptions, citations or amounts.
  12,920 handlers have violations and 12,299 enforcement records.

## Web file

Account map (name, city, state, zip5, naics, generator_size, lat, lon), 3,000 rows: active handlers first; within
them aerospace, machine shops (332710) and coating/plating taken in turn, larger generator class first.

## People

Same screen as epa_echo_facilities: 106 handlers not staged, 4 kept only their trade name, 4 recurring person-like
names kept as companies.

## Gaps

NAICS is self-reported in a side table and missing for most handlers; no registration date (account list, not a
trigger); the ACTIVE_SITE flag string is undocumented, so `active` is an interpretation of its first position;
generator class is a rough size proxy; competing platers appear beside buyers. The review's sample counts held up.

## Scheduled refresh

Weekly with ECHO: one HEAD plus a 120 MB download, about 15 seconds of parsing; rewrites all outputs.
