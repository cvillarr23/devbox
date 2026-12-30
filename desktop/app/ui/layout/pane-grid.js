// The panes of every tab, side by side in one list and placed by their tab's shares, so that no change of the
// layout takes a terminal out of the page. Only the current tab's are drawn.
import {html, cx, useRef, Splitter} from 'devbox/ui';
import {findSession} from '../sidebar/sidebar-model.js';
import {TerminalPane} from '../terminal/pane.js';
import {currentTab} from './commands.js';
import {MAX_RATIO, MIN_RATIO, panesOf} from './layout-tree.js';
import {borders, closePane, focusPane, rects, resize, sessionKey, split, toggleZoom} from './layout-model.js';
import {EmptyPane} from './placeholder.js';

const percent = (share) => `${share * 100}%`;

/** What the gateway says of the saved session now, or what the layout saved of it. */
function sessionNow(gateways, saved) {
  const own = gateways.find((gateway) => gateway.gateway === saved.gateway);
  const fallback = {...saved, name: saved.title, gatewayLabel: own?.label ?? ''};
  return findSession(gateways, saved) ?? fallback;
}

/** What the header and the placeholder of the pane in TAB can ask for. */
function actionsOf(tab, paneId, {apply, onChoose, grab}) {
  const splitAt = (side) => () => apply((layout) => split(layout, paneId, side));
  return {
    zoomed: tab.zoomed === paneId,
    grab: (event, label) => grab(event, label, {kind: 'pane', paneId}),
    splitRight: splitAt('right'),
    splitDown: splitAt('bottom'),
    zoom: () => apply((layout) => toggleZoom(layout, paneId)),
    close: () => apply((layout) => closePane(layout, paneId)),
    choose: () => {
      apply((layout) => focusPane(layout, paneId));
      onChoose();
    },
  };
}

/** One per kept session and one per pane in view without one, in an order that no change of the layout moves. */
function cellsOf(layout, kept) {
  const tab = currentTab(layout);
  const boxes = new Map(rects(tab).map((box) => [box.id, box]));
  const panes = layout.tabs.flatMap((each) => panesOf(each.root).map((pane) => ({tab: each, pane})));
  const bySession = new Map(
    panes.filter(({pane}) => pane.session).map((entry) => [sessionKey(entry.pane.session), entry]),
  );
  const cell = (key, entry, session) => ({
    key,
    session,
    entry,
    box: boxes.get(entry?.pane.id),
    focused: entry?.tab === tab && tab.focus === entry.pane.id,
  });
  const terminals = kept.map((session) => {
    const entry = bySession.get(sessionKey(session));
    return cell(`s:${sessionKey(session)}`, entry, entry?.pane.session ?? session);
  });
  const empty = panes
    .filter(({pane}) => boxes.has(pane.id) && !pane.session)
    .map((entry) => cell(`p:${entry.pane.id}`, entry, null));
  return [...terminals, ...empty].sort((a, b) => a.key.localeCompare(b.key));
}

/** A parked session has no pane, and so nothing to ask for. */
const NO_ACTIONS = {};

function Cell({cell, gateways, shown, apply, drop, grab, onChoose, messages, onToggleMessages, onOpenSettings}) {
  const {session, entry, box, focused} = cell;
  const onScreen = shown && !!box;
  const actions = entry ? actionsOf(entry.tab, entry.pane.id, {apply, onChoose, grab}) : NO_ACTIONS;
  const focus = () => entry && apply((layout) => focusPane(layout, entry.pane.id));
  const place = box && {
    left: percent(box.x),
    top: percent(box.y),
    width: percent(box.width),
    height: percent(box.height),
  };
  return html`
    <div
      class=${cx('pane-cell', focused && 'focused')}
      style=${place}
      hidden=${!box}
      data-drop-pane=${entry?.pane.id}
      onFocusIn=${focus}
      onPointerDown=${focus}
    >
      ${
        session
          ? html`
              <${TerminalPane}
                session=${sessionNow(gateways, session)}
                onScreen=${onScreen}
                focused=${focused}
                inLayout=${!!entry}
                actions=${actions}
                onOver=${() => drop(session)}
                messagesOpen=${messages?.has(sessionKey(session)) ?? false}
                onToggleMessages=${() => onToggleMessages?.(sessionKey(session))}
                onOpenSettings=${onOpenSettings}
              />
            `
          : html`
              <${EmptyPane} focused=${focused && onScreen} actions=${actions} />
            `
      }
    </div>
  `;
}

const AXES = {
  row: {orientation: 'vertical', point: 'x', start: 'left', size: 'width', keys: ['ArrowLeft', 'ArrowRight']},
  column: {orientation: 'horizontal', point: 'y', start: 'top', size: 'height', keys: ['ArrowUp', 'ArrowDown']},
};
const KEY_STEP = 0.05;

/** The line between a split's two sides, to drag or to move with the arrows. */
function Border({line, ratio, grid, apply}) {
  const {orientation, start, size, keys} = AXES[line.axis];
  const to = (next) => apply((layout) => resize(layout, line.id, next));
  const onDrag = (at) => {
    const area = grid.current.getBoundingClientRect();
    to(((at - area[start]) / area[size] - line.from) / line.span);
  };
  const onKey = (key) => {
    const step = keys.indexOf(key);
    if (step >= 0) to(ratio + (step ? KEY_STEP : -KEY_STEP));
    return step >= 0;
  };
  const along = line.axis === 'row' ? 'height' : 'width';
  const style = {left: percent(line.x), top: percent(line.y), [along]: percent(line.length)};
  return html`
    <div class=${cx('pane-border', line.axis)} style=${style}>
      <${Splitter}
        label="Resize panes"
        orientation=${orientation}
        value=${ratio * 100}
        min=${MIN_RATIO * 100}
        max=${MAX_RATIO * 100}
        onDrag=${onDrag}
        onKey=${onKey}
        onReset=${() => to(0.5)}
      />
    </div>
  `;
}

function ratioOf(node, splitId) {
  if (node.kind === 'pane') return null;
  if (node.id === splitId) return node.ratio;
  return ratioOf(node.first, splitId) ?? ratioOf(node.second, splitId);
}

/** SHOWN false keeps every terminal mounted but off screen, so each stays connected until it returns. */
export function PaneGrid({
  layout,
  kept,
  gateways,
  shown,
  apply,
  drop,
  grab,
  onChoose,
  messages,
  onToggleMessages,
  onOpenSettings,
}) {
  const grid = useRef(null);
  const tab = currentTab(layout);
  return html`
    <div class=${cx('pane-grid', rects(tab).length > 1 && 'several')} ref=${grid} hidden=${!shown}>
      ${cellsOf(layout, kept).map(
        (cell) => html`
          <${Cell}
            key=${cell.key}
            cell=${cell}
            gateways=${gateways}
            shown=${shown}
            apply=${apply}
            drop=${drop}
            grab=${grab}
            onChoose=${onChoose}
            messages=${messages}
            onToggleMessages=${onToggleMessages}
            onOpenSettings=${onOpenSettings}
          />
        `,
      )}
      ${borders(tab).map(
        (line) => html`
          <${Border} key=${line.id} line=${line} ratio=${ratioOf(tab.root, line.id)} grid=${grid} apply=${apply} />
        `,
      )}
    </div>
  `;
}
