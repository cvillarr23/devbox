// devbox/ui: the component set. Widgets, pages and plugins import from here.
import * as registry from './widgets/registry.js';

export {html, cx} from './base/html.js';
export {h, render, Fragment, Component} from 'preact';
export {useState, useEffect, useLayoutEffect, useRef, useMemo, useCallback} from 'preact/hooks';
export {Icon, ICONS} from './base/icons.js';
export {Button, IconButton} from './base/button.js';
export {
  Badge,
  CiWaitBadge,
  ContextBadge,
  StuckBadge,
  Dot,
  StatusBadge,
  PR,
  PRBadge,
  WorkItem,
  Kind,
  Time,
  prRef,
} from './base/badge.js';
export {Progress} from './base/progress.js';
export {Stat, StatGroup} from './base/stat.js';
export {BarList, DayBars} from './base/bars.js';
export {Tip} from './base/tip.js';
export {AttentionReason, StepTrack, LifecycleStrip, LevelHeader, RollupBadge} from './base/attention.js';
export {Chip, FilterBar} from './base/chip.js';
export {ExternalLinks} from './base/links.js';
export {List, ListGroup, Row, Check} from './containers/list.js';
export {Section, Stack} from './containers/section.js';
export {RailRow, RailGroup, RailActions, RailFold, StateDot, LevelDot} from './containers/rail.js';
export {Splitter} from './containers/splitter.js';
export {SettingsShell, CategoryNav, ServiceList, ServiceRow} from './containers/settings-shell.js';
export {SortableList} from './containers/sortable.js';
export {TabBar} from './containers/tabbar.js';
export {PromptCard} from './containers/prompt-card.js';
export {Thread, Compose} from './containers/thread.js';
export {Card, SessionCard} from './containers/card.js';
export {Empty, ErrorRetry, Loading} from './base/states.js';
export {TopBar, PageActions} from './containers/topbar.js';
export {NewSessionModal} from './session/new-session.js';
export {ProviderFields, useSpawnChoices, useHarnesses} from './session/provider-fields.js';
export {Field, Input, Textarea, Select, Switch, Seg} from './base/fields.js';
export {Combobox} from './base/combobox.js';
export {Menu} from './containers/menu.js';
export {Modal, Sheet, Overlay, openOverlay} from './containers/overlay.js';
export {confirmModal} from './containers/confirm.js';
export {SessionActions, KillDialog, KillBody} from './session/session-actions.js';
export {SessionSettings} from './session/session-settings.js';
export {gatewayCalls} from './session/gateway-calls.js';
export {Cmd} from './base/cmd.js';
export {ActivityFeed} from './widgets/activity/activity.js';
export {NotesPad} from './widgets/notes/notes.js';
export {PortsList} from './widgets/ports/ports.js';
export {LinksSection} from './terminal/browser-panel.js';
export {AdoptPicker, MembershipRequests} from './session/membership.js';
export {ReportDialog, openReport} from './app/report-dialog.js';
export {UpdateBanner} from './app/update-banner.js';
export {NeedRow, NeedsList, PmNeeds} from './widgets/needs/needs.js';
export {TodoList} from './widgets/todo/todo.js';
export {GitStatus} from './widgets/git/git.js';
export {FileUploads, DropZone, FilePick} from './widgets/files/files.js';
export {WorkBoard, Effort, Decisions} from './widgets/board/board.js';
export {
  GraphCanvas,
  GraphNode,
  GraphEdge,
  GraphLegend,
  GraphFilters,
  GraphDetail,
  GraphTree,
  GraphHistory,
} from './session/graph.js';
export {Markdown} from './base/markdown.js';
export {usePoll, pollScheduler, browserEnv} from './base/use-poll.js';
export {LegacyWidget, mountLegacy} from './widgets/legacy-widget.js';
export {safeUrl} from './base/safe-url.js';
export {registry};

// Plugins are classic or module scripts that may not import; they reach the registry here.
if (typeof window !== 'undefined') {
  window.devbox = window.devbox || {};
  window.devbox.ui = registry;
}
