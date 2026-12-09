# exim_authorizations: Export-Import Bank of the US authorizations, US exporters

Publisher: Export-Import Bank of the United States. Script: `data/public/fetch/exim_authorizations.py`.
Retrieved 2026-12-09. Latest decision date in the file: **2026-06-30**.

## Source

One CSV of every authorization since 1 October 2006, keyless, on the bank's host:
`https://img.exim.gov/s3fs-public/dataset/vbhv-d8am/data-gov_fy26-q3.csv` (19.4 MB, 53,068 rows). The file name
changes every quarter. The script reads the data.gov catalog page
`https://catalog.data.gov/dataset/authorizations-from-10-01-2006-thru-06-30-2025` (old slug; the page title reads
"Authorizations From 10/01/2006 Thru 06/30/2026"), takes the newest `data-gov_fyYY-qN.csv` linked there, then probes
the next two quarter names (fy26-q4 and fy27-q1 answered 403, i.e. not yet published). It falls back to the q3 file.
Data dictionary: `https://img.exim.gov/s3fs-public/dataset/vbhv-d8am/EXIM_Data.gov_Report_Data_Dictionary.pdf`.

## What was staged

- `authorizations` (51,249 rows, 20 columns): fiscal year, decision date, decision (approved/declined), cancelled
  flag, buyer country, program, policy type, term, NAICS/SIC code and system, product description, exporter
  name/city/state, approved, disbursed/shipped and small-business amounts, aircraft_related flag and basis.
- `exporters` (10,121 rows, 28 columns): one row per exporter name_key + state with distinct deals, authorizations,
  approved / disbursed / small-business totals (approved and not cancelled), aircraft-related deals and approved
  total, first/latest decision, programs, buyer countries, products sample, NAICS codes, match.

Not staged: unique identifier, deal number (used in memory only to count distinct deals), applicant, lender,
borrower (foreign buyer), source of repayment, exposure, woman/minority-owned amounts, interest rate.

Rows dropped: 1,719 with no single named exporter ("N/A", "Multiple - Exporters"), 4 with a foreign exporter, 96
whose exporter name reads as a person's name.

## Aircraft rule

aircraft_related = code starts with 3364 (aerospace products and parts) or the description mentions aircraft,
aviation, helicopter(s), engine(s), airframe(s) or avionics: 2,112 rows (1,639 by NAICS 3364, 473 by description;
89 of those only by "engine", which includes non-aircraft engines). 197 exporters have an aircraft-related
authorization.

## People

Shared name screen (`sam_fpds_entities.person_name_basis`, as in fmc_oti) plus a narrow supplement for two-word
names ("Surname, Given" with a common given name, or two common given names/surnames): 96 rows dropped (35 initial,
34 given_first, 16 given_name, 5 surname_comma_given, 6 two_name_words). The shared screen also drops a few
businesses named after their founder; that was accepted.

## How it joins

No exporter identifier is published, so exporters match the company table on `name_key|state` (after moving a
trailing ", The"). Measured 2026-12-09 (entity keys built 2026-12-09): 713 of 10,121 exporters match; 91 of the 197
aircraft-related exporters match.

## Web file

`data/public/web/exim_authorizations.json`: the 197 aircraft-related exporters ranked by approved amount on
aircraft-related authorizations; columns name, city, state, deals, approved_usd, aircraft_deals,
aircraft_approved_usd, latest_decision, products. No deal numbers or other identifiers.

## Caveats

- Covers only exports the bank financed, insured or guaranteed, not all US exports.
- Amounts are authorization amounts at decision (a policy limit for multi-buyer insurance), not shipments.
- Spelling variants beyond case, punctuation and legal forms stay separate, and an exporter published with several
  states (The Boeing Company: WA, IL, SC) has one row per state.
- The file name changes quarterly; re-run after each quarter.

Licence: U.S. Government work (17 U.S.C. 105). Refresh quarterly.
