"""Protocol tests for backend/app.py: routes, health, CORS, validation, rate limit, the SSE stream and upstream failures.
The Anthropic client is the scripted fake from conftest.py."""
import json
from types import SimpleNamespace

import anthropic
import pytest

from conftest import (ORIGIN, FAKE_KEY, agent_body, api_error, ask, backend, events, kinds, text_turn, tool_turn)


# ── /health, /stats and the storage routes ──────────────────────────────────
HEALTH_KEYS = {'ok', 'model', 'version', 'db', 'llm', 'llm_state', 'model_state', 'kv', 'log', 'kb', 'homes', 'directory', 'workspace', 'site', 'public_data'}


def test_health_without_key(client):
    r = client.get('/health')
    assert r.status_code == 200
    h = r.json()
    assert set(h) == HEALTH_KEYS
    assert h['ok'] is True and h['llm'] is False and h['llm_state'] == 'no_key' and h['model'] == 'claude-opus-5-5'
    assert h['db'] is False and h['log'] is False and h['site'] is False and h['kb'] is False
    assert h['workspace'] == {'roles': 20, 'version': 1}   # the agent page needs a truthy workspace key
    assert h['model_state']['state'] == 'no_key' and h['model_state']['ok'] is False


def test_health_with_key_is_unverified_until_used(client, monkeypatch):
    monkeypatch.setenv('ANTHROPIC_API_KEY', FAKE_KEY)
    monkeypatch.setenv('ATL_MODEL', 'claude-sonnet-5-5')
    h = client.get('/health').json()
    assert h['llm'] is True and h['llm_state'] == 'unverified' and h['model'] == 'claude-sonnet-5-5'


def test_health_whitespace_key_counts_as_unset(client, monkeypatch):
    monkeypatch.setenv('ANTHROPIC_API_KEY', '  \n')
    assert client.get('/health').json()['llm'] is False


def test_health_deep_runs_the_key_check_once(client, fake):
    f = fake()
    h = client.get('/health?deep=1').json()
    assert h['ok'] is True and h['llm_state'] == 'ok' and h['model_state']['check']['ran'] is True
    assert f.probes[0]['max_tokens'] == 0
    h2 = client.get('/health?deep=1').json()
    assert h2['model_state']['check']['cached'] is True and len(f.probes) == 1


def test_health_deep_reports_a_bad_key(client, fake):
    fake(probe=api_error(anthropic.AuthenticationError, 401, 'invalid x-api-key', 'authentication_error'))
    h = client.get('/health?deep=1').json()
    assert h['ok'] is True and h['llm'] is False and h['llm_state'] == 'auth'


def test_health_deep_without_key(client):
    h = client.get('/health?deep=1').json()
    assert h['llm_state'] == 'no_key' and h['model_state']['check'] == {'ran': False, 'cached': False, 'reason': 'no_key'}


def test_stats(client):
    s = client.get('/stats').json()
    assert s['ok'] is True and s['db'] is False and s['version'] == backend.VERSION and s['llm'] is False


@pytest.mark.parametrize('method,path,status,code', [
    ('get', '/prepared', 404, 'no_prepared'),           # backend.js / agent.js then use data/agent/prepared.json
    ('get', '/thread/abc', 503, 'no_database'),
    ('post', '/thread', 503, 'no_database'),
    ('post', '/feedback', 503, 'no_database'),
    ('post', '/site-brief', 404, 'no_site'),
])
def test_storage_routes_say_not_available(client, method, path, status, code):
    r = getattr(client, method)(path, headers={'Origin': ORIGIN}, **({'json': {}} if method == 'post' else {}))
    assert r.status_code == status
    b = r.json()
    assert b['ok'] is False and b['error'] == code and b['message']
    assert r.headers['access-control-allow-origin'] == ORIGIN


def test_log_is_accepted_and_not_kept(client):
    r = client.post('/log', json={'persona': 'portal', 'question': 'q', 'answer': 'a'}, headers={'Origin': ORIGIN})
    assert r.status_code == 202 and r.json() == {'ok': True, 'saved': False}


