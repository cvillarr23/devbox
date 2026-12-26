"""config/seccomp-kubernetes.json is the Docker profile resolved for the two published architectures.

The kubelet takes a plain OCI profile, so Docker's `archMap`, `includes` and `excludes` are
resolved ahead of time, for a container with no added capabilities.
"""
import json
from pathlib import Path

CONFIG = Path(__file__).resolve().parents[2] / 'config'
NATIVE = ('SCMP_ARCH_X86_64', 'SCMP_ARCH_AARCH64')  # linux/amd64, linux/arm64
RULE_ARCHES = {'amd64', 'x86', 'x32', 'arm64', 'arm'}
DOCKER_ONLY = ('includes', 'excludes', 'minKernel', 'comment')


def _profile(name):
    return json.loads((CONFIG / name).read_text())


def _architectures(docker):
    subs = {entry['architecture']: entry['subArchitectures'] for entry in docker['archMap']}
    return [arch for native in NATIVE for arch in (native, *subs[native])]


def _applies(rule):
    """Whether a Docker rule is in force with no capabilities on one of RULE_ARCHES."""
    includes, excludes = rule.get('includes', {}), rule.get('excludes', {})
    if includes.get('caps') or RULE_ARCHES & set(excludes.get('arches', ())):
        return False
    return 'arches' not in includes or bool(RULE_ARCHES & set(includes['arches']))


def _oci_rule(rule):
    return {key: value for key, value in rule.items() if key not in DOCKER_ONLY}


def test_kubernetes_profile_covers_the_published_architectures():
    docker, kubernetes = _profile('seccomp-docker.json'), _profile('seccomp-kubernetes.json')
    assert kubernetes['architectures'] == _architectures(docker)


def test_kubernetes_profile_rules_are_the_docker_rules_resolved():
    docker, kubernetes = _profile('seccomp-docker.json'), _profile('seccomp-kubernetes.json')
    assert kubernetes['syscalls'] == [_oci_rule(rule) for rule in docker['syscalls'] if _applies(rule)]


def test_kubernetes_profile_keeps_the_docker_default_action():
    docker, kubernetes = _profile('seccomp-docker.json'), _profile('seccomp-kubernetes.json')
    for key in ('defaultAction', 'defaultErrnoRet'):
        assert kubernetes[key] == docker[key]
