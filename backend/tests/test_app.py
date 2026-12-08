"""Tests for backend/app.py. The Anthropic client is replaced by a scripted fake: no test reaches the network or needs a key.

Run from backend/:  python -m pytest -q
"""
import json
import os
import sys
from types import SimpleNamespace

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import app as backend   # noqa: E402

import anthropic   # noqa: E402
import httpx2   # noqa: E402
from starlette.testclient import TestClient   # noqa: E402

ORIGIN = 'http://localhost:8790'
FAKE_KEY = 'test-placeholder-not-a-key'


# ── a scripted stand-in for AsyncAnthropic().beta.messages.stream ───────────
def text_turn(*chunks, stop='end_turn'):
    return {'texts': list(chunks), 'content': [SimpleNamespace(type='text', text=''.join(chunks))], 'stop': stop}


def tool_turn(tool_id, args, lead=''):
    content = ([SimpleNamespace(type='text', text=lead)] if lead else []) + \
              [SimpleNamespace(type='tool_use', id=tool_id, name='query_portfolio', input=args)]
    return {'texts': [lead] if lead else [], 'content': content, 'stop': 'tool_use'}


class FakeStream:
    def __init__(self, turn):
        self.turn = turn

    def __aiter__(self):
        return self._events()

    async def _events(self):
        for t in self.turn['texts']:
            yield SimpleNamespace(type='text', text=t)
        if self.turn.get('raise'):
            raise self.turn['raise']

    async def get_final_message(self):
        return SimpleNamespace(content=self.turn['content'], stop_reason=self.turn['stop'])


class FakeManager:
    def __init__(self, turn):
        self.turn = turn

    async def __aenter__(self):
        if isinstance(self.turn, Exception):
            raise self.turn
        return FakeStream(self.turn)

    async def __aexit__(self, *exc):
        return False


class FakeClient:
    def __init__(self, turns):
        self.turns, self.calls = list(turns), []
        self.beta = SimpleNamespace(messages=SimpleNamespace(stream=self._stream))

    def _stream(self, **kw):
        self.calls.append(json.loads(json.dumps(kw, default=lambda o: vars(o))))   # a snapshot: messages grow after the call
        return FakeManager(self.turns.pop(0))


def api_error(cls, status, message='error', etype='api_error'):
    req = httpx2.Request('POST', 'https://api.anthropic.com/v1/messages')
    return cls(message, response=httpx2.Response(status, request=req), body={'type': 'error', 'error': {'type': etype, 'message': message}})


# ── fixtures and helpers ────────────────────────────────────────────────────
@pytest.fixture(autouse=True)
def clean_env(monkeypatch):
    for k in ('ANTHROPIC_API_KEY', 'ATL_MODEL', 'ATL_EFFORT', 'RL_PER_10MIN'):
        monkeypatch.delenv(k, raising=False)
    backend._buckets.clear()
    yield
    backend._buckets.clear()


@pytest.fixture
def client():
    return TestClient(backend.app)


@pytest.fixture
def fake(monkeypatch):
    """Sets a placeholder key and installs a fake Claude; call it with the turns to play."""
    def install(*turns):
        monkeypatch.setenv('ANTHROPIC_API_KEY', FAKE_KEY)
        f = FakeClient(turns)
        monkeypatch.setattr(backend, 'claude_client', lambda: f)
        return f
    return install


def ask(client, body=None, origin=ORIGIN, headers=None):
    h = {**({'Origin': origin} if origin else {}), **(headers or {})}
    return client.post('/chat', json=body if body is not None else {'question': 'Which airports should SkyMark pursue first?'}, headers=h)


def events(resp):
    """The data: events of an SSE body, checking that every non-empty line is a data line or a comment."""
    out = []
    for block in resp.text.split('\n\n'):
        if not block.strip() or block.startswith(':'):
            continue
        assert block.startswith('data: '), block
        out.append(json.loads(block[len('data: '):]))
    return out


