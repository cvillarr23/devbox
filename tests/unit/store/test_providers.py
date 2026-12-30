"""The provider registry: [providers.<id>] in config.toml and local.toml, holding key references only."""
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / 'app'))
from devbox.store import providers, user_config


@pytest.fixture(autouse=True)
def home(tmp_path, monkeypatch):
    monkeypatch.delenv("DEVBOX_CONFIG", raising=False)
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setattr(Path, "home", lambda: tmp_path)
    (tmp_path / ".config/devbox").mkdir(parents=True)
    return tmp_path / ".config/devbox"


def preset(name, **fields):
    config = {k: v for k, v in providers.PRESETS[name].items() if k != 'env'}
    return {**config, **fields}


@pytest.mark.parametrize("name", list(providers.PRESETS))
def test_every_preset_saves_and_reads_back(name):
    config = preset(name, anthropic_url=providers.PRESETS[name].get('anthropic_url') or 'https://llm.example.com')
    providers.save(name, config)
    assert providers.load()[name] == providers.validate(name, config)
    row, = providers.describe()['providers']
    assert row['id'] == name and row['source'] == 'dashboard' and 'error' not in row


def test_local_toml_holds_only_the_reference(home):
    providers.save('opencode-go', preset('opencode-go', key='env:OPENCODE_API_KEY', model='glm-5.3', context=1000000))
    providers.save('mine', {'anthropic_url': 'https://llm.example.com/', 'key': providers.personal_ref('mine')})
    text = (home / "local.toml").read_text()
    assert '[providers.opencode-go]' in text and '[providers.mine]' in text
    assert 'key = "env:OPENCODE_API_KEY"' in text
    assert 'key = "bao:secret/users/{entity}/devbox/providers/mine#api_key"' in text
    assert (home / "local.toml").stat().st_mode & 0o777 == 0o600
    assert providers.get('mine') == {'anthropic_url': 'https://llm.example.com', 'label': 'mine', 'small_model': None,
                                     'key': providers.personal_ref('mine')}
    assert providers.get('opencode-go')['small_model'] == 'glm-5.3'


def test_settings_and_providers_share_local_toml(home):
    from devbox.store import settings_registry
    settings_registry.update({"messages.batch_window": 3})
    providers.save('ollama', preset('ollama'))
    settings_registry.update({"messages.batch_window": 4})
    assert user_config.section("messages") == {"batch_window": 4}
    assert providers.load()['ollama']['key'] == 'none'


def test_local_toml_replaces_a_config_toml_provider_whole_and_remove_shows_it_again(home):
    (home / "config.toml").write_text('[providers.team]\nlabel = "Team"\nanthropic_url = "https://a.example.com"\n'
                                      'key = "env:TEAM_KEY"\n')
    assert providers.describe()['providers'][0]['source'] == 'config file'
    with pytest.raises(ValueError, match='config.toml'):
        providers.remove('team')
    providers.save('team', {'responses_url': 'https://b.example.com'})
    assert providers.load()['team'] == {'responses_url': 'https://b.example.com'}
    row, = providers.describe()['providers']
    assert row['source'] == 'dashboard' and row['shadows']
    providers.remove('team')
    assert providers.load()['team']['label'] == 'Team'
    with pytest.raises(ValueError, match='not a provider added'):
        providers.remove('nope')


def test_a_stale_base_version_is_refused():
    providers.save('a', preset('ollama'))
    version = providers.describe()['version']
    providers.save('b', preset('ollama'), base_version=version)
    with pytest.raises(providers.Conflict):
        providers.save('a', preset('ollama', label='x'), base_version=version)
    with pytest.raises(providers.Conflict):
        providers.remove('a', base_version=version)
    providers.remove('a', base_version=providers.describe()['version'])
    assert list(providers.load()) == ['b']


def test_an_invalid_entry_is_listed_with_its_error_but_never_loaded(home):
    (home / "config.toml").write_text('[providers.bad]\nanthropic_url = "ftp://x"\n')
    assert providers.load() == {} and providers.get('bad') is None
    row, = providers.describe()['providers']
    assert 'anthropic_url' in row['error']


@pytest.mark.parametrize("ref,parsed", [
    ('', None), (None, None), ('none', ('none',)), ('env:OPENROUTER_API_KEY', ('env', 'OPENROUTER_API_KEY')),
    ('bao:secret/team/llm#api_key', ('bao', 'secret/team/llm', 'api_key')),
    ('bao:secret/users/{entity}/devbox/providers/x#api_key', ('bao', 'secret/users/{entity}/devbox/providers/x', 'api_key')),
])
def test_parse_ref(ref, parsed):
    assert providers.parse_ref(ref) == parsed


def test_parse_a_keychain_ref():
    assert providers.parse_ref('keychain:devbox-glm') == ('keychain', 'devbox-glm')
    assert providers.keychain_service('glm') == 'devbox-glm'


