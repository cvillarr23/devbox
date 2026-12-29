"""Provider keys read with the pod's own service account: which login reads which reference, and no fallback."""
import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / 'app'))
from devbox.secrets import key_ref, service_login
from devbox.store import providers
from test_key_ref import ENTITY, KEY, TOKEN, give_identity, kv  # noqa: F401  (kv is a fixture)

SHARED = 'bao:secret/team/llm#api_key'


@pytest.fixture
def pod(kv, tmp_path, monkeypatch):  # noqa: F811
    """A pod with an identity and no user login."""
    fake, _ = kv
    fake.kv['team/llm'] = {'api_key': KEY}
    (tmp_path / '.vault-token').unlink()
    give_identity(monkeypatch, tmp_path)
    return fake, key_ref.Bao(fake.url, 'team-ns', 'OpenBao')


def log_user_in(tmp_path):
    (tmp_path / '.vault-token').write_text(TOKEN)


def test_a_shared_path_needs_no_user_login(pod, tmp_path):
    fake, bao = pod
    assert key_ref.resolve(SHARED, bao) == KEY
    assert key_ref.check([SHARED], bao) == {SHARED: {'state': 'found', 'detail': '', 'login': 'service'}}
    assert fake.logins == 1 and {call[2] for call in fake.calls} == {'team-ns'}
    assert not (tmp_path / '.vault-token').exists()


def test_the_token_is_renewed_by_a_new_login_before_it_expires(pod, tmp_path, monkeypatch):
    fake, bao = pod
    now = [1000.0]
    monkeypatch.setattr(service_login, '_now', lambda: now[0])
    key_ref.resolve(SHARED, bao)
    now[0] += 3000
    key_ref.resolve(SHARED, bao)
    assert fake.logins == 1
    now[0] += 590  # ten seconds of the hour left
    assert key_ref.resolve(SHARED, bao) == KEY and fake.logins == 2


def test_a_token_revoked_early_is_replaced_once(pod):
    fake, bao = pod
    key_ref.resolve(SHARED, bao)
    fake.service_tokens.append('hvs.the-server-forgot-the-first')
    assert key_ref.resolve(SHARED, bao) == KEY and fake.logins == 2


def test_the_users_login_is_never_tried_when_the_service_account_is_refused(pod, tmp_path, monkeypatch):
    fake, bao = pod
    log_user_in(tmp_path)
    fake.service_may = ('elsewhere/',)
    with pytest.raises(key_ref.KeyRefError, match=r'the service account \(role devbox\).*team/llm.*policy'):
        key_ref.resolve(SHARED, bao)
    give_identity(monkeypatch, tmp_path, jwt='another-pod')
    service_login._tokens.clear()
    state = key_ref.check([SHARED], bao)[SHARED]
    assert state['state'] == 'error' and state['login'] == 'service'
    assert 'role devbox' in state['detail'] and 'not authorized' in state['detail']
    assert TOKEN not in fake.sent_tokens and 'another-pod' not in state['detail']


def test_the_personal_path_always_uses_the_users_login(pod, tmp_path):
    fake, bao = pod
    ref = providers.personal_ref('openrouter')
    state = key_ref.check([ref], bao)[ref]
    assert state['login'] == 'user' and 'not logged in' in state['detail']
    log_user_in(tmp_path)
    assert key_ref.write_personal('openrouter', KEY, bao) == ref and key_ref.resolve(ref, bao) == KEY
    assert fake.logins == 0 and set(fake.sent_tokens) == {TOKEN}


@pytest.mark.parametrize('missing', ['role', 'file'])
def test_without_a_role_or_a_token_file_the_users_login_reads_as_before(pod, tmp_path, monkeypatch, missing):
    fake, _ = pod
    log_user_in(tmp_path)
    if missing == 'role':
        monkeypatch.delenv('DEVBOX_BAO_K8S_ROLE')
    else:
        (tmp_path / 'jwt').unlink()
    bao = key_ref.Bao(fake.url)
    assert key_ref.resolve(SHARED, bao) == KEY
    assert key_ref.check([SHARED], bao)[SHARED]['login'] == 'user'
    assert fake.logins == 0 and set(fake.sent_tokens) == {TOKEN}


def test_an_expired_user_login_says_so_on_a_shared_path(pod, tmp_path, monkeypatch):
    fake, _ = pod
    monkeypatch.delenv('DEVBOX_BAO_K8S_ROLE')
    (tmp_path / '.vault-token').write_text('hvs.stale')
    assert 'login has expired' in key_ref.check([SHARED], key_ref.Bao(fake.url))[SHARED]['detail']


