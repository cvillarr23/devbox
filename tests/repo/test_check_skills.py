import importlib.util
import shutil
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
spec = importlib.util.spec_from_file_location('check_skills', ROOT / 'scripts/check_skills.py')
check_skills = importlib.util.module_from_spec(spec)
spec.loader.exec_module(check_skills)

GOOD = '---\nname: {name}\ndescription: Does a thing.\n---\n\n{body}\n'


@pytest.fixture
def repo(tmp_path):
    """A copy of the real app, bin and skills that a test can break."""
    for part in ('app/devbox/cli/cli.py', 'app/devbox/cli/mcp_server.py'):
        (tmp_path / part).parent.mkdir(parents=True, exist_ok=True)
        shutil.copy(ROOT / part, tmp_path / part)
    shutil.copytree(ROOT / 'bin', tmp_path / 'bin')
    shutil.copytree(ROOT / 'plugins', tmp_path / 'plugins')
    return tmp_path


def add_skill(repo, name, text, directory=None):
    d = repo / 'plugins/devbox/skills' / (directory or name)
    d.mkdir(parents=True, exist_ok=True)
    (d / 'SKILL.md').write_text(text)


def test_shipped_skills_are_valid():
    assert check_skills.check(ROOT) == []


def test_good_fixture_passes(repo):
    add_skill(repo, 'extra', GOOD.format(name='extra', body='Run `devbox spawn --agent claude` or `devbox msg who`.'))
    assert check_skills.check(repo) == []


@pytest.mark.parametrize('text, message', [
    ('no frontmatter here\n', 'no frontmatter'),
    ('---\ndescription: x\n---\n', 'no name'),
    ('---\nname: other\ndescription: x\n---\n', 'does not match directory "bad"'),
    ('---\nname: bad\n---\n', 'no description'),
    ('---\nname: bad\ndescription: ' + 'x' * 1025 + '\n---\n', 'over the 1024 limit'),
    (GOOD.format(name='bad', body='Run `devbox frobnicate`.'), '`devbox frobnicate` is not a devbox subcommand'),
    (GOOD.format(name='bad', body='```bash\ndevbox-msg shout parent\n```'), '`devbox-msg shout` is not a message action'),
    (GOOD.format(name='bad', body='Run `devbox msg shout`.'), '`devbox-msg shout` is not a message action'),
    (GOOD.format(name='bad', body='Run `devbox-gone`.'), '`devbox-gone` is not a script'),
    (GOOD.format(name='bad', body='Call `session_vanish`.'), 'MCP tool `session_vanish` does not exist'),
    (GOOD.format(name='bad', body='Call `mcp__devbox__teleport_now`.'), 'MCP tool `teleport_now` does not exist'),
])
def test_bad_fixture_is_reported(repo, text, message):
    add_skill(repo, 'bad', text)
    problems = check_skills.check(repo)
    assert any(message in p and 'bad/SKILL.md' in p for p in problems), problems


def test_name_must_be_lowercase_hyphenated(repo):
    add_skill(repo, 'Bad_Name', GOOD.format(name='Bad_Name', body=''))
    assert any('lowercase letters, digits and hyphens' in p for p in check_skills.check(repo))


def test_description_at_the_limit_passes(repo):
    add_skill(repo, 'bad', '---\nname: bad\ndescription: ' + 'x' * 1024 + '\n---\n')
    assert check_skills.check(repo) == []


def test_prose_is_not_checked(repo):
    add_skill(repo, 'bad', GOOD.format(name='bad', body='A devbox session shares the devbox notes.'))
    assert check_skills.check(repo) == []


def test_multiline_description_is_joined(repo):
    add_skill(repo, 'bad', '---\nname: bad\ndescription: first\n  second\n---\n')
    assert check_skills.check(repo) == []


def test_missing_skill_file(repo):
    (repo / 'plugins/devbox/skills/empty').mkdir()
    assert any('empty/SKILL.md: missing' in p for p in check_skills.check(repo))
