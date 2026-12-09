"""Builds data/atl.json: the five tools' records in one file, for the hub's Home, globe, search and Ask; and, from
the same records and data/firm.json, the shell's data/manifest.json, data/agent/catalog.json and data/agent/prepared.json.

Run from the repository root after a tool page's data changes:
    python3 scripts/build_data.py

Each tool page keeps its records in one JSON array (const STATIONS = [...] and so on); this reads those arrays
as they are, keeps the fields the hub uses, and leaves out raw identifiers (SAM notice ids, solicitation numbers,
FAA certificate numbers) and account-owner names. Places without coordinates in the source get approximate ones:
a carrier at its headquarters city when that city is already in the data, else at its state's centre; an airline
at its country's centre. Those carry geo: "state" or "country" so the globe can say so.
"""
import json
import os
from datetime import date

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def grab(page, name):
    s = open(os.path.join(ROOT, 'tools', page + '.html'), encoding='utf-8').read()
    start = s.index('[', s.index(f'const {name} = ['))
    return json.JSONDecoder().raw_decode(s[start:])[0]


# centre of each state (approximate), for carriers whose city has no coordinates in the data
STATES = {
    'AL': (32.8, -86.8), 'AK': (64.0, -152.0), 'AZ': (34.2, -111.7), 'AR': (34.9, -92.4), 'CA': (37.2, -119.5), 'CO': (39.0, -105.5),
    'CT': (41.6, -72.7), 'DE': (39.0, -75.5), 'DC': (38.9, -77.0), 'FL': (28.6, -82.4), 'GA': (32.7, -83.4), 'HI': (20.8, -156.3),
    'ID': (44.4, -114.6), 'IL': (40.0, -89.2), 'IN': (39.9, -86.3), 'IA': (42.1, -93.5), 'KS': (38.5, -98.4), 'KY': (37.5, -85.3),
    'LA': (31.1, -92.0), 'ME': (45.4, -69.2), 'MD': (39.0, -76.8), 'MA': (42.3, -71.8), 'MI': (44.3, -85.4), 'MN': (46.3, -94.3),
    'MS': (32.7, -89.7), 'MO': (38.4, -92.5), 'MT': (47.0, -109.6), 'NE': (41.5, -99.8), 'NV': (39.3, -116.6), 'NH': (43.7, -71.6),
    'NJ': (40.2, -74.7), 'NM': (34.4, -106.1), 'NY': (42.9, -75.5), 'NC': (35.6, -79.4), 'ND': (47.5, -100.5), 'OH': (40.3, -82.8),
    'OK': (35.6, -97.5), 'OR': (43.9, -120.6), 'PA': (40.9, -77.8), 'RI': (41.7, -71.5), 'SC': (33.9, -80.9), 'SD': (44.4, -100.2),
    'TN': (35.9, -86.4), 'TX': (31.5, -99.3), 'UT': (39.3, -111.7), 'VT': (44.1, -72.7), 'VA': (37.5, -78.9), 'WA': (47.4, -120.5),
    'WV': (38.6, -80.6), 'WI': (44.6, -89.9), 'WY': (43.0, -107.6),
}

