# dol_form5500_multiyear: Form 5500 sponsors by plan year, 2019-2024 (headcount trend per EIN)

Buy-side diligence: a sponsor's plan-participant count year by year (a headcount proxy for private targets) and an
employee-ownership (ESOP) signal. Complements `dol_form_5500` (plan years 2023-2024, keyed by name + ZIP, no EIN).

## Source (fetched 2026-12-09, no key, User-Agent `ATL-public-data/1.0`)

DOL EBSA Form 5500 FOIA 'Latest' files, one zip per form and form year, each with one CSV
(https://www.dol.gov/agencies/ebsa/about-ebsa/our-activities/public-disclosure/foia/form-5500-datasets):

- `https://www.askebsa.dol.gov/FOIA%20Files/<year>/Latest/F_5500_<year>_Latest.zip` (Form 5500, ~29-31 MB)
- `https://www.askebsa.dol.gov/FOIA%20Files/<year>/Latest/F_5500_SF_<year>_Latest.zip` (5500-SF, ~120-137 MB)

Years 2019-2024 (12 zips, 5.65 million rows read as streams, each zip deleted after reading). 2019-2022 are the
years `dol_form_5500` does not cover; 2023-2024 are read again so the whole trend uses one key (EIN). The columns
used are the same in every year's layout file. CSV stamps inside the zips: 2026-11-25; newest DATE_RECEIVED in the
kept rows: 2026-11-24 (= `source_as_of`).

## ESOP codes (checked)

DOL Form 5500 instructions (2026 edition, the 2024 PDF URL returned 404), 'List of Plan Characteristic Codes for
Lines 8a and 8b': **2O** = ESOP other than a leveraged ESOP, **2P** = leveraged ESOP (acquires employer securities
with borrowed money), **2Q** = the employer maintaining the ESOP is an S corporation. So the review's guess (2O/2P)
is right; 2Q is an add-on code, not an ESOP marker on its own. `esop` = 2O or 2P. Because many listed companies put
an ESOP code on a 401(k) employer-stock fund (KSOP), `esop_standalone` marks an ESOP-coded plan without the 401(k)
code 2J; that is the better employee-ownership signal (807-856 sponsors a year vs 875-925 with any ESOP code).

## What was kept

- Filters: plan year begins 2019-2024; single-employer plans only (multiemployer, multiple-employer/PEO, DFE and
  one-participant plans dropped); valid EIN; business code starting 3364, 336992, 3329, 3327, 3328, 481, 4881, 484,
  4885, 4931, 4247, 3241, 5413, or the IRS rollup 336990 (no filer uses 336992; the IRS list stops at 336990, which
  is mostly bicycles, motorcycles and RVs, so it is kept in stage but left out of the web list). The same EIN + plan
  number + plan year filed twice keeps the latest received filing (1,122 duplicates).
- Stage `sponsor_years`: 274,750 rows (6.4 MB gz), one per EIN x plan year (42,546 in 2019 rising to 48,641 in
  2024): ein, name, city, state, zip5, naics, plan_year, active_participants (max over the sponsor's plans, as the
  review advised), total_participants, total_participants_boy, n_plans, esop / esop_leveraged / esop_s_corp /
  esop_standalone / esop_plan_name, forms, latest_received_date.
- Stage `trend`: 62,557 rows (2.6 MB gz), one per EIN: first/last year, active and total participants first/last,
  change_pct_calc (54,704 rows with two or more years), years_present, years_list, esop_any (1,121),
  esop_standalone_any (1,042).
- Web: 300 largest ESOP sponsors (latest ESOP plan year) by active participants: name, city, state, naics,
  active_participants, total_participants, plan_year, esop_standalone, esop_leveraged, esop_s_corp. No EIN.
- People: 1,654 filings whose sponsor name reads as a person's name were dropped (shared screen plus the exim
  two-word supplement). Plan names, signer, preparer, administrator, phone and care-of fields are never read in.

## Gaps

- Participants are not employees: unenrolled staff are missed; welfare and 401(k) plans of the same sponsor differ.
- Plan year 2024 is still filling in (late filers); a sponsor ending at 2023 may simply be late.
- EIN changes after a merger split one company into two trend rows.
- Self-reported IRS business codes; 5413 and 3329 are broad.
- Schedule E / H / I are not read.
- **Contract conflict**: CONTRACT.md says EIN is never stored; this round's brief asks for EIN as the join key. It is
  in the stage tables only, never in the web file or notes. Drop the column if the contract rule stands.

## Scheduled refresh

Monthly: `python3 data/public/fetch/dol_form5500_multiyear.py` (about 2-3 minutes, about 1 GB downloaded in turn,
at most one zip on disk at a time). Add the next year to `--years` once DOL posts its folder.
