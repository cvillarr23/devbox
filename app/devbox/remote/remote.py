#!/usr/bin/env python3
"""User-scoped remote helper. JSON-lines control and raw TCP forwarding."""
import argparse
import base64
import json
import os
import select
import shutil
import socket
import subprocess
import sys
import time
import uuid
from pathlib import Path

from devbox.paths import APP_ROOT

ROOT = APP_ROOT
os.environ.setdefault('DEVBOX_STATE_DIR', str(Path.home() / '.local/state/devbox'))
sys.path.insert(0, str(ROOT))
from devbox.agents import agent_process
from devbox.agents import git_status
from devbox.agents import listen_ports
from devbox.agents import agent_state
from devbox.store import devbox_store as store
from devbox.runtime import spawn as child_session
from devbox.messaging import messages
from devbox import usage
from devbox.store import counter_spool
from devbox.store import pane_layouts


_helper_spool = []  # counters for failures no session owns, returned by the next snapshot


def relay_wait():
    """Seconds a relayed call waits for the gateway: long enough to outlast its restart.

    DEVBOX_RELAY_WAIT overrides the default of two minutes.
    """
    try:
        return max(float(os.environ.get('DEVBOX_RELAY_WAIT', '')), 1)
    except ValueError:
        return 120.0


NOTICE_AFTER = 5  # seconds before the client says it is waiting for the gateway


def queue_request(operation, args):
    session = os.environ.get('DEVBOX_SESSION', os.environ.get('ZELLIJ_SESSION_NAME', ''))
    if not store.valid_name(session):
        raise ValueError('No devbox session; set DEVBOX_SESSION or use --session')
    queue = Path(store.state_dir()) / 'requests'
    queue.mkdir(parents=True, exist_ok=True, mode=0o700)
    ident = uuid.uuid4().hex
    path = queue / (ident + '.json')
    response = queue / (ident + '.response')
    store._atomic_write(str(path), json.dumps({'id': ident, 'session': session, 'operation': operation, 'args': args}))
    try:
        start = time.monotonic()
        deadline, noticed = start + relay_wait(), False
        while time.monotonic() < deadline:
            if not noticed and time.monotonic() - start > NOTICE_AFTER:
                noticed = True
                print('devbox: waiting for devbox gateway…', file=sys.stderr, flush=True)
            if response.exists():
                result = json.loads(response.read_text())
                if 'error' in result:
                    raise RuntimeError(result['error'])
                return result
            time.sleep(.1)
        raise RuntimeError('Devbox control connection is offline; request was not delivered')
    finally:
        path.unlink(missing_ok=True)
        response.unlink(missing_ok=True)


# Operations that act as the user. Only the gateway sends them, over the rpc
# transport it started; agents' CLI and MCP calls reach the gateway through the
# request queue below, which refuses them.
USER_OPERATIONS = ('answer', 'input', 'bao-token', 'gh-token', 'provider-key', 'upload', 'upload-cancel')


def snapshot(names, responses, typing=False):
    queue = Path(store.state_dir()) / 'requests'
    queue.mkdir(parents=True, exist_ok=True, mode=0o700)
    for ident, result in responses.items():
        if len(ident) == 32 and all(c in '0123456789abcdef' for c in ident):
            request = queue / (ident + '.json')
            if request.exists():
                store._atomic_write(str(queue / (ident + '.response')), json.dumps(result))
                request.unlink(missing_ok=True)
    requests = []
    for path in queue.glob('*.json'):
        # Every session's snapshot and every waiting client share this queue, so a
        # listed request can be answered or abandoned before it is read.
        try:
            # A bit past the client's wait, so a request is not dropped while its caller still waits.
            if time.time() - path.stat().st_mtime > relay_wait() + 10:
                path.unlink(missing_ok=True)
                continue
            request = json.loads(path.read_text())
        except FileNotFoundError:
            continue
        if isinstance(request, dict) and request.get('operation') in USER_OPERATIONS:
            # Never relayed: only the user, through the gateway, answers prompts.
            store._atomic_write(str(path.with_suffix('.response')),
                                json.dumps({'error': 'Only the user can do this, from the dashboard'}))
            path.unlink(missing_ok=True)
            continue
        requests.append(request)
    names = [name for name in names if store.valid_name(name)]
    if typing is not False:  # an older gateway sends none; keep what the helper has
        for name in names:
            store.set_typing(name, typing)  # before the states, whose nudges consult it
    discovered = agent_process.processes() if names else []
    listening = listen_ports.scan() if names else None
    states = {name: _session_state(name, discovered, listening) for name in names}
    result = {'states': states, 'requests': requests}
    if _helper_spool:  # new with the `telemetry` feature; the gateway counts them for the snapshot's session
        result['telemetry'] = _helper_spool[:]
        del _helper_spool[:]
    return result