@pytest.mark.parametrize("ref", [
    'sk-or-v1-0123456789abcdef', 'env:', 'env:1BAD', 'env:A B', 'bao:secret#f', 'bao:secret/x', 'bao:secret/x#',
    'bao:/secret/x#f', 'bao:secret/../x#f', 'bao:secret//x#f', 'bao:secret/x y#f', 'keychain:', 'keychain:a b', 'keychain:a/b', 42,
])
def test_a_bad_reference_never_echoes_its_text(ref):
    with pytest.raises(ValueError) as exc:
        providers.parse_ref(ref)
    assert str(ref) not in str(exc.value) or ref in ('env:', 'keychain:')  # a bare prefix is in the help text itself
    assert 'bao:<path>#<field>' in str(exc.value)


def test_a_key_pasted_into_the_reference_field_is_refused_without_showing_it():
    with pytest.raises(ValueError) as exc:
        providers.save('x', {'anthropic_url': 'https://a.example.com', 'key': 'sk-or-v1-secretsecret'})
    assert 'secretsecret' not in str(exc.value)
    assert providers.load() == {}


@pytest.mark.parametrize("ident,config,match", [
    ('Bad', {'anthropic_url': 'https://a.example.com'}, 'lowercase'),
    ('x', {}, 'anthropic_url'),
    ('x', {'anthropic_url': 'localhost:11434'}, 'http'),
    ('x', {'anthropic_url': 'https://a.example.com', 'models': 'mystery'}, 'models'),
    ('x', {'anthropic_url': 'https://a.example.com', 'context': 0}, 'context'),
    ('x', {'anthropic_url': 'https://a.example.com', 'context': True}, 'context'),
    ('x', {'anthropic_url': 'https://a.example.com', 'label': 'a\nb'}, 'label'),
])
def test_validate_refuses(ident, config, match):
    with pytest.raises(ValueError, match=match):
        providers.validate(ident, config)


def test_validate_drops_blanks_and_unknown_fields():
    assert providers.validate('x', {'anthropic_url': 'https://a.example.com/', 'responses_url': '', 'key': '',
                                    'api_key': 'sk-pasted', 'extra': 1, 'context': 128000, 'autocompact': ''}) == {
        'anthropic_url': 'https://a.example.com', 'context': 128000}


def test_a_provider_autocompact_uses_the_session_setting_format():
    for value in ('500k', '500000', '1m', 'off', 'auto'):
        config = providers.validate('x', {'anthropic_url': 'https://a.example.com', 'autocompact': value})
        assert config['autocompact'] == value
    with pytest.raises(ValueError, match=r'x: autocompact is off, or a number of tokens from 100000 to 1000000'):
        providers.validate('x', {'anthropic_url': 'https://a.example.com', 'autocompact': '5k'})


def test_the_openrouter_preset_suggests_autocompact_without_changing_an_existing_provider():
    assert providers.PRESETS['openrouter']['autocompact'] == '500k'
    providers.save('old', {'anthropic_url': 'https://a.example.com', 'key': 'none'})
    assert 'autocompact' not in providers.load()['old']


def openrouter(**fields):
    return providers.validate('or', preset('openrouter', **fields))


def test_the_automatic_choice_keeps_what_was_set_and_drops_the_defaults():
    limits = {'auto_max_cost': 0.3, 'auto_min_score': 0, 'auto_min_gain': 0, 'auto_never': ['acme/x'], 'auto_claude': True}
    kept = openrouter(model='auto', **limits)
    assert {k: kept[k] for k in limits} == limits and kept['model'] == 'auto'
    assert not set(openrouter(auto_never=[], auto_claude=False, auto_max_cost=None)) & set(providers.AUTO_FIELDS)
    providers.save('or', preset('openrouter', model='auto', **limits))
    assert providers.load()['or'] == kept


@pytest.mark.parametrize('fields,error', [
    ({'auto_max_cost': 0}, 'auto_max_cost'), ({'auto_max_cost': '1'}, 'auto_max_cost'), ({'auto_min_score': -1}, 'auto_min_score'),
    ({'auto_min_gain': True}, 'auto_min_gain'), ({'auto_never': 'acme/x'}, 'auto_never'), ({'auto_never': ['a b']}, 'auto_never'),
    ({'auto_claude': 1}, 'auto_claude'), ({'small_model': 'auto'}, 'small_model'),
    ({'models': 'generic', 'model': 'auto'}, 'needs models = "openrouter"'),
    ({'models': 'generic', 'auto_min_score': 50}, 'needs models = "openrouter"')])
def test_a_wrong_automatic_choice_is_refused(fields, error):
    with pytest.raises(ValueError, match=error):
        openrouter(**fields)


def test_only_a_key_moved_to_devboxs_own_path_is_the_same_key(monkeypatch):
    mine = providers.personal_ref('p')
    monkeypatch.setenv('DEVBOX_SECRETS_PROVIDER_PATH', '')
    assert providers.same_key('p', mine, mine) and providers.same_key('p', None, '')
    assert not providers.same_key('p', '', mine) and not providers.same_key('p', mine, None)
    monkeypatch.setenv('DEVBOX_SECRETS_PROVIDER_PATH', 'secret/devbox/keys')
    own = providers.own_ref('p')
    assert providers.same_key('p', mine, own) and providers.same_key('p', own, mine)
    assert not providers.same_key('p', '', mine) and not providers.same_key('p', '', own)
