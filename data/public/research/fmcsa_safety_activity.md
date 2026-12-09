# fmcsa_safety_activity: FMCSA carrier activity and insurance on file

Researched and built 2026-12-09. Script: `data/public/fetch/fmcsa_safety_activity.py`. Stage:
`<cache>/stage/fmcsa_safety_activity/activity.jsonl.gz` and `insurance.jsonl.gz`. Research ids:
`fmcsa_sms_pass_property_scores`, `fmcsa_insurance_bond_files`, `fmcsa_inspection_file`.

Scope rule: activity and insurance only. Nothing enforcement-like is read. The script never requests SMS BASIC
measures, inspections-with-violation counts, acute/critical indicators, out-of-service counts, inspection violation
totals or crash data. It reads only the columns listed below.

## Sources (data.transportation.gov, publisher FMCSA, Socrata SODA2, no key or app token)
| Role | Socrata id | Rows (2026-12-09) | Updated | Columns read |
|---|---|---|---|---|
| SMS inspection totals, interstate + intrastate hazmat | `4y6x-dmck` SMS AB PassProperty | 673,595 | monthly snapshot, 2026-11-13 | dot_number, insp_total, driver_insp_total, vehicle_insp_total |
| SMS inspection totals, intrastate non-hazmat | `h9zy-gjn8` SMS C PassProperty | 1,459,346 | same snapshot | same four |
| Names, fleet, mileage | `kjg3-diqy` SMS Input - Motor Carrier Census Information | 2,132,941 | same snapshot | dot_number, legal/dba name, physical address, carrier_operation, hm_flag, pc_flag, mcs150_date, add_date, nbr_power_unit, driver_total, recent_mileage(+year), classification flags. Phone, fax, e-mail and mailing address exist but are never requested. |
| Inspection activity | `fx4q-ay7w` Vehicle Inspection File | 8,290,866 (inspection dates 2023-12-08 to 2026-12-06) | daily | aggregated on the server only: `$group=dot_number` with count(*), max(insp_date), max(insp_carrier_name), max(insp_carrier_state); a second pass counts levels 1, 2, 5, 6 |
| Sole-proprietor flag | `az4n-8mr2` Company Census File | 216,773 rows with business_org_desc = INDIVIDUAL | daily | dot_number only |
| Insurance on file (current) | `c5y8-a4uz` Motus Insur - All With History | 190,795 | daily | docket, usdot, form, type, class, max_cov_amount, underl_lim_amount, effective_date, insurer name (policy_no not requested) |
| Insurance ended (current) | `3uet-3z4i` Motus InsHist - All With History | 103,936 | daily | same plus filing_status_reason, ins_type_desc, cancl_effective_date |
| Insurance on file (legacy) | `ypjt-5ydn` Insur - All With History | 467,984 | FROZEN 2026-05-14 | prefix_docket_number, type, class, max_cov_amount (thousands of USD), underl_lim_amount, effective_date (MM/DD/YYYY), form, insurer |
| Docket -> USDOT for legacy rows | `6eyk-hxee` Carrier - All With History | 1,860,604 | FROZEN 2026-05-14 | docket_number, dot_number |

The research notes named `ypjt-5ydn` for insurance. Its description now says "last refreshed on 05/14/2026 and will no
longer be updated". The current filings are in the Motus file `c5y8-a4uz`, which also carries `usdot_number`, so no
docket join is needed. Legacy rows are used only for dockets with no row in either Motus file (294,358 dockets, about
317,570 legacy rows before the USDOT screen). The near-copy `qh9u-swkp` (ActPendInsur) and the "Motus Complete"
validation datasets (`6w58-hmdi`, `ar36-s8qt`, described as "not an official production publication") are not used.

Access notes: CSV paging with `$limit=50000`. Grouped queries over the inspection file take about 50 s per page.
They are stable with `$order=dot_number`. Ordering SMS files by `:id` hung once, so they are paged by `dot_number`.
One connection reset was retried. A full run makes 185 API calls, spaced at least 1.5 s apart, and takes about 50 minutes.

