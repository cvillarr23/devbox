#!/usr/bin/env python3
"""Agent-facing CLI. Uses a private Unix socket locally and a relay remotely."""
import argparse
import http.client
import json
import os
import re
import socket
import subprocess
import sys
import time
import urllib.parse
from pathlib import Path

from devbox.paths import APP_ROOT


HELPER = Path.home() / '.local/share/devbox/remote.py'


def control_socket():
    return os.environ.get('DEVBOX_SOCKET', '/tmp/devbox-control.sock')


def use_relay_without_socket():
    """Switch to the helper relay when the gateway socket is absent but a helper is installed.

    That is a workers pod: commands run there by absolute path (/opt/devbox/bin/devbox,
    the image's MCP server) lack the helper shims' DEVBOX_REMOTE=1. Wherever a server
    listens on the socket (single pod, local), nothing changes. A native Mac gateway sets
    DEVBOX_NATIVE=1: a helper there belongs to a gateway reaching the Mac over SSH, and a
    stopped native gateway should say so rather than relay to that one.
    """
    if os.environ.get('DEVBOX_NATIVE') == '1':
        return
    if os.environ.get('DEVBOX_REMOTE') != '1' and not socket_listening() and HELPER.is_file():
        os.environ['DEVBOX_REMOTE'] = '1'


def use_target_state():
    """On a target, default the state directory to the helper's own, for commands that read session files there.

    A shell the helper did not start lacks DEVBOX_STATE_DIR, and the gateway's default (/data) is not there."""
    if os.environ.get('DEVBOX_REMOTE') == '1':
        os.environ.setdefault('DEVBOX_STATE_DIR', str(Path.home() / '.local/state/devbox'))


def socket_listening():
    """A socket file nobody serves (a crashed server, a test run) counts as absent."""
    probe = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    try:
        probe.connect(control_socket())
        return True
    except OSError:
        return False
    finally:
        probe.close()


class UnixHTTP(http.client.HTTPConnection):
    def connect(self):
        self.sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self.sock.settimeout(self.timeout)
        self.sock.connect(control_socket())


_calling = {'command': None}  # the command line's own name, set once argparse has parsed it


def client():
    """Who is calling the gateway, for its feature counts: `mcp` inside the MCP server, else `cli`."""
    return 'mcp' if os.environ.get('DEVBOX_CLIENT') == 'mcp' else 'cli'


def command():
    """The command or MCP tool this call is for, for X-Devbox-Command: only its name, never an argument. None
    when it isn't known."""
    return os.environ.get('DEVBOX_MCP_TOOL') if client() == 'mcp' else _calling['command']


def name_command(name, args):
    """Remember the command NAME, plus the action of its parsed ARGS where it has one (`msg.send`), for command()."""
    action = next((getattr(args, field) for field in ('action', 'what') if isinstance(getattr(args, field, None), str)), None)
    _calling['command'] = f'{name}.{action}' if action else name


def _headers():
    named = command()
    return {'Content-Type': 'application/json', 'X-Devbox-Client': client(), **({'X-Devbox-Command': named} if named else {})}


def request(path, data=None):
    connection = UnixHTTP('localhost', timeout=75)
    try:
        try:
            connection.request('POST' if data is not None else 'GET', path,
                               body=json.dumps(data) if data is not None else None,
                               headers=_headers())
        except (FileNotFoundError, ConnectionRefusedError):
            raise RuntimeError(_unreachable()) from None
        response = connection.getresponse()
        raw = response.read()
        try:
            result = json.loads(raw)
        except ValueError:  # an older gateway answers a route it lacks with plain text
            raise RuntimeError(f'Unexpected answer from the gateway (HTTP {response.status}); it may be older than this CLI') from None
        if response.status >= 400:
            raise RuntimeError(result.get('error', 'Request failed'))
        return result
    finally:
        connection.close()


def _unreachable():
    message = f'Cannot reach devbox: no server on the control socket {control_socket()}'
    if HELPER.is_file():  # a native gateway that is stopped (see use_relay_without_socket)
        return message + '; this command needs the gateway on this machine to be running'
    return message + f' and no helper relay at {HELPER}; run this inside a devbox session'


def _on_target():
    """Whether the gateway runs somewhere else: a remote target or a workers pod."""
    return os.environ.get('DEVBOX_REMOTE') == '1'


def _gateway_only(command):
    """Refuse COMMAND on a target: its own state, even where it can be read, is not the gateway's."""
    return fail(f'devbox {command} runs on the machine that hosts the gateway')


def _gateway_read(command, operation, args):
    """The gateway's answer to the read-only OPERATION, relayed from a target through the calling session."""
    use_target_state()  # the request is queued where the helper reads it
    try:
        return invoke(current_session()['session'], operation, args)
    except RuntimeError as exc:
        if str(exc) != 'Unknown operation':
            raise
        raise RuntimeError(f'The gateway is older than this devbox and cannot answer `devbox {command}` from here; '
                           'update devbox on the machine that hosts the gateway') from None


def invoke(session, operation, args):
    if not session:
        raise ValueError('No devbox session; use --session NAME')
    if os.environ.get('DEVBOX_REMOTE') == '1':
        from devbox.remote import remote
        os.environ['DEVBOX_SESSION'] = session
        return remote.queue_request(operation, args)
    import re
    if not re.fullmatch(r'[A-Za-z0-9_-]{1,64}', session):
        raise ValueError('Invalid session name')
    return request(f'/api/sessions/{session}/' + ('notes-command' if operation == 'notes' else operation), args)


def open_url(session, url, target):
    return invoke(session, 'open', {'url': url, 'target': target})


def notes_command(session, action, content=''):
    return invoke(session, 'notes', {'action': action, 'content': content})


def widget_caller(target):
    """(caller session, pane) for `devbox widget`: the detected session, or TARGET when none is detected."""
    try:
        found = current_session()
    except ValueError:
        if not target:
            raise
        return target, None
    return found['session'], found.get('pane')


def _widget_ops(args):
    """The ops of `devbox widget patch`: JSON (an op or a list of ops, - for stdin), or one op from flags."""
    if args.ops is not None:
        ops = json.loads(sys.stdin.read() if args.ops == '-' else args.ops)
        return ops if isinstance(ops, list) else [ops]
    fields = dict(_field(f) for f in args.set or [])
    if args.add:
        return [{'op': 'add', 'fields': fields, **({'id': args.id} if args.id else {})}]
    if args.update or args.remove:
        op = {'op': 'update' if args.update else 'remove', 'id': args.update or args.remove,
              **({'base_v': args.base_v} if args.base_v is not None else {})}
        return [{**op, 'fields': fields} if args.update else op]
    if args.append is not None:
        return [{'op': 'append', 'text': sys.stdin.read() if args.append == '-' else args.append}]
    raise ValueError('give OPS as JSON, or one of --add, --update ID, --remove ID, --append TEXT')


def _field(text):
    key, sep, value = text.partition('=')
    if not sep or not key:
        raise ValueError('--set takes KEY=VALUE')
    return key, value


def _widget_set_args(args):
    """`devbox widget set W`: stdin is the notes text, or JSON items (a list, or {items, base_rev}; other keys, such as a pasted `get`'s widget, are dropped)."""
    body = sys.stdin.read()
    if args.widget == 'notes':
        return {'content': body, **({'base_version': args.base_version} if args.base_version else {})}
    data = json.loads(body)
    data = {k: v for k, v in data.items() if k in ('items', 'base_rev')} if isinstance(data, dict) else {'items': data}
    if args.base_rev is not None:
        data['base_rev'] = args.base_rev
    return data


def run_widget(args):
    caller, pane = widget_caller(args.session)
    request_args = {'action': args.action, 'session': args.session or caller, 'pane': pane}
    if args.action != 'list':
        request_args['widget'] = args.widget
    if args.action == 'get':
        request_args.update(type=args.type, limit=args.limit, scope='subtree' if args.subtree else None)
    elif args.action == 'patch':
        request_args['ops'] = _widget_ops(args)
    elif args.action == 'set':
        request_args.update(_widget_set_args(args))
    result = invoke(caller, 'widget', request_args)
    if args.action == 'get' and 'content' in result and not args.json:
        print(result['content'], end='')
        return
    print(json.dumps(result, indent=2))


def widget_request(action, session=None, **args):
    """One `widget` operation as the detected session (or, with SESSION, on a descendant's widget)."""
    caller, pane = widget_caller(session)
    return invoke(caller, 'widget', {'action': action, 'session': session or caller, 'pane': pane, **args})


def run_needs(args):
    from devbox.widgets import needs
    caller = widget_caller(None)[0]
    if args.action == 'add':
        item = needs.add(widget_request, args.text, args.kind, args.link, args.user_command, args.key)
        print(json.dumps(item, indent=2) if args.json else 'added %s (%s)' % (item['id'], item['kind']))
    elif args.action == 'list':
        found = needs.items(widget_request, args.scope == 'subtree', args.all)
        print(json.dumps(found, indent=2) if args.json else '\n'.join(needs.lines(found, caller)))
    elif args.action == 'merge':
        print('merged under key %s' % needs.merge(widget_request, caller, args.ids, args.key))
    else:
        closed = needs.close(widget_request, caller, args.id, 'done' if args.action == 'done' else 'dismissed', args.note)
        print('%s: %s' % ('done' if args.action == 'done' else 'dismissed', ', '.join(needs.ref(i, caller) for i in closed)))


def run_todo(args):
    from devbox.widgets import todo
    if args.action == 'add':
        item = todo.add(widget_request, args.text, args.start)
        print(json.dumps(item, indent=2) if args.json else 'added %s (%s)' % (item['id'], item['state']))
    elif args.action == 'list':
        found = todo.items(widget_request)
        print(json.dumps(found, indent=2) if args.json else '\n'.join(todo.lines(found)))
    elif args.action == 'complete':
        result = todo.complete(widget_request)
        print('completed %d; still blocked: %s' % (len(result['completed']), ', '.join(result['still_blocked']) or 'none'))
    else:
        change = {'start': todo.start, 'done': todo.done}
        item = todo.block(widget_request, args.id, args.reason) if args.action == 'block' else change[args.action](widget_request, args.id)
        print('%s: %s' % (item['id'], item['state']))


def todo_parser(sub):
    todo = sub.add_parser('todo', help='your plan and progress: the Agent todo list in the session sidebar')
    actions = todo.add_subparsers(dest='action', required=True)
    add = actions.add_parser('add', help='add a step')
    add.add_argument('text')
    add.add_argument('--start', action='store_true', help='begin it now (the step in progress goes back to pending)')
    add.add_argument('--json', action='store_true')
    for name, what in (('start', 'make a step the one in progress'), ('done', 'mark a step done'), ('block', 'mark a step blocked')):
        change = actions.add_parser(name, help=what)
        change.add_argument('id', metavar='ID', help='the step id (t3) or its position in the list')
        if name == 'block':
            change.add_argument('--reason', help='what blocks it, shown beside the step')
    actions.add_parser('complete', help='the plan is finished: mark every pending and in-progress step done (blocked ones stay)')
    list_ = actions.add_parser('list', help='the steps and how many are done')
    list_.add_argument('--json', action='store_true')


