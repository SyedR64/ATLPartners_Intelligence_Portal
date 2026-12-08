# sba_loans: SBA 7(a) and 504 loans (FOIA), aerospace, MRO and logistics NAICS

Researched 2026-12-08. Feeds: Aero Accessories (Part 145 MRO targets), Arrive Logistics (small-carrier / broker signal).

## Source

- Dataset page (current): https://data.sba.gov/dataset/7a-504-foia  (title "7(a) & 504 FOIA", identifier SBA-OHA-2016-08-001, publisher U.S. Small Business Administration, topic Capital Access)
  - NOTE: the old CKAN-style paths and `/api/3/action/package_search` now return 404. The portal is DKAN/Drupal; the dataset page lists the files directly.
- Files (all plain CSV, no key, no login, no zip), base `https://data.sba.gov/sites/default/files/uploaded_resources/`:

| File | Bytes (HTTP Content-Length) | Rows | Rows kept by NAICS filter |
|---|---|---|---|
| `FOIA_504_FY1991_FY2009_asof_260930.csv` | 53,682,025 | 111,066 | 1,477 |
| `FOIA_504_FY2010_Present_asof_260930.csv` | 60,306,987 | 119,599 | 2,924 |
| `FOIA_7a_FY1991_FY1999_asof_260930.csv` | 146,535,485 | 337,033 | 761 |
| `FOIA_7a_FY2000_FY2009_asof_260930.csv` | 318,696,252 | 690,333 | 19,054 |
| `FOIA_7a_FY2010_FY2019_asof_260930.csv` | 255,300,948 | 545,751 | 24,774 |
| `FOIA_7a_FY2020_Present_asof_260930.csv` | 188,484,797 | 403,644 | 19,190 |
| `7a_504_foia_data_dictionary.xlsx` | 24,529 | (2 sheets) | |

  Total about 1.02 GB raw, 68,180 kept rows (63,779 7(a), 4,401 504). Measured by a full streaming pass on 2026-12-08 (no raw file written).
- File names carry the as-of stamp `asof_260930` (YYMMDD = 2026-09-30); each row's `AsOfDate` is 2026-09-30. Files last modified 2026-10-30 (Last-Modified header); dataset page "Last modified April 28, 2026" is stale metadata. **The file names change every quarter**, so the fetch script must scrape the dataset page for hrefs matching `FOIA_(7a|504)_.*\.csv` rather than hard-code names. FY ranges also shift (the "FY2020_Present" and "FY2010_Present" files are the open-ended ones).
- Data dictionary: `7a_504_foia_data_dictionary.xlsx` (sheets "7(a) Data Dictionary", "504 Data Dictionary"; Field Name + Definition).

## Terms and cadence

