# sba_ppp: SBA Paycheck Protection Program (PPP) loan-level FOIA data

Researched and built 2026-12-09 (research ids `sba_ppp_foia` and its duplicate `sba_ppp_loans`). Purpose: a
2020-21 headcount (`JobsReported`) and payroll-sized loan amount for private companies in the five ATL sectors, and
for companies the layer already resolved. `jobs_reported` is a 2020-21 headcount, not current size.

## Source

- Dataset page: https://data.sba.gov/dataset/ppp-foia ("Paycheck Protection Program (PPP) FOIA", identifier
  SBA-OCA-2022-07-001, publisher U.S. Small Business Administration). Page states "License: U.S. Government Works",
  "Frequency: Irregular", "Issue date March 3, 2021", "Last modified October 21, 2024".
- Files (all re-fetched 2026-12-09, plain CSV, no key, no login), base
  `https://data.sba.gov/sites/default/files/distribution/SBA-OCA-2022-07-001/`. Bytes are measured download sizes;
  rows are counted in the full pass; every file's Last-Modified header is 2026-06-26.

| File | Bytes | Rows | Rows kept |
|---|---|---|---|
| `public_150k_plus_240930.csv` | 452,077,279 | 968,524 | 69,928 |
| `public_up_to_150k_1_240930.csv` | 413,938,705 | 900,000 | 23,425 |
| `public_up_to_150k_2_240930.csv` | 412,495,612 | 900,000 | 13,633 |
| `public_up_to_150k_3_240930.csv` | 412,228,470 | 900,000 | 19,045 |
| `public_up_to_150k_4_240930.csv` | 403,417,859 | 900,000 | 18,352 |
| `public_up_to_150k_5_240930.csv` | 406,175,547 | 900,000 | 20,899 |
| `public_up_to_150k_6_240930.csv` | 411,120,417 | 900,000 | 20,349 |
| `public_up_to_150k_7_240930.csv` | 405,119,643 | 900,000 | 22,712 |
| `public_up_to_150k_8_240930.csv` | 410,044,760 | 900,000 | 21,681 |
| `public_up_to_150k_9_240930.csv` | 406,277,638 | 900,000 | 17,330 |
| `public_up_to_150k_10_240930.csv` | 410,285,658 | 900,000 | 20,380 |
| `public_up_to_150k_11_240930.csv` | 405,702,746 | 900,000 | 20,279 |
| `public_up_to_150k_12_240930.csv` | 271,182,004 | 599,686 | 15,772 |
| `ppp-data-dictionary.xlsx` | 11,834 | 1 sheet | |

  Total 5.2 GB, 11,468,210 loans. The research note's "12 sibling files" is confirmed; all 13 CSVs were read.
- The `240930` stamp is the data as-of date (2024-09-30). The script scrapes the page for
  `public_(150k_plus|up_to_150k_N)_YYMMDD.csv` links and aborts if fewer than 13 are listed.

## Schema (verified header, 53 columns; dictionary sheet "Field Name | Field Description")

`LoanNumber, DateApproved (MM/DD/YYYY), SBAOfficeCode, ProcessingMethod (PPP first draw / PPS second draw),
BorrowerName, BorrowerAddress, BorrowerCity, BorrowerState, BorrowerZip, LoanStatusDate, LoanStatus, Term,
SBAGuarantyPercentage, InitialApprovalAmount, CurrentApprovalAmount, UndisbursedAmount, FranchiseName,
ServicingLender* (LocationID, Name, Address, City, State, Zip), RuralUrbanIndicator, HubzoneIndicator, LMIIndicator,
BusinessAgeDescription, ProjectCity, ProjectCountyName, ProjectState, ProjectZip, CD, JobsReported, NAICSCode, Race,
Ethnicity, UTILITIES_PROCEED, PAYROLL_PROCEED, MORTGAGE_INTEREST_PROCEED, RENT_PROCEED, REFINANCE_EIDL_PROCEED,
HEALTH_CARE_PROCEED, DEBT_INTEREST_PROCEED, BusinessType, OriginatingLender* (LocationID, name, City, State), Gender,
Veteran, NonProfit, ForgivenessAmount, ForgivenessDate`

Format notes found while building:
- The files are single-byte Latin-1 text, not UTF-8. A lost dash or apostrophe is written as byte 0xBF (e.g. the
  business type "501(c)3 - Non Profit", lender "Fed - Kabbage") and some spaces as 0xA0; the script repairs both.
