# Acquisition engine data contract (public-data layer -> Acquisition engine page and Ask)

Producer: `data/public/fetch/score.py` (branch public-data). Consumers: the Acquisition engine page (os-parity) and Ask.
Everything is built from public records; the score itself is modelled, so it is always shown with an **est.** chip.

## Files
| File | What |
|---|---|
| `data/public/web/acquisition_targets.json` | the page's data (top targets per segment, <= ~3 MB) |
| `data/public/index.json` | every source: title, publisher, url, retrieved, source_as_of; table row counts; match stats |
| `data/public/atl_public.sqlite.gz` | the full database (every source table, `entities`, `links`, `acq_targets`) for Ask |

## `acquisition_targets.json`
```json
{
  "built": "2026-12-08",
  "title": "Acquisition targets from public records",
  "score_note": "How the score is built, in one plain sentence (modelled: shown as est.)",
  "segments": [
    {"key": "mro",       "label": "Aerospace MRO and components", "portco": "aa"},
    {"key": "logistics", "label": "Freight brokerage and carriers", "portco": "ar"},
    {"key": "defense",   "label": "Defense engineering and services", "portco": "tr"},
    {"key": "fueling",   "label": "Airport fueling and ground support", "portco": "sk"},
    {"key": "leasing",   "label": "Aircraft leasing and fleet owners", "portco": "sl"}
  ],
  "signals": [
    {"key": "faa_ratings", "label": "FAA repair ratings", "source": "faa_repair_stations", "est": false},
    {"key": "fleet",       "label": "Aircraft owned (count, average age)", "source": "faa_registry", "est": false},
    {"key": "power_units", "label": "Trucks (power units)", "source": "fmcsa_census", "est": false},
    {"key": "awards",      "label": "Federal awards, last 3 fiscal years", "source": "usaspending_awards", "est": false},
    {"key": "sba",         "label": "SBA loans (size, recency)", "source": "sba_loans", "est": false},
    {"key": "entity_age",  "label": "Years since formation; status", "source": "state_registries", "est": false},
    {"key": "airport",     "label": "Nearest airport traffic", "source": "faa_airports_fuel, bts_t100", "est": false}
  ],
  "sources": [{"key": "faa_registry", "title": "...", "publisher": "FAA", "url": "...", "retrieved": "2026-12-08", "as_of": "2026-12-07"}],
  "rows": [ { /* one target, keys below */ } ]
}
```

### Row keys
| Key | Type | Meaning |
|---|---|---|
| `id` | string | stable entity id (`e_` + hash); not for display |
| `name`, `city`, `state`, `zip5` | string | as published by the strongest source |
| `segment` | string | one of `segments[].key` |
| `score` | number 0-100 | **modelled (est.)** fit score |
| `score_parts` | object | `{signal_key: points}`; sums to `score` |
| `sources` | string[] | dataset keys that contributed any fact |
| `facts` | object | real values per signal, e.g. `{"faa_ratings": ["Accessory","Instrument"], "fleet": {"n": 12, "avg_age_yrs": 21.4}, "power_units": 140, "awards": {"usd": 12500000, "n": 9, "by_agency": {"Air Force": 8000000}}, "sba": {"n": 2, "usd": 1250000, "last": "2024-06-11"}, "entity_age": {"formed": "1998-04-02", "status": "Active", "state": "NY"}, "airport": {"code": "MIA", "miles": 4.2, "ops": 380000}}`; a signal with no data is absent (never 0) |
| `ids` | object | identifiers found: `uei`, `cage`, `dot_number`, `mc_number`, `faa_cert`, `n_numbers` (count), `sba_loans` (count), `state_ids` ([{state, id}]), `lei` |
| `links` | array | `[{"source": "sba_loans", "method": "name+zip5", "confidence": 0.95}]`, one per linked source record group |
| `min_conf` | number | lowest link confidence feeding this row |

Display rules: show the score with an est. chip; show each fact with its source and that source's as-of date (from `sources`);
show link confidence where below 0.95; no raw ids in copy (show "FAA certificate on file", not the number).

## Agreed with the page (os-parity), 2026-12-08
- `sources[].key` values are exactly the dataset keys used in `signals[].source`; a signal with two sources lists them
  separated by ", " (e.g. `"faa_airports_fuel, bts_t100"`).
- `acquisition_targets.json` stays at or under ~3 MB (row objects, not columnar).
- Also written: `data/public/web/sources.json`, one object per dataset:
  `{"dataset","title","publisher","source_url","retrieved","source_as_of","refresh","licence_short","rows_kept",
    "provenance":"data/public/provenance/<ds>.json","gaps":[...]}` for the page's Sources drawer.