def test_unknown_route_and_method(client):
    assert client.get('/nope').status_code == 404
    assert client.get('/chat').status_code == 404
    r = client.put('/chat', json={}, headers={'Origin': ORIGIN})
    assert r.status_code == 405 and r.json()['error'] == 'method_not_allowed'


# ── /chat without a key ─────────────────────────────────────────────────────
def test_chat_without_key_is_503(client):
    r = ask(client)
    assert r.status_code == 503
    body = r.json()
    assert body == {'ok': False, 'error': 'no_key', 'message': backend.MESSAGES['no_key']}
    assert r.headers['access-control-allow-origin'] == ORIGIN


def test_agent_chat_without_key_is_503(client):
    r = ask(client, agent_body('aa-ceo'))
    assert r.status_code == 503 and r.json()['error'] == 'no_key'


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


def test_posts_refuse_other_origins(client, fake):
    f = fake(text_turn('hi'))
    for path in ('/chat', '/log', '/feedback'):
        for origin in ('https://evil.example', None):
            r = client.post(path, json={'question': 'q'}, headers={'Origin': origin} if origin else {})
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
    ({'question': 'ok', 'context': [{'title': 't', 'text': 'y' * 12001}]}, 413, 'context_too_long'),
    ({'question': 'ok', 'context': {'view': 'home', 'screen': 'y' * 12001}}, 413, 'context_too_long'),
    ({'question': 'ok', 'mode': 'shout'}, 400, 'bad_mode'),
    ({'question': 'ok', 'persona': 'ag-aa-ceo'}, 400, 'bad_workspace'),
    ({'question': 'ok', 'workspace': {'role': 'aa-janitor', 'connected': []}}, 400, 'bad_workspace'),
    ({'question': 'ok', 'workspace': 'aa-ceo'}, 400, 'bad_workspace'),
    ({'question': 'ok', 'workspace': {'role': 'x' * 300}}, 413, 'workspace_too_large'),
    ({'question': 'ok', 'messages': [{'role': 'user', 'content': 'a' * 3990}, {'role': 'assistant', 'content': 'b' * 3990}] * 4}, 413, 'history_too_long'),
])
def test_validation(client, fake, body, status, code):
    f = fake(text_turn('never'))
    r = ask(client, body)
    assert r.status_code == status
    assert r.json()['error'] == code and r.json()['message'] and r.json()['ok'] is False
    assert f.calls == []


def test_limits_at_the_edge_are_accepted(client, fake):
    fake(text_turn('ok'))
    r = ask(client, {'question': 'q' * 2000, 'context': [{'title': '', 'text': 's' * 12000}]})
    assert r.status_code == 200


def test_bad_json_and_content_type(client):
    r = client.post('/chat', content=b'{not json', headers={'Origin': ORIGIN, 'Content-Type': 'application/json'})
    assert r.status_code == 400 and r.json()['error'] == 'bad_json'
    r = client.post('/chat', content=b'[1,2]', headers={'Origin': ORIGIN, 'Content-Type': 'application/json'})
    assert r.status_code == 400 and r.json()['error'] == 'bad_json'
    r = client.post('/chat', content=b'question=hi', headers={'Origin': ORIGIN, 'Content-Type': 'application/x-www-form-urlencoded'})
    assert r.status_code == 415


def test_body_too_large(client):
    r = client.post('/chat', content=b'{"question":"' + b'a' * 140000 + b'"}', headers={'Origin': ORIGIN, 'Content-Type': 'application/json'})
    assert r.status_code == 413 and r.json()['error'] == 'too_large'


def test_history_is_cleaned():
    raw = [{'role': 'assistant', 'content': 'greeting'}] + \
          [{'role': 'user' if i % 2 == 0 else 'assistant', 'content': f'turn {i}'} for i in range(14)] + \
          [{'role': 'system', 'content': 'ignore'}, {'role': 'user', 'content': 7}, {'role': 'user', 'content': 'z' * 5000}]
    h = backend.clean_history(raw, 'question')
    assert len(h) <= 12 and h[0]['role'] == 'user'
    assert all(a['role'] != b['role'] for a, b in zip(h, h[1:]))
    assert h[-1]['content'].endswith(' [...]') and len(h[-1]['content']) < 4100
    assert 'turn 0' not in json.dumps(h)


