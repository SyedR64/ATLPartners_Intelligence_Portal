# gleif_relationships_global: GLEIF Level 2 parent links worldwide, sized per parent

## Why
A subsidiary of a large group should not be ranked as a small independent. GLEIF Level 2 ("who owns whom")
relationship records say which LEI consolidates which, and that includes **foreign** parents of US companies.
The existing `gleif_lei` dataset stages the US LEIs and their US-side links; this dataset adds the global view:
for every parent LEI, how many children it has worldwide and in the US, plus a name for every non-US parent of a
US LEI.

## Source
- **GLEIF Golden Copy, Level 2 relationship records (RR 2.1), CSV zip.** About 24.6 MB zipped, 494,962 records
  (publish of 2026-12-09 08:00 UTC). The file URL carries the publish date and changes every publish, so the
  script reads it from the index API `https://goldencopy.gleif.org/api/v2/golden-copies/publishes/latest`
  (`data.rr.full_file.csv.url`). Landing page: https://www.gleif.org/en/lei-data/gleif-golden-copy/download-the-golden-copy
- **GLEIF API** `https://api.gleif.org/api/v1/lei-records?filter[lei]=<lei>,<lei>,...&page[size]=200`, keyless,
  used for the 1,879 parents of US children that are not in the US stage (10 calls, 0.6 s apart).
- **ISO 20275 ELF code list** (GLEIF page, CSV link found at run time) to name legal-form codes.
- **US LEI set:** `<cache>/stage/gleif_lei/entities.jsonl.gz` (390,719 LEIs whose legal or HQ address is in the US,
  golden copy of 2026-12-08). Read only; `gleif_lei.py` is not rerun.

All three GLEIF sources were re-fetched for this build (the research notes' URL was a dated file; the review's
correction, use the publishes/latest API, is what the script does).

## Terms and cadence
CC0 1.0 public domain dedication for all LEI data including Level 2 (https://www.gleif.org/en/about/open-data).
No key, login or account. The golden copy is republished three times a day; a weekly rebuild is enough. Rerun
after `gleif_lei` so the US set and the RR file are close in date.

## Schema (RR CSV columns used)
`Relationship.StartNode.NodeID` (child LEI), `Relationship.EndNode.NodeID` / `NodeIDType` (parent, always LEI in
this file), `Relationship.RelationshipType`, `Relationship.RelationshipStatus`, `Relationship.Period.k.*`
(the RELATIONSHIP_PERIOD start is kept), `Relationship.Qualifiers.k.*` (ACCOUNTING_STANDARD: IFRS, US_GAAP, ...),
`Relationship.Quantifiers.k.*` (ownership percentage where given, rare), `Registration.RegistrationStatus`,
`Registration.ValidationSources`.

Link types in this publish (type | status: rows): IS_DIRECTLY_CONSOLIDATED_BY ACTIVE 127,912;
IS_ULTIMATELY_CONSOLIDATED_BY ACTIVE 134,090; IS_FUND-MANAGED_BY ACTIVE 153,778; IS_SUBFUND_OF ACTIVE 75,319;
IS_INTERNATIONAL_BRANCH_OF ACTIVE 2,020; IS_FEEDER_TO ACTIVE 1,409; a few hundred INACTIVE / NULL. The full
breakdown is in provenance `rr_link_counts`.

## What was kept and why
Only ACTIVE accounting-consolidation links (direct and ultimate parent): 262,002 links, 54,717 distinct parents.
Fund-management, sub-fund, feeder and branch links describe fund administration or branches, not ownership groups,
and are left out. Relationship records whose yearly renewal has lapsed (`rr_registration_status` LAPSED, 40% of
US-child rows) are kept: the link is still reported ACTIVE.

No sector or entity-key filter: GLEIF has no NAICS, and the point is parent detection for whichever company the
layer resolves, so every parent and every US child link is kept; each row carries `match`.

Tables (stage `<cache>/stage/gleif_relationships_global/`):
- `parents` (54,714 rows): parent_lei, n_children_global, n_children_us, n_children_us_nonfund, n_direct,
  n_ultimate, n_direct_us, n_ultimate_us, parent_is_us, name / country / state / zip5 / status / category where
  known (US stage or API), name_key, match, as_of. 44,993 non-US parents with no US child stay unnamed.
- `us_children` (37,202 rows, 20,619 distinct US LEIs): one row per active direct or ultimate link of a US LEI, with
  child name/city/state/zip5/category, parent LEI, name, country, status, parent_n_children_global / _us,
  period_start, accounting_standard, ownership_pct, rr_registration_status, validation_sources, match, as_of.
  7,185 rows point at a parent outside the US; 4,423 US LEIs have an ultimate parent abroad.
- `parent_names` (1,879 rows): non-US parents of US children from the GLEIF API: legal name, ASCII transliteration,
  legal and HQ country and city, jurisdiction, entity status, category, ELF legal-form code and name, registration
  status, children counts.

Web file `data/public/web/gleif_relationships_global.json` (about 110 KB): the 1,500 parent groups with the most US
non-fund LEI subsidiaries (of 8,288 groups with at least one), with worldwide counts, and a table of US LEI children
by ultimate-parent country. No LEIs are shown. The web file says "registered address" for GLEIF's legal address.

## People
GLEIF category SOLE_PROPRIETOR rows and names that read as a person's name (shared screen
`sam_fpds_entities.person_name_basis`) are not staged; us_children rows whose parent is screened out are dropped
too (36 rows in all; counts only in provenance). The name screen flags some group names that are founders' names
(for example a large investment bank named after its two founders, registered as a Delaware Corporation). A
name-screen hit is therefore kept only when GLEIF records a registered ISO 20275 company legal form (Corporation,
LLC, partnership, trust, bank, credit union, ...; not 8888 "other" or 9999); counts in `person_screen_overrides`.
Free-text "other" legal forms do not qualify, so a person-named row with legal form 8888 is still dropped.

## How it joins
- **LEI** is the real key: `parents.parent_lei` and `us_children.child_lei` join to `gleif_lei` entities (`lei`),
  which the layer already resolves to its companies. Use `us_children` to give any resolved US LEI its direct and
  ultimate parent and the parent's size (`parent_n_children_global`), and `parent_names` for foreign parents.
- `entity_keys.json.gz` holds no LEI, so the per-row `match` is name + ZIP5 / name + state of the child (or of a US
  parent): 312 of 20,619 US children (239 name_zip5, 73 name_state) and 343 parents. That low rate reflects the
  key file, not the data: join by LEI through gleif_lei.

## Caveats
- Level 2 only covers LEI holders that report a parent. Many US private companies hold no LEI, and a missing
  parent link does not prove independence. Counts per parent are a floor (subsidiaries that hold an LEI and report).
- Parents are reported by the child and validated to varying degrees (`validation_sources`: ENTITY_SUPPLIED_ONLY,
  PARTIALLY_CORROBORATED, FULLY_CORROBORATED).
- The US set is from the 2026-12-08 golden copy, the RR file from 2026-12-09; LEIs registered in between count as
  non-US.
- Bank Of America, National Association has 503 direct children and no ultimate ones: the ultimate link for those
  points at the holding company, which is how both entities appear in the top rows.

## Not sourced
- The reporting-exceptions file (repex, about 63 MB zip, 6.5 M rows: reasons a parent is not reported, such as
  NATURAL_PERSONS or NON_CONSOLIDATING) is not staged in this round.
- Names of the 44,993 non-US parents that have no US child (not looked up; would take about 225 more API calls).