def needs_parser(sub):
    needs = sub.add_parser('needs', help="the user's Needs-me list: things only the user can do, check or decide")
    actions = needs.add_subparsers(dest='action', required=True)
    add = actions.add_parser('add', help='ask the user to do, check or decide something')
    add.add_argument('text')
    add.add_argument('--kind', choices=('do', 'check', 'decide'), default='do')
    add.add_argument('--link', metavar='URL', help='an http(s) page the user opens for it')
    add.add_argument('--command', dest='user_command', metavar='CMD', help='a command the user runs (shown with a copy button)')
    add.add_argument('--key', help='a shared key, e.g. bao:fantasy/espn-key: items with the same key are one row, closed together')
    add.add_argument('--json', action='store_true')
    list_ = actions.add_parser('list', help='open items (yours; --scope subtree adds your descendants\')')
    list_.add_argument('--scope', choices=('session', 'subtree'), default='session')
    list_.add_argument('--all', action='store_true', help='include done and dismissed items')
    list_.add_argument('--json', action='store_true')
    for name, what in (('done', 'mark an item done'), ('dismiss', 'mark an item dismissed (no longer needed)')):
        close = actions.add_parser(name, help=what + ', with every open item sharing its key')
        close.add_argument('id', metavar='ID', help='ID, or SESSION/ID for a descendant\'s item')
        close.add_argument('--note', help='a note for the agent that added it')
    merge = actions.add_parser('merge', help='give items one shared key, so they show and close as one')
    merge.add_argument('ids', nargs='+', metavar='ID')
    merge.add_argument('--key', help='the key to share (default: one the items already have)')


def board_request():
    """The detected session's board, from the `board` operation."""
    return invoke(widget_caller(None)[0], 'board', {})


def run_board(args):
    from devbox.widgets import board
    if args.action == 'order':
        board.order(board_request, widget_request, args.sessions)
    elif args.action == 'dep':
        board.dep(board_request, widget_request, 'remove' if args.dep_action == 'rm' else 'add', args.session, args.on, args.note)
    shown = board_request()
    print(json.dumps(shown, indent=2) if args.json else '\n'.join(board.lines(shown)))


def board_parser(sub):
    board = sub.add_parser('board', help="a work manager's board: its efforts in priority order, generated from records")
    actions = board.add_subparsers(dest='action', required=True)
    show = actions.add_parser('show', help='the efforts (PMs) in order with status, workers, PRs and deps, then the decisions')
    order = actions.add_parser('order', help='put these efforts first, in this order (the others keep theirs, after them)')
    order.add_argument('sessions', nargs='+', metavar='PM')
    dep = actions.add_parser('dep', help='record or remove "effort PM waits on effort OTHER"')
    dep.add_argument('dep_action', choices=('add', 'rm'), metavar='add|rm')
    dep.add_argument('session', metavar='PM')
    dep.add_argument('--on', required=True, metavar='OTHER', help='the effort it waits on')
    dep.add_argument('--note', help='add: what it waits for, in a few words')
    for action in (show, order, dep):
        action.add_argument('--json', action='store_true', help='print the board as JSON')


def run_journal(args):
    from devbox.widgets import journal
    if args.action == 'add':
        fields = {'link': args.link, 'pr': journal.pr_ref(args.pr, _origin_url()) if args.pr else None,
                  'command': args.user_command, 'output': _stdin_or(args.output), 'problem': args.problem,
                  'why': args.why, 'tags': args.tags}
        entry = journal.add(widget_request, args.type, _stdin_or(args.text), **fields)
        print(json.dumps(entry, indent=2) if args.json else 'added %s (%s)' % (entry['id'], entry['type']))
        return
    if args.action == 'import':
        return run_journal_import(args)
    found = journal.entries(widget_request, args.type, args.since, args.author, args.scope, args.limit)
    print(json.dumps(found, indent=2) if args.json else '\n'.join(journal.lines(found)))


def run_journal_import(args):
    """Extraction without --proposal; the review with it; the write only with --apply."""
    from devbox.widgets import journal_import
    target = args.session or widget_caller(None)[0]
    notes = widget_request('get', session=target, widget='notes')['content']
    if not args.proposal:
        print(json.dumps(journal_import.extract(notes, _target_origin(target)), indent=2))
        return
    proposal = json.loads(sys.stdin.read() if args.proposal == '-' else Path(args.proposal).read_text())
    checked = journal_import.check(notes, proposal, _target_origin(target))
    if not args.apply:
        print('\n'.join(journal_import.lines(checked)) + '\ndry run: nothing written')
        return
    done = journal_import.apply(journal_import.bound(widget_request, target), checked)
    print('wrote %d journal entries and %d Needs-me items; %d already imported' %
          (len(done['entries']), len(done['needs']), done['already']))


def run_handoff(args):
    from devbox.widgets import journal
    if args.action == 'write':
        written = journal.handoff_write(widget_request, _stdin_or(args.goal), _stdin_or(args.state),
                                        _stdin_or(args.next_steps))
        print(json.dumps(written, indent=2) if args.json else 'status written; journal entry %s' % written['entry']['id'])
        return
    shown = journal.handoff_show(widget_request)
    print(json.dumps(shown, indent=2) if args.json else '\n'.join(journal.handoff_lines(shown, widget_caller(None)[0])))


def _stdin_or(value):
    """VALUE, or stdin when VALUE is -."""
    return sys.stdin.read().strip() if value == '-' else value


def _target_origin(target):
    """The repository URL to name TARGET's bare PR numbers: this checkout's for the caller's own
    session, none for another's (its checkout is not here, so its numbers stay as written)."""
    try:
        return _origin_url() if target == widget_caller(None)[0] else None
    except ValueError:  # no detected session: the explicit target stays usable, its numbers unqualified
        return None


def _origin_url():
    """The current repository's origin URL, to name a bare PR number; None outside a repository."""
    try:
        return subprocess.run(['git', 'remote', 'get-url', 'origin'], capture_output=True, text=True,
                              timeout=5).stdout.strip() or None
    except (OSError, subprocess.SubprocessError):
        return None


def journal_parser(sub):
    from devbox.widgets import widgets
    journal = sub.add_parser('journal', help="the session's journal: timestamped, typed entries of what happened")
    actions = journal.add_subparsers(dest='action', required=True)
    add = actions.add_parser('add', help='add an entry (TEXT - reads stdin)')
    add.add_argument('text', nargs='?', help='Markdown; for a fix, the fix (and --problem the problem)')
    add.add_argument('--type', choices=widgets.JOURNAL_TYPES, default='note')
    add.add_argument('--link', metavar='URL', help='an http(s) page the entry points to')
    add.add_argument('--pr', metavar='N|OWNER/REPO#N', help="a PR; a bare number names one in this checkout's repository")
    add.add_argument('--command', dest='user_command', metavar='CMD', help='a command (shown with a copy button)')
    add.add_argument('--output', metavar='TEXT', help="the command's output, a short snippet (- reads stdin)")
    add.add_argument('--problem', help='fix: the problem it fixed')
    add.add_argument('--why', help='decision: why')
    add.add_argument('--tags', metavar='A,B', help='comma-separated tags')
    add.add_argument('--json', action='store_true')
    import_ = actions.add_parser('import', help="propose journal entries and Needs-me items from a session's notes (nothing is written without --apply)")
    import_.add_argument('--session', help='whose notes to read and whose journal and Needs me get the items: yours, or a descendant\'s (default: yours)')
    import_.add_argument('--proposal', metavar='FILE', help='your classification as JSON (- reads stdin); without it, print the notes as sections to classify')
    mode = import_.add_mutually_exclusive_group()
    mode.add_argument('--dry-run', action='store_true', help='review the proposal and write nothing (the default)')
    mode.add_argument('--apply', action='store_true', help='write the reviewed proposal')
    list_ = actions.add_parser('list', help='entries, oldest first (--scope curated adds your subtree\'s outcomes)')
    list_.add_argument('--type', metavar='A,B', help='only these types; `agent` means plan,progress,blocker,question,handoff')
    list_.add_argument('--since', metavar='WHEN', help='90m, 2h, 3d, 1w or an ISO date')
    list_.add_argument('--author', metavar='WHO', help='agent, user, auto or a session name')
    list_.add_argument('--scope', choices=('session', 'curated', 'subtree'), default='session',
                       help="curated: yours plus your descendants' decisions, PRs, releases, fixes, blockers and hand-offs")
    list_.add_argument('--limit', type=int, default=50, help='the newest N after filtering (0: all)')
    list_.add_argument('--json', action='store_true')


def handoff_parser(sub):
    handoff = sub.add_parser('handoff', help="the session's status block: where the work stands, for the next context")
    actions = handoff.add_subparsers(dest='action', required=True)
    write = actions.add_parser('write', help='replace the status block and add a handoff journal entry')
    write.add_argument('--goal', help='what this session is for (- reads stdin)')
    write.add_argument('--state', help='where the work stands: done, in progress, blocked (- reads stdin)')
    write.add_argument('--next', dest='next_steps', metavar='NEXT', help='the next steps (- reads stdin)')
    write.add_argument('--json', action='store_true')
    show = actions.add_parser('show', help='the status block, open Needs-me items and recent journal: read this after a resume')
    show.add_argument('--json', action='store_true')


def widget_parser(sub):
    widget = sub.add_parser('widget', help="read and write session widget state (needs, todo, journal, notes)")
    actions = widget.add_subparsers(dest='action', required=True)
    actions.add_parser('list', help='the widgets, their fields and current rev')
    get = actions.add_parser('get', help='print a widget (notes print as text)')
    get.add_argument('widget', metavar='WIDGET')
    get.add_argument('--type', help='log widgets: only entries of this type (or several, comma-separated)')
    get.add_argument('--subtree', action='store_true',
                     help="items and logs: this session's and every live descendant's, each tagged with its session")
    get.add_argument('--limit', type=int, help='log widgets: the newest N entries (0: all)')
    get.add_argument('--json', action='store_true', help='notes: print JSON with its version')
    set_ = actions.add_parser('set', help='replace a widget from stdin: JSON items, or the notes text')
    set_.add_argument('widget', metavar='WIDGET')
    set_.add_argument('--base-rev', type=int, help='refuse if the widget changed since this rev')
    set_.add_argument('--base-version', help='notes: refuse if they changed since this version')
    patch = actions.add_parser('patch', help='apply ops: add, update, remove, move (append for notes)')
    patch.add_argument('widget', metavar='WIDGET')
    patch.add_argument('ops', nargs='?', help='JSON op or list of ops; - reads stdin')
    patch.add_argument('--add', action='store_true', help='add one item with the --set fields')
    patch.add_argument('--id', help='with --add: the new item id')
    patch.add_argument('--update', metavar='ID', help='update item ID with the --set fields')
    patch.add_argument('--remove', metavar='ID')
    patch.add_argument('--base-v', type=int, help='refuse if the item changed since this version')
    patch.add_argument('--set', action='append', metavar='KEY=VALUE', help='a field value (repeatable)')
    patch.add_argument('--append', metavar='TEXT', help='notes: append TEXT (- reads stdin)')
    for action in actions.choices.values():
        action.add_argument('--session', help="the session whose widget this is (yours or a descendant's)")


