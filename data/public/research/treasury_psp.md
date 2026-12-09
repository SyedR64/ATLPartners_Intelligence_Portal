# treasury_psp: U.S. Treasury Payroll Support Program recipients (PSP1, PSP2, PSP3)

## Source
U.S. Department of the Treasury, Office of Capital Access. The Payroll Support Program (PSP) paid about $59 billion
in three rounds to passenger air carriers, cargo air carriers (PSP1 only) and aviation contractors, for employee
wages, salaries and benefits. Each round has one public page with one CSV and a "data current as of" stamp:

| Round | Law | Page | CSV | Data current as of |
|---|---|---|---|---|
| PSP1 | CARES Act (2020) | https://home.treasury.gov/policy-issues/coronavirus/assisting-american-industry/payroll-support-program-payments | https://home.treasury.gov/system/files/136/PSP1-08-17-2023.csv | 2023-08-17 |
| PSP2 | Consolidated Appropriations Act, 2021 | https://home.treasury.gov/policy-issues/coronavirus/assisting-american-industry/payroll-support-program-extension-payments | https://home.treasury.gov/system/files/136/PSP2-07-27-2022.csv | 2022-07-27 |
| PSP3 | American Rescue Plan Act of 2021 | https://home.treasury.gov/policy-issues/coronavirus/assistance-for-american-industry/payroll-support-program/psp3 | https://home.treasury.gov/system/files/136/PSP3-07-27-2022.csv | 2022-07-27 |

The PSP3 page was found from the programme hub
(https://home.treasury.gov/policy-issues/coronavirus/assistance-for-american-industry/airline-and-national-security-relief-programs);
the earlier research note had said no PSP3 file existed. All three pages and CSVs answered HTTP 200 to the plain client
name `ATL-public-data/1.0` on 2026-12-09 (no browser user agent needed). The CSV files carry a Last-Modified date of
2026-08-19 (re-posted); their content stamps are the dates above.

## Schema (as published)
- PSP1: Participant Type, Participant, City, State, Agreement Date, Total Payroll Support, Total Note Principal Amount,
  Total Number of Warrants, Warrant Exercise Price. UTF-8 with BOM. 611 rows (352 passenger carriers, 38 cargo carriers,
  221 contractors).
- PSP2: Applicant/Participant Type, Applicant/Participant, City, State, Application Date, Agreement Date, Total Payroll
  Support, Total Note Principal Amount, Total Number of Warrants, Warrant Exercise Price. Windows-1252 (non-breaking
  spaces before footnote numbers in the header, one en dash in a name). 489 rows (306 passenger carriers, 183 contractors).
- PSP3: Participant Type, Participant, City, State, Agreement Date, Payroll Support, Anticipated Note Principal,
  Anticipated Number of Warrant Shares, Warrant Exercise Price. Windows-1252. 484 rows (304 passenger carriers,
  180 contractors).
- Amounts are text like `"$8,501,564 "`; N/A where no note or warrants; dates are M/D/YYYY. A few names carry a footnote
  digit glued to the end (`INC.8`, `LLC9`).

No EIN, UEI, ZIP, street, phone, e-mail or person contact fields exist in any file.

## Terms
U.S. Government work; not subject to copyright (17 U.S.C. 105). Treasury's site policies page sets no reuse restriction
on these files. No key, login or registration.

## Cadence
Static. The programme is closed (Treasury reports closeout activities completed as of May 2024). Re-run only to pick up
a re-posting.

## Award sizing (for the lead's payroll proxy; quoted from Treasury's own guidelines)
- PSP1 guidelines (3/30/20, https://home.treasury.gov/system/files/136/Payroll-Support-Procedures-Form-FINAL.pdf),
  "Awardable Amounts": payroll support is awardable "in an amount equal to the compensation paid by the applicant to its
  employees ... for the period from April 1, 2019 through September 30, 2019". Carriers reporting to DOT under 14 CFR
  part 241 were sized on those reported salaries and benefits; other carriers and all contractors on certified wages,
  salaries, benefits and other compensation for the same six months. Treasury could cut awards pro rata within a
  category, and the PSP1 page notes that some contractor awards were increased in February and March 2021 from
  remaining funds.
- PSP2 guidelines (12/29/20): a PSP1 recipient's PSP2 amount is generally its PSP1 approved amount (carriers that do not
  report under part 241 get +15%), or, for new applicants or on request, pay and benefits for October 2019 to March 2020;
  pro rata cuts apply.
- PSP3 guidelines: passenger carriers get $14 billion x (PSP2 amount / $15 billion); contractors get their PSP2 amount.
- So PSP1 `award_usd` is roughly six months of 2019 employee pay and benefits. No employee count is computed in this
  dataset; the lead builds any estimate downstream and marks it est.

## What was kept and why
Everything except: one PSP3 placeholder row (name and city read TEST), and 5 rows whose name reads as an individual's
name (a sole carrier operator, listed in all three rounds, in one round with a D/B/A trade name). The source has no
individual flag, so the shared name screen (`sam_fpds_entities.person_name_basis`) decides; only the count is kept.
No sector filter: the programme's own eligibility limits every row to air carriers and aviation contractors (fuelers,
FBOs, ground handlers, caterers, repair stations, security screeners and similar). Two listed applicants with no
agreement date (no approved award) are kept with `status = applicant_no_agreement`.

