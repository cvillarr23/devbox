import {M, ws} from './state.js';
import {el, action, post} from './dom.js';
import {leaseEvent, holding} from './typing.js';

let reviewId = null;  // the plan open full screen survives a re-render

// --- prompt cards: answered through POST .../prompts/{id}/answer, with the doc's confirmation tiers ---
function tableNode(b, fill) {
  const row = (cells, tag) => { const tr = el('tr'); for (const c of cells) { const cell = el(tag); fill(cell, c); tr.append(cell); } return tr; };
  const head = el('thead'), body = el('tbody'), table = el('table');
  head.append(row(b.head, 'th'));
  for (const r of b.rows) body.append(row(r, 'td'));
  table.append(head, body);
  return table;
}

function renderMarkdown(src) {
  const root = el('div', undefined, 'ws-md');
  const fill = (parent, inlines) => {
    for (const i of inlines) {
      let node;
      if (i.t === 'text') node = document.createTextNode(i.text);
      else if (i.t === 'link') { node = el('a', i.text); node.href = i.href; node.target = '_blank'; node.rel = 'noopener noreferrer'; }
      else node = el({code: 'code', strong: 'strong', em: 'em'}[i.t], i.text);
      parent.append(node);
    }
  };
  for (const b of M.parseMarkdown(src)) {
    if (b.t === 'h') { const h = el('h' + Math.min(b.level + 2, 6)); fill(h, b.inline); root.append(h); }
    else if (b.t === 'p') { const p = el('p'); fill(p, b.inline); root.append(p); }
    else if (b.t === 'pre') root.append(el('pre', b.text));
    else if (b.t === 'list') {
      const l = el(b.ordered ? 'ol' : 'ul');
      b.items.forEach((item, i) => {
        const li = el('li');
        if (b.tasks[i]) { const box = el('input'); box.type = 'checkbox'; box.checked = b.tasks[i].checked; box.disabled = true; box.setAttribute('aria-label', b.tasks[i].label); li.append(box, ' '); }
        fill(li, item);
        l.append(li);
      });
      root.append(l);
    } else if (b.t === 'hr') root.append(el('hr'));
    else if (b.t === 'table') root.append(tableNode(b, fill));
  }
  return root;
}

// Drafts survive the card re-render every tree patch causes: picks, typed text, scroll-to-end.
const drafts = {}, scrolledEnd = new Set(), sending = new Set();
const draftOf = (id) => drafts[id] || (drafts[id] = {picks: {}, text: {}, active: 0, review: false, free: {}});

// A confirm modal; resolves true on Confirm. Text is set with textContent.
function confirmDialog(texts) {
  return new Promise((resolve) => {
    const ov = el('div', undefined, 'ws-modal');
    ov.setAttribute('role', 'dialog');
    const box = el('div', undefined, 'ws-confirm');
    const done = (v) => { ov.remove(); resolve(v); };
    const ok = action('Confirm', () => done(true));
    const no = action('Cancel', () => done(false));
    box.append(...texts.map((t) => el('p', t)), el('div', undefined, 'ws-actions'));
    box.lastChild.append(no, ok);
    ov.append(box);
    ov.addEventListener('click', (e) => { if (e.target === ov) done(false); });
    ov.addEventListener('keydown', (e) => { if (e.key === 'Escape') done(false); });
    document.body.append(ov);
    no.focus();
  });
}

export const lockedFor = (node) => !!node && M.typing(node, ws.typingHolder, holding(node.name)).locked;

// POST the answer; map the outcome onto the card. A stale answer typed nothing.
async function submitAnswer(prompt, node, body, card) {
  if (sending.has(prompt.id) || !node) return;
  sending.add(prompt.id);
  card.dataset.sending = '';
  card.querySelectorAll('button').forEach((b) => { b.disabled = true; });
  let outcome;
  try {
    await leaseEvent(node.name, 'blur');  // this tab's own typing must not make its answer busy
    const r = await post('/api/sessions/' + encodeURIComponent(node.name) + '/prompts/' + encodeURIComponent(prompt.id) + '/answer', {...body, via_pm: ws.ctx.pm});
    outcome = M.answerOutcome(r.status, r.data);
  } catch (err) {
    outcome = {kind: 'error', message: 'Could not send the answer (' + ((err && err.message) || 'network error') + ').'};
  }
  sending.delete(prompt.id);
  delete card.dataset.sending;
  if (outcome.kind === 'done') {  // the next tree patch drops the card, in every tab
    delete drafts[prompt.id];
    card.dataset.sent = '';
    card.prepend(el('div', 'Sent. Waiting for the agent to move on…', 'ws-sent'));
    return;
  }
  if (outcome.kind === 'stale') {
    delete drafts[prompt.id];
    const fresh = outcome.prompt ? renderCard(outcome.prompt, node) : null;
    if (fresh) { fresh.prepend(el('div', outcome.message, 'ws-err')); card.replaceWith(fresh); } else card.remove();
    return;
  }
  card.querySelectorAll('button').forEach((b) => { b.disabled = b.dataset.off === '1' || lockedFor(node); });
  let note = card.querySelector('.ws-err');
  if (!note) { note = el('div', undefined, 'ws-err'); card.prepend(note); }
  note.textContent = outcome.message;
}

