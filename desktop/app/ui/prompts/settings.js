// Whether prompts show as cards above their terminal, for the whole page. General changes it.
import {createStore} from '../settings/store.js';
import {core} from './core.js';

export const promptSettings = createStore({core, defaults: {showCards: true}, what: 'The prompt setting'});
