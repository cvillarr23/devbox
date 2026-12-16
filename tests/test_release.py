import json
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
SCRIPT = ROOT / 'scripts' / 'release.sh'
PINS = ['compose.yaml', 'deploy/kubernetes/deployment.yaml',
        'deploy/kubernetes-workers/kustomization.yaml',
        'deploy/kubernetes/kustomization.yaml', 'plugins/devbox/.claude-plugin/plugin.json', 'compose.work.yaml',
        'scripts/install-macos.sh']


def sh(code, cwd=None):
    return subprocess.run(['bash', '-c', f'source {SCRIPT}; {code}'], cwd=cwd,
                          capture_output=True, text=True)


@pytest.mark.parametrize('arg,out', [('0.1.14', '0.1.14'), ('v1.2.3', '1.2.3')])
def test_normalize_version(arg, out):
    assert sh(f'normalize_version {arg}').stdout.strip() == out


@pytest.mark.parametrize('arg', ['1.2', '1.2.3.4', 'x', '01.2.3', '1.2.3-rc1', ''])
def test_normalize_version_rejects(arg):
    assert sh(f'normalize_version "{arg}"').returncode != 0


@pytest.mark.parametrize('a,b,gt', [('0.1.14', '0.1.13', True), ('0.1.13', '0.1.13', False),
                                    ('0.1.9', '0.1.10', False), ('0.2.0', '0.1.99', True)])
def test_version_gt(a, b, gt):
    assert (sh(f'version_gt {a} {b}').returncode == 0) is gt


def copy_pins(tmp_path):
    for f in PINS:
        (tmp_path / f).parent.mkdir(parents=True, exist_ok=True)
        shutil.copy(ROOT / f, tmp_path / f)


def test_bump_pins_rewrites_every_pin(tmp_path):
    copy_pins(tmp_path)
    old = sh(f'current_version {tmp_path}').stdout.strip()
    assert old
    r = sh(f'bump_pins {tmp_path} {old} 9.8.7')
    assert r.returncode == 0, r.stderr
    assert json.loads((tmp_path / PINS[4]).read_text())['version'] == '9.8.7'
    assert 'devbox:9.8.7\n' in (tmp_path / PINS[0]).read_text()
    assert 'devbox:9.8.7\n' in (tmp_path / PINS[1]).read_text()
    assert 'newTag: 9.8.7\n' in (tmp_path / PINS[2]).read_text()
    assert 'newTag: 9.8.7\n' in (tmp_path / PINS[3]).read_text()
    assert 'devbox:9.8.7\n' in (tmp_path / PINS[5]).read_text()
    assert '\nDEVBOX_VERSION=9.8.7\n' in (tmp_path / PINS[6]).read_text()
    for f in PINS:  # nothing but the version changed
        before = (ROOT / f).read_text().replace(old, '9.8.7')
        assert (tmp_path / f).read_text() == before


def test_bump_pins_refuses_when_a_pin_is_missing(tmp_path):
    copy_pins(tmp_path)
    old = sh(f'current_version {tmp_path}').stdout.strip()
    (tmp_path / PINS[3]).write_text('newTag: 0.0.1\n')
    r = sh(f'bump_pins {tmp_path} {old} 9.8.7')
    assert r.returncode != 0 and 'kustomization.yaml' in r.stderr


def test_release_prs_from_commit_subjects(tmp_path):
    def git(*a):
        subprocess.run(['git', *a], cwd=tmp_path, check=True, capture_output=True)
    git('init', '-q')
    git('config', 'user.email', 'a@b.c')
    git('config', 'user.name', 'n')
    for i, subject in enumerate([
            'Old change (#1)', 'Add bao-elevate (#125) (#134)', 'Bump devbox release pins to 0.1.13 (#128)',
            'Merge pull request #108 from x/y', 'Direct push without a PR', 'Fix thing (#140)']):
        git('commit', '-q', '--allow-empty', '-m', subject)
        if i == 0:
            git('tag', 'v0.0.1')
    r = sh('release_prs v0.0.1..HEAD', cwd=tmp_path)
    assert r.stdout.splitlines() == ['- Add bao-elevate (#134)', '- Fix thing (#140)']
