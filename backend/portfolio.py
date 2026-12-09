"""ATL Partners data for the assistant: the firm facts (reported, dated, sourced) and the five tool datasets (illustrative).

Both live in atl.json, written by scripts/build_data.py from data/firm.json and the tool pages. Nothing here calls the model:
app.py and workspace.py use these functions to answer the model's tool calls.

  firm_facts(args)       reported facts about ATL Partners, each with its as-of date and its public source
  query_portfolio(args)  filter, sort, count and group the records behind one of the five tools (sample data)
  digest(d, datasets)    a short summary of the datasets a reader may see, for the system prompt
"""
import json
import math
import os
import re

HERE = os.path.dirname(os.path.abspath(__file__))
DATA_PATH = os.path.join(HERE, 'atl.json')

ROWS_MAX = 50   # rows per query

DATASETS = {
    'aa': 'Aero Accessories: US dual-certified (FAA + EASA) Part 145 repair stations screened as acquisition targets',
    'ar': 'Arrive Logistics: US for-hire carriers ranked as target accounts',
    'tr': 'Trident Solutions: defense and federal contract opportunities',
    'tr_primes': 'Trident Solutions: prime contractors that hold the incumbent positions',
    'sk': 'SkyMark + Rampmaster: US airports scored for refueler and eGSE (electric ground support equipment) sales',
    'sl': 'SKY Leasing: airlines scored for narrowbody aircraft lease placement',
}
# The plain-English name of each dataset, as a source title (never the dataset key).
DATASET_TITLES = {
    'aa': 'Aero Accessories: repair-station target screen',
    'ar': 'Arrive Logistics: carrier target list',
    'tr': 'Trident Solutions: opportunity pipeline',
    'tr_primes': 'Trident Solutions: incumbent primes',
    'sk': 'SkyMark + Rampmaster: airport territory scores',
    'sl': 'SKY Leasing: airline placement screen',
}
FIELDS = {
    'aa': {'id': 'record id', 'rank': 'rank by fit', 'name': 'repair station', 'city': 'city', 'state': 'US state',
           'ratings': 'FAA ratings, illustrative (A accessory, I instrument, D radio/avionics, H, P propeller, E)', 'emp': 'employees (illustrative)',
           'own': 'ownership class (illustrative)', 'fit': 'fit score 0-100 (illustrative composite)'},
    'ar': {'id': 'record id', 'rank': 'rank', 'name': 'carrier', 'vertical': 'vertical (illustrative, from name keywords)', 'city': 'HQ city',
           'state': 'HQ state', 'region': 'US region', 'rev_m': 'estimated fleet revenue, $M (power units x $200K proxy, not reported)',
           'lanes': 'estimated lanes', 'tier': 'priority tier (Tier 1 highest)'},
    'tr': {'id': 'opportunity id', 'name': 'opportunity', 'agency': 'agency', 'office': 'program office', 'vehicle': 'contract vehicle',
           'value_m': 'estimated value, $M', 'due': 'response due date (YYYY-MM-DD)', 'incumbent': 'incumbent contractor',
           'role': "Trident's role", 'fit': 'fit score 0-100 (illustrative)', 'rec': 'pursuit recommendation (Team or No-Go; illustrative)'},
    'tr_primes': {'prime': 'prime contractor', 'programs': 'programs in the pipeline where it is incumbent', 'value': 'shared value (illustrative text)'},
    'sk': {'code': 'airport code (IATA or FAA)', 'name': 'airport', 'city': 'city', 'state': 'state', 'hub': 'FAA hub size', 'region': 'region',
           'ops': 'daily operations (proxy)', 'fuel_k': 'jet fuel demand, thousand gallons per day (proxy)', 'operator': 'operator type',
           'fleet_age': 'refueler fleet age, years (illustrative)', 'egse': 'eGSE signal (None, Considering, Committed)',
           'score': 'opportunity score 0-100 (illustrative)', 'rec': 'recommendation (Pursue, Qualify or Watch)', 'next': 'suggested next step'},
    'sl': {'rank': 'rank', 'name': 'airline', 'iata': 'IATA code', 'country': 'country', 'region': 'region', 'fleet': 'total fleet',
           'nb_pct': 'narrowbody share of fleet, %', 'sky_ac': 'SKY aircraft on lease to it', 'expiry': 'next SKY lease expiry (illustrative)',
           'drift': 'credit drift (Improving, Stable, Watch, Concern; illustrative)', 'score': 'placement score 0-100 (illustrative)',
           'status': 'SKY relationship (Current or Prospect)'},
}
# The field that names a record, and the numeric fields a chart may rank by (for show_view).
NAME_FIELD = {'aa': 'name', 'ar': 'name', 'tr': 'name', 'tr_primes': 'prime', 'sk': 'name', 'sl': 'name'}
PLACE_FIELDS = {'aa': ('city', 'state'), 'ar': ('city', 'state'), 'tr': ('agency',), 'tr_primes': (), 'sk': ('city', 'state'), 'sl': ('country',)}
OPS = ('eq', 'ne', 'gt', 'gte', 'lt', 'lte', 'contains', 'in')
SAMPLE_COMPILED = 'April 2026'   # when the tool data was compiled (see each tool page's Method)