def current_session(explicit=None):
    from devbox.agents.current_session import detect, SessionDetectionError
    try:
        return detect(explicit)
    except SessionDetectionError as exc:
        raise ValueError(str(exc)) from None


def doctor_session(explicit):
    """Detection is optional here: doctor is what you run when detection may be broken."""
    try:
        return current_session(explicit)['session']
    except ValueError:
        if explicit:
            raise
        return None


def run_update(args):
    """devbox update: Update now from a terminal, through the gateway's check and idle gate.

    A native install runs its installer here in the foreground (it may ask for sudo), which
    verifies the release and rolls back one that does not start. Other installs print what to run.
    """
    if _on_target():
        return _gateway_only('update')
    info = request('/api/updates?refresh=1')
    latest = info.get('latest') or {}
    if not info.get('available'):
        print('devbox %s is up to date%s' % (info['current'], ' (%s)' % info['error'] if info.get('error') else ''))
        return 0
    print('devbox %s is available; this is %s. %s' % (latest['version'], info['current'], latest.get('url', '')))
    if args.check:
        return 0
    how = info.get('instructions') or {}
    if info['kind'] != 'native':
        print(how.get('text', ''))
        for command in how.get('commands', []):
            print('  ' + command)
        return 0
    if not info['safe']['ok'] and not args.force:
        print('Not now: %s. --force updates anyway.' % info['safe']['reason'], file=sys.stderr)
        return 1
    if not latest.get('verified') and not args.allow_unverified:
        raise ValueError('%s has no signed checksums; --allow-unverified installs it anyway' % latest['version'])
    if not args.yes and input('Install devbox %s now? [y/N] ' % latest['version']).strip().lower() not in ('y', 'yes'):
        return 1
    return _run_installer(latest['version'], latest.get('verified'))


def run_dotfiles(args):
    """devbox dotfiles status: what Settings > Dotfiles shows. A sync runs the user's code, so only the page starts one."""
    info = _dotfiles_status(args.refresh)
    print(info['text'])
    for name in info.get('files', []):
        print('  ' + name)
    hidden = info.get('file_count', 0) - len(info.get('files', []))
    if hidden > 0:
        print('  and %d more' % hidden)
    if info.get('checked_at'):
        print('Last checked %s' % time.strftime('%Y-%m-%d %H:%M', time.localtime(info['checked_at'])))
    if info.get('running'):
        print('Now: %s' % info['running']['step'])
    elif info.get('last'):
        print('Last %s: %s' % (info['last']['kind'], info['last']['message']))
    return 0


def _dotfiles_status(refresh):
    if _on_target():
        return _gateway_read('dotfiles status', 'dotfiles-status', {'refresh': refresh})
    return request('/api/dotfiles' + ('?refresh=1' if refresh else ''))


def _run_installer(version, verified):
    """The installed release's installer for VERSION, reporting to the file the gateway reads after its restart."""
    installer = APP_ROOT.parent / 'scripts/install-macos.sh'
    status = Path(os.environ.get('DEVBOX_STATE_DIR', '/data')) / 'update-status.json'
    command = ['/bin/bash', str(installer), '--version', version, '--status-file', str(status)]
    code = subprocess.run(command + (['--require-verified'] if verified else [])).returncode
    if code == 3:
        print('devbox %s did not start, so the previous release is back; see the gateway log' % version, file=sys.stderr)
    return code


def run_doctor(args):
    """Remote targets go through the relay when a session is known, else report the target itself.

    The relay only serves requests from a session the server knows, so with no
    session the target's own diagnostics are the most it can give.
    """
    if os.environ.get('DEVBOX_REMOTE') != '1':
        return request('/api/doctor')
    session = doctor_session(args.session)
    if session:
        return invoke(session, 'doctor', {})
    from devbox.install import diagnostics
    return {**diagnostics.report(), 'session': None}


def report_doctor():
    """Doctor data for the report, from the server when it answers, else this machine's own checks."""
    from devbox.install import diagnostics
    try:
        data = run_doctor(argparse.Namespace(session=None))
    except (RuntimeError, OSError):
        return {'reachable': False, 'data': diagnostics.report()}
    return {'reachable': _server_answered(data), 'data': _with_sessions(data)}


def _server_answered(doctor):
    """False for a target's own checks: with no session to relay for, run_doctor never asks the server."""
    return 'session' not in doctor or doctor['session'] is not None


def _with_sessions(doctor):
    """DOCTOR with the `sessions` list the report reads. A relayed answer describes only the calling session, at
    its top level."""
    if 'sessions' in doctor or not doctor.get('session'):
        return doctor
    return {**doctor, 'sessions': [_session_info(doctor)]}


def _session_info(doctor):
    return {'name': doctor['session'], 'connection': doctor.get('connection', 'unknown'),
            'agents': [{'agent': a.get('agent'), 'state': a.get('state')} for a in doctor.get('agents', [])]}


def copy_to_clipboard(text):
    """Put TEXT on the clipboard: pbcopy on a Mac, else OSC 52 through the terminal. False if neither worked."""
    if sys.platform == 'darwin':
        try:
            subprocess.run(['pbcopy'], input=text.encode(), check=True, timeout=5)
            return True
        except (OSError, subprocess.SubprocessError):
            return False
    from devbox.runtime import clipboard
    return len(text.encode()) <= clipboard.MAX_BYTES and clipboard.write_tty(clipboard.osc52(text.encode()))


def _confirmed(args):
    if args.yes:
        return True
    if not sys.stdin.isatty():
        raise ValueError('--issue asks for confirmation; run it in a terminal or pass --yes')
    return input('Open this as a public GitHub issue in your browser? [y/N] ').strip().lower() in ('y', 'yes')


def file_issue(args, sections):
    """Show the exact issue body, ask, then open the prefilled issue in the user's own browser."""
    from devbox.install import report
    selected = [s['id'] for s in sections if s['id'] not in args.skip]
    url, body, full = report.issue(sections, args.title or 'devbox report', selected)
    print(body)
    if not _confirmed(args):
        print('Cancelled; nothing was opened.', file=sys.stderr)
        return 1
    if full is not None:
        print('The report is too long for a link: the issue carries a summary, '
              + ('the full report is on your clipboard; paste it below.' if copy_to_clipboard(full)
                 else 'and no clipboard was available; paste the report above into the issue.'), file=sys.stderr)
    try:
        open_url(current_session(args.session)['session'], url, 'local')
    except (ValueError, RuntimeError, OSError):
        print(f'Open this link in your browser:\n{url}', file=sys.stderr)
    return 0


def run_report(args):
    from devbox.install import report
    sections = report.build(report_doctor(), parse_duration(args.since) if args.since else None, args.names)
    if args.issue:
        return file_issue(args, sections)
    print(report.render(sections, [s['id'] for s in sections if s['id'] not in args.skip], fence=True))
    return 0


def run_stats(args):
    if args.stats_action:
        return run_stats_installs(args)
    try:
        found = _stats_report(args.since, args.install, args.json)
    except RuntimeError as e:
        return fail(str(e))
    print(json.dumps(found, indent=2) if args.json else '\n'.join(stats_lines(found)))


def _stats_report(since, install, with_days):
    """WITH_DAYS asks a relayed answer for its per-day rows, which only --json prints."""
    if _on_target():
        return _gateway_read('stats', 'stats', {'since': since, 'install': install, 'days': with_days})
    path = '/api/stats?since=%d' % since
    if install:
        path += '&install=' + urllib.parse.quote(install, safe='')
    return request(path)


def fail(message):
    print(message, file=sys.stderr)
    return 1


def run_telemetry(args):
    """`devbox telemetry on|off|pair|unpair|status|show|export`, on the gateway's
    machine. on, off, pair and unpair write the state directly, because the gateway refuses consent changes on
    the control socket; and they refuse inside a session, so an agent can't opt the user in or pair the
    install with a collector it controls. show and export read the gateway. None runs on a target."""
    if _on_target():
        return _gateway_only('telemetry')
    if args.action in ('show', 'export'):
        return run_telemetry_body(args)
    try:
        from devbox.store import stats, stats_pairing  # not in the helper bundle: only the gateway's machine has it
    except ImportError:
        return fail('devbox telemetry runs on the machine that hosts the gateway')
    if args.action != 'status':
        if os.environ.get('DEVBOX_SESSION'):
            return fail('Pair, unpair or turn telemetry on or off from your own terminal or the Settings page, '
                        'not inside a session')
        try:
            _change_telemetry(stats, stats_pairing, args)
        except (ValueError, OSError) as e:
            return fail(str(e))
    preview = next_push_preview() if args.action == 'status' else None
    state = (preview or {}).get('consent') or stats.telemetry_consent()  # the gateway's: a session lacks its env
    print('telemetry: %s (%s)' % ('on' if state['enabled'] else 'off', state['source']))
    if args.action == 'status':
        print('\n'.join(pairing_lines(stats_pairing.view())))
        waiting = days_waiting(preview or {})
        if waiting is not None:
            print('%d days waiting to send' % waiting)


def _change_telemetry(stats, stats_pairing, args):
    """Apply on, off, pair or unpair. The push token and the Access secret come from files, never the command line."""
    if args.action == 'pair':
        if not args.url or not args.token_file:
            raise ValueError('usage: devbox telemetry pair URL --token-file FILE [--access-id ID --access-secret-file FILE]')
        stats_pairing.pair(args.url, _read_secret(args.token_file), args.access_id,
                           _read_secret(args.access_secret_file) if args.access_secret_file else None)
    elif args.action == 'unpair':
        stats_pairing.unpair()
    else:
        stats.set_consent(args.action == 'on')


def _read_secret(path):
    with open(path) as f:
        return f.read().strip()


def pairing_lines(view):
    """`devbox telemetry status`'s pairing lines: the collector, the last and next push and what holds them."""
    if view['unpaired_by_collector']:
        lines = ['unpaired by the collector %s: pair again to keep sending' % view['collector_host']]
    elif not view['paired']:
        return ['not paired: devbox telemetry pair URL --token-file FILE'] + _dev_line(view)
    else:
        lines = ['paired with %s since %s%s' % (view['collector_host'], _stamp(view['paired_at']),
                                                ', with an Access service token' if view['access_set'] else '')]
    lines.append('last push: %s%s' % (_stamp(view['last_push']), ' (%s)' % view['last_result'] if view['last_result'] else ''))
    lines.append('next push: %s' % _stamp(view['next_push']))
    if view['paused_until']:
        lines.append('paused by the collector until %s' % _stamp(view['paused_until']))
    if view['outdated']:
        lines.append('the collector needs a newer devbox: update devbox to keep sending')
    return lines + _dev_line(view)


def _dev_line(view):
    return ['DEVBOX_TELEMETRY_DEV=1: an http:// loopback collector is allowed'] if view['dev'] else []


def next_push_preview():
    """The gateway's next push body plus its consent, or None when the gateway can't be asked."""
    try:
        return request('/api/telemetry/preview')
    except RuntimeError:
        return None


def days_waiting(preview=None):
    """How many closed days the next push (PREVIEW, else asked for) would carry, or None when it isn't known."""
    try:
        rows = (next_push_preview() if preview is None else preview)['rows']
    except (TypeError, KeyError):
        return None
    return sum(1 for row in rows if row['closed'])


