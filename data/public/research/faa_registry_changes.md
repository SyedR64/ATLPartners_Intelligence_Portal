# faa_registry_changes: business registrants adding aircraft (FAA aircraft registry)

Trigger feed: companies whose aircraft registrations were issued in the last 12 months. Built from the registry
stage table already on disk; no new download.

## Source

`<cache>/stage/faa_registry/aircraft.jsonl.gz` from data/public/fetch/faa_registry.py (FAA releasable database
retrieved 2026-12-08, MASTER.txt dated 2026-12-07; 319,771 aircraft).

## What was kept

- Business registrants only: registrant type 2 partnership, 3 corporation, 7 LLC, 8 non-citizen corporation, with
  the registry's person rule false; then the shared person screen on each name (104 aircraft rows dropped).
- Stage `adds`: 14,991 registrants (name key + state) with at least one aircraft whose certificate issue or last
  action date falls in 2025-12-07 .. 2026-12-07; 11,545 of them have certificates issued in the window (22,731
  aircraft). 617 KB gz. Columns: name, city, state, zip5, registrant_type, aircraft_added_12m, aircraft_acted_12m,
  fleet_now (status V), added by class, new builds, fractional, models_added, first/latest added date, latest
  action date.
- Stage `snapshot_index`: 77,488 business registrants now, with valid aircraft count and a hash of sorted
  N-numbers, 1.86 MB gz.
- Web: top 500 by aircraft added, 81 KB. `source_as_of` = 2026-12-07.

## Gaps

- The registry has no "date added". Certificates are reissued on renewal (every 7 years) as well as on a change of
  owner, so aircraft_added_12m includes renewals.
- Drones count as aircraft (Zipline, Amazon MK30, crop-spraying multirotors top the list); trust companies (names
  ending TRUSTEE) hold aircraft for unnamed owners.
- One company under several LLCs shows as several rows.

## How the weekly diff would run

1. Re-run faa_registry.py (the FAA rebuilds the file every business day).
2. Copy last week's `snapshot_index.jsonl.gz` aside.
3. Run `faa_registry_changes.py --previous-index <that file>`. Each adds row gains fleet_change_since_previous;
   a registrant whose nnum_hash changed while its count did not swapped aircraft. Registrants missing from the new
   index disposed of their whole fleet.
