// The prompts of a session as cards between its header and its terminal. A card never takes the keyboard by itself.
import {html, useEffect, useState, PromptCard} from 'devbox/ui';
import {ago} from '/static/ui/session/workspace-model.js';
import {cardsOf, lockedReason, onAnswers, readOnlyReason} from './answers.js';
import {promptSettings} from './settings.js';

const metaOf = ({m, shown}) => [m.agent, ago(shown.created_at, Date.now() / 1000)].filter(Boolean).join(' · ');

/** Draws again when an answer or the setting changes. Gives whether cards show at all. */
function useCards() {
  const [, redraw] = useState(0);
  useEffect(() => {
    const update = () => redraw((count) => count + 1);
    const stops = [onAnswers(update), promptSettings.onChange(update)];
    promptSettings.load();
    return () => stops.forEach((stop) => stop());
  }, []);
  return promptSettings.get().showCards;
}

/** SESSION is findSession's. */
export function PromptStack({session}) {
  const shown = useCards();
  const cards = shown ? cardsOf(session) : [];
  if (!cards.length) return null;
  const readOnly = readOnlyReason(session);
  const locked = readOnly ? '' : lockedReason(session);
  return html`
    <div class="prompt-stack" role="group" aria-label=${`Prompts of ${session.name}`}>
      ${cards.map(
        (card) => html`
          <${PromptCard}
            key=${card.key}
            m=${card.m}
            meta=${metaOf(card)}
            locked=${locked}
            readOnly=${readOnly}
            draft=${card.draft}
            status=${card.status}
            onChoose=${card.onChoose}
            onAnswers=${card.onAnswers}
          />
        `,
      )}
    </div>
  `;
}
