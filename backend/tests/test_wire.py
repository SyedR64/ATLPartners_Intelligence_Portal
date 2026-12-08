"""The wire format against the front end: every SSE event type assets/backend.js parses is produced (or deliberately unused),
every card kind is one agent-cards.js renders, every source kind is one chat.js maps, and each stream ends the way backend.js
expects (done or error, never "ended early"). See wire_check.py."""
import os

import pytest

import wire_check

pytestmark = pytest.mark.skipif(not os.path.exists(os.path.join(wire_check.ROOT, 'assets', 'backend.js')),
                                reason='the portal front end (assets/backend.js) is not in this checkout')


@pytest.fixture(scope='module')
def report():
    return wire_check.compare()


def test_front_end_event_types_are_read_from_backend_js(report):
    assert set(report['frontend_types']) >= {'text', 'meta', 'sources', 'status', 'thinking', 'card', 'done', 'error'}


def test_every_parsed_event_type_is_produced_or_deliberately_unused(report):
    for t in report['frontend_types']:
        assert t in report['produced'] or wire_check.DELIBERATELY_UNUSED.get(t), t
    assert set(report['unused']) <= set(wire_check.DELIBERATELY_UNUSED)


def test_nothing_is_sent_that_the_front_end_ignores(report):
    assert report['extra'] == []


def test_cards_and_sources_are_ones_the_front_end_draws(report):
    assert set(report['card_kinds']) == {'action_draft', 'ranked_bars', 'map_command'}
    assert set(report['card_kinds']) <= set(report['frontend_card_kinds'])
    assert set(report['source_kinds']) <= set(report['frontend_source_kinds'])


def test_every_stream_ends_as_backend_js_expects(report):
    for res in report['results']:
        assert res['status'] == 200
        assert res['outcome'] in ('done', 'error:refusal'), res['name']
        assert res['events'][0]['type'] == 'meta', res['name']
        for e in res['events']:
            if e['type'] == 'text':
                assert e['text'], 'backend.js drops empty text events'
            if e['type'] == 'card':
                assert e.get('id'), 'chat.js keys cards by id'
            if e['type'] == 'sources':
                assert all({'n', 'title', 'url', 'publisher', 'date', 'kind'} <= set(s) for s in e['sources'])
    assert [r['outcome'] for r in report['results']].count('error:refusal') == 1


def test_every_block_is_a_data_line_or_comment(report):
    for res in report['results']:
        for block in res['raw'].split('\n\n'):
            assert not block.strip() or block.startswith('data: ') or block.startswith(':'), block
