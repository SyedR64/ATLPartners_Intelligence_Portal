"""One Ask tool over the portal's public-data layer: query_public_data, read-only SQL over real public records.

The data: data/public/atl_public.sqlite.gz, built by data/public/fetch/*.py from FAA, BTS, FMCSA, USAspending, SBA and
state business registries, with an entity-resolution layer (entities, links with a confidence on every link). It is
served by the SITE, not bundled with this backend (it would add tens of MB to every deployment). On first use the
backend downloads the gz, checks its byte count and sha256 against public_index.json (bundled here, written by
data/public/fetch/finalize.py), unzips it into the temp folder and opens it read-only for the life of the process.
Every step runs against one deadline; on failure the tool says the data is unavailable and the next try waits
RETRY_AFTER seconds. /health never downloads.

Trade data (Census port statistics, freight indicators, the EIA and EXIM row files, UK and Canadian trader lists) is a
second, smaller file, data/public/atl_trade.sqlite.gz, kept out of the main database so the first load stays small. It
is downloaded and checked the same way, then ATTACHed read-only as schema "trade", only when a query names one of its
tables (public_index.json lists them with "db": "trade"); unqualified table names resolve across the files.
Lead and trigger data for the portfolio companies' sales views (and the flagged diligence tables) is a third file,
data/public/atl_leads.sqlite.gz, attached as schema "leads" the same way (tables marked "db": "leads"); FMCSA authority
events are a fourth, data/public/atl_carriers.sqlite.gz (schema "carriers"). Federal subaward reports are a fifth,
data/public/atl_subawards.sqlite.gz (schema "subawards"). The large registrant tables (FAA aircraft and owners, FMCSA
carriers and brokers, SAM entities, SBA loans and borrowers; persons included, flagged
individual = 1) are a sixth, data/public/atl_registry.sqlite.gz (schema "registry").

Safety: the database is opened read-only (mode=ro, query_only), an authorizer allows only reads, a progress handler
stops any statement that runs past QUERY_SECONDS, and results are capped at MAX_ROWS rows and MAX_CHARS characters.

Environment:
  PUBLIC_DATA_URL      the gz URL (default the site's copy); "off" switches the tool off.
  PUBLIC_DATA_PATH     a local .sqlite or .sqlite.gz to use instead of downloading (tests and local runs).
  PUBLIC_DATA_TIMEOUT  seconds for the whole first load (default 45).
  PUBLIC_TRADE_URL     the trade gz URL (default the site's copy).
  PUBLIC_TRADE_PATH    a local trade .sqlite or .sqlite.gz to use instead of downloading.
  PUBLIC_LEADS_URL / PUBLIC_LEADS_PATH   the same for the leads file (and PUBLIC_CARRIERS_, PUBLIC_SUBAWARDS_,
                                         PUBLIC_REGISTRY_ for the other extra files).

Standard library only. Author: Syed Rahman.
"""
import gzip
import hashlib
import json
import os
import re
import shutil
import sqlite3
import tempfile
import threading
import time
import urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
INDEX_PATH = os.path.join(HERE, 'public_index.json')
SITE = 'https://atlpartners-agent.vercel.app/'
DEFAULT_URL = SITE + 'data/public/atl_public.sqlite.gz'
TRADE_URL = SITE + 'data/public/atl_trade.sqlite.gz'
# extra files: schema name -> (public_index.json key, file stem, env prefix, default URL, what to say when it is down)
EXTRA = {'trade': ('trade_db', 'atl_trade', 'PUBLIC_TRADE', TRADE_URL, 'trade records'),
         'leads': ('leads_db', 'atl_leads', 'PUBLIC_LEADS', SITE + 'data/public/atl_leads.sqlite.gz', 'lead and trigger records'),
         'carriers': ('carriers_db', 'atl_carriers', 'PUBLIC_CARRIERS', SITE + 'data/public/atl_carriers.sqlite.gz',
                      'carrier authority records'),
         'subawards': ('subawards_db', 'atl_subawards', 'PUBLIC_SUBAWARDS', SITE + 'data/public/atl_subawards.sqlite.gz',
                       'federal subaward records'),
         'registry': ('registry_db', 'atl_registry', 'PUBLIC_REGISTRY', SITE + 'data/public/atl_registry.sqlite.gz',
                      'registrant records (FAA aircraft and owners, FMCSA carriers and brokers, SAM entities, SBA '
                      'loans)')}