# centre of each country in the airline list (approximate)
COUNTRIES = {
    'USA': (39.8, -98.6), 'India': (22.0, 79.0), 'Germany': (51.2, 10.4), 'Canada': (56.1, -106.3), 'Korea': (36.5, 127.9),
    'Turkey': (39.0, 35.2), 'China': (35.9, 104.2), 'Mexico': (23.6, -102.6), 'Chile': (-33.5, -70.7), 'Australia': (-25.3, 133.8),
    'Japan': (36.2, 138.3), 'UK': (54.0, -2.5), 'Philippines': (12.9, 121.8), 'Vietnam': (16.0, 107.8), 'UAE': (24.4, 54.4),
    'Netherlands': (52.1, 5.3), 'Spain': (40.4, -3.7), 'Brazil': (-14.2, -51.9), 'Saudi': (23.9, 45.1), 'Thailand': (15.9, 100.99),
    'Indonesia': (-2.5, 118.0), 'Ireland': (53.4, -8.2), 'Malaysia': (4.2, 102.0), 'Hungary': (47.2, 19.5), 'France': (46.2, 2.2),
    'Sweden': (60.1, 18.6), 'Norway': (60.5, 8.5), 'Finland': (61.9, 25.7), 'Italy': (41.9, 12.6), 'Poland': (51.9, 19.1),
    'Portugal': (39.4, -8.2), 'Greece': (39.1, 21.8), 'Iceland': (64.96, -19.0), 'Switzerland': (46.8, 8.2), 'Austria': (47.5, 14.6),
    'Kazakhstan': (48.0, 66.9), 'Panama': (8.5, -80.8), 'Colombia': (4.6, -74.3), 'New Zealand': (-40.9, 174.9), 'Singapore': (1.35, 103.8),
    'Taiwan': (23.7, 121.0), 'Hong Kong': (22.3, 114.2), 'Jordan': (30.6, 36.2), 'Morocco': (31.8, -7.1), 'Ethiopia': (9.1, 40.5),
    'Kenya': (-0.02, 37.9), 'South Africa': (-30.6, 22.9), 'Egypt': (26.8, 30.8),
}


def r(v, d=4):
    return round(v, d) if isinstance(v, (int, float)) else v


def main():
    stations = grab('aero-accessories', 'STATIONS')
    carriers = grab('arrive-logistics', 'SHIPPERS')
    opps = grab('trident-solutions', 'OPPORTUNITIES')
    incumbents = grab('trident-solutions', 'INCUMBENT_MAP')
    airports = grab('skymark-rampmaster', 'AIRPORTS')
    airlines = grab('sky-leasing', 'AIRLINES')

    # cities that already have coordinates in the data (airports and repair stations)
    cities = {}
    for a in airports:
        cities.setdefault((a['city'].lower(), a['state_country']), (a['lat'], a['lng']))
    for s in stations:
        cities.setdefault((s['city'].lower(), s['state']), (s['lat'], s['lng']))

    aa = [{'id': s['id'], 'rank': s['rank'], 'name': s['name'], 'city': s['city'], 'state': s['state'], 'lat': r(s['lat']), 'lng': r(s['lng']),
           'ratings': s['ratings'], 'emp': s['employees'], 'own': s['ownership'], 'fit': s['fit_score']} for s in stations]

    ar = []
    for c in carriers:
        key = (c['hq_city'].lower(), c['hq_state'])
        if key in cities:
            (lat, lng), geo = cities[key], 'city'
        elif c['hq_state'] in STATES:
            (lat, lng), geo = STATES[c['hq_state']], 'state'
        else:
            lat = lng = geo = None
        ar.append({'id': c['id'], 'rank': c['rank'], 'name': c['name'], 'vertical': c['industry'], 'city': c['hq_city'], 'state': c['hq_state'],
                   'region': c['region'], 'rev_m': c['annual_freight_spend_m'], 'lanes': c['lanes_est'], 'tier': c['priority_tier'],
                   'lat': r(lat), 'lng': r(lng), 'geo': geo})

    tr = [{'id': o['id'], 'name': o['name'], 'agency': o['agency'], 'office': o['program_office'].title(), 'vehicle': o['vehicle_type'],
           'value_m': o['value_m'], 'due': o['due_date'], 'incumbent': o['incumbent'], 'role': o['trident_role'], 'fit': o['fit_score'],
           'rec': o['pursuit_recommendation']} for o in opps]
    primes = [{'prime': i['prime'], 'programs': i['stats']['programs'], 'value': i['stats']['shared_value']} for i in incumbents]

    sk = [{'code': a['iata'] or a['faa'], 'name': a['name'], 'city': a['city'], 'state': a['state_country'], 'lat': r(a['lat']), 'lng': r(a['lng']),
           'hub': a['hub_size'], 'region': a['region'], 'ops': a['daily_ops_proxy'], 'fuel_k': a['jet_fuel_gpd_proxy_k'], 'operator': a['operator_type'],
           'fleet_age': a['fleet_age_est'], 'egse': a['egse_signal'], 'score': a['opportunity_score'], 'rec': a['recommendation'],
           'next': a['next_step']} for a in airports]

    sl = []
    for a in airlines:
        lat, lng = COUNTRIES.get(a['country'], (None, None))
        sl.append({'rank': a['rank'], 'name': a['airline'], 'iata': a['iata'], 'country': a['country'], 'region': a['region'], 'fleet': a['total_fleet'],
                   'nb_pct': a['narrowbody_share_pct'], 'sky_ac': a['sky_aircraft_count'], 'expiry': a['next_sky_expiry_iso'],
                   'drift': a['credit_drift'], 'score': a['placement_score'], 'status': a['sky_status'], 'lat': r(lat), 'lng': r(lng),
                   'geo': 'country' if lat is not None else None})

    # the firm itself: AUM, funds, portfolio companies and deals, from data/firm.json (hand-checked, every figure
    # with its source and date; see that file). Unlike the tool records above, these are reported facts.
    firm_path = os.path.join(ROOT, 'data', 'firm.json')
    firm = json.load(open(firm_path, encoding='utf-8')) if os.path.exists(firm_path) else None

    out = {
        'built': date.today().isoformat(),
        'firm': firm,
        'note': 'Built by scripts/build_data.py. firm: reported facts with sources (data/firm.json). aa..sl: the five tool pages, illustrative model data; see each tool\'s Method.',
        'aa': aa, 'ar': ar, 'tr': tr, 'tr_primes': primes, 'sk': sk, 'sl': sl,
    }
    os.makedirs(os.path.join(ROOT, 'data'), exist_ok=True)
    path = os.path.join(ROOT, 'data', 'atl.json')
    with open(path, 'w', encoding='utf-8') as f:
        json.dump(out, f, ensure_ascii=False, separators=(',', ':'))
    print(f'wrote {path}: {len(aa)} targets, {len(ar)} carriers, {len(tr)} opportunities, {len(sk)} airports, {len(sl)} airlines,',
          f'{os.path.getsize(path) // 1024} KB')

    # the Ask backend (backend/, its own Vercel project) answers from its own copy of the same file
    os.makedirs(os.path.join(ROOT, 'backend'), exist_ok=True)
    copy = os.path.join(ROOT, 'backend', 'atl.json')
    with open(copy, 'w', encoding='utf-8') as f:
        json.dump(out, f, ensure_ascii=False, separators=(',', ':'))
    print(f'wrote {copy}')

    # the shell (app.html, agent.html): the dataset manifest, the role catalogue and one prepared answer per role,
    # every figure counted from the records above or read from data/firm.json
    write_json('data/manifest.json', build_manifest(out, firm))
    catalog = build_catalog(out, firm)
    write_json('data/agent/catalog.json', catalog, pretty=True)
    write_json('data/agent/prepared.json', build_prepared(out, firm, catalog), pretty=True)


