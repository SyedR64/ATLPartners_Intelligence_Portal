#!/usr/bin/env python3
"""Copies what Ask's backend needs from data/public/index.json into backend/public_index.json: build date, the gz's byte count and
sha256 (the backend checks the download against them), every dataset's title, publisher, URL, retrieval and as-of dates, and every
table's name, row count, one-line description and columns (for the tool description). Run after build_db.py / score.py.
Standard library only. Author: Syed Rahman."""
import json
import os

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))
ix = json.load(open(os.path.join(ROOT, 'data', 'public', 'index.json'), encoding='utf-8'))
out = {
    'built': ix.get('built'),
    'db': {k: ix['db'][k] for k in ('file', 'bytes', 'sha256') if k in ix.get('db', {})},
    'datasets': [{k: d.get(k) for k in ('key', 'title', 'publisher', 'url', 'retrieved', 'source_as_of')} for d in ix.get('datasets', [])],
    'tables': [{'name': t['name'], 'rows': t.get('rows'), 'about': (t.get('about') or '')[:240], 'columns': t.get('columns', [])[:40]}
               for t in ix.get('tables', [])],
}
path = os.path.join(ROOT, 'backend', 'public_index.json')
with open(path, 'w', encoding='utf-8') as f:
    json.dump(out, f, ensure_ascii=False, indent=1)
print(f'wrote {path}: {len(out["datasets"])} datasets, {len(out["tables"])} tables, db {out["db"].get("bytes")} bytes')