Kept: 1,578 recipient rows (PSP1 610, PSP2 487, PSP3 481), rolling up to 704 companies (name_key + state).
Totals by round and type match Treasury's page text (PSP1: $24.9 billion passenger carriers, $827 million cargo,
$2.8 billion contractors).

## Tables (stage)
- `recipients.jsonl.gz`: one row per round x participant: program, name, dba, name_published, name_key, city, state,
  country, recipient_type (passenger_air_carrier / cargo_air_carrier / contractor), status, application_date (PSP2),
  agreement_date, year, award_usd, note_principal_usd (+ basis: total or anticipated), warrants,
  warrant_exercise_price_usd, as_of, match, source_file.
- `companies.jsonl.gz`: one row per name_key + state: psp1_usd, psp2_usd, psp3_usd, total_usd, programs,
  recipient_types, first_agreement_date, as_of, match.

Web file `data/public/web/treasury_psp.json`: all 704 companies, largest total payroll support first (name, city,
state, type, PSP1/PSP2/PSP3 and total USD, first agreement date). About 75 KB.

## How it joins
Only name + city + state are published. `name_key = resolve.nm(name)`; `match = name_state` when
`name_key|state` (or the dba's) is in the layer's entity keys. Measured on the 2026-12-09 run against entity keys built
2026-12-09: 705 of 1,578 recipient rows and 295 of 704 companies match name_state; no other key type is possible.
Contractor match rate is lower (82 of 262 companies with a contractor row) than carriers, because many fuelers, FBOs and ground
handlers are not in SAM/FMCSA/FAA tables under the same name. City is available for a tighter downstream check.

## Caveats
- Treasury lists only one parent or affiliate for some affiliated groups (named in the page footnotes, e.g. a carrier
  paying for a ground-handling subsidiary), so a subsidiary's payroll can sit under the parent's row.
- City/state is the application address, not all operating locations.
- PSP2/PSP3 amounts mostly restate or scale the PSP1 amount, so do not add the rounds together as three payroll
  observations; PSP1 is the 2019 payroll signal.
- Awards could be reduced pro rata; one PSP1 carrier repaid its award in full (page footnote); a few PSP1 rows show $0.
- Names are as published (including typos such as a missing space before INC); the footnote digit and D/B/A split are
  the only edits.

## Not sourced
- No per-recipient employee counts or the basis used for each award (part 241 report vs certified payroll).
- USAspending (CFDA 21.018) carries the same awards as assistance records with recipient UEIs; that would give a UEI
  join but belongs to the usaspending dataset, not this one.
