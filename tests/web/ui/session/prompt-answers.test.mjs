// The answers to prompt cards: the confirmations, the one request each answer makes, and what the card shows after.
import assert from 'node:assert/strict';
import test from 'node:test';
import {ui, vendor} from '../_load.mjs';

const {create} = await ui('session/prompt-answers.js');
const {html, PromptCard} = await import('devbox/ui');
const {render} = await vendor('preact/render-to-string.module.js');

const settle = () => new Promise((resolve) => setTimeout(resolve));
const session = {uid: 'u1', name: 'api'};
const plan = {
  id: 'p1',
  type: 'plan',
  plan: {text: 'Split the store'},
  choices: [
    {id: 'yes_auto', label: 'Yes, auto'},
    {id: 'yes_manual', label: 'Yes'},
    {id: 'feedback', label: 'No', text: true},
  ],
};
const permission = {
  id: 'p2',
  type: 'permission',
  permission: {tool: 'Bash', input: {command: 'npm test'}},
  choices: [
    {id: 'yes', label: 'Yes'},
    {id: 'no', label: 'No'},
  ],
};
const question = (text) => ({question: text, options: [{label: 'Blue'}, {label: 'Green'}]});

/** Answers whose requests and confirmations are kept. ANSWER is what the gateway says, or a function of it. */
function setup({answer = {status: 200, data: {}}, agree = () => true} = {}) {
  const log = [];
  const asked = [];
  const answers = create({
    send: async (to, promptId, body) => {
      log.push(['send', to.name, promptId, body]);
      return typeof answer === 'function' ? answer() : answer;
    },
    release: async (to) => log.push(['release', to.name]),
    confirm: async (text) => {
      asked.push(text);
      return agree(text);
    },
    redraw: () => log.push(['redraw']),
  });
  const calls = () => log.filter(([kind]) => kind !== 'redraw');
  return {answers, calls, asked, log};
}

test('auto mode asks twice, and names the mode the second time', async () => {
  const {answers, calls, asked} = setup();
  await answers.card(session, plan).onChoose({id: 'yes_auto'});
  assert.equal(asked.length, 2);
  assert.match(asked[1], /Auto mode/);
  assert.deepEqual(calls(), [
    ['release', 'api'],
    ['send', 'api', 'p1', {choice: 'yes_auto'}],
  ]);
});

test('Cancel at either question sends nothing', async () => {
  for (const refused of [/Approve/, /Auto mode/]) {
    const {answers, calls} = setup({agree: (text) => !refused.test(text)});
    await answers.card(session, plan).onChoose({id: 'yes_auto'});
    assert.deepEqual(calls(), []);
  }
});

test('a note that is needed and blank sends nothing', async () => {
  const {answers, calls} = setup();
  await answers.card(session, plan).onChoose({id: 'feedback'}, '  ');
  assert.deepEqual(calls(), []);
  await answers.card(session, plan).onChoose({id: 'feedback'}, 'Smaller steps');
  assert.deepEqual(calls()[1], ['send', 'api', 'p1', {choice: 'feedback', text: 'Smaller steps'}]);
});

test('the answers to several questions go in one request', async () => {
  const {answers, calls} = setup();
  const prompt = {id: 'q', type: 'question', question: {questions: [question('Accent?'), question('Border?')]}};
  await answers.card(session, prompt).onAnswers(['Blue', {text: 'None'}]);
  assert.deepEqual(calls()[1], ['send', 'api', 'q', {answers: {'Accent?': 'Blue', 'Border?': {text: 'None'}}}]);
  assert.equal(calls().length, 2);
});

test('a second click while an answer is on its way does nothing', async () => {
  let finish;
  const {answers, calls} = setup({answer: () => new Promise((resolve) => (finish = resolve))});
  const first = answers.card(session, permission).onChoose({id: 'yes'});
  await settle();
  assert.equal(answers.card(session, permission).status.sending, true);
  await answers.card(session, permission).onChoose({id: 'no'});
  finish({status: 200, data: {}});
  await first;
  assert.equal(calls().length, 2);
  assert.deepEqual(answers.card(session, permission).status, {sent: true});
});

test('a stale answer shows the prompt asked now and sends nothing more', async () => {
  const {answers, calls} = setup({answer: {status: 409, data: {error: 'stale', prompt: permission}}});
  answers.card(session, plan).draft.text.feedback = 'old note';
  await answers.card(session, plan).onChoose({id: 'yes_manual'});
  const card = answers.card(session, plan);
  assert.equal(card.m.id, 'p2');
  assert.match(card.status.error, /nothing was sent/);
  assert.equal(calls().length, 2);
  assert.ok(answers.shows(session, plan));
});

test('a stale answer with nothing asked now takes the card away', async () => {
  const {answers} = setup({answer: {status: 409, data: {error: 'stale', prompt: null}}});
  await answers.card(session, permission).onChoose({id: 'yes'});
  assert.equal(answers.shows(session, permission), false);
  assert.equal(answers.shows({uid: 'u2', name: 'web'}, permission), true);
});

test('a busy, offline or failed answer keeps the draft and can be sent again', async () => {
  const failures = [
    [{status: 423, data: {reason: 'user typing'}}, /typing/],
    [{status: 503, data: {error: 'target offline'}}, /offline/],
    [{status: 501, data: {}}, /devbox env bootstrap/],
    [() => Promise.reject(new Error('no route')), /no route/],
  ];
  for (const [answer, says] of failures) {
    const {answers, calls} = setup({answer});
    answers.card(session, plan).draft.text.feedback = 'Smaller steps';
    await answers.card(session, plan).onChoose({id: 'feedback'}, 'Smaller steps');
    const card = answers.card(session, plan);
    assert.match(card.status.error, says);
    assert.equal(card.draft.text.feedback, 'Smaller steps');
    await card.onChoose({id: 'feedback'}, 'Smaller steps');
    assert.equal(calls().length, 4);
  }
});

test('the same prompt id in two sessions has two drafts', () => {
  const {answers} = setup();
  answers.card(session, permission).draft.text.no = 'mine';
  assert.deepEqual(answers.card({uid: 'u2', name: 'web'}, permission).draft.text, {});
});

const drawn = (prompt, props = {}) => {
  const {m, draft, status} = setup().answers.card(session, prompt);
  return render(html`
    <${PromptCard} m=${m} draft=${draft} status=${status} onChoose=${() => {}} onAnswers=${() => {}} ...${props} />
  `);
};
const buttons = (page) => page.match(/<button[^>]*>/g);

test('a plan can be approved only once it was read to its end', () => {
  const [review, auto, manual, feedback] = buttons(drawn(plan));
  assert.doesNotMatch(review, /disabled/);
  assert.match(auto, /disabled/);
  assert.match(manual, /disabled/);
  assert.doesNotMatch(feedback, /disabled/);
});

test('a read-only card shows its prompt and the reason, with every control off', () => {
  const page = drawn(permission, {readOnly: 'Answers need a sign-in.'});
  assert.match(page, /npm test/);
  assert.match(page, /Answers need a sign-in\./);
  assert.doesNotMatch(page, /typing in another view/);
  for (const button of buttons(page)) assert.match(button, /disabled/);
  const asks = {id: 'q', type: 'question', question: {questions: [question('Accent?')]}};
  for (const button of buttons(drawn(asks, {readOnly: 'No.'}))) assert.match(button, /disabled/);
  const input = {id: 'i', type: 'input', choices: [{id: 'send', label: 'Send', text: true}]};
  assert.match(drawn(input, {readOnly: 'No.'}), /<textarea[^>]*disabled/);
});
