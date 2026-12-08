# ATL public-data layer: the contract every dataset follows

Everything under `data/public/` is built from official public sources by scripts in `data/public/fetch/`.
Nothing here is invented: a field the source does not give is `null`, never guessed. A modelled or derived
value is named as such in its field name (`*_est`) and explained in the dataset's provenance file.

## Per dataset `<ds>` (short snake_case id, e.g. `faa_registry`)

| What | Where |
|---|---|
| Research note (source, schema, terms, cadence, sample) | `data/public/research/<ds>.md` |
| Fetch + normalise script (python3.9, standard library only, re-runnable) | `data/public/fetch/<ds>.py` |
| Raw downloads (NOT in git; delete after normalising) | `~/ATL/public-data-cache/raw/<ds>/` |
| Full normalised tables (NOT in git) | `~/ATL/public-data-cache/stage/<ds>/<table>.jsonl.gz`, one JSON object per line |
| Provenance (in git) | `data/public/provenance/<ds>.json` |
| Compact web file for the portal's tool (in git, <= 2 MB) | `data/public/web/<ds>.json` |

The disk has about 15 GB free and other jobs share it: stream big files, filter while reading, keep no
more than 3 GB of raw data for your dataset at any moment, and delete raw files once the stage files are written.

### Provenance file (`data/public/provenance/<ds>.json`)
```json
{
  "dataset": "faa_registry",
  "title": "FAA Releasable Aircraft Registry",
  "publisher": "Federal Aviation Administration",
  "sources": [{"url": "https://...", "file": "ReleasableAircraft.zip", "retrieved": "2026-12-08", "bytes": 0, "sha256": "...",
               "source_as_of": "date the publisher states for this release, or null"}],
  "licence": "what the publisher's terms say, quoted briefly, with the terms URL",
  "refresh": "publisher's update cadence (e.g. daily, 28-day NASR cycle, monthly, quarterly)",
  "filters": "exactly which rows were kept and why (plain English)",
  "tables": {"<table>": {"rows_source": 0, "rows_kept": 0, "fields": {"<field>": "meaning, units, source column"}}},
  "keys": ["identifiers present for entity matching: uei, cage, dot_number, faa_cert, n_number, name, address..."],
  "gaps": ["what could not be sourced or needs an API key, and why"],
  "script": "data/public/fetch/<ds>.py"
}
```

### Normalised entity fields (use these names whenever the source has them, so entity resolution can join)
`name` (as published), `dba`, `street`, `city`, `state` (2-letter for US), `zip5`, `country`, `lat`, `lon`,
`uei`, `cage`, `duns` (only if published), `dot_number`, `mc_number`, `faa_cert` (repair station / air agency
certificate number), `n_number`, `naics`, `ein` is NEVER stored even if present.

### Web file (`data/public/web/<ds>.json`)
`{"dataset","title","source_url","retrieved","source_as_of","note","cols":[...],"rows":[[...],...]}` with only the rows and
columns a tool shows (the top N by a stated rule is fine; say the rule in `note`).

## Rules
- Never type, print or store API keys or tokens. If a source needs a key, write that in `gaps` and stop on that source.
- Respect each source's terms and robots rules; send a plain client name as User-Agent (no personal details).
- Rate-limit APIs (<= 2 requests/second unless the publisher allows more).
- No legal/court-records content. No personal data beyond what the publisher releases about businesses; for
  individuals who appear as aircraft owners or sole proprietors, keep only the fields needed for business
  matching and never surface them in web files.