async function chooseAnswer(prompt, node, card, choice, text) {
  const tier = M.confirmTier(prompt, choice.id);
  if (tier.needsText && !String(text || '').trim()) return;
  const texts = [tier.confirm, tier.second].filter(Boolean);
  for (const t of texts) if (!(await confirmDialog([t]))) return;
  await submitAnswer(prompt, node, M.answerBody(prompt, choice.id, text), card);
}

function choiceButtons(prompt, node, m, card, planBox) {
  const wrap = el('div', undefined, 'ws-choices');
  const d = draftOf(prompt.id);
  const locked = lockedFor(node);
  const gate = (b, tier) => {
    const wait = tier.needsScrollEnd && !scrolledEnd.has(prompt.id);
    b.disabled = locked || wait;
    b.dataset.off = wait ? '1' : '';
    b.title = locked ? M.typing(node, ws.typingHolder, false).note : wait ? 'Scroll the plan to its end first' : '';
  };
  const gates = [];
  for (const c of m.choices) {
    const tier = M.confirmTier(prompt, c.id);
    const row = el('div', undefined, 'ws-choice-row');
    const b = el('button', c.digit + '  ' + c.label, 'btn ws-choice');
    b.type = 'button';
    let box = null;
    if (c.text || tier.needsText) {
      box = el('textarea'); box.rows = 2; box.placeholder = c.text ? 'Your note' : 'Text to send';
      box.value = d.text[c.id] || '';
      box.oninput = () => { d.text[c.id] = box.value; };
      box.onkeydown = (e) => { if (e.key === 'Enter' && !e.shiftKey) { e.preventDefault(); b.click(); } };
      b.textContent = c.digit + '  ' + c.label + ' — Send';
    }
    b.onclick = () => chooseAnswer(prompt, node, card, c, box ? box.value : undefined);
    gate(b, tier);
    gates.push([b, tier]);
    row.append(...(box ? [b, box] : [b]));
    wrap.append(row);
  }
  if (planBox) {
    const check = () => {
      if (M.atScrollEnd({connected: planBox.isConnected, clientHeight: planBox.clientHeight, scrollTop: planBox.scrollTop, scrollHeight: planBox.scrollHeight})) {
        scrolledEnd.add(prompt.id);
        gates.forEach(([b, t]) => gate(b, t));
      }
    };
    planBox.addEventListener('scroll', check);
    setTimeout(check, 0);  // a short plan has nothing to scroll
    if (window.ResizeObserver) new ResizeObserver(check).observe(planBox);  // laid out later (hidden pane)
  }
  return wrap;
}

export function renderCard(prompt, node) {
  const m = M.cardModel(prompt);
  const card = el('section', undefined, 'ws-card');
  card.dataset.type = m.type;
  card.dataset.promptId = m.id;
  const locked = lockedFor(node);
  if (locked) card.dataset.locked = '';
  const head = el('div', undefined, 'ws-card-head');
  const paused = locked && 'paused: typing in another view';  // on the meta line, not a row of its own
  head.append(el('strong', m.title), el('span', [node && (node.title || node.name), m.agent, M.ago(prompt.created_at, Date.now() / 1000), paused].filter(Boolean).join(' · '), 'muted'));
  card.append(head);
  if (m.context) {
    const d = el('details', undefined, 'ws-why');
    d.append(el('summary', 'Why it’s asking'), el('div', m.context));
    card.append(d);
  }
  let planBox = null;
  if (m.plan !== undefined) {
    planBox = el('div', undefined, 'ws-plan');
    planBox.append(renderMarkdown(m.plan));
    card.append(planBox);
    // On a phone the plan opens full screen (same nodes, so the scroll gate keeps working).
    const review = el('button', 'Review plan ›', 'btn ws-review');
    review.type = 'button';
    review.onclick = () => { reviewId = m.id; card.dataset.full = '1'; planBox.scrollTop = 0; };
    const close = el('button', '✕ Close plan', 'btn ws-review-close');
    close.type = 'button';
    close.onclick = () => { reviewId = null; delete card.dataset.full; };
    head.append(close);
    if (reviewId === m.id) card.dataset.full = '1';
    card.insertBefore(review, planBox);
  }
  if (m.command !== undefined) {
    if (m.summary) card.append(el('div', m.summary));
    card.append(el('pre', m.command, 'ws-command'));
  }
  if (m.questions) card.append(questionSteps(prompt, node, m.questions, card));
  if (m.choices) card.append(choiceButtons(prompt, node, m, card, planBox));
  return card;
}