# ── the shell's data: manifest, role catalogue, prepared answers ─────────────────────────────────────────────────────
# Nothing here is invented: counts and top lists come from the tool records (sample data, as of the tools' Apr 2026
# build), and firm figures come from data/firm.json (reported, each with its source and date).

TOOLS_AS_OF = '2026-04'   # the five tool pages' data build (each tool's Method says so)
TOOLS = [  # id, company, tool page, what one record is, plural, the records' key in atl.json
    ('aa', 'Aero Accessories', 'aero-accessories', 'repair station', 'Repair-station targets', 'aa'),
    ('ar', 'Arrive Logistics', 'arrive-logistics', 'carrier', 'Carrier accounts', 'ar'),
    ('tr', 'Trident Solutions', 'trident-solutions', 'opportunity', 'Federal opportunities', 'tr'),
    ('sk', 'SkyMark + Rampmaster', 'skymark-rampmaster', 'airport', 'Airport fueling territory', 'sk'),
    ('sl', 'SKY Leasing', 'sky-leasing', 'airline', 'Airline placements', 'sl'),
]
MON = ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec']


def write_json(rel, obj, pretty=False):
    path = os.path.join(ROOT, rel)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, 'w', encoding='utf-8') as f:
        json.dump(obj, f, ensure_ascii=False, indent=1 if pretty else None, separators=None if pretty else (',', ':'))
        f.write('\n')
    print(f'wrote {path}')


