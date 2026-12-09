# faa_part135_operators: FAA Part 121/135 operators and the aircraft on their certificates (research note, 2026-12-09)

Fills the operator fleet-size hole: every FAA-certificated charter, air-taxi, air-ambulance, commuter and Part 121/135
carrier, with each aircraft authorised on its certificate. Aircraft per operator is a real fleet-size signal.

## Source
- Landing page (FAA Flight Standards): https://www.faa.gov/about/officeorg/headquartersoffices/avs/faa-certificated-aircraft-operators-legal-part-135-holders
- File (linked from the page; keyless plain GET, `User-Agent: ATL-public-data/1.0`):
  https://www.faa.gov/about/officeorg/headquartersoffices/avs/faa-certificated-aircraft-operators-legal-part-135-holders.xlsx
- Re-fetched 2026-12-09: HTTP 200, `application/vnd.openxmlformats-officedocument.spreadsheetml.sheet`, 548,744 bytes,
  server `Last-Modified: Mon, 07 Dec 2026`; the workbook's own modified date is also 2026-12-07.
- The page text says "Updated weekly", "Last updated: Wednesday, September 2, 2026", and that the FAA is merging this
  list with the AVInfo Air Operator search. `source_as_of` = the page date (2026-09-02), as instructed; the file is newer
  (2026-12-07), which agrees with the research review's correction that the file is still being refreshed.
- Terms: no explicit licence; US federal government work (public domain, 17 U.S.C. 105), https://www.faa.gov/web_policies.
- Cadence: weekly per the page. The FAA may move or withdraw the URL when the merge with AVInfo lands: cache each pull.

## Format and schema (verified)
XLSX, one sheet, dimension A1:G11547 (11,546 data rows), shared strings. Parsed with `zipfile` + `xml.etree.iterparse`.

| Column | Meaning | Kept as |
|---|---|---|
| CFR | `135` (11,405 rows) or `121/135` (141 rows) | `cfr`, `cfr_class` (135 / both) |
| CHDO | certificate-holding district office code (82 values, e.g. GL07) | `chdo` |
| DSGN | 4-char operator designator, one name per designator (1,794 designators) | `designator` (stage only) |
| Name | certificate holder name (1,792 names; 2 names hold two designators each) | `name`, `name_key` |
| Aircraft M/M/S | FAA make-model-series text (600 values, e.g. `CE-208-B`, `BHT-407-407`) | `make_model_series` |
| Registration No. | mostly `N` marks; 31 published without the N, 17 small-UAS marks (`FA` + 8 chars, some with `/USA`), 2 Canadian, 1 `Pending`, remarks such as `Exclusive Use` after the mark | `registration_raw`, `n_number`, `n_number_bare`, `reg_kind` |
| Serial No. | manufacturer serial | `serial` |

36 rows carry only CFR..Name: operators listed with no aircraft. There is no address, DBA, NAICS, UEI, DOT, CAGE,
phone, email or person field.

## What was kept and why
- All rows except people: no sector filter is needed, since every Part 121/135 certificate holder is an air
  transportation operator (NAICS 481, one of the layer's five sectors).
- People: 20 operators (42 aircraft rows) dropped because the name reads as an individual's: the shared screen
  `sam_fpds_entities.person_name_basis` (17) plus a supplementary `comma_name` test for the "SURNAME, GIVEN [GIVEN] [& GIVEN]"
  form without any business word (3 that the shared screen passed because the given names were uncommon or two people
  were joined with `&`). Only counts are stored. No blank or redacted names were present.
- Stage: `aircraft` 11,468 rows; `operators` 1,774 rows (1,767 Part 135 only, 7 both 121 and 135; 36 with no aircraft).
- Web file: all 1,774 kept operators sorted by aircraft count, with class counts, registry coverage and the top three
  types; no designators, N-numbers or serials.

## Derived fields (named `_calc`, or described as derived in provenance)
- `family_calc`: aircraft class from an ordered model-family rule on the M/M/S text (helicopter, jet, turboprop,
  piston, uas, unknown; patterns `MMS_RULES` in the script). Checked against the FAA registry's own class for the 11,313
  aircraft found there: 99.61% agree. The 44 disagreements are mostly turbine conversions the M/M/S text does not show
  (turbine Otter/Beaver/DC-3, Soloy T207/T182 conversions, one PA-46 and one DA-50 with turbine engines) and one wrong
  registration. Counts: jet 4,862, helicopter 2,854, turboprop 2,168, piston 1,567, uas 17, unknown 0.
- Registry join: 11,377 of 11,468 aircraft rows have an N-number found in the FAA registry stage; 3,287 of them are
  registered to an owner whose `resolve.nm` key equals the operator's (`owner_is_operator`). The rest are mostly owned
  by trusts, lessors, fractional owners or affiliates (NetJets' 753 registered aircraft: 0 under its own name).
  115 N-numbers appear on more than one certificate.
- `state_reg_calc` / `zip5_reg_calc`: the operator list has no address, so the owner address of registry aircraft is
  used. Tier 1 (`geo_basis_calc = certificate_aircraft`, 620 operators): aircraft on the operator's own certificate
  registered under its own name key. Tier 2 (`registry_name_only`, 266): any registry aircraft owned under the same name
  key; this may be a different firm with the same name, so it only feeds `match_weak`.

## How it joins (keys)
- `n_number` -> `faa_registry.aircraft.n_number`. NOTE: the registry stage stores the mark WITH the leading N
  (`'N' + MASTER N-NUMBER`), so `n_number` here does too; `n_number_bare` is the form without N.
- `name_key` (= `resolve.nm(name)`) + `zip5_reg_calc` / `state_reg_calc` -> entity keys `name_zip5` / `name_state`.
  Operators matched (tier 1 only): name_zip5 583, name_state 18, none 1,173. Tier-2 candidates (`match_weak`):
  name_zip5 251, name_state 3. Name key present anywhere in the layer (any state): 952 operators.
  Aircraft rows by their operator's match: name_zip5 5,078, name_state 89, none 6,301.
- No UEI, DOT or CAGE in the source; `designator` (DSGN) is the FAA operator designator and should join FAA Service
  Difficulty Reports' operator designator if that dataset is added.

## Caveats
- The page date lags the file; the list may be pulled or merged into AVInfo.
- An aircraft can be on several certificates (115 N-numbers), so summing fleets across operators double-counts a little.
- `family_calc` follows the M/M/S text; for turbine conversions the registry class (`registry_class`) is better.
- `registry_serial_match` is false for 435 rows, mostly serial formatting differences the loose rule does not cover.

## What could not be sourced
- Operator addresses, DBAs and contact data: not in this file. The AVInfo Air Operator search has DBAs but is a
  separate dashboard and was not used.
