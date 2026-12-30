// The desktop app's settings page: its section list and what it says about settings it couldn't read.
// The Rust core has its own tests.
import assert from 'node:assert/strict';
import test from 'node:test';
import {vendor} from '../ui/_load.mjs';

const load = (name) => import(new URL(`../../../desktop/app/ui/settings/${name}`, import.meta.url).href);
const {html} = await import('devbox/ui');
const {render} = await vendor('preact/render-to-string.module.js');
const {sections} = await load('sections.js');
const {unreadableNotes} = await load('problems.js');
const {SettingsPage} = await load('settings-page.js');
const {TerminalSection} = await load('terminal-section.js');
const {GeneralSection} = await load('general-section.js');
const settle = () => new Promise((resolve) => setTimeout(resolve));

function stubCore() {
  const saves = [];
  const startupSaves = [];
  let finishLoad;
  let failLoad;
  let finishStartupLoad;
  let failStartupLoad;
  let startupSaveError = null;
  let finishPromptLoad;
  const promptSaves = [];
  globalThis.window = {
    __TAURI__: {
      core: {
        invoke(name, args) {
          if (name === 'terminal_settings')
            return new Promise((resolve, reject) => {
              finishLoad = resolve;
              failLoad = reject;
            });
          if (name === 'terminal_settings_save') {
            saves.push(args.settings);
            return Promise.resolve({settings: args.settings, unreadable: {file: false, keys: []}});
          }
          if (name === 'prompt_settings') return new Promise((resolve) => (finishPromptLoad = resolve));
          if (name === 'prompt_settings_save') {
            promptSaves.push(args.settings);
            return Promise.resolve({settings: args.settings, unreadable: {file: false, keys: []}});
          }
          if (name === 'startup_settings')
            return new Promise((resolve, reject) => {
              finishStartupLoad = resolve;
              failStartupLoad = reject;
            });
          if (name === 'startup_settings_save') {
            if (startupSaveError) return Promise.reject(startupSaveError);
            startupSaves.push(args.settings);
            return Promise.resolve({settings: args.settings, unreadable: {file: false, keys: []}});
          }
        },
      },
    },
  };
  return {
    saves,
    startupSaves,
    promptSaves,
    finishPromptLoad: (answer) => finishPromptLoad(answer),
    finishLoad: (answer) => finishLoad(answer),
    failLoad: (error) => failLoad(error),
    finishStartupLoad: (answer) => finishStartupLoad(answer),
    failStartupLoad: (error) => failStartupLoad(error),
    failStartupSave: (error) => (startupSaveError = error),
    restore: () => delete globalThis.window,
  };
}

const freshSettings = async (tag) => {
  const path = new URL('../../../desktop/app/ui/terminal/settings.js', import.meta.url).href;
  return (await import(`${path}?${tag}`)).settings;
};

const freshStartup = async (tag) => {
  const path = new URL('../../../desktop/app/ui/settings/startup.js', import.meta.url).href;
  return (await import(`${path}?${tag}`)).startup;
};

test('the settings sections are a list of unique ids, each with a title and a module', () => {
  const ids = sections.map((section) => section.id);
  assert.ok(ids.includes('general'));
  assert.ok(ids.includes('terminal'));
  assert.ok(ids.includes('gateways'));
  assert.equal(ids[0], 'general');
  assert.equal(new Set(ids).size, ids.length);
  for (const section of sections) {
    assert.equal(typeof section.title, 'string');
    assert.ok(section.title.length > 0);
    assert.equal(typeof section.Section, 'function');
  }
});

test('an unreadable key is named, and a whole broken file has its own note', () => {
  const file = unreadableNotes({file: true, keys: []});
  assert.equal(file.length, 1);
  assert.match(file[0].text, /file couldn’t be read/);
  assert.match(file[0].text, /defaults/);
  const keys = unreadableNotes({file: false, keys: ['terminal.font_size', 'terminal.option_as_meta']});
  assert.equal(keys.length, 2);
  assert.match(keys[0].text, /terminal\.font_size/);
  assert.match(keys[0].text, /Font size/);
  assert.match(keys[1].text, /terminal\.option_as_meta/);
  assert.match(keys[1].text, /Option as Meta/);
  const startup = unreadableNotes({file: false, keys: ['startup.open_on']});
  assert.match(startup[0].text, /Open the app on/);
  const cards = unreadableNotes({file: false, keys: ['prompts.show_cards']});
  assert.match(cards[0].text, /Answer prompts on cards/);
});

test('a readable file with usable values has nothing to say', () => {
  assert.deepEqual(unreadableNotes({file: false, keys: []}), []);
});

test('the terminal section shows the three fields and the font size range', () => {
  const out = render(html`
    <${TerminalSection} />
  `);
  assert.match(out, /for="terminal-font"/);
  assert.match(out, /for="terminal-font-size"/);
  assert.match(out, /for="terminal-option"/);
  assert.match(out, /id="terminal-font-size"[^>]*type="number"|type="number"[^>]*id="terminal-font-size"/);
  assert.match(out, /min="6"/);
  assert.match(out, /max="40"/);
  assert.match(out, /role="switch"/);
});

test('the settings page lists its sections and shows the picked one', () => {
  const overview = {gateways: [], problem: null};
  const page = (section) =>
    render(html`
      <${SettingsPage}
        section=${section}
        onSection=${() => {}}
        onClose=${() => {}}
        overview=${overview}
        onOpenGateway=${() => {}}
      />
    `);
  const terminal = page('terminal');
  assert.match(terminal, /aria-label="Settings sections"/);
  assert.match(terminal, /aria-current="page"/);
  assert.match(terminal, /for="terminal-font"/);
  assert.doesNotMatch(terminal, /Add gateway/);
  const gateways = page('gateways');
  assert.match(gateways, /Add gateway/);
  assert.doesNotMatch(gateways, /for="terminal-font"/);
});

