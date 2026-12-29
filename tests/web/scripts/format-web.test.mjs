// scripts/format_web.mjs: Prettier for the dashboard, which refuses to change what a template renders.
// The tests need Prettier (`npm ci`) and skip without it.
import {test} from 'node:test';
import assert from 'node:assert/strict';
import {spawnSync} from 'node:child_process';
import {existsSync, mkdtempSync, readFileSync, rmSync, writeFileSync} from 'node:fs';
import {tmpdir} from 'node:os';
import {join} from 'node:path';
import {fileURLToPath} from 'node:url';

const ROOT = fileURLToPath(new URL('../../../', import.meta.url));
const SCRIPT = join(ROOT, 'scripts/format_web.mjs');
const skip = existsSync(join(ROOT, 'node_modules/prettier')) ? false : 'Prettier is not installed (npm ci)';

const LONG = 'x'.repeat(100);

/** Runs the script on SOURCE in a temporary file; returns its exit status, stderr and the file's text after. */
function format(t, mode, source, name = 'sample.js') {
  const dir = mkdtempSync(join(tmpdir(), 'format-web-'));
  t.after(() => rmSync(dir, {recursive: true}));
  const file = join(dir, name);
  writeFileSync(file, source);
  const {status, stderr} = spawnSync(process.execPath, [SCRIPT, mode, file], {encoding: 'utf8'});
  return {status, stderr, text: readFileSync(file, 'utf8')};
}

test('--write formats a template whose meaning stays the same', {skip}, (t) => {
  const {status, text} = format(t, '--write', `const a = html\`<div><b title="${LONG}">\${name}</b><i>two</i></div>\``);
  assert.equal(status, 0);
  assert.match(text, /<\/b>\n\s+<i>two<\/i>/);
});

test('a template that would lose a visible space is refused, and the file is left alone', {skip}, (t) => {
  const source = `const first = 1;\nconst a = html\`<p>before <b title="${LONG}">\${name}</b></p>\`\n`;
  const {status, stderr, text} = format(t, '--write', source);
  assert.equal(status, 1);
  assert.match(stderr, /sample\.js:2: formatting would change/);
  assert.equal(text, source);
});

test('the same space written as an expression is kept', {skip}, (t) => {
  const {status, text} = format(
    t,
    '--write',
    `const a = html\`<p>before\${' '}<b title="${LONG}">\${name}</b></p>\`\n`,
  );
  assert.equal(status, 0);
  assert.match(text, /before\$\{' '\}/);
});

test('--check fails on an unformatted file and does not write it', {skip}, (t) => {
  const {status, stderr, text} = format(t, '--check', 'const a = {b:1}\n');
  assert.equal(status, 1);
  assert.match(stderr, /--write/);
  assert.equal(text, 'const a = {b:1}\n');
});

test('--check passes on a formatted file', {skip}, (t) => {
  assert.equal(format(t, '--check', 'const a = {b: 1};\n').status, 0);
});

test('CSS is formatted too', {skip}, (t) => {
  assert.equal(format(t, '--write', 'a{color:red}\n', 'sample.css').text, 'a {\n  color: red;\n}\n');
});