def run_telemetry_body(args):
    """`devbox telemetry show [--day D]` prints the next push body as the pusher would send it; `export [--out FILE]`
    writes every kept day in the same shape. Both come from the gateway, which validates the body first."""
    try:
        body = request('/api/telemetry/preview' if args.action == 'show' else '/api/telemetry/export')
    except RuntimeError as e:
        return fail(str(e))
    body = {k: v for k, v in body.items() if k not in ('consent', 'dev')}
    if args.action == 'show' and args.day:
        body['rows'] = [row for row in body['rows'] if row['day'] == args.day]
    text = json.dumps(body, sort_keys=True, indent=2) + '\n'
    if args.action == 'export' and args.out:
        with open(args.out, 'w') as f:
            f.write(text)
    else:
        sys.stdout.write(text)


def run_stats_installs(args):
    """`devbox stats installs|add-install|revoke|forget` on the collector's machine. It changes the store directly,
    because the gateway refuses these user actions on the control socket; and it refuses inside a session, so an
    agent can't pair an install or delete one's rows."""
    if _on_target():
        return _gateway_only('stats %s' % args.stats_action)
    try:
        from devbox.store import stats_collector  # not in the helper bundle: only the gateway's machine has it
    except ImportError:
        return fail('devbox stats %s runs on the machine that hosts the gateway' % args.stats_action)
    if args.stats_action == 'installs':
        print('\n'.join(install_lines(stats_collector.installs())))
        return 0
    if os.environ.get('DEVBOX_SESSION'):
        return fail('Add, revoke or forget installs from your own terminal or the Settings page, not inside a session')
    try:
        print(_change_install(stats_collector, args))
    except (ValueError, LookupError) as e:
        return fail(str(e))
    return 0


def _change_install(stats_collector, args):
    """Apply one of add-install, revoke and forget; the line that says what happened."""
    if args.stats_action == 'add-install':
        token = stats_collector.add(args.name)
        return ('Added %s. Its push token, shown only this once:\n\n  %s\n\n'
                'Pair the other gateway with it and this gateway\'s URL. Turn on collecting in Settings > Telemetry.'
                % (args.name, token))
    if args.stats_action == 'revoke':
        stats_collector.revoke(args.name)
        return 'Revoked %s: its next push gets 401. Its rows stay until devbox stats forget %s.' % (args.name, args.name)
    stats_collector.forget(args.name, args.keep_token)
    return 'Forgot %s: its rows are deleted%s.' % (args.name, ', its token kept' if args.keep_token else ' and its token revoked')


def install_lines(installs):
    """`devbox stats installs` as text: one line per install the collector knows."""
    if not installs:
        return ['No installs. Add one with: devbox stats add-install NAME']
    lines = ['%-20s %-10s %-11s %-7s %-6s %s' % ('NAME', 'VERSION', 'DEPLOY', 'OS', 'TOKEN', 'LAST PUSH')]
    for i in installs:
        seen = i.get('last_install') or {}
        lines.append('%-20s %-10s %-11s %-7s %-6s %s' % (i['name'], seen.get('devbox_version', '-'), seen.get('deploy', '-'),
                                                         seen.get('platform', '-'), 'yes' if i['token'] else 'no',
                                                         _stamp(i.get('last_push'))))
    return lines


def _model_lines(cost):
    """One line per Claude family or model id, the column as wide as the longest."""
    width = max([11] + [len(model) for model in cost['tokens']])
    return ['  %-*s %-9s %s' % (width, model, _model_cost(cost, model), _token_line(tokens))
            for model, tokens in sorted(cost['tokens'].items())]


def _model_cost(cost, model):
    """`unknown` while any of MODEL's tokens has no known price: a part sum would read as its cost."""
    if (cost.get('unpriced') or {}).get(model) == 'unknown':
        return 'unknown'
    return _usd(cost['by_family'].get(model))


def _stamp(seconds):
    if not seconds:
        return 'never'
    import datetime
    return datetime.datetime.fromtimestamp(seconds, datetime.timezone.utc).strftime('%Y-%m-%d %H:%M UTC')


def stats_lines(found):
    """`devbox stats` as text: sessions, cost and reliability from the gateway's summary."""
    summary = found['summary']
    sessions, cost, reliability = summary['sessions'], summary['cost'], summary['reliability']
    lines = ['Last %d days (UTC). Costs are estimates at list prices; %s' % (found['since'], _origin(found.get('install'))),
             'Install: %s' % (found.get('install') or 'this'), '',
             '%-13s %d%s' % ('Sessions', sessions['total'], _breakdown(sessions['by_role'])),
             '%-13s %s' % ('Agents', _pairs(sessions['by_agent']) or '-'),
             '%-13s p50 %s, p90 %s' % ('Lifetime', _duration(sessions['lifetime_seconds']['p50']),
                                         _duration(sessions['lifetime_seconds']['p90'])),
             '%-13s %d' % ('PRs merged', sessions['prs_merged']), '',
             '%-13s %s%s, per merged PR %s' % ('Cost', _usd(cost['usd']), _breakdown(cost['by_role'], _usd),
                                               _usd(cost['per_merged_pr']))]
    lines += _model_lines(cost)
    lines += ['', '%-13s per 100 sessions (count)' % 'Reliability']
    lines += ['  %-18s %7s  (%s)' % (kind, _rate(reliability['per_100_sessions'].get(kind)), count)
              for kind, count in reliability['counts'].items()]
    lines += _failure_lines(reliability)
    lines += _skill_lines(summary.get('skills') or {})
    tick = reliability['tick']
    lines += ['', '%-13s p50 %s, p95 %s, %d failed of %d' % ('Status tick', _ms(tick['p50']), _ms(tick['p95']),
                                                            tick['failures'], tick['count'])]
    return lines


def _origin(install):
    if install in (None, 'this'):
        return 'nothing leaves this machine.'
    if install == 'all':
        return 'this install and every install that pushes its daily totals here.'
    return 'the daily totals %s pushed here.' % install


def _failure_lines(reliability):
    """What failed, largest first: one line per breakdown that has anything. An older gateway sends none."""
    tools = reliability.get('tool_failures') or {}
    refused = reliability.get('tool_refusals') or {}
    exceptions = {'%s %s' % (source, kind): n for source, kinds in (reliability.get('exceptions') or {}).items()
                  for kind, n in kinds.items()}
    found = (('Stop failures', reliability.get('stop_failures')), ('Failures by tool', tools.get('by_tool')),
             ('Failures by cause', tools.get('by_cause')), ('Refusals by tool', refused.get('by_tool')),
             ('devbox exceptions', exceptions))
    return ['  %-19s %s' % (label, _largest_first(values)) for label, values in found if values]


def _skill_lines(skills):
    """The ten most used skills, then `other`; nothing when no skill was used."""
    if not skills:
        return []
    named = sorted((item for item in skills.items() if item[0] != 'other'), key=lambda item: (-item[1], item[0]))[:10]
    other = [('other', skills['other'])] if 'other' in skills else []
    return ['', '%-13s %s' % ('Skills', ', '.join('%s %s' % item for item in named + other))]


def _largest_first(values):
    return ', '.join('%s %s' % (k, v) for k, v in sorted(values.items(), key=lambda item: (-item[1], item[0])))


def _breakdown(values, show=str):
    return ' (%s)' % ', '.join('%s %s' % (k, show(v)) for k, v in sorted(values.items())) if values else ''


def _pairs(values):
    return ', '.join('%s %s' % (k, v) for k, v in sorted(values.items()))


def _token_line(tokens):
    return '  '.join('%s %s' % (_tokens(tokens.get(kind, 0)), label)
                     for kind, label in (('input', 'in'), ('output', 'out'), ('read', 'cache read'), ('write', 'cache write')))


def _usd(value):
    return '-' if value is None else '$%.2f' % value


def _rate(value):
    return '-' if value is None else '%.1f' % value


def _ms(seconds):
    return '-' if seconds is None else '%d ms' % round(seconds * 1000)


def _tokens(count):
    for scale, unit in ((1e9, 'G'), (1e6, 'M'), (1e3, 'k')):
        if count >= scale:
            return '%.1f%s' % (count / scale, unit)
    return str(int(count))


def _duration(seconds):
    if seconds is None:
        return '-'
    minutes = int(seconds) // 60
    if minutes < 60:
        return '%dm' % minutes if minutes else '%ds' % int(seconds)
    hours, minutes = divmod(minutes, 60)
    if hours < 48:
        return '%dh%02dm' % (hours, minutes) if minutes else '%dh' % hours
    return '%dd%dh' % divmod(hours, 24)


def with_view_url(result):
    from devbox.store import devbox_store
    view_url = devbox_store.public_view_url(result['session'])
    return {**result, 'view_url': view_url} if view_url else result


def spawn_request(args):
    prompt = sys.stdin.read() if args.prompt == '-' else args.prompt
    fields = {'name': args.name, 'environment': args.environment, 'cwd': args.cwd, 'worktree': args.worktree,
              'agent': args.agent, 'model': args.model, 'effort': args.effort, 'permission_mode': args.permission_mode, 'prompt': prompt,
              'provider': getattr(args, 'provider', None),
              'issue': args.issue, 'workflow': getattr(args, 'workflow', None), 'origin_cwd': os.getcwd(),
              'auto_nudge': getattr(args, 'auto_nudge', False), 'auto_approve_plans': getattr(args, 'auto_approve_plans', False)}
    return {k: v for k, v in fields.items() if v}


def spawn_session(data):
    """Spawn a child of the detected session; with no session, a top-level one."""
    try:
        parent = current_session()
    except ValueError:
        parent = None
    if parent:
        return invoke(parent['session'], 'spawn', {**data, 'pane': parent['pane']})
    if os.environ.get('DEVBOX_REMOTE') == '1':
        raise ValueError('No devbox session; run inside one')
    return request('/api/spawn', data)


def run_spawn(args):
    result = spawn_session(spawn_request(args))
    if result.get('warning'):
        print('devbox: warning: ' + result['warning'], file=sys.stderr)
    if result.get('provider'):  # on stderr: scripts read the name and URL from stdout
        print('devbox: model: %s on %s' % (result['model'], result['provider']), file=sys.stderr)
    if args.json:
        print(json.dumps(result, indent=2))
    else:
        print(result['name'])
        print(result['url'])


def list_models(provider=None, environment=None):
    """The models `--model auto` picks from, and the one it picks now, as the gateway's Settings say."""
    asked = {'provider': provider, 'environment': environment}
    return invoke(current_session()['session'], 'models', {k: v for k, v in asked.items() if v})


def run_models(args):
    """`devbox models`: the candidates cheapest first, * on the pick; exits 1 when `--model auto` would be refused."""
    result = list_models(args.provider, args.environment)
    if args.json:
        print(json.dumps(result, indent=2))
    elif result['pick']:
        _print_candidates(result)
    if not result['pick']:
        print('devbox: no model to pick on %s: %s' % (result['provider'], result['reason']), file=sys.stderr)
        sys.exit(1)