def day(iso):
    """'2026-11-23' → 'Nov 23, 2026'; '2026-04' → 'Apr 2026'."""
    if not iso:
        return ''
    bits = str(iso).split('-')
    if len(bits) == 2:
        return f'{MON[int(bits[1]) - 1]} {bits[0]}'
    return f'{MON[int(bits[1]) - 1]} {int(bits[2])}, {bits[0]}'


def money(usd):
    if usd is None:
        return 'not disclosed'
    if usd >= 1e9:
        return f'${usd / 1e9:.2f}B'
    return f'${usd / 1e6:,.0f}M'


def portco(firm, name):
    return next((p for p in (firm or {}).get('portcos', []) if p['name'] == name), None)


def tool_stats(out):
    """The few counts each company page and role home shows, per tool. Every value is a count or sum of sample records."""
    aa, ar, tr, sk, sl = out['aa'], out['ar'], out['tr'], out['sk'], out['sl']
    top = lambda rows, key, n=3: sorted(rows, key=lambda x: -(x.get(key) or 0))[:n]
    return {
        'aa': {'rows': len(aa), 'kpis': [
            ('Repair-station targets', f'{len(aa)}', 'Independent Part 145 stations'),
            ('Fit 80 or higher', f'{sum(1 for x in aa if x["fit"] >= 80)}', 'Of the targets scored'),
            ('States covered', f'{len({x["state"] for x in aa})}', 'Where the targets are')],
            'top': [{'name': x['name'], 'where': f'{x["city"]}, {x["state"]}', 'score': x['fit'], 'unit': 'fit'} for x in top(aa, 'fit')]},
        'ar': {'rows': len(ar), 'kpis': [
            ('Carriers screened', f'{len(ar)}', 'Active US for-hire carriers'),
            ('Tier 1 carriers', f'{sum(1 for x in ar if x["tier"] == "Tier 1")}', 'Highest priority'),
            ('Fleet revenue, est.', f'${sum(x["rev_m"] for x in ar) / 1000:,.1f}B', 'Trucks × $200K, not reported')],
            'top': [{'name': x['name'], 'where': f'{x["vertical"]} · {x["city"]}, {x["state"]}', 'score': f'${x["rev_m"]:,.0f}M est.', 'unit': 'est. revenue'} for x in top(ar, 'rev_m')]},
        'tr': {'rows': len(tr), 'kpis': [
            ('Federal opportunities', f'{len(tr)}', 'Posted in the 180 days to Apr 2026'),
            ('Recommended to team', f'{sum(1 for x in tr if x["rec"] == "Team")}', 'The rest are no-go'),
            ('Value screened', f'${sum(x["value_m"] for x in tr) / 1000:,.1f}B', 'All opportunities')],
            'top': [{'name': x['name'], 'where': f'{x["agency"]} · {x["vehicle"]}', 'score': x['fit'], 'unit': 'fit'} for x in top([x for x in tr if x['rec'] == 'Team'] or tr, 'fit')]},
        'sk': {'rows': len(sk), 'kpis': [
            ('Airports scored', f'{len(sk)}', 'US commercial and cargo airports'),
            ('Pursue now', f'{sum(1 for x in sk if x["rec"].startswith("Pursue"))}', 'Highest opportunity score'),
            ('Committed to electric equipment', f'{sum(1 for x in sk if x["egse"] == "Committed")}', 'Ground-equipment signal')],
            'top': [{'name': x['name'], 'where': f'{x["code"]} · {x["city"]}, {x["state"]}', 'score': x['score'], 'unit': 'score'} for x in top(sk, 'score')]},
        'sl': {'rows': len(sl), 'kpis': [
            ('Airlines scored', f'{len(sl)}', 'For aircraft placement'),
            ('Current lessees', f'{sum(1 for x in sl if x["status"] == "Current")}', 'Airlines flying SKY aircraft'),
            ('Credit on watch', f'{sum(1 for x in sl if x["drift"] in ("Watch", "Concern"))}', 'Watch or concern')],
            'top': [{'name': x['name'], 'where': f'{x["country"]} · fleet {x["fleet"]}', 'score': x['score'], 'unit': 'score'} for x in top(sl, 'score')]},
    }


