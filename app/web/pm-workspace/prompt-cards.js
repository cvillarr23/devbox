// --- prompt cards: answered through POST .../prompts/{id}/answer, with the doc's confirmation tiers ---
import {html, PromptCard, confirmModal} from 'devbox/ui';
import {create} from '../ui/session/prompt-answers.js';
import {M, ws} from './state.js';
import {post} from './dom.js';
import {leaseEvent, holding} from './typing.js';
import {rerender} from './index.js';
import {devboxTelemetry} from '../ui/app/telemetry.js';

const answers = create({
  send: sendAnswer,
  release: (node) => leaseEvent(node.name, 'blur'),
  confirm: (text) => confirmModal(text),
  redraw: () => rerender(),
});
let reviewKey = null; // the plan open full screen on a phone
let focusKey = null; // the card a push link (?prompt=) pointed at

function sendAnswer(node, promptId, body) {
  devboxTelemetry.feature('prompt_card');
  return post(
    '/api/sessions/' + encodeURIComponent(node.name) + '/prompts/' + encodeURIComponent(promptId) + '/answer',
    {
      ...body,
      via_pm: ws.ctx.pm,
    },
  );
}

export const lockedFor = (node) => !!node && M.typing(node, ws.typingHolder, holding(node.name)).locked;

// A push link marks its card once, the first time the child's cards show it.
export function takeFocus(node, prompts) {
  const p = ws.focusPrompt && prompts.find((x) => x.id === ws.focusPrompt);
  if (p) {
    focusKey = answers.keyOf(node, p);
    ws.focusPrompt = null;
  }
}

// The card for PROMPT of NODE. open: {label, run} puts an Open button on it (the Needs me queue).
export function Prompt({prompt, node, open}) {
  const {key, shown, shownKey, m, draft, status, onChoose, onAnswers} = answers.card(node, prompt);
  const locked = lockedFor(node) ? M.typing(node, ws.typingHolder, false).note || 'typing' : '';
  return html`
    <${PromptCard}
      m=${m}
      meta=${[node && (node.title || node.name), m.agent, M.ago(shown.created_at, Date.now() / 1000)].filter(Boolean).join(' · ')}
      locked=${locked}
      draft=${draft}
      status=${status}
      focus=${focusKey === key}
      open=${open}
      full=${reviewKey === shownKey}
      onFull=${(on) => {
        reviewKey = on ? shownKey : null;
        rerender();
      }}
      onChoose=${onChoose}
      onAnswers=${onAnswers}
    />
  `;
}

export const shownPrompt = (node, prompt) => answers.shows(node, prompt);
