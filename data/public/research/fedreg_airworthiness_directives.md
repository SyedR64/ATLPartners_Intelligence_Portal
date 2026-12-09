# fedreg_airworthiness_directives: FAA Airworthiness Directives (Federal Register)

Trigger feed: every final-rule AD names the type-certificate holder of the airframe, engine, propeller or appliance
it covers. No person rows.

## Source (re-fetched 2026-12-09, no key, User-Agent `ATL-public-data/1.0`)

Federal Register API v1, `https://www.federalregister.gov/api/v1/documents.json` with
`conditions[agencies][]=federal-aviation-administration`, `conditions[type][]=RULE`,
`conditions[term]=airworthiness directives` and a publication date from 24 months back; 1,000 per page, paged on
`next_page_url` with a pause between pages.

## What was kept

- Stage `ads`: 655 rows (of 658 returned; 3 were not titled "Airworthiness Directives;"), 2024-12-09 to
  2026-12-09, 124 KB gz. Columns: document_number, publication_date, effective_date, title, `name` (TC holder),
  product, product_class, tc_history (former holders in the title's parentheses), correction, action, ad_number,
  amendment, docket, project_identifier, abstract, html_url.
- `name` is parsed from the title "Airworthiness Directives; <Company> <Product>": the last legal-form word (Inc.,
  GmbH, S.A.S., Limited ...) ends the company; otherwise the first product word (Airplanes, Helicopters, Engines
  ...) does, except that a one-word prefix keeps the whole phrase ("Airbus Helicopters", "Lycoming Engines").
  649 of 655 have a name; "Various ..." titles keep it null.
- Web: all 655 rows newest first (publication_date, effective_date, name, product, ad_number, docket, correction,
  html_url), 149 KB. `source_as_of` = newest publication date (2026-12-09).

## Gaps

- Titles name the TC holder only, never operators or repair stations that must comply.
- Applicability and compliance times sit in the document body, not in API fields.
- Proposed ADs (NPRMs) and emergency ADs sent to owners before publication are not included.
- Name variants (e.g. Leonardo S.p.A. vs Leonardo S.p.a.) are not merged.

## Scheduled refresh

Daily or weekly: re-run the script; it re-reads the rolling 24-month window (one or two API pages) and rewrites the
stage, web and provenance files. The Federal Register publishes each business day.
