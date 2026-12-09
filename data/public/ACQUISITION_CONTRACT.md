# Acquisition engine data contract (public-data layer -> Acquisition engine page and Ask)

Producer: `data/public/fetch/score.py` (branch public-data). Consumers: the Acquisition engine page (os-parity) and Ask.
Everything is built from public records; the score itself is modelled, so it is always shown with an **est.** chip.

Run order: `resolve.py` (entities, links) -> `score.py` (acq_targets, web files, index.json "acquisition") ->
`build_db.py publish`. score.py reads `entities` and `links` (merged=1 only) as resolve.py wrote them and writes only
`acq_targets`; it never changes `entities`, `links` or `match_stats`.

## Files
| File | What |
|---|---|
| `data/public/web/acquisition_targets.json` | the page's data: the top add-on companies per segment (up to 500 each), <= 3 MB |
| `data/public/web/sources.json` | one object per dataset for the Sources drawer (shape below) |
| `data/public/index.json` | every source: title, publisher, url, retrieved, source_as_of; table row counts; match stats; the "acquisition" section |
| `data/public/atl_public.sqlite.gz` | the database for Ask; build_db.py publish decides which `acq_targets` rows and columns go in |

The local database's `acq_targets` table holds every scored row (one per entity and segment), platform rows and
same-company registrations included.

## `acquisition_targets.json`
```json
{
  "built": "2026-12-08",
  "title": "Acquisition targets from public records",
  "score_note": "How the score is built (modelled: shown as est.)",
  "score_bands": "the band behind each signal's points",
  "weights": {"mro": {"faa_ratings": 30, "...": 0}},
  "fact_notes": {"awards": "what each fact means and where it comes from"},
  "row_notes": {"parent": "...", "same_company_ids": "..."},
  "segment_rules": {"mro": "..."},
  "size_rule": "when a company is platform-size or owned by a large parent",
  "exclusions": {"rule": "non-profits and public bodies", "persons": "persons and sole proprietors"},
  "rule": "how the top rows are picked and ties broken",
  "segments": [
    {"key": "mro",       "label": "Aerospace MRO and components", "portco": "aa"},
    {"key": "logistics", "label": "Freight brokerage and carriers", "portco": "ar"},
    {"key": "defense",   "label": "Defense engineering and services", "portco": "tr"},
    {"key": "fueling",   "label": "Airport fueling and ground support", "portco": "sk"},
    {"key": "leasing",   "label": "Aircraft leasing and fleet owners", "portco": "sl"}
  ],
  "signals": [
    {"key": "faa_ratings",   "label": "FAA repair ratings", "source": "faa_repair_stations", "est": false},
    {"key": "fleet",         "label": "Aircraft owned (count; average age calculated)", "source": "faa_registry", "est": true},
    {"key": "power_units",   "label": "Trucks (power units)", "source": "fmcsa_census", "est": false},
    {"key": "drivers",       "label": "Drivers", "source": "fmcsa_census", "est": false},
    {"key": "awards",        "label": "Federal contract obligations, FY2024 to date", "source": "usaspending_awards", "est": false},
    {"key": "sba",           "label": "SBA loans (size, recency)", "source": "sba_loans", "est": false},
    {"key": "entity_age",    "label": "Years since formation; status", "source": "state_registries, gleif_lei, sam_fpds_entities", "est": false},
    {"key": "lei",           "label": "Legal entity identifier (status)", "source": "gleif_lei", "est": false},
    {"key": "airport",       "label": "Nearest jet-fuel airport (distance calculated; traffic)", "source": "faa_airports_fuel, bts_t100", "est": true},
    {"key": "corroboration", "label": "Public sources that agree", "source": "faa_repair_stations, ...", "est": false}
  ],
  "signal_est_notes": {"fleet": "which part is calculated", "airport": "miles is a great-circle calculation"},
  "sources": [{"key": "faa_registry", "title": "...", "publisher": "FAA", "url": "...", "retrieved": "2026-12-08", "as_of": "2026-12-07",
               "as_of_label": "optional", "files": [{"url": "...", "as_of": "2026-12-07"}]}],
  "counts": {"mro": {"scored": 0, "platform": 0, "add_on_companies": 0, "same_company_registrations": 0}},
  "cut": {"mro": {"last_score": 0, "next_score": 0, "tied_at_cut": false, "rows_at_cut_score": 0, "rows_at_cut_score_listed": 0}},
  "privacy_screen": {"built": "2026-12-08", "rule": "...", "rows_listed": 0,
                     "counts_this_publish": {"rows_dropped_name_not_a_business": 0, "...": 0},
                     "counts_since_fetch": {"rows_dropped_name_not_a_business": 0, "...": 0},
                     "rows_dropped_by_segment_since_fetch": {"mro": 0}},
  "rows": [ { /* one target, keys below */ } ]
}
```
`cut` has an entry only for a segment with more than 500 listed candidates (more add-on rows than the list holds);
a segment with 500 or fewer (fueling and leasing today) has no `cut` key, since nothing is cut. `last_score` is the
500th listed row's score, `next_score` the first row left out; `rows_at_cut_score_listed` counts the rows at
`last_score` that made the list. Rows are counted after the publish name screen (below), so a row the screen would
drop never takes a place in the 500.

