"""Roles, scoping, drafts and pictures (backend/workspace.py), through /chat as the agent page calls it."""
import json
import os

import pytest

import workspace as W
from conftest import agent_body, ask, backend, events, kinds, text_turn, tool_turn, tools_turn

CATALOG = os.path.join(os.path.dirname(__file__), '..', '..', 'data', 'agent', 'catalog.json')


# ── the role table matches the agent page's catalogue ───────────────────────
@pytest.mark.skipif(not os.path.exists(CATALOG), reason='data/agent/catalog.json is not in this checkout')
def test_roles_match_the_page_catalogue():
    with open(CATALOG, encoding='utf-8') as f:
        cat = json.load(f)
    page = {r['id']: r for r in cat['roles']}
    assert set(page) == set(W.ROLES), 'role ids differ between data/agent/catalog.json and backend/workspace.py'
    for rid, r in page.items():
        mine = W.ROLES[rid]
        assert (r['org'], r['level'], r['style'], r['label_a']) == (mine['org'], mine['level'], mine['style'], mine['label_a']), rid
        assert {a['id'] for a in r['apps']} == set(mine['apps']), rid
    assert set(cat['apps']) == set(W.APP_NAMES)
    for org, apps in cat['app_names'].items():   # the names the page shows are the names the agent says
        for app, meta in apps.items():
            assert meta['name'] == W.APP_NAMES[app], (org, app)
    assert set(cat['styles']) == set(W.STYLES)


# ── clean() ─────────────────────────────────────────────────────────────────
def test_clean_keeps_only_the_roles_own_apps():
    ws = W.clean({'role': ' AA-CEO ', 'connected': ['firm', 'sk_tool', 'aa_tool', 'aa_tool', 7, 'x' * 40]})
    assert ws == {'role': 'aa-ceo', 'connected': ['aa_tool', 'firm']}
    assert W.clean(None) is None
    assert W.clean({'role': 'sk-tech'}) == {'role': 'sk-tech', 'connected': []}
    for bad in ({'role': 'aa-janitor'}, {'role': 7}, {'role': 'a'}, 'aa-ceo'):
        with pytest.raises(W.WorkspaceError):
            W.clean(bad)


# ── which tools each role gets ──────────────────────────────────────────────
def names(ws):
    return [t['name'] for t in W.tool_defs(ws)]


def ds_enum(ws):
    return next(t for t in W.tool_defs(ws) if t['name'] == 'query_portfolio')['input_schema']['properties']['dataset']['enum']


def test_firm_leadership_reads_everything():
    ws = W.clean({'role': 'atl-managing-partner', 'connected': list(W.ROLES['atl-managing-partner']['apps'])})
    assert names(ws) == ['firm_facts', 'query_portfolio', 'show_view', 'query_public_data', 'draft_note']
    assert ds_enum(ws) == ['aa', 'ar', 'tr', 'tr_primes', 'sk', 'sl']


def test_investor_relations_reads_only_the_firm_record():
    assert names(W.clean({'role': 'atl-investor-relations'})) == ['firm_facts', 'query_public_data', 'draft_note']


def test_company_roles_read_only_their_own_tool():
    assert names(W.clean({'role': 'aa-technician'})) == ['query_portfolio', 'show_view', 'query_public_data', 'draft_note']
    assert ds_enum(W.clean({'role': 'aa-technician'})) == ['aa']
    assert ds_enum(W.clean({'role': 'tr-capture'})) == ['tr', 'tr_primes']
    assert names(W.clean({'role': 'sl-ceo'}))[0] == 'firm_facts'   # company CEOs also see the firm record (catalogue)


def test_portal_without_a_role_reads_firm_wide_without_drafts():
    assert names(None) == ['firm_facts', 'query_portfolio', 'show_view', 'query_public_data']


