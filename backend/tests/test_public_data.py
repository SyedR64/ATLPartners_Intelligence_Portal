"""Tests for backend/public_data.py and its wiring in workspace.py: read-only SQL over the public records.

Run from backend/:  python -m pytest -q tests/test_public_data.py
"""
import gzip
import os
import sqlite3
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import public_data   # noqa: E402
import workspace   # noqa: E402

INDEX = {
    'built': '2026-12-08',
    'db': {'bytes': 1, 'sha256': 'x'},
    'datasets': [{'key': 'faa_repair_stations', 'title': 'FAA Part 145 repair stations', 'publisher': 'FAA',
                  'url': 'https://www.faa.gov/', 'retrieved': '2026-12-08', 'source_as_of': '2026-12-07'},
                 {'key': 'sba_loans', 'title': 'SBA 7(a) and 504 loans', 'publisher': 'SBA', 'url': 'https://data.sba.gov/',
                  'retrieved': '2026-12-08', 'source_as_of': '2026-09-30'}],
    'tables': [{'name': 'faa_repair_stations__stations', 'rows': 3, 'columns': ['name', 'city', 'state'], 'about': 'stations'}],
}


@pytest.fixture()
def db(tmp_path, monkeypatch):
    path = tmp_path / 'p.sqlite'
    c = sqlite3.connect(path)
    c.execute('CREATE TABLE faa_repair_stations__stations (name TEXT, city TEXT, state TEXT)')
    c.executemany('INSERT INTO faa_repair_stations__stations VALUES (?,?,?)',
                  [('Accessory Services Inc', 'Anchorage', 'AK'), ('Jet Parts LLC', 'Miami', 'FL'), ('Prop Shop', 'Miami', 'FL')])
    c.execute('CREATE TABLE entities (entity_id TEXT, name TEXT)')
    c.execute("INSERT INTO entities VALUES ('e_1', 'Jet Parts LLC')")
    c.commit()
    c.close()
    public_data.reset()
    monkeypatch.setenv('PUBLIC_DATA_PATH', str(path))
    monkeypatch.delenv('PUBLIC_DATA_URL', raising=False)
    public_data._state['index'] = dict(INDEX)
    yield path
    public_data.reset()


def test_select_and_aggregate(db):
    text, err = public_data.run_tool({'sql': 'SELECT state, COUNT(*) n FROM faa_repair_stations__stations GROUP BY state ORDER BY n DESC'})
    assert not err
    assert '"columns":["state","n"]' in text and '["FL",2]' in text


@pytest.mark.parametrize('sql', [
    "DELETE FROM entities",
    "UPDATE entities SET name='x'",
    "DROP TABLE entities",
    "SELECT 1; DELETE FROM entities",
    "ATTACH DATABASE '/tmp/x.db' AS x",
    "PRAGMA writable_schema=1",
    "",
])
def test_writes_and_tricks_refused(db, sql):
    text, err = public_data.run_tool({'sql': sql})
    assert err and text.startswith('Query error')
    assert sqlite3.connect(db).execute('SELECT COUNT(*) FROM entities').fetchone()[0] == 1


def test_with_select_allowed_and_rows_capped(db):
    text, err = public_data.run_tool({'sql': 'WITH RECURSIVE k(i) AS (SELECT 1 UNION ALL SELECT i+1 FROM k WHERE i<200) SELECT i FROM k'})
    assert not err and '"truncated":true' in text


def test_runaway_query_stopped(db, monkeypatch):
    monkeypatch.setattr(public_data, 'QUERY_SECONDS', 0.05)
    text, err = public_data.run_tool({'sql': 'WITH RECURSIVE k(i) AS (SELECT 1 UNION ALL SELECT i+1 FROM k) SELECT COUNT(*) FROM k'})
    assert err and 'too long' in text


def test_gz_path(tmp_path, monkeypatch, db):
    gz = tmp_path / 'p.sqlite.gz'
    with open(db, 'rb') as src, gzip.open(gz, 'wb') as dst:
        dst.write(src.read())
    public_data.reset()
    public_data._state['index'] = dict(INDEX)
    monkeypatch.setenv('PUBLIC_DATA_PATH', str(gz))
    text, err = public_data.run_tool({'sql': 'SELECT COUNT(*) FROM entities'})
    assert not err and '[[1]]' in text


def test_off_switch(db, monkeypatch):
    monkeypatch.setenv('PUBLIC_DATA_URL', 'off')
    assert not public_data.enabled()
    assert workspace.public_tools() == []


def test_unavailable_says_so(monkeypatch):
    public_data.reset()
    public_data._state['index'] = dict(INDEX)
    monkeypatch.delenv('PUBLIC_DATA_PATH', raising=False)
    monkeypatch.setenv('PUBLIC_DATA_URL', 'http://127.0.0.1:9/none.gz')
    monkeypatch.setenv('PUBLIC_DATA_TIMEOUT', '2')
    text, err = public_data.run_tool({'sql': 'SELECT 1'})
    assert err and 'unavailable' in text
    public_data.reset()


