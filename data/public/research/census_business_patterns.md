# census_business_patterns: sector market size (Census CBP 2023, Census SUSB 2021, BLS QCEW 2025)

Market context only. No company, facility or person rows, so nothing here joins an entity and the match rate is 0
by construction. Research ids: `census_cbp_2023_county`, `census_susb_2021_detailed_sizes`,
`bls_qcew_2025_annual_by_industry`. Script: `data/public/fetch/census_business_patterns.py`.

## Sources (re-fetched 2026-12-09, no key or login, User-Agent `ATL-public-data/1.0`)

| Source | URL | What we found |
|---|---|---|
| County Business Patterns 2023, county file | https://www2.census.gov/programs-surveys/cbp/datasets/2023/cbp23co.zip | HTTP 200, application/zip, 12,919,520 bytes, Last-Modified 2025-06-26. One member `cbp23co.txt` (107,735,449 bytes, 1,100,961 data rows). |
| CBP 2024 (newer?) | https://www2.census.gov/programs-surveys/cbp/datasets/2024/cbp24co.zip | HTTP 200 but text/html (a web page, not the zip): 2023 is the latest county file. |
| SUSB 2021, U.S. and states by NAICS and detailed enterprise size | https://www2.census.gov/programs-surveys/susb/datasets/2021/us_state_naics_detailedsizes_2021.txt | HTTP 200, text/plain, 6,305,748 bytes (the research note's 50.9 MB was wrong; the review's 6.3 MB is right), Last-Modified 2023-12-21, 67,409 rows. |
| SUSB 2022 detailed sizes | .../2022/us_state_naics_detailedsizes_2022.txt | HTTP 404: 2021 is the latest. |
| SUSB 2021, U.S. and states by 6-digit NAICS (added) | https://www2.census.gov/programs-surveys/susb/datasets/2021/us_state_6digitnaics_2021.txt | HTTP 200, 50,857,778 bytes, Last-Modified 2023-12-21, 566,960 rows. |
| QCEW 2025 annual averages, by industry | https://data.bls.gov/cew/data/files/2025/csv/2025_annual_by_industry.zip | HTTP 200, application/zip, 119,556,141 bytes, Last-Modified 2026-08-21, accept-ranges. 2,159 CSV members (one per industry code; the review's "371 files" was wrong), 947 MB uncompressed. |

Why the extra SUSB file: the detailed-size file has state rows only at the 2-digit sector level (`48-49`, `54`,
...). Below the sector it has U.S. rows only. The task asks for state x NAICS x size class, so the 6-digit SUSB file
(states x 2-6 digit NAICS x 9 broader size classes) supplies the state rows; the detailed file supplies the 25
detailed size classes at the U.S. level.

Record layouts read:
- CBP: https://www2.census.gov/programs-surveys/cbp/technical-documentation/records-layouts/2020_record_layouts/county-layout-2020.txt
  (the 2023 header matches: `fipstate, fipscty, naics, emp_nf, emp, qp1_nf, qp1, ap_nf, ap, est, n<5, n5_9, n10_19,
  n20_49, n50_99, n100_249, n250_499, n500_999, n1000, n1000_1..4`). Noise flags G (<2%), H (2-<5%), J (>=5%);
  size-class value `N` = not available or not comparable. Payroll in $1,000.
- SUSB: https://www2.census.gov/programs-surveys/susb/technical-documentation/record_layout_us_and_state_2007_to_present.txt
  (`STATE, NAICS, ENTRSIZE, FIRM, ESTB, EMPL, EMPLFL_N, PAYR, PAYRFL_N, STATEDSCR, NAICSDSCR, ENTRSIZEDSCR`). Flags
  G/H/J noise; D/S = withheld and set to 0. Payroll in $1,000. Size codes are shared by both files (01 total, 02 <5,
  03 5-9, 33 <20, 37 <500 ...; the 6-digit file adds 26 10-19, 34 20-99, 35 100-499, 36 500+).
