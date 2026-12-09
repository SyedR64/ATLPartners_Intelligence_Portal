# ca_cbsa_border_wait_times: Canada-bound wait times at Canada-U.S. land crossings (CBSA)

Market context only. No company, vehicle or person rows. One dated snapshot per run.

## Source (re-fetched 2026-12-09, no key, User-Agent `ATL-public-data/1.0`)

| Source | URL | What we read |
|---|---|---|
| CBSA wait-time CSV | https://www.cbsa-asfc.gc.ca/bwt-taf/bwt-eng.csv | HTTP 200, about 3.4 KB, `text/csv`, Last-Modified and ETag set, 30 crossings |
| Public page | https://www.cbsa-asfc.gc.ca/bwt-taf/menu-eng.html | the page the CSV feeds |
| Site terms | https://www.cbsa-asfc.gc.ca/help-aide/in-ai-eng.html | reproduction terms (below) |

## Browser access check (for a possible client-side call)

- CORS: no `Access-Control-Allow-Origin` header, with or without an `Origin` header (three GETs, 2026-12-09). A
  page on another origin cannot read the file directly; a server-side fetch can.
- Size: 3,384 to 3,395 bytes.
- Latency: 0.15 to 0.18 s per GET.
- Cadence: within the hour. Each crossing has its own "Last updated" stamp (mostly on the hour or a few minutes
  after); the file's Last-Modified changes several times an hour.

## File shape

UTF-8 with a byte-order mark; fields separated by `;;` and each line ends with `;;`. Columns: `Customs Office`,
`Location` ("Windsor, ON/Detroit, MI"), `Last updated` ("2026-12-09 12:58 AST"), `Commercial Flow - Canada bound`,
`Commercial Flow - U.S. bound`, `Travellers Flow - Canada bound`, `Travellers Flow - U.S. bound`. Values:
"No Delay", "<n> minutes" / "1 minute", "Not Applicable", "--". The U.S.-bound columns were "--" on every row:
CBSA posts Canada-bound waits only. Zones seen: AST, EST, CST, CDT, MDT, PDT. Western crossings print
daylight-time abbreviations in December; applied as printed they line up with the eastern stamps (PDT 10:40 =
17:40 UTC), so the script applies every abbreviation literally.

## What was kept and why

- Stage `snapshot`: all 30 crossings, the published text of all four flow columns plus parsed status and minutes,
  Canadian and U.S. place and province/state split from Location, and the stamp in local and UTC.
- Web: all 30 crossings, longest Canada-bound commercial delay first.
- `source_as_of` is the newest "Last updated" stamp in UTC (2026-12-09T18:08Z on this run).

## Gaps

- Commercial reuse: the CBSA site terms allow reproduction for personal or public non-commercial use with
  attribution; reproduction for commercial redistribution needs CBSA's prior written permission. Check before
  showing this outside internal tools.
- No crossing code in the file; matching to CBP ports is by place name.
- No history: one snapshot per run.
- The CBSA page carries other wording that is not used here; only the CSV columns above are read.
