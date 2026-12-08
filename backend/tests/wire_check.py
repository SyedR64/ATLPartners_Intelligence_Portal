"""Wire-format check: drives the backend with FastAPI's TestClient and a scripted fake model, reads the SSE bytes the way
assets/backend.js does, and compares what was produced with what the front end parses.

The event types, card kinds and source kinds the front end understands are read from the JavaScript itself (the portal's
assets/backend.js, chat.js and agent-cards.js), so the check follows the front end if it changes.

  python backend/tests/wire_check.py      prints the comparison; exit status 1 when an expected event is missing
  pytest backend/tests/test_wire.py       the same check as tests
"""
import json
import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.normpath(os.path.join(HERE, '..', '..'))
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.dirname(HERE))

import conftest as C   # noqa: E402  (the scripted fake model)
from starlette.testclient import TestClient   # noqa: E402

DELIBERATELY_UNUSED = {
    'reset': ('reserved in backend.js for a future server ("discard the text received so far"); Broad Sky OS never sends it either, '
              'and a fallback model keeps the text already sent (a second meta with fallback: true).'),
}


def js(name):
    with open(os.path.join(ROOT, 'assets', name), encoding='utf-8') as f:
        return f.read()


def frontend_contract():
    """What the front end parses: SSE event types (backend.js), card kinds (agent-cards.js), source kinds (chat.js)."""
    be = js('backend.js')
    loop = be[be.index('ev = JSON.parse(data)'):be.index('The answer ended early')]
    types = sorted(set(re.findall(r"ev\.type === '([a-z_]+)'", loop)))
    cards = js('agent-cards.js')
    kinds = set(re.findall(r"ev\.kind === '([a-z_]+)'", cards[cards.index('export function renderCard'):]))
    m = re.search(r"VIEW_KINDS = new Set\(\[([^\]]*)\]\)", cards)
    kinds |= set(re.findall(r"'([a-z_]+)'", m.group(1))) if m else set()
    chat = js('chat.js')
    m = re.search(r'const SRV_KIND = \{([^}]*)\}', chat)
    src_kinds = set(re.findall(r"'?([a-z-]+)'?\s*:", m.group(1))) if m else set()
    return types, sorted(kinds), sorted(src_kinds)


def parse_like_backend_js(raw):
    """assets/backend.js's reader, in Python: split on blank lines, join data: lines, JSON-parse, then by type.
    Returns (events, outcome) where outcome is 'done', 'error:<code>' or 'ended_early'."""
    evs, buf = [], raw.replace('\r\n', '\n')
    while '\n\n' in buf:
        block, buf = buf.split('\n\n', 1)
        data = ''.join(line[5:].lstrip() for line in block.split('\n') if line.startswith('data:'))
        if not data:
            continue   # ": ping" keep-alives and other comments
        try:
            ev = json.loads(data)
        except ValueError:
            continue
        evs.append(ev)
        if ev.get('type') == 'done':
            return evs, 'done'
        if ev.get('type') == 'error':
            return evs, 'error:' + str(ev.get('code') or 'stream_error')
    return evs, 'ended_early'


def scenarios():
    """(name, request body, model turns, extra fake kwargs). Together they make every event type the backend can send."""
    sk = {'dataset': 'sk', 'metric': 'score', 'limit': 4, 'on_map': True}
    return [
        ('portal answer with page context', {'question': 'Which airports lead?', 'context': [{'title': 'SkyMark airports', 'text': 'BOS 94', 'href': 'app.html#/sk/overview'}]},
         [C.text_turn('Logan leads with a score of 94 [1].', thinking='The page shows BOS first.')]),
        ('fallback model mid-answer', {'question': 'Top carrier?'}, [C.text_turn('AT&T leads [1].', model='claude-sonnet-5-5')]),
        ('agent: firm facts', C.agent_body('atl-managing-partner', 'What is our AUM?'),
         [C.tool_turn('t1', 'firm_facts', {'topic': 'aum'}), C.text_turn('ATL reports $1.57B as of Sep 30, 2025 [1].')]),
        ('agent: chart, map and draft', C.agent_body('sk-ceo', 'Show the top airports and draft a note'),
         [C.tools_turn(('t1', 'show_view', sk), ('t2', 'draft_note', {'subject': 'Top airports', 'message': 'Logan and Denver lead the sample.'})),
          C.text_turn('Logan leads [1]. A draft note is ready to approve; nothing was sent.')]),
        ('refusal', {'question': 'Something off-topic'}, [{'events': [], 'content': [], 'stop': 'refusal'}]),
    ]


