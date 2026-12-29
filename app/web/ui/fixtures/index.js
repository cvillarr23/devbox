// Every component's fixture states, in catalog order. The catalog, the snapshot tests and the CI
// screenshots all use this one list, so a state the catalog shows is a state the tests render.
import {button, badge, pr, progress, icons} from './basics.js';
import {chip, row, section} from './lists.js';
import {card, states, topbar, menu, overlay, cmd, sessionActions} from './containers.js';
import {fields, select, markdown} from './forms.js';
import {registry, legacy} from './extend.js';
import {activity} from './activity.js';
import {notes} from './notes.js';
import {ports} from './ports.js';
import {needs} from './needs.js';
import {git} from './git.js';
import {files} from './files.js';
import {board} from './board.js';
import {graph} from './graph.js';
import {rail, tabbar} from './rail.js';
import {promptCard, thread} from './prompts.js';
import {workspace, splitter} from './workspace.js';
import {links, externalLinks} from './terminal.js';
import {report, updateBanner} from './app.js';
import {adoptPicker, membershipRequests} from './membership.js';
import {stat, bars} from './stats.js';
import {settingsShell, serviceList, sortable} from './settings.js';
import {tip, attentionReason, stepTrack, lifecycleStrip, levelHeader} from './attention.js';

export const FIXTURES = {
  topbar,
  button,
  badge,
  pr,
  progress,
  stat,
  bars,
  tip,
  attentionReason,
  stepTrack,
  lifecycleStrip,
  levelHeader,
  chip,
  row,
  section,
  rail,
  tabbar,
  workspace,
  splitter,
  links,
  externalLinks,
  promptCard,
  thread,
  activity,
  notes,
  ports,
  needs,
  files,
  git,
  board,
  card,
  graph,
  states,
  fields,
  select,
  settingsShell,
  serviceList,
  sortable,
  menu,
  sessionActions,
  adoptPicker,
  membershipRequests,
  report,
  updateBanner,
  overlay,
  cmd,
  markdown,
  icons,
  registry,
  legacy,
};
