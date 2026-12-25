"""devbox watch child: a PM's watch of a descendant ends with one message when it finishes, asks or ends."""
import asyncio
import shutil
import sys
import time
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / 'app'))
from devbox.ci import ci_waits  # noqa: E402
from devbox.messaging import message_router  # noqa: E402
from devbox.runtime import runtime  # noqa: E402
from devbox.runtime import watches  # noqa: E402
from devbox.store import devbox_store as store  # noqa: E402

REAL_ROUTE = message_router._route


@pytest.fixture
def rt(tmp_path, monkeypatch):
    """A runtime with pm, its child kid, kid's child grandkid and an unrelated other; the hub's nodes are set by
    each test and the router records what it delivers."""
    monkeypatch.setenv('DEVBOX_STATE_DIR', str(tmp_path / 'state'))
    monkeypatch.setenv('DEVBOX_ENVIRONMENTS', str(tmp_path / 'environments.yaml'))
    rt = runtime.Runtime()
    for name in ('pm', 'kid', 'grandkid', 'other'):
        rt.sessions[name] = {'name': name, 'connection': 'connected', 'target': {'type': 'local'}}
    store.set_parent('kid', 'pm')
    store.set_parent('grandkid', 'kid')
    rt.hub.ticked_at = time.monotonic()
    rt.hub.nodes = {name: {'state': 'working', 'prompts': [], 'pr': None} for name in rt.sessions}
    rt.sent = []

    async def route(rt_, sender, name, pane, kind, body, urgency=None, watch=None, **_):
        if getattr(rt, 'undeliverable', False):
            raise ValueError('pm has agents in two panes')
        rt.sent.append((name, pane, kind, body, urgency))

    monkeypatch.setattr(message_router, '_route', route)
    monkeypatch.setattr(message_router, '_primary_pane', lambda rt_, n: '0')
    monkeypatch.setattr(watches, '_done_since', {})
    return rt


def watch(rt, child='kid', until='finished', session='pm', **args):
    return asyncio.run(rt.operation(session, 'watch', {'what': 'child', 'target': child, 'until': until,
                                                       'pane': '3', **args}))['watch']


def cycle(rt, now=None):
    asyncio.run(watches.cycle(rt, now))


def test_a_watch_is_stored_with_both_uids_and_any_descendant_may_be_watched(rt):
    stored = watch(rt, 'grandkid', 'ended')
    assert (stored['watch'], stored['ref'], stored['until'], stored['pane']) == ('child', 'grandkid', 'ended', '3')
    assert stored['uid'] == store.ensure_uid('pm') and stored['child_uid'] == store.ensure_uid('grandkid')
    assert not ci_waits.pending()  # a child watch never turns on the fast GitHub poll


def test_only_a_live_descendant_may_be_watched(rt):
    with pytest.raises(ValueError, match='other is not a live descendant of pm'):
        watch(rt, 'other')
    with pytest.raises(ValueError, match='pm is not a live descendant of kid'):
        watch(rt, 'pm', session='kid')


def test_finished_by_a_done_message_sends_its_first_line_once(rt):
    watch(rt)
    rt.note_child_message('kid', 'pm', 'done', 'PR o/r#5 is ready\nmore detail')
    cycle(rt)
    cycle(rt)
    assert rt.sent == [('pm', '3', 'update', 'kid reported done: PR o/r#5 is ready', 'urgent')]
    assert ci_waits.listing('pm', everything=True) == []


def test_a_done_message_to_a_sibling_ends_nothing(rt):
    watch(rt)
    rt.note_child_message('kid', 'other', 'done', 'hi')
    cycle(rt)
    assert rt.sent == [] and ci_waits.listing('pm', everything=True)[0].get('outcome') is None


def test_the_router_reports_a_sessions_question_and_done_but_not_an_update(rt, monkeypatch):
    calls = []
    monkeypatch.setattr(rt, 'note_child_message', lambda *a: calls.append(a))
    monkeypatch.setattr(message_router, '_deliver', lambda *a: asyncio.sleep(0, {'delivery': 'inbox'}))
    for kind in ('question', 'update', 'done'):
        asyncio.run(REAL_ROUTE(rt, {'session': 'kid', 'pane': '0'}, 'pm', None, kind, 'tokens.css or inline?'))
    assert calls == [('kid', 'pm', 'question', 'tokens.css or inline?'), ('kid', 'pm', 'done', 'tokens.css or inline?')]