def _checkout(cwd):
    """The origin URL and branch checked out in CWD, asked for by the gateway's PR event watcher."""
    out = {}
    for key, args in (('repo', ['remote', 'get-url', 'origin']), ('branch', ['symbolic-ref', '--short', 'HEAD'])):
        try:
            done = subprocess.run(['git', '-C', os.path.expanduser(cwd), *args], capture_output=True, text=True, timeout=5)
        except (OSError, subprocess.SubprocessError):
            continue
        if done.returncode == 0 and done.stdout.strip():
            out[key] = done.stdout.strip()
    return out


def _session_state(name, discovered, listening):
    """Agent status, unread count, branch and listening ports; nudges idle agents about urgent mail.

    Runs every second, so it only reads what hooks already wrote, never runs git or any
    other process. `branch` is new with the `branch` feature and `ports` with `ports`; an older
    gateway ignores them."""
    status = agent_state.session_status(name, discovered)
    state = {**status, 'unread': messages.unread_count(name), 'branch': store.session_branch(status)}
    summary = usage.for_status(status)
    if summary:  # new with the `usage` feature; absent until a Claude agent has replied
        state['usage'] = summary
    if listening is not None:  # absent where the host can't be scanned: the gateway shows null
        state['ports'] = listening.get(name, [])
    spooled = counter_spool.take(name)
    if spooled:  # new with the `telemetry` feature; the gateway counts them
        state['telemetry'] = spooled
    messages.nudge_due(name, lambda: state)
    return state


def git_state(name, cwd):
    """The `git-status` command: a process of its own, so a slow git never holds up the control connection."""
    if not store.valid_name(name):
        raise ValueError('Invalid session name')
    try:
        return git_status.read_session(agent_state.session_status(name, create=False), cwd)
    except git_status.GitError as exc:
        return {'error': str(exc)}


def attach(name, cwd):
    if not store.valid_name(name):
        raise ValueError('Invalid session name')
    child_session.enter_cwd(cwd)
    os.environ.update(DEVBOX_SESSION=name, BROWSER=str(ROOT / 'bin/devbox-open'),
                      PATH=str(ROOT / 'bin') + ':' + os.environ['PATH'])
    child_session.color_env(os.environ)
    child_session.chrome_device_env(os.environ)
    # Metadata and hooks use the Zellij session name on either side of the relay.
    args = child_session.terminal_command(name, ROOT / 'layout.kdl')
    os.execvp(args[0], args)


def watch(name):
    """The `watch` command: NAME's terminal, read-only."""
    if not store.valid_name(name):
        raise ValueError('Invalid session name')
    sys.exit(child_session.run_watcher(name))


def forward(port):
    port = int(port)
    if not 1 <= port <= 65535:
        raise ValueError('Invalid port')
    with socket.create_connection(('127.0.0.1', port), timeout=10) as sock:
        sock.settimeout(None)
        incoming = True
        while True:
            ready, _, _ = select.select([sock, sys.stdin.buffer] if incoming else [sock], [], [], 120)
            if not ready:
                return
            if sock in ready:
                data = sock.recv(65536)
                if not data:
                    return
                sys.stdout.buffer.write(data)
                sys.stdout.buffer.flush()
            if incoming and sys.stdin.buffer in ready:
                data = os.read(sys.stdin.fileno(), 65536)
                if data:
                    sock.sendall(data)
                else:
                    incoming = False
                    sock.shutdown(socket.SHUT_WR)


