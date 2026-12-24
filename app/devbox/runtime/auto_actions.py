"""Per-session auto actions, on the gateway: a nudge once per stall and auto-approved plans.

Both are opt-in session settings (`auto_nudge`, `auto_approve_plans`), read from the meta the gateway
holds for the session, so a remote session uses the setting recorded on it. They act on what the status
hub judged last tick, so the poll loop gains no remote awaits beyond the sends themselves.
"""
import asyncio

from devbox.messaging import message_router, messages
from devbox.store import devbox_store as store
from devbox.store import events, settings_registry

APPROVE_CHOICE = 'yes_auto'  # like a PM's delegated approval: the agent isn't then asked about every edit
MAX_FAILURES = 3
NUDGE_BODY = ('devbox: you have made no progress for %d minutes. Reply with your status, or carry on '
              'if you are still working.')


class AutoActions:
    def __init__(self):
        self.stalls = {}      # session -> the stall `since` already seen (nudged, or present at first sight)
        self.answered = {}    # session -> {plan prompt id: failed answers so far, MAX_FAILURES once settled}

    def forget(self, name):
        self.stalls.pop(name, None)
        self.answered.pop(name, None)

    async def cycle(self, runtime):
        """One pass over the connected sessions, as of the status hub's last tick."""
        live = [n for n, e in runtime.sessions.items() if e.get('connection') == 'connected']
        for name in set(self.stalls) | set(self.answered):
            if name not in live:
                self.forget(name)
        if not runtime.hub.fresh:
            return
        jobs = []
        for name in live:
            node = runtime.hub.nodes.get(name)
            if node is not None:
                jobs.append(self._session(runtime, name, node))
        await asyncio.gather(*jobs, return_exceptions=True)

    async def _session(self, runtime, name, node):
        meta = store.read_meta(name)
        stall = self._new_stall(name, node)
        if stall and meta.get('auto_nudge'):
            await self._nudge(runtime, name, stall, settings_registry.get('attention.stall_minutes'))
        if meta.get('auto_approve_plans'):
            for prompt in self._unanswered_plans(name, node):
                await self._approve(runtime, name, prompt)

    def _new_stall(self, name, node):
        """The `since` of a stall not seen before, else None. A stall present at first sight is only recorded."""
        attention = node.get('attention') or {}
        if attention.get('reason') != 'stalled':
            self.stalls.setdefault(name, None)
            return None
        first = name not in self.stalls
        seen = self.stalls.get(name)
        since = attention.get('since')
        self.stalls[name] = since
        return None if first or since == seen else since

    async def _nudge(self, runtime, name, since, minutes):
        body = NUDGE_BODY % minutes
        try:
            await message_router._route(runtime, messages.DIGEST_SENDER, name, None, 'update', body, 'urgent')
            events.append(name, 'auto_nudge', stalled_since=since)
        except Exception as exc:  # a failed send is retried by the next stall, never raised into the poll loop
            print('auto-nudge: %s: %s' % (name, type(exc).__name__), flush=True)

    def _unanswered_plans(self, name, node):
        tries = self.answered.setdefault(name, {})
        return [p for p in node.get('prompts', ()) if p.get('type') == 'plan' and tries.get(p.get('id'), 0) < MAX_FAILURES]

    async def _approve(self, runtime, name, prompt):
        """Answer one plan prompt like the user would, audited as `auto`. Other prompt types never get here.

        A busy answer (the user is typing) is tried again next pass and not audited. A failure is audited and
        retried until MAX_FAILURES, whose audit says it gave up; the prompt then stays open for the user."""
        tries = self.answered[name]
        audit = {'actor': 'devbox', 'via': 'auto', 'viewer': None, 'policy': None, 'action': 'answer',
                 'target': '%s:%s' % (name, prompt['id'].split('-')[0]), 'prompt_id': prompt['id'],
                 'prompt_type': 'plan', 'choice': APPROVE_CHOICE, 'text': None}
        try:
            result = await runtime.user_action(name, 'answer', {'prompt_id': prompt['id'], 'answer': {'choice': APPROVE_CHOICE}})
            outcome = result.get('result') or 'failed'
        except Exception as exc:
            outcome = 'failed:' + type(exc).__name__
        if outcome == 'busy':
            return
        if outcome.startswith('failed'):
            tries[prompt['id']] = tries.get(prompt['id'], 0) + 1
            if tries[prompt['id']] >= MAX_FAILURES:
                outcome += ' (giving up after %d tries)' % MAX_FAILURES
        else:
            tries[prompt['id']] = MAX_FAILURES  # delivered, or stale: nothing left to answer
        try:
            events.append(name, 'user_action', **audit, result=outcome)
        except (OSError, ValueError) as exc:
            print('Could not audit auto-approve on %s: %s' % (name, exc), flush=True)
