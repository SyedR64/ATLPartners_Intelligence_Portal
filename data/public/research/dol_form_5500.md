# dol_form_5500: DOL EBSA Form 5500 and 5500-SF filings (headcount proxy)

## Source
- Publisher: U.S. Department of Labor, Employee Benefits Security Administration (EBSA).
- Bulk files (keyless, no login), one zip per form and form year, each holding one CSV of the latest filing per plan:
  - `https://www.askebsa.dol.gov/FOIA%20Files/<year>/Latest/F_5500_<year>_Latest.zip` (Form 5500: generally plans
    with 100 or more participants, plus all multiemployer plans and DFEs)
  - `https://www.askebsa.dol.gov/FOIA%20Files/<year>/Latest/F_5500_SF_<year>_Latest.zip` (Form 5500-SF: small plans)
  - Layouts: `F_5500_<year>_Latest_layout.txt` and `F_5500_SF_<year>_Latest_layout.txt` in the same folder.
- Landing page: https://www.dol.gov/agencies/ebsa/about-ebsa/our-activities/public-disclosure/foia/form-5500-datasets
  answered HTTP 403 "Access Denied" to an automated client on 2026-12-09, so its text (description, terms) was not read.
  The askebsa.dol.gov folder listings also answer 403; the files themselves answer 200.
- Retrieved 2026-12-09. Sizes at retrieval: 5500 2024 28,768,822 bytes; 5500-SF 2024 136,758,786; 5500 2023 29,398,988;
  5500-SF 2023 131,238,115 (the 2025 files exist too: 24,059,076 and 133,102,942 bytes). All six zips showed HTTP
  Last-Modified 2026-12-01; the CSVs inside are stamped 2026-11-25 (used as `source_as_of`).
- Uncompressed CSVs: 5500 2024 137 MB (227,233 rows); 5500-SF 2024 602 MB (801,289 rows); 5500 2023 232,307 rows;
  5500-SF 2023 764,885 rows. UTF-8. The script reads each CSV as a stream from the zip, then deletes the zip.

## Schema (columns read; the rest are never read into the stage)
Form 5500 (140 columns): FORM_PLAN_YEAR_BEGIN_DATE, FORM_TAX_PRD (plan year end), TYPE_PLAN_ENTITY_CD
(1 multiemployer, 2 single-employer, 3 multiple-employer, 4 DFE), TYPE_DFE_PLAN_ENTITY_CD, SPONSOR_DFE_NAME,
SPONS_DFE_DBA_NAME, SPONS_DFE_MAIL_US_* and SPONS_DFE_LOC_US_* addresses, BUSINESS_CODE, TOT_PARTCP_BOY_CNT,
TOT_ACT_PARTCP_BOY_CNT, TOT_ACTIVE_PARTCP_CNT (active participants at end of year), TOT_ACT_RTD_SEP_BENEF_CNT
(all participants at end of year), PARTCP_ACCOUNT_BAL_CNT, CONTRIB_EMPLRS_CNT, TYPE_PENSION_BNFT_CODE,
TYPE_WELFARE_BNFT_CODE, COLLECTIVE_BARGAIN_IND, FINAL_FILING_IND, DATE_RECEIVED.

Form 5500-SF (191 columns): the SF_ equivalents (SF_PLAN_ENTITY_CD: only 1 single-employer and 2 multiple-employer
occur in 2024; no one-participant code appears), SF_TOT_ACT_PARTCP_BOY_CNT / SF_TOT_ACT_PARTCP_EOY_CNT (active),
SF_TOT_PARTCP_BOY_CNT, SF_TOT_ACT_RTD_SEP_BENEF_CNT, SF_401K_PLAN_IND, SF_TOT_ASSETS_EOY_AMT, SF_NET_ASSETS_EOY_AMT,
COLLECTIVELY_BARGAINED. (The research notes' field SF_TOT_ACTIVELIVES_EOY_CNT does not exist; the review's correction
to SF_TOT_ACT_PARTCP_EOY_CNT is right.)

Never read into the stage: sponsor EIN and plan number (used in memory only to drop duplicate filings), phone numbers,
care-of names, administrator, signer, preparer, trustee/custodian, prior-sponsor and plan-name fields, and the SF
compliance questions.

## Terms
U.S. federal government data (a work of the U.S. Government); Form 5500 returns are public disclosure documents that
EBSA publishes as bulk files. The publisher's terms page could not be read (403), and the files state no restriction.

## Cadence
EBSA re-posts each form year's "Latest" zip periodically (Last-Modified 2026-12-01 on all six files). A form year keeps
filling for about two years as extended (to mid-October of the following year) and late returns arrive, so plan year
2025 was not read. The folder year is the form year: in the 2024 Form 5500 file 219,572 of 227,233 rows begin plan year
2024; the rest are short or late filings for other years.