def _gh_token(request):
    """The `gh-token` operation: store the gateway's GitHub token in this host's gh, look it up, or log out."""
    from devbox.secrets import gh_token
    if request['action'] == 'write':
        gh_token.write(request['token'])
        return {'ok': True}
    if request['action'] == 'status':
        return gh_token.status()
    if request['action'] == 'logout':
        gh_token.logout()
        return {'ok': True}
    raise ValueError('Unknown gh-token action')


def _running_zellij():
    """The names of the Zellij sessions running here. Raises when Zellij cannot say, unlike spawn.live_sessions:
    no answer must not read as no session."""
    listed = subprocess.run(['zellij', 'list-sessions', '-n'], stdin=subprocess.DEVNULL, capture_output=True,
                            text=True, timeout=5)
    if listed.returncode and 'No active zellij sessions' not in listed.stdout + listed.stderr:
        raise RuntimeError('Could not list the Zellij sessions: %s' % listed.stderr.strip()[:200])
    return {line.split()[0] for line in listed.stdout.splitlines() if line.strip() and '(EXITED' not in line}


def _archive(sessions):
    """The `archive` operation: move the folders of ended SESSIONS ({session, uid}) away. Returns the uids of those
    that failed, for the gateway to send again; one already gone or no longer that session's is done."""
    live, failed = _running_zellij(), []
    for ended in sessions:
        try:
            if ended['session'] in live and store.read_meta(ended['session'])['uid'] == ended['uid']:
                raise ValueError('its Zellij session is still running')  # so its agent may still use the folder
            store.archive_session(ended['session'], ended['uid'])
        except (OSError, ValueError) as exc:
            print('Could not archive %s: %s' % (ended['session'], exc), file=sys.stderr, flush=True)
            failed.append(ended['uid'])
    return {'failed': failed}


def _spawn_key(request):
    """The key of the provider a spawn request's spec names: the one the gateway sent, else read here with the
    OpenBao or Vault login the gateway names, which lives in this home. None for a plan session."""
    spec = request['spec']
    if not spec.get('provider'):
        return None
    if request.get('key') is not None:
        return request['key']
    from devbox.secrets import key_ref
    try:
        return child_session.provider_key(spec, child_session.helper_bao(request.get('bao')))
    except key_ref.KeyRefError as exc:
        raise ValueError(str(exc)) from None


def _provider_models(request):
    """The `provider-models` operation: a provider's model list on this machine's localhost. The key, sent or
    referenced only when the list wants one, is never echoed back."""
    from devbox.runtime import model_sources
    key = request.get('key')
    if key is None and request.get('key_ref'):
        key = _referenced_key(request)
    return model_sources.fetch(request['source'], request['base_url'], key)


def _provider_spend(request):
    """The `provider-spend` operation: what the key at the request's reference has spent. The key is read here,
    where its login lives, and never echoed back."""
    from devbox.runtime import spend_sources
    return spend_sources.fetch(request['base_url'], _referenced_key(request))


def _provider_account_models(request):
    """The `provider-account-models` operation: the models the account of the key at the request's reference can use.
    The key is read here, where its login lives, and never echoed back."""
    from devbox.runtime import model_sources
    return model_sources.fetch_account(request['base_url'], _referenced_key(request))


def _referenced_key(request):
    """The key at REQUEST's reference, read with the OpenBao or Vault login the gateway names, which lives here."""
    from devbox.secrets import key_ref
    try:
        return child_session.provider_key(request, child_session.helper_bao(request.get('bao')))
    except key_ref.KeyRefError as exc:
        raise ValueError(str(exc)) from None


def _features():
    """What this helper can do; `watch` also depends on the target's Zellij."""
    from devbox.install import release
    return [f for f in release.FEATURES if f != 'watch' or child_session.can_watch()]