def test_workspace_tool_and_sources(db):
    class S:
        def __init__(self):
            self.items = []

        def add(self, key, title, url='', publisher='', date='', kind=''):
            self.items.append((key, title, date, kind))
            return len(self.items)

    assert any(t['name'] == 'query_public_data' for t in workspace.tool_defs(None))
    s = S()
    text, err, cards = workspace.run_tool('query_public_data', {'sql': 'SELECT name FROM faa_repair_stations__stations LIMIT 2'}, None, s)
    assert not err and cards == []
    assert s.items == [('public:faa_repair_stations', 'FAA Part 145 repair stations', '2026-12-07', 'data')]
    assert text.startswith('Sources [1]') and 'est.' in text
    assert workspace.status_text('query_public_data', {}) == 'Reading the public records'


def test_tool_definition_lists_tables(db):
    d = public_data.tool_definition()
    assert d['input_schema']['required'] == ['sql']
    assert 'faa_repair_stations__stations' in d['description']


def _trade_db(tmp_path):
    path = tmp_path / 't.sqlite'
    c = sqlite3.connect(path)
    c.execute('CREATE TABLE census_port_hs6_exports_monthly__port_mode (port TEXT, air_value_usd REAL)')
    c.executemany('INSERT INTO census_port_hs6_exports_monthly__port_mode VALUES (?,?)', [('Miami', 5.0), ('Anchorage', 7.0)])
    c.commit()
    c.close()
    return path


def test_trade_file_attaches_only_when_a_trade_table_is_named(db, tmp_path, monkeypatch):
    ix = dict(INDEX)
    ix['trade_db'] = {'bytes': 1, 'sha256': 'y'}
    ix['tables'] = INDEX['tables'] + [{'name': 'census_port_hs6_exports_monthly__port_mode', 'rows': 2, 'db': 'trade',
                                       'columns': ['port', 'air_value_usd'], 'about': 'ports'}]
    public_data._state['index'] = ix
    monkeypatch.setenv('PUBLIC_TRADE_PATH', str(_trade_db(tmp_path)))
    text, err = public_data.run_tool({'sql': 'SELECT COUNT(*) FROM entities'})
    assert not err and not public_data.status()['trade_loaded']          # main-only query: no trade load
    text, err = public_data.run_tool({'sql': 'SELECT port FROM census_port_hs6_exports_monthly__port_mode '
                                             'ORDER BY air_value_usd DESC LIMIT 1'})
    assert not err and 'Anchorage' in text and public_data.status()['trade_loaded']
    text, err = public_data.run_tool({'sql': 'SELECT COUNT(*) FROM faa_repair_stations__stations'})   # main still answers
    assert not err and '[[3]]' in text
    text, err = public_data.run_tool({'sql': "ATTACH DATABASE 'x.sqlite' AS y"})
    assert err                                                              # still read-only after the attach
    assert 'trade file, loaded on first use' in public_data.schema_text()


def test_trade_file_unavailable_says_so(db, monkeypatch):
    ix = dict(INDEX)
    ix['trade_db'] = {'bytes': 1, 'sha256': 'y'}
    ix['tables'] = INDEX['tables'] + [{'name': 'census_port_hs6_exports_monthly__port_mode', 'rows': 2, 'db': 'trade', 'columns': []}]
    public_data._state['index'] = ix
    monkeypatch.delenv('PUBLIC_TRADE_PATH', raising=False)
    monkeypatch.setenv('PUBLIC_TRADE_URL', 'http://127.0.0.1:9/none.gz')
    monkeypatch.setenv('PUBLIC_DATA_TIMEOUT', '2')
    text, err = public_data.run_tool({'sql': 'SELECT * FROM census_port_hs6_exports_monthly__port_mode'})
    assert err and 'trade records are unavailable' in text
    text, err = public_data.run_tool({'sql': 'SELECT COUNT(*) FROM entities'})
    assert not err


def test_leads_file_attaches_beside_trade(db, tmp_path, monkeypatch):
    lp = tmp_path / 'l.sqlite'
    c = sqlite3.connect(lp)
    c.execute('CREATE TABLE leads__accounts (company TEXT, name TEXT)')
    c.execute("INSERT INTO leads__accounts VALUES ('sk', 'Example Fuel Services LLC')")
    c.commit()
    c.close()
    ix = dict(INDEX)
    ix['trade_db'] = {'bytes': 1, 'sha256': 'y'}
    ix['leads_db'] = {'bytes': 1, 'sha256': 'z'}
    ix['tables'] = INDEX['tables'] + [
        {'name': 'census_port_hs6_exports_monthly__port_mode', 'rows': 2, 'db': 'trade', 'columns': ['port']},
        {'name': 'leads__accounts', 'rows': 1, 'db': 'leads', 'columns': ['company', 'name']}]
    public_data._state['index'] = ix
    monkeypatch.setenv('PUBLIC_TRADE_PATH', str(_trade_db(tmp_path)))
    monkeypatch.setenv('PUBLIC_LEADS_PATH', str(lp))
    text, err = public_data.run_tool({'sql': "SELECT name FROM leads__accounts WHERE company = 'sk'"})
    assert not err and 'Example Fuel' in text
    st = public_data.status()
    assert st['leads_loaded'] and not st['trade_loaded']
    text, err = public_data.run_tool({'sql': 'SELECT COUNT(*) FROM census_port_hs6_exports_monthly__port_mode'})
    assert not err and public_data.status()['trade_loaded']
    assert 'leads file, loaded on first use' in public_data.schema_text()
