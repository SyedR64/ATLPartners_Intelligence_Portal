"""The company agent's roles and what each may read, for ATL Partners (mirrors Broad Sky OS's server/workspace.py).

The agent page (agent.html, assets/agent.js) sends {role, connected[]} with each question. This module checks them, decides
which tools the role gets, writes the role's part of the system prompt and runs the tools.

Roles mirror data/agent/catalog.json (the page's catalogue; tests/test_workspace.py fails if the two drift apart):
  firm roles (org atl)      firm_leadership, firm_team: the firm record and/or the five company tools
  company roles (aa ar tr sk sl)  co_leadership, co_office, co_field: their own company's tool; company CEOs also the firm record
Apps: 'firm' (reported firm facts) and '<co>_tool' (that company's tool data: sample, illustrative). An app the role has but the
visitor disconnected answers "not connected"; an app the role does not have answers "outside your access".

Tools: firm_facts (firm app), query_portfolio and show_view (tool apps), draft_note (every role). Drafts are cards only:
nothing is ever sent.
"""
import hashlib
import json
import re

import portfolio as P
import public_data

ORGS = {'atl': 'ATL Partners', 'aa': 'Aero Accessories', 'ar': 'Arrive Logistics', 'tr': 'Trident Solutions',
        'sk': 'SkyMark + Rampmaster', 'sl': 'SKY Leasing'}
TOOL_APPS = {'aa_tool': ('aa',), 'ar_tool': ('ar',), 'tr_tool': ('tr', 'tr_primes'), 'sk_tool': ('sk',), 'sl_tool': ('sl',)}
APP_NAMES = {'firm': 'Firm record', 'aa_tool': 'Repair-station targets', 'ar_tool': 'Carrier accounts', 'tr_tool': 'Federal opportunities',
             'sk_tool': 'Airport fueling territory', 'sl_tool': 'Airline placements'}
APP_WHAT = {'firm': "ATL's reported facts: assets, funds, companies and deals",
            'aa_tool': 'repair-station targets from the Aero Accessories tool', 'ar_tool': 'carrier accounts from the Arrive Logistics tool',
            'tr_tool': 'federal opportunities from the Trident Solutions tool', 'sk_tool': 'airport fueling territory from the SkyMark + Rampmaster tool',
            'sl_tool': 'airline placements from the SKY Leasing tool'}
ALL_TOOLS = ['aa_tool', 'ar_tool', 'tr_tool', 'sk_tool', 'sl_tool']


def _r(org, level, style, label_a, apps):
    return {'org': org, 'level': level, 'style': style, 'label_a': label_a, 'apps': tuple(apps)}