- Some names carry HTML entities (`&AMP;`); the script unescapes them.
- Blank borrower addresses are sometimes written `N/A` with state `NA`; these become null. BorrowerState/Zip fall back
  to ProjectState/Zip when blank (the review's correction).
- `LoanStatus` is Paid in Full, Charged Off, or "Exemption 4" (disbursed, status withheld under FOIA exemption 4).
- BusinessType values over all 11.47 M rows: Sole Proprietorship 3,449,226; LLC 2,385,321; Corporation 2,324,029;
  Subchapter S Corporation 1,040,233; Self-Employed Individuals 876,198; Independent Contractors 816,784; Non-Profit
  Organization 250,238; Partnership 118,213; Single Member LLC 68,541; and smaller types (full list in provenance).

## What was kept and why

1. Candidate rows (729,171): NAICS in the sector list (prefixes 3364, 4811, 4812, 4881, 484, 4885, 4931, 492, 48832,
   48833 and 23 exact codes; 685,725 rows) or `resolve.nm(name)|zip5` / `|state` in `<cache>/entity_keys.json.gz`.
2. People are not staged, only counted (425,355 rows):
   - business type Sole Proprietorship, Self-Employed Individuals, Independent Contractors, Qualified Joint-Venture
     (spouses): 415,022;
   - shared screen `sam_fpds_entities.person_name_basis` on the name or its part before a dba: 6,649 (this is how
     Single Member LLC and every other type is screened);
   - a second, PPP-built name screen: 3,684. The shared screen's given-name list (442 names from FAA owners) misses
     many names, so the same pass counts first and last words of the 5.1 M names SBA types as individuals, against
     words in business names; a kept name of two or three plain words with no business word is dropped when it reads
     as given name + surname (thresholds and rule in provenance `person_rule`). A spot check of about 180 names this
     screen drops found one business (a French trade name); individuals with a rare given name and a rare surname
     can still slip through. Only word counts are stored (`<cache>/stage/sba_ppp/name_words.json`).
   - 31 rows with a blank or redacted name.
3. Kept: 303,785 loans (261,174 sector NAICS, 42,611 kept only by an entity match), 250,195 borrowers. Largest NAICS
   groups: 484 trucking 128,899; 541 engineering/R&D 50,109; 488 air/freight support 22,077; 811 repair 20,698;
   492 couriers 9,035. Business types kept: Corporation 120,337, LLC 118,853, S-Corp 52,294, Single Member LLC 4,373.
4. Columns never read into output: Race, Ethnicity, Gender, Veteran, proceeds other than payroll, lender addresses.

## Match rate (entity keys built 2026-12-09)

PPP has no UEI, CAGE, DOT or EIN, so only name keys can match.

| Key | Loans | Borrowers |
|---|---|---|
| name_zip5 | 60,645 | 44,589 |
| name_state | 18,370 | 14,512 |
| none | 224,770 | 191,094 |

Of the sector loans, 36,404 match a key (27,898 name_zip5, 8,506 name_state).

## Outputs

- `<cache>/stage/sba_ppp/loans.jsonl.gz`: one row per kept loan (fields in provenance).
- `<cache>/stage/sba_ppp/borrowers.jsonl.gz`: rollup per `name_key` + `zip5`: max jobs reported (overall, first
  draw, second draw), loans, totals, first/last approval, best match key.
- `data/public/web/sba_ppp.json` (444 KB): in-sector borrowers with a jobs figure, top 3,000 by jobs reported (of
  220,154), with `in_layer` (matches a resolved company). No identifiers beyond name, city, state, ZIP5.

## Joins

`name_key` (= `resolve.nm(name)`) + `zip5`, or + `state`; `street` and `city` for review. The borrower rollup is the
natural record to link to an entity; loans hang off it.

## Caveats

- 2020-21 snapshot: firms formed later are absent; `jobs_reported` is self-reported and capped in practice at 500
  (258 kept loans report exactly 500, none more).
- The loan amount approximates 2.5 months of 2019/2020 payroll for first draws, so it is a payroll proxy, not revenue.
- A name match is a candidate link, not a confirmed one; generic names can collide within a state.
- A person's name with a legal form (FIRST LAST LLC) counts as a business under the shared rule.

## Cadence

Static: the programme closed in 2021 and the final release is stamped 240930 (2024-09-30). Re-run only if SBA posts
a new stamp. A full run downloads and parses 5.2 GB in about 5 minutes (one file on disk at a time, deleted after
parsing).

## Not sourced

Nothing was blocked. There is no identifier beyond name and address in the public files, and no current headcount.
