#!/usr/bin/env python3
"""Acceptance check for devbox-msg delivery, run INSIDE a devbox (container or pod).

    kubectl -n devbox exec -i deploy/devbox -- env MSG_CHECK_ALLOW=1 python3 - live < tests/smoke/msg_check.py
    kubectl -n devbox exec -i deploy/devbox -- env MSG_CHECK_ALLOW=1 python3 - seed < tests/smoke/msg_check.py
    # restart the pod, then:
    kubectl -n devbox exec -i deploy/devbox -- env MSG_CHECK_ALLOW=1 python3 - verify --cleanup < tests/smoke/msg_check.py

It creates throwaway sessions `msgchk-a` (three agent panes), `msgchk-b` and `msgchk-c` (children of
msgchk-a's third agent) and sends real messages through the real `devbox-msg` CLI and server.

The agents are FAKE: a process called `claude` (so devbox's process detection sees an agent) that reads
lines from its terminal and calls the real `devbox-status hook` command for SessionStart,
UserPromptSubmit and Stop, exactly as Claude Code's hooks do. That is what a devbox with no Claude
login can check. It exercises everything devbox owns (addressing, urgency, the hook JSON, acking, the
nudge typing into a pane, persistence); it does not show that a real Claude or Codex acts on the hook
output.

Phases: `live` (everything but the restart), `seed` + `verify` (messages, links and delivery across a
pod restart). Each phase starts from scratch; `verify` leaves the sessions unless --cleanup.
"""
import argparse
import json
import os
import re
import shlex
import subprocess
import sys
import threading
import time
import urllib.request
from pathlib import Path

APP = os.environ.get('MSGCHK_APP') or ('/opt/devbox/app' if os.path.isdir('/opt/devbox/app') else str(Path(__file__).resolve().parents[2] / 'app'))
sys.path.insert(0, APP)

from devbox.agents import agent_state  # noqa: E402
from devbox.store import devbox_store as store  # noqa: E402
from devbox.messaging import messages  # noqa: E402
from devbox.agents import pane_input  # noqa: E402

A, B, C = 'msgchk-a', 'msgchk-b', 'msgchk-c'
HOME_DIR = Path.home() / 'msgchk'
POINTER = re.compile(r'^1 devbox message from msgchk-\w \(\w+\)$')

AGENT = r'''
import json, os, subprocess, sys, time
LOG, CTL = sys.argv[1], sys.argv[2]
HOOK = ['python3', os.path.join(os.environ['MSGCHK_APP'], 'devbox-status'), 'hook', '--agent', 'claude']
SID = 'fake-%s-%s' % (os.environ['ZELLIJ_SESSION_NAME'], os.environ['ZELLIJ_PANE_ID'])

def log(**item):
    with open(LOG, 'a') as f:
        f.write(json.dumps({'t': time.time(), **item}) + '\n')

def hook(event, **extra):
    payload = {'hook_event_name': event, 'session_id': SID, 'cwd': os.getcwd(), **extra}
    out = subprocess.run(HOOK, input=json.dumps(payload), capture_output=True, text=True).stdout.strip()
    log(event=event, out=json.loads(out) if out else None, **extra)
    return json.loads(out) if out else None

def work():
    try:
        return float(open(CTL).read().strip() or 0)
    except (OSError, ValueError):
        return 0

hook('SessionStart')
while True:
    try:
        line = input()
    except EOFError:
        break
    log(event='input', line=line)
    hook('UserPromptSubmit', prompt=line)
    time.sleep(work())
    result = hook('Stop')
    while result and result.get('decision') == 'block':
        time.sleep(0.5)
        result = hook('Stop', stop_hook_active=True)
'''
LAUNCH = ('import os,sys;'
          'os.execv(sys.executable,["claude",sys.argv[1],sys.argv[2],sys.argv[3]])')


class Fail(AssertionError):
    pass


def refuse_protected(env):
    """Raise unless MSG_CHECK_ALLOW=1: this check creates, messages and deletes sessions, so it must
    only run on a throwaway devbox."""
    if env.get('MSG_CHECK_ALLOW') != '1':
        raise Fail('refusing to run: this creates, messages and deletes sessions, so run it only on a '
                   'throwaway devbox, with MSG_CHECK_ALLOW=1')


def check(ok, what, detail=''):
    if not ok:
        raise Fail('%s %s' % (what, detail))
    print('ok: ' + what, flush=True)


# --- sessions and fake agents ----------------------------------------------