ROLES = {
    'atl-managing-partner': _r('atl', 'firm_leadership', 'brief', 'the managing partner', ['firm', *ALL_TOOLS]),
    'atl-partner': _r('atl', 'firm_leadership', 'brief', 'a partner', ['firm', *ALL_TOOLS]),
    'atl-operating-partner': _r('atl', 'firm_team', 'operator', 'an operating partner', ALL_TOOLS),
    'atl-associate': _r('atl', 'firm_team', 'analyst', 'an associate', ['firm', *ALL_TOOLS]),
    'atl-investor-relations': _r('atl', 'firm_team', 'desk', 'investor relations', ['firm']),
    'aa-ceo': _r('aa', 'co_leadership', 'brief', 'the CEO', ['aa_tool', 'firm']),
    'aa-bd': _r('aa', 'co_office', 'desk', 'business development', ['aa_tool']),
    'aa-technician': _r('aa', 'co_field', 'field', 'a repair technician', ['aa_tool']),
    'ar-ceo': _r('ar', 'co_leadership', 'brief', 'the CEO', ['ar_tool', 'firm']),
    'ar-sales': _r('ar', 'co_office', 'desk', 'carrier sales', ['ar_tool']),
    'ar-ae': _r('ar', 'co_field', 'field', 'an account executive', ['ar_tool']),
    'tr-ceo': _r('tr', 'co_leadership', 'brief', 'the CEO', ['tr_tool', 'firm']),
    'tr-capture': _r('tr', 'co_office', 'desk', 'a capture manager', ['tr_tool']),
    'tr-engineer': _r('tr', 'co_field', 'field', 'a program engineer', ['tr_tool']),
    'sk-ceo': _r('sk', 'co_leadership', 'brief', 'the CEO', ['sk_tool', 'firm']),
    'sk-sales': _r('sk', 'co_office', 'desk', 'inside sales', ['sk_tool']),
    'sk-tech': _r('sk', 'co_field', 'field', 'a field service technician', ['sk_tool']),
    'sl-ceo': _r('sl', 'co_leadership', 'brief', 'the CEO', ['sl_tool', 'firm']),
    'sl-marketing': _r('sl', 'co_office', 'desk', 'aircraft marketing', ['sl_tool']),
    'sl-techrep': _r('sl', 'co_field', 'field', 'a technical representative', ['sl_tool']),
}
STYLES = {   # the catalogue's style names, as instructions
    'brief': 'Three lines at most, then one suggested action.',
    'analyst': 'Full numbers with their sources; a compact table when several records matter.',
    'desk': 'Short answers; offer a draft note when a follow-up is obvious.',
    'field': 'Under 30 seconds to read: one or two short sentences, no tables.',
    'operator': 'Status, risks, next step.',
}
VERSION = 1
MAX_DRAFTS = 3
DRAFT_CHARS = {'to': 80, 'subject': 100, 'message': 600}
_EMAIL = re.compile(r'[\w.+-]+@[\w-]+(?:\.[\w-]+)+')
_PHONE = re.compile(r'(?<!\w)(?:\+?1[\s.-]?)?\(?\d{3}\)?[\s.-]?\d{3}[\s.-]?\d{4}(?!\w)')


class WorkspaceError(Exception):
    def __init__(self, code, message, status=400):
        super().__init__(message)
        self.code, self.status = code, status


def status():
    return {'roles': len(ROLES), 'version': VERSION}


def role(ws):
    return ROLES[ws['role']]


def org_name(ws):
    return ORGS[role(ws)['org']]


def clean(raw):
    """The request's workspace, checked: {role, connected (sorted, only this role's apps)}; None when there is none."""
    if raw is None:
        return None
    if not isinstance(raw, dict):
        raise WorkspaceError('bad_workspace', 'workspace must be an object.')
    rid = raw.get('role')
    if not isinstance(rid, str):
        raise WorkspaceError('bad_workspace', 'Unknown role.')
    conn = raw.get('connected')
    if len(rid) > 200 or (isinstance(conn, list) and len(conn) > 64):
        raise WorkspaceError('workspace_too_large', 'The workspace is too large.', 413)
    rid = rid.strip().lower()
    if not re.fullmatch(r'[a-z0-9-]{3,40}', rid) or rid not in ROLES:
        raise WorkspaceError('bad_workspace', 'Unknown role.')
    apps, got = ROLES[rid]['apps'], []
    for x in (conn if isinstance(conn, list) else [])[:16]:
        if isinstance(x, str):
            x = x.strip().lower()[:16]
            if x in apps and x not in got:
                got.append(x)
    return {'role': rid, 'connected': sorted(got)}   # a job field (Broad Sky's home-service roles) is not used here


def connected(ws, app):
    return app in ws['connected']


def datasets(ws):
    """The datasets this role may read (connected or not): its tool apps' datasets."""
    return [d for a in role(ws)['apps'] if a in TOOL_APPS for d in TOOL_APPS[a]]


def app_of(ds):
    return next(a for a, dss in TOOL_APPS.items() if ds in dss)


def outside(ws):
    return (f"Outside this role's access. Tell the person in one sentence: \"That's outside your access as {role(ws)['label_a']}.\" "
            'Then say what this role can see. Do not guess or describe the hidden data.')


def not_connected(app):
    return (f'{APP_NAMES[app]} is not connected. Ask the person to connect it in Connected apps; it would add {APP_WHAT[app]}.')


def scrub(text):
    """No email addresses or phone numbers in a draft (the brief's rule): replaced by plain words."""
    return _PHONE.sub('(number withheld)', _EMAIL.sub('(address withheld)', str(text)))


def plain(v, n):
    return re.sub(r'\s+', ' ', v).strip()[:n] if isinstance(v, str) else ''


