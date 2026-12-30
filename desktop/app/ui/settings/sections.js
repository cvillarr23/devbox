// The sections of the Settings page. Each ticket adds its section as one module and one entry here.
import {GeneralSection} from './general-section.js';
import {GatewaysSection} from './gateways-section.js';
import {NotificationsSection} from './notifications-section.js';
import {TerminalSection} from './terminal-section.js';

export const sections = [
  {id: 'general', title: 'General', Section: GeneralSection},
  {id: 'terminal', title: 'Terminal', Section: TerminalSection},
  {id: 'gateways', title: 'Gateways', Section: GatewaysSection},
  {id: 'notifications', title: 'Notifications', Section: NotificationsSection},
];
