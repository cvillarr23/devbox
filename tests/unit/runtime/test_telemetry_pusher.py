"""The telemetry pusher, against a local aiohttp fake collector: what it sends, where, and what each answer does."""
import asyncio
import datetime
import gzip
import json
import os
import shutil
import ssl
import subprocess
import sys
import time
from pathlib import Path

import pytest
import pytest_asyncio
from aiohttp import web
from aiohttp.test_utils import TestServer

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / 'app'))
from devbox.runtime import spawn  # noqa: E402
from devbox.runtime import stats_push  # noqa: E402
from devbox.store import devbox_store as store  # noqa: E402
from devbox.store import push_body, stats, stats_pairing, telemetry_catalog  # noqa: E402

TOKEN = 'dbxp_' + 'S3cr3tPushTokenValue' * 2
NOW = time.time()
PROXY_VARS = ('HTTP_PROXY', 'HTTPS_PROXY', 'NO_PROXY', 'http_proxy', 'https_proxy', 'no_proxy', 'ALL_PROXY', 'all_proxy')


@pytest.fixture(autouse=True)
def home(tmp_path, monkeypatch):
    monkeypatch.setenv('DEVBOX_STATE_DIR', str(tmp_path / 'state'))
    monkeypatch.setenv('DEVBOX_ENVIRONMENTS', str(tmp_path / 'environments.yaml'))
    monkeypatch.setenv('DEVBOX_CONFIG', str(tmp_path / 'config.toml'))
    monkeypatch.setenv('HOME', str(tmp_path / 'home'))
    monkeypatch.setenv('DEVBOX_TELEMETRY_DEV', '1')
    for key in ('DO_NOT_TRACK', 'DEVBOX_TELEMETRY', 'SSL_CERT_FILE') + PROXY_VARS:
        monkeypatch.delenv(key, raising=False)
    (tmp_path / 'state' / 'sessions').mkdir(parents=True)
    stats.reset_live()
    return tmp_path


def day_ago(n, now=NOW):
    return datetime.datetime.fromtimestamp(now - n * 86400, datetime.timezone.utc).strftime('%Y-%m-%d')


def row(day, reason='cap'):
    return {'day': day, 'v': stats.V, 'closed': True, 'histograms': [],
            'counters': [{'name': 'telemetry.dropped', 'fields': {'reason': reason}, 'value': 1}]}


def seed(*rows):
    path = Path(store.state_dir()) / stats.DIR
    path.mkdir(parents=True, exist_ok=True)
    (path / 'daily.jsonl').write_text(''.join(json.dumps(r) + '\n' for r in rows))


def dropped(reason):
    today = stats.report(since=1)['days'][-1]
    return sum(c['value'] for c in today['counters'] if c['name'] == 'telemetry.dropped' and c['fields']['reason'] == reason)


class Collector:
    """A fake collector: it records each push and answers with what the test queued, else 200."""

    def __init__(self):
        self.pushes, self.answers = [], []
        self.arrived, self.release = asyncio.Event(), None

    async def handle(self, request):
        raw = await request.read()  # aiohttp undoes the gzip
        self.pushes.append({'headers': dict(request.headers), 'body': json.loads(raw), 'raw': raw})
        self.arrived.set()
        if self.release:
            await self.release.wait()
        status, headers, reply = self.answers.pop(0) if self.answers else (200, {}, None)
        if reply is None and status == 200:
            reply = {'accepted': [r['day'] for r in self.pushes[-1]['body']['rows']], 'rejected': [], 'min_schema': 1}
        return web.json_response(reply or {}, status=status, headers=headers)


async def serve(handler, ssl_context=None):
    app = web.Application()
    app.router.add_route('*', '/{tail:.*}', handler)
    server = TestServer(app, host='127.0.0.1')
    await server.start_server(ssl=ssl_context)
    return server


@pytest_asyncio.fixture
async def collector():
    fake = Collector()
    server = await serve(fake.handle)
    fake.url = 'http://127.0.0.1:%d' % server.port
    yield fake
    await server.close()


def paired(url, **access):
    return stats_pairing.pair(url, TOKEN, **access)


# Pairing and the URL.