def build_manifest(out, firm):
    """data/manifest.json: what the shell reads, with its as-of date and kind (reported or sample)."""
    def size(rel):
        p = os.path.join(ROOT, rel)
        return os.path.getsize(p) if os.path.exists(p) else None
    f = firm or {}
    return {
        'generated': out['built'],
        'as_of': f.get('as_of'),
        'firm': {'name': (f.get('firm') or {}).get('name', 'ATL Partners'), 'as_of': f.get('as_of'), 'kind': 'reported',
                 'portcos': len(f.get('portcos', [])), 'deals': len(f.get('deals', [])), 'funds': len(f.get('funds', [])),
                 'aum': f.get('aum'), 'sources': (f.get('firm') or {}).get('sources', [])},
        'datasets': [
            {'file': 'firm.json', 'name': 'firm', 'label': 'ATL firm facts', 'kind': 'reported', 'as_of': f.get('as_of'),
             'rows': len(f.get('portcos', [])) + len(f.get('deals', [])), 'bytes': size('data/firm.json'),
             'source': 'ATL Partners news releases and Form ADV; every figure carries its own source link',
             'note': 'Assets under management, funds, portfolio companies, add-ons and deals.'},
            {'file': 'atl.json', 'name': 'atl', 'label': 'ATL tool data', 'kind': 'sample', 'as_of': TOOLS_AS_OF,
             'rows': sum(len(out[k]) for k in ('aa', 'ar', 'tr', 'sk', 'sl')), 'bytes': size('data/atl.json'),
             'source': 'The five tool pages, built Apr 2026', 'note': 'Illustrative model data; see each tool for its method.'},
        ],
        'tools': [{'id': i, 'company': co, 'file': f'tools/{page}.html', 'label': label, 'record': rec, 'rows': len(out[key]),
                   'kind': 'sample', 'as_of': TOOLS_AS_OF} for i, co, page, rec, label, key in TOOLS],
    }


FIRM_ROLES = [  # id, label, label_a, dept, level, style, desc
    ('atl-managing-partner', 'Managing partner', 'the managing partner', 'Partners', 'firm_leadership', 'brief',
     'Runs the firm and the investment committee. Sees every company, the funds and the deal record.'),
    ('atl-partner', 'Partner', 'a partner', 'Partners', 'firm_leadership', 'brief',
     'Leads deals and sits on portfolio boards. Sees every company and the deal record.'),
    ('atl-operating-partner', 'Operating partner', 'an operating partner', 'Portfolio operations', 'firm_team', 'operator',
     'Works with company teams on growth. Sees the five company tools.'),
    ('atl-associate', 'Associate', 'an associate', 'Deal team', 'firm_team', 'analyst',
     'Screens new platforms and add-ons. Sees the deal record and the target screens.'),
    ('atl-investor-relations', 'Investor relations', 'investor relations', 'Finance and investors', 'firm_team', 'desk',
     'Answers investors. Sees the reported firm facts: funds, assets and deals.'),
]
CO_ROLES = {  # company: [(suffix, label, label_a, dept, level, style, desc)]
    'aa': [('ceo', 'CEO', 'the CEO', 'Leadership', 'co_leadership', 'brief', 'Runs Aero Accessories and its add-on program.'),
           ('bd', 'Business development', 'business development', 'Sales', 'co_office', 'desk', 'Works the repair-station target list.'),
           ('technician', 'Repair technician', 'a repair technician', 'Shop floor', 'co_field', 'field', 'Repairs components on the shop floor.')],
    'ar': [('ceo', 'CEO', 'the CEO', 'Leadership', 'co_leadership', 'brief', 'Runs Arrive Logistics.'),
           ('sales', 'Carrier sales', 'carrier sales', 'Sales', 'co_office', 'desk', 'Works the carrier target list.'),
           ('ae', 'Account executive', 'an account executive', 'Field sales', 'co_field', 'field', 'Visits carriers on the road.')],
    'tr': [('ceo', 'CEO', 'the CEO', 'Leadership', 'co_leadership', 'brief', 'Runs Trident Solutions.'),
           ('capture', 'Capture manager', 'a capture manager', 'Business development', 'co_office', 'desk', 'Decides which federal bids to chase.'),
           ('engineer', 'Program engineer', 'a program engineer', 'Programs', 'co_field', 'field', 'Delivers on contract sites.')],
    'sk': [('ceo', 'CEO', 'the CEO', 'Leadership', 'co_leadership', 'brief', 'Runs SkyMark + Rampmaster.'),
           ('sales', 'Inside sales', 'inside sales', 'Sales', 'co_office', 'desk', 'Works the airport list.'),
           ('tech', 'Field service technician', 'a field service technician', 'Field service', 'co_field', 'field', 'Services refuelers and ground equipment at airports.')],
    'sl': [('ceo', 'CEO', 'the CEO', 'Leadership', 'co_leadership', 'brief', 'Runs SKY Leasing.'),
           ('marketing', 'Aircraft marketing', 'aircraft marketing', 'Marketing', 'co_office', 'desk', 'Places aircraft with airlines.'),
           ('techrep', 'Technical representative', 'a technical representative', 'Technical', 'co_field', 'field', 'Inspects aircraft at lease return.')],
}
CO_DEPTS = {k: list(dict.fromkeys(r[3] for r in v)) for k, v in CO_ROLES.items()}


