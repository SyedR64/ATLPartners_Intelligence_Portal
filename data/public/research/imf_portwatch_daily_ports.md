# imf_portwatch_daily_ports: daily U.S. port calls and estimated trade (IMF PortWatch)

Market context only. Port aggregates; no vessel, company or person rows.

## Sources (re-fetched 2026-12-09, no key, User-Agent `ATL-public-data/1.0`)

| Source | URL | What we read |
|---|---|---|
| Daily ports layer | https://services9.arcgis.com/weJ1QsnbMYJlCHdG/arcgis/rest/services/Daily_Ports_Data/FeatureServer/0 | 341,610 U.S. rows in all; newest date 2026-12-04; layer data last edited 2026-12-08 |
| Ports database layer | https://services9.arcgis.com/weJ1QsnbMYJlCHdG/arcgis/rest/services/PortWatch_ports_database/FeatureServer/0 | 118 U.S. ports with LOCODE, lat, lon |
| ArcGIS item | https://www.arcgis.com/home/item.html?id=83b1bbc7b3354c5fb1f40673bb8f852e | licence: IMF terms of use, https://www.imf.org/external/terms.htm |
| Portal | https://portwatch.imf.org/ | |

Queries use `where=ISO3='USA' AND date >= DATE 'YYYY-MM-DD'`, `outFields`, `returnGeometry=false`,
`orderByFields=ObjectId`, `resultOffset` / `resultRecordCount=1000` (the layer's maximum). `f=csv` is not
supported. The 90-day window is 10,620 rows (118 ports x 90 days), 11 pages, about 5.3 MB of JSON.

## Layer shape

`date` (DateOnly, UTC), `year, month, day, portid, portname, country, ISO3`, `portcalls_{container, dry_bulk,
general_cargo, roro, tanker, cargo}` and `portcalls`, then `import_*` / `export_*` by the same types in metric
tons. Calls come from AIS ship positions; volumes are model estimates from vessel draught. Every port has a row
every day, zeros included.

## What was kept and why

- Stage `daily`: all fields for the last 90 days with the port's LOCODE joined on `portid`.
- Web: 114 ports with at least one call in the last 60 days; sums for the last 30 days (2026-11-05 to
  2026-12-04) and the prior 30, with changes, calls by main type and estimated import/export tonnes. `portid` stays
  in stage only; the web file carries the UN/LOCODE and coordinates.
- `source_as_of` = newest date in the layer (2026-12-04).

## Gaps

- Trade volumes are estimates, not customs or port-authority figures.
- 15 web rows have no LOCODE (combined harbours such as New York-New Jersey).
- New days arrive in weekly batches; recent days are revised.
