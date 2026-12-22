from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[2]


def service(name):
    return yaml.safe_load((ROOT / name).read_text())['services']['devbox']


def test_work_compose_pulls_the_release_image_without_building():
    work = service('compose.work.yaml')
    assert 'build' not in work
    assert work['image'] == service('compose.yaml')['image']


def test_work_compose_keeps_logins_in_its_own_project_volumes():
    data = yaml.safe_load((ROOT / 'compose.work.yaml').read_text())
    assert data['name'] == 'devbox-work'
    mounts = {v.split(':')[1]: v.split(':')[0] for v in data['services']['devbox']['volumes']}
    for target, volume in {'/home/devbox': 'home', '/home/devbox/.claude': 'claude', '/home/devbox/.codex': 'codex',
                           '/home/devbox/.config/gh': 'gh', '/data': 'state'}.items():
        assert mounts[target] == volume
        assert volume in data['volumes']


def test_work_compose_needs_only_released_files():
    """The README downloads compose.work.yaml, config/seccomp-docker.json and .env.work.example; nothing else."""
    text = (ROOT / 'compose.work.yaml').read_text()
    local = {line.split('./', 1)[1].split()[0].rstrip('"') for line in text.splitlines()
             if './' in line and not line.lstrip().startswith('#')}
    assert local == {'config/seccomp-docker.json'}
