import json
import os
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / 'scripts' / 'release.sh'
CI_SCRIPT = ROOT / 'scripts' / 'release-ci.sh'
PINS = ['compose.yaml', 'deploy/kubernetes/deployment.yaml',
        'deploy/kubernetes-workers/kustomization.yaml',
        'deploy/kubernetes/kustomization.yaml', 'plugins/devbox/.claude-plugin/plugin.json', 'compose.work.yaml',
        'scripts/install-macos.sh']


def sh(code, cwd=None, script=SCRIPT):
    return subprocess.run(['bash', '-c', f'source {script}; {code}'], cwd=cwd, env=outside_actions(),
                          capture_output=True, text=True)


def outside_actions():
    """The environment without GITHUB_*: the CI run's own event and ref would change what `plan` does."""
    return {name: value for name, value in os.environ.items() if not name.startswith('GITHUB_')}


def ci(code, cwd=None):
    """release-ci.sh with pr_labels reading the release:* words in the commit's own subject."""
    stub = "pr_labels() { git log -1 --format=%s \"$1\" | grep -o 'release:[a-z]*' || true; }"
    return sh(f'{stub}; {code}', cwd=cwd, script=CI_SCRIPT)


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
            'Merge pull request #108 from x/y', 'Direct push without a PR', 'Fix thing (#140)', 'Release v0.1.14']):
        git('commit', '-q', '--allow-empty', '-m', subject)
        if i == 0:
            git('tag', 'v0.0.1')
    r = sh('release_prs v0.0.1..HEAD', cwd=tmp_path)
    assert r.stdout.splitlines() == ['- Add bao-elevate (#134)', '- Fix thing (#140)']


def test_release_assets_missing_names_only_what_the_release_lacks(tmp_path):
    gh = tmp_path / 'gh'
    gh.write_text('#!/bin/sh\nprintf "SHA256SUMS\\ndevbox-1.2.3.tar.gz\\n"\n')
    gh.chmod(0o755)
    r = subprocess.run(['bash', '-c', f'source {SCRIPT}; release_assets_missing 1.2.3 devbox-1.2.3.tar.gz SHA256SUMS '
                        'SHA256SUMS.minisig'], env={'PATH': f'{tmp_path}:/usr/bin:/bin'}, capture_output=True, text=True)
    assert r.stdout.split() == ['SHA256SUMS.minisig']


def test_release_assets_are_a_tarball_of_the_ref_and_its_checksum(tmp_path):
    r = subprocess.run([ROOT / 'scripts/release-assets.sh', '9.9.9', 'HEAD', tmp_path], cwd=ROOT,
                       capture_output=True, text=True)
    assert r.returncode == 0, r.stderr
    assert sorted(p.name for p in tmp_path.iterdir()) == ['SHA256SUMS', 'devbox-9.9.9.tar.gz']
    assert (tmp_path / 'SHA256SUMS').read_text().endswith('  devbox-9.9.9.tar.gz\n')
    check = subprocess.run(['shasum', '-a', '256', '-c', 'SHA256SUMS'], cwd=tmp_path, capture_output=True)
    assert check.returncode == 0
    names = subprocess.run(['tar', '-tzf', tmp_path / 'devbox-9.9.9.tar.gz'], capture_output=True, text=True).stdout
    assert 'devbox-9.9.9/scripts/install-macos.sh' in names.split()


@pytest.mark.parametrize('bump,out', [('patch', '0.3.3'), ('minor', '0.4.0'), ('major', '1.0.0')])
def test_next_version(bump, out):
    assert ci(f'next_version 0.3.2 {bump}').stdout.strip() == out


@pytest.mark.parametrize('bumps,out', [('patch skip minor patch', 'minor'), ('skip skip', 'skip'), ('', 'skip'),
                                       ('patch major minor', 'major')])
def test_highest_bump(bumps, out):
    assert ci(f'printf "%s\\n" {bumps} | grep . | highest_bump').stdout.strip() == out


def release_repo(tmp_path, subjects):
    """A repo whose pins say 0.3.2, tagged v0.3.2, with one empty commit per subject on top."""
    def git(*a):
        subprocess.run(['git', *a], cwd=tmp_path, check=True, capture_output=True)
    copy_pins(tmp_path)
    old = sh(f'current_version {tmp_path}').stdout.strip()
    assert sh(f'bump_pins {tmp_path} {old} 0.3.2').returncode == 0
    git('init', '-q')
    git('config', 'user.email', 'a@b.c')
    git('config', 'user.name', 'n')
    git('add', '.')
    git('commit', '-qm', 'Base')
    git('tag', 'v0.3.2')
    for subject in subjects:
        git('commit', '-q', '--allow-empty', '-m', subject)


