// A pending prompt as a card (pm-workspace.md section 6): permission, plan, question, trust or
// input. The page maps the prompt (cardModel), its confirmation tiers and the typing lock into
// props and gets the answer back through onChoose or onAnswers. Agent text is text; a plan goes
// through <Markdown>.
import {useEffect, useRef, useState} from 'preact/hooks';
import {html, cx} from '../base/html.js';
import {Button} from '../base/button.js';
import {Markdown} from '../base/markdown.js';
import {atScrollEnd} from '../session/workspace-model.js';

// m: cardModel(prompt), its choices each with the tier's {needsText, needsScrollEnd}.
// meta: who, agent and age. locked: '' or why the buttons wait (typing in another view).
// readOnly: '' or why this page can't answer at all; the card shows it.
// draft: {picks, text, active, review, scrolled}, kept by the page so a re-render or a move
// between views keeps it. status: {sending?, sent?, error?}. full/onFull: the phone's
// full-screen plan. focus: the card a push link pointed at. open: {label, run} for the queue.
export function PromptCard({
  m,
  meta,
  locked,
  readOnly,
  draft,
  status = {},
  full,
  onFull,
  focus,
  open,
  onChoose,
  onAnswers,
}) {
  const [, redraw] = useState(0);
  const root = useRef(null);
  const update = () => redraw((n) => n + 1);
  useEffect(() => {
    if (focus && root.current) root.current.scrollIntoView({block: 'nearest'});
  }, [focus]);
  const off = !!locked || !!readOnly || !!status.sending || !!status.sent;
  return html`
    <section
      ref=${root}
      class=${cx('dx-card dx-prompt', locked && 'locked', status.sent && 'sent', focus && 'focus', full && 'full')}
      data-type=${m.type}
      data-prompt-id=${m.id}
    >
      ${
        status.sent &&
        html`
          <div class="note">Sent. Waiting for the agent to move on…</div>
        `
      }
      ${
        readOnly &&
        html`
          <div class="note">${readOnly}</div>
        `
      }
      ${
        status.error &&
        html`
          <div class="note err" role="alert">${status.error}</div>
        `
      }
      <div class="hd">
        <div>
          <strong class="title">${m.title}</strong>
          ${' '}
          <span class="meta">${[meta, locked && 'paused: typing in another view'].filter(Boolean).join(' · ')}</span>
        </div>
        <span class="acts">
          ${
            open &&
            html`
              <${Button} size="sm" onClick=${open.run}>${open.label}<//>
            `
          }
          ${
            m.plan !== undefined &&
            full &&
            html`
              <${Button} size="sm" icon="x" onClick=${() => onFull(false)}>Close plan<//>
            `
          }
        </span>
      </div>
      ${
        m.context &&
        html`
          <details class="why">
            <summary>Why it’s asking</summary>
            <div>${m.context}</div>
          </details>
        `
      }
      ${
        m.plan !== undefined &&
        html`
          <${Plan} key=${m.id} text=${m.plan} draft=${draft} full=${full} onFull=${onFull} onSeen=${update} />
        `
      }
      ${
        m.command !== undefined &&
        html`
          ${
            m.summary &&
            html`
              <div>${m.summary}</div>
            `
          }
          <pre class="cmd">${m.command}</pre>
        `
      }
      ${
        m.questions &&
        m.questions.length > 0 &&
        html`
          <${Questions} questions=${m.questions} draft=${draft} off=${off} update=${update} onAnswers=${onAnswers} />
        `
      }
      ${
        m.choices &&
        html`
          <${Choices}
            choices=${m.choices}
            draft=${draft}
            off=${off}
            locked=${locked}
            readOnly=${readOnly}
            onChoose=${onChoose}
            update=${update}
          />
        `
      }
    </section>
  `;
}

// The plan in its own scroll box. Choices that need it to be read stay off until it has been
// scrolled to its end; a short plan counts as read once it is laid out.
function Plan({text, draft, full, onFull, onSeen}) {
  const box = useRef(null);
  useEffect(() => {
    const el = box.current;
    const check = () => {
      if (
        draft.scrolled ||
        !atScrollEnd({
          connected: el.isConnected,
          clientHeight: el.clientHeight,
          scrollTop: el.scrollTop,
          scrollHeight: el.scrollHeight,
        })
      )
        return;
      draft.scrolled = true;
      onSeen();
    };
    el.addEventListener('scroll', check);
    const ro = typeof ResizeObserver === 'function' ? new ResizeObserver(check) : null; // laid out later (hidden pane)
    if (ro) ro.observe(el);
    const t = setTimeout(check, 0);
    return () => {
      el.removeEventListener('scroll', check);
      if (ro) ro.disconnect();
      clearTimeout(t);
    };
  }, [draft]); // a stale answer brings a new prompt and draft: watch for that one
  useEffect(() => {
    if (full && box.current) box.current.scrollTop = 0;
  }, [full]);
  useEffect(() => {
    if (box.current) box.current.scrollTop = 0;
  }, [text]); // a replacement plan starts at its top, not where the old one ended
  return html`
    ${
      !full &&
      html`
        <span class="review"><${Button} size="sm" onClick=${() => onFull(true)}>Review plan ›<//></span>
      `
    }
    <div class="plan" ref=${box}><${Markdown} src=${text} /></div>
  `;
}

