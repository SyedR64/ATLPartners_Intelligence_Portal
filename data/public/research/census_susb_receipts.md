# census_susb_receipts: Census SUSB 2022 receipts by NAICS and enterprise size

Ratio table for buy-side diligence: receipts per employee by industry and company-size class, used with a
headcount (e.g. `dol_form5500_multiyear` active participants) to give a revenue estimate labelled est. No company
or person rows.

## Source (fetched 2026-12-09, no key, User-Agent `ATL-public-data/1.0`)

| File | URL | Size | Last-Modified |
|---|---|---|---|
| U.S./state x NAICS x detailed enterprise size | https://www2.census.gov/programs-surveys/susb/tables/2022/us_state_naics_detailedsizes_2022.txt | 6,995,555 B, 67,867 rows | 2025-04-10 |
| U.S./state x 6-digit NAICS x 9 size classes | https://www2.census.gov/programs-surveys/susb/tables/2022/us_state_6digitnaics_2022.txt | 56,000,447 B, 570,105 rows | 2025-04-10 |

Landing page: https://www.census.gov/data/tables/2022/econ/susb/2022-susb-annual.html. Columns: STATE, NAICS,
ENTRSIZE, FIRM, ESTB, EMPL (mid-March), PAYR and RCPT ($1,000), noise flags EMPLFL_N / PAYRFL_N / RCPTFL_N
(G < 2%, H 2-5%, J 5%+), descriptions. 2022 is an Economic Census year, so receipts are published (next: 2027).
The Census API needs a key now; these bulk files do not.

## What was kept

- Stage `receipts` (73,653 rows, 1.7 MB gz): every U.S. row of the detailed-sizes file (43,980 rows, NAICS
  2-6 digit, about 27 size classes including '<N' subtotals) plus state rows of the 6-digit file (29,673 rows,
  9 broad classes) for NAICS codes starting 3364, 336992, 3329, 3327, 3328, 481, 4881, 484, 4885, 4931, 4247,
  3241, 5413. The detailed file's state rows stop at the 2-digit sector, which is why the 6-digit file is used
  for states.
- Fields: naics, size class label with min/max employees and a subtotal flag, firms, establishments,
  employment, payroll_usd, receipts_usd (RCPT x 1,000), `receipts_per_employee_calc` (computed here), noise flags.
- Web: 2,408 rows, U.S. receipts per employee for the 106 NAICS codes in the list, every detailed size class.
- Check against the review: 336413 = 726 firms, 96,154 employees, $33.48B, $348k per employee; 488510 =
  15,852 firms, 323,348 employees, $129.2B, $400k per employee. Both match.

## Caveats and gaps

- **Freight brokerage receipts are gross** (review caveat): for 4885 / 488510 receipts include the carrier
  pay-through, so receipts per employee overstate a broker's net revenue. Say so whenever a broker estimate is shown.
- Small classes are noisy (flag J) and swing: e.g. 481111 scheduled passenger air shows about $1.1M per
  employee for firms under 5 employees vs $505k overall.
- Size classes are enterprise (whole-company) employment; NAICS is 2017 (QCEW uses 2022).
- No D/S withheld flags occur in 2022 (noise infusion instead); the script would null such values if they appeared.

## Scheduled refresh

Nothing changes until the 2027 Economic Census SUSB tables (about 2029-2030). A refresh is a re-run of
`python3 data/public/fetch/census_susb_receipts.py` with `YEAR` changed; about 5 seconds, 63 MB of raw text,
deleted after staging.
