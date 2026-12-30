#!/usr/bin/env python3
"""Stdio MCP server exposing devbox session tools to agents.

A thin typed layer over cli.py: every tool calls the same function the CLI
does, so there is one code path for the business logic. The session comes from
current_session() on each call; outside a devbox session a tool returns an
error result instead of failing the protocol.
"""
import json
import os
import sys
from pathlib import Path

PROTOCOL_VERSION = '2025-06-18'
SUPPORTED_VERSIONS = ('2025-06-18', '2025-03-26', '2024-11-05')
TOOL_ERRORS = (ValueError, RuntimeError, OSError)


def _text(value):
    return value if isinstance(value, str) else json.dumps(value, indent=2)


def _require_text(args, key):
    value = args.get(key)
    if not isinstance(value, str) or not value:
        raise ValueError(f'{key} must be a non-empty string')
    return value


def notes_read(args):
    from devbox.cli import cli
    return cli.notes_command(cli.current_session()['session'], 'cat')['content']


def notes_append(args):
    from devbox.cli import cli
    cli.notes_command(cli.current_session()['session'], 'append', _require_text(args, 'text'))
    return 'appended'


def open_url(args):
    from devbox.cli import cli
    session = cli.current_session()['session']
    return cli.open_url(session, _require_text(args, 'url'), args.get('target') or 'auto')


def msg_send(args):
    from devbox.cli import cli
    from devbox.messaging import messages
    kind = args.get('kind') or 'update'
    if kind not in messages.KINDS:
        raise ValueError('kind must be one of: ' + ', '.join(messages.KINDS))
    return cli.msg_send(_require_text(args, 'to'), kind, _require_text(args, 'text'), args.get('urgency') or None)


def msg_inbox(args):
    from devbox.cli import cli
    from devbox.messaging import messages
    if os.environ.get('DEVBOX_REMOTE') == '1':
        os.environ.setdefault('DEVBOX_STATE_DIR', str(Path.home() / '.local/state/devbox'))
    session, pane = cli._msg_identity()
    return messages.inbox(session, pane, unread=bool(args.get('unread')))


def ci_wait(args):
    from devbox.cli import cli
    action = args.get('action') or 'add'
    timeout = cli.parse_duration(args['timeout']) if args.get('timeout') else None
    return cli.wait_ci_request(action, args.get('pr') or None, timeout)


def merge_ok(args):
    from devbox.cli import cli
    revoke = args.get('revoke') is True
    sha = None if revoke else _require_text(args, 'sha')
    return cli.merge_ok_request(_require_text(args, 'pr'), sha, revoke)


WATCH_FIELDS = ('what', 'target', 'until', 'workflow', 'ref', 'ids')


def session_watch(args):
    from devbox.cli import cli
    action = args.get('action') or 'add'
    timeout = cli.parse_duration(args['timeout']) if args.get('timeout') else None
    return cli.watch_request(action, timeout=timeout, **{k: args.get(k) for k in WATCH_FIELDS})


SPAWN_FIELDS = ('name', 'environment', 'cwd', 'worktree', 'agent', 'provider', 'model', 'effort', 'permission_mode', 'prompt', 'issue',
                'workflow', 'auto_nudge', 'auto_approve_plans')

_AUTO_NUDGE = {'type': 'boolean', 'description': 'Message the agent once each time it stalls'}
_AUTO_APPROVE = {'type': 'boolean', 'description': "Answer the agent's plan prompts without asking the user"}


def session_spawn(args):
    from devbox.cli import cli
    data = {k: args[k] for k in SPAWN_FIELDS if args.get(k)}  # a false setting is the default, so it is dropped
    return cli.spawn_session({**data, 'origin_cwd': os.getcwd()})


def provider_models(args):
    from devbox.cli import cli
    return cli.list_models(args.get('provider'), args.get('environment'))


def session_succeed(args):
    from devbox.cli import cli
    data = {k: args.get(k) for k in (*cli.SUCCEED_FIELDS, 'goal', 'state', 'next')}
    return cli.succeed_session(data)


def session_kill(args):
    from devbox.cli import cli
    names = args.get('names')
    if not isinstance(names, list) or not names or not all(isinstance(n, str) and n for n in names):
        raise ValueError('names must be a non-empty list of session names')
    caller = cli.current_session()['session']
    result = cli.invoke(caller, 'kill', {'names': names, 'self': caller in names})
    return result