// One button per choice; a choice that takes text has its box beside it, and Enter sends it.
function Choices({choices, draft, off, locked, readOnly, onChoose, update}) {
  return html`
    <div class="choices">
      ${choices.map((c) => {
        const wait = c.needsScrollEnd && !draft.scrolled;
        const boxed = c.text || c.needsText;
        const send = () => onChoose(c, boxed ? draft.text[c.id] || '' : undefined);
        const key = (e) => {
          if (e.key === 'Enter' && !e.shiftKey) {
            e.preventDefault();
            if (!off && !wait) send();
          }
        };
        return html`
          <div class="choice" key=${c.id}>
            <${Button}
              disabled=${off || wait}
              data-off=${wait ? '1' : undefined}
              title=${locked || readOnly || (wait ? 'Scroll the plan to its end first' : undefined)}
              onClick=${send}
            >
              ${c.digit}${'  '}${c.label}${boxed ? ' — Send' : ''}
            <//>
            ${
              boxed &&
              html`
                <textarea
                  class="dx-textarea"
                  rows="2"
                  placeholder=${c.text ? 'Your note' : 'Text to send'}
                  aria-label=${c.label}
                  disabled=${!!readOnly}
                  value=${draft.text[c.id] || ''}
                  onInput=${(e) => {
                    draft.text[c.id] = e.target.value;
                    update();
                  }}
                  onKeyDown=${key}
                ></textarea>
              `
            }
          </div>
        `;
      })}
    </div>
  `;
}

// What a question's pick shows on the Review step.
const pickLabel = (p) => (p === undefined ? '—' : Array.isArray(p) ? p.join(', ') : typeof p === 'string' ? p : p.text);

// A question has an answer: some options of a multi-select, or one option or typed text.
const answered = (q, p) =>
  q.multi ? Array.isArray(p) && p.length > 0 : !!p && (typeof p === 'string' || String(p.text || '').trim() !== '');

// One step per question, then a Review step that submits all answers at once. A lone
// single-select question answers on tap, like its digit in the terminal.
function Questions({questions, draft, off, update, onAnswers}) {
  const lone = questions.length === 1 && !questions[0].multi;
  const submit = () => onAnswers(questions.map((q, i) => draft.picks[i]));
  const go = (fn) => () => {
    fn();
    update();
  };
  const advance = () => {
    if (draft.active < questions.length - 1) draft.active++;
    else draft.review = true;
  };
  const steps =
    questions.length > 1 &&
    html`
      <div class="steps">
        ${questions.map(
          (q, i) => html`
            <${Button}
              key=${i}
              size="sm"
              aria-pressed=${String(!draft.review && draft.active === i)}
              onClick=${go(() => {
                draft.active = i;
                draft.review = false;
              })}
            >
              ${q.header || 'Question ' + (i + 1)}
            <//>
          `,
        )}
        <${Button}
          size="sm"
          aria-pressed=${String(!!draft.review)}
          onClick=${go(() => {
            draft.review = true;
          })}
        >
          Review
        <//>
      </div>
    `;
  if (draft.review) {
    return html`
      ${steps}
      <div class="q">Review your answers</div>
      ${questions.map(
        (q, i) => html`
          <div key=${i}>${(q.header || q.question) + ': ' + pickLabel(draft.picks[i])}</div>
        `,
      )}
      <${Button}
        variant="primary"
        disabled=${off || !questions.every((q, i) => answered(q, draft.picks[i]))}
        onClick=${submit}
      >
        Submit answers
      <//>
    `;
  }
  const i = draft.active,
    q = questions[i];
  const pick = (o) => {
    if (q.multi) {
      const cur = new Set(draft.picks[i] || []);
      if (cur.has(o.label)) cur.delete(o.label);
      else cur.add(o.label);
      draft.picks[i] = [...cur];
    } else {
      draft.picks[i] = o.label;
      if (lone) return submit();
      advance();
    }
    return update();
  };
  return html`
    ${steps}
    <div class="q">${q.question}</div>
    ${q.options.map((o) => {
      const on = q.multi ? (draft.picks[i] || []).includes(o.label) : draft.picks[i] === o.label;
      return html`
        <button
          type="button"
          key=${o.label}
          class="opt"
          disabled=${off}
          aria-pressed=${String(on)}
          onClick=${() => pick(o)}
        >
          <span class="digit">${(q.multi ? (on ? '☑ ' : '☐ ') : '') + o.digit}</span>
          <span>${o.label}</span>
          ${
            o.description &&
            html`
              <span class="desc">${o.description}</span>
            `
          }
        </button>
      `;
    })}
    ${
      q.multi
        ? html`
            <${Button}
              disabled=${off || !(draft.picks[i] || []).length}
              onClick=${() => (lone ? submit() : go(advance)())}
            >
              ${i < questions.length - 1 ? 'Next' : lone ? 'Submit' : 'Review'}
            <//>
          `
        : html`
            <${FreeText}
              key=${i}
              n=${q.options.length + 1}
              draft=${draft}
              i=${i}
              off=${off}
              onSend=${() => (lone ? submit() : go(advance)())}
              update=${update}
            />
          `
    }
  `;
}

// The "type something" answer after a single-select question's options.
function FreeText({n, draft, i, off, onSend, update}) {
  const value = (draft.picks[i] && draft.picks[i].text) || draft.free[i] || '';
  const send = () => {
    if (!value.trim()) return;
    draft.picks[i] = {text: value};
    onSend();
  };
  const input = (e) => {
    draft.free[i] = e.target.value;
    if (draft.picks[i] && typeof draft.picks[i] === 'object') draft.picks[i] = {text: e.target.value};
    update();
  };
  return html`
    <div class="free">
      <span class="digit">${n}</span>
      <textarea
        class="dx-textarea"
        rows="2"
        placeholder="Type something"
        aria-label="Type something"
        disabled=${off}
        value=${value}
        onInput=${input}
        onKeyDown=${(e) => {
          if (e.key === 'Enter' && !e.shiftKey) {
            e.preventDefault();
            if (!off) send();
          }
        }}
      ></textarea>
      <${Button} disabled=${off} onClick=${send}>Send<//>
    </div>
  `;
}