def rpc(request):
    op = request['operation']
    if op == 'hello':
        missing = [tool for tool in ('zellij', 'python3') if not shutil.which(tool)]
        if missing:
            raise ValueError('Missing dependencies: ' + ', '.join(missing))
        if sys.version_info < (3, 10):
            raise ValueError('python3 on the target is %d.%d; devbox needs 3.10 or newer' % sys.version_info[:2])
        from devbox.install import release
        from devbox.agents import pi_install
        return {'version': release.version(), 'bundle': release.bundle(), 'protocol': release.PROTOCOL,
                'features': _features(), 'pi_extension': pi_install.EXTENSION_VERSION,
                'pi_bridge': pi_install.BRIDGE_VERSION}
    if op == 'doctor':
        from devbox.install import diagnostics
        return diagnostics.report()
    if op == 'snapshot':
        return snapshot(request.get('sessions', []), request.get('responses', {}),
                        request.get('typing', False))
    if op == 'check':
        cwd = os.path.expanduser(request.get('cwd') or os.environ.get('DEVBOX_WORKSPACE') or str(Path.home()))
        if request.get('fallback'):  # restore: a removed worktree falls back to its nearest existing parent
            cwd = str(child_session.existing_dir(cwd)[1])
        if not os.path.isabs(cwd) or not os.path.isdir(cwd):
            raise ValueError('Working directory does not exist on target')
        if os.path.realpath(cwd) != os.path.realpath(Path.home()):  # never pre-trust $HOME
            child_session.trust_under_roots(cwd)
        return {'cwd': cwd}
    if op == 'checkout':
        return _checkout(request['cwd'])
    if op == 'worktree':
        return {'path': child_session.create_worktree(request['cwd'], request['branch'])}
    if op == 'spawn':
        child_session.start_agent(request['session'], request['cwd'], request['spec'], request['prompt'],
                                  _spawn_key(request))
        return {'ok': True}
    if op == 'kill':
        name = request['session']
        if not store.valid_name(name):
            raise ValueError('Invalid session')
        from devbox.messaging import hook_context
        hook_context.drop_mirror(name)  # a session reusing this name must not inject this one's state
        # No pipes: run() with captured output waits for every holder of them, and
        # zellij's server can inherit them, which would hang this helper.
        subprocess.run(['zellij', 'delete-session', '-f', name], stdin=subprocess.DEVNULL,
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=10)
        return {'ok': True}
    if op == 'archive':
        return _archive(request['sessions'])
    if op == 'panes':  # the layout the gateway gives this session, kept for whatever creates it here
        if not store.valid_name(request['session']):
            raise ValueError('Invalid session')
        agent_state.write_panes(request['session'], pane_layouts.parse_spec(request['panes']))
        return {'ok': True}
    if op == 'ensure-session':
        # Recreate the session's zellij detached, resuming its agent as local restore does; a live one is kept.
        if not store.valid_name(request['session']):
            raise ValueError('Invalid session')
        cwd = str(child_session.existing_dir(request.get('cwd'))[1])
        child_session.restore_session(request['session'], cwd, request.get('provider_session'))
        return {'ok': True}
    if op == 'deliver':
        return {'id': messages.deliver(request['session'], request['from'], request.get('pane'),
                                       request['kind'], request['body'], urgent=request.get('urgent'),
                                       as_user=request['from'].get('session') == messages.USER,
                                       refs=request.get('refs'), rollup=request.get('rollup'))}
    if op == 'take-unread':  # an ended session's mail, for its successor
        if not store.valid_name(request['session']):
            raise ValueError('Invalid session')
        taken, left = messages.take_unread(request['session'], request['uid'])
        return {'messages': taken, 'left': left}
    if op == 'meta':  # the gateway's meta.json (parent link, title, messages settings), mirrored here
        if not store.valid_name(request['session']):
            raise ValueError('Invalid session')
        store.replace_meta(request['session'], request['meta'])
        return {'ok': True}
    if op == 'hook-state':  # the gateway's status, Needs-me items and hook settings, mirrored for the hooks here
        from devbox.messaging import hook_context
        if not store.valid_name(request['session']):
            raise ValueError('Invalid session')
        hook_context.write_mirror(request['session'], request['mirror'])
        return {'ok': True}
    if op == 'ack':
        agent_state.ack_done(request['session'])
        return {'ok': True}
    if op == 'upload':  # a chunk of a file the user uploads into the session's working directory
        from devbox.runtime import uploads
        return uploads.write_chunk(request['session'], request['cwd'], request['upload_id'], request['name'],
                                   request['size'], request['offset'], request['data'])
    if op == 'upload-cancel':
        from devbox.runtime import uploads
        return uploads.cancel(request['session'], request['cwd'], request['upload_id'])
    if op == 'bao-token':  # the user's OpenBao or Vault login, delivered by the gateway; the token is never echoed back
        from devbox.secrets import vault_token
        if request['action'] == 'write':
            vault_token.write_token(request['token'])
            return {'ok': True}
        if request['action'] == 'status':
            return vault_token.status(request['addr'], request.get('namespace') or '', request.get('label') or 'OpenBao')
        raise ValueError('Unknown bao-token action')
    if op == 'gh-token':  # the gateway's GitHub login, delivered by the dashboard; the token is never echoed back
        return _gh_token(request)
    if op == 'provider-models':
        return _provider_models(request)
    if op == 'pi-models':  # Pi's own configured provider list on this target
        from devbox.agents import pi_models
        return pi_models.list_models()
    if op == 'provider-spend':
        return _provider_spend(request)
    if op == 'provider-account-models':
        return _provider_account_models(request)
    if op == 'provider-key':  # a provider key checked or saved with this home's OpenBao login; never echoed back
        from devbox.secrets import key_ref
        return key_ref.operation(request)
    if op in USER_OPERATIONS:
        from devbox.agents import prompt_answer
        if not store.valid_name(request['session']):
            raise ValueError('Invalid session')
        if 'typing' in request:  # the gateway's lease right now, newer than the last snapshot's
            store.set_typing(request['session'], request['typing'])
        if op == 'answer':
            return prompt_answer.answer(request['session'], request['prompt_id'], request['answer'])
        return prompt_answer.input_line(request['session'], request['pane'], request['text'])
    raise ValueError('Unknown remote operation')