def session_wait(args):
    from devbox.cli import cli
    names = args.get('names')
    if not isinstance(names, list) or not names or not all(isinstance(n, str) and n for n in names):
        raise ValueError('names must be a non-empty list of session names')
    if args.get('state') not in cli.WAIT_STATES:
        raise ValueError('state must be one of: ' + ', '.join(cli.WAIT_STATES))
    timeout = args.get('timeout_seconds', 600)
    if isinstance(timeout, bool) or not isinstance(timeout, (int, float)) or timeout < 0:
        raise ValueError('timeout_seconds must be a non-negative number')
    result = cli.wait_sessions(cli.current_session()['session'], names, args['state'], timeout)
    return {**result, 'timed_out': not result['reached'] and not result['unknown']}


def session_prompts(args):
    from devbox.cli import cli
    child = args.get('child')
    if child is not None and (not isinstance(child, str) or not child):
        raise ValueError('child must be a non-empty string')
    return cli.invoke(cli.current_session()['session'], 'prompts', {'child': child})['prompts']


def session_prompt_answer(args):
    from devbox.cli import cli
    choice, text = _require_text(args, 'choice'), args.get('text')
    if text is not None and not isinstance(text, str):
        raise ValueError('text must be a string')
    if choice == 'feedback' and not (text or '').strip():
        raise ValueError('choice feedback needs text')
    return cli.invoke(cli.current_session()['session'], 'prompt-answer',
                      {'child': _require_text(args, 'child'), 'prompt_id': _require_text(args, 'prompt_id'),
                       'choice': choice, 'text': text})


def session_set(args):
    from devbox.cli import cli
    for key in ('add_pr', 'remove_pr'):
        refs = args.get(key)
        if refs is not None and not (isinstance(refs, list) and all(isinstance(r, str) for r in refs)):
            raise ValueError(f'{key} must be a list of strings')
    for key in ('title', 'issue'):
        if args.get(key) is not None and not isinstance(args[key], str):
            raise ValueError(f'{key} must be a string')
    for key in ('auto_nudge', 'auto_approve_plans'):
        if args.get(key) is not None and not isinstance(args[key], bool):
            raise ValueError(f'{key} must be true or false')
    data = {k: args[k] for k in ('title', 'issue', 'add_pr', 'remove_pr', 'auto_nudge', 'auto_approve_plans')
            if args.get(k) not in (None, [])}
    return cli.invoke(cli.current_session()['session'], 'session-set', data)


def session_attention(args):
    """Dismiss, snooze, mark seen or set the workflow of this session's attention, or a descendant's."""
    from devbox.cli import cli
    for key in ('action', 'session', 'for', 'workflow'):
        if args.get(key) is not None and not isinstance(args[key], str):
            raise ValueError(f'{key} must be a string')
    data = {k: args[k] for k in ('action', 'session', 'for', 'next_event', 'workflow', 'base_rev')
            if args.get(k) not in (None, '', False)}
    return cli.invoke(cli.current_session()['session'], 'attention', data)


def _widget_call(action, args, **extra):
    """One `widget` operation as this session (or, with `session`, for a descendant)."""
    from devbox.cli import cli
    target = args.get('session')
    caller, pane = cli.widget_caller(target)
    return cli.invoke(caller, 'widget', {'action': action, 'session': target or caller, 'pane': pane,
                                         'widget': _require_text(args, 'widget'), **extra})


def widget_get(args):
    return _widget_call('get', args, type=args.get('type'), limit=args.get('limit'), scope=args.get('scope'))


def widget_patch(args):
    ops = args.get('ops')
    if not isinstance(ops, list) or not ops:
        raise ValueError('ops must be a non-empty list')
    return _widget_call('patch', args, ops=ops)


def needs_add(args):
    from devbox.cli import cli
    from devbox.widgets import needs
    return needs.add(cli.widget_request, _require_text(args, 'text'), args.get('kind'), args.get('link'),
                     args.get('command'), args.get('key'))


def needs_list(args):
    from devbox.cli import cli
    from devbox.widgets import needs
    return needs.items(cli.widget_request, args.get('scope') == 'subtree', bool(args.get('all')))