def test_finished_by_a_settled_done_turn_but_not_while_the_child_waits_on_ci(rt):
    watch(rt)
    ci_waits.add('kid', 'o/r#5', uid=store.ensure_uid('kid'))
    rt.hub.nodes['kid'] = {'state': 'done', 'prompts': [], 'pr': {'ref': 'o/r#5', 'lifecycle': 'ready'}}
    cycle(rt, 1000)
    cycle(rt, 1000 + watches.SETTLE)
    assert rt.sent == []  # it ended its turn on a CI wait: not finished
    ci_waits.cancel('kid')
    cycle(rt, 2000)
    cycle(rt, 2000 + watches.SETTLE - 1)
    assert rt.sent == []
    rt.hub.nodes['kid']['state'] = 'idle'  # the user viewed it, which acks the done; idle counts the same
    cycle(rt, 2000 + watches.SETTLE)
    assert rt.sent == [('pm', '3', 'update', 'kid ended its turn with nothing pending (o/r#5 ready)', 'urgent')]


def test_a_new_turn_restarts_the_settle(rt):
    watch(rt)
    rt.hub.nodes['kid']['state'] = 'done'
    cycle(rt, 1000)
    rt.hub.nodes['kid']['state'] = 'working'
    cycle(rt, 1030)
    rt.hub.nodes['kid']['state'] = 'done'
    cycle(rt, 1040)
    cycle(rt, 1000 + watches.SETTLE)
    assert rt.sent == []
    cycle(rt, 1040 + watches.SETTLE)
    assert len(rt.sent) == 1


def test_asks_by_a_pending_prompt_or_a_question(rt):
    watch(rt, until='asks')
    rt.hub.nodes['kid']['prompts'] = [{'type': 'permission', 'summary': 'Bash: rm -rf build'}]
    cycle(rt)
    assert rt.sent[-1][3] == 'kid has a permission prompt pending: Bash: rm -rf build; `devbox prompts --child kid` shows it'
    rt.hub.nodes['kid']['prompts'] = []
    watch(rt, until='asks')
    rt.note_child_message('kid', 'pm', 'blocker', 'no push rights')
    cycle(rt)
    assert rt.sent[-1][3] == 'kid is blocked: no push rights' and len(rt.sent) == 2


def test_ended_by_a_kill_or_a_reused_name(rt):
    watch(rt, until='ended')
    watch(rt, 'grandkid', until='finished')
    del rt.sessions['kid']
    cycle(rt)
    assert [s[3] for s in rt.sent] == ['kid ended']
    rt.sessions['kid'] = {'name': 'kid', 'connection': 'connected', 'target': {'type': 'local'}}
    watch(rt, until='asks')
    shutil.rmtree(store.session_dir('grandkid'))  # a new session took the name: it gets a new uid
    store.ensure_uid('grandkid', create=True)
    cycle(rt)
    assert rt.sent[-1][3] == 'grandkid ended' and len(rt.sent) == 2  # ended counts as finished


def test_a_remote_child_out_of_reach_is_not_ended(rt, monkeypatch):
    watch(rt, until='ended')
    monkeypatch.setattr(watches.pr_watcher, 'live_uid', lambda rt_, name: None if name == 'kid' else store.ensure_uid(name))
    cycle(rt)
    assert rt.sent == []


def test_a_watch_that_runs_out_of_time_says_what_the_child_is_doing(rt):
    watch(rt, timeout=3600)
    [stored] = ci_waits.listing('pm', everything=True)
    cycle(rt, stored['deadline'])
    assert rt.sent[0][3] == 'Stopped watching kid after 1h; it is working'


def test_an_outcome_survives_a_restart_and_a_failed_delivery_is_retried(rt):
    watch(rt)
    rt.note_child_message('kid', 'pm', 'done', 'merged')
    rt.undeliverable = True
    cycle(rt)
    assert rt.sent == [] and ci_waits.listing('pm', everything=True)[0]['outcome'] == 'kid reported done: merged'
    restarted = runtime.Runtime()
    restarted.sessions, restarted.hub.nodes, restarted.hub.ticked_at = rt.sessions, rt.hub.nodes, time.monotonic()
    rt.undeliverable = False
    cycle(restarted)
    cycle(restarted)
    assert [s[3] for s in rt.sent] == ['kid reported done: merged']


def test_the_watches_of_a_killed_watcher_go_and_a_stale_hub_waits(rt):
    watch(rt, until='ended')
    rt.hub.ticked_at = None
    del rt.sessions['kid']
    cycle(rt)
    assert rt.sent == []
    del rt.sessions['pm']
    rt.hub.ticked_at = time.monotonic()
    cycle(rt)
    assert rt.sent == [] and ci_waits.listing('pm', everything=True) == []


def test_finished_by_an_idle_child_without_a_done_message(rt):
    watch(rt)
    rt.hub.nodes['kid']['state'] = 'idle'
    cycle(rt, 1000)
    cycle(rt, 1000 + watches.SETTLE)
    assert [s[3] for s in rt.sent] == ['kid ended its turn with nothing pending']


def test_an_asks_watch_on_a_child_that_ends_says_it_asked_nothing(rt):
    watch(rt, until='asks')
    del rt.sessions['kid']
    cycle(rt)
    assert [s[3] for s in rt.sent] == ['kid ended before it asked anything']