def _print_candidates(result):
    print('  %-44s %8s %6s %8s' % ('MODEL', '$/TICKET', 'SCORE', 'CONTEXT'))
    for model in result['candidates']:
        context = _tokens(model['context']) if model['context'] else '-'
        print('%s %-44s %8.2f %6g %8s' % ('*' if model['pick'] else ' ', model['id'], model['cost'], model['score'], context))
    print('* is what --model auto picks on %s now. $/ticket is an estimate; score is %s.'
          % (result['provider'], result['score_source']))


def models_parser(sub):
    models = sub.add_parser('models', help='list the low-cost models --model auto picks from, and the one it picks now')
    models.add_argument('--provider', metavar='ID', help="a provider id; default: the environment's, else the only one devbox can pick on")
    models.add_argument('--environment', metavar='NAME', help="where the session would start; default: a child's")
    models.add_argument('--json', action='store_true')


SUCCEED_FIELDS = ('name', 'agent', 'provider', 'model', 'effort', 'permission_mode', 'notes', 'timeout')


def succeed_session(data, caller=None):
    """Hand the detected session (or CALLER) over to a successor. With a goal, state or next step in DATA the
    hand-off is written first; with none and no status block yet it is refused, since the successor starts
    from that block."""
    from devbox.widgets import journal
    caller = caller or current_session()['session']
    call = _widgets_as(caller)
    if any(data.get(k) for k in ('goal', 'state', 'next')):
        journal.handoff_write(call, data.get('goal'), data.get('state'), data.get('next'))
    elif not journal.status_item(call('get', widget='status')['items']):
        raise ValueError('write a hand-off first (devbox handoff write), or pass --goal, --state or --next')
    return invoke(caller, 'succeed', {k: data[k] for k in SUCCEED_FIELDS if data.get(k) not in (None, '')})


def _widgets_as(caller):
    """widget_request's shape, as CALLER rather than the detected session."""
    return lambda action, session=None, **args: invoke(caller, 'widget', {'action': action, 'session': session or caller, **args})


def run_succeed(args):
    """`devbox succeed`: the successor's name and page, and when this session ends."""
    data = {'name': args.name, 'agent': args.agent, 'provider': args.provider, 'model': args.model, 'effort': args.effort,
            'permission_mode': args.permission_mode, 'notes': _file_or_stdin(args.prompt_file),
            'timeout': parse_duration(args.timeout) if args.timeout else None,
            'goal': _stdin_or(args.goal), 'state': _stdin_or(args.state), 'next': _stdin_or(args.next_steps)}
    result = succeed_session(data, current_session(args.session)['session'])
    if result.get('warning'):
        print('devbox: warning: ' + result['warning'], file=sys.stderr)
    if args.json:
        print(json.dumps(result, indent=2))
        return
    print(result['successor'])
    print(result['url'])
    moved = ', '.join(result['moved']) or 'none'
    print('children moved: %s%s' % (moved, '; not moved yet: ' + ', '.join(result['failed']) if result['failed'] else ''))
    print('this session ends when %s starts, at most %ds from now' % (result['successor'], result['timeout']))


def _file_or_stdin(path):
    """The text of PATH (- reads stdin), or None."""
    if not path:
        return None
    if path == '-':
        return sys.stdin.read()
    with open(path) as f:
        return f.read()


def succeed_parser(sub):
    succeed = sub.add_parser('succeed', help='hand this session over to a new one that takes its children, then end it')
    succeed.add_argument('--name', help='the successor\'s name; default: this name with the next -N')
    succeed.add_argument('--agent', choices=('claude', 'codex', 'pi'), help="default: this session's agent")
    succeed.add_argument('--provider', metavar='ID|plan', help="a provider id, or plan for the Claude plan; default: this session's")
    succeed.add_argument('--model', help='claude on the plan: opus|sonnet|haiku; on a provider: any of its model ids, or auto for a low-cost one')
    succeed.add_argument('--effort', metavar='LEVEL', help='claude: low|medium|high|xhigh|max; codex: minimal|low|medium|high|xhigh; pi: off|minimal|low|medium|high|xhigh|max')
    succeed.add_argument('--permission-mode', choices=('plan', 'auto'), help='claude; default: auto')
    succeed.add_argument('--prompt-file', metavar='FILE|-', help='notes for the successor, added to its hand-off document')
    succeed.add_argument('--goal', help='write the hand-off first: what this session is for (- reads stdin)')
    succeed.add_argument('--state', help='write the hand-off first: where the work stands (- reads stdin)')
    succeed.add_argument('--next', dest='next_steps', metavar='NEXT', help='write the hand-off first: the next steps (- reads stdin)')
    succeed.add_argument('--timeout', metavar='DUR', help='end this session after DUR even if the successor has not started (default 3m)')
    succeed.add_argument('--session', help='override automatic detection')
    succeed.add_argument('--json', action='store_true')


def run_prompt_answer(args):
    """Answer a descendant's plan prompt; exits 1 unless the answer was delivered."""
    if args.choice == 'feedback' and not (args.text or '').strip():
        raise ValueError('--choice feedback needs --text')
    caller = current_session(args.answer_session or args.session)['session']
    result = invoke(caller, 'prompt-answer', {'child': args.child, 'prompt_id': args.prompt_id,
                                              'choice': args.choice, 'text': args.text})
    print(json.dumps(result, indent=2))
    if result.get('result') != 'delivered':
        sys.exit(1)


def run_kill(args):
    """End sessions over the control socket; the server enforces the self guard."""
    caller = current_session()['session']
    data = {'names': args.names, 'self': args.self_, 'children': args.children}
    if not args.names and not args.self_ and not args.children:
        raise ValueError('Name a session to end, or use --self or --children')
    if args.self_:
        data['names'] = [*args.names, caller]
    if args.children and not args.yes:
        plan = invoke(caller, 'kill', {**data, 'dry_run': True})['would_end']
        print('Will end: ' + ', '.join(plan))
        if input('Continue? [y/N] ').strip().lower() not in ('y', 'yes'):
            raise ValueError('Cancelled')
    result = invoke(caller, 'kill', data)
    for name in result['ended']:
        print(f'ended {name}')
    return result


def session_parser(sub):
    session = sub.add_parser('session', help="set this session's title, work item and PRs")
    actions = session.add_subparsers(dest='action', required=True)
    set_ = actions.add_parser('set', help='title, work item (--issue) and PRs shown on the session card and rail')
    set_.add_argument('--title', help='a human title, at most 80 characters')
    set_.add_argument('--issue', help='12, owner/repo#12 or a Jira key like ACME-123; "" clears it')
    set_.add_argument('--pr', action='append', default=[], metavar='OWNER/REPO#N', help='track this PR (repeatable)')
    set_.add_argument('--remove-pr', action='append', default=[], metavar='OWNER/REPO#N', help='stop tracking this PR')
    set_.add_argument('--auto-nudge', action=argparse.BooleanOptionalAction, help='message the agent once each time it stalls')
    set_.add_argument('--auto-approve-plans', action=argparse.BooleanOptionalAction, help="answer the agent's plan prompts without asking")
    set_.add_argument('--session', help='override automatic detection')


def run_session(args):
    """`devbox session set`: change only what the flags name."""
    caller = current_session(args.session)['session']
    data = {'title': args.title, 'issue': args.issue, 'add_pr': args.pr, 'remove_pr': args.remove_pr,
            'auto_nudge': args.auto_nudge, 'auto_approve_plans': args.auto_approve_plans}
    result = invoke(caller, 'session-set', {k: v for k, v in data.items() if v not in (None, [])})
    print(json.dumps(result))
    return result


def merge_ok_request(pr, sha=None, revoke=False, session=None):
    """One `merge-ok` operation as the detected session (or SESSION)."""
    data = {'pr': pr, 'sha': sha, 'revoke': revoke}
    return invoke(current_session(session)['session'], 'merge-ok', {k: v for k, v in data.items() if v})


def run_merge_ok(args):
    """`devbox merge-ok`: a PM's OK on its child's PR, for the "after the PM's OK" merge policy."""
    print(json.dumps(merge_ok_request(args.pr, args.sha, args.revoke, args.session)))


def merge_ok_parser(sub):
    merge_ok = sub.add_parser('merge-ok', help="OK a child's PR at the commit you reviewed, for the merge policy "
                                               "\"after the PM's OK\"")
    merge_ok.add_argument('pr', metavar='PR', help='owner/repo#N or a PR URL')
    which = merge_ok.add_mutually_exclusive_group(required=True)
    which.add_argument('--sha', help='the head commit you reviewed; a later push needs a new OK')
    which.add_argument('--revoke', action='store_true', help='take your OK back')
    merge_ok.add_argument('--session', help='override automatic detection')


def wait_ci_request(action, pr=None, timeout=None, session=None):
    """One `wait-ci` operation as the detected session (or SESSION), with the caller's pane for the message."""
    me = current_session(session)
    pane = me.get('pane') or (None if session else os.environ.get('ZELLIJ_PANE_ID'))  # never ours for another session
    data = {'action': action, 'pr': pr, 'timeout': timeout, 'pane': pane}
    return invoke(me['session'], 'wait-ci', {k: v for k, v in data.items() if v is not None})


def run_wait_ci(args):
    """`devbox wait-ci`: hand a PR's or commit's CI wait to devbox, then end the turn instead of polling."""
    import time
    if args.list:
        waits = wait_ci_request('list', session=args.session)['waits']
        print('\n'.join('%s (until %s)' % (w['ref'], time.strftime('%H:%M', time.localtime(w['deadline'])))
                        for w in waits) or 'no CI waits')
    elif args.cancel:
        cancelled = wait_ci_request('cancel', args.pr, session=args.session)['cancelled']
        print('cancelled ' + ', '.join(cancelled) if cancelled else 'no CI waits')
    else:
        timeout = parse_duration(args.timeout) if args.timeout else None
        wait = wait_ci_request('add', args.pr, timeout, args.session)['wait']
        print('devbox will message you when CI on %s finishes or a check fails; end your turn now' % wait['ref'])


def wait_ci_parser(sub):
    wait_ci = sub.add_parser('wait-ci', help="hand a CI wait to devbox: it messages you when checks finish or one fails")
    wait_ci.add_argument('pr', nargs='?', metavar='PR', help="owner/repo#N, a PR URL or a number, or a commit as "
                         "owner/repo@SHA, BRANCH or TAG; default: this session's PR")
    wait_ci.add_argument('--timeout', metavar='DUR', help='give up and say so after DUR (5m, 2h); default 2h, at most 24h')
    wait_ci.add_argument('--list', action='store_true', help="list this session's CI waits")
    wait_ci.add_argument('--cancel', action='store_true', help='cancel the wait on PR, or all of them without PR')
    wait_ci.add_argument('--session', help='override automatic detection')


def watch_request(action, session=None, **fields):
    """One `watch` operation as the detected session (or SESSION), with the caller's pane for the message."""
    me = current_session(session)
    pane = me.get('pane') or (None if session else os.environ.get('ZELLIJ_PANE_ID'))  # never ours for another session
    data = {'action': action, 'pane': pane, **fields}
    return invoke(me['session'], 'watch', {k: v for k, v in data.items() if v not in (None, '', [])})