def build_catalog(out, firm):
    """data/agent/catalog.json in Broad Sky OS's shape: orgs, roles (with apps, home and signature), app names."""
    f = firm or {}
    st = tool_stats(out)
    deals = sorted(f.get('deals', []), key=lambda d: d.get('date') or '', reverse=True)
    aum = f.get('aum') or {}
    apps = {'firm': {'category': 'Firm record', 'what': "ATL's reported facts: assets, funds, companies and deals, each with its source."}}
    for i, co, page, rec, label, key in TOOLS:
        apps[f'{i}_tool'] = {'category': 'Tool', 'what': f'{label} from the {co} tool. Sample data, Apr 2026.'}
    tool_name = {f'{i}_tool': {'name': label, 'mono': i.upper()} for i, co, page, rec, label, key in TOOLS}
    app_names = {'atl': {'firm': {'name': 'Firm record', 'mono': 'AT'}, **tool_name}}
    for i, *_ in TOOLS:
        app_names[i] = {'firm': {'name': 'Firm record', 'mono': 'AT'}, f'{i}_tool': tool_name[f'{i}_tool']}

    def app(aid, read):
        sets = ({'portcos': ('Companies', len(f.get('portcos', []))), 'deals': ('Deals', len(f.get('deals', [])))} if aid == 'firm'
                else {'records': ('Records', st[aid[:2]]['rows'])})
        return {'id': aid, 'read': read, 'sets': [{'id': k, 'label': v[0], 'count': v[1]} for k, v in sets.items()], 'wont': []}

    orgs = [{'id': 'atl', 'co': None, 'name': 'ATL Partners',
             'sells': 'Private-equity firm investing in commercial aerospace, national security, transportation and logistics.',
             'lines': [x['name'] for x in f.get('funds', [])], 'depts': list(dict.fromkeys(r[3] for r in FIRM_ROLES)), 'portal': 'app.html'}]
    for i, co, *_ in TOOLS:
        p = portco(f, co) or {}
        orgs.append({'id': i, 'co': i, 'name': co, 'sells': p.get('what', ''), 'lines': [], 'depts': CO_DEPTS[i], 'portal': f'app.html#/{i}/overview'})

    def row(d):
        return {'time': day(d['date']).rsplit(',', 1)[0] if d.get('date') else '—', 'title': d['company'],
                'where': f"{d['type']} · {d['counterparty']}" if d.get('counterparty') else d['type'],
                'prompt': f"Tell me about {d['company']} ({d['type']})."}

    roles = []
    for rid, label, label_a, dept, level, style, desc in FIRM_ROLES:
        lead_deal = deals[0] if deals else None
        if rid in ('atl-managing-partner', 'atl-partner', 'atl-investor-relations'):
            kpis = [{'label': 'Regulatory AUM', 'value': money(aum.get('value_usd')), 'sub': f"Form ADV · {day(aum.get('as_of'))}", 'modeled': False},
                    {'label': 'Portfolio companies', 'value': str(len(f.get('portcos', []))), 'sub': 'On file, current and realized', 'modeled': False},
                    {'label': 'Deals on file', 'value': str(len(deals)), 'sub': f"Latest {day(lead_deal['date'])}" if lead_deal else '', 'modeled': False}]
            lead = (f"ATL reports {money(aum.get('value_usd'))} in regulatory assets (Form ADV, {day(aum.get('as_of'))}). "
                    + (f"Latest deal: {lead_deal['company']}, {lead_deal['type']}, {day(lead_deal['date'])}." if lead_deal else ''))
            home = {'title': 'At a glance', 'lead': lead, 'kpis': kpis, 'list_title': 'Latest deals', 'list': [row(d) for d in deals[:4]]}
            fapps = [app('firm', ['All reported firm facts'])] + ([] if rid == 'atl-investor-relations' else [app(f'{i}_tool', [f'The {co} tool']) for i, co, *_ in TOOLS])
            chips = ['Latest deals', 'Funds on file', 'Add-ons this year'] if rid != 'atl-investor-relations' else ['Funds on file', 'Assets under management', 'Latest deals']
            sig_q = 'What did ATL do most recently?'
        else:
            per = [(co, st[i]['rows'], label_) for i, co, page, rec, label_, key in TOOLS]
            kpis = [{'label': lbl, 'value': str(n), 'sub': co, 'modeled': True, 'basis': 'sample'} for co, n, lbl in per[:3]]
            lead = f"The five company tools hold {sum(n for _, n, _ in per):,} sample records, built Apr 2026."
            home = {'title': 'At a glance', 'lead': lead, 'kpis': kpis, 'list_title': 'Company tools',
                    'list': [{'time': f'{n}', 'title': co, 'where': lbl, 'prompt': f'Open the {co} tool.'} for co, n, lbl in per]}
            fapps = ([app('firm', ['All reported firm facts'])] if rid == 'atl-associate' else []) + [app(f'{i}_tool', [f'The {co} tool']) for i, co, *_ in TOOLS]
            chips = ['Best targets across the tools', 'Add-ons this year', 'Latest deals'] if rid == 'atl-associate' else ['Best targets across the tools', 'What each tool covers']
            sig_q = 'Which records score highest across the tools?'
        roles.append({'id': rid, 'org': 'atl', 'label': label, 'label_a': label_a, 'dept': dept, 'level': level, 'style': style, 'desc': desc,
                      'chips': chips, 'actions': ['Draft a note to the team'], 'action_chips': [], 'apps': fapps, 'home': home,
                      'key_app': fapps[0]['id'], 'numbers_text': 'Reported firm facts' if fapps[0]['id'] == 'firm' else 'Tool sample data',
                      'placeholder': 'Ask about the portfolio, the funds or a deal', 'public': [],
                      'signature': {'question': sig_q, 'data': ['data/firm.json' if fapps[0]['id'] == 'firm' else 'data/atl.json'], 'source': 'records'},
                      'unavailable': []})

    for i, co, page, rec, label, key in TOOLS:
        recs = rec[:-1] + 'ies' if rec.endswith('y') else rec + 's'   # opportunity -> opportunities
        s, p = st[i], portco(f, co) or {}
        adds = p.get('add_ons', [])
        for suf, rl, rla, dept, level, style, desc in CO_ROLES[i]:
            kpis = [{'label': a, 'value': b, 'sub': c, 'modeled': True, 'basis': 'sample'} for a, b, c in s['kpis']]
            if level == 'co_leadership':
                kpis = kpis[:2] + [{'label': 'Add-ons with ATL', 'value': str(len(adds)), 'sub': f"Since {day(p.get('invested'))}" if p.get('invested') else 'Reported', 'modeled': False}]
            lead = (f"{co} has been with ATL since {day(p.get('invested'))}; status: {p.get('status', 'not on file')}." if level == 'co_leadership'
                    else f"{s['rows']} {recs if s['rows'] != 1 else rec} in the {co} tool (sample data, Apr 2026).")
            lst = [{'time': f'#{n + 1}', 'title': t['name'], 'where': f"{t['where']} · {t['unit']} {t['score']}", 'prompt': f"Tell me about {t['name'].rstrip('.')}."} for n, t in enumerate(s['top'])]
            ap = [app(f'{i}_tool', [f'The {co} tool'])] + ([app('firm', [f'ATL facts on {co}'])] if level == 'co_leadership' else [])
            field = style == 'field'
            roles.append({'id': f'{i}-{suf}', 'org': i, 'label': rl, 'label_a': rla, 'dept': dept, 'level': level, 'style': style, 'desc': desc,
                          'chips': [f'Top {recs}', f'What the {co} tool covers'] + (['Add-ons with ATL'] if level == 'co_leadership' else []),
                          'actions': ['Draft a note to the team'],
                          'action_chips': [{'label': 'Draft a note', 'prompt': 'Draft a note to the team.'}] if field else [],
                          'apps': ap, 'home': {'title': 'At a glance', 'lead': lead, 'kpis': kpis, 'list_title': f'Top {recs} · sample data', 'list': lst},
                          'key_app': f'{i}_tool', 'numbers_text': 'None' if field else 'Tool sample data',
                          'placeholder': f'Ask about {co}', 'public': [],
                          'signature': {'question': f'Which {recs} score highest?', 'data': ['data/atl.json'], 'source': 'records'},
                          'unavailable': []})

    return {
        'version': 1,
        'actions': {'draft_note': 'Draft a note to the team'},
        'app_names': app_names, 'apps': apps, 'orgs': orgs, 'public_tools': {},
        'roles': roles,
        'sandbox_line': "Sandbox: example roles. Firm figures are ATL's reported facts; tool figures are sample data. No company systems are connected.",
        'start_labels': {'atl-managing-partner': 'Managing partner', 'aa-ceo': 'Aero Accessories CEO', 'sk-tech': 'Field service technician'},
        'start_roles': ['sk-tech', 'aa-ceo', 'atl-managing-partner'],
        'styles': {'analyst': 'Full numbers, sourced', 'brief': 'Three lines, one action', 'desk': 'Short, with drafts', 'field': 'Under 30 seconds', 'operator': 'Status, risks, next'},
    }