def api(method, path, data=None):
    token = Path(os.environ['DEVBOX_STATE_DIR'], 'access-token').read_text().strip()
    request = urllib.request.Request(
        os.environ.get('MSGCHK_URL', 'http://127.0.0.1:%s' % os.environ.get('DEVBOX_PORT', '7680')) + path,
        method=method, data=json.dumps(data).encode() if data is not None else None,
        headers={'Authorization': 'Bearer ' + token, 'Content-Type': 'application/json'})
    with urllib.request.urlopen(request, timeout=30) as response:
        body = response.read()
    return json.loads(body) if body else None


def sessions():
    return {s['name']: s for s in api('GET', '/api/sessions')}


def hold_terminal(name):
    """Keep a terminal client attached, like an open browser tab: devbox only starts a session's zellij
    when one connects, and the nudge types into the attached client's focused pane."""
    import asyncio
    import aiohttp
    uid = sessions()[name]['uid']

    async def hold():
        async with aiohttp.ClientSession() as client:
            async with client.ws_connect('http://127.0.0.1:%s/s/%s/ws' % (os.environ.get('DEVBOX_PORT', '7680'), uid), protocols=['tty']) as ws:
                await ws.send_str(json.dumps({'AuthToken': '', 'columns': 100, 'rows': 30}))
                async for _ in ws:
                    pass

    threading.Thread(target=lambda: asyncio.run(hold()), daemon=True).start()
    wait('zellij session %s' % name, lambda: name in subprocess.run(
        ['zellij', 'list-sessions', '--no-formatting', '--short'], capture_output=True, text=True).stdout.split(), 30)


def agents(name):
    return {a['pane']: a for a in agent_state.session_status(name)['agents']}


def log_of(name, pane):
    path = HOME_DIR / ('%s-%s.log' % (name, pane))
    return [json.loads(line) for line in path.read_text().splitlines()] if path.exists() else []


def inputs(name, pane):
    return [e['line'] for e in log_of(name, pane) if e['event'] == 'input']


def wait(what, condition, timeout=30, every=.5):
    end = time.time() + timeout
    while time.time() < end:
        value = condition()
        if value:
            return value
        time.sleep(every)
    raise Fail('timed out waiting for ' + what)


def start_agent(name):
    """A fake agent in a new pane of NAME; return its pane id."""
    before = set(agents(name))
    HOME_DIR.mkdir(exist_ok=True)
    (HOME_DIR / 'agent.py').write_text(AGENT)
    (HOME_DIR / 'work').write_text('1')
    env = f'MSGCHK_APP={shlex.quote(APP)} DEVBOX_STATE_DIR={shlex.quote(os.environ["DEVBOX_STATE_DIR"])}'
    # The pane's shell expands ZELLIJ_PANE_ID, which is only known once the pane exists.
    wrapper = ('exec env %s python3 -c %s %s "%s/%s-$ZELLIJ_PANE_ID.log" %s'
               % (env, shlex.quote(LAUNCH), shlex.quote(str(HOME_DIR / 'agent.py')), HOME_DIR, name,
                  shlex.quote(str(HOME_DIR / 'work'))))
    subprocess.run(['zellij', '-s', name, 'action', 'new-pane', '--', 'sh', '-c', wrapper],
                   check=True, capture_output=True, timeout=20)
    return wait('a fake agent to register in ' + name, lambda: next(iter(set(agents(name)) - before), None))


def setup(count):
    """Throwaway sessions: A with COUNT agents, B and C one each, both children of A's last agent."""
    teardown()
    for name in (A, B, C):
        api('POST', '/api/sessions', {'name': name})
    wait('sessions', lambda: all(n in sessions() for n in (A, B, C)))
    for name in (A, B, C):
        hold_terminal(name)
    panes = {A: [start_agent(A) for _ in range(count)], B: [start_agent(B)], C: [start_agent(C)]}
    for name in (B, C):
        store.update_meta(name, {'parent': '%s:%s' % (A, panes[A][-1])})
    return panes


def teardown():
    for name in (A, B, C):
        try:
            api('DELETE', '/api/sessions/' + name)
        except Exception:
            pass
    subprocess.run(['rm', '-rf', str(HOME_DIR)], check=False)


# --- the real CLI, as a sender --------------------------------------------

def msg(sender, pane, *args):
    """Run `devbox-msg ARGS` as the agent at SENDER:PANE (identity comes from Zellij's env)."""
    env = {k: v for k, v in os.environ.items()
           if not k.startswith(('DEVBOX_SESSION', 'CLAUDE_CODE', 'CODEX_', 'ZELLIJ'))}
    env.update(ZELLIJ_SESSION_NAME=sender, ZELLIJ_PANE_ID=str(pane))
    return subprocess.run(['devbox-msg', *args], env=env, capture_output=True, text=True, timeout=60)


