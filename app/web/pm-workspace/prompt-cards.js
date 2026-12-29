// --- prompt cards: answered through POST .../prompts/{id}/answer, with the doc's confirmation tiers ---
import {html, PromptCard} from 'devbox/ui';
import {M, ws} from './state.js';
import {post} from './dom.js';
import {leaseEvent, holding} from './typing.js';
import {confirmModal} from './confirm.js';
import {rerender} from './index.js';
import {devboxTelemetry} from '../ui/app/telemetry.js';

// Drafts and outcomes outlive a card's re-render and a move between the child and Needs me views.
// A prompt id is unique only within its session, so they are kept by session and prompt (keyOf).
// statuses are per prompt answered; redirects (card key → the replacement it shows) and gone are per card.
const drafts = {},
  statuses = {},
  redirects = {},
  gone = {};
let reviewKey = null; // the plan open full screen on a phone
let focusKey = null; // the card a push link (?prompt=) pointed at

const keyOf = (node, prompt) => (node.uid || node.name) + '/' + prompt.id;
const draftOf = (key) =>
  drafts[key] || (drafts[key] = {picks: {}, text: {}, active: 0, review: false, free: {}, scrolled: false});

export const lockedFor = (node) => !!node && M.typing(node, ws.typingHolder, holding(node.name)).locked;

// A push link marks its card once, the first time the child's cards show it.
export function takeFocus(node, prompts) {
  const p = ws.focusPrompt && prompts.find((x) => x.id === ws.focusPrompt);
  if (p) {
    focusKey = keyOf(node, p);
    ws.focusPrompt = null;
  }
}

// The card for PROMPT of NODE. A stale answer swaps in the prompt the agent asks now, with the reason.
// open: {label, run} puts an Open button on it (the Needs me queue).
export function Prompt({prompt, node, open}) {
  const key = keyOf(node, prompt);
  const shown = redirects[key] || prompt;
  const draftKey = keyOf(node, shown);
  const status = statuses[draftKey] || {};
  const m = modelOf(shown);
  const locked = lockedFor(node) ? M.typing(node, ws.typingHolder, false).note || 'typing' : '';
  return html`
    <${PromptCard}
      m=${m}
      meta=${[node && (node.title || node.name), m.agent, M.ago(shown.created_at, Date.now() / 1000)].filter(Boolean).join(' · ')}
      locked=${locked}
      draft=${draftOf(draftKey)}
      status=${status}
      focus=${focusKey === key}
      open=${open}
      full=${reviewKey === draftKey}
      onFull=${(on) => {
        reviewKey = on ? draftKey : null;
        rerender();
      }}
      onChoose=${(choice, text) => chooseAnswer(key, shown, node, choice, text)}
      onAnswers=${(picks) => submitAnswer(key, shown, node, M.questionBody(m.questions, picks))}
    />
  `;
}

// The card model with each choice's confirmation tier.
function modelOf(prompt) {
  const m = M.cardModel(prompt);
  if (m.choices) m.choices = m.choices.map((c) => ({...c, ...M.confirmTier(prompt, c.id)}));
  return m;
}

async function chooseAnswer(key, prompt, node, choice, text) {
  const tier = M.confirmTier(prompt, choice.id);
  if (tier.needsText && !String(text || '').trim()) return;
  for (const t of [tier.confirm, tier.second].filter(Boolean)) if (!(await confirmModal(t))) return;
  await submitAnswer(key, prompt, node, M.answerBody(prompt, choice.id, text));
}

// POST the answer; map the outcome onto the card (KEY: the card the tree shows, PROMPT: what it shows now).
// The message of an undelivered answer says what was typed before it stopped.
async function submitAnswer(key, prompt, node, body) {
  const answerKey = keyOf(node, prompt);
  if ((statuses[answerKey] || {}).sending || !node) return;
  statuses[answerKey] = {sending: true};
  devboxTelemetry.feature('prompt_card');
  rerender();
  let outcome;
  try {
    await leaseEvent(node.name, 'blur'); // this tab's own typing must not make its answer busy
    const r = await post(
      '/api/sessions/' + encodeURIComponent(node.name) + '/prompts/' + encodeURIComponent(prompt.id) + '/answer',
      {...body, via_pm: ws.ctx.pm},
    );
    outcome = M.answerOutcome(r.status, r.data);
  } catch (err) {
    outcome = {
      kind: 'error',
      message: 'Could not send the answer (' + ((err && err.message) || 'network error') + ').',
    };
  }
  applyAnswer(
    M.afterAnswer(outcome, key, answerKey, (p) => keyOf(node, p)),
    key,
    answerKey,
  );
  rerender();
}

// The card's state after an answer: sent (the card shows what was sent until the next tree patch
// drops it, in every tab), stale (the agent asks something else now, or nothing), or an error to show on it.
function applyAnswer(after, cardKey, answerKey) {
  if (after.dropDraft) delete drafts[after.dropDraft];
  statuses[answerKey] = {};
  statuses[after.statusKey] = after.status;
  if (after.redirect) redirects[cardKey] = after.redirect;
  if (after.gone) gone[cardKey] = true;
}

// Whether a card shows at all: a stale answer with nothing asked now removes it until the tree drops it.
export const shownPrompt = (node, prompt) => !gone[keyOf(node, prompt)];
