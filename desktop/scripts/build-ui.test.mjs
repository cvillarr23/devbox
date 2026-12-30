import {test, before, after} from 'node:test';
import assert from 'node:assert/strict';
import {existsSync} from 'node:fs';
import {mkdtemp, readdir, readFile, rm, writeFile} from 'node:fs/promises';
import {tmpdir} from 'node:os';
import {dirname, extname, join, posix, relative, sep} from 'node:path';
import {buildUi} from './build-ui.mjs';
import {BUNDLED} from '../app/ui/widgets/bundled.mjs';

const TEXT = new Set(['.html', '.js', '.css', '.json']);
const STATIC_PATH = /(?<![\w\\.])\/static\/[\w./-]*[\w-]/g;
const RELATIVE_IMPORT = /(?:\bfrom|\bimport)\s*\(?\s*['"](\.{1,2}\/[^'"]+)['"]|@import\s+url\(\s*['"]([^'"]+)['"]/g;

const XTERM_LICENCES = ['xterm', 'addon-unicode11', 'addon-webgl'].map((name) => `xterm/LICENSE-${name}`);

const NOVNC_LICENCES = [
  'LICENSE.txt',
  'AUTHORS',
  'vendor/pako/LICENSE',
  'docs/LICENSE.MPL-2.0',
  'docs/LICENSE.BSD-2-Clause',
  'docs/LICENSE.BSD-3-Clause',
].map((name) => `novnc/${name}`);

let dist;

before(async () => {
  dist = await mkdtemp(join(tmpdir(), 'devbox-dist-'));
  await writeFile(join(dist, 'stale.txt'), 'left from an earlier build');
  await buildUi(dist);
});

after(() => rm(dist, {recursive: true, force: true}));

const read = (path) => readFile(join(dist, path), 'utf8');

/** Every text file in dist as [its path from dist with / separators, its text]. */
async function textFiles() {
  const entries = await readdir(dist, {recursive: true, withFileTypes: true});
  const paths = entries
    .filter((entry) => entry.isFile() && TEXT.has(extname(entry.name)))
    .map((entry) => relative(dist, join(entry.parentPath, entry.name)).split(sep).join('/'));
  return Promise.all(paths.map(async (path) => [path, await read(path)]));
}

test('empties dist first', () => {
  assert.equal(existsSync(join(dist, 'stale.txt')), false);
});

test('every /static/ path that a file names exists', async () => {
  const missing = [];
  for (const [path, text] of await textFiles())
    for (const [named] of text.matchAll(STATIC_PATH))
      if (!existsSync(join(dist, named))) missing.push(`${path}: ${named}`);
  assert.deepEqual(missing, []);
});

test('every relative import resolves inside dist', async () => {
  const missing = [];
  for (const [path, text] of await textFiles()) {
    if (path.startsWith('static/vendor/')) continue;
    for (const [, script, style] of text.matchAll(RELATIVE_IMPORT)) {
      const target = posix.join(dirname(path), script || style);
      if (target.startsWith('..') || !existsSync(join(dist, target))) missing.push(`${path}: ${script || style}`);
    }
  }
  assert.deepEqual(missing, []);
});

test('index.html carries the import map and loads in order, with no <style>', async () => {
  const html = await read('index.html');
  const order = [
    '/static/ui/theme/tokens.css',
    '/themes.css',
    '/static/ui/theme/base.css',
    '/main.css',
    '/page-config.js',
    '<script type="importmap">',
    '/static/ui/theme/boot.js',
    '/main.js',
  ].map((name) => html.indexOf(name));
  assert.ok(order.every((at) => at >= 0));
  assert.deepEqual(
    order,
    [...order].sort((a, b) => a - b),
  );
  assert.doesNotMatch(html, /<style|devbox-importmap/);
});

test('themes.css and page-config.js follow themes.json', async () => {
  const {themes} = JSON.parse(await read('static/ui/theme/themes/themes.json'));
  const css = await read('themes.css');
  const files = themes.filter((theme) => theme.file);
  const at = await Promise.all(
    files.map(async (theme) => css.indexOf(await read(`static/ui/theme/themes/${theme.file}`))),
  );
  assert.ok(at.every((position) => position >= 0));
  assert.deepEqual(
    at,
    [...at].sort((a, b) => a - b),
  );
  const config = await read('page-config.js');
  assert.equal(config, `window.devboxThemes = ${JSON.stringify(themes)};\nwindow.devboxAppearance = {};\n`);
});

test('every import of noVNC resolves inside dist', async () => {
  const missing = [];
  const files = (await textFiles()).filter(([path]) => path.startsWith('static/vendor/novnc/'));
  assert.ok(files.length > 0);
  for (const [path, text] of files)
    for (const [, script] of text.matchAll(RELATIVE_IMPORT))
      if (script && !existsSync(join(dist, posix.join(dirname(path), script)))) missing.push(`${path}: ${script}`);
  assert.deepEqual(missing, []);
});

test('the widgets panel has its slot and every widget it runs', async () => {
  for (const file of ['pages/widget-host.js', ...BUNDLED.map((name) => `widgets/${name}`)])
    assert.equal(existsSync(join(dist, 'static', file)), true, file);
  assert.deepEqual((await readdir(join(dist, 'static/widgets'))).sort(), [...BUNDLED].sort());
});

test('leaves the fixtures out and keeps the licences', () => {
  assert.equal(existsSync(join(dist, 'static/ui/fixtures')), false);
  const vendored = ['preact/LICENSE', 'fonts/OFL.txt', 'dagre/LICENSE', 'lucide/LICENSE'];
  for (const licence of [...vendored, ...XTERM_LICENCES, ...NOVNC_LICENCES])
    assert.equal(existsSync(join(dist, 'static/vendor', licence)), true, licence);
});
