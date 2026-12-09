# ATL public-data layer: the contract every dataset follows

Everything under `data/public/` is built from official public sources by scripts in `data/public/fetch/`.
Nothing here is invented: a field the source does not give is `null`, never guessed. A modelled or derived
value is named as such in its field name (`*_est`) and explained in the dataset's provenance file.

## Per dataset `<ds>` (short snake_case id, e.g. `faa_registry`)

| What | Where |
|---|---|
| Research note (source, schema, terms, cadence, sample) | `data/public/research/<ds>.md` |
| Fetch + normalise script (python3.9, standard library only, re-runnable) | `data/public/fetch/<ds>.py` |
| Raw downloads (NOT in git; delete after normalising) | `<cache>/raw/<ds>/` |
| Full normalised tables (NOT in git) | `<cache>/stage/<ds>/<table>.jsonl.gz`, one JSON object per line |
| Provenance (in git) | `data/public/provenance/<ds>.json` |
| Compact web file for the portal's tool (in git, <= 2 MB) | `data/public/web/<ds>.json` |

`<cache>` is the local cache folder, outside git, that each fetch script sets for its raw and stage files.
Provenance, research notes and this contract write local paths only as `<cache>/raw/...` or `<cache>/stage/...`.

The disk has about 15 GB free and other jobs share it: stream big files, filter while reading, keep no
more than 3 GB of raw data for your dataset at any moment, and delete raw files once the stage files are written.

### Provenance file (`data/public/provenance/<ds>.json`)
```json
{
  "dataset": "faa_registry",
  "title": "FAA Releasable Aircraft Registry",
  "publisher": "Federal Aviation Administration",
  "sources": [{"url": "https://...", "file": "ReleasableAircraft.zip", "retrieved": "2026-12-08", "bytes": 0, "sha256": "...",
               "source_as_of": "YYYY-MM-DD the publisher states for this release, or null"}],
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

### Dates
`retrieved` and every `source_as_of` / `as_of` value is an ISO date, `YYYY-MM-DD`: no datetimes, no free text, no lists.
If the publisher gives only a month, use the last day of that month and say so (in `source_as_of_note` in provenance,
in `note` in the web file). If sources differ, use the oldest date and list the others in the note.

## Rules
- Never type, print or store API keys or tokens. If a source needs a key, write that in `gaps` and stop on that source.
- Respect each source's terms and robots rules; send a plain client name as User-Agent (no personal details).
- Rate-limit APIs (<= 2 requests/second unless the publisher allows more).
- Files in git (code, comments, research notes, provenance, web files) carry no private individual's name, no email address
  and no absolute local path. Use placeholders such as `FIRST LAST` or `<person>` in examples, and write cache paths as
  `<cache>/raw/<ds>/...` or `<cache>/stage/<ds>/...`. Source fields (`url`, `source_url`) hold public URLs only.
- No legal/court-records content. No personal data beyond what the publisher releases about businesses; for
  individuals who appear as aircraft owners or sole proprietors, keep only the fields needed for business
  matching and never surface them in web files.
- Owner decision, 2026-12-09: registrant records are published as the publisher releases them, including sole
  proprietors and individual registrants (name, registered address, phone), on the open site. A dataset that follows
  this keeps every row and carries an `individual` column (1 = the registrant reads as a person) so lists can be
  narrowed to organisations; its provenance gaps say "includes sole proprietors and individual registrants as
  published". All datasets now follow it: the build (`resolve.py`, `score.py`, `build_db.py publish`) no longer
  drops, blanks or masks a row, name, trade name or street because it reads as a person. Entities, links,
  `acq_targets`, the acquisition web list and every published table that has person flags carry `individual`
  (entities: 1 when every merged record reads as a person); the name allow-list and the audit only count. The large
  registrant tables (FAA aircraft and owners, FMCSA carriers and brokers, SAM entities, SBA loans and borrowers)
  live in `atl_registry.sqlite.gz`, loaded on first use; entities, links, `acq_targets` and the USAspending tables
  stay in the main file. Data files (stage, web, databases) are exempt from the no-names rule above for such rows; code,
  comments and research notes still use placeholders. Email addresses are still never stored (publish strips them
  from every text value). Exceptions that stay: compliance and enforcement tables (`*_diligence`, including EPA
  `facilities_diligence`, and `faa_quarterly_enforcement`) still leave individuals out; `screening_list` (an
  exclusion list) is never published; no team roster, leadership or officer names are added.
