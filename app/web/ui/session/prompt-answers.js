// How a prompt card is answered (pm-workspace.md section 7), for every page that shows one: the
// confirmations, the one request, and what the card shows afterwards. The page brings the request.
import * as M from './workspace-model.js';

const blankDraft = () => ({picks: {}, text: {}, active: 0, review: false, free: {}, scrolled: false});

const failed = (err) => ({
  kind: 'error',
  message: 'Could not send the answer (' + ((err && err.message) || 'network error') + ').',
});

// The card model with each choice's confirmation tier.
function modelOf(prompt) {
  const m = M.cardModel(prompt);
  if (m.choices) m.choices = m.choices.map((c) => ({...c, ...M.confirmTier(prompt, c.id)}));
  return m;
}

// SEND(session, promptId, body) resolves to {status, data}, the gateway's answer. RELEASE(session) drops this
// page's own typing lease, which would make its answer busy. CONFIRM(text) resolves to whether the user agrees.
// REDRAW() draws the cards again. Drafts and outcomes outlive a card's re-render and a move between views.
export function create({send, release, confirm, redraw}) {
  // A prompt id is unique only within its session, so they are kept by session and prompt (keyOf).
  // statuses are per prompt answered; redirects (card key → the replacement it shows) and gone are per card.
  const drafts = {},
    statuses = {},
    redirects = {},
    gone = {};

  const keyOf = (session, prompt) => (session.uid || session.name) + '/' + prompt.id;
  const draftOf = (key) => drafts[key] || (drafts[key] = blankDraft());

  // The card for PROMPT of SESSION. A stale answer swaps in the prompt the agent asks now (shown), with the
  // reason. key is the card's; shownKey is that of the prompt it shows.
  function card(session, prompt) {
    const key = keyOf(session, prompt);
    const shown = redirects[key] || prompt;
    const shownKey = keyOf(session, shown);
    const m = modelOf(shown);
    return {
      key,
      shown,
      shownKey,
      m,
      draft: draftOf(shownKey),
      status: statuses[shownKey] || {},
      onChoose: (choice, text) => choose(key, shown, session, choice, text),
      onAnswers: (picks) => submit(key, shown, session, M.questionBody(m.questions, picks)),
    };
  }

  async function choose(key, prompt, session, choice, text) {
    const tier = M.confirmTier(prompt, choice.id);
    if (tier.needsText && !String(text || '').trim()) return;
    for (const t of [tier.confirm, tier.second].filter(Boolean)) if (!(await confirm(t))) return;
    await submit(key, prompt, session, M.answerBody(prompt, choice.id, text));
  }

  // Send the answer and map the outcome onto the card (KEY: the card the page shows, PROMPT: what it shows now).
  // The message of an undelivered answer says what was typed before it stopped.
  async function submit(key, prompt, session, body) {
    const answerKey = keyOf(session, prompt);
    if ((statuses[answerKey] || {}).sending) return;
    statuses[answerKey] = {sending: true};
    redraw();
    const outcome = await deliver(session, prompt, body).catch(failed);
    apply(
      M.afterAnswer(outcome, key, answerKey, (p) => keyOf(session, p)),
      key,
      answerKey,
    );
    redraw();
  }

  async function deliver(session, prompt, body) {
    await release(session);
    const {status, data} = await send(session, prompt.id, body);
    return M.answerOutcome(status, data);
  }

  // The card's state after an answer: sent (the card shows what was sent until the session's next state
  // drops it, in every view), stale (the agent asks something else now, or nothing), or an error to show on it.
  function apply(after, cardKey, answerKey) {
    if (after.dropDraft) delete drafts[after.dropDraft];
    statuses[answerKey] = {};
    statuses[after.statusKey] = after.status;
    if (after.redirect) redirects[cardKey] = after.redirect;
    if (after.gone) gone[cardKey] = true;
  }

  // Whether a card shows at all: a stale answer with nothing asked now removes it until the session drops it.
  const shows = (session, prompt) => !gone[keyOf(session, prompt)];

  return {card, shows, keyOf};
}
