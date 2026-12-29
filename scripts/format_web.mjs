#!/usr/bin/env node
// Formats the JavaScript and CSS of the dashboard (app/web, tests/web) and the desktop app with Prettier.
//
// Usage: node scripts/format_web.mjs --check | --write [FILE...]   (default: every tracked or new file)
//
// Prettier treats a line break in an html`...` template as a space, but htm drops whitespace that holds
// one, so breaking a line at `text <b>` loses a visible space, and joining two lines adds one. This script parses each template with the
// dashboard's own htm before and after, and leaves a file alone when one would change.
import {execFileSync} from 'node:child_process';
import {readFile, writeFile} from 'node:fs/promises';
import {dirname, relative, resolve} from 'node:path';
import {fileURLToPath, pathToFileURL} from 'node:url';

const ROOT = resolve(dirname(fileURLToPath(import.meta.url)), '..');
const HTM = resolve(ROOT, 'app/web/vendor/preact/htm.module.js');
const FOLDERS = ['app/web', 'tests/web', 'desktop/app/ui', 'desktop/scripts'];
const JAVASCRIPT = /\.[cm]?js$/;
const ADVICE = [
  "To fix a refused template, then format again:",
  "- write a space that shows beside a tag or ${...} as ${' '}",
  '- write two ${...} on neighbouring lines, with no space between them, as ${...}${...}',
  "- write several spaces in a row as ${'  '}",
  '- write HTML attribute names in lower case',
].join('\n');
const FORMATTED = /\.([cm]?js|css)$/;

/** The dashboard's htm. Read as text: no package.json marks app/web's .js files as modules, and node warns. */
async function loadHtm() {
  const source = await readFile(HTM, 'utf8');
  return (await import('data:text/javascript,' + encodeURIComponent(source))).default;
}

const htm = await loadHtm();

const isTemplate = (node) => node.type === 'TaggedTemplateExpression' && node.tag.name === 'html';
const isNode = (value) => value !== null && typeof value === 'object' && typeof value.type === 'string';
const children = (node) => Object.values(node).flat().filter(isNode);
const element = (type, props, ...content) => ({type, props, content});
const collapsed = (value) => (typeof value === 'string' ? value.replace(/[ \t]*[\r\n][ \t\r\n]*/g, ' ') : value);

/** A template's tree with its wrapped text on one line: a line break inside text shows as a space. */
function oneLine(tree) {
  if (Array.isArray(tree)) return tree.map(oneLine);
  if (tree && tree.content) return {...tree, content: tree.content.map(oneLine)};
  return collapsed(tree);
}

/** What htm makes of a template, as text. Each ${...} is its position, so only the markup counts. */
function meaning({quasi}) {
  const strings = quasi.quasis.map((part) => part.value.cooked);
  const slots = quasi.expressions.map((_, index) => ({slot: index}));
  return JSON.stringify(oneLine(htm.call(element, strings, ...slots)));
}

/** Every html template under NODE in source order, nested ones after the one that holds them. */
function templates(node) {
  const own = isTemplate(node) ? [{line: node.loc.start.line, meaning: meaning(node)}] : [];
  return [...own, ...children(node).flatMap(templates)];
}

/** The first lines, in BEFORE, of the templates that AFTER changes. */
function changedTemplates(parse, before, after) {
  const old = templates(parse(before));
  const now = templates(parse(after));
  const changed = old.filter((template, index) => template.meaning !== now[index]?.meaning);
  return [...new Set(changed.map((template) => template.line))];
}

/** Prettier and the parser it formats JavaScript with, or an error that says how to install them. */
async function loadPrettier() {
  try {
    const prettier = await import('prettier');
    const babel = await import('prettier/plugins/babel');
    return {prettier, parse: (source) => babel.parsers.babel.parse(source, {}).program};
  } catch (error) {
    if (error.code !== 'ERR_MODULE_NOT_FOUND') throw error;
    throw new Error('Prettier is not installed: run `npm ci` in the repository first');
  }
}

/** The files git tracks or would add, without the ones deleted from the working tree. */
function repositoryFiles() {
  const list = (...options) =>
    execFileSync('git', ['ls-files', '-z', ...options, '--', ...FOLDERS], {cwd: ROOT, encoding: 'utf8'}).split('\0');
  const deleted = new Set(list('--deleted'));
  return list('--cached', '--others', '--exclude-standard').filter((file) => FORMATTED.test(file) && !deleted.has(file));
}

/** Whether .prettierignore leaves PATH out. It covers this repository only. */
async function isIgnored(prettier, path) {
  if (relative(ROOT, path).startsWith('..')) return false;
  return (await prettier.getFileInfo(path, {ignorePath: resolve(ROOT, '.prettierignore')})).ignored;
}

/** One file's result: `same`, `unformatted` with its new text, or `refused` with the lines to fix. */
async function examine({prettier, parse}, path) {
  if (await isIgnored(prettier, path)) return {state: 'same'};
  const source = await readFile(path, 'utf8');
  const config = await prettier.resolveConfig(path, {config: resolve(ROOT, '.prettierrc.json')});
  const output = await prettier.format(source, {...config, filepath: path});
  if (output === source) return {state: 'same'};
  const lines = JAVASCRIPT.test(path) ? changedTemplates(parse, source, output) : [];
  return lines.length ? {state: 'refused', lines} : {state: 'unformatted', output};
}

function reportRefused(name, lines) {
  for (const line of lines) console.error(`${name}:${line}: formatting would change what this template renders`);
}

/** Formats or checks FILES and returns the exit code. */
async function run(mode, files) {
  const tools = await loadPrettier();
  const paths = files.length ? files.map((file) => resolve(file)) : repositoryFiles().map((file) => resolve(ROOT, file));
  let refused = 0;
  let unformatted = 0;
  for (const path of paths) {
    const name = relative(process.cwd(), path);
    const result = await examine(tools, path);
    if (result.state === 'refused') {
      refused += 1;
      reportRefused(name, result.lines);
    }
    if (result.state === 'unformatted') {
      unformatted += 1;
      if (mode === '--write') await writeFile(path, result.output);
      console.log(`${name}: ${mode === '--write' ? 'formatted' : 'not formatted'}`);
    }
  }
  if (refused) console.error(ADVICE);
  if (unformatted && mode === '--check') console.error('Run `node scripts/format_web.mjs --write`.');
  return refused || (unformatted && mode === '--check') ? 1 : 0;
}

async function main([mode, ...files]) {
  if (mode !== '--check' && mode !== '--write') {
    console.error('Usage: node scripts/format_web.mjs --check | --write [FILE...]');
    return 2;
  }
  try {
    return await run(mode, files);
  } catch (error) {
    console.error(error.message);
    return 1;
  }
}

export {changedTemplates, loadPrettier};

if (process.argv[1] && import.meta.url === pathToFileURL(resolve(process.argv[1])).href) {
  process.exitCode = await main(process.argv.slice(2));
}