# ── scoping through /chat ───────────────────────────────────────────────────
def test_agent_request_uses_the_roles_tools_and_prompt(client, fake):
    f = fake(text_turn('Ok.'))
    ev = events(ask(client, agent_body('aa-bd')))
    assert ev[-1]['type'] == 'done'
    req = f.calls[0]
    assert [t['name'] for t in req['tools']] == ['query_portfolio', 'show_view', 'query_public_data', 'draft_note']
    sys0, sys1 = req['system'][0]['text'], req['system'][1]['text']
    assert 'company agent for business development at Aero Accessories' in sys0
    assert "That's outside your access as business development." in sys0
    assert 'Aero Accessories target screen' in sys0 and 'SkyMark + Rampmaster airports' not in sys0   # only its own digest
    assert 'Connected apps: Repair-station targets.' in sys1


def test_another_companys_data_is_outside_access(client, fake):
    f = fake(tool_turn('t1', 'query_portfolio', {'dataset': 'sk', 'limit': 3}), text_turn("That's outside your access as business development."))
    ev = events(ask(client, agent_body('aa-bd')))
    res = f.calls[1]['messages'][-1]['content'][0]
    assert res['is_error'] is True and "outside your access as business development" in res['content']
    assert 'sources' not in kinds(ev)   # nothing was read


def test_a_tool_the_role_was_not_given_is_refused(client, fake):
    f = fake(tool_turn('t1', 'firm_facts', {'topic': 'aum'}), text_turn('Not available to this role.'))
    events(ask(client, agent_body('aa-technician', 'What is ATL AUM?')))
    res = f.calls[1]['messages'][-1]['content'][0]
    assert res['is_error'] is True and 'outside your access as a repair technician' in res['content']


def test_a_disconnected_app_asks_to_connect(client, fake):
    f = fake(tool_turn('t1', 'query_portfolio', {'dataset': 'aa', 'limit': 3}), text_turn('Connect it first.'))
    events(ask(client, agent_body('aa-ceo', connected=['firm'])))
    res = f.calls[1]['messages'][-1]['content'][0]
    assert 'is_error' not in res and res['content'].startswith('Repair-station targets is not connected.')
    assert 'Not connected: Repair-station targets' in f.calls[0]['system'][1]['text']


def test_firm_facts_are_numbered_dated_sources(client, fake):
    f = fake(tool_turn('t1', 'firm_facts', {'topic': 'aum'}), text_turn('ATL reports $1.57B in regulatory AUM as of Sep 30, 2025 [1].'))
    ev = events(ask(client, agent_body('atl-investor-relations', 'What is ATL AUM?')))
    src = next(e for e in ev if e['type'] == 'sources')['sources']
    assert src[0]['kind'] == 'filing' and src[0]['publisher'] == 'SEC Form ADV' and src[0]['date']
    res = f.calls[1]['messages'][-1]['content'][0]['content']
    assert '[1] Regulatory assets under management: $1.57B' in res


def test_field_roles_answer_with_low_effort(client, fake):
    f = fake(text_turn('Ok.'))
    events(ask(client, agent_body('sk-tech')))
    assert f.calls[0]['output_config'] == {'effort': 'low'}
    assert 'Under 30 seconds' in f.calls[0]['system'][0]['text']


# ── drafts ──────────────────────────────────────────────────────────────────
def test_draft_note_is_a_card_and_never_sent(client, fake):
    addr = 'pat' + chr(64) + 'example.com'   # built at run time: the repository holds no email addresses
    args = {'to': addr + ' and the BD team', 'subject': 'Top targets', 'message': 'Call 305-555-0123 about the top three stations.'}
    f = fake(tool_turn('t1', 'draft_note', args), text_turn('Drafted a note for you to approve; nothing was sent.'))
    ev = events(ask(client, agent_body('aa-bd')))
    assert kinds(ev) == ['meta', 'status', 'card', 'text', 'done']
    c = ev[2]
    assert c['kind'] == 'action_draft' and c['status'] == 'draft' and c['id'].startswith('ad-')
    assert c['action'] == 'draft_note' and c['app'] == 'aa_tool' and c['app_name'] == 'Team note' and c['title'] == 'Top targets'
    blob = json.dumps(c)
    assert '@' not in blob and '555' not in blob and '(address withheld)' in blob and '(number withheld)' in blob
    assert [x['label'] for x in c['fields']] == ['To', 'Subject', 'Message']
    res = f.calls[1]['messages'][-1]['content'][0]['content']
    assert 'not sent' in res