# ── /health ─────────────────────────────────────────────────────────────────
def test_health_without_key(client):
    r = client.get('/health')
    assert r.status_code == 200
    assert r.json() == {'ok': True, 'llm': False, 'model': 'claude-opus-5-5'}


def test_health_with_key_and_model(client, monkeypatch):
    monkeypatch.setenv('ANTHROPIC_API_KEY', FAKE_KEY)
    monkeypatch.setenv('ATL_MODEL', 'claude-sonnet-5-5')
    assert client.get('/health').json() == {'ok': True, 'llm': True, 'model': 'claude-sonnet-5-5'}


def test_health_whitespace_key_counts_as_unset(client, monkeypatch):
    monkeypatch.setenv('ANTHROPIC_API_KEY', '  \n')
    assert client.get('/health').json()['llm'] is False


def test_unknown_route_and_method(client):
    assert client.get('/nope').status_code == 404
    r = client.get('/chat')
    assert r.status_code == 405 and r.json()['error'] == 'method_not_allowed'


# ── /chat without a key ─────────────────────────────────────────────────────
def test_chat_without_key_is_503(client):
    r = ask(client)
    assert r.status_code == 503
    body = r.json()
    assert body['error'] == 'no_key' and body['message'].endswith('.')
    assert r.headers['access-control-allow-origin'] == ORIGIN


# ── CORS ────────────────────────────────────────────────────────────────────
@pytest.mark.parametrize('origin', ['https://atlpartners-agent.vercel.app', 'https://atlpartners-desk.vercel.app', 'https://syedr64.github.io', 'http://localhost:8790', 'http://127.0.0.1:8790'])
def test_preflight_allowed(client, origin):
    r = client.options('/chat', headers={'Origin': origin, 'Access-Control-Request-Method': 'POST'})
    assert r.status_code == 204
    assert r.headers['access-control-allow-origin'] == origin
    assert 'POST' in r.headers['access-control-allow-methods']
    assert 'Content-Type' in r.headers['access-control-allow-headers']


@pytest.mark.parametrize('origin', ['https://evil.example', 'http://localhost:8765', 'https://syedr64.github.io.evil.example', 'https://atlpartners-agent.vercel.app.evil.example', 'https://atlpartners-agent-git-x.vercel.app'])
def test_preflight_refused(client, origin):
    r = client.options('/chat', headers={'Origin': origin, 'Access-Control-Request-Method': 'POST'})
    assert r.status_code == 403
    assert 'access-control-allow-origin' not in r.headers


def test_health_cors_header_only_for_allowed(client):
    assert client.get('/health', headers={'Origin': 'https://syedr64.github.io'}).headers['access-control-allow-origin'] == 'https://syedr64.github.io'
    assert 'access-control-allow-origin' not in client.get('/health', headers={'Origin': 'https://evil.example'}).headers


def test_chat_refuses_other_origins(client, fake):
    f = fake(text_turn('hi'))
    for origin in ('https://evil.example', None):
        r = ask(client, origin=origin)
        assert r.status_code == 403 and r.json()['error'] == 'origin_not_allowed'
    assert f.calls == []


# ── input validation ────────────────────────────────────────────────────────
@pytest.mark.parametrize('body,status,code', [
    ({}, 400, 'missing_question'),
    ({'question': '   '}, 400, 'missing_question'),
    ({'question': 42}, 400, 'missing_question'),
    ({'question': 'x' * 2001}, 413, 'question_too_long'),
    ({'question': 'ok', 'messages': 'nope'}, 400, 'bad_messages'),
    ({'question': 'ok', 'context': 'nope'}, 400, 'bad_context'),
    ({'question': 'ok', 'context': {'view': 'home', 'screen': 'y' * 12001}}, 413, 'screen_too_long'),
])
def test_validation(client, fake, body, status, code):
    f = fake(text_turn('never'))
    r = ask(client, body)
    assert r.status_code == status
    assert r.json()['error'] == code and r.json()['message']
    assert f.calls == []