@pytest.mark.parametrize('subjects,lines', [
    (['Fix a thing (#1)', 'Direct push'], ['bump=patch', 'skip=false', 'version=0.3.3']),
    (['Fix (#1)', 'Feature release:minor (#2)', 'Docs release:skip (#3)'], ['bump=minor', 'version=0.4.0']),
    (['Docs release:skip (#3)', 'CI release:skip (#4)'], ['bump=skip', 'skip=true']),
    ([], ['bump=skip', 'skip=true']),
    (['Release v0.3.2'], ['skip=true']),
])
def test_plan_picks_the_highest_bump_since_the_last_tag(tmp_path, subjects, lines):
    release_repo(tmp_path, subjects)
    r = ci('plan HEAD', cwd=tmp_path)
    assert r.returncode == 0, r.stderr
    out = r.stdout.splitlines()
    assert 'prev=v0.3.2' in out
    for line in lines:
        assert line in out
    assert ('skip=true' in out) != any(o.startswith('version=') for o in out)


def test_plan_refuses_pins_that_disagree_with_the_last_tag(tmp_path):
    release_repo(tmp_path, ['Fix (#1)'])
    subprocess.run(['git', 'tag', 'v0.3.3'], cwd=tmp_path, check=True)
    r = ci('plan HEAD', cwd=tmp_path)
    assert r.returncode != 0 and 'pins say 0.3.2' in r.stderr


def test_commit_pushes_the_release_commit_or_steps_aside(tmp_path):
    origin, work = tmp_path / 'origin.git', tmp_path / 'work'
    work.mkdir()
    release_repo(work, ['Fix (#1)'])
    run = lambda *a, cwd=work: subprocess.run(a, cwd=cwd, check=True, capture_output=True, text=True).stdout.strip()
    run('git', 'init', '-q', '--bare', str(origin))
    run('git', 'remote', 'add', 'origin', str(origin))
    run('git', 'push', '-q', 'origin', 'HEAD:refs/heads/main')
    sha = run('git', 'rev-parse', 'HEAD')
    r = ci(f'commit {sha} 0.3.3', cwd=work)
    assert r.returncode == 0, r.stderr
    assert r.stdout.strip() == run('git', 'rev-parse', 'refs/heads/main', cwd=origin)
    assert run('git', 'log', '-1', '--format=%s', 'main', cwd=origin) == 'Release v0.3.3'
    assert '"version": "0.3.3"' in run('git', 'show', 'main:plugins/devbox/.claude-plugin/plugin.json', cwd=origin)
    run('git', 'commit', '-q', '--allow-empty', '-m', 'Another fix (#2)')  # main moves on past sha
    run('git', 'push', '-q', 'origin', 'HEAD:refs/heads/main')
    run('git', 'reset', '-q', '--hard', sha)
    r = ci(f'commit {sha} 0.3.3', cwd=work)
    assert r.returncode == 0 and r.stdout == '' and 'moved past' in r.stderr


def test_plan_finishes_a_release_committed_but_never_tagged(tmp_path):
    release_repo(tmp_path, ['Fix (#1)'])
    r = subprocess.run(['bash', '-c', f'source {SCRIPT}; bump_pins . 0.3.2 0.3.3'], cwd=tmp_path, capture_output=True)
    assert r.returncode == 0
    subprocess.run(['git', 'commit', '-qam', 'Release v0.3.3'], cwd=tmp_path, check=True)
    release = subprocess.run(['git', 'rev-parse', 'HEAD'], cwd=tmp_path, capture_output=True, text=True).stdout.strip()
    subprocess.run(['git', 'commit', '-q', '--allow-empty', '-m', 'Fix the release workflow release:skip (#2)'],
                   cwd=tmp_path, check=True)
    r = ci('plan HEAD', cwd=tmp_path)
    assert r.returncode == 0, r.stderr
    out = r.stdout.splitlines()
    assert {'prev=v0.3.2', 'skip=false', 'version=0.3.3', 'resume=' + release} <= set(out)


def test_plan_refuses_pins_ahead_without_a_release_commit(tmp_path):
    release_repo(tmp_path, [])
    subprocess.run(['bash', '-c', f'source {SCRIPT}; bump_pins . 0.3.2 0.3.3'], cwd=tmp_path, check=True)
    subprocess.run(['git', 'commit', '-qam', 'Hand-edited pins (#3)'], cwd=tmp_path, check=True)
    r = ci('plan HEAD', cwd=tmp_path)
    assert r.returncode != 0 and 'pins say 0.3.3' in r.stderr


