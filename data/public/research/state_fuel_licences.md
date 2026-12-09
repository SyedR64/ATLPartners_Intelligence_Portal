# state_fuel_licences: state fuel-tax licence holders (TX, WA, MO)

The fueling sector's first list of companies: who holds a state fuel-tax licence, which licence, and whether that
licence covers aviation fuel. Built by `data/public/fetch/state_fuel_licences.py`; retrieved 2026-12-09.

## Sources (all keyless Socrata CSV exports, re-fetched and checked on 2026-12-09)

| State | Dataset | Publisher | Rows | Bytes | As of | Licence |
|---|---|---|---|---|---|---|
| TX | Licensed Fuels Taxpayers, [3fc3-wv7y](https://data.texas.gov/d/3fc3-wv7y) | Texas Comptroller of Public Accounts | 235,199 | 12,244,010 | 2026-12-09 (portal rowsUpdatedAt) | Public Domain (portal licence field) |
| WA | Active, Revoked, or Canceled Fuel Tax Licenses, [hkzi-c5cu](https://data.wa.gov/d/hkzi-c5cu) | WA Department of Licensing | 494 | 32,712 | 2026-11-30 (publisher: "as of November 2026"; month end used) | ODbL 1.0 |
| WA | Aircraft Fuel Users Certified by DoL, [4fmy-f43r](https://data.wa.gov/d/4fmy-f43r) | WA Department of Licensing | 70 | 4,421 | 2026-11-30 (same rule) | ODbL 1.0 |
| MO | Motor Fuel Licensee List, [kf27-upwz](https://data.mo.gov/d/kf27-upwz) | Missouri Department of Revenue | 922 | 92,996 | 2026-10-22 (portal and DOR page "Last Updated") | none stated |

Download URL pattern: `https://<domain>/api/views/<id>/rows.csv?accessType=DOWNLOAD`; metadata from
`https://<domain>/api/views/<id>.json`. User-Agent `ATL-public-data/1.0`, one request per second.

## Schema as published

- TX: `Taxpayer ID, Name, City, Zip, License Type` (SODA names tp_id, name, city, zip, permit_type). No street, no
  state, no status, no dates. 228,631 rows have a blank License Type; 6,568 carry one of 15 types (AVIATION FUEL
  DEALER 2,339; DYED DIESEL FUEL BONDED USER 2,018; DIESEL FUEL DISTRIBUTOR 892; GASOLINE DISTRIBUTOR 669; DIESEL
  FUEL SUPPLIER 280; GASOLINE SUPPLIER 204; exporters, permissive suppliers, importers, blender; and DIESEL FUEL /
  GASOLINE DISTRIBUTOR-AVIATION DEALER 13 each).
- WA licences: `Business Name, Alternate Business Name, License Number, License Type, License Status, Cease Date, State`.
  Types: Fuel Distributor 239, Fuel Supplier 147, Aircraft Fuel Distributor 66, Fuel Terminal 28, Fuel Carrier 12,
  Fuel Blender 2. Status Active 493, Canceled 1. `State` is the licensee's home state; no address or city.
- WA aircraft fuel users: `Business Name, Alternate Business Name, City, State, Business Location` (WKT point). The
  publisher says the list holds "individuals or companies" certified to use aviation or jet fuel.
- MO: `DBA Company Name, Status, License Number, Activity Type(s), Eligible Purchaser, Pool Bond, Permissive Supplier,
  Mailing Address, City, State, Zip Code`. Status embeds a date ("ACTIVE 09/21/09"). Activity codes, from the
  Department of Revenue licensee page: S Supplier, P Permissive Supplier, D Distributor, C Transporter, T Terminal
  Operator. Statuses: ACTIVE 526, CANCELLED 327 (plus two spelling variants), REVOKED 38, REINSTATED 29.

## What was kept and why

Table `licences` (one row per licence as published), 8,158 rows:
- every row with a published licence type: all of these are fuel licence holders, i.e. the fueling sector
  (TX typed rows, all WA licences of every status, all WA certified aircraft fuel users, all MO licensees);
- TX rows with a blank License Type only when the name matches a company the layer already resolved
  (`entity_keys.json.gz`, `resolve.nm(name)|zip5`, else `|state_est`): 1,168 rows. The other blank-type rows
  (46,544 company-looking names) are not kept because the file does not say which licence they hold;
- exact duplicate rows kept once (67 TX rows).

Kept by file: TX 6,678 (5,510 typed + 1,168 blank-type matched), WA licences 493, WA aircraft fuel users 65, MO 922.

Table `holders` (one row per `name_key + zip5`; holders with no ZIP group on `name_key + state`), 6,843 rows, 116 of
them licensed in two states; 1,568 hold an aviation-fuel licence.

Aviation flag (licence type covers aviation fuel): TX License Type contains the word AVIATION; WA License Type
"Aircraft Fuel Distributor"; every WA aircraft-fuel-user row. Missouri never: its five activity classes are
motor-fuel classes and none names aviation fuel (airlines appear in MO as suppliers, but the licence class does not
say aviation). 1,579 licence rows are aviation (TX 1,448, WA 131).

## People

No file marks individuals or sole proprietors, so the screen is name-based: the shared
`sam_fpds_entities.person_name_basis` test, then local rules for shapes it leaves through (ET AL co-owner names,
two or more initials, names ending in a listed given name or surname, a listed given name first followed by
non-English words, a DBA whose owner part reads as a person, and a stricter rule for the two files that say they
include individuals). Given names and surnames are counted in memory from the FAA registry stage table. Names with a
connector word (OF, AND, THE, FOR, AT), a business word or a fuel/aviation/farm word are never treated as people.
181,916 rows were dropped as people (1,023 of them typed licence rows; 180,893 TX blank-type rows). No names are
kept anywhere. The strict rule drops a handful of real businesses with two-word brand names; that is the trade-off.

Never staged: the Texas Taxpayer ID (a taxpayer identification number that for many holders embeds the federal EIN);
it is used in memory only to spot duplicate rows. No officer, agent, contact, phone or e-mail fields exist in these
files.

## Joins (keys)

`name`, `dba`, `name_key` (= `resolve.nm(name)`), `zip5` (TX, MO), `state` (WA, MO), `state_est` (TX, derived from the
ZIP3 prefix because Texas publishes no state), `city` (TX, MO, WA users), `street` (MO mailing address), `lat/lon`
(WA users), `licence_number` (WA and MO, per state; stage only). `match` gives the first entity key matched:
licences name_zip5 1,295, name_state 745, none 6,118; of the rows with a published type (the sector rows, excluding
the TX blank-type rows that were kept because they matched) name_zip5 532, name_state 340, none 6,118; aviation
rows name_zip5 159, name_state 93, none 1,327. Holders: name_zip5 1,094, name_state 637, none 5,112. None of the
sources publishes UEI, DOT or CAGE.

## Web file

`data/public/web/state_fuel_licences.json`, 3,036 holder rows: every holder with a current aviation-fuel licence,
then every other current holder matched to a resolved company; columns name, dba, city, state, zip5, licensed_in,
current_licence_types, aviation_fuel, matched_to_resolved_company, as_of. No licence or taxpayer numbers, no status
wording beyond "current", no person rows.

## Terms and cadence

Texas: Public Domain per the portal licence field; the dataset updates daily to weekly. Washington: ODbL 1.0
(attribution; share-alike if a derived database is redistributed); posted monthly, status as of the prior month end,
no status history. Missouri: no licence stated anywhere found; the list was last updated 2026-10-22 and updates
irregularly. Reuse terms for Missouri should be confirmed before publishing rows outside internal use.

## Caveats and what could not be sourced

- Licence issue and expiry dates are not published by any of the three states. Missouri's status date is the date
  the current status took effect; Washington gives only a cease date.
- Texas has no street, state or status; most Texas rows have no licence type. Washington licences have no address.
- No volumes, gallons, tax paid or airport location anywhere; a Texas aviation fuel dealer licence does not prove an
  FBO (airlines and operators fuelling their own aircraft hold it too).
- MO ZIPs for a few CT/MA/NJ addresses are published as 4-digit numbers; the leading zero is restored.
- The person screen is name-based and imperfect in both directions.
- Not covered: other states' fuel licence lists (none checked in this round).
