# cbp_border_wait_times: U.S.-bound wait times at land crossings (CBP)

Market context only. No company, vehicle or person rows. One dated snapshot per run.

## Source (re-fetched 2026-12-09, no key, User-Agent `ATL-public-data/1.0`)

| Source | URL | What we read |
|---|---|---|
| CBP border wait times JSON | https://bwt.cbp.gov/api/bwtnew | HTTP 200, 134,095 bytes (about 11.3 KB with gzip), `cache-control: no-cache`, 85 crossings (55 Mexican border, 30 Canadian border) |
| Public page | https://bwt.cbp.gov/ | the page this JSON feeds; no published API contract |

The research note gave 11,527 bytes for the feed; the review's ~134 KB is right (the smaller figure is close to
the gzip size). `HEAD` on the URL answers `text/html`, so the script uses one `GET` only.

## Browser access check (for a possible client-side call)

- CORS: `Access-Control-Allow-Origin: *` is returned when the request carries an `Origin` header (three GETs with
  a browser-style Origin, 2026-12-09). Without an Origin header the header is not sent; the script sends none.
- Size: 134,095 bytes plain, about 11.3 KB gzip-encoded.
- Latency: 0.14 to 0.52 s per GET (curl, three tries); 0.2 to 0.35 s from Python `urllib`; one earlier curl at 1.4 s.
- Cadence: lane values are restamped about hourly; each lane has its own `update_time`. The feed's own
  generation time moves on every request.

## Feed shape

Top level is a list of ports. Per port: `port_number` (CBP port code), `border`, `port_name`, `crossing_name`,
`hours`, `port_status`, `date`/`time` (feed time, port-local), and lane groups `commercial_vehicle_lanes`
(`maximum_lanes`, `standard_lanes`, `FAST_lanes`), `passenger_vehicle_lanes` (`standard_lanes`, `NEXUS_SENTRI_lanes`,
`ready_lanes`) and `pedestrian_lanes`. Each lane has `operational_status` ("no delay", "delay", "Lanes Closed",
"Update Pending", "N/A"), `delay_minutes`, `lanes_open` and `update_time` (e.g. "At 1:00 pm EST", "At Noon").
Times are port-local with the zone printed (EST, CST, MST, PST in December); they are applied as printed.

## What was kept and why

- Stage `snapshot`: every crossing, flattened commercial standard / FAST and passenger standard / NEXUS-SENTRI /
  Ready lanes, the parsed update time in local and UTC, and `has_commercial_lanes`. Pedestrian lanes are left out.
  CBP's free-text construction notice is not staged.
- Web: crossings with commercial lanes (53), longest commercial delay first, with passenger standard delay for
  context.
- `source_as_of` is the newest commercial lane update converted to UTC (2026-12-09T18:07Z on this run), not the
  retrieval time.

## Gaps

- No history: each run is one snapshot. Keep runs to build a series.
- Commercial lanes show `N/A` or "Update Pending" at many smaller crossings; those rows carry no minutes.
- Update times print only a clock time; the date comes from the feed and is rolled back a day when the clock
  time would be later than the feed time.
- Licence: U.S. government work, no licence statement on the page.