def test_at_most_three_drafts_per_answer(client, fake):
    uses = [(f't{i}', 'draft_note', {'subject': f'Note {i}', 'message': 'Hello.'}) for i in range(4)]
    f = fake(tools_turn(*uses), text_turn('Three drafts.'))
    ev = events(ask(client, agent_body('atl-partner')))
    assert sum(1 for e in ev if e['type'] == 'card') == 3
    assert f.calls[1]['messages'][-1]['content'][3]['is_error'] is True


def test_the_portal_has_no_drafts(client, fake):
    f = fake(tool_turn('t1', 'draft_note', {'subject': 's', 'message': 'm'}), text_turn('No drafts here.'))
    ev = events(ask(client))
    assert 'card' not in kinds(ev)
    assert f.calls[1]['messages'][-1]['content'][0]['is_error'] is True


# ── pictures ────────────────────────────────────────────────────────────────
def test_show_view_draws_ranked_bars_and_a_map(client, fake):
    args = {'dataset': 'sk', 'metric': 'score', 'limit': 5, 'on_map': True}
    f = fake(tool_turn('t1', 'show_view', args), text_turn('Logan and Denver lead [1].'))
    ev = events(ask(client, agent_body('sk-ceo')))
    assert kinds(ev) == ['meta', 'status', 'card', 'card', 'sources', 'text', 'done']
    bars, mc = ev[2], ev[3]
    assert bars['kind'] == 'ranked_bars' and bars['basis'] == 'sample' and bars['as_of'] == 'April 2026' and bars['est'] is False
    assert bars['data']['unit'] == 'pts' and len(bars['data']['bars']) == 5
    vals = [b['value'] for b in bars['data']['bars']]
    assert vals == sorted(vals, reverse=True)
    assert all(set(b) <= {'ref', 'label', 'value', 'sub', 'basis'} for b in bars['data']['bars'])
    assert mc['kind'] == 'map_command' and 1 <= len(mc['cmd']['steps']) <= 12
    st = mc['cmd']['steps'][0]
    assert {'lat', 'lon', 'label', 'kind'} <= set(st) and len(st['label']) < 60
    assert ev[4]['sources'][0]['kind'] == 'sandbox'
    assert 'Drawn on screen [1]' in f.calls[1]['messages'][-1]['content'][0]['content']


def test_estimates_carry_the_est_mark():
    ws = W.clean({'role': 'ar-ceo', 'connected': ['ar_tool', 'firm']})
    text, err, cards = W.run_tool('show_view', {'dataset': 'ar', 'metric': 'rev_m', 'limit': 3}, ws, backend.Sources())
    assert not err and cards[0]['est'] is True and all(b['basis'] == 'est' for b in cards[0]['data']['bars'])
    assert cards[0]['data']['unit'] == '$M'


def test_show_view_rejects_unknown_metric_and_other_datasets():
    ws = W.clean({'role': 'aa-ceo', 'connected': ['aa_tool', 'firm']})
    text, err, _ = W.run_tool('show_view', {'dataset': 'aa', 'metric': 'name'}, ws, backend.Sources())
    assert err and 'metric must be one of' in text
    text, err, _ = W.run_tool('show_view', {'dataset': 'sl', 'metric': 'score'}, ws, backend.Sources())
    assert err and 'outside your access as the CEO' in text