@pytest.mark.parametrize('url, dev, ok', [
    ('https://collector.example.com', '', True),
    ('https://collector.example.com/', '', True),
    ('http://127.0.0.1:9', '', False),          # plain http without the dev flag
    ('http://127.0.0.1:9', '1', True),
    ('http://collector.example.com', '1', False),  # plain http to a non-loopback host, even with it
    ('https://user:pw@collector.example.com', '', False),
    ('https://collector.example.com/api', '', False),
    ('ftp://collector.example.com', '', False),
])
def test_only_https_or_dev_loopback_http_is_accepted(url, dev, ok):
    env = {'DEVBOX_TELEMETRY_DEV': dev}
    if ok:
        assert stats_pairing.check_url(url, env).rstrip('/') == url.rstrip('/')
    else:
        with pytest.raises(ValueError):
            stats_pairing.check_url(url, env)


def test_pairing_turns_sending_on_and_keeps_the_tokens_private():
    view = paired('https://Collector.Example.com', access_id='id.access', access_secret='s3cret-access')
    assert view['paired'] and view['collector_host'] == 'collector.example.com' and view['access_set']
    assert stats.telemetry_consent()['enabled'] is True
    token_file = Path(stats._dir()) / 'push-token'
    assert oct(token_file.stat().st_mode & 0o777) == '0o600'
    assert TOKEN not in json.dumps(view) and 's3cret-access' not in json.dumps(view)
    stats_pairing.unpair()
    assert not token_file.exists() and stats.telemetry_consent()['source'] == 'unpaired'


@pytest.mark.parametrize('token, access', [('ghp_nope', {}), ('dbxp_has space', {}), (TOKEN, {'access_id': 'only-id'})])
def test_a_malformed_token_is_refused(token, access):
    with pytest.raises(ValueError):
        stats_pairing.pair('https://collector.example.com', token, **access)
    assert not stats_pairing.paired()


def test_pairing_is_refused_while_something_else_turned_telemetry_off(monkeypatch):
    monkeypatch.setenv('DO_NOT_TRACK', '1')
    with pytest.raises(ValueError, match='DO_NOT_TRACK'):
        paired('https://collector.example.com')


def test_sent_days_survive_unpairing_only_for_the_same_collector():
    paired('https://a.example.com')
    stats_pairing.update_state(lambda s: {'sent_days': [day_ago(1)]}, stats_pairing.pairing_of(stats_pairing.read_state()))
    stats_pairing.unpair()
    paired('https://a.example.com')
    assert stats_pairing.read_state()['sent_days'] == [day_ago(1)]
    paired('https://b.example.com')
    assert stats_pairing.read_state()['sent_days'] == []


# What is sent.

@pytest.mark.asyncio
async def test_a_push_is_the_show_body_gzipped_with_the_tokens(collector):
    seed(row(day_ago(2)), row(day_ago(1)))
    paired(collector.url, access_id='id.access', access_secret='s3cret-access')
    shown = push_body.encode(push_body.next_push(now=NOW))
    assert await stats_push.Pusher().run_once(NOW) == 'ok'
    [push] = collector.pushes
    assert push['raw'] == shown
    headers = push['headers']
    assert headers['Authorization'] == 'Bearer ' + TOKEN and headers['Content-Encoding'] == 'gzip'
    assert headers['CF-Access-Client-Id'] == 'id.access' and headers['CF-Access-Client-Secret'] == 's3cret-access'
    assert headers['Content-Type'] == 'application/json' and 'Origin' not in headers
    state = stats_pairing.read_state()
    assert {day_ago(2), day_ago(1)} <= set(state['sent_days']) and state['last_result'] == 'ok'
    assert await stats_push.Pusher().run_once(NOW + 1) == 'ok'
    assert [r['day'] for r in collector.pushes[1]['body']['rows']] == [day_ago(0)]  # only today's open row is left


