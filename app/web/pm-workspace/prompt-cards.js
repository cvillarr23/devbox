// --- prompt cards: answered through POST .../prompts/{id}/answer, with the doc's confirmation tiers ---
import {html, PromptCard} from 'devbox/ui';
import {M, ws} from './state.js';
import {post} from './dom.js';
import {leaseEvent, holding} from './typing.js';
import {confirmModal} from './confirm.js';
import {rerender} from './index.js';

// Drafts and outcomes outlive a card's re-render and a move between the child and Needs me views.
const drafts = {}, statuses = {};
let reviewId = null;  // the plan open full screen on a phone
let focusId = null;  // the card a push link (?prompt=) pointed at

const draftOf = (id) => drafts[id] || (drafts[id] = {picks: {}, text: {}, active: 0, review: false, free: {}, scrolled: false});

export const lockedFor = (node) => !!node && M.typing(node, ws.typingHolder, holding(node.name)).locked;

// A push link marks its card once, the first time the child's cards show it.
export function takeFocus(prompts) {
  if (ws.focusPrompt && prompts.some((p) => p.id === ws.focusPrompt)) { focusId = ws.focusPrompt; ws.focusPrompt = null; }
}

// The card for PROMPT of NODE. A stale answer swaps in the prompt the agent asks now, with the reason.
// open: {label, run} puts an Open button on it (the Needs me queue).
export function Prompt({prompt, node, open}) {
  const status = statuses[prompt.id] || {};
  const shown = status.replacement || prompt;
  const m = modelOf(shown);
  const locked = lockedFor(node) ? M.typing(node, ws.typingHolder, false).note || 'typing' : '';
  return html`<${PromptCard} m=${m} meta=${[node && (node.title || node.name), m.agent, M.ago(shown.created_at, Date.now() / 1000)].filter(Boolean).join(' · ')}
    locked=${locked} draft=${draftOf(shown.id)} status=${status} focus=${focusId === prompt.id} open=${open}
    full=${reviewId === m.id} onFull=${(on) => { reviewId = on ? m.id : null; rerender(); }}
    onChoose=${(choice, text) => chooseAnswer(prompt.id, shown, node, choice, text)} onAnswers=${(picks) => submitAnswer(prompt.id, shown, node, M.questionBody(m.questions, picks))}/>`;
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

// POST the answer; map the outcome onto the card (KEY: the prompt the tree shows). A stale answer typed nothing.
async function submitAnswer(key, prompt, node, body) {
  const was = statuses[key] || {};
  if (was.sending || !node) return;
  statuses[key] = {replacement: was.replacement, sending: true};
  rerender();
  let outcome;
  try {
    await leaseEvent(node.name, 'blur');  // this tab's own typing must not make its answer busy
    const r = await post('/api/sessions/' + encodeURIComponent(node.name) + '/prompts/' + encodeURIComponent(prompt.id) + '/answer', {...body, via_pm: ws.ctx.pm});
    outcome = M.answerOutcome(r.status, r.data);
  } catch (err) {
    outcome = {kind: 'error', message: 'Could not send the answer (' + ((err && err.message) || 'network error') + ').'};
  }
  statuses[key] = statusAfter(outcome, prompt, was.replacement);
  rerender();
}

// The card's state after an answer: sent (the card shows what was sent until the next tree patch
// drops it, in every tab), stale (the agent asks something else now, or nothing), or an error to show on it.
function statusAfter(outcome, prompt, replacement) {
  if (outcome.kind === 'done') return {sent: true, replacement};
  if (outcome.kind !== 'stale') return {error: outcome.message, replacement};
  delete drafts[prompt.id];
  return outcome.prompt ? {error: outcome.message, replacement: outcome.prompt} : {gone: true};
}

// Whether a card shows at all: a stale answer with nothing asked now removes it until the tree drops it.
export const shownPrompt = (prompt) => !(statuses[prompt.id] || {}).gone;
