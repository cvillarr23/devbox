import hashlib
import json
import os
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / 'desktop/scripts/release.sh'
PACKAGES = ['aarch64.dmg', 'amd64.deb', 'arm64.deb', 'x86_64.AppImage', 'aarch64.AppImage']


def run(*args, script=SCRIPT, cwd=None, env=None):
    return subprocess.run([script, *map(str, args)], cwd=cwd, env={**os.environ, **(env or {})},
                          capture_output=True, text=True)


def git(repo, *args):
    subprocess.run(['git', '-c', 'user.name=t', '-c', 'user.email=t@example.com', '-c', 'commit.gpgsign=false',
                    '-c', 'tag.gpgsign=false', *args], cwd=repo, check=True, capture_output=True)


def commit(repo, path, subject):
    (repo / path).parent.mkdir(parents=True, exist_ok=True)
    with open(repo / path, 'a') as f:
        f.write(subject + '\n')
    git(repo, 'add', '-A')
    git(repo, 'commit', '-qm', subject)


@pytest.fixture
def repo(tmp_path):
    """A repository with the release scripts, at desktop version 0.2.0, whose main is on origin."""
    repo = tmp_path / 'repo'
    for path in ('desktop/scripts/release.sh', 'scripts/release.sh', 'desktop/packaging/PKGBUILD'):
        (repo / path).parent.mkdir(parents=True, exist_ok=True)
        shutil.copy(ROOT / path, repo / path)
    (repo / 'desktop/Cargo.toml').write_text('[workspace.package]\nversion = "0.2.0"\nrust-version = "1.92"\n')
    git(repo, 'init', '-qb', 'main')
    commit(repo, 'README.md', 'Start (#1)')
    git(repo, 'update-ref', 'refs/remotes/origin/main', 'HEAD')
    return repo


def in_repo(repo, *args, env=None):
    return run(*args, script=repo / 'desktop/scripts/release.sh', cwd=repo, env=env)


def test_version_is_one_plain_version():
    assert run('version').stdout.count('.') == 2 and len(run('version').stdout.split()) == 1


def test_a_tag_has_to_name_the_version(repo):
    git(repo, 'tag', 'desktop-v0.2.0')
    git(repo, 'tag', 'desktop-v0.3.0')
    assert in_repo(repo, 'check', 'desktop-v0.2.0').returncode == 0
    refused = in_repo(repo, 'check', 'desktop-v0.3.0')
    assert refused.returncode != 0 and 'has version 0.2.0' in refused.stderr


def test_a_tag_has_to_be_on_main(repo):
    commit(repo, 'README.md', 'Not merged')
    git(repo, 'tag', 'desktop-v0.2.0')
    refused = in_repo(repo, 'check', 'desktop-v0.2.0')
    assert refused.returncode != 0 and 'not on main' in refused.stderr


def test_collect_gives_names_that_github_keeps(tmp_path):
    for path in ('deb/Devbox Desktop_0.2.0_amd64.deb', 'appimage/Devbox Desktop_0.2.0_amd64.AppImage',
                 'dmg/Devbox Desktop_0.2.0_aarch64.dmg'):
        (tmp_path / 'bundle' / path).parent.mkdir(parents=True)
        (tmp_path / 'bundle' / path).write_text(path)
    assert run('collect', tmp_path / 'bundle', tmp_path / 'out').returncode == 0
    assert sorted(p.name for p in (tmp_path / 'out').iterdir()) == [
        'devbox-desktop_0.2.0_aarch64.dmg', 'devbox-desktop_0.2.0_amd64.deb', 'devbox-desktop_0.2.0_x86_64.AppImage']


def test_collect_fails_when_nothing_was_built(tmp_path):
    assert run('collect', tmp_path, tmp_path / 'out').returncode != 0


def packages(out, names=PACKAGES):
    out.mkdir()
    for name in names:
        (out / f'devbox-desktop_0.2.0_{name}').write_text(name)
    return out


