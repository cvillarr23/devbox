import {test} from 'node:test';
import assert from 'node:assert/strict';
import {readdirSync, readFileSync} from 'node:fs';
import {pathToFileURL} from 'node:url';
import {WEB, ui} from '../ui/_load.mjs';

// A name imported from 'devbox/ui' that the barrel doesn't export is a link-time SyntaxError, which
// rejects the whole dynamic import and leaves the page without its workspace.
const barrel = await ui('index.js');

function* sources(dir) {
  for (const entry of readdirSync(dir, {withFileTypes: true})) {
    if (entry.isDirectory() && entry.name !== 'vendor') yield* sources(dir + entry.name + '/');
    else if (entry.name.endsWith('.js')) yield dir + entry.name;
  }
}

const importedNames = (source) =>
  [...source.matchAll(/import\s*\{([^}]*)\}\s*from\s*'devbox\/ui'/g)].flatMap(([, names]) =>
    names
      .split(',')
      .map((n) => n.trim().split(/\s+as\s+/)[0])
      .filter(Boolean),
  );

test('every name the dashboard imports from devbox/ui is exported by the barrel', () => {
  const missing = [];
  for (const file of sources(WEB)) {
    for (const name of importedNames(readFileSync(file, 'utf8'))) {
      if (!(name in barrel)) missing.push(`${file.slice(WEB.length)}: ${name}`);
    }
  }
  assert.deepEqual(missing, []);
});

test('the PM workspace module links', async () => {
  // Evaluating it registers window listeners at load; linking is what this checks.
  globalThis.addEventListener ??= () => {};
  globalThis.document ??= {addEventListener() {}};
  globalThis.window ??= globalThis;
  await import(pathToFileURL(WEB + 'pm-workspace/index.js').href);
});