def send(sender, pane, to, kind, body, *flags):
    result = msg(sender, pane, 'send', to, '--kind', kind, *flags, body)
    check(result.returncode == 0, 'send %s from %s:%s' % (to, sender, pane), result.stderr + result.stdout)
    return result.stdout.strip()


def bodies(name, pane=None, unread=False):
    return [m['body'] for m in messages.inbox(name, pane, unread=unread)]


def type_prompt(name, pane, text):
    check(pane_input.type_line(name, pane, text), 'typed "%s" into %s:%s' % (text, name, pane))


# --- checks ----------------------------------------------------------------

def check_addressing(p):
    pa, pb, pc = p[A], p[B][0], p[C][0]
    last = pa[-1]
    refused = msg(B, pb, 'send', A, '--kind', 'update', 'to nobody in particular')
    check(refused.returncode != 0 and all(x in refused.stderr for x in pa),
          'send SESSION to a session with 3 agents is refused and lists every pane', refused.stderr)
    check(not bodies(A), 'nothing was typed or stored for the refused send', str(bodies(A)))
    send(B, pb, '%s:%s' % (A, pa[1]), 'update', 'for pane one')
    check(bodies(A, pa[1]) == ['for pane one'] and not bodies(A, pa[0]) and not bodies(A, last),
          'SESSION:PANE reaches only that pane', str(messages.inbox(A)))
    send(B, pb, 'parent', 'update', 'to my parent')
    check('to my parent' in bodies(A, last) and 'to my parent' not in bodies(A, pa[0] if pa[0] != last else pa[1]),
          'parent resolves to the parent pane, not the session or an arbitrary pane')
    send(C, pc, 'siblings', 'update', 'to my sibling')
    check(bodies(B) == ['to my sibling'] and not bodies(C), 'siblings reaches b, not the sender')
    out = send(A, last, 'children', 'update', 'to my children')
    check(out.count('\n') == 1 and 'to my children' in bodies(B) and 'to my children' in bodies(C),
          'children reaches both children', out)
    no_children = msg(A, pa[0], 'send', 'children', '--kind', 'update', 'x')
    check(no_children.returncode != 0 and 'no children' in no_children.stderr,
          'a pane with no children gets nothing for `children` (links belong to the pane)', no_children.stderr)
    send(C, pc, B, 'update', 'bare session, single agent')
    check('bare session, single agent' in bodies(B, p[B][0]), 'SESSION reaches its only agent')
    for name in (A, B, C):
        messages.ack(name)


def check_quiet_delivery(p):
    pb, pc = p[B][0], p[C][0]
    send(C, pc, B, 'update', 'fyi from c')
    type_prompt(B, pb, 'first prompt')
    wait('the quiet message to be delivered', lambda: not bodies(B, unread=True))
    prompt = next(e for e in log_of(B, pb) if e['event'] == 'UserPromptSubmit')
    context = json.dumps(prompt['out'])
    check('additionalContext' in context and 'fyi from c' in context and 'kind=update' in context,
          'a quiet message arrives as additionalContext on the next prompt and is acked', context)


def check_stop_block(p):
    pb, pc = p[B][0], p[C][0]
    Path(HOME_DIR, 'work').write_text('8')
    wait('b to finish its first turn', lambda: agents(B)[pb]['state'] == 'done')
    try:
        type_prompt(B, pb, 'long task')
        wait('b to be working', lambda: agents(B)[pb]['state'] == 'working')
        send(C, pc, B, 'question', 'A or B?')
        wait('the Stop that follows the block', lambda: any(e.get('stop_hook_active') for e in log_of(B, pb)), 40)
    finally:
        Path(HOME_DIR, 'work').write_text('1')
    stops = [e for e in log_of(B, pb) if e['event'] == 'Stop']
    blocks = [e for e in stops if e['out'] and e['out'].get('decision') == 'block']
    check(len(blocks) == 1 and 'A or B?' in blocks[0]['out']['reason'],
          'the Stop hook blocks once on an urgent unread message', json.dumps(stops))
    check(stops[-1]['out'] is None and stops[-1].get('stop_hook_active') is True and len(stops) >= 2,
          'the next Stop (stop_hook_active) is allowed: no block loop')


