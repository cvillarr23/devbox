import json
import os
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / 'scripts' / 'release-label.sh'


def check(draft, labels, pr='42'):
    env = {**os.environ, 'DRAFT': str(draft).lower(), 'RELEASE_LABELS': json.dumps(labels), 'PR_NUMBER': pr}
    return subprocess.run([SCRIPT], env=env, capture_output=True, text=True)


@pytest.mark.parametrize('label', ['release:major', 'release:minor', 'release:patch', 'release:skip'])
def test_ready_with_one_label_passes(label):
    r = check(False, ['needs-review', label])
    assert r.returncode == 0, r.stderr
    assert label in r.stdout


def test_ready_without_a_label_fails_with_the_rules_and_command():
    r = check(False, ['needs-review'])
    assert r.returncode != 0
    for label in ['release:major', 'release:minor', 'release:patch', 'release:skip']:
        assert label in r.stdout
    assert 'gh pr edit 42 --add-label' in r.stdout


def test_ready_with_two_labels_fails():
    r = check(False, ['release:minor', 'release:patch'])
    assert r.returncode != 0
    assert 'pick one release label' in r.stdout


def test_unknown_release_label_fails_even_alone():
    r = check(False, ['release:huge'])
    assert r.returncode != 0
    assert 'release:huge' in r.stdout


def test_draft_without_a_label_passes_with_a_warning():
    r = check(True, [])
    assert r.returncode == 0
    assert 'warning' in r.stdout.lower()


def test_draft_with_two_labels_fails():
    r = check(True, ['release:minor', 'release:patch'])
    assert r.returncode != 0


def test_label_names_are_data_not_shell(tmp_path):
    marker = tmp_path / 'ran'
    r = check(False, [f'release:$(touch {marker})'])
    assert r.returncode != 0
    assert not marker.exists()