MAX_GZ_BYTES = 150_000_000
RETRY_AFTER = 60.0
QUERY_SECONDS = 8.0
MAX_ROWS = 50
MAX_CHARS = 11000

_lock = threading.Lock()
_state = {'conn': None, 'error': None, 'failed_at': 0.0, 'index': None}
for _k in EXTRA:
    _state.update({_k: False, _k + '_error': None, _k + '_failed_at': 0.0})


def index():
    if _state['index'] is None:
        try:
            with open(INDEX_PATH, encoding='utf-8') as f:
                _state['index'] = json.load(f)
        except (OSError, ValueError):
            _state['index'] = {}
    return _state['index']


def _url():
    return (os.environ.get('PUBLIC_DATA_URL') or '').strip() or DEFAULT_URL


def enabled():
    if _url().lower() == 'off':
        return False
    return bool(os.environ.get('PUBLIC_DATA_PATH') or index().get('db'))


def status():
    return {'enabled': enabled(), 'loaded': _state['conn'] is not None, 'error': _state['error'],
            'built': index().get('built'),
            **{f'{k}_loaded': _state[k] for k in EXTRA}, **{f'{k}_error': _state[k + '_error'] for k in EXTRA}}


def reset():
    with _lock:
        if _state['conn'] is not None:
            _state['conn'].close()
        _state.update(conn=None, error=None, failed_at=0.0, index=None)
        for k in EXTRA:
            _state.update({k: False, k + '_error': None, k + '_failed_at': 0.0})


def _authorizer(action, a1, a2, db, src):
    ok = {sqlite3.SQLITE_SELECT, sqlite3.SQLITE_READ, sqlite3.SQLITE_FUNCTION}
    ok.add(getattr(sqlite3, 'SQLITE_RECURSIVE', 33))
    return sqlite3.SQLITE_OK if action in ok else sqlite3.SQLITE_DENY


def _open(path):
    conn = sqlite3.connect(f'file:{path}?mode=ro', uri=True, check_same_thread=False)
    conn.execute('PRAGMA query_only = 1')
    conn.set_authorizer(_authorizer)
    return conn


def _download(deadline, meta=None, url=None, stem='atl_public'):
    meta = (index().get('db') or {}) if meta is None else meta
    tmp = os.path.join(tempfile.gettempdir(), 'atl_public')
    os.makedirs(tmp, exist_ok=True)
    gz_path = os.path.join(tmp, f'{stem}.sqlite.gz')
    db_path = os.path.join(tmp, f"{stem}-{(meta.get('sha256') or 'x')[:12]}.sqlite")
    if os.path.exists(db_path):
        return db_path
    req = urllib.request.Request(url or _url(), headers={'User-Agent': 'atl-ask/1.0'})
    h = hashlib.sha256()
    n = 0
    with urllib.request.urlopen(req, timeout=max(1.0, deadline - time.time())) as r, open(gz_path, 'wb') as out:
        while True:
            if time.time() > deadline:
                raise TimeoutError('download took too long')
            chunk = r.read(1 << 20)
            if not chunk:
                break
            n += len(chunk)
            if n > MAX_GZ_BYTES:
                raise ValueError('file too large')
            h.update(chunk)
            out.write(chunk)
    if meta.get('bytes') and n != meta['bytes']:
        raise ValueError(f'size {n} != {meta["bytes"]}')
    if meta.get('sha256') and h.hexdigest() != meta['sha256']:
        raise ValueError('checksum mismatch')
    part = db_path + '.part'
    with gzip.open(gz_path, 'rb') as src, open(part, 'wb') as dst:
        shutil.copyfileobj(src, dst, 1 << 20)
    os.replace(part, db_path)
    os.remove(gz_path)
    return db_path