_data = {'d': None}


def data():
    if _data['d'] is None:
        with open(DATA_PATH, encoding='utf-8') as f:
            _data['d'] = json.load(f)
    return _data['d']


def is_str(v):
    return isinstance(v, str)


class ToolError(Exception):
    pass


# ── query engine ─────────────────────────────────────────────────────────────
def _num(v):
    if isinstance(v, bool):
        return None
    if isinstance(v, (int, float)):
        return float(v) if math.isfinite(v) else None
    if is_str(v):
        try:
            n = float(v.strip())
            return n if math.isfinite(n) else None
        except ValueError:
            return None
    return None


def _norm(v):
    return v.strip().lower() if is_str(v) else v


def _cmp(a, b):
    """-1/0/1, numbers as numbers and text (dates included) as lowercase text; None when the two cannot be compared."""
    if a is None or b is None:
        return None
    na, nb = _num(a), _num(b)
    if na is not None and nb is not None and not (is_str(a) and is_str(b)):
        return (na > nb) - (na < nb)
    sa, sb = str(a).strip().lower(), str(b).strip().lower()
    return (sa > sb) - (sa < sb)


def _match(rec, cond):
    field, op, val = cond['field'], cond['op'], cond.get('value')
    v = rec.get(field)
    if op == 'contains':
        if isinstance(v, list):
            return any(_norm(x) == _norm(val) or (is_str(x) and is_str(val) and val.strip().lower() in x.lower()) for x in v)
        return v is not None and str(val).strip().lower() in str(v).lower()
    if op == 'in':
        vals = val if isinstance(val, list) else [val]
        if isinstance(v, list):
            return any(_cmp(x, y) == 0 for x in v for y in vals)
        return any(_cmp(v, y) == 0 for y in vals)
    if op in ('eq', 'ne'):
        same = any(_cmp(x, val) == 0 for x in v) if isinstance(v, list) else _cmp(v, val) == 0
        return same if op == 'eq' else not same
    c = _cmp(v, val)
    if c is None:
        return False
    return {'gt': c > 0, 'gte': c >= 0, 'lt': c < 0, 'lte': c <= 0}[op]