def build_prepared(out, firm, catalog):
    """data/agent/prepared.json: one short answer per role to its signature question, from the same data."""
    f = firm or {}
    st = tool_stats(out)
    deals = sorted(f.get('deals', []), key=lambda d: d.get('date') or '', reverse=True)
    roles = {}
    for r in catalog['roles']:
        q = r['signature']['question']
        if r['org'] == 'atl' and r['signature']['data'][0] == 'data/firm.json':
            lines = [f"{d['company']}: {d['type']}, {day(d['date'])}" for d in deals[:3]]
            text = 'The three latest deals on file: ' + '; '.join(lines) + '. Sources: ATL news releases.'
            as_of = f.get('as_of')
        elif r['org'] == 'atl':
            best = [f"{co}: {st[i]['top'][0]['name']}" for i, co, *_ in TOOLS]
            text = 'Top record in each tool (sample data, Apr 2026): ' + '; '.join(best) + '.'
            as_of = TOOLS_AS_OF
        else:
            i = r['org']; co = next(t[1] for t in TOOLS if t[0] == i)
            top = st[i]['top']
            text = (f"Top three in the {co} tool (sample data, Apr 2026): "
                    + '; '.join(f"{t['name']} ({t['unit']} {t['score']})" for t in top) + '.')
            as_of = TOOLS_AS_OF
        roles[r['id']] = {'question': q, 'text': text, 'cards': [], 'as_of': as_of}
    return {'version': 1, 'base_date': f.get('as_of'), 'note': 'Built by scripts/build_data.py from data/firm.json and the tool records.', 'roles': roles}


if __name__ == '__main__':
    main()