`privacy_screen` is written by `build_db.py publish`, not by score.py: `rule` is the publish screen's text,
`rows_listed` the rows left after it, `counts_this_publish` and `counts_since_fetch` the rows dropped (name not a
business; record left out of the database), trade and other names blanked, streets cut to the number or blanked and
HTML entities decoded, and `rows_dropped_by_segment_since_fetch` the dropped rows per segment. score.py applies the
same name test before it picks the top 500 (it imports `is_publishable_name` from namescreen.py or build_db.py, and
falls back to build_db's NameScreen), so publish should drop nothing; a non-zero count means the two screens differ.
A signal marked `"est": true` has at least one calculated value; `signal_est_notes` says which.

`sources[]` entries: `as_of_label` is present only when the provenance gives one. `files` is present only when the
dataset was built from two or more source files or URLs; it lists each one (`url`, and its own `as_of` when the
provenance gives one, else null). With one source URL there is no `files` key; `url` is that file.

### Row keys
| Key | Type | Meaning |
|---|---|---|
| `id` | string | stable entity id (`e_` + hash); not for display |
| `name`, `city`, `state`, `zip5` | string | as published by the strongest source |
| `segment` | string | one of `segments[].key` |
| `score` | number 0-100 | **modelled (est.)** fit score |
| `score_parts` | object | `{signal_key: points}`; sums to `score` |
| `sources` | string[] | dataset keys that contributed any fact |
| `facts` | object | values per signal (see below); a signal with no data is absent (never 0) |
| `ids` | object | identifiers found: `uei`, `cage`, `dot_number`, `mc_number`, `faa_cert`, `n_numbers` (count), `sba_loans` (count), `state_ids` ([{state, id}]), `lei`. `ids.n_numbers` counts every FAA registry record linked to the row, whatever its status; `facts.fleet.n` counts valid registrations (status V), including those held by individuals (owner decision 2026-12-09), so `n_numbers` can be larger than `fleet.n`. Show `fleet.n` as "aircraft owned"; `n_numbers` is "registry records linked" |
| `links` | array | `[{"source": "sba_loans", "method": "name+zip5", "confidence": 0.95, "n": 1}]`, one per source and method |
| `min_conf` | number | lowest link confidence feeding this row |
| `size_band` | string | always `"add_on"` in this file (platform rows stay in the database only) |
| `basis` | string[] | why the row is in its segment (primary activity only) |
| `parent` | object, optional | `{"name", "basis", "large"}`: the corporate parent a source names (basis = `usaspending_awards`, `sam_fpds_entities`, `gleif_lei` or `entities`); `large` is false in this file, since a company with a large parent is platform. A parent name that does not pass the publish name screen reads "a parent not named here" |
| `same_company_ids` | string[], optional | entity ids of other registrations of the same company in this segment; only this best-linked one is ranked |

Same company (dedupe within a segment, across states): names are compared after a trailing DBA, D/B/A or ", DBA"
token is dropped. Two registrations are one company when their core names match and either the full normalised name
(legal form included) is the same and distinctive (not a generic name such as JET AIR INC), or they share a UEI, LEI
or named parent UEI/LEI, or they are in the same state. Also one company: a jet center or FBO chain (the core name up
to JET CENTER, JET CENTRE, JETCENTER, FBO, AVFUEL, AIR CENTER or AVIATION CENTER, so TOLEDO JET CENTER and TOLEDO JET
CENTER LLC), in the same state, or across states when the leading word is distinctive (not a generic word such as
REGIONAL, MUNICIPAL or COUNTY, not a business word or digit, 3+ characters); and, in the same state, a name that only
adds HOLDINGS, HOLDING, LEASING, GROUP, II-IV or 2-4 (or "OF" and up to two words) to a base of 2+ words.
Family rules (round 6), also one company:
- registrations that name the same parent, by UEI, LEI or parent name;
- in the same state, the same first two words when one of them is distinctive (3+ letters; not a business word,
  personal name, state code or generic lead word) and either it is not an English word or at most 3 distinct names
  start with the pair (RED STAR AERO ...); or the same distinctive first word that is not an English word (KALITTA AIR
  LLC = KALITTA CHARTERS II LLC);
- outside logistics, in any state: a shared leading name of 2+ words with a distinctive word, that at most 3 distinct
  names start with, followed only by business words, HOLDINGS/GROUP, II-IV or numbers (GUARDIAN FLIGHT LLC =
  GUARDIAN FLIGHT HOLDINGS INC; RED STAR AERO HOLDINGS = RED STAR AERO SERVICES); and "X OF <place>" names with one X
  of 2+ words (FREEMAN HOLDINGS OF BAKERSFIELD = FREEMAN HOLDINGS OF WEST TEXAS). Logistics keeps these to one state,
  since plain trucking names recur across states.

A trailing DBA with no trade name after it is dropped from the listed name (AERO SPRAY INC DBA -> AERO SPRAY INC). The
best-linked one is ranked and lists the others in `same_company_ids`; each other row gets `dup_of` (database only).
Platform rows are grouped the same way, so a platform chain (e.g. one FBO network's sites) is one company per segment.
Generic names in different states (ADVANCED AIR LLC in CA and NC) stay separate rows on purpose.

### Facts
```json
{
  "faa_ratings": ["Accessory", "Instrument"],
  "fleet": {"n": 12, "jets_turboprops": 1, "years_known_n": 11, "avg_age_yrs_calc": 25.6},
  "power_units": 140,
  "drivers": 150,
  "awards": {"usd": 12500000, "n": 9, "by_agency": {"Department of the Air Force": 8000000}},
  "sba": {"n": 2, "usd": 1250000, "last": "2024-06-11", "chargeoffs": 1},
  "entity_age": {"formed": "1998-04-02", "basis": "state_registries", "state": "NY", "status": "On the NY active-entity list", "status_basis": "state_registries"},
  "lei": {"registration": "ISSUED", "status": "ACTIVE"},
  "airport": {"code": "MIA", "name": "MIAMI INTL", "miles": 4.2, "ops": 380000, "ops_est": true, "enplanements": 1000000, "departures_12m": 90000},
  "corroboration": {"datasets": 3}
}
```
- `power_units` and `drivers` are totals from the FMCSA census across the linked carrier records; points are given
  only for trucks on for-hire records (authorised for hire or exempt for hire, and not private property), so a
  shipper's private fleet scores nothing. An entity with only a broker record shows the census figures of the
  broker's own USDOT record; those trucks earn points only when that census record is active (status A) and is a
  carrier record (code C) not also marked shipper (code S). An inactive or shipper census record earns no points.
- `employees_est` (optional): `{"n", "est": true, "source", "year"}`, one employee estimate per company from the
  highest-ranked source on file: BTS P-1(a) carrier employees, then Form 5500 active participants, then the employees
  stated on the latest SBIR award, then PPP jobs reported. Always an estimate: show "about N employees" with an est.
  chip and the source. A shown estimate of 1,000 or more makes the company platform-size (rule P10). The same figures
  are in the size_estimates table of the database.
- `fmcsa_activity` (optional, logistics carriers joined by USDOT number): `recent_vmt` and `recent_vmt_year` (SMS
  census), `liability_cover_usd` (largest active BIPD limit on file), `broker_bond` (an active BMC-84/85 on file),
  `authority_since` (first operating-authority grant, legacy history frozen 2026-05-14) and `authority_active`.
  Shown, not scored.
- `fleet.avg_age_yrs_calc` is calculated (build year minus the mean year of manufacture); it is given only when at least
  60% of the aircraft have a year. Show it with an est. chip. The page reads this key (not `avg_age_yrs`).
- `awards`: `usd`, `n` and `by_agency` share one basis: linked contract awards whose base obligation is dated
  2023-10-01 or later (FY2024 to date). `usd` is the sum of obligations to date on those awards and can be zero or
  negative (net of de-obligations). `by_agency` is the top 5 awarding sub-agencies by the same obligations, so its sum
  never exceeds `usd`; it is left out when no sub-agency is net positive. Label: "Federal contract obligations, FY2024 to date".
- `entity_age.basis` names where `formed` comes from: a domestic state registry formation date first, then the GLEIF
  legal creation date, then the SAM business start date (self-reported). `state` is present only for `state_registries`.
- `airport.miles` is a great-circle distance calculated from the repair-station point or the ZIP centroid, rounded to
  0.1 mile; it is not a published figure (fact_notes says so). `ops` is absent when FAA TAF gives no count; the score
  then leaves out the traffic part instead of scoring it as the lowest band.

Display rules: show the score with an est. chip; show each fact with its source and that source's as-of date (from `sources`);
show an est. chip on `avg_age_yrs_calc` and on `airport.miles`; show link confidence where below 0.95; no raw ids in copy
(show "FAA certificate on file", not the number).

## Segment, exclusion and size rules (summary; the JSON's `segment_rules`, `exclusions` and `size_rule` hold the full text)
- logistics: carrier or broker authority from FMCSA. A shipper (carrier records exist, none for-hire freight, at least
  one private property) does not qualify on broker authority alone (a large retailer's own fleet is not a target).
  A passenger carrier is never logistics, whatever authority it holds (broker authority included), unless it also has
  a for-hire freight carrier record: a name with COACH, BUS, BUSES, MOTORCOACH, LIMOUSINE, LIMO, SHUTTLE or CHARTER
  TOURS (unless the name also says FREIGHT, LOGISTICS, TRUCKING, CARGO, DELIVERY, CARTAGE, MOVING or similar), a SAM,
  USAspending or SBA primary NAICS 4851xx-4855xx or 487110, or an FMCSA carrier record flagged as a passenger
  operator. A shipper by primary NAICS is never logistics: a SAM, USAspending or SBA primary NAICS in 31-33, 42,
  44-45, 211, 324 or 4247 with no 484xxx, 488510 or 493xxx code beside it (the SAM primary NAICS when there is one).
  Shippers with no federal or SBA NAICS on file are not caught by this rule.
- fueling: names with FUEL CELL, FUEL SYSTEM(S), FUEL CONTROL, BLADDER, AERIAL/AIR REFUELING or TANKER are left out
  (component makers and military refuelling, not airport fueling).
- leasing: needs (a) a SAM registration primary NAICS or USAspending recipient top NAICS of 532411, or of 522220 or
  532490 with an aviation word in the name, or (b) at least 5 valid registered aircraft owned (individual owners included since 2026-12-09; not by a
  trustee) together with an aircraft activity signal (532411 or 481xxx anywhere, or a registry owner of 2+ jets or
  turboprops with an aviation or leasing name). A name word alone (LEASING, CAPITAL ...) and a self-reported state
  registry NAICS no longer qualify. Not under (b): a primary activity in manufacturing (31-33) or fuel dealing with
  no 481xxx or 532411 code beside it (the SAM primary NAICS is used when there is one). Not at all, unless it owns 5
  or more aircraft: a tail-number holder (N123AB LEASE LLC) or an aircraft-model holder (G650, GV, CL605, C680, PC12,
  KING AIR ... followed only by LEASING, LLC or similar). `basis` names the signal. Never leasing: an aircraft maker
  (AIRCRAFT MANUFACTURING/MFG/INDUSTRIES/WORKS/FACTORY/DESIGN in the name, an AIRCRAFT name that is word for word an
  FAA registry manufacturer of 50+ registered aircraft such as PIPER AIRCRAFT INC, or a SAM primary NAICS 3364xx,
  unless 532411 or 481xxx sits beside it); and, without a NAICS signal, an MRO firm's own fleet (an entity linked to
  an FAA Part 145 repair station, or whose same-name registration in the same state holds one, stays in
  mro only).
- exclusions, public-body parent: an entity whose named parent is a tribal, state, county or city authority or
  development corporation (TRIBAL/TRIBE ..., a TRIBAL/NATION/COUNTY/CITY/STATE/MUNICIPAL/PORT/ECONOMIC/COMMUNITY
  DEVELOPMENT CORPORATION or AUTHORITY, a public authority name, or a public-body name with no business legal form) is
  not scored.
- exclusions add non-profit and club names: FELLOWSHIP, mission and ministry names (MISSIONARY, MISSION AVIATION,
  MISSIONS TO/OF, MINISTRY, MINISTRIES), AERO/FLYING/GLIDING/SOARING CLUB or ASSOCIATION, CIVIL AIR PATROL, EAA
  CHAPTER, and air-medical or humanitarian flying names: LIFE FLIGHT, ANGEL FLIGHT, WINGS OF HOPE, CARE FLIGHT,
  MERCY AIR/FLIGHT/MEDICAL/HEALTH/HOSPITAL/SHIPS/AIRLIFT/CORPS, HOSPITAL, HEALTH SYSTEM (a bare MERCY is not used,
  as trucking firms carry it). A SAM business type of non-profit (A8, 2U) or a USAspending type of nonprofit,
  foundation or tax-exempt corporate entity excludes the entity wherever it is present, even beside a for-profit type. Bare MISSION is not used (MISSION SOLUTIONS-style firms are companies); a SOARING name with a business
  word (LLC, AEROSPACE, SERVICES ...) stays.
- size (platform), P6: "other than small" makes a company platform in every segment, not only manufacturers. The
  signal is a USAspending business type other_than_small_business (on the recipient record or on the SAM record) or a
  SAM primary_naics_small = N; `size_basis` names which. Only a manufacturer (primary NAICS 31-33) flagged by
  USAspending types seeds the P5 name-word families; any other P6 registration (SAM's own flag, or a
  non-manufacturer) seeds only the P5 same-name rule, and a P4 large-parent finding that rests only on such a P6
  does not seed name-word families either (a self-reported flag would spread to unrelated firms that share a word).
- size (platform): P1-P5 as before, plus brand family rules that are name matches, not confirmed ownership (each
  says so in `size_basis`):
  - P7a: first word is a 3-character brand token (not an English word, state code, given name or surname, rare among
    names) shared with a platform group parent (2+ registrations name it as parent, 2+ US LEIs, or a source names it
    as a large parent), in the segments where that parent is scored (AAR aviation sites yes, AAR trucking no).
  - P7j: a joint venture whose name contains a platform parent's leading two words or distinctive leading word.
  - P7h: a short HAND LIST of well-known large or listed parents whose sites the sources leave unlinked (AAR, L3,
    EMBRAER, SIGNATURE FLIGHT, GE AVIATION/ENGINE/HONDA/ON WING, BOEING, TEXTRON/CESSNA, HONEYWELL, ROLLS-ROYCE,
    SAFRAN, LUFTHANSA TECHNIK, STANDARDAERO, TRANSDIGM, HEICO, HOWMET, GOODRICH, VSE AVIATION, GENERAL DYNAMICS,
    UNITED LAUNCH ALLIANCE, ATLANTIC AVIATION, AMERICAN/DELTA/UNITED AIRLINES, FEDEX, UPS, XPO, JB HUNT, SCHNEIDER
    NATIONAL/LOGISTICS, TARGET (exact name), WALMART, HOME DEPOT). It is marked "HAND LIST, not from the data" in
    `size_rule` and in each row's `size_basis`; aerospace-only stems apply in mro, defense, fueling and leasing.
- size (platform), round 6 rules:
  - P4 large parent, added tests: the parent has 3+ child registrations in the data (SAM/USAspending registrations
    naming its UEI) or consolidates 2+ LEI-registered US subsidiaries in GLEIF, or its legal name has a listed-company
    or foreign-group marker (GROUP, INC.; P.L.C./PLC; N.V.; S.A.; AG; SE; GMBH; a name marker, not a confirmed
    listing). These two tests make the child platform but do not seed name-word families. `size_basis` reads
    "P4 subsidiary of <parent>"; a parent name that fails the publish name screen reads "a parent not named here".
  - P8 BTS T-100 traffic (mro, defense, fueling, leasing): the registration's name (legal form aside, 2+ words, exact
    match with and without the legal suffix, no fuzzy matching) is a BTS T-100 carrier with 1,000,000+ passengers,
    10,000+ departures or 100,000,000+ lb of freight in a 12-month window on file, and the registration owns
    aircraft or has a primary NAICS 481xxx. `size_basis` gives the figures, not the carrier's name.
  - P9 sibling family: registrations naming the same parent UEI, or whose names agree up to " - " or " – "
    (TRIUMPH ACTUATION SYSTEMS - YAKIMA with TRIUMPH ACTUATION SYSTEMS LLC), are one family; if any member is
    platform by P1-P8, every member is ("P9 sibling of platform-size <name>"; a sibling name that fails the publish
    screen reads "a registration not named here").

## Database table `acq_targets` (local; build_db.py publish picks what is published)
`entity_id, segment, score, score_est (1), rank_in_segment (add-on companies only; null for platform rows and for
same-company registrations), size_band ("platform" or "add_on"), size_basis (JSON list of reasons), name, city, state,
zip5, score_parts, facts, basis, min_conf, n_datasets, sources, ids, links, parent (JSON), same_company_ids (JSON),
dup_of (the ranked entity id this registration belongs to; set on same-company add-on rows and on grouped platform
rows)`. The published gz carries `dup_of` only if build_db.py publish selects it.

## Agreed with the page (os-parity), 2026-12-08
- `sources[].key` values are exactly the dataset keys used in `signals[].source`; a signal with two or more sources
  lists them separated by ", " (e.g. `"faa_airports_fuel, bts_t100"`).
- `acquisition_targets.json` stays at or under 3 MB (row objects, not columnar), with up to 500 rows per segment.
- Also written: `data/public/web/sources.json`, one object per dataset:
  `{"dataset","title","publisher","source_url","retrieved","source_as_of","refresh","licence_short","rows_kept",
    "provenance":"data/public/provenance/<ds>.json","gaps":[...]}` for the page's Sources drawer. `gaps` are read from
  the provenance file at run time; no gap text is written in score.py.

**Individuals (owner decision 2026-12-09).** Rows are no longer screened for persons: a target whose records all read as a person or sole proprietor is kept and carries `individual: 1` (and `individual_basis`), so the page can narrow the list to organisations. Data from sources whose fetch has not yet been re-run still lacks the individuals that fetch left out; `sources.json` says per dataset (`individuals`: included, masked, screened, by_design or none).