## What was kept and why
Purpose: a company headcount proxy, active participants (employees in the plan) at plan year end.
1. Plan year begins in 2023 or 2024 (44,852 rows for other plan years dropped).
2. Not a DFE (pooled investment entity, no employer): 18,963 dropped.
3. Sponsor name present and not redacted (0 dropped).
4. In scope: the business code is in the ATL sector list, or a rolled-up IRS code containing one, or the sponsor name
   (else dba) matches a company the layer already resolved (`entity_keys.json.gz`, resolve.nm(name)|ZIP5 for mailing or
   location ZIP, then resolve.nm(name)|state). 1,816,777 rows out of scope.
   - BUSINESS_CODE is the IRS principal business activity code (NAICS-based) and is often rolled up with trailing
     zeros: 481000 air transportation, 532400 machinery rental, 541700 R&D, 811210 electronic equipment repair, 334500
     instruments, 447100 gas stations, 424700 petroleum wholesalers, 488300 water transport support. Such a code is in
     scope when a sector code starts with its non-zero prefix of 4+ digits (plus 481000 and 493000, whose 3-digit groups
     are wholly in sector); those rows carry `sector_basis = 'naics_rollup'` (28,755 plans). 332900 and 333900 are
     not kept on the code alone: they are broad groups where the sector codes (ordnance 332992-4, industrial trucks
     333924) are a small part; measured 15,531 and 4,659 filings in a first run.
5. People: 340 rows whose sponsor name reads as a person's name (shared screen `person_name_basis`: 206 middle initial,
   77 given name first, 57 given names/surnames) were not staged; 28 person-shaped dba names were set to null.
6. Duplicates: 409 (same plan and plan year seen twice) dropped, keeping the latest plan-year start, then the latest
   received filing.

Result: `plans` 144,373 rows (5500: 23,956 for 2024 and 24,129 for 2023; 5500-SF: 49,067 and 47,221);
142,847 single-employer, 622 multiemployer and 904 multiple-employer (flagged). `sponsors` 67,067 rows (one per
resolve.nm(name) + ZIP5 with at least one single-employer plan); 560 sponsors with only multiemployer or
multiple-employer plans are left out of `sponsors` because those plans cover many employers.

Sponsor headcount = MAX (not sum) of end-of-year active participants over the latest plan year's single-employer
plans: one employee is usually in a 401(k) and a health plan at the same time. `prev_active_participants_eoy` and
`active_change` give the year-on-year change when the sponsor filed both years.

## How it joins
No hard identifier: the EIN is never stored (contract rule) and the files carry no UEI, CAGE or DOT number.
`name_key` = resolve.nm(name), with `zip5` (mailing), `loc_zip5`, `state`, `city`. Match against the layer's entity keys
(kept rows):
- plans: name_zip5 60,658, name_state 13,524, none 70,191 (of 144,373)
- sponsors: name_zip5 24,421, name_state 6,333, none 36,313 (of 67,067). Of the 48,990 sponsors in sector codes,
  12,677 match the layer and 36,313 are new names; 18,077 out-of-sector sponsors are kept only because they match.

## Web file
`data/public/web/dol_form_5500.json`: in-sector sponsors (sector_basis not null) with an active count, the top 1,500 by
`active_participants_eoy` (ties by name), with city, state, ZIP5, code, plan year, active and total participants,
change vs the prior year, plan types and `in_layer` (591 of the 1,500 match the layer). No EIN or plan number.

## Caveats
- Active participants are not total employment: ineligible staff and excluded classes are missing, and in pension plans
  eligible non-contributing employees count as active. Large firms often file per subsidiary or per benefit program,
  and the same company can appear under several ZIPs (e.g. a benefits office and the head office), giving more than one
  sponsor row; plan-specific suffixes in names ("-BENEFITS", "- RETIREMENT") are not removed by resolve.nm.
- Firms that use a PEO or a parent's plan appear under that sponsor. Small firms with no plan, or with a small unfunded
  or insured welfare plan (exempt from filing), are absent.
- Some single-employer filings are union-management trusts named "BOARD OF TRUSTEES ..." that cover one employer's
  staff; they stay in `sponsors` under that name.
- Rolled-up IRS codes bring some off-sector sponsors (541700 includes biotech R&D, 811210 consumer electronics repair).
- `name_state` matches can be coincidental for common names.

## Could not be sourced
- The publisher's landing/terms page (403 to automated clients).
- Large-plan financials (Schedules H and I are separate zips; not read). Plan assets are given for 5500-SF rows only.
- Plan year 2025 (files exist but are still filling).