def watch_line(watch):
    """One `devbox watch list` line: id, what is watched, until what and until when."""
    import time
    what = watch.get('watch') or 'ci'
    target = watch['ref'] + (' %s' % watch['workflow'] if what == 'run' else '') + (
        '@' + watch['branch'] if watch.get('branch') else '')
    return '%s  %s %s until %s (gives up %s)' % (watch['id'], what if what != 'ci' else 'wait-ci', target,
                                               watch.get('until') or 'ci',
                                               time.strftime('%H:%M', time.localtime(watch['deadline'])))


WATCH_PROMISE = {'merged': 'merges or closes', 'green': 'has green CI', 'red': 'has a failed check',
                 'completed': 'completes', 'finished': 'finishes (sits done or idle with nothing pending, reports done, or ends)',
                 'asks': 'asks (a pending prompt, a question or a blocker)', 'ended': 'ends'}


def run_watch(args):
    """`devbox watch`: hand a wait for a child, a PR or a workflow run to devbox, then end the turn instead of
    polling."""
    if args.what == 'list':
        print('\n'.join(watch_line(w) for w in watch_request('list', args.session)['watches']) or 'no watches')
        return
    if args.what == 'cancel':
        cancelled = watch_request('cancel', args.session, ids=args.ids)['cancelled']
        print('cancelled ' + ', '.join(w['id'] for w in cancelled) if cancelled else 'no watches')
        return
    timeout = parse_duration(args.timeout) if args.timeout else None
    watch = watch_request('add', args.session, what=args.what, target=args.target, until=args.until, timeout=timeout,
                          workflow=getattr(args, 'workflow', None), ref=getattr(args, 'ref', None))['watch']
    label = 'the next %s run in %s' % (watch['workflow'], watch['ref']) if args.what == 'run' else watch['ref']
    print('devbox will message you once when %s %s, or when it gives up; end your turn now'
          % (label, WATCH_PROMISE[watch['until']]))


def watch_parser(sub):
    watch = sub.add_parser('watch', help='hand a wait for a child, a PR or a workflow run to devbox: it messages you once')
    forms = watch.add_subparsers(dest='what', required=True)
    child = forms.add_parser('child', help='until a descendant session finishes, asks something or ends')
    child.add_argument('target', metavar='SESSION')
    child.add_argument('--until', required=True, choices=('finished', 'asks', 'ended'))
    pr = forms.add_parser('pr', help='until the PR is merged, its CI is green, or a check fails')
    pr.add_argument('target', nargs='?', metavar='PR', help="owner/repo#N, a PR URL or a number; default: this session's PR")
    pr.add_argument('--until', required=True, choices=('merged', 'green', 'red'))
    run = forms.add_parser('run', help='until a workflow run completes, such as a release')
    run.add_argument('target', metavar='OWNER/REPO')
    run.add_argument('--workflow', required=True, help="the workflow's name, file name or id")
    run.add_argument('--ref', help='only runs on this branch or tag')
    run.add_argument('--until', required=True, choices=('completed',))
    for form in (child, pr, run):
        form.add_argument('--timeout', metavar='DUR', help='give up and say so after DUR (5m, 2h); default 2h, at most 24h')
    forms.add_parser('list', help="list this session's watches and CI waits")
    cancel = forms.add_parser('cancel', help='cancel the watches with these ids, or all of them')
    cancel.add_argument('ids', nargs='*', metavar='ID')
    for form in forms.choices.values():
        form.add_argument('--session', help='override automatic detection')


def attention_parser(sub):
    attention = sub.add_parser('attention', help="dismiss, snooze or mark seen a session's attention, or set its workflow")
    actions = attention.add_subparsers(dest='action', required=True)
    commands = {'dismiss': 'clear it now; a new cause raises it again',
                'snooze': 'hide it for a while; it comes back at the same level',
                'seen': 'mark it seen (dimmed); it keeps its level', 'unseen': 'undo seen',
                'workflow': 'set the workflow whose steps the session shows'}
    for name, text in commands.items():
        action = actions.add_parser(name, help=text)
        action.add_argument('--session', metavar='NAME', help='your own session (the default) or a descendant')
        action.add_argument('--base-rev', type=int, help="refuse if the attention changed since this rev")
        if name == 'snooze':
            until = action.add_mutually_exclusive_group(required=True)
            until.add_argument('--for', dest='for_', metavar='DUR', help='1h, 30m or 2d')
            until.add_argument('--until', metavar='WHEN', help='tomorrow (09:00 on the gateway) or a unix time')
            until.add_argument('--next-event', action='store_true', help="until the session's next hook event")
        if name == 'workflow':
            action.add_argument('workflow', choices=('ticket', 'spike', 'pm', 'none', 'auto'),
                                help='auto infers it again')


def run_attention(args):
    """`devbox attention ACTION`: as the detected session, on itself or (--session) a descendant. Outside a
    session, --session names the session to act on."""
    try:
        caller = current_session()['session']
    except ValueError:
        caller = None
    target = args.session or caller
    if not target:
        raise ValueError('No devbox session; run inside one or pass --session')
    data = {'action': args.action, 'session': target, 'base_rev': args.base_rev,
            'for': getattr(args, 'for_', None) or getattr(args, 'until', None),
            'next_event': getattr(args, 'next_event', False), 'workflow': getattr(args, 'workflow', None)}
    result = invoke(caller or target, 'attention', {k: v for k, v in data.items() if v not in (None, False)})
    print(json.dumps(result))
    return result


def run_membership(args):
    """`devbox adopt` / `devbox detach`: the server decides who may change which link."""
    caller = current_session(args.session)['session']
    if args.command == 'adopt' and bool(args.parent) == bool(args.child):
        raise ValueError('Use either --parent PM (join a PM) or CHILD (ask to adopt it)')
    data = {'action': args.command, 'session': args.child or '', **({'parent': args.parent} if args.parent else {})}
    result = invoke(caller, 'membership', data)
    if result.get('requested'):
        print(f"asked the user to let {result['child']} join {result['parent']}")
    elif args.command == 'adopt':
        print(f"{result['child']} is now a child of {result['parent']}")
    else:
        print(f"{result['child']} is detached")
    return result


WAIT_STATES = ('done', 'idle', 'waiting', 'working', 'ended')


def parse_duration(text):
    """Seconds from 90, 90s, 5m, 2h."""
    match = re.fullmatch(r'(\d+(?:\.\d+)?)([smh]?)', str(text).strip())
    if not match:
        raise ValueError(f'Invalid duration: {text} (use 90, 90s, 5m or 2h)')
    return float(match.group(1)) * {'': 1, 's': 1, 'm': 60, 'h': 3600}[match.group(2)]


def wait_sessions(caller, names, state, timeout=None, clock=None):
    """Wait for NAMES to reach STATE; the server holds each request (a long-poll
    of at most 20 seconds) and answers when they do, so there is no client
    sleeping. Returns {reached, states, unknown}; reached False means timeout."""
    import time
    clock = clock or time.monotonic
    deadline = None if timeout is None else clock() + timeout
    continuing = False
    while True:
        remaining = None if deadline is None else max(deadline - clock(), 0)
        data = {'names': names, 'state': state, 'continuing': continuing}
        if remaining is not None:
            data['timeout'] = remaining
        result = invoke(caller, 'wait', data)
        if result['reached'] or result['unknown'] or (deadline is not None and clock() >= deadline):
            return result
        continuing = True


def run_wait(args):
    """Exit 0 reached, 1 timeout, 2 unknown session, 3 any other error (so 1 stays "timed out")."""
    try:
        caller = current_session()['session']
        result = wait_sessions(caller, args.names, args.state, parse_duration(args.timeout) if args.timeout else None)
    except (ValueError, RuntimeError, OSError) as exc:
        print(f'devbox: {exc}', file=sys.stderr)
        return 3
    if result['unknown']:
        print('unknown session: ' + ', '.join(result['unknown']), file=sys.stderr)
        return 2
    summary = ' '.join(f'{n}={s}' for n, s in result['states'].items())
    print(('reached ' if result['reached'] else 'timeout ') + summary)
    return 0 if result['reached'] else 1


def bao_elevate_parser():
    parser = argparse.ArgumentParser(
        prog='devbox bao-elevate',
        usage='devbox bao-elevate --reason TEXT [--paths secret/x/*]... [--ttl 1h|8h] [--exec -- COMMAND...]\n'
              '       devbox bao-elevate --exec -- COMMAND...   (use the current elevation)\n'
              '       devbox bao-elevate --revoke')
    parser.add_argument('--reason', help='why you need access; the approver sees it')
    parser.add_argument('--paths', nargs='+', metavar='PATH', help='secret/... paths you need (shown to the approver, not enforced)')
    parser.add_argument('--ttl', help='requested lifetime, for example 1h or 8h (default 1h)')
    parser.add_argument('--revoke', action='store_true', help="revoke this session's elevated token")
    parser.add_argument('--exec', dest='exec_', action='store_true',
                        help='run COMMAND (after --) with BAO_TOKEN/VAULT_TOKEN set from the session token')
    parser.add_argument('--session', help='override automatic detection')
    parser.add_argument('--timeout', type=int, default=180, help='seconds to wait for approval (default 180)')
    return parser


def run_bao_elevate(argv):
    from devbox.secrets import bao_elevate
    command = []
    if '--' in argv:
        i = argv.index('--')
        argv, command = argv[:i], argv[i + 1:]
    parser = bao_elevate_parser()
    args = parser.parse_args(argv)
    if args.exec_ and not command:
        parser.error('--exec needs a command after --')
    if command and not args.exec_:
        parser.error('a command after -- needs --exec')
    if args.revoke and (args.reason or args.exec_):
        parser.error('--revoke stands alone')
    if not (args.revoke or args.reason or args.exec_):
        parser.error('give --reason, --exec -- COMMAND, or --revoke')
    use_target_state()
    session = current_session(args.session)['session']
    try:
        if args.revoke:
            bao_elevate.run_revoke(session, sys.stdout)
            return 0
        if args.reason:
            path, ttl = bao_elevate.run_elevate(session, args.reason, args.paths or [], args.ttl, sys.stderr,
                                                total=args.timeout)
            print(f'elevated token valid for {ttl or "the approved TTL"}, saved to {path} (mode 0600)', file=sys.stderr)
            if not args.exec_:
                print(f'export BAO_TOKEN=$(cat {path})')
                print(f'# or: devbox bao-elevate --exec -- bao kv get secret/...', file=sys.stderr)
        if args.exec_:
            bao_elevate.exec_with_token(session, command)
        return 0
    except bao_elevate.ElevateError as exc:
        print(f'devbox: {exc}', file=sys.stderr)
        return 1


def ssh_elevated_parser():
    parser = argparse.ArgumentParser(
        prog='devbox ssh-elevated',
        usage='devbox ssh-elevated [--reason TEXT] [--ttl 1h|8h] [--path KV_PATH] HOST [-- COMMAND...]',
        description='ssh to HOST with a key read from OpenBao with the elevated token (see devbox bao-elevate)')
    parser.add_argument('host', help='host alias, from the stored config or your ~/.ssh/config')
    parser.add_argument('--reason', help='ask for an elevated token first; the approver sees it')
    parser.add_argument('--ttl', help='requested lifetime with --reason, for example 1h or 8h (default 1h)')
    parser.add_argument('--path', help='KV v2 path of the key (default: $DEVBOX_SSH_ELEVATED_PATH)')
    parser.add_argument('--session', help='override automatic detection')
    parser.add_argument('--timeout', type=int, default=180, help='seconds to wait for approval (default 180)')
    return parser