// One card per prompt id: a step per question, then a Review step that submits all answers at once.
// A lone single-select question answers on tap, like the digit in the terminal.
function questionSteps(prompt, node, questions, card) {
  const box = el('div');
  const d = draftOf(prompt.id);
  const locked = lockedFor(node);
  const lone = questions.length === 1 && !questions[0].multi;
  const picksFor = () => questions.map((q, i) => d.picks[i]);
  const complete = () => questions.every((q, i) => {
    const p = d.picks[i];
    return q.multi ? Array.isArray(p) && p.length : p && (typeof p === 'string' || String(p.text || '').trim());
  });
  const label = (q, i) => { const p = d.picks[i]; return p === undefined ? '—' : Array.isArray(p) ? p.join(', ') : typeof p === 'string' ? p : p.text; };
  const submit = () => submitAnswer(prompt, node, M.questionBody(questions, picksFor()), card);
  const body = el('div');
  const steps = el('div', undefined, 'ws-steps');
  const show = () => {
    [...steps.children].forEach((b, i) => b.classList.toggle('active', !d.review && i === d.active));
    const out = document.createDocumentFragment();
    if (d.review) {
      out.append(el('div', 'Review your answers', 'ws-q'));
      questions.forEach((q, i) => out.append(el('div', (q.header || q.question) + ': ' + label(q, i))));
      const go = action('Submit answers', submit);
      go.disabled = locked || !complete();
      out.append(go);
      body.replaceChildren(out);
      return;
    }
    const q = questions[d.active], i = d.active;
    const advance = () => {
      if (d.active < questions.length - 1) d.active++; else d.review = true;
      show();
    };
    out.append(el('div', q.question, 'ws-q'));
    for (const o of q.options) {
      const row = el('button', undefined, 'ws-option');
      row.type = 'button';
      row.disabled = locked;
      const on = q.multi ? (d.picks[i] || []).includes(o.label) : d.picks[i] === o.label;
      row.setAttribute('aria-pressed', on ? 'true' : 'false');
      row.append(el('span', (q.multi ? (on ? '☑ ' : '☐ ') : '') + o.digit, 'ws-digit'), el('span', o.label, 'ws-label'));
      if (o.description) row.append(el('span', o.description, 'muted ws-desc'));
      row.onclick = () => {
        if (q.multi) {
          const cur = new Set(d.picks[i] || []);
          if (cur.has(o.label)) cur.delete(o.label); else cur.add(o.label);
          d.picks[i] = [...cur];
          show();
        } else {
          d.picks[i] = o.label;
          if (lone) submit(); else advance();
        }
      };
      out.append(row);
    }
    if (!q.multi) {
      const free = el('div', undefined, 'ws-free');
      const ta = el('textarea'); ta.rows = 2; ta.placeholder = 'Type something'; ta.disabled = locked;
      ta.value = (d.picks[i] && d.picks[i].text) || '';
      const send = () => {
        if (!ta.value.trim()) return;
        d.picks[i] = {text: ta.value};
        if (lone) submit(); else advance();
      };
      ta.oninput = () => { if (d.picks[i] && typeof d.picks[i] === 'object') d.picks[i] = {text: ta.value}; };
      ta.onkeydown = (e) => { if (e.key === 'Enter' && !e.shiftKey) { e.preventDefault(); send(); } };
      free.append(el('span', String(q.options.length + 1), 'ws-digit'), ta, action('Send', send));
      free.lastChild.disabled = locked;
      out.append(free);
    } else {
      const next = action(d.active < questions.length - 1 ? 'Next' : (lone ? 'Submit' : 'Review'), () => (lone ? submit() : advance()));
      next.disabled = locked || !(d.picks[i] || []).length;
      out.append(next);
    }
    body.replaceChildren(out);
  };
  if (questions.length > 1) {
    questions.forEach((q, i) => {
      const b = el('button', q.header || 'Question ' + (i + 1), 'btn');
      b.type = 'button';
      b.onclick = () => { d.active = i; d.review = false; show(); };
      steps.append(b);
    });
    const rv = action('Review', () => { d.review = true; show(); });
    steps.append(rv);
    box.append(steps);
  }
  box.append(body);
  if (questions.length) show();
  return box;
}
