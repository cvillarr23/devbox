"""Attention events and push notifications (ntfy) when a session enters Needs you.

The poll loop feeds each session's tree node to `Notifier.observe`. An attention event fires once per
entry into the `needs` attention level (runtime/attention.py), only after the level has held for `HOLD`
seconds. A session already at needs when the gateway starts is not announced. Done, stalled and the other
Check soon reasons never notify. The event goes to the gateway-wide event stream whether or not ntfy is
configured, and ignores quiet hours: a client applies its own. The ntfy push follows the same event, only
when ntfy is configured and outside quiet hours. Titles carry only the session name and the reason:
prompt text and message bodies are never sent.
"""
import datetime
import os
import re
import time

import aiohttp

from devbox.store import devbox_store as store

HOLD = 5            # seconds the needs level must persist before it is announced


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
PROMPT_REASONS = ('prompt', 'question', 'plan')
REASON_TITLES = {'stuck': 'looks stuck', 'ci_red': 'CI failed', 'pr_ready': 'PR ready for review',
                 'blocked': 'is blocked', 'needs_item': 'has a Needs-me item', 'step': 'waits on your comments'}


def pm_of(name):
    """The parent session of NAME when it is a non-shell child, else ''."""
    try:
        meta = store.read_meta(name)
    except Exception:
        return ''
    return '' if meta.get('kind') == 'shell' else store.parent_session(meta)


class Config:
    def __init__(self, env=None):
        env = os.environ if env is None else env
        self.url = env.get('DEVBOX_NTFY_URL', '').strip().rstrip('/')
        self.topic = env.get('DEVBOX_NTFY_TOPIC', '').strip().strip('/')
        self.token = env.get('DEVBOX_NTFY_TOKEN', '').strip()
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

    async def observe(self, name, node):
        """Track one session's attention level and announce an entry into needs once it has held."""
        now = self.clock()
        needs = (node.get('attention') or {}).get('level') == 'needs'
        track = self.sessions.get(name)
        if track is None:  # first sight: a session already at needs when the gateway starts is not announced
            self.sessions[name] = {'needs': needs, 'since': now, 'announced': needs}
            return
        if needs != track['needs']:
            track.update(needs=needs, since=now, announced=False)
        if not needs or track['announced'] or now - track['since'] < HOLD:
            return
        track['announced'] = True
        event = self._event(name, node, now)
        if self.on_attention is not None:
            self.on_attention(event)
        if self._push_due():
            await self.send(name, event)

    @staticmethod
    def _event(name, node, at):
        """The attention event: the reason and the cause behind it, never prompt text. A prompt names its
        type and the PM whose page can answer it."""
        found = node['attention']
        event = {'session': name, 'level': 'needs', 'reason': found['reason'], 'at': at}
        if found.get('ref'):
            event['ref'] = found['ref']
        prompt = next((p for p in node.get('prompts') or [] if p.get('id') == found.get('ref')), None)
        if found['reason'] in PROMPT_REASONS and prompt:
            event.update(prompt_id=prompt['id'], prompt_type=prompt.get('type'), pm=pm_of(name))
        return event

    def _push_due(self):
        """An attention event also goes out over ntfy when it is configured and outside quiet hours."""
        return self.enabled and not self.quiet_now()

    async def cycle(self, runtime):
        """One pass over the runtime's connected sessions, as of the status hub's last tick. A failing hub
        judges no attention, so nothing is announced until it recovers."""
        live = [n for n, e in runtime.sessions.items() if e.get('connection') == 'connected']
        for name in set(self.sessions) - set(live):
            self.forget(name)
        if not runtime.hub.fresh:
            return
        for name in live:
            node = runtime.hub.nodes.get(name)
            if node is None:
                continue  # not judged yet: the next tick has it
            try:
                await self.observe(name, node)
            except Exception as exc:  # one session must not stop the others
                print('notify: %s: %s' % (name, type(exc).__name__), flush=True)

    async def _send_ntfy(self, name, event):
        headers = {'Title': _title(name, event), 'Tags': 'hourglass'}
        link = store.public_view_url(name)
        if event.get('pm'):
            link = store.public_view_url(event['pm'], child=name, prompt=event['prompt_id'])
        if link:
            headers['Click'] = link
        if self.config.token:
            headers['Authorization'] = 'Bearer ' + self.config.token
        try:
            async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=10)) as http:
                async with http.post(f'{self.config.url}/{self.config.topic}', data='Needs you', headers=headers) as resp:
                    if resp.status >= 300:
                        print(f'notify: ntfy answered {resp.status} for {name}', flush=True)
        except Exception as exc:  # never log the exception text: it can echo the URL or headers
            print(f'notify: ntfy request failed for {name}: {type(exc).__name__}', flush=True)


def _title(name, event):
    """`<session> needs a plan approval`, `<session>: PR ready for review`: the reason, never its text."""
    if event.get('prompt_type'):
        return f"{name} needs {PROMPT_LABELS.get(event['prompt_type'], 'your input')}"
    if event['reason'] in REASON_TITLES:
        return f"{name}: {REASON_TITLES[event['reason']]}"
    return f'{name} needs you'
