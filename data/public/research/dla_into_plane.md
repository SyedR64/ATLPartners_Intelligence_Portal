# dla_into_plane: DLA Energy into-plane fuel contracts at US airports

Publisher: Defense Logistics Agency (DLA) Energy. Script: `data/public/fetch/dla_into_plane.py`.
Retrieved 2026-12-09. Newest US contract start up to that date: **2026-08-27** (the file has no publication date).

## Source

Into-Plane Contract Information System, `https://cis.energy.dla.mil/ipcis/Ipcis`. Its "Download spreadsheet"
link with a blank search returns the whole contracts table as one CSV (360,616 bytes, 1,542 lines):
`https://cis.energy.dla.mil/ipcis/Download?searchValue=&field=Location&recordType=Contracts`. No key, login or
form; one cookieless GET works. No robots.txt; the page links only the DoD privacy and security notice. Typed
searches hit the site firewall, so the script downloads once and filters locally.

The CSV's first line reads "Source Selection Information - See FAR 2.101 and 3.104". Unit prices and dollar
values are therefore not staged, and wider republication should be confirmed first.

## What was kept

`contracts` (1,292 lines at 323 US airports; 250 foreign lines dropped): icao, faa_lid, airport, city, state,
lat, lon (city/LocID/coordinates from the FAA 5010 stage table by ICAO; 17 lines unmatched), `name` (fuel
vendor), `operator` (into-plane refueling operator) with its business address split into street / city / state
/ ZIP5 where the layout allows, contract_number, start_date, end_date, line_item, purchase_program, product,
additives, mode, quantity and `gallons`. `gallons` is set only on turbine-fuel lines (463); fee, tax and additive
lines repeat the fuel quantity and have gallons null. Quantities are estimates for the whole contract period.
Fuel-line end years: 2026 3, 2027 200, 2028 104, 2029 156. Phone, award price and total dollar value are never
staged.

## People

Shared name screen plus the two-word supplement on vendor (row dropped) and operator (blanked with its address).
0 dropped and 0 blanked among US lines. The one person-named operator seen in the file is at a foreign airport
(dropped as non-US). "HAMPTON ROADS EXECUTIVE A" (a name cut at 25 characters) is not treated as a middle initial.

## Web file

One row per US airport with a contract line ending on or after the retrieval date (323): icao, airport, state,
operator, vendor, gallons (sum of turbine-fuel lines), end_date (soonest), sorted soonest end first.

## Scheduled refresh

Monthly, one GET. The endpoint is a DoD page: keep it to one request per run.