# ── tool definitions ─────────────────────────────────────────────────────────
FIRM_TOOL = {
    'name': 'firm_facts',
    'description': ("ATL Partners' reported facts (from its public news releases and its SEC Form ADV), each with its as-of date and "
                    'a numbered source. Call it before stating any firm figure: assets, fund sizes, portfolio companies, deals or add-ons. '
                    'Topics: overview, aum, funds, portfolio, deals; or name one portfolio company.'),
    'input_schema': {'type': 'object', 'properties': {
        'topic': {'type': 'string', 'enum': list(P.FIRM_TOPICS)},
        'company': {'type': 'string', 'description': 'one portfolio company by name, for its facts and deals'}}},
}


def query_tool(dss):
    return {
        'name': 'query_portfolio',
        'description': (
            'Search, filter, sort and count the records behind the company tools (sample data, illustrative, compiled April 2026). '
            'Use it before stating any figure, ranking or count from these tools. Datasets: '
            + '; '.join(f'{k} = {P.DATASETS[k]}' for k in dss) + '. Field names per dataset are in the system prompt. '
            'where conditions combine with AND; op is eq, ne, gt, gte, lt, lte (numbers as numbers, dates as YYYY-MM-DD text), '
            'contains (text, or membership for list fields) or in (value is a list). search matches text in any field. '
            'group_by returns a count per value (and the sum and average of metric). matches is the total before limit.'),
        'input_schema': {'type': 'object', 'properties': {
            'dataset': {'type': 'string', 'enum': list(dss)},
            'where': {'type': 'array', 'items': {'type': 'object', 'properties': {
                'field': {'type': 'string'}, 'op': {'type': 'string', 'enum': list(P.OPS)},
                'value': {'description': 'a number, a text value, or a list for op "in"'}}, 'required': ['field', 'op', 'value']}},
            'search': {'type': 'string', 'description': 'text to find in any field, e.g. a company or airport name'},
            'sort': {'type': 'object', 'properties': {'field': {'type': 'string'}, 'order': {'type': 'string', 'enum': ['asc', 'desc']}},
                     'required': ['field']},
            'limit': {'type': 'integer', 'minimum': 0, 'maximum': P.ROWS_MAX, 'description': 'rows to return (default 10; 0 for counts only)'},
            'fields': {'type': 'array', 'items': {'type': 'string'}, 'description': 'fields to return (default: all)'},
            'group_by': {'type': 'string', 'description': 'field to count records by'},
            'metric': {'type': 'string', 'description': 'numeric field to sum and average per group'},
        }, 'required': ['dataset']},
    }


def view_tool(dss):
    return {
        'name': 'show_view',
        'description': ('Draw a ranked bar chart of records from one company tool on the person\'s screen (sample data), optionally '
                        'with a map of the places. Use it when a ranking or comparison is easier to see than to read; then answer in '
                        'one or two sentences. The same filters as query_portfolio apply.'),
        'input_schema': {'type': 'object', 'properties': {
            'dataset': {'type': 'string', 'enum': [d for d in dss if d in NUMERIC]},
            'metric': {'type': 'string', 'description': 'the numeric field to rank by, e.g. fit, score, rev_m, value_m'},
            'where': {'type': 'array', 'items': {'type': 'object'}},
            'search': {'type': 'string'},
            'order': {'type': 'string', 'enum': ['desc', 'asc']},
            'limit': {'type': 'integer', 'minimum': 2, 'maximum': 12},
            'title': {'type': 'string', 'description': 'a short chart title in plain words'},
            'on_map': {'type': 'boolean', 'description': 'also show these places on the globe'},
        }, 'required': ['dataset', 'metric']},
    }


DRAFT_TOOL = {
    'name': 'draft_note',
    'description': ('Draft a short note to the team for the person to approve or discard on screen. Nothing is sent, by you or by '
                    'anyone: the draft is a card only. At most three drafts per answer. Never put an email address or phone number in '
                    'a draft; name people by role. Use figures only from your tools, marked as sample data where they are.'),
    'input_schema': {'type': 'object', 'properties': {
        'to': {'type': 'string', 'description': 'who it is for, by role or team (no addresses)'},
        'subject': {'type': 'string'},
        'message': {'type': 'string', 'description': 'the note, at most about 600 characters'}}, 'required': ['subject', 'message']},
}

