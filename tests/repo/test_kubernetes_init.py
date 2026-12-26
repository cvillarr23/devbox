"""A manifest's `command` replaces the image's ENTRYPOINT, which is tini. Without it
process 1 is whatever the command ends up running, and orphans stay as zombies."""
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[2]
WORKERS = ROOT / 'deploy/kubernetes/components/workers/workers-deployment.yaml'


def test_workers_pod_runs_its_entrypoint_under_tini():
    [workers] = yaml.safe_load(WORKERS.read_text())['spec']['template']['spec']['containers']
    assert workers['command'] == ['/usr/bin/tini', '--', '/opt/devbox/bin/worker-entrypoint']