def select(args, allowed=None):
    """The records one query asks for: (dataset, fields, matching rows in order). allowed limits the datasets (a role's scope)."""
    if not isinstance(args, dict):
        raise ToolError('The input must be an object.')
    names = [k for k in DATASETS if allowed is None or k in allowed]
    ds = args.get('dataset')
    if ds not in names:
        raise ToolError(f"dataset must be one of: {', '.join(names)}.")
    fields = FIELDS[ds]
    rows = data().get(ds) or []

    def need_field(f, what):
        if f not in fields:
            raise ToolError(f"Unknown {what} field '{f}' for {ds}. Fields: {', '.join(fields)}.")
        return f

    where = args.get('where') or []
    if not isinstance(where, list):
        raise ToolError('where must be a list of {field, op, value}.')
    conds = []
    for c in where[:12]:
        if not isinstance(c, dict):
            raise ToolError('Each where condition must be an object {field, op, value}.')
        need_field(c.get('field'), 'where')
        if c.get('op') not in OPS:
            raise ToolError(f"op must be one of: {', '.join(OPS)}.")
        conds.append(c)
    search = args.get('search')
    search = search.strip().lower()[:100] if is_str(search) and search.strip() else None

    hits = [r for r in rows if all(_match(r, c) for c in conds)]
    if search:
        hits = [r for r in hits if any(search in str(r.get(f, '')).lower() for f in fields if r.get(f) is not None)]

    sort = args.get('sort')
    if sort is not None:
        if not isinstance(sort, dict):
            raise ToolError('sort must be an object {field, order}.')
        sf = need_field(sort.get('field'), 'sort')
        desc = str(sort.get('order') or 'desc').lower() != 'asc'
        present = [r for r in hits if r.get(sf) is not None]
        missing = [r for r in hits if r.get(sf) is None]
        num_sort = all(_num(r[sf]) is not None and not is_str(r[sf]) for r in present)
        present.sort(key=(lambda r: _num(r[sf])) if num_sort else (lambda r: str(r[sf]).lower()), reverse=desc)
        hits = present + missing   # records without the value go last either way
    return ds, fields, hits, need_field


def query_portfolio(args, allowed=None):
    """Runs one query_portfolio call. Returns a dict; raises ToolError with a sentence the model can act on."""
    ds, fields, hits, need_field = select(args, allowed)
    try:
        limit = int(args.get('limit') if args.get('limit') is not None else 10)
    except (TypeError, ValueError):
        limit = 10
    limit = max(0, min(ROWS_MAX, limit))
    pick = args.get('fields')
    if pick is not None:
        if not isinstance(pick, list) or not pick:
            raise ToolError('fields must be a non-empty list of field names.')
        cols = [need_field(f, 'output') for f in pick[:20]]
    else:
        cols = list(fields)
    out = {'dataset': ds, 'matches': len(hits), 'returned': min(limit, len(hits)),
           'rows': [{k: r.get(k) for k in cols} for r in hits[:limit]]}

    group = args.get('group_by')
    if group is not None:
        gf = need_field(group, 'group_by')
        metric = args.get('metric')
        if metric is not None:
            need_field(metric, 'metric')
        groups = {}
        for r in hits:
            keys = r.get(gf) if isinstance(r.get(gf), list) else [r.get(gf)]
            for k in keys or [None]:
                g = groups.setdefault(str(k), {'value': k, 'count': 0, 'sum': 0.0, 'n': 0})
                g['count'] += 1
                n = _num(r.get(metric)) if metric else None
                if n is not None and not is_str(r.get(metric)):
                    g['sum'] += n
                    g['n'] += 1
        gl = []
        for g in sorted(groups.values(), key=lambda g: -g['count']):
            item = {'value': g['value'], 'count': g['count']}
            if metric:
                item[f'{metric}_sum'] = round(g['sum'], 2) if g['n'] else None
                item[f'{metric}_avg'] = round(g['sum'] / g['n'], 2) if g['n'] else None
            gl.append(item)
        out['groups'] = gl[:60]
    return out


# ── firm facts (reported) ────────────────────────────────────────────────────
FIRM_TOPICS = ('overview', 'aum', 'funds', 'portfolio', 'deals')
ISO_DAY = re.compile(r'^\d{4}-\d{2}-\d{2}$')


def usd(v):
    if not isinstance(v, (int, float)) or isinstance(v, bool):
        return 'not disclosed'
    return f'${v / 1e9:,.2f}B' if v >= 1e9 else f"${f'{v / 1e6:,.1f}'.removesuffix('.0')}M"   # $516.8M, $575M


def deal_value(d):
    v = usd(d.get('value_usd'))
    return f"{v} {d['value_note']}" if d.get('value_note') and v != 'not disclosed' else v


def _day(v):
    return v if is_str(v) and ISO_DAY.match(v) else ''