# Numeric fields a chart may rank by, with their units for the picture.
NUMERIC = {
    'aa': {'fit': 'pts', 'emp': 'employees'},
    'ar': {'rev_m': '$M', 'lanes': 'lanes'},
    'tr': {'value_m': '$M', 'fit': 'pts'},
    'sk': {'score': 'pts', 'ops': 'ops/day', 'fuel_k': 'k gal/day', 'fleet_age': 'years'},
    'sl': {'score': 'pts', 'fleet': 'aircraft', 'nb_pct': '%', 'sky_ac': 'aircraft'},
}
ESTIMATES = {('ar', 'rev_m'), ('ar', 'lanes'), ('tr', 'value_m'), ('sk', 'ops'), ('sk', 'fuel_k')}   # proxies: shown with the est. chip


def public_tools():
    """The public-records tool (real FAA, BTS, FMCSA, USAspending, SBA and registry records): every role may read public records."""
    return [public_data.tool_definition()] if public_data.enabled() else []


def tool_defs(ws):
    """The tools for one request: a role's own set, or the portal's (firm-wide reading, no drafts)."""
    if ws is None:
        dss = list(P.DATASETS)
        return [FIRM_TOOL, query_tool(dss), view_tool(dss), *public_tools()]
    R, dss = role(ws), datasets(ws)
    out = [FIRM_TOOL] if 'firm' in R['apps'] else []
    if dss:
        out += [query_tool(dss), view_tool(dss)]
    return out + public_tools() + [DRAFT_TOOL]


def status_text(name, args):
    args = args if isinstance(args, dict) else {}
    if name == 'firm_facts':
        return 'Checking the firm record'
    if name in ('query_portfolio', 'show_view'):
        ds = args.get('dataset')
        what = P.DATASET_TITLES.get(ds, 'the company tools') if isinstance(ds, str) else 'the company tools'
        return ('Drawing ' if name == 'show_view' else 'Reading ') + what
    if name == 'draft_note':
        return 'Drafting a note'
    if name == 'query_public_data':
        return 'Reading the public records'
    return 'Working'


# ── system prompt ────────────────────────────────────────────────────────────
def role_block(ws):
    """The role's part of the system prompt (cached with the rest of the stable prefix)."""
    R = role(ws)
    names = [APP_NAMES[a] for a in R['apps']]
    co = ORGS[R['org']]
    scope = ('the whole firm' if R['org'] == 'atl' else f'{co} only') + f": {', '.join(names)}"
    return (f"You are the company agent for {R['label_a']} at {co}. This role can read {scope}. "
            f"Anything else (another company's tool, or the firm record when it is not listed) is outside this role's access: say "
            f"\"That's outside your access as {R['label_a']}.\" and say what the role can see. Never guess or describe hidden data.\n"
            f"Answer style for this role: {STYLES[R['style']]}\n"
            'You can draft a note to the team with draft_note when it helps; drafts are shown as cards to approve or discard and '
            'nothing is ever sent. Never say a draft was sent.')


def state_block(ws, today):
    """What changes per request: today's date and which of the role's apps are connected (not cached)."""
    if ws is None:
        return f'Today is {today}.'
    R = role(ws)
    on = [APP_NAMES[a] for a in R['apps'] if connected(ws, a)]
    off = [APP_NAMES[a] for a in R['apps'] if not connected(ws, a)]
    return (f'Today is {today}. Connected apps: {", ".join(on) or "none"}.'
            + (f' Not connected: {", ".join(off)} (ask the person to connect it in Connected apps before using it).' if off else ''))


# ── tool runs ────────────────────────────────────────────────────────────────
def _hash(*parts):
    return hashlib.sha1(json.dumps(parts, sort_keys=True, default=str).encode('utf-8')).hexdigest()[:8]


def dataset_source(sources, ds):
    return sources.add(f'data:{ds}', P.DATASET_TITLES[ds] + ' (sample)', '', f'Sample data, compiled {P.SAMPLE_COMPILED}', '', 'sandbox')


