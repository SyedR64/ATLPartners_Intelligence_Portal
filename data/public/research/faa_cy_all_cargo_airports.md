# faa_cy_all_cargo_airports: all-cargo landed weight by U.S. airport (FAA)

Market context only. Airports by public FAA location ID; no carrier, company or person rows.

## Sources (re-fetched 2026-12-09, no key, User-Agent `ATL-public-data/1.0`)

| Source | URL | What we read |
|---|---|---|
| Landing page | https://www.faa.gov/airports/planning_capacity/passenger_allcargo_stats/passenger | about 110 KB; links to `ARP-CY2025-all-cargo-airports.xlsx` and `.pdf`; page "updated" 2026-10-06 |
| CY2025 workbook | https://www.faa.gov/airports/planning_capacity/passenger_allcargo_stats/passenger/ARP-CY2025-all-cargo-airports.xlsx | redirects once to a lower-case `arp-` path; 28,698 bytes XLSX; Last-Modified 2026-09-24 |

`HEAD` on the file answers a short `text/html` redirect, so the script follows a `GET`. The newest CY<year> link
is read from the landing page each run.

## Workbook shape

One sheet, 155 airport rows: `Rank, RO, ADO, ST, Locid, Airport Name, City, Svc Lvl, Hub, 2025 Landed Weight
(lbs.), 2024 Landed Weight (lbs.), % Change`. `% Change` is a fraction (0.0319 = 3.19%). Rank 9999 marks airports
with zero landed weight in 2025 (two rows). Svc Lvl: P, CS, R, GA. Hub: L, M, S, N or `-`.

## What was kept and why

- Stage `airports`: all 155 rows, with rank (null for 9999), locid, name, city, state, FAA region and district
  office codes, service level, hub, both years' landed weight, FAA's percent change and the change in lbs.
- Web: top 100 by 2025 landed weight, with share of all listed airports. ANC 26.3 billion lbs (14.2%), SDF, MEM,
  MIA, CVG lead.
- `source_as_of` = 2025-12-31 (calendar-year data).

## Gaps

- Landed weight counts all-cargo aircraft only (no belly cargo on passenger flights) and measures aircraft
  weight, not cargo carried.
- Yearly, posted about nine months after the year ends.
- Licence: U.S. government work; no licence statement.