def test_assets_have_checksums_and_a_filled_in_pkgbuild(tmp_path):
    out = packages(tmp_path / 'out')
    assert run('assets', '0.2.0', out).returncode == 0
    assert subprocess.run(['sha256sum', '-c', 'SHA256SUMS'], cwd=out, capture_output=True).returncode == 0
    assert len((out / 'SHA256SUMS').read_text().splitlines()) == len(PACKAGES) + 1
    pkgbuild = (out / 'PKGBUILD').read_text()
    assert 'pkgver=0.2.0\n' in pkgbuild and 'SKIP' not in pkgbuild and 'placeholders' not in pkgbuild
    assert "sha256sums_x86_64=('%s')" % hashlib.sha256(b'amd64.deb').hexdigest() in pkgbuild
    assert "sha256sums_aarch64=('%s')" % hashlib.sha256(b'arm64.deb').hexdigest() in pkgbuild


def test_assets_refuse_a_missing_package(tmp_path):
    refused = run('assets', '0.2.0', packages(tmp_path / 'out', PACKAGES[1:]))
    assert refused.returncode != 0 and 'aarch64.dmg is missing' in refused.stderr


def test_notes_list_the_prs_the_app_is_built_from(repo):
    git(repo, 'tag', 'desktop-v0.1.0')
    commit(repo, 'desktop/app/a.rs', 'Desktop change (#2)')
    commit(repo, 'app/devbox/b.py', 'Gateway change (#3)')
    commit(repo, 'app/web/ui/c.js', 'Component change (#4)')
    git(repo, 'tag', 'desktop-v0.2.0')
    notes = in_repo(repo, 'notes', 'desktop-v0.2.0').stdout
    assert 'Changes since desktop-v0.1.0' in notes
    assert '- Desktop change (#2)\n- Component change (#4)\n' in notes and '#3' not in notes


def test_the_first_notes_need_no_previous_tag(repo):
    git(repo, 'tag', 'desktop-v0.2.0')
    result = in_repo(repo, 'notes', 'desktop-v0.2.0')
    assert result.returncode == 0 and 'first packages' in result.stdout


GH = '''#!/usr/bin/env python3
import json, os, sys
args = sys.argv[1:]
with open(os.environ['GH_LOG'], 'a') as log:
    log.write(json.dumps(args) + '\\n')
if args[:2] == ['release', 'view']:
    state = os.environ['GH_RELEASE']
    if state == 'none':
        sys.exit(1)
    print('true' if state == 'draft' else 'false')
if args[0] == 'api':
    print(os.environ['GH_LATEST'])
'''


def publish(repo, tmp_path, release='none', latest='v0.3.1'):
    """(result, gh calls) of a publish with a stand-in gh, where TAG's release is none, draft or published."""
    bin_dir, log = tmp_path / 'bin', tmp_path / 'gh.log'
    bin_dir.mkdir()
    (bin_dir / 'gh').write_text(GH)
    (bin_dir / 'gh').chmod(0o755)
    git(repo, 'tag', 'desktop-v0.2.0')
    out = packages(tmp_path / 'out')
    result = in_repo(repo, 'publish', 'desktop-v0.2.0', out, env={
        'PATH': f'{bin_dir}:{os.environ["PATH"]}', 'GH_LOG': str(log), 'GH_RELEASE': release, 'GH_LATEST': latest})
    calls = [json.loads(line) for line in log.read_text().splitlines()]
    return result, [c for c in calls if c[1] in ('create', 'upload', 'edit')]


def test_publish_uploads_to_a_draft_and_is_never_the_latest(repo, tmp_path):
    result, calls = publish(repo, tmp_path)
    assert result.returncode == 0, result.stderr
    assert [c[1] for c in calls] == ['create', 'upload', 'edit']
    assert {'--draft', '--latest=false'} <= set(calls[0])
    assert {'--draft=false', '--latest=false'} <= set(calls[2])


def test_publish_finishes_a_draft_a_failed_run_left(repo, tmp_path):
    result, calls = publish(repo, tmp_path, release='draft')
    assert result.returncode == 0 and [c[1] for c in calls] == ['upload', 'edit']


def test_publish_leaves_a_published_release_alone(repo, tmp_path):
    result, calls = publish(repo, tmp_path, release='published')
    assert result.returncode != 0 and calls == [] and 'already published' in result.stderr


def test_publish_says_when_it_hid_the_gateways_release(repo, tmp_path):
    result, _ = publish(repo, tmp_path, latest='desktop-v0.2.0')
    assert result.returncode != 0 and 'hides the gateway' in result.stderr
