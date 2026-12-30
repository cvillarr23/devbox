// The sections of the Settings page. Each ticket adds its section as one module and one entry here.
import {GatewaysSection} from './gateways-section.js';
import {TerminalSection} from './terminal-section.js';

export const sections = [
  {id: 'terminal', title: 'Terminal', Section: TerminalSection},
  {id: 'gateways', title: 'Gateways', Section: GatewaysSection},
];
