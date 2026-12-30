#!/usr/bin/env node
// Fills desktop/app/dist with the app's page and the parts of the dashboard it draws with, laid out so
// the dashboard's absolute /static/ paths work unchanged. The gateway makes the import map, /themes.css
// and /page-config.js when it serves a page; here they are made once, at build time. There is no bundler.
import {cp, mkdir, readFile, rm, writeFile} from 'node:fs/promises';
import {basename, dirname, join, resolve, sep} from 'node:path';
import {fileURLToPath, pathToFileURL} from 'node:url';
import {BUNDLED} from '../app/ui/widgets/bundled.mjs';

const ROOT = resolve(dirname(fileURLToPath(import.meta.url)), '../..');
const PAGE = join(ROOT, 'desktop/app/ui');
const DIST = join(ROOT, 'desktop/app/dist');
const WEB = join(ROOT, 'app/web');
const UI = join(WEB, 'ui');
const VENDOR = join(ROOT, 'app/web/vendor');
const THEMES = join(UI, 'theme/themes');
// dagre is named by the import map; the icons in ui/ are drawn from Lucide, so its licence ships too.
const VENDORED = ['preact', 'fonts', 'dagre', 'lucide'];
// xterm.js comes from npm, because only the app draws terminals itself.
const XTERM = join(ROOT, 'desktop/node_modules/@xterm');
const XTERM_FILES = [
  'xterm/lib/xterm.mjs',
  'xterm/css/xterm.css',
  'addon-unicode11/lib/addon-unicode11.mjs',
  'addon-webgl/lib/addon-webgl.mjs',
];
const XTERM_PACKAGES = ['xterm', 'addon-unicode11', 'addon-webgl'];
// noVNC draws the gateway's browser. Its modules import each other by path, so they keep their folders.
const NOVNC = join(ROOT, 'desktop/node_modules/@novnc/novnc');
const NOVNC_LICENCES = ['LICENSE.MPL-2.0', 'LICENSE.BSD-2-Clause', 'LICENSE.BSD-3-Clause'].map(
  (name) => `docs/${name}`,
);
const NOVNC_PARTS = ['core', 'vendor', 'LICENSE.txt', 'AUTHORS', ...NOVNC_LICENCES];
const IMPORT_MAP_MARKER = '<!--devbox-importmap-->';

async function copyPage(dist) {
  await cp(PAGE, dist, {recursive: true});
  await insertImportMap(join(dist, 'index.html'));
}

async function insertImportMap(file) {
  const map = (await readFile(join(UI, 'importmap.json'), 'utf8')).trim();
  const html = await readFile(file, 'utf8');
  await writeFile(
    file,
    html.replace(IMPORT_MAP_MARKER, () => `<script type="importmap">${map}</script>`),
  );
}

async function copyDashboard(dist) {
  const fixtures = join(UI, 'fixtures');
  const shipped = (source) => source !== fixtures && !source.startsWith(fixtures + sep);
  await cp(UI, join(dist, 'static/ui'), {recursive: true, filter: shipped});
  for (const name of VENDORED) await cp(join(VENDOR, name), join(dist, 'static/vendor', name), {recursive: true});
  await copyWidgets(dist);
}

/** The widgets panel's: the dashboard's widget slot and the widgets the app runs, never one from a gateway. */
async function copyWidgets(dist) {
  for (const file of ['pages/widget-host.js', ...BUNDLED.map((name) => `widgets/${name}`)])
    await cp(join(WEB, file), join(dist, 'static', file));
}

/** The files side by side, each package's licence under the package's name. */
async function copyXterm(dist) {
  const target = join(dist, 'static/vendor/xterm');
  for (const file of XTERM_FILES) await cp(join(XTERM, file), join(target, basename(file)));
  for (const name of XTERM_PACKAGES) await cp(join(XTERM, name, 'LICENSE'), join(target, `LICENSE-${name}`));
}

async function copyNovnc(dist) {
  for (const part of NOVNC_PARTS)
    await cp(join(NOVNC, part), join(dist, 'static/vendor/novnc', part), {recursive: true});
}

async function readThemes() {
  return JSON.parse(await readFile(join(THEMES, 'themes.json'), 'utf8')).themes;
}

/** One theme's stylesheet under its id, as the gateway joins them. */
async function themeCss({id, file}) {
  return `/* ${id} */\n${await readFile(join(THEMES, file), 'utf8')}`;
}

async function writeThemes(dist) {
  const themes = await readThemes();
  const sheets = await Promise.all(themes.filter((theme) => theme.file).map(themeCss));
  await writeFile(join(dist, 'themes.css'), sheets.join('\n'));
  const config = `window.devboxThemes = ${JSON.stringify(themes)};\nwindow.devboxAppearance = {};\n`;
  await writeFile(join(dist, 'page-config.js'), config);
}

/** Empties DIST and fills it again. */
export async function buildUi(dist = DIST) {
  await rm(dist, {recursive: true, force: true});
  await mkdir(dist, {recursive: true});
  await copyPage(dist);
  await copyDashboard(dist);
  await copyXterm(dist);
  await copyNovnc(dist);
  await writeThemes(dist);
}

if (process.argv[1] && import.meta.url === pathToFileURL(resolve(process.argv[1])).href) await buildUi();