@pytest.mark.asyncio
async def test_a_planted_token_or_path_is_withheld_and_the_other_days_still_go(collector):
    bad = row(day_ago(2), reason='/home/alice/' + TOKEN)
    seed(bad, row(day_ago(1)))
    paired(collector.url)
    assert await stats_push.Pusher().run_once(NOW) == 'ok'
    assert await stats_push.Pusher().run_once(NOW + 1) == 'ok'
    sent = b''.join(p['raw'] for p in collector.pushes)
    assert TOKEN.encode() not in sent and b'/home/alice' not in sent and b'withheld' not in sent
    assert day_ago(1) in stats_pairing.read_state()['sent_days']
    assert dropped('push_invalid') == 1  # counted once, however many pushes leave it out


@pytest.mark.parametrize('setup', ['off', 'dnt', 'env', 'unpaired'])
@pytest.mark.asyncio
async def test_nothing_is_sent_with_consent_off_or_unpaired(collector, monkeypatch, setup):
    seed(row(day_ago(1)))
    paired(collector.url)
    if setup == 'off':
        stats.set_consent(False)
    elif setup == 'dnt':
        monkeypatch.setenv('DO_NOT_TRACK', '1')
    elif setup == 'env':
        monkeypatch.setenv('DEVBOX_TELEMETRY', '0')
    else:
        stats_pairing.unpair()
    assert await stats_push.Pusher().run_once(NOW) in ('off', 'unpaired')
    assert collector.pushes == []


# Each answer.

