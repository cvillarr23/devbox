// Every component's fixture states, in catalog order. The catalog, the snapshot tests and the CI
// screenshots all use this one list, so a state the catalog shows is a state the tests render.
import {button, badge, pr, progress, icons} from './basics.js';
import {chip, row, section} from './lists.js';
import {card, states, topbar, menu, overlay, cmd} from './containers.js';
import {fields, select, markdown} from './forms.js';
import {registry, legacy} from './extend.js';
import {activity} from './activity.js';
import {notes} from './notes.js';
import {needs} from './needs.js';
import {graph} from './graph.js';

export const FIXTURES = {topbar, button, badge, pr, progress, chip, row, section, activity, notes, needs, card, graph, states, fields, select, menu, overlay, cmd, markdown, icons, registry, legacy};
