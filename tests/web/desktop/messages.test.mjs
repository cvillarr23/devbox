// The desktop app's messages: the threads of a session, reads that overlap, and text that a failed send keeps.
import assert from 'node:assert/strict';
import test from 'node:test';
import {vendor} from '../ui/_load.mjs';

const load = (name) => import(new URL(`../../../desktop/app/ui/${name}`, import.meta.url).href);
const {html} = await import('devbox/ui');
const {render} = await vendor('preact/render-to-string.module.js');
const {findSession} = await load('sidebar/sidebar-model.js');
const Model = await load('messages/messages-model.js');
const {MessagesView} = await load('messages/messages-view.js');

const NODES = [
  {uid: 'u1', name: 'lead', state: 'idle', unread: 2, children: ['api', 'old', 'sh']},
  {uid: 'u2', name: 'api', title: 'Fix the login page', unread: 1},
  {uid: 'u3', name: 'old', parent_gone: true},
  {uid: 'u4', name: 'sh', kind: 'shell'},
];
const sessionOf = (uid, gateway = {}) =>
  findSession([{gateway: 'g1', label: 'Work', stale: false, canAct: true, nodes: NODES, ...gateway}], {
    gateway: 'g1',
    uid,
  });

/** A promise with its resolve and reject. */
function later() {
  const call = {};
  call.promise = new Promise((resolve, reject) => Object.assign(call, {resolve, reject}));
  return call;
}
const nothing = () => {};

test('a session has its own thread and one for each child with an agent', () => {
  assert.deepEqual(Model.threadsOf(sessionOf('u1')), [
    {value: '', label: 'This session', count: 2},
    {value: 'u2', label: 'Fix the login page', count: 1},
  ]);
  assert.deepEqual(Model.threadsOf(sessionOf('u2')), [{value: '', label: 'This session', count: 1}]);
});

test('a message to a child names it by uid, and one to all children names none', () => {
  const draft = {...Model.blankDraft('u2'), text: 'hi'};
  assert.deepEqual(Model.sendArgs(draft, 'u2'), [{to: 'pm', kind: 'update', body: 'hi'}, 'u2']);
  assert.deepEqual(Model.sendArgs({...draft, to: 'children', urgency: 'quiet'}, 'u2'), [
    {to: 'children', kind: 'update', body: 'hi', urgency: 'quiet'},
    undefined,
  ]);
  const own = {...Model.blankDraft(Model.OWN), text: 'hi'};
  assert.deepEqual(Model.sendArgs(own, Model.OWN), [{to: 'pm', kind: 'update', body: 'hi'}, undefined]);
});

test('only a session with children is called PM', () => {
  const message = (session, id) => ({id, at: 5, kind: 'done', body: 'x', from: {session}});
  const labels = (uid, messages) => Model.rowsOf(messages, sessionOf(uid)).map((row) => row.label);
  assert.deepEqual(labels('u1', [message('user', 1), message('lead', 1)]), ['You', 'PM']);
  assert.deepEqual(labels('u2', [message('api', 1)]), ['api']);
});

test('a read that a later one overtook is dropped', async () => {
  const calls = [];
  const read = () => {
    calls.push(later());
    return calls.at(-1).promise;
  };
  const reader = Model.createReader({read, redraw: nothing});
  const first = reader.load();
  const second = reader.load();
  calls[1].resolve(['new']);
  await second;
  calls[0].resolve(['old']);
  await first;
  assert.deepEqual(reader.messages, ['new']);
});

test('a failed read keeps the messages, and the next good one takes the error away', async () => {
  const outcomes = [
    async () => ['one'],
    () => Promise.reject({kind: 'network', reason: 'no route'}),
    async () => ['two'],
  ];
  const reader = Model.createReader({read: () => outcomes.shift()(), redraw: nothing});
  await reader.load();
  await reader.load();
  assert.deepEqual(reader.messages, ['one']);
  assert.match(reader.error, /no route/);
  await reader.load();
  assert.deepEqual([reader.messages, reader.error], [['two'], '']);
});

test('a read that ends after the view closed draws nothing, and no new one starts', async () => {
  const call = later();
  let reads = 0;
  let draws = 0;
  const read = () => {
    reads++;
    return call.promise;
  };
  const reader = Model.createReader({read, redraw: () => draws++});
  const loading = reader.load();
  reader.close();
  call.resolve([]);
  await loading;
  await reader.load();
  assert.deepEqual([reads, draws], [1, 0]);
});

test('a failed send keeps the text and can be sent again', async () => {
  const outcomes = [() => Promise.reject(new Error('Offline.')), async () => {}];
  const draft = {text: 'hi'};
  const sender = Model.createSender({draft, send: () => outcomes.shift()(), redraw: nothing});
  assert.equal(await sender.submit(), false);
  assert.deepEqual([draft.text, sender.error, sender.busy], ['hi', 'Offline.', false]);
  assert.equal(await sender.submit(), true);
  assert.deepEqual([draft.text, sender.error, sender.note], ['', '', 'Sent']);
});

test('text changed while it sends stays, and a second click sends nothing', async () => {
  const call = later();
  let sends = 0;
  const send = () => {
    sends++;
    return call.promise;
  };
  const sender = Model.createSender({draft: {text: 'hi'}, send, redraw: nothing});
  const sending = sender.submit();
  sender.change({text: 'hi there'});
  await sender.submit();
  call.resolve();
  await sending;
  assert.deepEqual([sends, sender.draft.text], [1, 'hi there']);
});

test('blank text is not sent', async () => {
  const sender = Model.createSender({draft: {text: ' \n'}, send: assert.fail, redraw: nothing});
  assert.equal(await sender.submit(), false);
});

test('a line can be typed only while the agent is idle or done and nobody else types', () => {
  const wait = (session, elsewhere = false) => Model.inputWait({state: 'idle', prompts: [], ...session}, elsewhere);
  assert.equal(wait({}), '');
  assert.equal(wait({state: 'done'}), '');
  assert.match(wait({state: 'working'}), /busy/);
  assert.match(wait({prompts: [{}]}), /prompt/);
  assert.match(wait({}, true), /elsewhere/);
});

test('a line that was refused says that nothing was typed', () => {
  assert.equal(Model.inputFailure({status: 200, data: {}}), '');
  const stale = {status: 409, data: {reason: 'agent is not idle'}};
  assert.match(Model.inputFailure(stale), /nothing was typed/);
  assert.match(Model.inputFailure({status: 423, data: {reason: 'user typing'}}), /typing/);
});

const draw = (session) =>
  render(html`
    <${MessagesView} session=${session} polls=${true} focused=${false} />
  `);

test('without the right to act the view says why and takes no input', () => {
  assert.match(draw(sessionOf('u1')), /<fieldset class="messages-write">/);
  const refused = draw(sessionOf('u1', {canAct: false}));
  assert.match(refused, /<fieldset class="messages-write" disabled>/);
  assert.match(refused, /Cloudflare Access/);
  assert.match(draw(sessionOf('u1', {stale: true})), /out of reach/);
});

test('the header button says what it opens and what the agent has not read', () => {
  assert.equal(Model.messagesLabel(false, 2), 'Messages, 2 not read by the agent yet');
  assert.equal(Model.messagesLabel(false, 0), 'Messages');
  assert.equal(Model.messagesLabel(true, 2), 'Back to the terminal');
});
