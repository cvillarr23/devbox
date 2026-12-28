"""A recorded Claude Code 2.1.358 turn on a provider (tests/fixtures/hooks/claude-2.1.358-provider), replayed
through the real `devbox-status hook`: the dashboard state, the prompt card and message delivery work as on the
plan, and the session asked only for the provider's models, with no API-key dialog."""
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / 'app'))
from devbox.messaging import messages  # noqa: E402
from devbox.agents import agent_state  # noqa: E402

ROOT = Path(__file__).resolve().parents[3]
RECORDED = ROOT / 'tests/fixtures/hooks/claude-2.1.358-provider'
HOOK = ROOT / 'app/devbox-status'
MODEL, SMALL = 'mock-org/large-1', 'mock-small:1b'


def lines(name):
    return [json.loads(line) for line in (RECORDED / name).read_text().splitlines() if line.strip()]


@pytest.fixture
def hook(tmp_path, monkeypatch):
    """Run one payload through `sh -c devbox-status hook`, as Claude Code runs it, for pane 0 of session s1."""
    monkeypatch.setenv('DEVBOX_STATE_DIR', str(tmp_path / 'state'))
    (tmp_path / 'state/sessions/s1').mkdir(parents=True)  # as the gateway does at session start; hooks never make it
    env = {'PATH': os.environ['PATH'], 'DEVBOX_STATE_DIR': str(tmp_path / 'state'), 'HOME': str(tmp_path),
           'DEVBOX_CONFIG': str(tmp_path / 'none.toml'), 'ZELLIJ_SESSION_NAME': 's1', 'ZELLIJ_PANE_ID': '0'}

    def run(payload):
        command = 'exec %s %s hook --agent claude' % (sys.executable, HOOK)
        done = subprocess.run(['sh', '-c', command], input=json.dumps(payload), env=env, capture_output=True, text=True)
        assert done.returncode == 0, done.stderr
        return json.loads(done.stdout) if done.stdout.strip() else None
    return run


def test_the_turn_goes_working_then_waiting_on_the_card_then_done_with_the_message_delivered(hook):
    states, outputs, card = [], {}, None
    for payload in lines('payloads.jsonl'):
        event = payload['hook_event_name']
        if event == 'PostToolUse':  # the message was queued while the dialog was open
            messages.deliver('s1', {'session': 'pm', 'pane': None}, None, 'update', 'MOCK_MESSAGE from the PM', urgent=True)
        outputs.setdefault(event, hook(payload))
        card = card or agent_state.read_prompt('s1', '0')
        states.append(agent_state.session_status('s1')['state'])
    assert states == ['idle', 'working', 'working', 'waiting', 'working', 'done', 'done']
    assert card['type'] == 'permission' and card['permission']['input']['command'] == 'touch mock-tool-ran'
    assert outputs['Stop']['decision'] == 'block' and 'MOCK_MESSAGE from the PM' in outputs['Stop']['reason']
    assert messages.pending('s1', '0') == []


def test_the_resume_record_names_the_provider_model(hook, tmp_path):
    for payload in lines('payloads.jsonl'):
        hook(payload)
    resume = agent_state.read_resume('s1')
    assert resume['model'] == MODEL and resume['session_id'] == lines('payloads.jsonl')[0]['session_id']


def test_every_request_named_a_provider_model_with_a_bearer_token():
    requests = lines('requests.jsonl')
    assert {r['model'] for r in requests} == {MODEL, SMALL}
    assert all(r['auth'] == ['bearer'] for r in requests)
    assert any('MOCK_MESSAGE' in r['mentions'] for r in requests)  # the delivered message reached the provider
    assert set(json.loads((RECORDED / 'transcript-models.json').read_text())) == {MODEL}


def test_no_api_key_answer_was_stored_in_the_user_config():
    config = json.loads((RECORDED / 'config.json').read_text())
    assert set(config['before']) <= set(config['after'])
    assert 'customApiKeyResponses' not in config['after'] and 'primaryApiKey' not in config['after']
    for screen in (RECORDED / 'screens').iterdir():
        assert 'API key' not in screen.read_text()


def test_the_mock_provider_asks_for_bash_then_answers_its_result():
    """The stand-in the recording was made against, so a change to it is caught before a re-recording."""
    import urllib.request
    sys.path.insert(0, str(ROOT / 'tests/fixtures/provider'))
    import mock_anthropic

    def post(mock, body, headers):
        request = urllib.request.Request(mock.url + '/v1/messages', json.dumps(body).encode(), headers)
        with urllib.request.urlopen(request) as response:
            return json.loads(response.read())
    bash = [{'name': 'Bash', 'input_schema': {}}]
    with mock_anthropic.MockProvider() as mock:
        first = post(mock, {'model': MODEL, 'tools': bash, 'messages': [{'role': 'user', 'content': 'MOCK_TOOL: go'}]},
                     {'Authorization': 'Bearer k'})
        use = first['content'][0]
        result = {'role': 'user', 'content': [{'type': 'tool_result', 'tool_use_id': use['id'], 'content': ''}]}
        second = post(mock, {'model': MODEL, 'tools': bash, 'messages': [result]}, {'x-api-key': 'k'})
    assert (use['type'], use['input']['command'], first['stop_reason']) == ('tool_use', mock_anthropic.TOOL_COMMAND, 'tool_use')
    assert second['content'][0]['text'] == mock_anthropic.FINAL_TEXT
    assert [(r['model'], r['auth'], r['mentions']) for r in mock.requests] == [
        (MODEL, ['bearer'], ['MOCK_TOOL']), (MODEL, ['x-api-key'], [])]
    assert 'k' not in json.dumps(mock.requests).replace('"', ' ').split()