def test_plan_ignores_the_event_and_ref_of_the_run_testing_it(tmp_path, monkeypatch):
    monkeypatch.setenv('GITHUB_EVENT_NAME', 'workflow_dispatch')
    monkeypatch.setenv('GITHUB_REF', 'refs/tags/v0.0.1')
    release_repo(tmp_path, ['Fix (#1)'])
    r = ci('plan HEAD', cwd=tmp_path)
    assert r.returncode == 0, r.stderr
    assert 'version=0.3.3' in r.stdout.splitlines()


def manual_plan(tmp_path, ref='refs/heads/main', runs='echo 0', event='workflow_dispatch'):
    """plan HEAD's SHA as an Actions run of EVENT on REF, with gh answering the CI query by running RUNS."""
    env = f'export GITHUB_EVENT_NAME={event} GITHUB_REF={ref}'
    return ci(f'{env}; gh() {{ echo "gh $*" >&2; {runs}; }}; plan "$(git rev-parse HEAD)"', cwd=tmp_path)


@pytest.mark.parametrize('ref', ['refs/heads/fix/x', 'refs/tags/v0.3.2', 'refs/heads/main-2', ''])
def test_plan_refuses_a_manual_run_off_main(tmp_path, ref):
    release_repo(tmp_path, ['Fix (#1)'])
    r = manual_plan(tmp_path, ref=ref, runs='echo 1')
    assert r.returncode != 0 and 'release main only' in r.stderr
    assert r.stdout == ''


def test_plan_releases_a_manual_run_only_with_green_ci(tmp_path):
    release_repo(tmp_path, ['Fix (#1)'])
    head = subprocess.run(['git', 'rev-parse', 'HEAD'], cwd=tmp_path, capture_output=True, text=True).stdout.strip()
    r = manual_plan(tmp_path, runs='echo 0')
    assert r.returncode != 0 and 'no successful CI run' in r.stderr
    assert 'skip=false' not in r.stdout
    r = manual_plan(tmp_path, runs='echo 1')
    assert r.returncode == 0, r.stderr
    assert 'version=0.3.3' in r.stdout.splitlines()
    assert f'--workflow ci.yaml --branch main --event push --commit {head} --status success' in r.stderr


def test_plan_refuses_a_manual_run_when_ci_cannot_be_read(tmp_path):
    release_repo(tmp_path, ['Fix (#1)'])
    r = manual_plan(tmp_path, runs='return 1')
    assert r.returncode != 0 and 'cannot read the CI runs' in r.stderr
    assert 'skip=false' not in r.stdout


def test_plan_needs_no_ci_run_when_a_manual_run_releases_nothing(tmp_path):
    release_repo(tmp_path, ['Docs release:skip (#3)'])
    r = manual_plan(tmp_path)
    assert r.returncode == 0, r.stderr
    assert 'skip=true' in r.stdout.splitlines() and 'gh run' not in r.stderr


def test_plan_needs_no_ci_run_to_finish_a_release_by_hand(tmp_path):
    release_repo(tmp_path, ['Fix (#1)'])
    subprocess.run(['bash', '-c', f'source {SCRIPT}; bump_pins . 0.3.2 0.3.3'], cwd=tmp_path, check=True)
    subprocess.run(['git', 'commit', '-qam', 'Release v0.3.3'], cwd=tmp_path, check=True)
    r = manual_plan(tmp_path)
    assert r.returncode == 0, r.stderr
    assert 'bump=resume' in r.stdout.splitlines() and 'gh run' not in r.stderr


def test_plan_after_ci_passes_does_not_query_ci_again(tmp_path):
    release_repo(tmp_path, ['Fix (#1)'])
    r = manual_plan(tmp_path, event='workflow_run')
    assert r.returncode == 0, r.stderr
    assert 'version=0.3.3' in r.stdout.splitlines() and 'gh run' not in r.stderr


def test_release_pr_checks_leave_out_macos_and_kind(tmp_path):
    checks = [{'name': name, 'bucket': 'fail', 'workflow': workflow} for name, workflow in
              [('test', 'Test and publish'), ('install', 'macOS'), ('smoke (arm64)', 'kind')]]
    gh = tmp_path / 'gh'
    gh.write_text("#!/bin/sh\n# gh pr checks N -R REPO --json FIELDS --jq FILTER\n"
                  f"echo '{json.dumps(checks)}' | jq -r \"$9\"\n")
    gh.chmod(0o755)
    r = subprocess.run(['bash', '-c', f'source {SCRIPT}; pr_checks 1'], env={'PATH': f'{tmp_path}:/usr/bin:/bin'},
                       capture_output=True, text=True)
    assert r.stdout.splitlines() == ['fail test'], r.stderr