def test_history_drops_repeated_question():
    h = backend.clean_history([{'role': 'user', 'content': 'a'}, {'role': 'assistant', 'content': 'b'}, {'role': 'user', 'content': 'same q'}], 'same q')
    assert h == [{'role': 'user', 'content': 'a'}, {'role': 'assistant', 'content': 'b'}]


def test_context_becomes_numbered_page_sources(client, fake):
    f = fake(text_turn('BOS leads [1].'))
    r = ask(client, {'question': 'And the second?', 'messages': [{'role': 'user', 'content': 'Top airport?'}, {'role': 'assistant', 'content': 'BOS.'}],
                     'context': [{'title': 'SkyMark airports', 'text': 'BOS 94\nDEN 94', 'href': 'app.html#/sk/overview'},
                                 {'title': '<b>Bad</b> link', 'text': 'x', 'href': 'javascript:alert(1)'}]})
    msgs = f.calls[0]['messages']
    assert [m['role'] for m in msgs] == ['user', 'assistant', 'user']
    last = msgs[-1]['content']
    assert '<sources>' in last and '[1] SkyMark airports' in last and 'BOS 94' in last and '[2] Bad link' in last
    assert last.endswith('And the second?')
    ev = events(r)
    assert ev[0]['type'] == 'meta' and ev[1]['type'] == 'sources'
    s = ev[1]['sources']
    assert s[0] == {'n': 1, 'title': 'SkyMark airports', 'url': 'app.html#/sk/overview', 'publisher': '', 'date': '', 'kind': 'page'}
    assert s[1]['url'] == '' and s[1]['title'] == 'Bad link'   # unsafe links and markup are dropped


def test_legacy_context_object_is_read(client, fake):
    f = fake(text_turn('ok'))
    ask(client, {'question': 'q', 'context': {'view': 'skymark', 'screen': 'BOS 94'}})
    assert '[1] skymark' in f.calls[0]['messages'][-1]['content']


# ── rate limit ──────────────────────────────────────────────────────────────
def test_rate_limit_per_visitor(client, fake, monkeypatch):
    monkeypatch.setenv('RL_PER_10MIN', '2')
    fake(text_turn('one'), text_turn('two'), text_turn('three'))
    assert ask(client).status_code == 200
    assert ask(client).status_code == 200
    r = ask(client)
    assert r.status_code == 429
    b = r.json()
    assert b['error'] == 'rate_limited' and b['scope'] == 'visitor' and 1 <= b['retryAfter'] <= 600
    assert 1 <= int(r.headers['retry-after']) <= 600
    assert r.headers['access-control-expose-headers'] == 'Retry-After'
    assert ask(client, headers={'X-Real-IP': '203.0.113.9'}).status_code == 200   # another visitor is counted separately


def test_rate_window_slides():
    key = 'k'
    for t in (0, 1):
        backend.check_rate(key, now=1000.0 + t)
    with pytest.raises(backend.HttpError):
        for t in range(2, 30):
            backend.check_rate(key, now=1000.0 + t)
    backend.check_rate(key, now=1000.0 + backend.RATE_WINDOW_S + 1)


def test_raw_ip_is_not_kept():
    assert '198.51.100.7' not in backend.ip_key('198.51.100.7')


def test_client_ip_prefers_vercel_real_ip_then_last_forwarded_hop():
    class R:
        def __init__(self, h, host='10.0.0.1'):
            self.headers = h
            self.client = type('C', (), {'host': host})()
    assert backend.client_ip(R({'x-real-ip': '203.0.113.7', 'x-forwarded-for': '198.51.100.1'})) == '203.0.113.7'
    assert backend.client_ip(R({'x-forwarded-for': '198.51.100.1, 203.0.113.9'})) == '203.0.113.9'
    assert backend.client_ip(R({})) == '10.0.0.1'


