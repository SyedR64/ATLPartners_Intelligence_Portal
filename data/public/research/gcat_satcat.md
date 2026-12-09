# gcat_satcat: US satellite owners and makers (GCAT, J. McDowell)

Market map of US satellite owners and manufacturers for Trident and ATL diligence. Licence CC-BY 4.0: cite as
"data from GCAT (J. McDowell, planet4589.org/space/gcat)".

## Sources (re-fetched 2026-12-09, no key, User-Agent `ATL-public-data/1.0`, 1 request/s; robots.txt allows /space/gcat/)

| File | URL | Bytes |
|---|---|---|
| satcat (standard catalog, to satcat ~70000) | https://planet4589.org/space/gcat/tsv/cat/satcat.tsv | 19,300,444 |
| satcat100k (extended, numbers from 100000; launches from July 2026) | https://planet4589.org/space/gcat/tsv/cat/satcat100k.tsv | 466,466 |
| tmpcat (launched, not yet numbered) | https://planet4589.org/space/gcat/tsv/cat/tmpcat.tsv | 8,882 |
| active payloads (derived) | https://planet4589.org/space/gcat/tsv/derived/active.tsv | 2,638,427 |
| organisations | https://planet4589.org/space/gcat/tsv/tables/orgs.tsv | 712,602 |

All stamped "Updated 2026 Dec 8".

## What was kept

- Stage `objects`: 14,409 US-owned payloads: 13,256 launched 2021-12-09 to 2026-12-05 plus 1,153 older payloads in
  GCAT's active list. Owner and manufacturer codes resolved to names (`name` = owner organisation), bus, orbit class,
  mass, status, active flag and mission category. About 0.3 MB gz.
- Stage `operators`: 316 owner organisations with payloads launched in 5 years, active payloads, latest launch, total
  mass, top makers, buses and orbits.
- Person screen: 1 owner row dropped (an individual's amateur satellite). GCAT's 'U. ...' university and '(F)' site
  notations are exempted from the initial test.
- Web: all 316 operators, most payloads launched in 5 years first (SpaceX 11,160; Kuiper 434; NRO 283; Planet 252;
  USSF SSC 242; SDA 111 ...).
- `source_as_of` 2026-12-05 = newest launch date among kept objects.

## Gaps and review notes

- The review sampled only satcat.tsv; that file now stops at July 2026 launches. Newer objects are in satcat100k and
  tmpcat, which the script also reads.
- No planned (unlaunched) satellites in GCAT's public catalogs.
- Starlink and Kuiper dominate counts and build their own satellites; exclude them for buyer lists.

## Scheduled refresh

Weekly: run the script (5 requests, about 23 MB). Diff `operators` on `owner_code` and `objects_5y`.