def firm():
    return data().get('firm') or {}


def company_names():
    return [c.get('name') for c in firm().get('portcos') or [] if c.get('name')]


def _find_company(name):
    if not is_str(name) or not name.strip():
        return None
    q = re.sub(r'[^a-z0-9]+', ' ', name.lower()).strip()
    for c in firm().get('portcos') or []:
        n = re.sub(r'[^a-z0-9]+', ' ', str(c.get('name', '')).lower()).strip()
        if q and (q == n or q in n or n in q):
            return c
    return None


def firm_facts(args):
    """Reported facts about ATL Partners for one topic. Returns a list of facts: {text, as_of, source: {key, title, url, publisher,
    date, kind}}. Every fact carries the public source it comes from; a figure the sources do not give reads 'not disclosed'."""
    args = args if isinstance(args, dict) else {}
    topic = args.get('topic') if args.get('topic') in FIRM_TOPICS else 'overview'
    f = firm()
    if not f:
        raise ToolError('No firm facts are on file.')
    info, aum = f.get('firm') or {}, f.get('aum') or {}
    out = []

    def fact(text, as_of, url, title, publisher, date, kind):
        out.append({'text': text, 'as_of': as_of or '', 'source': {'key': f'firm:{url or title}', 'title': title, 'url': url or '',
                                                                      'publisher': publisher, 'date': _day(date), 'kind': kind}})

    def aum_fact():
        if aum.get('value_usd'):
            fact(f"Regulatory assets under management: {usd(aum['value_usd'])} ({aum.get('kind', 'reported')}), as of {aum.get('as_of', '?')}.",
                 aum.get('as_of'), aum.get('source'), 'ATL Partners Form ADV', 'SEC Form ADV', aum.get('filed') or aum.get('as_of'), 'filing')

    def company_fact(c):
        adds = '; '.join(f"{a.get('name')} ({a.get('date', '?')})" for a in c.get('add_ons') or [])
        fund = f" from {c['fund']}" if c.get('fund') else ''
        status = 'realized' if c.get('status') == 'exited' else c.get('status', '?')
        fact(f"{c.get('name')} ({status}): {c.get('what', '')}. HQ {c.get('hq') or 'not on file'}. ATL invested {c.get('invested', '?')}{fund}"
             + (f" (announced {c['announced']})" if c.get('announced') else '') + '.'
             + (f" Realized {c['exited']}." if c.get('exited') else '')
             + (f" Co-investors: {', '.join(c['co_investors'])}." if c.get('co_investors') else '')
             + (f" {c['note']}" if c.get('note') else '')
             + (f" Add-ons: {adds}." if adds else ''),
             c.get('invested'), c.get('source'), f"ATL Partners: {c.get('name')} announcement", 'ATL Partners', c.get('invested'), 'press-release')

    company = _find_company(args.get('company'))
    if is_str(args.get('company')) and args['company'].strip() and company is None:
        raise ToolError(f"No reported facts on file for that company. Companies on file: {', '.join(company_names())}.")

    if company is not None:
        company_fact(company)
        for d in f.get('deals') or []:
            if str(d.get('company', '')).lower() == str(company.get('name', '')).lower():
                fact(f"Deal {d.get('date', '?')}: {d.get('type', '')} of {d.get('company', '')}"
                     + (f" with {d['counterparty']}" if d.get('counterparty') else '') + f", value {deal_value(d)}." + (f" {d['note']}" if d.get('note') else ''),
                     d.get('date'), d.get('source'), f"ATL Partners: {d.get('company')} {d.get('type', 'deal')}", 'ATL Partners', d.get('date'), 'press-release')
        return {'topic': 'company', 'as_of': f.get('as_of'), 'facts': out}

    if topic == 'overview':
        srcs = info.get('sources') or []
        fact(f"{info.get('name', 'ATL Partners')}: private equity firm founded {info.get('founded', '?')}, HQ {info.get('hq', '?')}. "
             f"Focus: {info.get('focus', 'not on file')}.", f.get('as_of'), srcs[0] if srcs else info.get('website'),
             'ATL Partners: portfolio page', 'ATL Partners', '', 'firm')
        aum_fact()
        tr = info.get('track_record') or {}
        if tr.get('items'):
            fact('Track record as ATL reports it (' + tr.get('as_of', '?') + '): ' + '; '.join(f"{x['label']} {x['value']}" for x in tr['items']) + '.',
                 f.get('as_of'), tr.get('source'), 'ATL Partners: home page', 'ATL Partners', '', 'firm')
        cur = [c.get('name') for c in f.get('portcos') or [] if c.get('status') == 'current']
        if cur:
            fact(f"Current portfolio companies: {', '.join(cur)}.", f.get('as_of'), srcs[0] if srcs else '',
                 'ATL Partners: portfolio page', 'ATL Partners', '', 'firm')
    elif topic == 'aum':
        aum_fact()
    elif topic == 'funds':
        for x in f.get('funds') or []:
            kind = {'sold to date': ' sold to date per SEC Form D (still raising, not a final size)', 'sold': ' sold per SEC Form D',
                    'final close': ' at final close'}.get(x.get('size_kind'), '')
            fact(f"{x.get('name')} (vintage {x.get('vintage', '?')}): size {usd(x.get('size_usd'))}{kind}; {x.get('status', '')}."
                 + (f" {x['note']}" if x.get('note') else ''),
                 x.get('as_of'), x.get('source'), f"ATL Partners: {x.get('name')}", 'ATL Partners', x.get('as_of'), 'press-release')
    elif topic == 'portfolio':
        for c in f.get('portcos') or []:
            company_fact(c)
    elif topic == 'deals':
        for d in f.get('deals') or []:
            fact(f"Deal {d.get('date', '?')}: {d.get('type', '')} of {d.get('company', '')}"
                 + (f" with {d['counterparty']}" if d.get('counterparty') else '') + f", value {deal_value(d)}." + (f" {d['note']}" if d.get('note') else ''),
                 d.get('date'), d.get('source'), f"ATL Partners: {d.get('company')} {d.get('type', 'deal')}", 'ATL Partners', d.get('date'), 'press-release')
    return {'topic': topic, 'as_of': f.get('as_of'), 'facts': out, 'notes': f.get('notes') or []}


