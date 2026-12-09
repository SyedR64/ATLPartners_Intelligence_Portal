"""The data layer (backend/portfolio.py): the query engine over the five tool datasets and the reported firm facts."""
import re

import pytest

import portfolio as P


def q(**args):
    return P.query_portfolio(args)


# ── query engine (sample data) ──────────────────────────────────────────────
def test_query_filter_sort_limit():
    out = q(dataset='sk', where=[{'field': 'hub', 'op': 'eq', 'value': 'large hub'}, {'field': 'egse', 'op': 'eq', 'value': 'Committed'}],
            sort={'field': 'fuel_k', 'order': 'desc'}, limit=5, fields=['code', 'fuel_k', 'hub', 'egse'])
    rows = out['rows']
    assert out['returned'] == len(rows) <= 5 and out['matches'] >= len(rows)
    assert all(r['hub'] == 'Large Hub' and r['egse'] == 'Committed' for r in rows)
    assert [r['fuel_k'] for r in rows] == sorted([r['fuel_k'] for r in rows], reverse=True)
    assert set(rows[0]) == {'code', 'fuel_k', 'hub', 'egse'}


def test_query_matches_count_the_data():
    d = P.data()
    assert q(dataset='tr', where=[{'field': 'rec', 'op': 'eq', 'value': 'Team'}], limit=0)['matches'] == sum(r['rec'] == 'Team' for r in d['tr'])
    assert q(dataset='ar', where=[{'field': 'rev_m', 'op': 'gte', 'value': 1000}], limit=0)['matches'] == sum(r['rev_m'] >= 1000 for r in d['ar'])
    assert q(dataset='aa', limit=0)['matches'] == len(d['aa'])


def test_query_list_field_dates_in_and_search():
    out = q(dataset='aa', where=[{'field': 'ratings', 'op': 'contains', 'value': 'D'}], limit=50)
    assert out['rows'] and all('D' in r['ratings'] for r in out['rows'])
    out = q(dataset='tr', where=[{'field': 'due', 'op': 'lt', 'value': '2026-01-01'}], sort={'field': 'due', 'order': 'asc'}, limit=50)
    assert out['rows'] and all(r['due'] < '2026-01-01' for r in out['rows'])
    assert [r['due'] for r in out['rows']] == sorted(r['due'] for r in out['rows'])
    out = q(dataset='sl', where=[{'field': 'drift', 'op': 'in', 'value': ['Watch', 'Concern']}], limit=50)
    assert out['rows'] and {r['drift'] for r in out['rows']} <= {'Watch', 'Concern'}
    assert q(dataset='sk', search='logan', limit=3)['rows'][0]['code'] == 'BOS'


def test_query_group_by_with_metric():
    out = q(dataset='ar', group_by='tier', metric='rev_m', limit=0)
    groups = {g['value']: g for g in out['groups']}
    d = P.data()['ar']
    assert groups['Tier 1']['count'] == sum(r['tier'] == 'Tier 1' for r in d)
    assert groups['Tier 1']['rev_m_sum'] == round(sum(r['rev_m'] for r in d if r['tier'] == 'Tier 1'), 2)
    assert out['rows'] == []


def test_query_limit_is_capped():
    assert q(dataset='sk', limit=9999)['returned'] == P.ROWS_MAX
    assert q(dataset='sk', limit='junk')['returned'] == 10


def test_query_respects_the_allowed_datasets():
    with pytest.raises(P.ToolError, match='dataset must be one of: aa'):
        P.query_portfolio({'dataset': 'sk'}, allowed=['aa'])
    assert P.query_portfolio({'dataset': 'aa', 'limit': 1}, allowed=['aa'])['returned'] == 1


@pytest.mark.parametrize('args,needle', [
    ({'dataset': 'nope'}, 'dataset must be one of'),
    ({'dataset': 'aa', 'where': [{'field': 'revenue', 'op': 'eq', 'value': 1}]}, "Unknown where field 'revenue'"),
    ({'dataset': 'aa', 'where': [{'field': 'fit', 'op': 'regex', 'value': '.*'}]}, 'op must be one of'),
    ({'dataset': 'aa', 'where': 'fit > 3'}, 'where must be a list'),
    ({'dataset': 'aa', 'sort': {'field': '__class__'}}, "Unknown sort field '__class__'"),
    ({'dataset': 'aa', 'fields': ['name', 'lat']}, "Unknown output field 'lat'"),
    ({'dataset': 'aa', 'group_by': 'x'}, 'Unknown group_by field'),
    ('dataset=aa', 'must be an object'),
])
def test_query_errors(args, needle):
    with pytest.raises(P.ToolError, match=re.escape(needle)):
        P.query_portfolio(args)


# ── firm facts (reported) ───────────────────────────────────────────────────
def test_aum_fact_carries_its_filing_and_date():
    res = P.firm_facts({'topic': 'aum'})
    [f] = res['facts']
    assert '$1.57B' in f['text'] and 'as of 2025-09-30' in f['text'] and f['as_of'] == '2025-09-30'
    s = f['source']
    assert s['kind'] == 'filing' and s['publisher'] == 'SEC Form ADV' and s['url'].startswith('https://reports.adviserinfo.sec.gov/')
    assert re.fullmatch(r'\d{4}-\d{2}-\d{2}', s['date'])


def test_every_fact_has_a_source():
    for topic in P.FIRM_TOPICS:
        res = P.firm_facts({'topic': topic})
        assert res['facts'], topic
        for f in res['facts']:
            s = f['source']
            assert s['url'].startswith('https://') and s['title'] and s['kind'] in ('firm', 'filing', 'press-release'), (topic, f)
            assert s['date'] == '' or re.fullmatch(r'\d{4}-\d{2}-\d{2}', s['date'])


def test_undisclosed_values_say_so():
    funds = P.firm_facts({'topic': 'funds'})['facts']
    assert any('Fund II' in f['text'] and '$575M' in f['text'] for f in funds)
    assert any('Fund I ' in f['text'] and '$516.8M sold per SEC Form D' in f['text'] for f in funds)
    assert any('Fund III' in f['text'] and 'not a final size' in f['text'] for f in funds)   # sold to date, still raising
    deals = P.firm_facts({'topic': 'deals'})['facts']
    assert len(deals) == len(P.firm()['deals'])
    assert any('value not disclosed' in f['text'] for f in deals)
    assert any('Arrive Logistics' in f['text'] and 'Mubadala' in f['text'] and 'not disclosed' in f['text'] for f in deals)


def test_company_facts_and_unknown_company():
    res = P.firm_facts({'company': 'aero accessories'})
    assert res['topic'] == 'company' and 'Aero Accessories' in res['facts'][0]['text'] and 'AirGroup America' in res['facts'][0]['text']
    with pytest.raises(P.ToolError, match='No reported facts on file'):
        P.firm_facts({'company': 'Acme Rockets'})


def test_firm_digest_names_but_no_figures():
    s = P.firm_digest()
    assert 'Aero Accessories' in s and 'Pilot Freight Services' in s
    assert '$' not in s   # figures only through firm_facts, each with its source


def test_digest_is_scoped_and_has_no_record_ids():
    only_aa = P.digest(datasets=['aa'])
    assert 'Aero Accessories target screen (150 repair stations)' in only_aa
    assert 'Trident' not in only_aa and 'SKY Leasing' not in only_aa
    full = P.digest()
    assert 'Trident Solutions pipeline' in full and not re.search(r'\bOP\d{3}\b', full)
