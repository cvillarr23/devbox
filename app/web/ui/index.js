// devbox/ui: the component set. Widgets, pages and plugins import from here.
import * as registry from './registry.js';

export {html, cx} from './html.js';
export {h, render, Fragment, Component} from 'preact';
export {useState, useEffect, useRef, useMemo, useCallback} from 'preact/hooks';
export {Icon, ICONS} from './icons.js';
export {Button, IconButton} from './button.js';
export {Badge, ContextBadge, Dot, StatusBadge, PR, PRBadge, WorkItem, Kind, Time, prRef} from './badge.js';
export {Progress} from './progress.js';
export {Chip, FilterBar} from './chip.js';
export {List, ListGroup, Row, Check} from './list.js';
export {Section, Stack} from './section.js';
export {RailRow, RailGroup, RailActions, RailFold, StateDot} from './rail.js';
export {Splitter} from './splitter.js';
export {TabBar} from './tabbar.js';
export {PromptCard} from './prompt-card.js';
export {Thread, Compose} from './thread.js';
export {Card, SessionCard} from './card.js';
export {Empty, ErrorRetry, Loading} from './states.js';
export {TopBar, PageActions} from './topbar.js';
export {NewSessionModal} from './new-session.js';
export {Field, Input, Textarea, Select, Switch, Seg} from './fields.js';
export {Combobox} from './combobox.js';
export {Menu} from './menu.js';
export {Modal, Sheet, Overlay} from './overlay.js';
export {SessionActions, KillDialog, KillBody} from './session-actions.js';
export {Cmd} from './cmd.js';
export {ActivityFeed} from './activity.js';
export {NotesPad} from './notes.js';
export {NeedRow, NeedsList, PmNeeds} from './needs.js';
export {TodoList} from './todo.js';
export {WorkBoard, Effort, Decisions} from './board.js';
export {GraphCanvas, GraphNode, GraphEdge, GraphLegend, GraphFilters, GraphDetail, GraphTree} from './graph.js';
export {Markdown} from './markdown.js';
export {usePoll, pollScheduler, browserEnv} from './use-poll.js';
export {LegacyWidget, mountLegacy} from './legacy-widget.js';
export {safeUrl} from './safe-url.js';
export {registry};

// Plugins are classic or module scripts that may not import; they reach the registry here.
if (typeof window !== 'undefined') {
  window.devbox = window.devbox || {};
  window.devbox.ui = registry;
}