def firm_digest(d=None):
    """ATL Partners in one paragraph for the system prompt: names only, no figures (figures come from firm_facts, with sources)."""
    f = (d or data()).get('firm') or {}
    if not f:
        return 'No firm facts are on file.'
    info = f.get('firm') or {}
    cur = [c.get('name') for c in f.get('portcos') or [] if c.get('status') == 'current']
    past = [c.get('name') for c in f.get('portcos') or [] if c.get('status') != 'current']
    return (f"{info.get('name', 'ATL Partners')}, HQ {info.get('hq', '?')}; focus: {info.get('focus', '?')}. "
            f"Current portfolio: {', '.join(cur) or 'none on file'}. Past: {', '.join(past) or 'none on file'}. Firm facts are as of {f.get('as_of', '?')}.")


# ── dataset digest (illustrative) ────────────────────────────────────────────
def _count(rows, f):
    c = {}
    for r in rows:
        for v in (r.get(f) if isinstance(r.get(f), list) else [r.get(f)]):
            c[v] = c.get(v, 0) + 1
    return ', '.join(f'{k} {n}' for k, n in sorted(c.items(), key=lambda kv: (-kv[1], str(kv[0]))))


def _top(rows, key, n, fmt, reverse=True):
    return '; '.join(fmt(r) for r in sorted([r for r in rows if r.get(key) is not None], key=lambda r: r[key], reverse=reverse)[:n])


def _sum(rows, f):
    return sum(r[f] for r in rows if isinstance(r.get(f), (int, float)))