def test_the_operation_uses_the_role_sent_else_its_own(pod, monkeypatch):
    fake, _ = pod
    request = {'action': 'check', 'refs': [SHARED], 'addr': fake.url}
    assert key_ref.operation({**request, 'role': ''})['keys'][SHARED]['state'] == 'found'
    answer = key_ref.operation({**request, 'role': 'other'})
    assert 'role other' in answer['keys'][SHARED]['detail']
    monkeypatch.setenv('DEVBOX_BAO_K8S_ROLE', 'other')
    service_login._tokens.clear()
    assert key_ref.operation({**request, 'role': 'devbox'})['keys'][SHARED]['state'] == 'found'
    assert not any(token in json.dumps(answer) for token in (KEY, *fake.service_tokens))


# devbox's own path, and moving a key to it

OWN, OWN_REF = 'devbox/providers/openrouter', 'bao:secret/devbox/providers/openrouter#api_key'
MINE = f'users/{ENTITY}/devbox/providers/openrouter'


@pytest.fixture
def own(pod, tmp_path):
    """A pod with devbox's own path, and the user logged in with a key at theirs."""
    fake, _ = pod
    log_user_in(tmp_path)
    fake.kv[MINE] = {'api_key': KEY}
    return fake, key_ref.Bao(fake.url, provider_path='secret/devbox/providers')


def test_a_pasted_key_goes_to_devboxs_own_path_without_a_user_login(own, tmp_path):
    fake, bao = own
    (tmp_path / '.vault-token').unlink()
    assert key_ref.write_pasted('openrouter', KEY, bao) == OWN_REF
    assert fake.kv[OWN] == {'api_key': KEY} and key_ref.resolve(OWN_REF, bao) == KEY


def test_the_own_path_is_never_read_with_the_users_login(own, monkeypatch):
    fake, _ = own
    monkeypatch.delenv('DEVBOX_BAO_K8S_ROLE')
    state = key_ref.check([OWN_REF], key_ref.Bao(fake.url, provider_path='secret/devbox/providers'))[OWN_REF]
    assert state['login'] == 'service' and 'no Kubernetes role is set' in state['detail'] and fake.sent_tokens == []


def test_a_move_copies_the_key_and_leaves_the_old_copy(own):
    fake, bao = own
    assert key_ref.move_to_own('openrouter', bao) == OWN_REF
    assert fake.kv[OWN] == fake.kv[MINE] == {'api_key': KEY}
    writes = len(fake.versions)
    assert key_ref.move_to_own('openrouter', bao) == OWN_REF  # a retry after a cut-off move
    assert len(fake.versions) == writes and fake.versions[OWN] == 1


def test_a_move_never_replaces_another_key(own):
    fake, bao = own
    fake.kv[OWN] = {'api_key': 'sk-other'}
    with pytest.raises(key_ref.KeyRefError, match='already holds a different key') as error:
        key_ref.move_to_own('openrouter', bao)
    assert fake.kv[OWN] == {'api_key': 'sk-other'} and 'sk-other' not in str(error.value)


def test_a_move_keeps_other_fields_and_writes_over_a_deleted_secret(own):
    fake, bao = own
    fake.kv[OWN], fake.versions[OWN] = {'note': 'x'}, 4
    key_ref.move_to_own('openrouter', bao)
    assert fake.kv[OWN] == {'note': 'x', 'api_key': KEY}
    del fake.kv[OWN]  # soft-deleted: gone, but the next write must name its version
    key_ref.move_to_own('openrouter', bao)
    assert fake.kv[OWN] == {'api_key': KEY} and fake.versions[OWN] == 6


def test_a_move_without_a_key_or_a_path_says_so(own):
    fake, bao = own
    with pytest.raises(key_ref.KeyRefError, match='secrets.provider_path'):
        key_ref.move_to_own('openrouter', key_ref.Bao(fake.url))
    del fake.kv[MINE]
    with pytest.raises(key_ref.KeyMissing, match='nothing is stored'):
        key_ref.move_to_own('openrouter', bao)
    assert OWN not in fake.kv


def test_the_old_copy_is_removed_only_when_it_is_the_moved_key(own):
    fake, bao = own
    key_ref.move_to_own('openrouter', bao)
    fake.kv[MINE] = {'api_key': KEY, 'note': 'mine'}
    with pytest.raises(key_ref.KeyRefError, match='something other'):
        key_ref.remove_personal('openrouter', bao)
    fake.kv[MINE] = {'api_key': KEY}
    key_ref.remove_personal('openrouter', bao)
    assert MINE not in fake.kv and fake.kv[OWN] == {'api_key': KEY}