## Terms
No licence text is published. Every dataset's Socrata metadata has `license: null`. These are US federal government
datasets (17 U.S.C. 105). The inspection file description says driver information is not included in public
inspection files "due to privacy restrictions". No driver field exists or is read.

## Cadence
SMS files: monthly (snapshot 2026-11-13 in this run). Inspection, census and Motus files: daily. Legacy L&I: frozen.
Re-run monthly after the SMS snapshot.

## What was kept and why
- Universe: USDOTs in `entity_keys.json.gz` (63,445) plus USDOTs with 5 or more inspections in the 24 months
  2024-12-07 to 2026-12-06, counted from the inspection file or from SMS insp_total. That gives 225,042 candidates.
  All FMCSA carriers fall in trucking (484) or carry freight for a sector company. The extra 5+ inspection rule is the
  activity threshold the task set.
- Dropped, not staged:
  - USDOTs the Company Census marks INDIVIDUAL.
  - Names that read as a person's name under the shared screen `sam_fpds_entities.person_name_basis`.
  - Blank or redacted names.
  - Passenger carriers (pc_flag) that match no entity key. Bus and coach operators are outside the five sectors.
  - Counts are in provenance.
- activity: one row per kept USDOT that has any census, SMS or inspection record. The row carries:
  - identity and address for joining;
  - operation and classification flags;
  - power units, drivers, recent VMT and its year;
  - SMS inspection totals (all, driver, vehicle);
  - `inspections_24m`, `vehicle_inspections_24m` and `last_inspection_date` from the inspection file.
- insurance: every Motus current and history filing for a kept USDOT, plus legacy rows for dockets not in Motus.
  Fields: type (BIPD / cargo / surety_bond / trust_fund), form (BMC-91X, BMC-34, BMC-84, ...), primary or excess,
  coverage in USD, underlying limit, insurer, effective date, status, end_date, source and as_of.
  - status `active` means the effective date is on or before retrieval. `pending` means a future effective date.
  - History statuses are `cancelled`, `replaced`, `name_change` and `ended`.
  - Legacy rows carry `active_or_pending_as_of_freeze`.
- Web file: the 500 carriers with the most inspections in 24 months, passenger carriers excluded. Columns: name, dba,
  city, state, operation, inspection counts, power units, drivers, recent VMT, the largest active BIPD limit and its
  insurer, broker bond on file, and entity match. It holds no USDOT, docket or other identifiers.

## Units and quirks
- Motus `max_cov_amount` is in dollars ("750000.00"). Legacy `max_cov_amount` is in thousands ("00750" = $750,000).
  Legacy cargo and bond rows give "00000", so their coverage is null.
- SMS census dates are `DD-MON-YY` (e.g. 09-AUG-26). Two-digit years up to next year are read as 20xx, the rest as
  19xx. Inspection dates are `YYYYMMDD`, legacy insurance dates `MM/DD/YYYY`. All are stored ISO.
- `recent_mileage` = 0 is stored as null.
- Large private fleets (Wal-Mart Transportation, FedEx) appear. FedEx shows no BIPD filing in either insurance file.
  Large carriers can self-insure, and self-insurance is not in these files.
- `sms_insp_total` (SMS window ending at the 2026-11 snapshot) and `inspections_24m` (window ending 2026-12-06)
  differ slightly.

## How it joins
- `dot_number` (string, no leading zeros) is the primary key against `fmcsa_census` and the layer's `dot` entity key.
- `docket` is an MC/FF number with leading zeros dropped, matching `fmcsa_census` mc_number style.
- `name_key` = `resolve.nm(name)` with `zip5` / `state` for name matching.
- `match` records the first entity key hit: dot, name_zip5, name_state, or null.

## What could not be sourced
- SMS "average power units" and "carrier segment" are not in the published SMS files.
- "Vehicles inspected" is only in Inspections Per Unit (`wt8s-2hbx`, keyed by inspection_id), which cannot be grouped
  per USDOT on the server. Vehicle-level inspection counts are used instead.
- The legacy InsHist file `6sqe-dvqs` was not read; cancellations come from Motus history only.
- Legacy rows can be stale after 2026-05-14.