def ready():
    """Load on first call. True when the database is open."""
    if _state['conn'] is not None:
        return True
    if not enabled():
        return False
    with _lock:
        if _state['conn'] is not None:
            return True
        if _state['error'] and time.time() - _state['failed_at'] < RETRY_AFTER:
            return False
        try:
            deadline = time.time() + float(os.environ.get('PUBLIC_DATA_TIMEOUT') or 45)
            local = (os.environ.get('PUBLIC_DATA_PATH') or '').strip()
            path = _local(local, 'atl_public_local') if local else _download(deadline)
            _state.update(conn=_open(path), error=None)
            return True
        except Exception as e:   # noqa: BLE001  (any failure: say unavailable, retry later)
            _state.update(error=f'{type(e).__name__}: {e}'[:200], failed_at=time.time())
            return False


def _local(local, stem):
    if not local.endswith('.gz'):
        return local
    path = os.path.join(tempfile.gettempdir(), f'{stem}.sqlite')
    with gzip.open(local, 'rb') as src, open(path, 'wb') as dst:
        shutil.copyfileobj(src, dst, 1 << 20)
    return path


def extra_tables(db):
    return [t['name'] for t in index().get('tables', []) if t.get('db') == db]


def trade_tables():
    return extra_tables('trade')


def needs(db, sql):
    sql = (sql or '').lower() if isinstance(sql, str) else ''
    return any(re.search(r'\b' + re.escape(t.lower()) + r'\b', sql) for t in extra_tables(db))


def needs_trade(sql):
    return needs('trade', sql)


def extra_ready(db):
    """Download and ATTACH an extra file (trade, leads) on first use. True when it is attached."""
    if _state[db]:
        return True
    key, stem, env, default_url, _ = EXTRA[db]
    meta = index().get(key) or {}
    local = (os.environ.get(env + '_PATH') or '').strip()
    if not (meta or local) or not ready():
        return False
    with _lock:
        if _state[db]:
            return True
        if _state[db + '_error'] and time.time() - _state[db + '_failed_at'] < RETRY_AFTER:
            return False
        try:
            deadline = time.time() + float(os.environ.get('PUBLIC_DATA_TIMEOUT') or 45)
            url = (os.environ.get(env + '_URL') or '').strip() or default_url
            path = _local(local, stem + '_local') if local else _download(deadline, meta, url, stem)
            conn = _state['conn']
            conn.set_authorizer(None)
            try:
                conn.execute(f'ATTACH DATABASE ? AS {db}', (f'file:{path}?mode=ro',))
            finally:
                conn.set_authorizer(_authorizer)
            _state.update({db: True, db + '_error': None})
            return True
        except Exception as e:   # noqa: BLE001
            _state.update({db + '_error': f'{type(e).__name__}: {e}'[:200], db + '_failed_at': time.time()})
            return False


def trade_ready():
    return extra_ready('trade')


SELECT_ONLY = re.compile(r'^\s*(with|select)\b', re.I)


def run_sql(sql):
    """{'columns', 'rows', 'truncated'} for one read-only statement, or raises ValueError with a plain reason."""
    if not isinstance(sql, str) or not sql.strip():
        raise ValueError('sql is required')
    sql = sql.strip().rstrip(';')
    if ';' in sql:
        raise ValueError('one statement only')
    if not SELECT_ONLY.match(sql):
        raise ValueError('only SELECT (or WITH ... SELECT) is allowed')
    conn = _state['conn']
    stop = time.time() + QUERY_SECONDS
    conn.set_progress_handler(lambda: 1 if time.time() > stop else 0, 20000)
    try:
        cur = conn.execute(sql)
        cols = [d[0] for d in cur.description or []]
        rows = cur.fetchmany(MAX_ROWS + 1)
    except sqlite3.OperationalError as e:
        msg = str(e)
        raise ValueError('the query ran too long; narrow it (add WHERE, LIMIT)' if 'interrupt' in msg else msg)
    except sqlite3.DatabaseError as e:
        raise ValueError(str(e))
    finally:
        conn.set_progress_handler(None, 0)
    return {'columns': cols, 'rows': [list(r) for r in rows[:MAX_ROWS]], 'truncated': len(rows) > MAX_ROWS}