def _gate(ws, app):
    """None when the app may be read; else (text, is_error, cards)."""
    if ws is None:
        return None
    if app not in role(ws)['apps']:
        return outside(ws), True, []
    if not connected(ws, app):
        return not_connected(app), False, []
    return None


def run_firm_facts(ws, args, sources):
    g = _gate(ws, 'firm')
    if g:
        return g
    res = P.firm_facts(args)
    lines = []
    for f in res['facts']:
        s = f['source']
        n = sources.add(s['key'], s['title'], s['url'], s['publisher'], s['date'], s['kind'])
        lines.append(f"[{n}] {f['text']}")
    notes = ' '.join(res.get('notes') or [])
    return (f"Reported facts (firm record as of {res.get('as_of', '?')}). Cite each with its [n].\n" + '\n'.join(lines)
            + (f'\nNotes: {notes}' if notes else '')), False, []


def run_query(ws, args, sources):
    ds = args.get('dataset') if isinstance(args, dict) else None
    allowed = list(P.DATASETS) if ws is None else datasets(ws)
    if ws is not None and ds in P.DATASETS and ds not in allowed:
        return outside(ws), True, []
    if ds in P.DATASETS:
        g = _gate(ws, app_of(ds))
        if g:
            return g
    out = P.query_portfolio(args, allowed)
    n = dataset_source(sources, out['dataset'])
    text = json.dumps(out, ensure_ascii=False, separators=(',', ':'))
    return f'Source [{n}]: sample data, illustrative (not company-reported). Never quote record ids.\n{text}', False, []


def _label(ds, field):
    return re.sub(r'\s*\(.*?\)', '', P.FIELDS[ds][field]).strip()


def run_view(ws, args, sources):
    args = args if isinstance(args, dict) else {}
    ds, metric = args.get('dataset'), args.get('metric')
    allowed = list(P.DATASETS) if ws is None else datasets(ws)
    if ws is not None and ds in P.DATASETS and ds not in allowed:
        return outside(ws), True, []
    if ds not in NUMERIC or ds not in allowed:
        raise P.ToolError(f"dataset must be one of: {', '.join(d for d in allowed if d in NUMERIC)}.")
    if metric not in NUMERIC[ds]:
        raise P.ToolError(f"metric must be one of: {', '.join(NUMERIC[ds])}.")
    g = _gate(ws, app_of(ds))
    if g:
        return g
    order = 'asc' if args.get('order') == 'asc' else 'desc'
    q = {k: args[k] for k in ('where', 'search') if k in args}
    q.update(dataset=ds, sort={'field': metric, 'order': order})
    _, _, hits, _ = P.select(q, allowed)
    try:
        limit = max(2, min(12, int(args.get('limit') or 8)))
    except (TypeError, ValueError):
        limit = 8
    rows = [r for r in hits if isinstance(r.get(metric), (int, float)) and not isinstance(r.get(metric), bool)][:limit]
    if not rows:
        return 'No records match, so there is nothing to draw.', False, []
    n = dataset_source(sources, ds)
    unit, name_f, est = NUMERIC[ds][metric], P.NAME_FIELD[ds], (ds, metric) in ESTIMATES

    def sub(r):
        return ', '.join(str(r[f]) for f in P.PLACE_FIELDS[ds] if r.get(f))

    bars = [{'ref': _hash(ds, r.get(name_f), i), 'label': str(r.get(name_f) or 'Unnamed')[:60], 'value': r[metric],
             **({'sub': sub(r)} if sub(r) else {}), **({'basis': 'est'} if est else {})} for i, r in enumerate(rows)]
    title = plain(args.get('title'), 80) or f"{P.DATASET_TITLES[ds]}: {_label(ds, metric)}"
    lead = f"{'Top' if order == 'desc' else 'Lowest'} {len(rows)} of {len(hits)} by {_label(ds, metric)}. Sample data."
    card = {'type': 'card', 'kind': 'ranked_bars', 'id': 'vw-' + _hash('ranked_bars', title, [b['label'] for b in bars]), 'title': title,
            'lead': lead, 'basis': 'sample', 'est': est, 'as_of': P.SAMPLE_COMPILED,
            'source_line': f'Sample data, compiled {P.SAMPLE_COMPILED}. Illustrative, not company-reported.',
            'data': {'unit': unit, 'bars': bars}}
    cards = [card]
    placed = [r for r in rows if isinstance(r.get('lat'), (int, float)) and isinstance(r.get('lng'), (int, float))]
    if args.get('on_map') and placed:
        steps = [{'kind': 'place', 'lat': r['lat'], 'lon': r['lng'], 'label': str(r.get(name_f) or '')[:59],
                  'sub': (sub(r) + (' · approximate location' if r.get('geo') in ('state', 'country') else '')).strip(' ·'),
                  'figures': [[_label(ds, metric), str(r[metric]), *(['est'] if est else [])]],
                  'zoom': 4 if r.get('geo') in ('state', 'country') else 9} for r in placed[:12]]
        cmd = {'title': title[:59], 'source': f'Sample data, {P.SAMPLE_COMPILED}', 'steps': steps}
        cards.append({'type': 'card', 'kind': 'map_command', 'id': 'mc-' + _hash(cmd), 'title': title, 'cmd': cmd})
    listed = '; '.join(f"{b['label']} {b['value']}" for b in bars)
    return (f"Drawn on screen [{n}] (sample data): {lead} {listed}. Answer in one or two sentences; do not repeat the whole list."
            + (' The places are on the globe card too.' if len(cards) > 1 else '')), False, cards


