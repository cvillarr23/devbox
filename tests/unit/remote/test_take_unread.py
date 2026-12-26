"""A hand-over forwards the unread messages a remote old session left in its helper's inbox.

The fake target and gateway are those of test_target_archive: the real helper behind a state directory of its own."""
import asyncio

import pytest

from test_target_archive import mail, pending, rt, settle, target  # noqa: F401 (rt and target are fixtures)

from devbox.messaging import message_router, messages
from devbox.remote import remote
from devbox.store import devbox_store as store


async def hand_over(rt, old='kid', heir='heir'):
    await rt.kill(old, heir=heir)
    await settle(rt)


async def start(rt, *names):
    for name in names:
        await rt.ensure(name, 'far', '/')


def bodies(target, name='heir'):
    return [m['body'] for m in target.on(messages.inbox, name)]


@pytest.mark.asyncio
async def test_an_unread_message_on_the_helper_reaches_the_successor(rt, target):
    await start(rt, 'kid', 'heir')
    mail(target)
    await hand_over(rt)
    [message] = target.on(messages.inbox, 'heir')
    assert message['body'] == '(forwarded from kid) old news'
    assert message['from']['session'] == 'pm' and message['kind'] == 'question' and message['read_at'] is None
    operations = target.operations()
    assert operations.index('take-unread') < operations.index('archive')
    [folder] = target.archived()
    assert list((folder / 'inbox').glob('*.json'))  # kept with the archive, marked read
    assert target.opened == target.closed + 1  # the successor's connection stays open


@pytest.mark.asyncio
async def test_a_read_message_is_not_forwarded(rt, target):
    await start(rt, 'kid', 'heir')
    mail(target)
    target.on(messages.ack, 'kid')
    await hand_over(rt)
    assert bodies(target) == []


@pytest.mark.asyncio
async def test_a_disconnected_old_session_is_read_over_the_kills_connection(rt, target):
    await start(rt, 'kid', 'heir')
    mail(target)
    await rt.disconnect('kid')
    await hand_over(rt)
    assert bodies(target) == ['(forwarded from kid) old news']


@pytest.mark.asyncio
async def test_a_kill_with_no_successor_reads_nothing(rt, target):
    await start(rt, 'kid')
    mail(target)
    await rt.kill('kid')
    await settle(rt)
    assert 'take-unread' not in target.operations()


@pytest.mark.asyncio
@pytest.mark.parametrize('broken', ['old helper', 'failing'])
async def test_a_read_that_cannot_happen_leaves_the_kill_and_archive_as_before(rt, target, broken):
    await start(rt, 'kid', 'heir')
    mail(target)
    if broken == 'old helper':
        target.features -= {'take-unread'}
        await rt.disconnect('kid')  # so the kill's connection learns the features
    else:
        target.failing = {'take-unread'}
    await hand_over(rt)
    assert 'kid' not in rt.sessions and bodies(target) == []
    assert not target.folder().exists() and pending() == []
    assert ('take-unread' in target.operations()) == (broken == 'failing')


@pytest.mark.asyncio
async def test_a_kill_does_not_wait_for_a_hanging_read(rt, target):
    await start(rt, 'kid', 'heir')
    target.hanging = {'take-unread'}
    await asyncio.wait_for(rt.kill('kid', heir='heir'), 5)
    assert 'kid' not in rt.sessions and not rt.killing
    await asyncio.sleep(0)
    for task in list(rt._deferred):
        task.cancel()
    await settle(rt)
    assert pending() == ['kid']


@pytest.mark.asyncio
async def test_a_large_inbox_arrives_in_pages(rt, target, monkeypatch):
    monkeypatch.setattr(messages, 'TAKE_LIMIT', 1)  # one message a page
    await start(rt, 'kid', 'heir')
    for _ in range(3):
        mail(target)
    await hand_over(rt)
    assert bodies(target) == ['(forwarded from kid) old news'] * 3
    assert target.operations().count('take-unread') == 3


@pytest.mark.asyncio
async def test_a_page_already_read_is_forwarded_when_the_next_one_fails(rt, target, monkeypatch, capsys):
    monkeypatch.setattr(messages, 'TAKE_LIMIT', 1)
    await start(rt, 'kid', 'heir')
    mail(target)
    mail(target)
    answer = remote.rpc
    asked = []

    def once(request):
        if request['operation'] == 'take-unread':
            asked.append(request)
            if len(asked) > 1:
                raise RuntimeError('Target control connection closed')
        return answer(request)
    monkeypatch.setattr(remote, 'rpc', once)
    await hand_over(rt)
    assert bodies(target) == ['(forwarded from kid) old news']
    assert 'of kid on its target (1 unread there before this try)' in capsys.readouterr().out


@pytest.mark.asyncio
async def test_a_message_read_but_not_delivered_is_counted_in_the_log(rt, target, capsys):
    await start(rt, 'kid', 'heir')
    mail(target)
    mail(target)

    async def deliver(*args):
        raise ValueError('refused')
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(message_router, '_deliver', deliver)
        await hand_over(rt)
    assert '2 unread messages of kid were marked read on its target but not forwarded to heir' in capsys.readouterr().out


@pytest.mark.asyncio
@pytest.mark.parametrize('bound, value, asked', [('TAKE_PAGES', 2, 2), ('TAKE_SECONDS', 0, 0)])
async def test_the_read_is_bounded_in_pages_and_time(rt, target, monkeypatch, capsys, bound, value, asked):
    monkeypatch.setattr(messages, 'TAKE_LIMIT', 1)
    monkeypatch.setattr(message_router, bound, value)
    await start(rt, 'kid', 'heir')
    for _ in range(3):
        mail(target)
    await hand_over(rt)
    assert target.operations().count('take-unread') == asked and len(bodies(target)) == asked
    assert ('with 1 still unread' in capsys.readouterr().out) == bool(asked)
    assert not target.folder().exists()  # the archive goes on


@pytest.mark.parametrize('uid', ['someone-else', ''])
def test_the_helper_reads_only_the_inbox_of_the_sessions_uid(rt, target, uid):
    target.on(store.replace_meta, 'kid', {'uid': 'mine'})
    mail(target)
    answer = target.on(remote.rpc, {'operation': 'take-unread', 'session': 'kid', 'uid': uid})
    assert answer == {'messages': [], 'left': 0}
    assert target.on(messages.unread_count, 'kid') == 1


def test_the_helper_answers_for_a_folder_that_is_gone_without_making_it(rt, target):
    answer = target.on(remote.rpc, {'operation': 'take-unread', 'session': 'kid', 'uid': 'mine'})
    assert answer == {'messages': [], 'left': 0} and not target.folder().exists()
