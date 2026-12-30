// The app's startup setting for the whole page: the window reads it at launch, General changes it.
import {core} from '../overview/core.js';
import {createStore} from './store.js';

export const startup = createStore({core, defaults: {openOn: 'overview'}, what: 'The startup setting'});