def _count_exception(request, exc):
    """Count EXC, caught answering REQUEST, as `error.exception{source: helper}`: in the session's spool when the
    request names one, else in the helper's own. Never raises, so a counter cannot hide the error reply."""
    try:
        session = request.get('session') if isinstance(request, dict) else None
        if store.valid_name(session):
            counter_spool.append_exception(session, 'helper', exc)
        elif len(_helper_spool) < counter_spool.MAX_TAKEN:
            _helper_spool.append(counter_spool.exception_record('helper', exc))
    except Exception:
        pass


def _answer(line):
    """The reply to one request line; a failure is counted and answered as an error."""
    request = None
    try:
        if len(line) > 2_000_000:
            raise ValueError('Oversized request')
        request = json.loads(line)
        return rpc(request)
    except Exception as exc:
        _count_exception(request, exc)
        return {'error': str(exc)}


def owner_env():
    """What sessions this helper starts carry, so the shared agent entry and the CLIs reach this
    helper and not a native install on the same account."""
    return {'DEVBOX_APP_DIR': str(ROOT), 'DEVBOX_PYTHON': sys.executable, 'DEVBOX_BIN_DIR': str(ROOT / 'bin')}


def main():
    os.environ.update(owner_env())
    command = sys.argv[1]
    if command == 'rpc':
        for line in sys.stdin:
            print(json.dumps(_answer(line)), flush=True)
    elif command == 'attach':
        attach(sys.argv[2], sys.argv[3])
    elif command == 'watch':
        watch(sys.argv[2])
    elif command == 'git-status':
        print(json.dumps(git_state(sys.argv[2], sys.argv[3])))
    elif command == 'forward':
        forward(sys.argv[2])
    else:
        raise ValueError('Unknown command')


if __name__ == '__main__':
    main()