def needs_done(args):
    from devbox.cli import cli
    from devbox.widgets import needs
    caller = cli.widget_caller(None)[0]
    return needs.close(cli.widget_request, caller, _require_text(args, 'id'), args.get('state') or 'done', args.get('note'))


def todo_add(args):
    from devbox.cli import cli
    from devbox.widgets import todo
    return todo.add(cli.widget_request, _require_text(args, 'text'), bool(args.get('start')))


def todo_list(args):
    from devbox.cli import cli
    from devbox.widgets import todo
    return todo.items(cli.widget_request)


def todo_start(args):
    from devbox.cli import cli
    from devbox.widgets import todo
    return todo.start(cli.widget_request, _require_text(args, 'id'))


def todo_done(args):
    from devbox.cli import cli
    from devbox.widgets import todo
    return todo.done(cli.widget_request, _require_text(args, 'id'))


def todo_block(args):
    from devbox.cli import cli
    from devbox.widgets import todo
    return todo.block(cli.widget_request, _require_text(args, 'id'), args.get('reason'))


def todo_complete(args):
    from devbox.cli import cli
    from devbox.widgets import todo
    return todo.complete(cli.widget_request)
def board_show(args):
    from devbox.cli import cli
    return cli.board_request()


def board_order(args):
    from devbox.cli import cli
    from devbox.widgets import board
    sessions = args.get('sessions')
    if not isinstance(sessions, list) or not sessions or not all(isinstance(s, str) for s in sessions):
        raise ValueError('sessions must be a non-empty list of effort names')
    board.order(cli.board_request, cli.widget_request, sessions)
    return cli.board_request()


def board_dep(args):
    from devbox.cli import cli
    from devbox.widgets import board
    board.dep(cli.board_request, cli.widget_request, args.get('action') or 'add', _require_text(args, 'session'),
              _require_text(args, 'on'), args.get('note'))
    return cli.board_request()


def journal_add(args):
    from devbox.cli import cli
    from devbox.widgets import journal
    fields = {k: args.get(k) for k in ('link', 'command', 'output', 'problem', 'why', 'tags')}
    pr = journal.pr_ref(args['pr'], cli._origin_url()) if args.get('pr') else None
    return journal.add(cli.widget_request, args.get('type') or 'note', args.get('text'), pr=pr, **fields)


def journal_list(args):
    from devbox.cli import cli
    from devbox.widgets import journal
    return journal.entries(cli.widget_request, args.get('type'), args.get('since'), args.get('author'),
                           args.get('scope'), args.get('limit', 50))


def journal_import(args):
    from devbox.cli import cli
    from devbox.widgets import journal_import as importer
    target = args.get('session') or cli.widget_caller(None)[0]
    notes = cli.widget_request('get', session=target, widget='notes')['content']
    if not args.get('proposal'):
        return importer.extract(notes, cli._target_origin(target))
    checked = importer.check(notes, args['proposal'], cli._target_origin(target))
    if args.get('apply'):
        return importer.apply(importer.bound(cli.widget_request, target), checked)
    return {**checked, 'review': importer.lines(checked), 'written': False}


def handoff_write(args):
    from devbox.cli import cli
    from devbox.widgets import journal
    return journal.handoff_write(cli.widget_request, args.get('goal'), args.get('state'), args.get('next'))


def handoff_show(args):
    from devbox.cli import cli
    from devbox.widgets import journal
    return journal.handoff_show(cli.widget_request)


def _string(description, **extra):
    return {'type': 'string', 'description': description, **extra}


def _schema(properties=None, required=()):
    return {'type': 'object', 'properties': properties or {}, 'required': list(required),
            'additionalProperties': False}


