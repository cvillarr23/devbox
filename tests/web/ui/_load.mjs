// Lets node load the dashboard's ES modules as the browser does: bare specifiers resolve through
// app/web/ui/importmap.json, and /static/ is app/web.
// Import this first, then import components dynamically, since static imports resolve earlier.
import {registerHooks} from 'node:module';
import {readFileSync} from 'node:fs';
import {fileURLToPath, pathToFileURL} from 'node:url';

export const WEB = fileURLToPath(new URL('../../../app/web/', import.meta.url));
const {imports} = JSON.parse(readFileSync(WEB + 'ui/importmap.json', 'utf8'));

// The import map's /static/<path> URLs as file URLs under app/web.
const fileFor = (url) => pathToFileURL(WEB + url.replace(/^\/static\//, '')).href;

registerHooks({
  resolve(specifier, context, next) {
    if (Object.hasOwn(imports, specifier))
      return {url: fileFor(imports[specifier]), format: 'module', shortCircuit: true};
    if (specifier.startsWith('/static/')) return {url: fileFor(specifier), format: 'module', shortCircuit: true};
    return next(specifier, context);
  },
  load(url, context, next) {
    // app/web has no package.json saying "type": "module", so mark its .js files as ES modules.
    if (url.startsWith(pathToFileURL(WEB).href) && new URL(url).pathname.endsWith('.js'))
      return {...next(url, {...context, format: 'module'}), format: 'module'};
    return next(url, context);
  },
});

// The gateway puts the theme manifest in the page; here it comes from the file.
globalThis.devboxThemes = JSON.parse(readFileSync(WEB + 'ui/theme/themes/themes.json', 'utf8')).themes;

// Server rendering skips error boundaries unless asked; the registry's fallback relies on one.
(await import('preact')).options.errorBoundaries = true;

export const ui = (path) => import(pathToFileURL(WEB + 'ui/' + path).href);
export const vendor = (path) => import(pathToFileURL(WEB + 'vendor/' + path).href);