def check_nudge(p):
    pa, pb, pc = p[A], p[B][0], p[C][0]
    # Urgent: kind default (blocker) to b, `--urgent` on an update to pane 0 of a. Not urgent: `--quiet` on a
    # question to c, a plain update to pane 1 of a. Pane 2 of a gets nothing. Nobody is working.
    for name, pane in ((A, pa[0]), (A, pa[1]), (A, pa[2]), (B, pb), (C, pc)):
        wait('%s:%s idle' % (name, pane), lambda: agents(name)[pane]['state'] in ('idle', 'done'))
    before = {(n, q): len(inputs(n, q)) for n, q in ((A, pa[0]), (A, pa[1]), (A, pa[2]), (B, pb), (C, pc))}
    start = time.time()
    send(C, pc, B, 'blocker', 'stuck on b')
    send(C, pc, '%s:%s' % (A, pa[0]), 'update', 'merge done, rebase', '--urgent')
    send(B, pb, C, 'question', 'naming nit', '--quiet')
    send(B, pb, '%s:%s' % (A, pa[1]), 'update', 'plain update')
    wait('idle agents to be nudged', lambda: len(inputs(B, pb)) > before[B, pb] and len(inputs(A, pa[0])) > before[A, pa[0]],
         messages.nudge_after() + messages.batch_window() + 45)
    waited = time.time() - start
    check(waited >= min(messages.nudge_after(), 20), 'the nudge waited for nudge_after (%.0fs)' % waited)
    time.sleep(12)
    for key, expected in {(B, pb): 1, (A, pa[0]): 1, (A, pa[1]): 0, (A, pa[2]): 0, (C, pc): 0}.items():
        got = inputs(*key)[before[key]:]
        check(len(got) == expected and all(POINTER.match(line) for line in got),
              'nudge to %s:%s typed %d pointer line(s)' % (*key, expected), str(got))
    check(not bodies(B, unread=True) and not bodies(A, pa[0], unread=True),
          'the nudged agents read and acked their messages')
    check(bodies(C, unread=True) == ['naming nit'] and bodies(A, pa[1], unread=True) == ['plain update'],
          'quiet and inbox-only messages stay unread without a nudge')


def run_live(args):
    panes = setup(3)
    print('panes: %s' % json.dumps(panes))
    try:
        check_addressing(panes)
        check_quiet_delivery(panes)
        check_stop_block(panes)
        check_nudge(panes)
    finally:
        if not args.keep:
            teardown()


def run_seed(args):
    panes = setup(3)
    pa, pb = panes[A], panes[B][0]
    send(C, panes[C][0], '%s:%s' % (A, pa[1]), 'update', 'survives restart, to a pane')
    send(C, panes[C][0], B, 'blocker', 'survives restart, urgent')
    send(B, pb, 'parent', 'update', 'survives restart, to the parent pane')
    (HOME_DIR / 'seed.json').write_text(json.dumps(panes))
    print('seeded: %s' % json.dumps(panes))
    print('now restart the pod, then run the verify phase')


def run_verify(args):
    panes = json.loads((HOME_DIR / 'seed.json').read_text())
    for name in (A, B, C):
        check(name in sessions(), 'session %s is still listed after the restart' % name)
    check(store.read_meta(B)['parent'] == '%s:%s' % (A, panes[A][-1]), 'the parent link (with its pane) survived')
    check(bodies(A, panes[A][1]) == ['survives restart, to a pane'], 'the pane-addressed message is still in the inbox')
    check(bodies(B) == ['survives restart, urgent'], 'the urgent message is still unread')
    for name in (A, B, C):
        if sessions()[name]['connection'] in ('stopped', 'disconnected'):
            api('POST', '/api/sessions/%s/reconnect' % name, {})
    wait('restored sessions to be connected', lambda: all(sessions()[n]['connection'] == 'connected' for n in (A, B, C)), 60)
    HOME_DIR.mkdir(exist_ok=True)
    pane = start_agent(B)
    wait('the urgent message to be delivered to the restored session',
         lambda: not bodies(B, pane, unread=True), 20)
    session_start = [e for e in log_of(B, pane) if e['event'] == 'SessionStart'][-1]
    check('survives restart, urgent' in json.dumps(session_start['out']),
          'the unread message is delivered as context when the restored agent starts')
    old = panes[B][0]
    print('%s: pane before restart %s, after %s%s' % (B, old, pane, '' if old == pane else
          ' (differs: a message addressed to the old pane would not reach it)'))
    if args.cleanup:
        teardown()


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('phase', choices=['live', 'seed', 'verify'])
    parser.add_argument('--keep', action='store_true', help='live: leave the sessions in place')
    parser.add_argument('--cleanup', action='store_true', help='verify: remove the sessions afterwards')
    args = parser.parse_args()
    try:
        refuse_protected(os.environ)
        os.environ.setdefault('DEVBOX_STATE_DIR', '/data/state')
        {'live': run_live, 'seed': run_seed, 'verify': run_verify}[args.phase](args)
    except Fail as error:
        print('FAIL: %s' % error, file=sys.stderr)
        sys.exit(1)
    print('%s: passed' % args.phase)