def run_ssh_elevated(argv):
    from devbox.secrets import bao_elevate
    from devbox.secrets import ssh_elevated
    command = []
    if '--' in argv:
        i = argv.index('--')
        argv, command = argv[:i], argv[i + 1:]
    args = ssh_elevated_parser().parse_args(argv)
    use_target_state()
    session = current_session(args.session)['session']
    try:
        return ssh_elevated.run(session, args.host, command, args.path, args.reason, args.ttl,
                                sys.stderr, args.timeout)
    except bao_elevate.ElevateError as exc:
        print(f'devbox: {exc}', file=sys.stderr)
        return 1


AUTH_URL_RE = re.compile(r'https?://\S+')


def auth_relay_parser():
    parser = argparse.ArgumentParser(prog='devbox auth-relay', usage='devbox auth-relay [--port N] [--session S] -- COMMAND...')
    parser.add_argument('--port', type=int, default=8250, help="loopback port the command's callback listener uses")
    parser.add_argument('--session', help='override automatic detection')
    parser.add_argument('command', nargs=argparse.REMAINDER)
    return parser


def _auth_url(line):
    """The authorization URL on a line of the command's output, or None."""
    match = AUTH_URL_RE.search(line)
    return match.group(0) if match and 'state=' in match.group(0) else None


def _relay_login(session, port, url):
    """Register the pending login, then open its URL in the viewer's browser."""
    try:
        invoke(session, 'auth-register', {'port': port, 'url': url})
    except (ValueError, RuntimeError) as exc:
        print(f'devbox: cannot relay this login: {exc}', file=sys.stderr, flush=True)
        return
    invoke(session, 'open', {'url': url, 'target': 'local'})


def run_auth_relay(args):
    """Run a loopback-callback login with its callback relayed through devbox's public URL."""
    command = args.command[1:] if args.command[:1] == ['--'] else args.command
    if not command:
        raise SystemExit('devbox auth-relay: give the login command after --')
    session = current_session(args.session)['session']
    relayed = False
    with subprocess.Popen(command, stdout=subprocess.PIPE, text=True) as proc:
        for line in proc.stdout:
            print(line, end='', flush=True)
            url = None if relayed else _auth_url(line)
            if url:
                relayed = True
                _relay_login(session, args.port, url)
    return proc.returncode


MSG_USAGE = """devbox-msg send [TO] [--to TO] [--kind KIND] [--urgent | --quiet] TEXT|-
    TO is SESSION, SESSION:PANE, parent, children or siblings.
    --urgent nudges an idle receiver; --quiet only waits in its inbox.
devbox-msg config SESSION [--nudge KIND,...] [--quiet KIND,...] [--reset]
    Which kinds nudge SESSION's idle agents; no options shows the effective set.
devbox-msg inbox [--unread] [--follow] [--json]
devbox-msg ack ID... | --all
devbox-msg who [--json]"""


def _kinds(text):
    return [k.strip() for k in text.split(',') if k.strip()]


def _msg_parser(prog):
    from devbox.messaging import messages
    parser = argparse.ArgumentParser(prog=prog, usage=MSG_USAGE)
    sub = parser.add_subparsers(dest='action', required=True)
    send = sub.add_parser('send')
    send.add_argument('words', nargs='+', metavar='[TO] TEXT')
    send.add_argument('--to')
    send.add_argument('--kind', choices=messages.KINDS, default='update')
    urgency = send.add_mutually_exclusive_group()
    urgency.add_argument('--urgent', dest='urgency', action='store_const', const='urgent')
    urgency.add_argument('--quiet', dest='urgency', action='store_const', const='quiet')
    config = sub.add_parser('config')
    config.add_argument('session')
    config.add_argument('--nudge', type=_kinds)
    config.add_argument('--quiet', type=_kinds)
    config.add_argument('--reset', action='store_true')
    inbox = sub.add_parser('inbox')
    inbox.add_argument('--unread', action='store_true')
    inbox.add_argument('--follow', action='store_true')
    inbox.add_argument('--json', action='store_true')
    ack = sub.add_parser('ack')
    ack.add_argument('ids', nargs='*', type=int)
    ack.add_argument('--all', action='store_true')
    sub.add_parser('who').add_argument('--json', action='store_true')
    return parser


def _msg_identity():
    """Sender identity comes only from detection; send has no --from or --session."""
    me = current_session()
    return me['session'], me['pane'] or os.environ.get('ZELLIJ_PANE_ID')


def _msg_text(args):
    """`send parent hi` and `send --to parent hi` both work; `-` reads stdin."""
    to, words = (args.to, args.words) if args.to else (args.words[0], args.words[1:])
    if not words:
        raise ValueError('give TO and TEXT, or --to TO TEXT')
    return to, sys.stdin.read() if words == ['-'] else ' '.join(words)


def msg_send(to, kind, body, urgency=None):
    """Send as the detected session; the sender is never caller-supplied."""
    session, pane = _msg_identity()
    return invoke(session, 'msg-send', {'from_pane': pane, 'to': to, 'kind': kind, 'body': body,
                                        **({'urgency': urgency} if urgency else {})})


def _msg_send(args):
    to, text = _msg_text(args)
    result = msg_send(to, args.kind, text, args.urgency)
    for item in result['delivered']:
        print(f"{item['to']}: " + (f"#{item['id']} " if item['id'] else '') + item['delivery'])


def _msg_config(args):
    session, _ = _msg_identity()
    result = invoke(session, 'msg-config', {'session': args.session, 'nudge': args.nudge,
                                            'quiet': args.quiet, 'reset': args.reset})
    print(f"{result['session']}: nudges on {', '.join(result['nudges']) or 'nothing'}"
          + (f"  (session setting: {json.dumps(result['setting'])})" if result['setting'] else ''))


def _msg_inbox(args):
    from devbox.messaging import messages
    import time
    session, pane = _msg_identity()
    shown = set()
    while True:
        for message in messages.inbox(session, pane, unread=args.unread):
            if message['id'] not in shown:
                shown.add(message['id'])
                print(json.dumps(message) if args.json else ('  ' if message['read_at'] else '* ') + messages.render(messages.envelope(message)), flush=True)
        if not args.follow:
            return
        time.sleep(1)


def _msg_ack(args):
    from devbox.messaging import messages
    if not args.all and not args.ids:
        raise ValueError('give message ids or --all')
    session, pane = _msg_identity()
    acked = messages.ack(session, pane, None if args.all else args.ids)
    print('acked ' + (', '.join(f'#{i}' for i in acked) if acked else 'nothing'))


def _who_stuck(row):
    stuck = row.get('stuck')
    return f" STUCK ({stuck.get('state')}: {stuck.get('command') or 'a process'})" if stuck else ''


def _msg_who(args):
    session, pane = _msg_identity()
    result = invoke(session, 'msg-who', {'from_pane': pane})
    if args.json:
        print(json.dumps(result, indent=2))
        return
    rows = {r['name']: r for r in result['sessions']}
    lines = [('me', result['me']), ('parent', result['parent'])]
    lines += [('child', c) for c in result['children']] + [('sibling', s) for s in result['siblings']]
    for role, address in lines:
        row = rows.get((address or '').partition(':')[0], {})
        status = row.get('status', 'gone' if address else '')
        unread = f" {row['unread']} unread" if row.get('unread') else ''
        print(f"{role:8} {address or '-':28} {status}{_who_stuck(row)}{unread}")


def msg_main(argv, prog='devbox-msg'):
    use_target_state()  # the inbox is read from where the hooks write it
    parser = _msg_parser(prog)
    # `send parent --kind question TEXT` leaves TEXT after an option, which
    # argparse hands back as extras rather than as more `words`.
    args, extras = parser.parse_known_args(argv)
    if extras and (args.action != 'send' or any(e.startswith('-') and e != '-' for e in extras)):
        parser.error('unrecognized arguments: ' + ' '.join(extras))
    if extras:
        args.words += extras
    name_command('msg', args)
    {'send': _msg_send, 'config': _msg_config, 'inbox': _msg_inbox, 'ack': _msg_ack, 'who': _msg_who}[args.action](args)


