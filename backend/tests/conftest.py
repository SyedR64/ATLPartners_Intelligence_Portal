"""Shared fixtures: a scripted stand-in for the Anthropic client, so no test reaches the network or needs a key.

Run from the repo root:  python -m pytest -q backend/tests
"""
import json
import os
import sys
from types import SimpleNamespace

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import app as backend   # noqa: E402
import httpx2   # noqa: E402   (the transport the pinned anthropic SDK uses)
from starlette.testclient import TestClient   # noqa: E402

ORIGIN = 'http://localhost:8790'
FAKE_KEY = 'test-placeholder-not-a-key'


def ev(type_, **kw):
    return SimpleNamespace(type=type_, **kw)


def text_turn(*chunks, stop='end_turn', thinking=None, model=None):
    """One model call that answers with text (optionally after summarized thinking)."""
    events = []
    if model:
        events.append(ev('message_start', message=SimpleNamespace(model=model)))
    content = []
    if thinking:
        events += [ev('content_block_start', content_block=SimpleNamespace(type='thinking')), ev('thinking', thinking=thinking)]
        content.append(SimpleNamespace(type='thinking', thinking=thinking, signature='sig'))
    events += [ev('text', text=c) for c in chunks]
    content.append(SimpleNamespace(type='text', text=''.join(chunks)))
    return {'events': events, 'content': content, 'stop': stop, 'model': model}


def tool_turn(tool_id, name, args, lead=''):
    """One model call that asks for a tool (after an optional short lead sentence)."""
    events = [ev('text', text=lead)] if lead else []
    events.append(ev('content_block_start', content_block=SimpleNamespace(type='tool_use')))
    content = ([SimpleNamespace(type='text', text=lead)] if lead else []) + [SimpleNamespace(type='tool_use', id=tool_id, name=name, input=args)]
    return {'events': events, 'content': content, 'stop': 'tool_use'}


def tools_turn(*uses):
    """One model call asking for several tools at once: uses are (id, name, args)."""
    return {'events': [], 'content': [SimpleNamespace(type='tool_use', id=i, name=n, input=a) for i, n, a in uses], 'stop': 'tool_use'}


class FakeStream:
    def __init__(self, turn):
        self.turn = turn

    def __aiter__(self):
        return self._events()

    async def _events(self):
        for e in self.turn['events']:
            yield e
        if self.turn.get('raise'):
            raise self.turn['raise']

    async def get_final_message(self):
        return SimpleNamespace(content=self.turn['content'], stop_reason=self.turn['stop'], model=self.turn.get('model') or 'claude-opus-5-5',
                               usage=SimpleNamespace(input_tokens=100, output_tokens=20, cache_read_input_tokens=50, cache_creation_input_tokens=0))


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
    def __init__(self, turns, probe=None):
        self.turns, self.calls, self.probes, self.probe = list(turns), [], [], probe
        self.beta = SimpleNamespace(messages=SimpleNamespace(stream=self._stream))
        self.messages = SimpleNamespace(create=self._create)

    def _stream(self, **kw):
        self.calls.append(json.loads(json.dumps(kw, default=lambda o: vars(o))))   # a snapshot: messages grow after the call
        return FakeManager(self.turns.pop(0))

    async def _create(self, **kw):
        self.probes.append(kw)
        if isinstance(self.probe, Exception):
            raise self.probe
        return SimpleNamespace(type='message', usage=SimpleNamespace(input_tokens=3, output_tokens=0))


def api_error(cls, status, message='error', etype='api_error'):
    req = httpx2.Request('POST', 'https://api.anthropic.com/v1/messages')
    return cls(message, response=httpx2.Response(status, request=req), body={'type': 'error', 'error': {'type': etype, 'message': message}})


@pytest.fixture(autouse=True)
def clean_env(monkeypatch):
    for k in ('ANTHROPIC_API_KEY', 'ATL_MODEL', 'ATL_EFFORT', 'RL_PER_10MIN'):
        monkeypatch.delenv(k, raising=False)
    backend._buckets.clear()
    backend._model.update(last=None, probe=None, lock=None)
    yield
    backend._buckets.clear()
    backend._model.update(last=None, probe=None, lock=None)


@pytest.fixture
def client():
    return TestClient(backend.app)


@pytest.fixture
def fake(monkeypatch):
    """Sets a placeholder key and installs a fake Claude; call it with the turns to play."""
    def install(*turns, probe=None):
        monkeypatch.setenv('ANTHROPIC_API_KEY', FAKE_KEY)
        f = FakeClient(turns, probe)
        monkeypatch.setattr(backend, 'claude_client', lambda: f)
        backend.sdk()
        return f
    return install


def ask(client, body=None, origin=ORIGIN, headers=None):
    h = {**({'Origin': origin} if origin else {}), **(headers or {})}
    return client.post('/chat', json=body if body is not None else {'question': 'Which airports should SkyMark pursue first?'}, headers=h)


def agent_body(role, question='What should I look at first?', connected=None, **extra):
    """A company agent request as assets/agent.js sends it: persona ag-<role>, workspace {role, connected}."""
    from workspace import ROLES
    conn = list(ROLES[role]['apps']) if connected is None else connected
    return {'persona': 'ag-' + role, 'question': question, 'messages': [], 'context': [], 'workspace': {'role': role, 'connected': conn}, **extra}


def events(resp):
    """The data: events of an SSE body, checking that every non-empty block is a data line or a comment."""
    out = []
    for block in resp.text.split('\n\n'):
        if not block.strip() or block.startswith(':'):
            continue
        assert block.startswith('data: '), block
        out.append(json.loads(block[len('data: '):]))
    return out


def kinds(evs):
    return [e['type'] for e in evs]
