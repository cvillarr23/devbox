// The app's answers to prompts: the dashboard's rules and confirmations, sent through the Rust core.
import {confirmModal} from 'devbox/ui';
import {create} from '/static/ui/session/prompt-answers.js';
import {problemText} from '../gateways/gateways-model.js';
import {releaseTyping, typedElsewhere} from '../terminal/typing.js';
import {core} from './core.js';

const listeners = new Set();

/** The shared card says why with the error's message, so a refused command becomes an error in words. */
async function send({session}, promptId, body) {
  try {
    return await core.answer(session, promptId, body);
  } catch (problem) {
    throw new Error(problemText(problem));
  }
}

const answers = create({
  send,
  release: ({session}) => releaseTyping(session),
  confirm: (text) => confirmModal(text),
  redraw: () => listeners.forEach((listener) => listener()),
});

/** Two gateways can have a session with the same uid. */
const answerer = ({gateway, uid}) => ({uid: `${gateway}/${uid}`, session: {gateway, uid}});

/** Calls LISTENER when a card changed. Gives what ends it. */
export function onAnswers(listener) {
  listeners.add(listener);
  return () => listeners.delete(listener);
}

/** Why SESSION's prompts can only be read here, or ''. */
export function readOnlyReason({stale, canAct}) {
  if (!canAct)
    return 'You can’t answer here: this gateway takes answers only from people who sign in through Cloudflare Access. Answer in the dashboard.';
  return stale ? 'The gateway is out of reach, so this can’t be answered now.' : '';
}

/** One card per prompt that SESSION asks: a prompt that replaced a stale one can be in the list as well. */
export function cardsOf(session) {
  const to = answerer(session);
  const cards = session.prompts.filter((prompt) => answers.shows(to, prompt)).map((prompt) => answers.card(to, prompt));
  return cards.filter((card, at) => cards.findIndex((other) => other.shownKey === card.shownKey) === at);
}

/** Why the buttons of SESSION's cards wait, or ''. */
export const lockedReason = (session) =>
  typedElsewhere(session) ? 'Someone is typing into this session elsewhere.' : '';