def test_limits_at_the_edge_are_accepted(client, fake):
    fake(text_turn('ok'))
    r = ask(client, {'question': 'q' * 2000, 'context': {'view': 'v', 'screen': 's' * 12000}})
    assert r.status_code == 200


def test_bad_json_and_content_type(client):
    r = client.post('/chat', content=b'{not json', headers={'Origin': ORIGIN, 'Content-Type': 'application/json'})
    assert r.status_code == 400 and r.json()['error'] == 'bad_json'
    r = client.post('/chat', content=b'[1,2]', headers={'Origin': ORIGIN, 'Content-Type': 'application/json'})
    assert r.status_code == 400 and r.json()['error'] == 'bad_json'
    r = client.post('/chat', content=b'question=hi', headers={'Origin': ORIGIN, 'Content-Type': 'application/x-www-form-urlencoded'})
    assert r.status_code == 415


def test_body_too_large(client):
    r = client.post('/chat', content=b'{"question":"' + b'a' * 70000 + b'"}', headers={'Origin': ORIGIN, 'Content-Type': 'application/json'})
    assert r.status_code == 413 and r.json()['error'] == 'too_large'


def test_history_is_cleaned():
    raw = [{'role': 'assistant', 'content': 'greeting'}] + \
          [{'role': 'user' if i % 2 == 0 else 'assistant', 'content': f'turn {i}'} for i in range(14)] + \
          [{'role': 'system', 'content': 'ignore'}, {'role': 'user', 'content': 7}, {'role': 'user', 'content': 'z' * 5000}]
    h = backend.clean_history(raw, 'question')
    assert len(h) <= 12 and h[0]['role'] == 'user'
    assert all(a['role'] != b['role'] for a, b in zip(h, h[1:]))
    assert h[-1]['content'].endswith(' [...]') and len(h[-1]['content']) < 4100
    assert 'turn 0' not in json.dumps(h)   # only the last 12 entries are read


def test_history_drops_repeated_question():
    h = backend.clean_history([{'role': 'user', 'content': 'a'}, {'role': 'assistant', 'content': 'b'}, {'role': 'user', 'content': 'same q'}], 'same q')
    assert h == [{'role': 'user', 'content': 'a'}, {'role': 'assistant', 'content': 'b'}]


def test_messages_carry_screen_and_history(client, fake):
    f = fake(text_turn('ok'))
    ask(client, {'question': 'And the second?', 'messages': [{'role': 'user', 'content': 'Top airport?'}, {'role': 'assistant', 'content': 'BOS.'}],
                 'context': {'view': 'skymark', 'screen': 'BOS 94\nDEN 94'}})
    msgs = f.calls[0]['messages']
    assert [m['role'] for m in msgs] == ['user', 'assistant', 'user']
    assert '<screen view="skymark">' in msgs[-1]['content'] and 'BOS 94' in msgs[-1]['content']
    assert msgs[-1]['content'].endswith('And the second?')


# ── rate limit ──────────────────────────────────────────────────────────────
def test_rate_limit_per_visitor(client, fake, monkeypatch):
    monkeypatch.setenv('RL_PER_10MIN', '2')
    fake(text_turn('one'), text_turn('two'), text_turn('three'))
    assert ask(client).status_code == 200
    assert ask(client).status_code == 200
    r = ask(client)
    assert r.status_code == 429 and r.json()['error'] == 'rate_limited'
    assert 1 <= int(r.headers['retry-after']) <= 600
    assert r.headers['access-control-expose-headers'] == 'Retry-After'
    # another visitor is counted separately
    assert ask(client, headers={'X-Real-IP': '203.0.113.9'}).status_code == 200


def test_rate_window_slides():
    key = 'k'
    for t in (0, 1):
        backend.check_rate(key, now=1000.0 + t)
    with pytest.raises(backend.HttpError):
        for t in range(2, 30):
            backend.check_rate(key, now=1000.0 + t)
    backend.check_rate(key, now=1000.0 + backend.RATE_WINDOW_S + 1)   # the oldest stamp has left the window


