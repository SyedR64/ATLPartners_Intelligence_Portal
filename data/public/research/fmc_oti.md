# fmc_oti: FMC ocean transportation intermediaries (NVOCCs and ocean freight forwarders)

Publisher: Federal Maritime Commission (FMC). Script: `data/public/fetch/fmc_oti.py`. Retrieved 2026-12-09.

## What was asked, and what could be fetched

| Part | Source | Result on 2026-12-09 |
|---|---|---|
| A. Licensed and registered OTI list | `https://www2.fmc.gov/OTI/reports/OTI_List.xlsx` (about 2 MB, dated daily) | **HTTP 403** to the client name `ATL-public-data/1.0` (server: Microsoft Azure Application Gateway). Not built. |
| B. Weekly OTI licence-applicant notices | `https://www.fmc.gov/wp-json/wp/v2/oti-update` (public WordPress JSON interface of the page `https://www.fmc.gov/licensing-and-certification/ocean-transportation-intermediary-license-status-changes/`) | HTTP 200, 3 pages, 271 notices (2021-06-01 to 2026-12-03), 3,606 applicant blocks. Built as table `oti_applicants`. |

The whole `www2.fmc.gov` host refuses the project client name: the OTI list workbook, the landing page
`https://www2.fmc.gov/oti/`, the `NVOCC.aspx` / `FF.aspx` list pages and the tariff-location reports all answer 403.
The FMC's own catalogue (`https://www.fmc.gov/data.json`) lists the NVOCC and freight-forwarder lists only at those
`www2` addresses, and no copy was found on data.gov. The research note for this source says a browser-style
User-Agent receives the file; this layer sends only its own client name, so part A was skipped and recorded in
provenance `gaps`. The script asks for the workbook once on every run and parses it (zipfile + xml.etree, table
`otis`) if the host ever answers 200; that parser was tested only on a small synthetic workbook built with the
published column names, never on the live file.

## Part B: source and schema

Each notice is an HTML post. Per applicant it has:

- a heading: `Company Name, LLC dba Trade Name (NVO & OFF)`; the tag in brackets is the OTI service applied for
  (`NVO` = non-vessel-operating common carrier, `OFF` = ocean freight forwarder, or both);
- the business address (street line(s), then `City, ST 12345`, or a foreign locality and country);
- `Officer(s):` lines naming people with their titles: **skipped by the parser, never stored**;
- `Application Type:` a free-text line (New NVO & OFF License, QI Change, Adding OFF Services, Name Change to
  "...", License Transfer to "...", Business Structure Change, Additional QI "FIRST LAST", trade-name changes).
  Because it can quote a person's name it is reduced to fixed categories and the text is never stored.

Every notice of the 271 uses the same heading + paragraph layout (checked across all years). Counts measured on
2026-12-09: 2,086 blocks are new-licence applications, 895 QI changes, 163 added QIs, 162 trade-name changes,
155 added services, 125 name changes, 73 licence transfers, 47 business-structure changes, 5 other/unstated.

## What was kept and why

- No sector filter: every OTI arranges ocean freight, so every row is logistics. Rows carry `naics: null` (not
  published) and `naics_est: "488510"` (freight transportation arrangement), an assignment, not a published code.
- People are not staged. 27 applicant blocks were dropped because the legal name (before any d/b/a) reads as an
  individual's name: 14 by the shared screen `sam_fpds_entities.person_name_basis` (9 initial, 3 given_name,
  2 given_first) and 13 by this dataset's supplement `no_business_word` (letters only, 2-4 words, no business,
  legal-form or OTI trade word). Applicants named without any entity or trade word are individuals filing in
  their own name; the shared screen alone missed them. Trade names (38) and quoted new names (2) that read as a
  person's name were also removed from kept rows. Officer names are never parsed.
- One row per company: the 3,579 kept blocks are grouped on `resolve.nm(name)` + zip5 (or + country text when there
  is no US ZIP), giving **3,049 companies** (3,019 US). Address, trade names and latest application come from the
  latest notice; OTI type, application kinds and first/last/new-licence dates span all notices.

Stage table `<cache>/stage/fmc_oti/oti_applicants.jsonl.gz`: name, dba, trade_names, street, city, state, zip5,
country, naics, naics_est, oti_type, nvocc, off, application_kinds, latest_application_kinds,
new_license_notice_date, first_notice_date, last_notice_date, n_notices, renamed_to, notice_url, as_of, year,
name_key, match, match_on (meanings in the provenance file). No phone, e-mail, officer, QI or tax-id field exists.

Web file `data/public/web/fmc_oti.json`: the 1,500 US applicants with the most recent notice (of 3,019), listed by
state then name; columns name, dba, city, state, type, first_notice, latest_notice, latest_application. No
identifiers (the notices publish none).

## How it joins

No FMC organisation or licence number is published in the notices, so the only keys are name + address:
`name_key|zip5` against `name_zip5`, then `name_key|state` against `name_state` in `entity_keys.json.gz`, tried on the
legal name and then each trade name. Measured on 2026-12-09 (entity keys built 2026-12-09): 473 rows match
`name_zip5`, 161 match `name_state`, 2,415 match nothing (634 of 3,049 = 20.8% matched; 10 of the matches came
through a trade name). Most of the population is new to the layer, which is the point of the source.

## Terms and cadence

U.S. Government work (17 U.S.C. 105, no copyright). `www.fmc.gov/robots.txt` disallows nothing. No key, login or
registration. The FMC posts an applicant notice most weeks; re-running the script picks up new notices (3 requests,
under 10 seconds).

## Caveats

- **Applicants, not licensees.** A notice records an application; it does not say whether the licence was issued.
  OTIs licensed before June 2021 that filed nothing since are absent, and registered foreign NVOCCs do not appear.
  The licensed list (part A) is the right population when it can be fetched.
- Addresses are parsed from free text: 37 rows have no zip5 (26 foreign, 7 US lines without a readable ZIP,
  4 without a recognisable locality). One foreign address ending `Panama City, PA` is read as Pennsylvania.
- A company that moved ZIP between notices appears twice; a renamed company appears under both names
  (`renamed_to` carries the quoted new name).
- The FMC's revocation/surrender lists and the non-compliant NVOCC list were deliberately not used (enforcement
  content is out of scope).

## What could not be sourced

The OTI list workbook (licence and organisation numbers, licensed vs registered status, renewal dates, NVOCC and
FF bond amounts and effective dates, surety names): blocked to this layer's client name, see above.
