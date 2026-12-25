"""A scripted fake harness: plays a flow of hook payloads (or the CLI) the way an agent would and shows what
reached the model on each delivery channel (messaging/adapters.py).

    python3 tests/unit/messaging/fake_agent.py --harness codex --session s1 --pane 0 \
        tests/fixtures/hooks/codex-0.180/deliver.jsonl

For claude and codex it runs `devbox-status hook --agent HARNESS` once per payload, with the session and pane in
the Zellij environment the way a pane's agent has them, and checks each output against the harness's output
schema (Codex 0.180's, from its binary). For cli-only it runs `devbox-msg inbox --unread`, as an agent with no
hooks would. Each delivery prints as {event, channel, text}, TEXT being what the model reads. The state directory
is whatever DEVBOX_STATE_DIR says, so tests point it at a temp dir.
"""
import argparse
import json
import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
APP = ROOT / 'app'
SCHEMAS = {'codex': ROOT / 'tests/fixtures/hooks/codex-0.180/schemas'}
CHANNELS = {'SessionStart': 'start', 'UserPromptSubmit': 'prompt', 'Stop': 'stop'}


def play(harness, payloads, session, pane):
    """The deliveries for PAYLOADS (one hook payload each) sent to SESSION:PANE by HARNESS."""
    if harness == 'cli-only':
        text = _run([str(APP / 'cli.py'), 'devbox-msg', 'inbox', '--unread'], '', session, pane)
        return [{'event': None, 'channel': 'cli', 'text': text}] if text.strip() else []
    deliveries = []
    for payload in payloads:
        output = hook(harness, payload, session, pane)
        if output:
            deliveries.append(_delivery(payload['hook_event_name'], output))
    return deliveries


def hook(harness, payload, session, pane):
    """The JSON devbox's hook answers PAYLOAD with, checked against HARNESS's output schema; None for no output."""
    text = _run([str(APP / 'devbox-status'), 'hook', '--agent', harness], json.dumps(payload), session, pane)
    if not text.strip():
        return None
    output = json.loads(text)
    schema = output_schema(harness, payload['hook_event_name'])
    if schema is not None and not fits(schema, output):
        raise AssertionError('%s output does not fit its %s schema: %s' % (harness, payload['hook_event_name'], text))
    return output


def output_schema(harness, event):
    """HARNESS's output schema for EVENT, or None when devbox has none for it (Claude publishes none)."""
    folder = SCHEMAS.get(harness)
    path = folder and folder / ('%s.output.json' % _schema_name(event))
    return json.loads(path.read_text()) if path and path.exists() else None


def _schema_name(event):
    """`UserPromptSubmit` -> `user-prompt-submit`."""
    return ''.join('-' + c.lower() if c.isupper() else c for c in event).lstrip('-')


def _delivery(event, output):
    """What the model reads from one hook OUTPUT: the injected context, or the reason a Stop was blocked."""
    if output.get('decision') == 'block':
        return {'event': event, 'channel': 'stop', 'text': output.get('reason') or ''}
    context = (output.get('hookSpecificOutput') or {}).get('additionalContext') or ''
    return {'event': event, 'channel': CHANNELS.get(event), 'text': context}


# Session detection trusts these before the Zellij pane, so the agent running the tests must not leak them.
FOREIGN_IDENTITY = ('DEVBOX_SESSION', 'CLAUDE_CODE_SESSION_ID', 'CODEX_THREAD_ID', 'CODEX_SESSION_ID')


def _run(argv, stdin, session, pane):
    env = {k: v for k, v in os.environ.items() if k not in FOREIGN_IDENTITY}
    env.update(ZELLIJ='0', ZELLIJ_SESSION_NAME=session, ZELLIJ_PANE_ID=pane)
    result = subprocess.run([sys.executable] + argv, input=stdin, capture_output=True, text=True, env=env,
                            timeout=30, check=True)
    return result.stdout


def fits(schema, value, root=None):
    """VALUE fits the JSON SCHEMA: the draft-07 subset Codex's hook schemas use ($ref to definitions, allOf,
    type, const, enum, properties, required, additionalProperties: false)."""
    root = root or schema
    if '$ref' in schema:
        return fits(root['definitions'][schema['$ref'].rsplit('/', 1)[1]], value, root)
    if value is None and 'default' in schema and schema['default'] is None:
        return True
    checks = (all(fits(s, value, root) for s in schema.get('allOf', [])),
              _type_fits(schema.get('type'), value),
              'const' not in schema or value == schema['const'],
              'enum' not in schema or value in schema['enum'],
              not isinstance(value, dict) or _object_fits(schema, value, root))
    return all(checks)


def _type_fits(kind, value):
    kinds = {'string': str, 'boolean': bool, 'object': dict, 'array': list, 'null': type(None),
             'integer': int, 'number': (int, float)}
    return kind is None or any(isinstance(value, kinds[k]) for k in ([kind] if isinstance(kind, str) else kind))


def _object_fits(schema, value, root):
    properties = schema.get('properties', {})
    if schema.get('additionalProperties') is False and set(value) - set(properties):
        return False
    return (set(schema.get('required', [])) <= set(value)
            and all(fits(properties[k], v, root) for k, v in value.items() if k in properties))


def main():
    parser = argparse.ArgumentParser(description=__doc__.split('\n\n')[0])
    parser.add_argument('--harness', choices=('claude', 'codex', 'cli-only'), required=True)
    parser.add_argument('--session', required=True)
    parser.add_argument('--pane', default='0')
    parser.add_argument('flow', nargs='?', help='a .jsonl of hook payloads (not used for cli-only)')
    args = parser.parse_args()
    payloads = [json.loads(l) for l in Path(args.flow).read_text().splitlines() if l] if args.flow else []
    for delivery in play(args.harness, payloads, args.session, args.pane):
        print(json.dumps(delivery))


if __name__ == '__main__':
    main()