def _tools():
    from devbox.messaging import messages
    from devbox.widgets import widgets
    return [
        ('notes_read', 'Read this devbox session\'s notepad.', _schema(), notes_read),
        ('notes_append', 'Append a line to this devbox session\'s notepad.',
         _schema({'text': _string('Text to append as a new line')}, ['text']), notes_append),
        ('open_url', 'Open a URL in the devbox viewer\'s browser or in devbox\'s remote Chrome.',
         _schema({'url': _string('http(s) URL to open'),
                  'target': _string('auto (default: localhost and cluster-internal URLs go to devbox '
                                    'Chrome, everything else to the viewer\'s browser), local or remote',
                                    enum=['auto', 'local', 'remote'])}, ['url']), open_url),
        ('msg_send', 'Send a message to another devbox session: parent, children, siblings, '
                     'SESSION or SESSION:PANE.',
         _schema({'to': _string('SESSION, SESSION:PANE, parent, children or siblings'),
                  'text': _string('Message body'),
                  'kind': _string('Message kind; blocker, question, contract and review notify urgently',
                                  enum=list(messages.KINDS)),
                  'urgency': _string('urgent nudges an idle receiver, quiet only waits in its inbox; '
                                     'default depends on the kind and the receiver', enum=list(messages.URGENCIES))},
                 ['to', 'text']), msg_send),
        ('msg_inbox', 'List messages sent to this session or pane. Does not acknowledge them.',
         _schema({'unread': {'type': 'boolean', 'description': 'Only unread messages'}}), msg_inbox),
        ('session_spawn', 'Start a child devbox session running an agent, optionally in a new git worktree.',
         _schema({'name': _string('Session name'), 'environment': _string('Environment name'),
                  'cwd': _string('Working directory; not with worktree'),
                  'worktree': _string('Branch for a new git worktree from the current repo; not with cwd'),
                  'issue': _string('GitHub issue the session works on: N or owner/repo#N'),
                  'agent': _string('Agent to run', enum=['claude', 'codex', 'pi']),
                  'provider': _string("Model provider id from Settings, Providers, or plan for the Claude plan; default: the "
                                      "environment's default_provider, else the plan. claude only"),
                  'model': _string("Model name; claude on the plan: opus, sonnet or haiku; on a provider: any of its model ids, "
                                   "or auto for a low-cost one, see provider_models (default: the provider's)"),
                  'effort': _string('Reasoning effort; claude: low, medium, high, xhigh, max; codex: minimal, low, medium, high, xhigh; pi: off, minimal, low, medium, high, xhigh, max',
                                    enum=['off', 'minimal', 'low', 'medium', 'high', 'xhigh', 'max']),
                  'permission_mode': _string('Claude permission mode', enum=['plan', 'auto']),
                  'prompt': _string('Initial prompt for the agent'),
                  'workflow': _string('The workflow whose steps the session shows; default: inferred',
                                      enum=['ticket', 'spike', 'pm', 'none']),
                  'auto_nudge': _AUTO_NUDGE, 'auto_approve_plans': _AUTO_APPROVE}), session_spawn),
        ('provider_models', 'List the low-cost models that model "auto" picks from on a provider, cheapest first, with the '
                            'estimated USD per ticket, a public benchmark score and the context. `pick` is the one it '
                            'picks now; without one, `reason` says why.',
         _schema({'provider': _string("Model provider id; default: the environment's, else the only one devbox can pick on"),
                  'environment': _string('Environment the session would start in')}), provider_models),
        ('session_succeed', 'Hand this session over to a new session that takes its children, then end this one: '
                            'the successor starts beside it (same parent, environment and directory) with a hand-off '
                            'document, the children move to it, and this session ends once the successor has started '
                            '(or after the timeout). Write the hand-off first, or pass goal, state and next.',
         _schema({'name': _string("The successor's name; default: this name with the next -N"),
                  'agent': _string("Agent to run; default: this session's", enum=['claude', 'codex', 'pi']),
                  'provider': _string("Model provider id, or plan for the Claude plan; default: this session's"),
                  'model': _string("Model name; on a provider, auto picks a low-cost one again; default there: this session's"),
                  'effort': _string('Reasoning effort; claude: low, medium, high, xhigh, max; codex: minimal, low, medium, high, xhigh; pi: off, minimal, low, medium, high, xhigh, max',
                                    enum=['off', 'minimal', 'low', 'medium', 'high', 'xhigh', 'max']),
                  'permission_mode': _string('Claude permission mode', enum=['plan', 'auto']),
                  'notes': _string('Notes for the successor, added to its hand-off document'),
                  'goal': _string('Write the hand-off first: what this session is for'),
                  'state': _string('Write the hand-off first: where the work stands'),
                  'next': _string('Write the hand-off first: the next steps'),
                  'timeout': {'type': 'number', 'description': 'Seconds to wait for the successor to start before ending anyway (default 180)'}}),
         session_succeed),
        ('session_kill', 'End devbox sessions: your own children, or this session itself (listing its own name). '
                         'Other sessions are refused.',
         _schema({'names': {'type': 'array', 'items': {'type': 'string'},
                            'description': 'Session names to end: your children and/or this session'}},
                 ['names']), session_kill),
        ('session_wait', 'Block until your child sessions reach a state (done, idle, waiting, working or ended) '
                         'or the timeout passes, without polling. Returns reached, timed_out, the states and any '
                         'unknown sessions. Only your own children (descendants) are allowed.',
         _schema({'names': {'type': 'array', 'items': {'type': 'string'},
                            'description': 'Child session names; all must reach the state'},
                  'state': _string('State to wait for', enum=['done', 'idle', 'waiting', 'working', 'ended']),
                  'timeout_seconds': {'type': 'number', 'description': 'Give up after this long (default 600)'}},
                 ['names', 'state']), session_wait),
        ('session_set', "Record this session's title, work item and PRs, shown on its dashboard card and in the PM rail. "
                        'Only the fields you pass change; PRs are added or removed individually.',
         _schema({'title': _string('A human title, at most 80 characters'),
                  'issue': _string('The work item: 12, owner/repo#12 or a Jira key like ACME-123; empty clears it'),
                  'add_pr': {'type': 'array', 'items': {'type': 'string'}, 'description': 'PRs to track, as OWNER/REPO#N'},
                  'remove_pr': {'type': 'array', 'items': {'type': 'string'},
                                'description': 'PRs to stop tracking, as OWNER/REPO#N'},
                  'auto_nudge': _AUTO_NUDGE, 'auto_approve_plans': _AUTO_APPROVE}), session_set),
        ('session_attention', "Act on a session's attention (needs you / check soon), your own or a descendant's: "
                              'dismiss clears it until a new cause, snooze hides it for a while, seen dims it, '
                              'unseen undoes seen, workflow picks the steps it shows.',
         _schema({'action': _string('What to do', enum=['dismiss', 'snooze', 'seen', 'unseen', 'workflow']),
                  'session': _string('A descendant; default: this session'),
                  'for': _string('snooze: 1h, 30m, 2d, tomorrow (09:00 on the gateway) or a unix time'),
                  'next_event': {'type': 'boolean', 'description': "snooze: until the session's next hook event"},
                  'workflow': _string('workflow: the one to show; auto infers it again',
                                      enum=['ticket', 'spike', 'pm', 'none', 'auto']),
                  'base_rev': {'type': 'integer', 'description': 'Refuse if the attention changed since this rev'}},
                 required=('action',)), session_attention),
        ('widget_get', 'Read a devbox session widget: needs (what the user must do), todo (your plan), '
                       'journal (what happened) or notes. Items carry id and version v.',
         _schema({'widget': _string('Widget name', enum=sorted(widgets.REGISTRY)),
                  'session': _string('A descendant session to read instead of this one'),
                  'type': _string('Log widgets: only entries of this type (or several, comma-separated)'),
                  'scope': _string('subtree: this session and every live descendant, items tagged with their session',
                                   enum=['session', 'subtree']),
                  'limit': {'type': 'integer', 'description': 'Log widgets: the newest N entries'}},
                 ['widget']), widget_get),
        ('widget_patch', 'Change a devbox session widget with ops, applied all or none: '
                         '{op: add, fields}, {op: update, id, base_v, fields}, {op: remove, id, base_v}, '
                         '{op: move, id, before}; notes take {op: append, text}. With base_v, an op fails '
                         'only if that same item changed meanwhile.',
         _schema({'widget': _string('Widget name', enum=sorted(widgets.REGISTRY)),
                  'session': _string('A descendant session to change instead of this one'),
                  'ops': {'type': 'array', 'items': {'type': 'object'}, 'description': 'Ops to apply'}},
                 ['widget', 'ops']), widget_patch),
        ('needs_add', "Ask the user to do, check or decide something only they can (approve a plan, run a command "
                      "on their Mac, check a page, put a secret in OpenBao). It shows in the user's Needs-me list; "
                      "when they tick it you get a devbox message of kind update. Returns the item.",
         _schema({'text': _string('What the user must do, in one line'),
                  'kind': _string('do (default), check or decide', enum=['do', 'check', 'decide']),
                  'link': _string('An http(s) page the user opens for it'),
                  'command': _string('A command the user runs; shown with a copy button'),
                  'key': _string('A shared key such as bao:fantasy/espn-key: open items with one key show as one row '
                                 'and one tick closes them all')}, ['text']), needs_add),
        ('needs_list', "List the user's open Needs-me items: yours, or with scope subtree your descendants' too "
                       '(tagged with their session). Use it to see whether the user ticked an item you wait on.',
         _schema({'scope': _string('session (default) or subtree', enum=['session', 'subtree']),
                  'all': {'type': 'boolean', 'description': 'Include done and dismissed items'}}), needs_list),
        ('needs_done', 'Mark a Needs-me item done (or dismissed), with every open item sharing its key in your subtree. '
                       "Its adder gets a devbox message. Use it when the thing is done, e.g. a child's ask you handled.",
         _schema({'id': _string("Item id, or SESSION/ID for a descendant's item"),
                  'state': _string('done (default) or dismissed', enum=['done', 'dismissed']),
                  'note': _string('A note for the agent that added it')}, ['id']), needs_done),
        ('todo_add', 'Add a step to your plan, the Agent todo list the user and your PM follow in the sidebar. '
                     'With start it becomes the step in progress. Returns the item.',
         _schema({'text': _string('The step, in one line'),
                  'start': {'type': 'boolean', 'description': 'Begin it now (the step in progress goes back to pending)'}},
                 ['text']), todo_add),
        ('todo_list', 'List your plan steps with their ids and states (pending, in_progress, done, blocked).',
         _schema(), todo_list),
        ('todo_start', 'Make a step the one in progress; the step that was goes back to pending.',
         _schema({'id': _string('The step id (t3) or its position in the list')}, ['id']), todo_start),
        ('todo_done', 'Mark a step done.',
         _schema({'id': _string('The step id (t3) or its position in the list')}, ['id']), todo_done),
        ('todo_block', 'Mark a step blocked, with the reason shown beside it.',
         _schema({'id': _string('The step id (t3) or its position in the list'),
                  'reason': _string('What blocks it')}, ['id']), todo_block),
        ('todo_complete', 'The plan is finished: mark every pending and in-progress step done. Blocked steps stay '
                          'blocked. Returns the completed ids and the ones still blocked.',
         _schema(), todo_complete),
        ('board_show', "Your work-manager board, generated from records: your efforts (child PMs) in the user's priority "
                       'order, each with its status block, Needs-me count, workers (todo, PRs, blockers) and what it waits on, '
                       'then one decision list (open decide items and pending prompts, by effort).',
         _schema({}), board_show),
        ('board_order', 'Put these efforts (child PM session names) first on your board, in this order; the others keep '
                        'their order after them. Returns the board.',
         _schema({'sessions': {'type': 'array', 'items': {'type': 'string'}, 'description': 'Effort session names, highest priority first'}},
                 ['sessions']), board_order),
        ('board_dep', 'Record (add) or remove a dependency between two efforts on your board: SESSION waits on ON. '
                      'Adding one that exists replaces its note. Returns the board.',
         _schema({'action': _string('add (default) or remove', enum=['add', 'remove']),
                  'session': _string('The effort that waits'),
                  'on': _string('The effort it waits on'),
                  'note': _string('What it waits for, in a few words')}, ['session', 'on']), board_dep),
        ('journal_add', 'Add an entry to your session journal, the record of what happened that the user and your PM '
                        'scan instead of notes paragraphs: a fix, a decision and why, a command worth rerunning, a link, '
                        'a release, or your own plan, progress, blocker or question. Text is Markdown. PR entries are '
                        'added and kept live by devbox. Returns the entry.',
         _schema({'type': _string('The entry type (default note)', enum=list(widgets.JOURNAL_TYPES)),
                  'text': _string('Markdown; for a fix, the fix'),
                  'link': _string('An http(s) page the entry points to'),
                  'pr': _string("A PR: OWNER/REPO#N, or N for one in your checkout's repository"),
                  'command': _string('A command; shown with a copy button'),
                  'output': _string("The command's output, a short snippet"),
                  'problem': _string('For a fix: the problem it fixed'),
                  'why': _string('For a decision: why'),
                  'tags': _string('Comma-separated tags')}), journal_add),
        ('journal_list', 'List journal entries, oldest first: yours, or with scope curated your descendants\' decisions, '
                         'PRs, releases, fixes, blockers and hand-offs too, or with scope subtree all of theirs.',
         _schema({'type': _string('Comma-separated types; agent means plan,progress,blocker,question,handoff'),
                  'since': _string('90m, 2h, 3d, 1w or an ISO date'),
                  'author': _string('agent, user, auto or a session name'),
                  'scope': _string('session (default), curated or subtree', enum=['session', 'curated', 'subtree']),
                  'limit': {'type': 'integer', 'description': 'The newest N after filtering (default 50, 0: all)'}}),
         journal_list),
        ('journal_import', "Turn a session's notes.md hand-offs into journal entries and Needs-me items. Without proposal, "
                           'returns the notes as sections (date, PRs, URLs, commands) and the proposal schema: classify them '
                           'yourself. With proposal, validates it and returns a review plus what it leaves uncovered; nothing '
                           'is written until apply is true, which you set only after the user has reviewed the proposal.',
         _schema({'session': _string("Whose notes to read and whose journal and Needs me get the items: yours or a descendant's (default: yours)"),
                  'proposal': {'type': 'object', 'description': 'entries, needs and skip, as in the schema'},
                  'apply': {'type': 'boolean', 'description': 'Write the proposal (after the user reviewed it)'}}),
         journal_import),
        ('handoff_write', 'Write your hand-off before a /clear or when your PM asks: replaces your status block (goal, '
                          'state, next steps) and adds one handoff journal entry. Put facts in the journal and the '
                          "user's to-dos in Needs me first; never copy them here.",
         _schema({'goal': _string('What this session is for'),
                  'state': _string('Where the work stands: done, in progress, blocked (Markdown)'),
                  'next': _string('The next steps (Markdown)')}), handoff_write),
        ('handoff_show', 'Read your status block, open Needs-me items and recent journal: the first thing to read '
                         'after a resume.', _schema(), handoff_show),
        ('session_prompts', "Read your child sessions' pending prompts (questions, plans, permissions), keyed by "
                            'child. The user answers them from the dashboard; a plan you may approve with '
                            'session_prompt_answer when the user turned that on.',
         _schema({'child': _string('Only this child (any descendant)')}), session_prompts),
        ('session_prompt_answer', "Approve a descendant's plan prompt, or send it back with feedback, on the user's "
                                  'behalf. Works only while the user turned on pm.approve_child_plans, and only '
                                  'for plan prompts: permissions and questions stay the user\'s. Logged with your '
                                  'session as the actor.',
         _schema({'child': _string('The descendant session'),
                  'prompt_id': _string('The plan prompt id, from session_prompts'),
                  'choice': _string('yes_auto, yes_manual or feedback', enum=['yes_auto', 'yes_manual', 'feedback']),
                  'text': _string('What to change (required with feedback)')},
                 ['child', 'prompt_id', 'choice']), session_prompt_answer),
        ('merge_ok', "OK your direct child's PR at the commit you reviewed, so devbox merges it once CI is green. "
                     'Only while the user set your merge policy to "after the PM\'s OK". A later push needs a new OK. '
                     'Logged with your session as the one who gave it.',
         _schema({'pr': _string('OWNER/REPO#N or a PR URL'),
                  'sha': _string('The head commit you reviewed (at least 7 characters); required unless revoke'),
                  'revoke': {'type': 'boolean', 'description': 'Take your OK back'}}, ['pr']), merge_ok),
        ('ci_wait', "Hand a PR's or commit's CI wait to devbox instead of polling (gh pr checks --watch, sleep "
                    'loops): returns at once, then devbox sends you one github message when the checks finish or '
                    'one fails, with the failed jobs\' log tails. End your turn after calling it.',
         _schema({'pr': _string("OWNER/REPO#N, a PR URL or N, or a commit as OWNER/REPO@SHA, BRANCH or TAG "
                                "(the main build after a merge); default: this session's PR"),
                  'timeout': _string('Give up and say so after this long (5m, 2h); default 2h'),
                  'action': _string('add (default), list or cancel', enum=['add', 'list', 'cancel'])}), ci_wait),
        ('session_watch', 'Hand a wait to devbox instead of polling gh, session_wait or sleep loops: returns at once, '
                          'then devbox sends you one message when a descendant session finishes, asks something or '
                          'ends, a PR is merged, has green CI or a failed check, or a workflow run (a release) '
                          'completes, or when it gives up. End your turn after calling it.',
         _schema({'what': _string('child, pr or run', enum=['child', 'pr', 'run']),
                  'target': _string("child: the session name; pr: OWNER/REPO#N, a PR URL or N (default: this "
                                    "session's PR); run: OWNER/REPO"),
                  'until': _string('child: finished, asks or ended; pr: merged, green or red; run: completed',
                                   enum=['finished', 'asks', 'ended', 'merged', 'green', 'red', 'completed']),
                  'workflow': _string("run: the workflow's name, file name or id"),
                  'ref': _string('run: only runs on this branch or tag'),
                  'timeout': _string('Give up and say so after this long (5m, 2h); default 2h'),
                  'action': _string('add (default), list or cancel', enum=['add', 'list', 'cancel']),
                  'ids': {'type': 'array', 'items': {'type': 'string'},
                          'description': 'cancel: the watch ids, from list; default: all'}}), session_watch),
    ]


