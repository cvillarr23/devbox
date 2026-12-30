// What the panel runs and what it leaves out. No DOM, so node tests cover it.
import {BUNDLED} from './bundled.mjs';

const widgetName = (script) => script.replace(/^\d+-/, '').replace(/\.js$/, '');

/** The widgets of the gateway that the app doesn't show, by name. */
export const notShown = (scripts) => scripts.filter((script) => !BUNDLED.includes(script)).map(widgetName);

/** The address a link may be copied as, or null. */
export function copyable(href) {
  return /^https?:\/\//i.test(href || '') ? href : null;
}

/** Settings opens over the panes, which count as showing underneath, so it is asked for too. */
export const panelShown = ({showingPanes, settingsSection, settings}) =>
  showingPanes && settingsSection === null && !!settings?.show;
