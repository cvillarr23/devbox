// The desktop app's prompt cards: which ones a pane shows, when they can be answered, and what goes to the Rust core.
import assert from 'node:assert/strict';
import test, {afterEach, beforeEach} from 'node:test';
import {vendor} from '../ui/_load.mjs';

const load = (name) => import(new URL(`../../../desktop/app/ui/${name}`, import.meta.url).href);
const {html} = await import('devbox/ui');
const {render} = await vendor('preact/render-to-string.module.js');
const {findSession} = await load('sidebar/sidebar-model.js');
const {cardsOf, readOnlyReason, lockedReason, onAnswers} = await load('prompts/answers.js');
const {PromptStack} = await load('prompts/prompt-stack.js');
const {promptSettings} = await load('prompts/settings.js');

const settle = () => new Promise((resolve) => setTimeout(resolve));
const ask = (id) => ({
  id,
  type: 'permission',
  permission: {tool: 'Bash', input: {command: `run ${id}`}},
  choices: [
    {id: 'yes', label: 'Yes'},
    {id: 'no', label: 'No'},
  ],
});

/** The session `api` of a gateway, as a pane gets it. */
function sessionWith(node, gateway = {}) {
  const nodes = [{uid: 'u1', name: 'api', ...node}];
  const own = {gateway: 'g1', label: 'Work', stale: false, canAct: true, nodes, ...gateway};
  return findSession([own], {gateway: own.gateway, uid: 'u1'});
}
const draw = (session) =>
  render(html`
    <${PromptStack} session=${session} />
  `);

let calls;
let answer;
beforeEach(() => {
  calls = [];
  answer = async () => ({status: 200, data: {}});
  globalThis.window = {
    __TAURI__: {
      core: {
        invoke: (name, args) => {
          calls.push([name, args]);
          return name === 'prompt_answer' ? answer() : Promise.resolve({settings: args?.settings});
        },
      },
    },
  };
});
afterEach(() => delete globalThis.window);

test('a pane shows one card for each prompt of its session', () => {
  const page = draw(sessionWith({prompts: [ask('0-1'), ask('0-2')]}));
  assert.deepEqual(
    [...page.matchAll(/data-prompt-id="([^"]+)"/g)].map((match) => match[1]),
    ['0-1', '0-2'],
  );
  assert.equal(draw(sessionWith({})), '');
});

test('an answer goes to the core with the gateway and the uid', async () => {
  let drawn = 0;
  const stop = onAnswers(() => drawn++);
  await cardsOf(sessionWith({prompts: [ask('1-1')]}))[0].onChoose({id: 'yes'});
  stop();
  assert.deepEqual(calls, [['prompt_answer', {gateway: 'g1', uid: 'u1', promptId: '1-1', answer: {choice: 'yes'}}]]);
  assert.equal(drawn, 2);
  assert.match(draw(sessionWith({prompts: [ask('1-1')]})), /Sent\./);
});

test('a refused command is on the card in words, and it can be answered again', async () => {
  answer = () => Promise.reject({kind: 'ended'});
  const session = sessionWith({prompts: [ask('2-1')]});
  await cardsOf(session)[0].onChoose({id: 'yes'});
  assert.match(draw(session), /This session has ended/);
  assert.doesNotMatch(draw(session), /<button[^>]*disabled/);
});

test('a prompt that replaced a stale one has one card, also when the session lists both', async () => {
  answer = async () => ({status: 409, data: {error: 'stale', prompt: ask('3-2')}});
  const session = sessionWith({prompts: [ask('3-1'), ask('3-2')]});
  await cardsOf(session)[0].onChoose({id: 'yes'});
  assert.deepEqual(
    cardsOf(session).map((card) => card.m.id),
    ['3-2'],
  );
  assert.equal(calls.length, 1);
});

test('the same prompt id on two gateways is two cards', async () => {
  const prompts = [ask('4-1')];
  await cardsOf(sessionWith({prompts}))[0].onChoose({id: 'yes'});
  assert.deepEqual(cardsOf(sessionWith({prompts}, {gateway: 'g2'}))[0].status, {});
});

test('without the right to answer, or a connection, the card says so and has no working button', () => {
  const prompts = [ask('5-1')];
  for (const [gateway, says] of [
    [{canAct: false}, /Cloudflare Access/],
    [{stale: true}, /out of reach/],
  ]) {
    const session = sessionWith({prompts}, gateway);
    assert.match(readOnlyReason(session), says);
    const page = draw(session);
    assert.match(page, says);
    for (const button of page.match(/<button[^>]*>/g)) assert.match(button, /disabled/);
  }
  assert.equal(readOnlyReason(sessionWith({prompts})), '');
});

test('the buttons wait while somebody types into the session elsewhere', () => {
  const session = sessionWith({prompts: [ask('6-1')], typing_by: ['another window']});
  assert.match(lockedReason(session), /elsewhere/);
  assert.match(draw(session), /<button[^>]*disabled/);
  assert.equal(lockedReason(sessionWith({})), '');
});

test('the setting takes the cards away', async () => {
  const session = sessionWith({prompts: [ask('7-1')]});
  await promptSettings.load();
  promptSettings.change({showCards: false});
  assert.equal(draw(session), '');
  promptSettings.change({showCards: true});
  assert.notEqual(draw(session), '');
  await settle();
});