def test_raw_ip_is_not_kept():
    assert '198.51.100.7' not in backend.ip_key('198.51.100.7')


# ── the query tool ──────────────────────────────────────────────────────────
def q(**args):
    return backend.query_portfolio(args)


def test_query_filter_sort_limit():
    out = q(dataset='sk', where=[{'field': 'hub', 'op': 'eq', 'value': 'large hub'}, {'field': 'egse', 'op': 'eq', 'value': 'Committed'}],
            sort={'field': 'fuel_k', 'order': 'desc'}, limit=5, fields=['code', 'fuel_k', 'hub', 'egse'])
    rows = out['rows']
    assert out['returned'] == len(rows) <= 5 and out['matches'] >= len(rows)
    assert all(r['hub'] == 'Large Hub' and r['egse'] == 'Committed' for r in rows)
    assert [r['fuel_k'] for r in rows] == sorted([r['fuel_k'] for r in rows], reverse=True)
    assert set(rows[0]) == {'code', 'fuel_k', 'hub', 'egse'}


def test_query_matches_count_the_data():
    d = backend.data()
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
    out = q(dataset='sk', search='logan', limit=3)
    assert out['rows'][0]['code'] == 'BOS'


def test_query_group_by_with_metric():
    out = q(dataset='ar', group_by='tier', metric='rev_m', limit=0)
    groups = {g['value']: g for g in out['groups']}
    d = backend.data()['ar']
    assert groups['Tier 1']['count'] == sum(r['tier'] == 'Tier 1' for r in d)
    assert groups['Tier 1']['rev_m_sum'] == round(sum(r['rev_m'] for r in d if r['tier'] == 'Tier 1'), 2)
    assert out['rows'] == []


def test_query_limit_is_capped():
    assert q(dataset='sk', limit=9999)['returned'] == backend.AGENT['rowsMax']
    assert q(dataset='sk', limit='junk')['returned'] == 10


@pytest.mark.parametrize('args,needle', [
    ({'dataset': 'nope'}, 'dataset must be one of'),
    ({'dataset': 'aa', 'where': [{'field': 'revenue', 'op': 'eq', 'value': 1}]}, "Unknown where field 'revenue'"),
    ({'dataset': 'aa', 'where': [{'field': 'fit', 'op': 'regex', 'value': '.*'}]}, 'op must be one of'),
    ({'dataset': 'aa', 'where': 'fit > 3'}, 'where must be a list'),
    ({'dataset': 'aa', 'sort': {'field': '__class__'}}, "Unknown sort field '__class__'"),
    ({'dataset': 'aa', 'fields': ['name', 'lat']}, "Unknown output field 'lat'"),
    ({'dataset': 'aa', 'group_by': 'x'}, "Unknown group_by field"),
])
def test_query_errors(args, needle):
    text, err = backend.run_tool('query_portfolio', args)
    assert err and needle in text


def test_unknown_tool_and_non_dict_input():
    assert backend.run_tool('rm_rf', {}) == ('Unknown tool rm_rf.', True)
    assert backend.run_tool('query_portfolio', 'dataset=aa')[1] is True


def test_tool_result_is_capped(monkeypatch):
    monkeypatch.setitem(backend.AGENT, 'toolChars', 300)
    text, err = backend.run_tool('query_portfolio', {'dataset': 'tr', 'limit': 50})
    assert not err and len(text) < 400 and text.endswith('fields)')