- QCEW: one CSV per industry with `area_fips, own_code, industry_code, agglvl_code, size_code, year, qtr,
  disclosure_code, area_title, own_title, industry_title, ..., annual_avg_estabs_count, annual_avg_emplvl,
  total_annual_wages, taxable_annual_wages, annual_contributions, annual_avg_wkly_wage, avg_annual_pay, lq_*, oty_*`.
  `disclosure_code` N = not disclosed (values shown as 0; establishment counts are still published).

Terms: U.S. government works, public domain (Census open-data policy; BLS copyright page asks for attribution).
Cadence: CBP annual (~18 months lag); SUSB annual (~2 years lag); QCEW quarterly, annual averages ~8 months after
year end.

## What was kept and why

Kept NAICS (same set for all three sources): the ATL sector prefixes 3364, 4811, 4812, 4881, 484, 4885, 4931, 492,
48832, 48833 (the prefix code and every code below it), the exact sector codes (336992, 332992-4, 334511, 334220,
333924, 811310, 811219, 424710, 424720, 454310, 447190, 457110, 457120, 457210, 532411, 522220, 532490, 541330,
541715, 541712, 561210), their 4-digit parents (3329, 3339, 3342, 3345, 3369, 4247, 4471, 4543, 4571, 4572, 4883,
5222, 5324, 5413, 5417, 5612, 8112, 8113), and 811210 (NAICS 2022 merged 811211-811219 into 811210, so QCEW has
no 811219).

| Table | Level | Rows read | Rows kept |
|---|---|---|---|
| `cbp_county` | county x NAICS, 2023 (94 codes, 3,102 counties incl. statewide 999) | 1,100,961 | 61,557 |
| `susb_state` | U.S./state x NAICS x enterprise size, 2021 | 634,369 (67,409 + 566,960) | 31,961 (2,213 + 29,748; 470 U.S. duplicates of detailed rows skipped, all identical) |
| `qcew` | U.S./state (incl. DC, PR, VI) x NAICS, private ownership, 2025 | 142,308 (in the 96 members opened) | 4,859 (803 not disclosed) |

Suppression is respected: CBP size-class `N` -> null; SUSB D/S -> employment/payroll null (none occurred in the kept
rows); QCEW `disclosure_code` N -> employment, wages and pay null, establishment count kept; location quotient and
over-the-year change follow their own disclosure codes. Nothing is imputed.

Web file (`data/public/web/census_business_patterns.json`, 101 rows): one row per kept NAICS code with national
totals: establishments, employment, average annual pay and over-the-year employment change from QCEW 2025 private
U.S. totals (96 codes), else SUSB 2021 U.S. totals with pay = payroll / employment (5 codes: 4471, 447190, 4543,
454310, 811219), plus SUSB 2021 firm counts and the share of firms under 20 employees. Each row names its source and
year.

## Caveats

- NAICS vintages differ: CBP 2023 and SUSB 2021 are on NAICS 2017 (4471/447190/4543/454310/811219 present, no
  457xxx); QCEW 2025 is on NAICS 2022 (4571/457110/457120/4572/457210, 811210). 541712 (NAICS 2012) is in none.
  332993 has no county row in CBP 2023.
- Parent and child codes overlap (4885 = 48851 = 488510). Never sum across levels.
- CBP and SUSB employment is mid-March with noise infusion; QCEW is an annual average of monthly counts from UI
  records. SUSB counts firms (enterprises) by enterprise size; CBP counts establishments by establishment size.
- CBP county 999 rows are statewide establishments with no county assigned.
- QCEW county and MSA rows exist in the same files but were not kept (scope: U.S. and states).

## How it joins

No company keys. Join on `naics` (company NAICS by prefix, e.g. a 488190 company -> 488190, 4881), `state`
(2-letter) and, for CBP, `county_fips` (5 digits). Used for market sizing, crowding/fragmentation (share of small
firms, establishments per county) and pay benchmarks, not for naming targets.

## Not sourced

- CBP 2024 county file (not posted yet: URL returns an HTML page) and SUSB 2022 state files (404).
- SUSB detailed (25-class) sizes by state below the 2-digit sector: Census does not publish them in this file.