@pytest.mark.asyncio
async def test_200_counts_rejected_days_and_keeps_the_collectors_controls(collector):
    seed(row(day_ago(1)))
    paired(collector.url)
    until = datetime.datetime.fromtimestamp(NOW + 3600, datetime.timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ')
    collector.answers.append((200, {}, {'accepted': [day_ago(0)], 'rejected': [{'day': day_ago(1), 'reason': 'x'}],
                                        'min_schema': 1, 'pause_until': until}))
    assert await stats_push.Pusher().run_once(NOW) == 'ok'
    assert dropped('push_rejected') == 1
    assert day_ago(1) not in stats_pairing.read_state()['sent_days']
    assert await stats_push.Pusher().run_once(NOW + 60) == 'paused'
    assert len(collector.pushes) == 1
    assert stats_pairing.view()['paused_until']


@pytest.mark.asyncio
async def test_a_newer_min_schema_stops_sending(collector):
    paired(collector.url)
    collector.answers.append((200, {}, {'accepted': [], 'rejected': [], 'min_schema': telemetry_catalog.SCHEMA + 1}))
    await stats_push.Pusher().run_once(NOW)
    assert await stats_push.Pusher().run_once(NOW + 1) == 'outdated' and len(collector.pushes) == 1
    assert stats_pairing.view()['outdated']


@pytest.mark.asyncio
async def test_400_drops_the_push_and_never_resends_the_same_bytes(collector):
    seed(row(day_ago(1)))
    paired(collector.url)
    collector.answers.append((400, {}, {'error': 'bad envelope'}))
    pusher = stats_push.Pusher()
    assert await pusher.run_once(NOW) == 'invalid'
    stats.reset_live()  # today's row would otherwise differ by the drop just counted
    assert await pusher.run_once(NOW) == 'same_as_invalid'
    assert len(collector.pushes) == 1


@pytest.mark.asyncio
async def test_401_stops_and_shows_unpaired_by_the_collector(collector, capsys):
    paired(collector.url)
    collector.answers.append((401, {}, {'error': 'Unknown or revoked push token'}))
    assert await stats_push.Pusher().run_once(NOW) == 'unpaired_by_collector'
    view = stats_pairing.view()
    assert view['unpaired_by_collector'] and not view['paired']
    assert await stats_push.Pusher().run_once(NOW + 1) == 'off'  # consent reads unpaired
    assert len(collector.pushes) == 1
    assert TOKEN not in ''.join(capsys.readouterr())


@pytest.mark.asyncio
async def test_413_halves_the_rows(collector):
    seed(*[row(day_ago(n)) for n in range(1, 11)])
    paired(collector.url)
    collector.answers.append((413, {}, {'error': 'too large'}))
    assert await stats_push.Pusher().run_once(NOW) == 'too_large'
    assert stats_pairing.read_state()['max_rows'] == 7
    assert await stats_push.Pusher().run_once(NOW + 1) == 'ok'
    assert len(collector.pushes[1]['body']['rows']) == 7


@pytest.mark.parametrize('status, retry_after, at_least', [(503, '7200', 7200), (429, '600', 3600 * 0.9), (500, None, 3600 * 0.9)])
@pytest.mark.asyncio
async def test_busy_or_off_backs_off(collector, status, retry_after, at_least):
    paired(collector.url)
    collector.answers.append((status, {'Retry-After': retry_after} if retry_after else {}, {'error': 'busy'}))
    assert await stats_push.Pusher().run_once(NOW) == 'http_%d' % status
    state = stats_pairing.read_state()
    assert state['failures'] == 1 and NOW + at_least - 1 <= state['retry_at'] <= NOW + max(at_least, 3600 * 1.1) + 1
    assert await stats_push.Pusher().run_once(NOW + 60) == 'backing_off' and len(collector.pushes) == 1


def test_backoff_doubles_up_to_a_day():
    waits = [stats_push._backed_off({'failures': n}, 0, 500, None)['retry_at'] for n in range(8)]
    assert 3600 * 0.9 <= waits[0] <= 3600 * 1.1 and 7200 * 0.9 <= waits[1] <= 7200 * 1.1
    assert all(w <= 86400 for w in waits) and waits[-1] >= 86400 * 0.9


@pytest.mark.asyncio
async def test_a_network_error_backs_off():
    paired('http://127.0.0.1:9')  # discard port: nothing listens
    assert await stats_push.Pusher().run_once(NOW) == 'network'
    assert stats_pairing.read_state()['failures'] == 1


@pytest.mark.asyncio
async def test_a_redirect_to_another_host_is_not_followed(collector):
    other = Collector()
    elsewhere = await serve(other.handle)
    try:
        paired(collector.url)
        collector.answers.append((302, {'Location': 'http://127.0.0.1:%d/api/stats/push' % elsewhere.port}, {}))
        assert await stats_push.Pusher().run_once(NOW) == 'http_302'
        assert other.pushes == [] and stats_pairing.read_state()['retry_at'] > NOW
    finally:
        await elsewhere.close()


@pytest.mark.asyncio
async def test_a_dev_url_is_refused_once_the_dev_flag_is_gone(collector, monkeypatch):
    paired(collector.url)
    monkeypatch.delenv('DEVBOX_TELEMETRY_DEV')
    assert await stats_push.Pusher().run_once(NOW) == 'bad_url' and collector.pushes == []


@pytest.mark.asyncio
async def test_the_proxy_in_the_environment_is_used(collector, monkeypatch):
    proxied = []

    async def proxy(request):
        proxied.append(str(request.url))
        return web.json_response({'accepted': [], 'rejected': [], 'min_schema': 1})

    fake_proxy = await serve(proxy)
    try:
        monkeypatch.setenv('HTTP_PROXY', 'http://127.0.0.1:%d' % fake_proxy.port)
        paired(collector.url)
        assert await stats_push.Pusher().run_once(NOW) == 'ok'
        assert proxied and collector.pushes == []  # it went through the proxy, never around it
    finally:
        await fake_proxy.close()


@pytest.mark.asyncio
async def test_unpairing_during_a_push_leaves_the_install_unpaired(collector):
    paired(collector.url)
    collector.release = asyncio.Event()
    push = asyncio.create_task(stats_push.Pusher().run_once(NOW))
    await asyncio.wait_for(collector.arrived.wait(), 5)
    await asyncio.to_thread(stats_pairing.unpair)
    collector.release.set()
    await push
    state = stats_pairing.read_state()
    assert not stats_pairing.paired() and 'url' not in state and 'last_push' not in state


# The CA bundle.

def _certs(folder):
    """A throwaway CA and a 127.0.0.1 server certificate it signed, made with the openssl CLI."""
    run = lambda *a: subprocess.run(['openssl', *a], cwd=folder, check=True, capture_output=True)  # noqa: E731
    run('req', '-x509', '-newkey', 'rsa:2048', '-nodes', '-keyout', 'ca.key', '-out', 'ca.pem', '-days', '1', '-subj', '/CN=test-ca')
    run('req', '-newkey', 'rsa:2048', '-nodes', '-keyout', 'leaf.key', '-out', 'leaf.csr', '-subj', '/CN=127.0.0.1')
    (folder / 'san.ext').write_text('subjectAltName=IP:127.0.0.1\n')
    run('x509', '-req', '-in', 'leaf.csr', '-CA', 'ca.pem', '-CAkey', 'ca.key', '-CAcreateserial', '-out', 'leaf.pem',
        '-days', '1', '-extfile', 'san.ext')
    return folder / 'ca.pem', folder / 'leaf.pem', folder / 'leaf.key'


@pytest.mark.skipif(not shutil.which('openssl'), reason='needs the openssl CLI')
@pytest.mark.asyncio
async def test_the_collector_is_verified_against_ssl_cert_file(tmp_path, monkeypatch):
    ca, leaf, key = _certs(tmp_path)
    context = ssl.create_default_context(ssl.Purpose.CLIENT_AUTH)
    context.load_cert_chain(leaf, key)
    fake = Collector()
    server = await serve(fake.handle, context)
    try:
        paired('https://127.0.0.1:%d' % server.port)
        assert await stats_push.Pusher().run_once(NOW) == 'network'  # the system CAs don't know this one
        stats_pairing.update_state(lambda s: {'retry_at': None, 'failures': 0}, stats_pairing.pairing_of(stats_pairing.read_state()))
        monkeypatch.setenv('SSL_CERT_FILE', str(ca))  # as bin/devbox-net-env exports it
        assert await stats_push.Pusher().run_once(NOW) == 'ok' and len(fake.pushes) == 1
    finally:
        await server.close()


# The schedule and sessions.

def test_the_next_slot_is_the_random_minute_of_each_period():
    assert stats_push.next_slot(7200 + 10, 3600, 0.5) == 7200 + 1800
    assert stats_push.next_slot(7200 + 1900, 3600, 0.5) == 10800 + 1800


def test_a_session_gets_no_telemetry_env(monkeypatch):
    monkeypatch.setenv('DEVBOX_TELEMETRY', '1')
    monkeypatch.setenv('DEVBOX_TELEMETRY_DEV', '1')
    paired('https://collector.example.com')
    env = spawn.gateway_env()
    assert not [k for k in env if k.startswith('DEVBOX_TELEMETRY')]
    assert TOKEN not in json.dumps(env)


def test_the_telemetry_modules_stay_out_of_the_helper_bundle():
    from devbox.install import bootstrap
    for module in ('devbox/runtime/stats_push.py', 'devbox/store/stats_pairing.py', 'devbox/store/push_body.py'):
        assert module not in bootstrap.BUNDLE_APP_FILES



@pytest.mark.asyncio
async def test_a_late_401_does_not_mark_a_new_pairing_with_the_same_collector(collector):
    paired(collector.url)
    collector.release = asyncio.Event()
    collector.answers.append((401, {}, {'error': 'Unknown or revoked push token'}))
    push = asyncio.create_task(stats_push.Pusher().run_once(NOW))
    await asyncio.wait_for(collector.arrived.wait(), 5)
    await asyncio.to_thread(stats_pairing.unpair)
    time.sleep(1.01)  # paired_at is in seconds: the new pairing must differ from the old one
    await asyncio.to_thread(paired, collector.url)
    collector.release.set()
    await push
    assert stats_pairing.paired() and not stats_pairing.read_state().get('unpaired_by_collector')


def test_no_push_preview_or_download_holds_a_private_skill_name():
    stats.count_spooled([{'n': 'agent.skill', 'f': {'skill': n}, 'v': 1} for n in ('acme:secret-sauce', 'my-own')],
                        {'role': 'worker', 'family': 'opus'})
    assert 'acme.secret-sauce' in stats.report(since=1)['summary']['skills']
    for body in (push_body.next_push(), push_body.export_body()):
        assert 'withheld' not in body
        text = push_body.encode(body).decode()
        assert 'secret-sauce' not in text and 'my-own' not in text
        skills = [c for r in body['rows'] for c in r['counters'] if c['name'] == 'agent.skill']
        assert [(c['fields']['skill'], c['value']) for c in skills] == [('other', 2)]