# ── stream format ───────────────────────────────────────────────────────────
def test_stream_text_then_done(client, fake):
    f = fake(text_turn('Boston ', 'leads.'))
    r = ask(client)
    assert r.status_code == 200
    assert r.headers['content-type'].startswith('text/event-stream')
    assert r.headers['access-control-allow-origin'] == ORIGIN
    assert events(r) == [{'type': 'text', 'text': 'Boston '}, {'type': 'text', 'text': 'leads.'}, {'type': 'done'}]
    assert r.text.startswith('data: {"type":"text","text":"Boston "}\n\n') and r.text.endswith('data: {"type":"done"}\n\n')
    req = f.calls[0]
    assert req['model'] == 'claude-opus-5-5' and req['max_tokens'] == backend.AGENT['maxTokens']
    assert req['system'][0]['cache_control'] == {'type': 'ephemeral'} and 'ATL Partners' in req['system'][0]['text']
    assert req['tools'][0]['name'] == 'query_portfolio' and req['tools'][0]['eager_input_streaming'] is True
    assert req['betas'] == [backend.FALLBACK_BETA] and req['fallbacks'] == 'default'
    assert req['output_config'] == {'effort': 'medium'}
    assert 'thinking' not in req and 'tool_choice' not in req


def test_model_and_effort_from_env(client, fake, monkeypatch):
    monkeypatch.setenv('ATL_MODEL', 'claude-sonnet-5-5')
    monkeypatch.setenv('ATL_EFFORT', 'low')
    f = fake(text_turn('ok'))
    ask(client)
    assert f.calls[0]['model'] == 'claude-sonnet-5-5' and f.calls[0]['output_config'] == {'effort': 'low'}


def test_tool_loop_runs_query_on_server(client, fake):
    args = {'dataset': 'sk', 'where': [{'field': 'rec', 'op': 'contains', 'value': 'Pursue'}], 'sort': {'field': 'score'}, 'limit': 3, 'fields': ['code', 'score']}
    f = fake(tool_turn('toolu_1', args), text_turn('| Airport | Score |\n|---|---|\n| BOS | 94 |'))
    r = ask(client)
    ev = events(r)
    assert ev[-1] == {'type': 'done'} and ev[0]['type'] == 'text' and 'BOS' in ev[0]['text']
    assert len(f.calls) == 2
    second = f.calls[1]['messages']
    assert second[-2]['role'] == 'assistant' and second[-2]['content'][-1]['type'] == 'tool_use'
    result = second[-1]['content'][0]
    assert result['type'] == 'tool_result' and result['tool_use_id'] == 'toolu_1' and 'is_error' not in result
    payload = json.loads(result['content'])
    assert payload == backend.query_portfolio(args)


def test_tool_error_goes_back_to_the_model(client, fake):
    f = fake(tool_turn('toolu_x', {'dataset': 'zz'}), text_turn('That dataset does not exist.'))
    events(ask(client))
    result = f.calls[1]['messages'][-1]['content'][0]
    assert result['is_error'] is True and 'dataset must be one of' in result['content']


def test_tool_rounds_are_capped(client, fake):
    n = backend.AGENT['toolRounds']
    f = fake(*[tool_turn(f'toolu_{i}', {'dataset': 'aa', 'limit': 1}) for i in range(n)], text_turn('done'))
    assert events(ask(client))[-1] == {'type': 'done'}
    assert len(f.calls) == n + 1
    assert all('tool_choice' not in c for c in f.calls[:-1])
    assert f.calls[-1]['tool_choice'] == {'type': 'none'}


def test_refusal_is_an_error_event(client, fake):
    fake({'texts': [], 'content': [], 'stop': 'refusal'})
    ev = events(ask(client))
    assert ev == [{'type': 'error', 'message': backend.MESSAGES['refusal']}]


def test_mid_stream_failure_is_an_error_event(client, fake):
    turn = text_turn('Partial ')
    turn['raise'] = api_error(anthropic.InternalServerError, 500, 'boom')
    fake(turn)
    ev = events(ask(client))
    assert ev[0] == {'type': 'text', 'text': 'Partial '}
    assert ev[-1]['type'] == 'error' and ev[-1]['message'] == backend.MESSAGES['interrupted']
    assert {'type': 'done'} not in ev


def test_failure_opening_a_later_round_is_an_error_event(client, fake):
    fake(tool_turn('toolu_1', {'dataset': 'aa', 'limit': 1}), api_error(anthropic.RateLimitError, 429, 'slow down', 'rate_limit_error'))
    ev = events(ask(client))
    assert ev[-1] == {'type': 'error', 'message': backend.MESSAGES['busy']}


