// The model badge on the session card: one per card, named in full for a tooltip and a screen reader.
import {test} from 'node:test';
import assert from 'node:assert/strict';
import {ui, vendor} from '../_load.mjs';

const {render} = await vendor('preact/render-to-string.module.js');
const {h} = await import('preact');
const {SessionCard} = await ui('containers/card.js');

const model = {id: 'z-ai/glm-5.3', short: 'glm-5.3', via: 'Acme'};
const attention = {level: 'check', reason: 'idle', steps: [], since: 0, rev: 0};
const card = (extra) => render(h(SessionCard, {session: {name: 'a', state: 'idle', ...extra}}));
const count = (html, text) => html.split(text).length - 1;

for (const [name, extra] of [
  ['plain', {}],
  ['attention', {attention}],
]) {
  test(`the ${name} card names the model once, beside a provider session's usage`, () => {
    const html = card({...extra, model, provider: {label: 'Acme', model: model.id, usage: '92k / 1M'}});
    assert.match(html, /aria-label="z-ai\/glm-5\.3 on Acme"/);
    assert.match(html, /title="z-ai\/glm-5\.3 on Acme"/);
    assert.equal(count(html, '>glm-5.3<'), 1);
    assert.match(html, /92k \/ 1M/);
    assert.doesNotMatch(html, /Acme · /);
  });

  test(`the ${name} card with no known model has no badge and keeps the usage`, () => {
    const html = card({...extra, usage: '92k / 258k'});
    assert.match(html, /92k \/ 258k/);
    assert.doesNotMatch(html, / on |class="foot prov"><span class="dx-badge/);
  });
}

test("the board's PM card names its effort's model", async () => {
  const {Effort} = await ui('widgets/board/board.js');
  const effort = {session: 'pm', priority: 1, prs: [], workers: [], waits_on: [], needs_open: 0, prompts: 0};
  const shown = (model) => render(h(Effort, {effort: {...effort, model}, at: 0, last: true}));
  assert.match(shown({id: 'claude-opus-5-5', via: 'Claude plan'}), /aria-label="claude-opus-5-5 on Claude plan"/);
  assert.doesNotMatch(shown(null), /foot prov/);
});
