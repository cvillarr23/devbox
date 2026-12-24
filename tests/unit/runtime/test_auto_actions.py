import pytest

from devbox.runtime import auto_actions
from devbox.store import devbox_store as store
from devbox.store import events


class Hub:
    fresh = True

    def __init__(self):
        self.nodes = {}


class Runtime:
    def __init__(self):
        self.hub = Hub()
        self.sessions = {'s': {'connection': 'connected'}}
        self.answers = []
        self.result = {'result': 'delivered'}

    async def user_action(self, name, operation, args):
        self.answers.append((name, operation, args))
        return self.result


@pytest.fixture
def env(tmp_path, monkeypatch):
    monkeypatch.setenv('DEVBOX_STATE_DIR', str(tmp_path))
    monkeypatch.setattr(store, 'read_meta', lambda name: dict(META))
    sent = []

    async def route(rt, sender, name, pane, kind, body, urgency, watch=None):
        sent.append((name, body, urgency))

    monkeypatch.setattr(auto_actions.message_router, '_route', route)
    monkeypatch.setattr(auto_actions.events, 'append', lambda name, kind, **f: LOG.append((name, kind, f)))
    monkeypatch.setattr(auto_actions.settings_registry, 'get', lambda key: 20)
    META.clear()
    LOG.clear()
    return sent


META = {}
LOG = []


def stalled(since):
    return {'attention': {'reason': 'stalled', 'since': since}, 'prompts': []}


def working():
    return {'attention': {'reason': 'working'}, 'prompts': []}


async def run(auto, rt, node):
    rt.hub.nodes['s'] = node
    await auto.cycle(rt)


@pytest.mark.asyncio
async def test_one_nudge_per_stall(env):
    META['auto_nudge'] = True
    auto, rt = auto_actions.AutoActions(), Runtime()
    await run(auto, rt, working())
    await run(auto, rt, stalled(10))
    await run(auto, rt, stalled(10))
    assert len(env) == 1 and env[0][2] == 'urgent'
    assert [e[1] for e in LOG] == ['auto_nudge']
    await run(auto, rt, working())
    await run(auto, rt, stalled(99))
    assert len(env) == 2


@pytest.mark.asyncio
async def test_no_nudge_when_off_or_for_a_stall_seen_at_first_sight(env):
    auto, rt = auto_actions.AutoActions(), Runtime()
    await run(auto, rt, working())
    await run(auto, rt, stalled(10))
    assert env == []
    META['auto_nudge'] = True
    await run(auto, rt, stalled(10))
    assert env == []
    fresh = auto_actions.AutoActions()
    await run(fresh, rt, stalled(10))
    assert env == []


def prompt(kind, ident):
    return {'id': ident, 'type': kind}


@pytest.mark.asyncio
async def test_only_plan_prompts_are_answered_and_only_when_on(env):
    auto, rt = auto_actions.AutoActions(), Runtime()
    node = {'attention': {'reason': 'plan'}, 'prompts': [prompt('plan', '0-1'), prompt('permission', '0-2'),
                                                       prompt('question', '0-3'), prompt('trust', '0-4')]}
    await run(auto, rt, node)
    assert rt.answers == []
    META['auto_approve_plans'] = True
    await run(auto, rt, node)
    await run(auto, rt, node)
    assert [a[2]['prompt_id'] for a in rt.answers] == ['0-1']
    assert LOG == [('s', 'user_action', {'actor': 'devbox', 'via': 'auto', 'viewer': None, 'policy': None, 'action': 'answer',
                                         'target': 's:0', 'prompt_id': '0-1', 'prompt_type': 'plan',
                                         'choice': 'yes_auto', 'text': None, 'result': 'delivered'})]


@pytest.mark.asyncio
async def test_a_busy_answer_is_tried_again_without_an_audit(env):
    META['auto_approve_plans'] = True
    auto, rt = auto_actions.AutoActions(), Runtime()
    rt.result = {'result': 'busy'}
    node = {'attention': {'reason': 'plan'}, 'prompts': [prompt('plan', '0-1')]}
    for _ in range(5):
        await run(auto, rt, node)
    assert LOG == []
    rt.result = {'result': 'delivered'}
    await run(auto, rt, node)
    assert len(rt.answers) == 6 and len(LOG) == 1


@pytest.mark.asyncio
async def test_a_failing_answer_gives_up_after_three_tries_and_logs_it_once(env):
    META['auto_approve_plans'] = True
    auto, rt = auto_actions.AutoActions(), Runtime()
    rt.result = {'result': 'failed', 'reason': 'x'}
    node = {'attention': {'reason': 'plan'}, 'prompts': [prompt('plan', '0-1')]}
    for _ in range(6):
        await run(auto, rt, node)
    assert len(rt.answers) == 3 and len(LOG) == 3
    assert 'giving up' in LOG[-1][2]['result'] and all('giving up' not in e[2]['result'] for e in LOG[:2])
    await run(auto, rt, {'attention': {'reason': 'plan'}, 'prompts': [prompt('plan', '0-2')]})
    assert len(rt.answers) == 4  # a new prompt is tried afresh