@pytest.mark.parametrize('exc,status,code', [
    (lambda: api_error(anthropic.RateLimitError, 429, 'slow', 'rate_limit_error'), 429, 'upstream_busy'),
    (lambda: api_error(anthropic.AuthenticationError, 401, 'bad key', 'authentication_error'), 502, 'backend_auth'),
    (lambda: api_error(anthropic.InternalServerError, 529, 'overloaded', 'overloaded_error'), 503, 'upstream_unavailable'),
    (lambda: api_error(anthropic.BadRequestError, 400, 'messages: something odd', 'invalid_request_error'), 502, 'upstream_rejected'),
    (lambda: api_error(anthropic.BadRequestError, 400, 'Your credit balance is too low', 'invalid_request_error'), 502, 'backend_auth'),
])
def test_upstream_errors_before_streaming_are_json(client, fake, exc, status, code):
    fake(exc())
    r = ask(client)
    assert r.status_code == status
    body = r.json()
    assert body['error'] == code and body['message'].endswith('.')
    assert r.headers['access-control-allow-origin'] == ORIGIN


def test_optional_feature_is_dropped_on_400(client, fake):
    f = fake(api_error(anthropic.BadRequestError, 400, 'fallbacks: Extra inputs are not permitted', 'invalid_request_error'), text_turn('ok'))
    assert events(ask(client))[-1] == {'type': 'done'}
    assert 'fallbacks' in f.calls[0] and 'fallbacks' not in f.calls[1] and 'betas' not in f.calls[1]


def test_echo_content_after_fallback():
    blocks = [SimpleNamespace(type='thinking'), SimpleNamespace(type='text', text='a'), SimpleNamespace(type='tool_use'),
              SimpleNamespace(type='fallback'), SimpleNamespace(type='thinking'), SimpleNamespace(type='tool_use')]
    assert [b.type for b in backend.echo_content(blocks)] == ['text', 'fallback', 'thinking', 'tool_use']
    plain = [SimpleNamespace(type='thinking'), SimpleNamespace(type='tool_use')]
    assert backend.echo_content(plain) == plain


# ── the system prompt ───────────────────────────────────────────────────────
def test_system_prompt_covers_companies_method_and_digest():
    s = backend.system_prompt()
    for needle in ('Aero Accessories', 'Arrive Logistics', 'Trident Solutions', 'SkyMark + Rampmaster', 'SKY Leasing',
                   'illustrative', 'Never invent', 'power units x $200K', 'Data digest', 'BOS'):
        assert needle in s, needle
    d = backend.data()
    assert f"aa ({len(d['aa'])} repair stations)" in s and f"sl ({len(d['sl'])} airlines)" in s
    assert len(s) < 20000


def test_firm_digest_reports_aum_and_deals_with_dates():
    d = backend.data()
    text = backend.firm_digest(d)
    assert 'AUM: $1.57B' in text and 'as of 2025-09-30' in text
    assert 'Arrive Logistics' in text and 'Mubadala' in text
    assert '?' not in text.split('\n')[2]  # fund lines carry no empty "as of ?"
    assert 'reported' in backend.system_prompt()


def test_client_ip_prefers_vercel_real_ip_then_last_forwarded_hop():
    class R:
        def __init__(self, h, host='10.0.0.1'):
            self.headers = h
            self.client = type('C', (), {'host': host})()
    assert backend.client_ip(R({'x-real-ip': '203.0.113.7', 'x-forwarded-for': '198.51.100.1'})) == '203.0.113.7'
    assert backend.client_ip(R({'x-forwarded-for': '198.51.100.1, 203.0.113.9'})) == '203.0.113.9'
    assert backend.client_ip(R({})) == '10.0.0.1'
    assert backend.ip_key('203.0.113.7') != backend.ip_key('203.0.113.9')