- Dataset page "Additional information": `License: U.S. Government Works`; `Frequency: Quarterly`. Page text: "The FOIA data for the 7(a) and 504 programs are updated quarterly. The data is typically available one month after the quarter has ended." (https://data.sba.gov/dataset/7a-504-foia). Freshest as-of today is 2026-09-30 (FY2026 Q4); next expected about end of January 2027 (as of 2026-12-31).
- U.S. Government Works = public domain in the US, no attribution requirement; cite SBA anyway.
- robots.txt (https://data.sba.gov/robots.txt) only disallows admin/core/search paths; `/sites/default/files/` is allowed.
- Individual borrowers: the file includes sole proprietors under their personal names (BusinessType = INDIVIDUAL). Contract rule applies: keep for matching in stage only, never in web file.

## Schema (real column names, verified on 400 KB heads and full pass)

Both file types are UTF-8, comma-separated, every field double-quoted, header row, empty = blank (no NULL token). Use `csv.DictReader` (names contain commas and embedded quotes). 7(a) has 41 columns, 504 has 39; the two schemas differ.

Common: `AsOfDate, Program, LocationID, BorrName, BorrStreet, BorrCity, BorrState, BorrZip, GrossApproval, ApprovalDate, ApprovalFY, FirstDisbursementDate, ProcessingMethod, TermInMonths, NaicsCode, NaicsDescription, FranchiseCode, FranchiseName, ProjectCounty, ProjectState, SBADistrictOffice, CongressionalDistrict, BusinessType, BusinessAge, LoanStatus, PaidInFullDate, ChargeOffDate, GrossChargeOffAmount, JobsSupported, CollateralInd`

7(a) only: `BankName, BankFDICNumber, BankNCUANumber, BankStreet, BankCity, BankState, BankZip, SBAGuaranteedApproval, InitialInterestRate, FixedorVariableInterestInd, RevolverStatus, SoldSecMrktInd`

504 only: `CDC_Name, CDC_Street, CDC_City, CDC_State, CDC_Zip, ThirdPartyLender_Name, ThirdPartyLender_City, ThirdPartyLender_State, ThirdPartyDollars`

Mapping to the requested fields:

| Output field | Source column | Notes |
|---|---|---|
| program | `Program` | values `" 7A"` (note leading space) and `"504"`; strip and emit `7a` / `504` |
| name | `BorrName` | as published |
| street, city, state | `BorrStreet`, `BorrCity`, `BorrState` | casing is inconsistent (upper, title, lower); store as published, optionally title-case only for display |
| zip5 | `BorrZip` | already 5 digits in all 68,180 kept rows; still `[:5]` and zero-pad |
| naics | `NaicsCode` | 6-digit string; strip; blank in many old rows (see pitfalls) |
| approval_date | `ApprovalDate` | ISO `YYYY-MM-DD`; `ApprovalFY` is the federal fiscal year (Oct to Sep), so Oct 2014 approvals are FY2015 |
| gross_approval | `GrossApproval` | dollars, float string like `5000000.0`. For 504 this is the SBA/CDC debenture amount only (dictionary: "SBA/CDC loan amount"); the bank's share is `ThirdPartyDollars`. For 7(a) it is the total loan |
| sba_guaranteed | `SBAGuaranteedApproval` | 7(a) only; null for 504 (column absent) |
| third_party_dollars | `ThirdPartyDollars` | 504 only; optional extra |
| jobs_supported | `JobsSupported` | lender self-reported created + retained, "SBA does not review, audit, or validate" (dictionary) |
| loan_status | `LoanStatus` | 7(a): `P I F` (with spaces), `PIF`, `CANCLD`, `CHGOFF`, `EXEMPT`, `COMMIT`, `CLOSED`; 504: `PIF`, `CANCLD`, `CHGOFF`, `EXEMPT`, `NOT FUNDED`, `CLOSED`. Normalise `P I F` to `PIF` and keep the code. `EXEMPT` means disbursed and neither paid, cancelled nor charged off (hidden under FOIA Exemption 4), i.e. effectively "active, status withheld" |
| chargeoff_amount | `GrossChargeOffAmount` | dollars; `0.0` when none; `ChargeOffDate` also available |
| franchise | `FranchiseName` (and `FranchiseCode`) | blank for nearly all |
| business_type | `BusinessType` | `CORPORATION`, `INDIVIDUAL`, `PARTNERSHIP`, rarely blank |
| lender_name | 7(a): `BankName`; 504: `CDC_Name` (and `ThirdPartyLender_Name`) | emit `lender_name` = BankName for 7a, CDC_Name for 504; keep `third_party_lender` separately for 504 |
| (extra) | `ProjectState`, `ProjectCounty`, `CongressionalDistrict`, `TermInMonths`, `ProcessingMethod`, `BusinessAge`, `PaidInFullDate`, `ChargeOffDate`, `FirstDisbursementDate`, `LocationID` | cheap to keep in stage |

No `uei`, `cage`, `duns`, `dot_number`, `mc_number`, `faa_cert`, `ein` in the data. The only join keys are name + address (street/city/state/zip5) and NAICS. `LocationID` is the SBA **lender location** code, NOT a loan number: there is no unique loan id, so do not use it as a primary key (the same borrower often has several loans on the same day).

## NAICS filter (final list, 6-digit exact match)

- 336411, 336412, 336413, 336414, 336415, 336419 (336411-336419 aircraft, engines, parts, guided missiles/space vehicles; only codes actually present were observed: 336411, 336412, 336413, 336414, 336415, 336419)
- 488111, 488119 (air traffic control, other airport operations), 488190 (other support activities for air transportation), 488510 (freight transportation arrangement, i.e. brokers/forwarders)
- 481111, 481112, 481211, 481212, 481219 (scheduled and non-scheduled air passenger and cargo, other nonscheduled air)
- 484110, 484121, 484122, 484210, 484220, 484230 (general freight trucking local/long-distance TL/LTL, used household and specialized freight)
- 493110, 493120, 493130, 493190 (warehousing and storage)
- 811310 (commercial and industrial machinery repair), 811219 (other electronic and precision equipment repair)

Kept rows by NAICS (all years): 484110 20,505; 484121 20,728; 484122 1,344; 484210 2,365; 484220 5,249; 484230 2,374; 488510 3,355; 811310 6,388; 811219 1,017; 488190 690; 336413 605; 336412 255; 336411 156; 493110 1,282; 493120 289; 493130 148; 493190 407; 481111 124; 481112 105; 481211 265; 481212 70; 481219 175; 488111 19; 488119 242; 336419 13; 336415 8; 336414 2.

Caveat for the tool pages: 811310 is the generic industrial machinery repair code, not aviation specific (Part 145 repair stations that file as 811310 are mixed in with compressor, hydraulic and plant-equipment repair shops, e.g. a sample 811310 row is a cathodic-protection firm). Aviation-specific MRO signal is 336413 (parts), 488190 (airport/aircraft services) and name keywords (aero, aviation, avionics, aircraft, propeller, turbine, hydraulic). Treat 811310 as "possible MRO", never as a Part 145 certificate. Joining to the FAA repair-station list by name+city+state is the right way to confirm.

## Sample pull

Written to `~/ATL/public-data-cache/raw/sba_loans/sample/` (2.3 MB):
- `FOIA_*_asof_260930.head.csv` : the first 400,000 bytes (HTTP range request) of each of the six files, proving headers and quoting.
- `7a_504_foia_data_dictionary.xlsx` saved as `dict.xlsx`.
- `sample_business_rows.jsonl` : 14 kept rows (corporations only, no individuals).

First business rows (7(a) unless noted; fields: program, name, street, city, state, zip, naics, approval date, gross approval, SBA guaranteed, jobs, status, charge-off, type, lender):

```
7A  Aviation Component Services Inc.  18245 FOREST RD, LYNCHBURG VA 24502   336413  2022-11-02  315000   157500  12  EXEMPT 0  CORPORATION  The First Bank and Trust Company
7A  Ramar-Hall Inc                    26 OLD INDIAN TRL, MIDDLEFIELD CT 06455  336413  2022-11-30  200000  100000  10  PIF    0  CORPORATION  Beacon Bank and Trust
7A  HCH AVIATION LLC                  3516 CHURCHILL DR, NACOGDOCHES TX 75965  488190  2022-10-28  707600  530700  13  CANCLD 0  CORPORATION  Commercial Bank of Texas N.A.
7A  Return To Service, LLC            133 MUNICIPAL DR, NAMPA ID 83687         488190  2022-11-09  744000  558000   8  EXEMPT 0  CORPORATION  Idaho Central CU
7A  Cross country carriers Corp       2301 & 2313 SW 59th Avenue, WEST PARK FL 33023  488510  2022-10-05  3300000  2475000  34  EXEMPT 0  CORPORATION  US Century Bank
504 KARF, LLC                         4981 - 4985 Fyler Ave, St Louis MO 63102 811310  2022-10-05  939000  null  14  EXEMPT 0  CORPORATION  CDC: St. Charles County Economic Development Council
```

## Counts and sizing for the builder

- Stage table (all years, all kept NAICS): 68,180 rows, about 25 MB as gzip JSONL. Blank-NAICS rows are dropped at the filter (cannot be classified).
- Web rule candidates: FY >= 2015 and NAICS in {488190, 811310, 336413, 488510, any 484xxx} gives 35,084 rows; of those 4,518 are `INDIVIDUAL` borrowers (sole proprietors, excluded from the web file), leaving about 30,566 businesses. Take the **1,000 largest by `GrossApproval`** (ties broken by newest `ApprovalDate`), then **sort the output newest first** by `ApprovalDate` (then amount). Say that rule in `note`. 1,000 rows of about 14 short columns is roughly 250 to 350 KB, well under 2 MB.
- Freshest approval date in the data: 2026-09-30 (7(a)); 504: 2026-09-29. FY2026 is complete as of this release.

## Pitfalls

1. **Blank NAICS in old rows**: 7(a) FY1991-1999: 184,071 of 337,033 blank; 504 FY1991-2009: 21,489 of 111,066; 7(a) FY2000-2009: 19,777 blank; essentially none after FY2010. The 1990s counts are therefore undercounts; say so in provenance `gaps`.
2. `Program` has a leading space (`" 7A"`); `LoanStatus` has `P I F` in 7(a) files and `PIF` in 504; strip/normalise.
3. 504 `GrossApproval` is the SBA/CDC debenture (about 40% of project), not the whole project; `ThirdPartyDollars` is the bank loan. Do not sum them as "loan size" without labelling. 504 has no SBA guarantee column and no `BankName`.
4. No loan id: duplicates are normal (e.g. same borrower, same day, two loans of different size). Do not de-duplicate; to roll up per borrower, group on normalised (name, street, city, state, zip5).
5. Borrower and lender names come in mixed case and with trailing punctuation in addresses (`"Street."`); normalise for matching only, keep `name` as published.
6. `JobsSupported` and `BusinessAge` are self-reported by lenders. `EXEMPT` status hides whether a loan is performing.
7. Sole proprietors and individuals appear under personal names (13,409 of 68,180 kept rows are `INDIVIDUAL`); keep in stage for matching only, exclude from web file, and do not print in logs.
8. The 7(a) FY2020_Present and 504 FY2010_Present files are rewritten every quarter, including restated statuses of old loans; always re-pull whole files, never append.
9. A loan in the file is an SBA-backed loan approval, a signal of a small borrower with growth capital, not revenue or a sale intent signal. Wording in the portal should say "SBA-backed loan approved", never "distressed" from `CHGOFF` without context.
10. A few 504 file names/dates drift: rely on the dataset page listing, and fail loudly (do not fall back to stale names) if fewer than six CSV links are found.

## Build plan (data/public/fetch/sba_loans.py, Python 3.9 stdlib)

1. GET `https://data.sba.gov/dataset/7a-504-foia` with `User-Agent: ATL-public-data/1.0`; regex all `href` values ending `.csv` under `/sites/default/files/uploaded_resources/` whose name matches `FOIA_(7a|504)_`; also grab the `.xlsx` dictionary link. Expect 6 CSVs; abort with a clear error if not. Parse `asof_YYMMDD` from the file names for `source_as_of` (2026-09-30).
2. For each file, stream with `urllib.request.urlopen` (or `curl -o` into `~/ATL/public-data-cache/raw/sba_loans/` one file at a time, then delete) and read via `csv.DictReader(io.TextIOWrapper(r, encoding="utf-8", errors="replace", newline=""))`. Compute `sha256` and byte count while streaming for provenance (hashlib on the chunks, e.g. wrap the response in a hashing reader). Largest file is 319 MB, so peak raw disk is under 0.4 GB if deleting as you go (under 1.1 GB if kept); contract limit is 3 GB.
3. Filter: `NaicsCode.strip()` in the list above (set of 27 codes). Also count `rows_source` per file for provenance.
4. Normalise to `stage/sba_loans/loans.jsonl.gz` (one table, `loans`) with fields: `program` (`7a`/`504`), `name`, `street`, `city`, `state` (BorrState), `zip5`, `naics`, `naics_desc`, `approval_date`, `approval_fy` (int), `gross_approval`, `sba_guaranteed` (null for 504), `third_party_dollars` (504), `jobs_supported`, `loan_status` (normalised code), `chargeoff_amount`, `chargeoff_date`, `paid_in_full_date`, `franchise`, `business_type`, `lender_name` (BankName or CDC_Name), `third_party_lender`, `term_months`, `processing_method`, `project_state`, `project_county`, `source_file`. Convert amounts to float or int, blank strings to `None`. Do not store EIN (not present anyway).
5. Aggregate stage table `borrowers.jsonl.gz` (optional): per normalised (name, street, city, state, zip5) count of loans, sum of gross, latest approval date, NAICS set. This is what the entity resolver will join to FAA repair-station and FMCSA carrier tables.
6. Web file `web/sba_loans.json`: apply the web rule above (FY >= 2015, NAICS 488190/811310/336413/488510/484xxx, `business_type != INDIVIDUAL`, top 1000 by `gross_approval`, output newest first). `cols`: `program, name, city, state, zip5, naics, approval_date, gross_approval, sba_guaranteed, jobs_supported, loan_status, chargeoff_amount, business_type, lender_name` (drop street from the web file to save space; keep franchise only if non-empty for at least a few rows). `source_url` is the dataset page, `source_as_of` `2026-09-30`.
7. Provenance `provenance/sba_loans.json`: one `sources` entry per file (url, file, retrieved 2026-12-08, bytes, sha256, source_as_of 2026-09-30); licence "U.S. Government Works" with the dataset URL; refresh "quarterly, about a month after quarter end"; filters = the exact NAICS list and the web rule; tables.loans with `rows_source` (sum 2,207,426 as of 2026-09-30: 111,066 + 119,599 + 337,033 + 690,333 + 545,751 + 403,644) and `rows_kept` (68,180); keys `["name","street","city","state","zip5","naics"]`; gaps: no loan id, no UEI/EIN/DUNS in source, old rows missing NAICS (FY1991-1999 7(a) and FY1991-2009 504), 504 gross excludes bank share, `INDIVIDUAL` borrowers excluded from web, 811310 is not aviation-specific.
8. Verify after the run: kept row counts match 68,180 if the as-of is still 2026-09-30 (they will grow with later releases), web file under 2 MB, no `INDIVIDUAL` rows in web, `raw/sba_loans/` empty except `sample/`.
9. Portal use: Aero Accessories (MRO-adjacent small businesses with recent 336413/488190/811310 loans = growth capital or owner-financing signal, joinable to FAA repair-station list by name+city+state); Arrive Logistics (484xxx/488510 small carriers and brokers with SBA loan size, jobs and charge-off history as a stability signal; join to FMCSA census by name+city+state).
