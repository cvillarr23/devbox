// Whose links the app opens, for the whole page. General changes it.
import {createStore} from '../settings/store.js';
import {core} from './core.js';

export const linkSettings = createStore({core, defaults: {claimFor: 'panes'}, what: 'The link setting'});