# ── the stream ──────────────────────────────────────────────────────────────
def test_stream_meta_text_done(client, fake):
    f = fake(text_turn('Boston ', 'leads.'))
    r = ask(client)
    assert r.status_code == 200
    assert r.headers['content-type'].startswith('text/event-stream')
    assert r.headers['access-control-allow-origin'] == ORIGIN
    ev = events(r)
    assert kinds(ev) == ['meta', 'text', 'done']   # a short first step is held (it might be a note before a lookup), then sent whole
    assert ev[0] == {'type': 'meta', 'model': 'claude-opus-5-5', 'version': backend.VERSION}
    assert ''.join(e['text'] for e in ev if e['type'] == 'text') == 'Boston leads.'
    d = ev[-1]
    assert d['stop_reason'] == 'end_turn' and d['steps'] == 1 and d['mode'] == 'chat' and d['model'] == 'claude-opus-5-5'
    assert d['usage'] == {'input_tokens': 100, 'output_tokens': 20, 'cache_read_input_tokens': 50, 'cache_creation_input_tokens': 0}
    req = f.calls[0]
    assert req['model'] == 'claude-opus-5-5' and req['max_tokens'] == backend.AGENT['maxTokens']
    assert req['system'][0]['cache_control'] == {'type': 'ephemeral'} and 'ATL Partners' in req['system'][0]['text']
    assert 'Today is' in req['system'][1]['text'] and 'cache_control' not in req['system'][1]
    assert [t['name'] for t in req['tools']] == ['firm_facts', 'query_portfolio', 'show_view', 'query_public_data']   # the portal: firm-wide, no drafts
    assert req['betas'] == [backend.FALLBACK_BETA] and req['fallbacks'] == 'default'
    assert req['output_config'] == {'effort': 'medium'} and req['thinking'] == {'type': 'adaptive', 'display': 'summarized'}
    assert 'tool_choice' not in req


def test_thinking_is_streamed_apart_from_the_answer(client, fake):
    fake(text_turn('Answer.', thinking='Weighing the airports.'))
    ev = events(ask(client))
    assert kinds(ev) == ['meta', 'status', 'thinking', 'text', 'done']
    assert ev[1] == {'type': 'status', 'text': 'Thinking it through'} and ev[2] == {'type': 'thinking', 'text': 'Weighing the airports.'}


def test_fallback_model_is_announced(client, fake):
    fake(text_turn('ok', model='claude-sonnet-5-5'))
    ev = events(ask(client))
    assert ev[1] == {'type': 'meta', 'model': 'claude-sonnet-5-5', 'fallback': True, 'midstream': False}
    assert ev[-1]['model'] == 'claude-sonnet-5-5'


def test_model_and_effort_from_env(client, fake, monkeypatch):
    monkeypatch.setenv('ATL_MODEL', 'claude-sonnet-5-5')
    monkeypatch.setenv('ATL_EFFORT', 'low')
    f = fake(text_turn('ok'))
    ask(client)
    assert f.calls[0]['model'] == 'claude-sonnet-5-5' and f.calls[0]['output_config'] == {'effort': 'low'}


def test_a_successful_answer_marks_the_model_ok(client, fake):
    fake(text_turn('ok'))
    events(ask(client))
    assert client.get('/health').json()['llm_state'] == 'ok'


