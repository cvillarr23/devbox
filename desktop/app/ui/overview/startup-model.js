// What the window shows first: the Overview, the last layout, or a wait until that can be told.
// Pure, so node tests cover it.
import {isUntouched} from '../layout/open-model.js';

/**
 * {openOn, layout} -> 'wait' | 'overview' | 'layout'. OPENON is null before the settings load, and LAYOUT
 * before the saved one is read. The layout waits for no gateway: each pane says itself how its session is.
 */
export function startupChoice({openOn, layout}) {
  if (openOn == null) return 'wait';
  if (openOn !== 'last-session') return 'overview';
  if (!layout) return 'wait';
  return isUntouched(layout) ? 'overview' : 'layout';
}