def main():
    use_relay_without_socket()
    command = sys.argv[1]
    if command == 'devbox-msg' or (command == 'devbox' and sys.argv[2:3] == ['msg']):
        return msg_main(sys.argv[2:] if command == 'devbox-msg' else sys.argv[3:],
                        'devbox-msg' if command == 'devbox-msg' else 'devbox msg')
    if command == 'devbox' and sys.argv[2:3] == ['auth-relay']:
        sys.exit(run_auth_relay(auth_relay_parser().parse_args(sys.argv[3:])))
    if command == 'devbox' and sys.argv[2:3] == ['bao-elevate']:
        sys.exit(run_bao_elevate(sys.argv[3:]))
    if command == 'devbox' and sys.argv[2:3] == ['ssh-elevated']:
        sys.exit(run_ssh_elevated(sys.argv[3:]))
    if command == 'devbox' and sys.argv[2:3] == ['migrate-sessions']:
        from devbox.store import migrate_sessions
        return migrate_sessions.run(sys.argv[3:])
    parser = argparse.ArgumentParser(prog=command)
    if command == 'devbox-open':
        parser.add_argument('--target', choices=('local', 'remote', 'auto'), default=os.environ.get('DEVBOX_OPEN_TARGET', 'auto'))
        parser.add_argument('--session')
        parser.add_argument('url')
        args = parser.parse_args(sys.argv[2:])
        name_command('open', args)
        args.session = current_session(args.session)['session']
        result = open_url(args.session, args.url, args.target)
    elif command == 'devbox-session':
        parser.add_argument('--session', help='override automatic detection')
        parser.add_argument('--json', action='store_true', help='include pane and detection source')
        args = parser.parse_args(sys.argv[2:])
        result = current_session(args.session)
        if args.json:
            result = with_view_url(result)
        print(json.dumps(result) if args.json else result['session'])
        return
    elif command == 'devbox-notes':
        parser.add_argument('--session')
        parser.add_argument('action', choices=('cat', 'append', 'write', 'path', 'handoff'))
        parser.add_argument('text', nargs='?')
        args = parser.parse_args(sys.argv[2:])
        name_command('notes', args)
        args.session = current_session(args.session)['session']
        if args.action == 'path':
            if os.environ.get('DEVBOX_REMOTE') == '1':
                raise ValueError('Notes live in devbox; use devbox-notes cat')
            from devbox.store import devbox_store
            print(devbox_store.notes_path(args.session))
            return
        content = args.text if args.text not in (None, '-') else sys.stdin.read() if args.action in ('append', 'write') else ''
        result = notes_command(args.session, args.action, content)
        if args.action == 'cat':
            print(result['content'], end='')
            return
        if args.action == 'handoff':
            print(result['handoff'])
            return
    else:
        sub = parser.add_subparsers(dest='command', required=True)
        sub.add_parser('doctor').add_argument('--session', help='override automatic detection')
        report = sub.add_parser('report', help='redacted diagnostics to paste into a chat or a GitHub issue')
        report.add_argument('--since', metavar='DUR', help='only errors newer than DUR (30m, 2h)')
        report.add_argument('--issue', action='store_true', help='open a prefilled public GitHub issue in your browser')
        report.add_argument('--title', help='issue title (with --issue)')
        report.add_argument('--yes', action='store_true', help='with --issue, skip the confirmation')
        report.add_argument('--names', action='store_true', help='show real session names instead of session-N')
        report.add_argument('--no-sessions', dest='skip', action='append_const', const='sessions')
        report.add_argument('--no-errors', dest='skip', action='append_const', const='errors')
        report.add_argument('--session', help='override automatic detection (used to open the browser)')
        report.set_defaults(skip=[])
        stats = sub.add_parser('stats', help='usage, cost and reliability numbers of this install, from local data only')
        stats.add_argument('--since', metavar='DAYS', type=int, default=7, help='the last DAYS UTC days, today included (default 7)')
        stats.add_argument('--install', metavar='NAME', help='numbers of an install that pushes to this gateway, or all for every install (default: this one)')
        stats.add_argument('--json', action='store_true')
        telemetry = sub.add_parser('telemetry', help='pair with a collector, turn sending on or off, show its state, or show and export what would be sent')
        telemetry.add_argument('action', choices=('on', 'off', 'pair', 'unpair', 'status', 'show', 'export'), nargs='?', default='status')
        telemetry.add_argument('url', nargs='?', help="pair: the collector gateway's https:// URL")
        telemetry.add_argument('--token-file', metavar='FILE', help='pair: a file holding the push token from devbox stats add-install')
        telemetry.add_argument('--access-id', metavar='ID', help="pair: the Cloudflare Access service token's client ID")
        telemetry.add_argument('--access-secret-file', metavar='FILE', help="pair: a file holding the Access service token's secret")
        telemetry.add_argument('--day', metavar='YYYY-MM-DD', help='show: only this day of the next push')
        telemetry.add_argument('--out', metavar='FILE', help='export: write to FILE instead of the terminal')
        installs = stats.add_subparsers(dest='stats_action', metavar='{installs,add-install,revoke,forget}')
        installs.add_parser('installs', help='the installs that push their numbers to this gateway')
        add_install = installs.add_parser('add-install', help='let another install push to this gateway; prints its push token once')
        add_install.add_argument('name', help='1-32 lowercase letters, digits and dashes; "this" and "all" are reserved')
        revoke = installs.add_parser('revoke', help="delete an install's push token; its rows stay")
        revoke.add_argument('name')
        forget = installs.add_parser('forget', help="delete an install's rows and its push token")
        forget.add_argument('name')
        forget.add_argument('--keep-token', action='store_true', help='keep the token, so the install keeps pushing')
        update = sub.add_parser('update', help='check for a new devbox release and install it (native macOS)')
        update.add_argument('--check', action='store_true', help='only say whether a release is available')
        update.add_argument('--yes', action='store_true', help='install without asking')
        update.add_argument('--force', action='store_true', help='install even while an agent is working')
        update.add_argument('--allow-unverified', action='store_true', help='install a release without signed checksums')
        dotfiles = sub.add_parser('dotfiles', help='whether the dotfiles checkout on the gateway\'s machine is up to date')
        status = dotfiles.add_subparsers(dest='action', required=True).add_parser('status')
        status.add_argument('--refresh', action='store_true', help='fetch first')
        env = sub.add_parser('env').add_subparsers(dest='action', required=True)
        env.add_parser('list')
        env.add_parser('bootstrap').add_argument('name')
        forward = sub.add_parser('forward')
        forward.add_argument('port', type=int)
        forward.add_argument('--session')
        spawn = sub.add_parser('spawn', help='start a child session running an agent')
        spawn.add_argument('--name')
        spawn.add_argument('--environment')
        where = spawn.add_mutually_exclusive_group()
        where.add_argument('--cwd')
        where.add_argument('--worktree', metavar='BRANCH', help='create a git worktree for BRANCH from the current repo')
        spawn.add_argument('--agent', choices=('claude', 'codex', 'pi'))
        spawn.add_argument('--provider', metavar='ID|plan', help="a provider id from Settings, Providers, or plan for the Claude plan; default: the environment's default_provider, else the plan")
        spawn.add_argument('--model', help="claude on the plan: opus|sonnet|haiku; on a provider: any of its model ids, or auto for a low-cost one, see devbox models (default: the provider's)")
        spawn.add_argument('--effort', metavar='LEVEL', help='claude: low|medium|high|xhigh|max; codex: minimal|low|medium|high|xhigh; pi: off|minimal|low|medium|high|xhigh|max; not passed on a provider')
        spawn.add_argument('--permission-mode', choices=('plan', 'auto'), help='claude; default: auto')
        spawn.add_argument('--prompt', metavar='TEXT|-', help='initial prompt; - reads stdin')
        spawn.add_argument('--issue', metavar='N|OWNER/REPO#N|KEY-N', help='GitHub issue, or Jira key such as ACME-123, this session works on')
        spawn.add_argument('--workflow', choices=('ticket', 'spike', 'pm', 'none'),
                           help='the workflow whose steps the session shows; default: inferred')
        spawn.add_argument('--auto-nudge', action='store_true', help='message the agent once each time it stalls')
        spawn.add_argument('--auto-approve-plans', action='store_true', help="answer the agent's plan prompts without asking")
        spawn.add_argument('--json', action='store_true')
        kill = sub.add_parser('kill', help='end sessions: NAME..., --self, or --children (your finished children)')
        kill.add_argument('names', nargs='*', metavar='NAME')
        kill.add_argument('--self', dest='self_', action='store_true', help='end the calling session')
        kill.add_argument('--children', action='store_true',
                          help='end your children that are done or idle with no unread urgent messages')
        kill.add_argument('--yes', action='store_true', help='skip the --children confirmation')
        adopt = sub.add_parser('adopt', help='join a PM as its child (--parent PM), or ask the user to let CHILD join you')
        adopt.add_argument('child', nargs='?', metavar='CHILD', help='a session to adopt; the user confirms it on your page')
        adopt.add_argument('--parent', metavar='PM', help='link the calling session under PM')
        detach = sub.add_parser('detach', help='leave your parent, or detach one of your children')
        detach.add_argument('child', nargs='?', metavar='CHILD')
        detach.set_defaults(parent=None)  # run_membership reads args.parent for both commands
        for membership in (adopt, detach):
            membership.add_argument('--session', help='override automatic detection')
        events = sub.add_parser('events', help="show this session's event log (newest last)")
        events.add_argument('--type', help='only events of this type, e.g. user_action')
        events.add_argument('--limit', type=int, default=100)
        events.add_argument('--session', help='override automatic detection')
        prompts = sub.add_parser('prompts', help="show your children's pending prompts; answer a plan with 'answer'")
        prompts.add_argument('--child', metavar='NAME', help='only this child (any descendant)')
        prompts.add_argument('--session', help='override automatic detection')
        prompt_actions = prompts.add_subparsers(dest='prompts_action')
        answer = prompt_actions.add_parser('answer', help="approve or send back a descendant's plan prompt "
                                                          "(only while the user turned on pm.approve_child_plans)")
        answer.add_argument('child', metavar='CHILD')
        answer.add_argument('prompt_id', metavar='PROMPT_ID', help="the prompt's id, from devbox prompts")
        answer.add_argument('--choice', required=True, choices=('yes_auto', 'yes_manual', 'feedback'))
        answer.add_argument('--text', help='what to change (required with --choice feedback)')
        answer.add_argument('--session', dest='answer_session', help='override automatic detection')
        widget_parser(sub)
        needs_parser(sub)
        todo_parser(sub)
        journal_parser(sub)
        handoff_parser(sub)
        succeed_parser(sub)
        models_parser(sub)
        board_parser(sub)
        session_parser(sub)
        attention_parser(sub)
        wait_ci_parser(sub)
        merge_ok_parser(sub)
        watch_parser(sub)
        wait = sub.add_parser('wait', help='block until sessions reach a state (exit 0 reached, 1 timeout, 2 unknown)')
        wait.add_argument('names', nargs='+', metavar='SESSION')
        wait.add_argument('--state', required=True, choices=WAIT_STATES)
        wait.add_argument('--timeout', metavar='DUR', help='give up after DUR (90, 90s, 5m, 2h); default: wait forever')
        args = parser.parse_args(sys.argv[2:])
        name_command(args.command, args)
        if args.command == 'update':
            sys.exit(run_update(args))
        if args.command == 'dotfiles':
            sys.exit(run_dotfiles(args))
        if args.command == 'wait':
            sys.exit(run_wait(args))
        if args.command == 'report':
            sys.exit(run_report(args))
        if args.command == 'telemetry':
            sys.exit(run_telemetry(args))
        if args.command == 'stats':
            status = run_stats(args)
            if status:
                sys.exit(status)
            return
        if args.command == 'spawn':
            return run_spawn(args)
        if args.command == 'models':
            return run_models(args)
        if args.command == 'kill':
            return run_kill(args)
        if args.command == 'widget':
            return run_widget(args)
        if args.command == 'needs':
            return run_needs(args)
        if args.command == 'todo':
            return run_todo(args)
        if args.command == 'journal':
            return run_journal(args)
        if args.command == 'handoff':
            return run_handoff(args)
        if args.command == 'succeed':
            return run_succeed(args)
        if args.command == 'board':
            return run_board(args)
        if args.command == 'session':
            return run_session(args)
        if args.command == 'attention':
            return run_attention(args)
        if args.command == 'wait-ci':
            return run_wait_ci(args)
        if args.command == 'merge-ok':
            return run_merge_ok(args)
        if args.command == 'watch':
            return run_watch(args)
        if args.command in ('adopt', 'detach'):
            return run_membership(args)
        if args.command == 'events':
            session = current_session(args.session)['session']
            for event in invoke(session, 'events', {'type': args.type, 'limit': args.limit})['events']:
                print(json.dumps(event))
            return
        if args.command == 'prompts' and args.prompts_action == 'answer':
            return run_prompt_answer(args)
        if args.command == 'prompts':
            result = invoke(current_session(args.session)['session'], 'prompts', {'child': args.child})
        elif args.command == 'doctor':
            result = run_doctor(args)
        elif args.command == 'forward':
            result = invoke(current_session(args.session)['session'], 'forward', {'port': args.port})
        elif args.command == 'env' and _on_target():
            sys.exit(_gateway_only(f'env {args.action}'))
        elif args.action == 'list':
            result = request('/api/environments')
        else:
            import re
            if not re.fullmatch(r'[A-Za-z0-9_-]{1,64}', args.name):
                raise ValueError('Invalid environment name')
            result = request(f'/api/environments/{args.name}/bootstrap', {})
    print(json.dumps(result, indent=2))


if __name__ == '__main__':
    try:
        main()
    except (ValueError, RuntimeError, OSError) as exc:
        print(f'devbox: {exc}', file=sys.stderr)
        sys.exit(1)