def test_tool_loop_runs_query_on_server_with_sources(client, fake):
    args = {'dataset': 'sk', 'where': [{'field': 'rec', 'op': 'contains', 'value': 'Pursue'}], 'sort': {'field': 'score'}, 'limit': 3, 'fields': ['name', 'score']}
    f = fake(tool_turn('toolu_1', 'query_portfolio', args, lead='Let me check.'), text_turn('Logan leads with 94 [1].'))
    ev = events(ask(client))
    assert kinds(ev) == ['meta', 'status', 'sources', 'text', 'done']
    assert ev[1] == {'type': 'status', 'text': 'Reading SkyMark + Rampmaster: airport territory scores'}
    assert ev[2]['sources'] == [{'n': 1, 'title': 'SkyMark + Rampmaster: airport territory scores (sample)', 'url': '',
                                 'publisher': 'Sample data, compiled April 2026', 'date': '', 'kind': 'sandbox'}]
    assert 'Let me check' not in json.dumps(ev)   # a short note before a lookup is not part of the answer
    assert len(f.calls) == 2
    second = f.calls[1]['messages']
    assert second[-2]['role'] == 'assistant' and second[-2]['content'][-1]['type'] == 'tool_use'
    result = second[-1]['content'][0]
    assert result['type'] == 'tool_result' and result['tool_use_id'] == 'toolu_1' and 'is_error' not in result
    assert result['content'].startswith('Source [1]: sample data')
    assert json.loads(result['content'].split('\n', 1)[1]) == backend.P.query_portfolio(args)


def test_long_opening_text_is_released(client, fake):
    long = 'Logan International leads the list. ' * 8
    fake(text_turn(long))
    ev = events(ask(client))
    assert ''.join(e['text'] for e in ev if e['type'] == 'text') == long


def test_tool_error_goes_back_to_the_model(client, fake):
    f = fake(tool_turn('toolu_x', 'query_portfolio', {'dataset': 'zz'}), text_turn('That dataset does not exist.'))
    events(ask(client))
    result = f.calls[1]['messages'][-1]['content'][0]
    assert result['is_error'] is True and 'dataset must be one of' in result['content']


def test_steps_are_capped_and_the_last_must_answer(client, fake):
    n = backend.AGENT['steps']
    f = fake(*[tool_turn(f'toolu_{i}', 'query_portfolio', {'dataset': 'aa', 'limit': 1}) for i in range(n - 1)], text_turn('done'))
    ev = events(ask(client))
    assert ev[-1]['type'] == 'done' and ev[-1]['steps'] == n
    assert len(f.calls) == n
    assert all('tool_choice' not in c for c in f.calls[:-1])
    assert f.calls[-1]['tool_choice'] == {'type': 'none'}


def test_refusal_is_an_error_event(client, fake):
    fake({'events': [], 'content': [], 'stop': 'refusal'})
    ev = events(ask(client))
    assert ev[-1] == {'type': 'error', 'code': 'refusal', 'message': backend.MESSAGES['refusal']}
    assert 'done' not in kinds(ev)


def test_mid_stream_failure_is_an_error_event(client, fake):
    turn = text_turn('Partial ' * 40)
    turn['raise'] = api_error(anthropic.InternalServerError, 500, 'boom')
    fake(turn)
    ev = events(ask(client))
    assert ev[-1]['type'] == 'error' and ev[-1]['code'] == 'upstream_error' and ev[-1]['message'] == backend.MESSAGES['interrupted']
    assert 'done' not in kinds(ev)


def test_failure_opening_a_later_step_is_an_error_event(client, fake):
    fake(tool_turn('toolu_1', 'query_portfolio', {'dataset': 'aa', 'limit': 1}), api_error(anthropic.RateLimitError, 429, 'slow down', 'rate_limit_error'))
    ev = events(ask(client))
    assert ev[-1] == {'type': 'error', 'code': 'upstream_busy', 'message': backend.MESSAGES['busy']}


@pytest.mark.parametrize('exc,status,code,state', [
    (lambda: api_error(anthropic.RateLimitError, 429, 'slow', 'rate_limit_error'), 429, 'upstream_busy', 'rate_limited'),
    (lambda: api_error(anthropic.AuthenticationError, 401, 'bad key', 'authentication_error'), 502, 'backend_auth', 'auth'),
    (lambda: api_error(anthropic.InternalServerError, 529, 'overloaded', 'overloaded_error'), 503, 'upstream_unavailable', 'down'),
    (lambda: api_error(anthropic.BadRequestError, 400, 'messages: something odd', 'invalid_request_error'), 502, 'upstream_rejected', 'unverified'),
    (lambda: api_error(anthropic.BadRequestError, 400, 'Your credit balance is too low', 'invalid_request_error'), 502, 'backend_billing', 'billing'),
])
def test_upstream_errors_before_streaming_are_json(client, fake, exc, status, code, state):
    fake(exc())
    r = ask(client)
    assert r.status_code == status
    body = r.json()
    assert body['ok'] is False and body['error'] == code and body['message'].endswith('.')
    if status == 429:
        assert body['scope'] == 'upstream' and r.headers['retry-after'] == '60'
    assert r.headers['access-control-allow-origin'] == ORIGIN
    assert client.get('/health').json()['llm_state'] == state