def run_tool(args):
    """(text, is_error) for one query_public_data call."""
    if not ready():
        return 'The public-data records are unavailable right now; answer from the portfolio data and say so.', True
    for db in EXTRA:
        if needs(db, (args or {}).get('sql')) and not extra_ready(db):
            return f'The {EXTRA[db][4]} are unavailable right now; say so and answer from the other public records.', True
    try:
        out = run_sql((args or {}).get('sql'))
    except ValueError as e:
        return f'Query error: {e}', True
    text = json.dumps(out, ensure_ascii=False, default=str, separators=(',', ':'))
    if len(text) > MAX_CHARS:
        text = text[:MAX_CHARS] + ' ... (cut: select fewer columns or rows)'
    return text, False


def schema_text():
    """Tables, columns and sources for the tool description and system prompt (from public_index.json)."""
    ix = index()
    lines = []
    for t in ix.get('tables', []):
        cols = ', '.join(t.get('columns', []))
        where = f"; {t['db']} file, loaded on first use" if t.get('db') in EXTRA else ''
        lines.append(f"- {t['name']} ({t.get('rows', '?')} rows{where}; {t.get('about', '')}): {cols}")
    return '\n'.join(lines)


def sources_text():
    """One short line per dataset (title and as-of date); query results carry each source's publisher and URL."""
    ix = index()
    out = []
    for d in ix.get('datasets', []):
        out.append(f"- {d.get('title')} (as of {d.get('source_as_of') or 'not stated'})")
    return '\n'.join(out)


def datasets_in(sql):
    """The datasets a query reads, from table names (<dataset>__<table>) and the shared tables, as index.json entries."""
    sql = (sql or '').lower() if isinstance(sql, str) else ''
    out, seen = [], set()
    shared = ('entities', 'links', 'acq_targets', 'match_stats')
    for d in index().get('datasets', []):
        k = d.get('key') or d.get('dataset')
        if k and k not in seen and re.search(r'\b' + re.escape(k.lower()) + r'__', sql):
            seen.add(k)
            out.append({**d, 'key': k})
    if not out and any(re.search(r'\b' + t + r'\b', sql) for t in shared):
        out.append({'key': 'resolved', 'title': 'Resolved public records (FAA, BTS, FMCSA, USAspending, SBA, registries)',
                    'publisher': 'ATL public-data layer', 'url': SITE + 'data/public/index.json',
                    'retrieved': index().get('built')})
    return out


def tool_definition():
    return {
        'name': 'query_public_data',
        'description': (
            'Run one read-only SQLite SELECT over the portal\'s REAL public records (FAA aircraft registry, FAA Part 145 repair '
            'stations, FAA airports and fuel, BTS T-100 traffic, FMCSA carriers and brokers, USAspending contract awards, SBA '
            '7(a)/504 loans, state business registries, FAA Part 121/135 operators, FAA 5010 airport data, BTS carrier '
            'employees and revenue, open SAM.gov bid notices, state fuel licence holders, FMC freight forwarders, Treasury '
            'payroll support recipients, GLEIF parent groups, EIA jet fuel and Census/BLS/FAF market context; in the trade file: '
            'Census port trade for aerospace, freight indicators and border wait snapshots, EIA fuel importers, EXIM-financed '
            'exporters, UK and Canadian aerospace trader lists) and the entity '
            'links between them. Use it for any question about real companies, airports, aircraft, carriers, awards or loans. '
            'size_estimates gives one employee estimate per company with its source and year; it is an estimate, so say '
            '"about N employees (est.)" and name the source. Each link has a confidence (0-1) and a method; say the '
            f'confidence when you rely on a link below 0.95. At most {MAX_ROWS} rows come back: aggregate in SQL (COUNT, SUM, '
            'GROUP BY) and always add LIMIT. Text search: name LIKE \'%word%\' (case-insensitive) or the FTS table where listed. '
            'Tables:\n' + schema_text()),
        'input_schema': {'type': 'object', 'properties': {'sql': {'type': 'string', 'description': 'one SELECT statement'}},
                         'required': ['sql']},
    }