def run_draft(ws, args, sources, drafts_so_far):
    if ws is None:
        return 'Drafts are only available on the company agent page.', True, []
    if drafts_so_far >= MAX_DRAFTS:
        return f'At most {MAX_DRAFTS} drafts per answer. Finish the answer without another draft.', True, []
    args = args if isinstance(args, dict) else {}
    subject, message = plain(args.get('subject'), DRAFT_CHARS['subject']), (args.get('message') or '').strip() if isinstance(args.get('message'), str) else ''
    if not subject or not message:
        raise P.ToolError('A draft needs a subject and a message.')
    message = message[:DRAFT_CHARS['message']]
    to = plain(args.get('to'), DRAFT_CHARS['to']) or 'The team'
    R = role(ws)
    fields = [{'label': 'To', 'value': scrub(to)}, {'label': 'Subject', 'value': scrub(subject)}, {'label': 'Message', 'value': scrub(message)}]
    card = {'type': 'card', 'kind': 'action_draft', 'id': 'ad-' + _hash(ws['role'], 'draft_note', subject, message), 'action': 'draft_note',
            'app': 'firm' if R['org'] == 'atl' else f"{R['org']}_tool", 'app_name': 'Team note', 'title': scrub(subject),
            'fields': fields, 'status': 'draft'}
    return 'Draft shown on screen for the person to approve or discard. It was not sent; say so in a few words.', False, [card]


def run_public(args, sources):
    """One read-only query over the public records; each dataset the query reads becomes a numbered source."""
    sql = args.get('sql') if isinstance(args, dict) else None
    text, err = public_data.run_tool(args if isinstance(args, dict) else {})
    if err:
        return text, True, []
    nums = []
    for d in public_data.datasets_in(sql):
        nums.append(str(sources.add(f"public:{d['key']}", d['title'], d.get('url', ''), d.get('publisher', ''),
                                    d.get('source_as_of') or d.get('retrieved') or '', 'data')))
    cite = f"Sources [{'], ['.join(nums)}]" if nums else 'Public records'
    return (f'{cite}: real public records (not sample data). Link confidences below 0.95 must be stated; acquisition scores '
            f'are modelled: say est. Never quote raw identifiers such as UEI, DOT or certificate numbers.\n{text}'), False, []


def run_tool(name, args, ws, sources, drafts_so_far=0):
    """(text for the model, is_error, card events)."""
    try:
        if name == 'firm_facts':
            if ws is not None and 'firm' not in role(ws)['apps']:
                return outside(ws), True, []
            return run_firm_facts(ws, args, sources)
        if name == 'query_portfolio':
            return run_query(ws, args, sources)
        if name == 'show_view':
            return run_view(ws, args, sources)
        if name == 'draft_note':
            return run_draft(ws, args, sources, drafts_so_far)
        if name == 'query_public_data':
            return run_public(args, sources)
    except P.ToolError as e:
        return str(e), True, []
    return f'Unknown tool {name}.', True, []
