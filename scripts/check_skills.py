#!/usr/bin/env python3
"""Lint the plugin skills: frontmatter, name/directory match, description length,
and that every devbox command or MCP tool a skill mentions exists.

Usage: scripts/check_skills.py [REPO_ROOT]   (exit 1 with one line per problem)
"""
import ast
import re
import sys
from pathlib import Path

# Claude Code truncates a skill's description (plus when_to_use) at 1,536
# characters in the skill listing; names follow the Agent Skills 64 limit.
DESCRIPTION_MAX = 1536
NAME_MAX = 64
NAME_RE = re.compile(r'[a-z0-9]+(-[a-z0-9]+)*')


def parse_frontmatter(text):
    """Return (fields, body) or (None, text) when there is no frontmatter block."""
    match = re.match(r'---\n(.*?)\n---\n?(.*)', text, re.S)
    if not match:
        return None, text
    fields, key = {}, None
    for line in match.group(1).splitlines():
        top = re.match(r'([A-Za-z_-]+):\s*(.*)', line)
        if top:
            key = top.group(1)
            fields[key] = top.group(2).strip().strip('"\'')
        elif key and line.strip():
            fields[key] += ' ' + line.strip()
    return fields, match.group(2)


def _str_args(call):
    return [a.value for a in call.args if isinstance(a, ast.Constant) and isinstance(a.value, str)]


def _receiver(call):
    return call.func.value.id if isinstance(call.func.value, ast.Name) else None


def cli_commands(cli_path):
    """Top-level `devbox` subcommands and `devbox msg` actions, read from app/cli.py."""
    tree = ast.parse(cli_path.read_text())
    top, msg = set(), set()
    for fn in (n for n in ast.walk(tree) if isinstance(n, ast.FunctionDef)):
        for node in ast.walk(fn):
            if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute):
                if node.func.attr == 'add_parser' and _receiver(node) == 'sub':
                    (msg if fn.name == '_msg_parser' else top).update(_str_args(node))
            # main() routes some subcommands before argparse: sys.argv[2:3] == ['x']
            if fn.name == 'main' and isinstance(node, ast.Compare) and isinstance(node.left, ast.Subscript) \
                    and 'argv' in ast.dump(node.left):
                for comp in node.comparators:
                    if isinstance(comp, ast.List):
                        top.update(e.value for e in comp.elts if isinstance(e, ast.Constant))
    return top, msg


def mcp_tools(server_path):
    """Tool names from the (name, description, schema, handler) tuples in mcp_server._tools."""
    tree = ast.parse(server_path.read_text())
    names = set()
    for fn in (n for n in ast.walk(tree) if isinstance(n, ast.FunctionDef) and n.name == '_tools'):
        for node in ast.walk(fn):
            if isinstance(node, ast.Tuple) and len(node.elts) == 4 and isinstance(node.elts[0], ast.Constant):
                names.add(node.elts[0].value)
    return names


def code_text(body):
    """Concatenate fenced blocks and inline code spans; prose is not checked."""
    fenced = re.findall(r'^(```|~~~).*?\n(.*?)^\1', body, re.S | re.M)
    rest = re.sub(r'^(```|~~~).*?^\1', '', body, flags=re.S | re.M)
    return [c for _, c in fenced] + re.findall(r'`([^`\n]+)`', rest)


def check_references(label, body, known):
    problems = []
    top, msg, tools, bins, skills = known
    for chunk in code_text(body):
        for line in chunk.splitlines():
            for m in re.finditer(r'\bdevbox-([a-z][a-z-]*)\b', line):
                name = 'devbox-' + m.group(1)
                if name not in bins and name not in skills:
                    problems.append(f'{label}: `{name}` is not a script in bin/ or a skill')
                if name == 'devbox-msg':
                    problems += _msg_action(label, line[m.end():], msg)
            for m in re.finditer(r'(?<![\w-])devbox\s+([a-z][a-z-]*)\b', line):
                sub = m.group(1)
                if sub not in top:
                    problems.append(f'{label}: `devbox {sub}` is not a devbox subcommand '
                                    f'(known: {", ".join(sorted(top))})')
                elif sub == 'msg':
                    problems += _msg_action(label, line[m.end():], msg)
            for m in re.finditer(r'(mcp__devbox__)?(?<![a-z])([a-z]+(?:_[a-z]+)+)(?![a-z])', line):
                word = m.group(2)
                family = word.split('_')[0]
                if (m.group(1) or any(t.startswith(family + '_') for t in tools)) and word not in tools:
                    problems.append(f'{label}: MCP tool `{word}` does not exist (known: {", ".join(sorted(tools))})')
    return sorted(set(problems))


def _msg_action(label, rest, actions):
    m = re.match(r'\s+([a-z][a-z-]*)\b', rest)
    if m and m.group(1) not in actions:
        return [f'{label}: `devbox-msg {m.group(1)}` is not a message action (known: {", ".join(sorted(actions))})']
    return []


def check(root):
    root = Path(root)
    skills_dir = root / 'plugins/devbox/skills'
    top, msg = cli_commands(root / 'app/cli.py')
    tools = mcp_tools(root / 'app/mcp_server.py')
    bins = {p.name for p in (root / 'bin').iterdir()}
    dirs = sorted(p for p in skills_dir.iterdir() if p.is_dir())
    known = (top, msg, tools, bins, {p.name for p in dirs})
    problems = []
    for d in dirs:
        label = f'{d.relative_to(root)}/SKILL.md'
        path = d / 'SKILL.md'
        if not path.is_file():
            problems.append(f'{label}: missing')
            continue
        fields, body = parse_frontmatter(path.read_text())
        if fields is None:
            problems.append(f'{label}: no frontmatter block (expected leading --- ... ---)')
            continue
        name = fields.get('name', '')
        if not name:
            problems.append(f'{label}: frontmatter has no name')
        elif name != d.name:
            problems.append(f'{label}: name "{name}" does not match directory "{d.name}"')
        elif len(name) > NAME_MAX or not NAME_RE.fullmatch(name):
            problems.append(f'{label}: name "{name}" must be lowercase letters, digits and hyphens, at most {NAME_MAX} characters')
        description = fields.get('description', '')
        length = len(description) + len(fields.get('when_to_use', ''))
        if not description:
            problems.append(f'{label}: frontmatter has no description')
        elif length > DESCRIPTION_MAX:
            problems.append(f'{label}: description is {length} characters, over the {DESCRIPTION_MAX} limit')
        problems += check_references(label, body, known)
    if not dirs:
        problems.append(f'{skills_dir}: no skills found')
    return problems


def main():
    root = Path(sys.argv[1]) if len(sys.argv) > 1 else Path(__file__).resolve().parents[1]
    problems = check(root)
    for p in problems:
        print(f'check_skills: {p}', file=sys.stderr)
    if problems:
        sys.exit(1)
    print('check_skills: all skills ok')


if __name__ == '__main__':
    main()
