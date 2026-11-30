"""Check the rendered Kubernetes images against the Docker release pin.

Reads one rendered manifest stream on stdin and checks every Deployment's containers.
"""
from pathlib import Path
import sys
import yaml

root = Path(__file__).resolve().parents[1]
compose = yaml.safe_load((root / 'compose.yaml').read_text())
expected = compose['services']['devbox']['image']
deployments = [item for item in yaml.safe_load_all(sys.stdin) if item and item['kind'] == 'Deployment']
if not deployments:
    raise SystemExit('No Deployment in the rendered manifests')
for deployment in deployments:
    for container in deployment['spec']['template']['spec']['containers']:
        if container['image'] != expected:
            raise SystemExit(f"Rendered Kubernetes image {container['image']} "
                             f"({deployment['metadata']['name']}) differs from Docker image {expected}")
print('Rendered Kubernetes release images match Docker:', expected)