def tool_table():
    return {name: {'name': name, 'description': description, 'inputSchema': schema, 'handler': handler}
            for name, description, schema, handler in _tools()}


def call_tool(tools, name, arguments):
    tool = tools.get(name)
    if tool is None:
        raise KeyError(name)
    os.environ['DEVBOX_MCP_TOOL'] = name  # the gateway counts the tool's calls, by name only
    try:
        return {'content': [{'type': 'text', 'text': _text(tool['handler'](arguments))}], 'isError': False}
    except TOOL_ERRORS as exc:
        return {'content': [{'type': 'text', 'text': f'devbox: {exc}'}], 'isError': True}
    finally:
        os.environ.pop('DEVBOX_MCP_TOOL', None)


def handle(tools, message):
    """Return the response for one JSON-RPC message, or None for a notification."""
    method, params, ident = message.get('method'), message.get('params') or {}, message.get('id')
    if ident is None:
        return None

    def ok(result):
        return {'jsonrpc': '2.0', 'id': ident, 'result': result}

    def error(code, text):
        return {'jsonrpc': '2.0', 'id': ident, 'error': {'code': code, 'message': text}}

    if method == 'initialize':
        asked = params.get('protocolVersion')
        return ok({'protocolVersion': asked if asked in SUPPORTED_VERSIONS else PROTOCOL_VERSION,
                   'capabilities': {'tools': {}}, 'serverInfo': {'name': 'devbox', 'version': '0.1.0'}})
    if method == 'ping':
        return ok({})
    if method == 'tools/list':
        return ok({'tools': [{k: v for k, v in t.items() if k != 'handler'} for t in tools.values()]})
    if method == 'tools/call':
        arguments = params.get('arguments')
        arguments = {} if arguments is None else arguments
        if not isinstance(arguments, dict):
            return error(-32602, 'arguments must be an object')
        try:
            return ok(call_tool(tools, params.get('name'), arguments))
        except KeyError:
            return error(-32602, f"Unknown tool: {params.get('name')}")
    return error(-32601, f'Method not found: {method}')


def serve(stdin=sys.stdin, stdout=sys.stdout):
    from devbox.cli import cli
    cli.use_relay_without_socket()
    tools = tool_table()
    for line in stdin:
        if not line.strip():
            continue
        try:
            message = json.loads(line)
            if not isinstance(message, dict):
                raise ValueError('not an object')
        except ValueError:
            response = {'jsonrpc': '2.0', 'id': None, 'error': {'code': -32700, 'message': 'Parse error'}}
        else:
            response = handle(tools, message)
        if response is not None:
            stdout.write(json.dumps(response) + '\n')
            stdout.flush()


if __name__ == '__main__':
    os.environ['DEVBOX_CLIENT'] = 'mcp'  # the gateway counts these calls apart from the CLI's
    serve()
