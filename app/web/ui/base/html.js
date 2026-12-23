// htm bound to Preact: templates are html`<${Row} title=${t}/>`, escaped by default, no build step.
import {h} from 'preact';
import htm from 'htm';

export const html = htm.bind(h);

// Class names from a list, dropping falsy entries: cx('dx-btn', primary && 'primary').
export const cx = (...names) => names.filter(Boolean).join(' ');
