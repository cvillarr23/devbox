// Loads the bundled widget scripts, which register themselves with `devbox.registerWidget`.
import {BUNDLED} from './bundled.mjs';

let loading = null;

async function load() {
  const widgets = [];
  window.devbox.registerWidget = (widget) => widgets.push(widget);
  await Promise.all(BUNDLED.map((file) => import(`/static/widgets/${file}`)));
  return widgets;
}

/** Resolves to the widgets, loaded once. */
export function bundledWidgets() {
  loading ??= load();
  return loading;
}
