"""Attention events and push notifications (ntfy) when a session's agent is waiting, or done after a long run.

The poll loop feeds each session's status to `Notifier.observe`. An attention event fires
once per transition, only after the state has held for `HOLD` seconds, and never repeats
once the user acks a "done". It goes to the gateway-wide event stream whether or not ntfy
is configured, and ignores quiet hours: a client applies its own. The ntfy push follows the
same event, only when ntfy is configured and outside quiet hours. Titles carry only the
session name and state: prompt text and message bodies are never sent.
"""
import asyncio
import contextlib
import datetime
import os
import re
import time

import aiohttp

from devbox.store import devbox_store as store

HOLD = 5            # seconds a state must persist before it is announced
MIN_GAP = 30        # seconds between two notifications for one session
DEFAULT_DONE_AFTER = 120
_UNITS = {'': 1, 's': 1, 'm': 60, 'h': 3600}


def parse_duration(text, default=DEFAULT_DONE_AFTER):
    """Seconds from '90', '120s', '5m' or '1h'; DEFAULT for empty or invalid text."""
    match = re.fullmatch(r'\s*(\d+)\s*([smh]?)\s*', text or '')
    return int(match.group(1)) * _UNITS[match.group(2)] if match else default


def parse_quiet_hours(text):
    """(start, end) minutes since midnight from 'HH:MM-HH:MM', or None when empty or invalid."""
    match = re.fullmatch(r'\s*(\d{1,2}):(\d{2})\s*-\s*(\d{1,2}):(\d{2})\s*', text or '')
    if not match:
        return None
    h1, m1, h2, m2 = map(int, match.groups())
    if h1 > 23 or h2 > 23 or m1 > 59 or m2 > 59:
        return None
    return h1 * 60 + m1, h2 * 60 + m2


PROMPT_LABELS = {'permission': 'a permission', 'question': 'an answer', 'plan': 'a plan approval',
                 'trust': 'folder trust', 'input': 'input'}


def pm_of(name):
    """The parent session of NAME when it is a non-shell child, else ''."""
    try:
        meta = store.read_meta(name)
    except Exception:
        return ''
    return '' if meta.get('kind') == 'shell' else store.parent_session(meta)


def _pending_prompts(status):
    """{prompt id: record} of the prompts pending on STATUS's agents."""
    prompts = {}
    for agent in status.get('agents', []):
        p = agent.get('prompt')
        if isinstance(p, dict) and p.get('id'):
            prompts[str(p['id'])] = p
    return prompts


class Config:
    def __init__(self, env=None):
        env = os.environ if env is None else env
        self.url = env.get('DEVBOX_NTFY_URL', '').strip().rstrip('/')
        self.topic = env.get('DEVBOX_NTFY_TOPIC', '').strip().strip('/')
        self.token = env.get('DEVBOX_NTFY_TOKEN', '').strip()
        self.done_after = parse_duration(env.get('DEVBOX_NOTIFY_DONE_AFTER', ''))
        self.quiet = parse_quiet_hours(env.get('DEVBOX_NOTIFY_QUIET_HOURS', ''))
        self.quiet_invalid = bool(env.get('DEVBOX_NOTIFY_QUIET_HOURS', '').strip()) and self.quiet is None

    @property
    def enabled(self):
        return bool(self.url and self.topic)


