"""Builds data/atl.json: the five tools' records in one file, for the hub's Home, globe, search and Ask.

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


if __name__ == '__main__':
    main()