def run():
    client = TestClient(C.backend.app)
    out, saved_client, saved_key = [], C.backend.claude_client, os.environ.get('ANTHROPIC_API_KEY')
    os.environ['ANTHROPIC_API_KEY'] = C.FAKE_KEY
    try:
        for name, body, turns in scenarios():
            C.backend._buckets.clear()
            f = C.FakeClient(turns)
            C.backend.claude_client = lambda f=f: f
            r = client.post('/chat', json=body, headers={'Origin': C.ORIGIN})
            evs, outcome = parse_like_backend_js(r.text)
            out.append({'name': name, 'status': r.status_code, 'outcome': outcome, 'events': evs, 'raw': r.text})
    finally:   # leave the process as it was (pytest runs other tests after this)
        C.backend.claude_client = saved_client
        C.backend._buckets.clear()
        C.backend._model.update(last=None, probe=None, lock=None)
        if saved_key is None:
            os.environ.pop('ANTHROPIC_API_KEY', None)
        else:
            os.environ['ANTHROPIC_API_KEY'] = saved_key
    return out


def compare(results=None):
    types, card_kinds, src_kinds = frontend_contract()
    results = results if results is not None else run()
    produced = {}
    for res in results:
        for e in res['events']:
            produced.setdefault(e['type'], res['name'])
    cards = sorted({e['kind'] for res in results for e in res['events'] if e['type'] == 'card'})
    sources = sorted({s['kind'] for res in results for e in res['events'] if e['type'] == 'sources' for s in e['sources']})
    return {'frontend_types': types, 'produced': produced, 'unused': {t: DELIBERATELY_UNUSED.get(t) for t in types if t not in produced},
            'extra': sorted(set(produced) - set(types)), 'card_kinds': cards, 'frontend_card_kinds': card_kinds,
            'source_kinds': sources, 'frontend_source_kinds': src_kinds, 'results': results}


def main():
    c = compare()
    print('Event types the front end parses (assets/backend.js):', ', '.join(c['frontend_types']))
    print()
    ok = True
    for t in c['frontend_types']:
        if t in c['produced']:
            print(f'  {t:9} produced   (first seen in: {c["produced"][t]})')
        elif c['unused'].get(t):
            print(f'  {t:9} unused     deliberately: {c["unused"][t]}')
        else:
            ok = False
            print(f'  {t:9} MISSING')
    if c['extra']:
        ok = False
        print('  sent but not parsed by the front end:', ', '.join(c['extra']))
    print()
    print('Card kinds sent:', ', '.join(c['card_kinds']), '| all rendered by agent-cards.js:', set(c['card_kinds']) <= set(c['frontend_card_kinds']))
    print('Source kinds sent:', ', '.join(c['source_kinds']), '| all mapped by chat.js SRV_KIND:', set(c['source_kinds']) <= set(c['frontend_source_kinds']))
    print()
    for res in c['results']:
        seq = ' > '.join(e['type'] + (f"({e['kind']})" if e['type'] == 'card' else '') for e in res['events'])
        print(f"{res['name']}: HTTP {res['status']}, {res['outcome']}\n    {seq}")
    ok = ok and set(c['card_kinds']) <= set(c['frontend_card_kinds']) and set(c['source_kinds']) <= set(c['frontend_source_kinds'])
    return 0 if ok else 1


if __name__ == '__main__':
    sys.exit(main())