class Notifier:
    def __init__(self, config=None, clock=time.time, send=None, on_attention=None):
        self.config = config or Config()
        self.clock = clock
        self.send = send or self._send_ntfy
        self.on_attention = on_attention  # called with each attention event
        self.sessions = {}  # name -> tracking state
        if self.config.quiet_invalid:
            print('notify: DEVBOX_NOTIFY_QUIET_HOURS is not HH:MM-HH:MM; quiet hours are off', flush=True)

    @property
    def enabled(self):
        return self.config.enabled

    def quiet_now(self):
        if not self.config.quiet:
            return False
        start, end = self.config.quiet
        now = datetime.datetime.fromtimestamp(self.clock())
        minute = now.hour * 60 + now.minute
        if start == end:
            return False
        return start <= minute < end if start < end else minute >= start or minute < end

    def forget(self, name):
        self.sessions.pop(name, None)

    async def observe(self, name, status):
        """Track one session's status and send a notification when one is due."""
        now = self.clock()
        state = status.get('state')
        track = self.sessions.get(name)
        first = track is None
        if first:
            track = self.sessions[name] = {'state': None, 'work_start': None, 'key': None,
                                           'seen': now, 'handled': None, 'sent_at': None, 'prompts': None}
        if state != track['state']:
            if state == 'working' and track['state'] not in ('waiting', 'working'):
                track['work_start'] = now
            if state in ('idle', 'unavailable'):
                track['work_start'] = None
            track['state'], track['seen'] = state, now
        if await self._observe_prompts(name, status, track, now):
            return
        if state not in ('waiting', 'done'):
            return
        agents = [a for a in status.get('agents', []) if a.get('state') == state and not a.get('acked')]
        key = (state, max((a.get('since') or 0 for a in agents), default=0))
        if first:
            track['handled'] = key  # already in this state at startup: don't announce it
        if key == track['handled'] or now - track['seen'] < HOLD:
            return
        if track['sent_at'] is not None and 0 <= now - track['sent_at'] < MIN_GAP:
            return  # a clock stepped back does not count as inside the gap
        if state == 'done' and (track['work_start'] is None or now - track['work_start'] < self.config.done_after):
            track['handled'] = key
            return
        track['handled'] = key
        track['sent_at'] = now
        self._attention(name, state, now)
        if self._push_due():
            await self.send(name, state)

    def _attention(self, name, kind, at, prompt=None):
        """Hand one attention event to the gateway-wide stream: no prompt text, as with ntfy."""
        if self.on_attention is None:
            return
        event = {'session': name, 'kind': kind, 'at': at}
        if prompt:
            event.update(prompt_id=prompt['id'], prompt_type=prompt['type'], pm=prompt['pm'])
        self.on_attention(event)

    def _push_due(self):
        """An attention event also goes out over ntfy when it is configured and outside quiet hours."""
        return self.enabled and not self.quiet_now()

    async def _observe_prompts(self, name, status, track, now):
        """One notification per prompt id for a child of a PM. True when it owns the `waiting` state."""
        prompts = _pending_prompts(status)
        if not prompts:  # nothing pending: skip the meta read, which runs every cycle on every gateway
            track['prompts'] = {}
            return False
        pm = pm_of(name)
        if not pm:
            return False
        known = track['prompts']
        if known is None:  # first sight: prompts already pending at startup are not announced
            known = track['prompts'] = {pid: None for pid in prompts}
        for pid in set(known) - set(prompts):
            del known[pid]
        for pid, p in prompts.items():
            first = known.setdefault(pid, now)
            if first is None or now - first < HOLD:
                continue
            known[pid] = None  # handled
            prompt = {'id': pid, 'type': p.get('type'), 'pm': pm}
            self._attention(name, 'waiting', now, prompt)
            if self._push_due():
                await self.send(name, 'waiting', prompt)
        if prompts and status.get('state') == 'waiting':
            track['handled'] = (status.get('state'), max((a.get('since') or 0 for a in status.get('agents', [])), default=0))
            return True
        return False

    async def cycle(self, runtime):
        """One pass over the runtime's connected sessions, as of the status hub's last tick."""
        live = [n for n, e in runtime.sessions.items() if e.get('connection') == 'connected']
        for name in set(self.sessions) - set(live):
            self.forget(name)
        for name in live:
            if not runtime.hub.fresh:  # the hub is failing: compute as before it existed
                with contextlib.suppress(Exception):
                    await self.observe(name, await asyncio.to_thread(runtime.status, name))
                continue
            status = runtime.hub.status(name)
            if status is None:
                continue  # not computed yet: the next tick has it
            with contextlib.suppress(Exception):
                await self.observe(name, status)

    async def _send_ntfy(self, name, state, prompt=None):
        headers = {'Title': f'{name}: {state}', 'Tags': 'hourglass' if state == 'waiting' else 'white_check_mark'}
        link = store.public_view_url(name)
        if prompt:
            headers['Title'] = f"{name} needs {PROMPT_LABELS.get(prompt['type'], 'your input')}"
            link = store.public_view_url(prompt['pm'], child=name, prompt=prompt['id'])
        if link:
            headers['Click'] = link
        if self.config.token:
            headers['Authorization'] = 'Bearer ' + self.config.token
        body = 'Needs your input' if state == 'waiting' else 'Finished'
        try:
            async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=10)) as http:
                async with http.post(f'{self.config.url}/{self.config.topic}', data=body, headers=headers) as resp:
                    if resp.status >= 300:
                        print(f'notify: ntfy answered {resp.status} for {name}', flush=True)
        except Exception as exc:  # never log the exception text: it can echo the URL or headers
            print(f'notify: ntfy request failed for {name}: {type(exc).__name__}', flush=True)