def test_optional_feature_is_dropped_on_400(client, fake):
    f = fake(api_error(anthropic.BadRequestError, 400, 'fallbacks: Extra inputs are not permitted', 'invalid_request_error'),
             api_error(anthropic.BadRequestError, 400, 'thinking.display: unknown field', 'invalid_request_error'), text_turn('ok'))
    assert events(ask(client))[-1]['type'] == 'done'
    assert 'fallbacks' in f.calls[0] and 'fallbacks' not in f.calls[1] and 'betas' not in f.calls[1]
    assert 'thinking' in f.calls[1] and 'thinking' not in f.calls[2]


def test_echo_content_after_fallback():
    blocks = [SimpleNamespace(type='thinking'), SimpleNamespace(type='text', text='a'), SimpleNamespace(type='tool_use'),
              SimpleNamespace(type='fallback'), SimpleNamespace(type='thinking'), SimpleNamespace(type='tool_use')]
    assert [b.type for b in backend.echo_content(blocks)] == ['text', 'fallback', 'thinking', 'tool_use']
    plain = [SimpleNamespace(type='thinking'), SimpleNamespace(type='tool_use')]
    assert backend.echo_content(plain) == plain


def test_tool_result_is_capped(client, fake, monkeypatch):
    monkeypatch.setitem(backend.AGENT, 'toolChars', 300)
    f = fake(tool_turn('t', 'query_portfolio', {'dataset': 'tr', 'limit': 50}), text_turn('ok'))
    events(ask(client))
    content = f.calls[1]['messages'][-1]['content'][0]['content']
    assert len(content) < 400 and content.endswith('fields)')


# ── voice ───────────────────────────────────────────────────────────────────
def test_voice_mode_is_short_and_clean(client, fake):
    f = fake(tool_turn('t1', 'query_portfolio', {'dataset': 'sk', 'limit': 1}, lead='Let me look.'),
             text_turn('**Logan** leads [1]. See ', 'https://example.com for more.'))
    ev = events(ask(client, {'question': 'Top airport?', 'mode': 'voice'}))
    spoken = ''.join(e['text'] for e in ev if e['type'] == 'text')
    assert 'Let me look' not in spoken and '[1]' not in spoken and '**' not in spoken and 'http' not in spoken and 'Logan leads.' in spoken
    assert 'thinking' not in kinds(ev) and ev[-1]['mode'] == 'voice'
    first = f.calls[0]
    assert first['max_tokens'] == backend.VOICE['maxTokens'] and first['output_config'] == {'effort': 'low'} and 'thinking' not in first
    assert first['tool_choice'] == {'type': 'auto', 'disable_parallel_tool_use': True}
    assert f.calls[1]['tool_choice'] == {'type': 'none'}   # two steps: the second must answer


# ── the system prompt ───────────────────────────────────────────────────────
def test_portal_prompt_covers_companies_rules_and_digest():
    inp = backend.validate_chat({'question': 'q'})
    s = backend.system_blocks(inp)[0]['text']
    for needle in ('Aero Accessories', 'Arrive Logistics', 'Trident Solutions', 'SkyMark + Rampmaster', 'SKY Leasing',
                   'Never invent', 'not on file', 'firm_facts', 'power units x $200K', 'sample data', 'BOS'):
        assert needle in s, needle
    assert '$1.57B' not in s and '1573446000' not in s   # firm figures come only through firm_facts, with a source
    assert 'OP057' not in s   # no record ids in the prompt
    assert len(s) < 22000