def digest(d=None, datasets=None):
    """A few lines per dataset the reader may see (all five when datasets is None). Record ids stay out: the model never quotes them."""
    d = d or data()
    want = set(DATASETS) if datasets is None else set(datasets)
    aa, ar, tr, pr, sk, sl = (d.get(k) or [] for k in ('aa', 'ar', 'tr', 'tr_primes', 'sk', 'sl'))
    lines = []
    if 'aa' in want:
        fit = [r['fit'] for r in aa if isinstance(r.get('fit'), (int, float))]
        lines.append(f"Aero Accessories target screen ({len(aa)} repair stations): by state {_count(aa, 'state')}. Ownership: {_count(aa, 'own')}. "
                     f"Ratings: {_count(aa, 'ratings')}. Fit {min(fit)}-{max(fit)}, average {sum(fit) / len(fit):.0f}. "
                     f"Top by fit: {_top(aa, 'fit', 8, lambda r: '{} ({}, {}) fit {}'.format(r['name'], r['city'], r['state'], r['fit']))}."
                     if fit else f'Aero Accessories target screen: {len(aa)} records.')
    if 'ar' in want:
        lines.append(f"Arrive Logistics carrier list ({len(ar)} carriers): tiers {_count(ar, 'tier')}. Regions {_count(ar, 'region')}. "
                     f"Verticals {_count(ar, 'vertical')}. Estimated fleet revenue total ${_sum(ar, 'rev_m'):,.0f}M (proxy). "
                     f"Top by estimated revenue: {_top(ar, 'rev_m', 8, lambda r: '{} ({}, {}) ${:,.0f}M {}'.format(r['name'], r['city'], r['state'], r['rev_m'], r['tier']))}.")
    if 'tr' in want:
        soon = sorted([r for r in tr if r.get('due')], key=lambda r: r['due'])
        team = [r for r in tr if r.get('rec') == 'Team']
        lines.append(f"Trident Solutions pipeline ({len(tr)} opportunities): recommendation {_count(tr, 'rec')}. Agencies {_count(tr, 'agency')}. "
                     f"Total estimated value ${_sum(tr, 'value_m'):,.1f}M; Team-recommended value ${_sum(team, 'value_m'):,.1f}M. "
                     f"Largest: {_top(tr, 'value_m', 6, lambda r: '{} ({}) ${:,.1f}M due {} {}'.format(r['name'], r['agency'], r['value_m'], r['due'], r['rec']))}. "
                     f"Earliest due: {'; '.join('{} due {}'.format(r['name'], r['due']) for r in soon[:5])}.")
    if 'tr_primes' in want or 'tr' in want:
        lines.append(f"Trident incumbent primes ({len(pr)}): {'; '.join('{} {} programs ({})'.format(r['prime'], r['programs'], r['value']) for r in pr)}.")
    if 'sk' in want:
        lines.append(f"SkyMark + Rampmaster airports ({len(sk)}): hub size {_count(sk, 'hub')}. Regions {_count(sk, 'region')}. "
                     f"eGSE signal {_count(sk, 'egse')}. Recommendations {_count(sk, 'rec')}. "
                     f"Top by score: {_top(sk, 'score', 10, lambda r: '{} {} ({}, {}) score {} {}'.format(r['code'], r['name'], r['city'], r['state'], r['score'], r['hub']))}.")
    if 'sl' in want:
        exp = sorted([r for r in sl if r.get('expiry')], key=lambda r: r['expiry'])
        lines.append(f"SKY Leasing airlines ({len(sl)}): regions {_count(sl, 'region')}. Status {_count(sl, 'status')}. Credit drift {_count(sl, 'drift')}. "
                     f"SKY aircraft on lease in total {_sum(sl, 'sky_ac'):,}. "
                     f"Top by placement score: {_top(sl, 'score', 8, lambda r: '{} ({}) score {} {}'.format(r['name'], r['country'], r['score'], r['status']))}. "
                     f"Earliest SKY lease expiries: {'; '.join('{} {}'.format(r['name'], r['expiry']) for r in exp[:5])}.")
    return '\n'.join(lines) if lines else 'No tool data in scope.'


def glossary(datasets=None):
    want = list(DATASETS) if datasets is None else [k for k in DATASETS if k in datasets]
    return '\n'.join(f"{ds}: " + '; '.join(f'{k} = {v}' for k, v in FIELDS[ds].items()) for ds in want)