test('the settings store keeps the core’s answer and clears its warnings after a save', async () => {
  const core = stubCore();
  try {
    const settings = await freshSettings('answer');
    const loading = settings.load();
    core.finishLoad({
      settings: {fontFamily: 'Menlo', fontSize: 18, optionAsMeta: true},
      unreadable: {file: true, keys: ['terminal.font_size']},
    });
    await loading;
    assert.deepEqual(settings.get(), {fontFamily: 'Menlo', fontSize: 18, optionAsMeta: true});
    assert.deepEqual(settings.problems(), {file: true, keys: ['terminal.font_size']});
    let error = 'not saved yet';
    settings.change({fontSize: 20}, (failed) => (error = failed));
    await settle();
    assert.equal(error, null);
    assert.deepEqual(core.saves.at(-1), {fontFamily: 'Menlo', fontSize: 20, optionAsMeta: true});
    assert.deepEqual(settings.problems(), {file: false, keys: []});
  } finally {
    core.restore();
  }
});

test('a change made before the read finishes is applied over the saved settings and saved', async () => {
  const core = stubCore();
  try {
    const settings = await freshSettings('race');
    const loading = settings.load();
    let error = 'not saved yet';
    settings.change({fontSize: 20}, (failed) => (error = failed));
    core.finishLoad({
      settings: {fontFamily: 'Menlo', fontSize: 11, optionAsMeta: true},
      unreadable: {file: true, keys: []},
    });
    await loading;
    await settle();
    const expected = {fontFamily: 'Menlo', fontSize: 20, optionAsMeta: true};
    assert.deepEqual(settings.get(), expected);
    assert.deepEqual(core.saves, [expected]);
    assert.equal(error, null);
    assert.deepEqual(settings.problems(), {file: false, keys: []});
  } finally {
    core.restore();
  }
});

test('a change made before a failed read saves over the defaults', async (t) => {
  t.mock.method(console, 'error', () => {});
  const core = stubCore();
  try {
    const settings = await freshSettings('race-failed');
    const loading = settings.load();
    let error = 'not saved yet';
    settings.change({fontSize: 20}, (failed) => (error = failed));
    core.failLoad(new Error('core down'));
    await loading;
    await settle();
    const expected = {fontFamily: '', fontSize: 20, optionAsMeta: false};
    assert.deepEqual(settings.get(), expected);
    assert.deepEqual(core.saves, [expected]);
    assert.equal(error, null);
  } finally {
    core.restore();
  }
});

test('the general section picks what the app opens on', () => {
  const out = render(html`
    <${GeneralSection} />
  `);
  assert.match(out, /for="general-open-on"/);
  assert.match(out, /Open the app on/);
  assert.match(out, /value="overview"/);
  assert.match(out, /value="last-session"/);
  assert.match(out, /The last layout/);
});

test('the general section has the switch for prompt cards, on until it is turned off', async () => {
  const section = () =>
    render(html`
      <${GeneralSection} />
    `);
  assert.match(section(), /for="general-prompt-cards"/);
  assert.match(section(), /<input[^>]*id="general-prompt-cards"[^>]*checked/);
  const core = stubCore();
  try {
    const path = new URL('../../../desktop/app/ui/prompts/settings.js', import.meta.url).href;
    const {promptSettings} = await import(`${path}?switch`);
    const loading = promptSettings.load();
    core.finishPromptLoad({settings: {showCards: true}, unreadable: {file: false, keys: []}});
    await loading;
    promptSettings.change({showCards: false});
    await settle();
    assert.deepEqual(core.promptSaves, [{showCards: false}]);
  } finally {
    core.restore();
  }
});

test('the startup store loads, saves and keeps a change made before the read', async () => {
  const core = stubCore();
  try {
    const startup = await freshStartup('answer');
    const loading = startup.load();
    core.finishStartupLoad({settings: {openOn: 'last-session'}, unreadable: {file: false, keys: []}});
    await loading;
    assert.deepEqual(startup.get(), {openOn: 'last-session'});
    let error = 'not saved yet';
    startup.change({openOn: 'overview'}, (failed) => (error = failed));
    await settle();
    assert.equal(error, null);
    assert.deepEqual(core.startupSaves.at(-1), {openOn: 'overview'});

    const racing = await freshStartup('race');
    const pending = racing.load();
    racing.change({openOn: 'last-session'}, () => {});
    core.finishStartupLoad({settings: {openOn: 'overview'}, unreadable: {file: false, keys: []}});
    await pending;
    await settle();
    assert.deepEqual(core.startupSaves.at(-1), {openOn: 'last-session'});
  } finally {
    core.restore();
  }
});

test('a failed startup save keeps the chosen value and reports the error', async () => {
  const core = stubCore();
  try {
    const startup = await freshStartup('failed-save');
    const loading = startup.load();
    core.finishStartupLoad({settings: {openOn: 'overview'}, unreadable: {file: false, keys: []}});
    await loading;
    core.failStartupSave(new Error('disk full'));
    let error = null;
    startup.change({openOn: 'last-session'}, (failed) => (error = failed));
    await settle();
    assert.match(String(error), /disk full/);
    assert.deepEqual(startup.get(), {openOn: 'last-session'});
  } finally {
    core.restore();
  }
});

test('the general section can end the app, which closing the window doesn’t', () => {
  const out = render(html`
    <${GeneralSection} />
  `);
  assert.match(out, /<button[^>]*>.*Quit Devbox Desktop/s);
});
