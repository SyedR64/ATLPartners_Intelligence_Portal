# sam_opps_notice_types: SAM.gov Contract Opportunities by notice type (aviation, parts, fuel, freight)

Publisher: GSA, SAM.gov Data Services. Script: `data/public/fetch/sam_opps_notice_types.py`.
Retrieved 2026-12-09. Newest posted date in the file: **2026-12-08**.

## Source

The same keyless nightly full extract that `sam_opportunities.py` reads:
`https://s3.amazonaws.com/falextracts/Contract%20Opportunities/datagov/ContractOpportunitiesFullCSV.csv`
(about 228 MB, 47 columns, 73,040 active notices on 2026-12-09). It is streamed with that script's resumable
reader and filtered while reading; its awardee parser and person screen are imported, not copied or changed.

## What was kept

`notices` (15,639 rows): Type is Sources Sought, Special Notice, Presolicitation, Solicitation, Combined
Synopsis/Solicitation or Award Notice; posted on or after 2025-06-09 (18 months); NAICS 3364xx, 3329xx, 3345xx,
336992, 332710, 332811-332813, 488190, 488119, 424720, 324110, 336212, 333924, 541330, 541715 or PSC 15xx, 16xx,
28xx, V1xx, R4xx, J015, J016, J028, 1680, 4930, 3805, 2320, 9130, 9140, 6685, 4210.
By type: 5,753 combined, 4,742 solicitations, 1,733 sources sought, 1,393 presolicitations, 921 special notices,
1,097 award notices (1,096 with a named company awardee: `name`, `city`, `state`, `zip5`, `award_amount_usd`,
`award_date`). `segment_hint`: aero_parts 9,020, other 4,020, electronics 1,819, freight 381, fuel 380,
processing 19. Contact columns, office address, place-of-performance street and Description are never read.

## Caveats

- PSC R4xx is professional support services (program management, engineering support, appraisals, medical
  coding), not freight. R4xx-only rows (768) are staged with segment_hint `other` and kept out of the web file.
- NAICS 3345xx carries many VA medical-equipment buys; with a 65xx PSC they get `other`, not `electronics`.
- 541330 (engineering services) is broad and lands mostly in `other`.
- The full extract holds active notices only; notices already archived in the last 18 months are in the yearly
  archive files (about 1.1 GB each) and are not read here.
- No awardee UEI in the extract; awardee joins are by parsed name + ZIP5 / state.

## People

Award notices whose awardee reads as a person's name (shared screen, plus the unmatched plain-name rule of
`sam_opportunities.py`) are not staged: 5 dropped on 2026-12-09.

## Web file

Open non-award notices (deadline on or after the retrieval date, or no deadline and posted in the last 60 days),
newest posted first, 600 of 3,922. Columns: notice_type, posted_date, response_deadline_date, title, department,
office, naics, psc, segment_hint, place_state.

## Scheduled refresh

Run nightly or weekly after 05:00 UTC (the file is rewritten about 04:30 UTC): one streamed GET, about two
minutes; `--from-stage` rebuilds the web and provenance files without downloading.
