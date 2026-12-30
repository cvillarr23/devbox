// Settings categories, the pure part: which category and card each registry setting lands on, the
// deep link in the hash and the filter. settings.js renders what layout() returns.
(function (root) {
  // The left bar, in order. icon names an Icon; summary is the second line of the phone's list.
  const CATEGORIES = [
    {id: 'general', label: 'General', icon: 'sliders', summary: 'Workspace, sessions, child sessions'},
    {id: 'agents', label: 'Agents', icon: 'bot', summary: 'Claude, Codex, Pi'},
    {id: 'attention', label: 'Attention', icon: 'alert', summary: 'Stalls, levels, clearing done'},
    {id: 'messages', label: 'Messages', icon: 'message', summary: 'Nudges, PM wake-ups, agent notices'},
    {id: 'appearance', label: 'Appearance', icon: 'palette', summary: 'Theme, mode, density'},
    {id: 'widgets', label: 'Widgets', icon: 'board', summary: 'Sidebar widgets and their order'},
    {id: 'integrations', label: 'Integrations', icon: 'plug', summary: 'GitHub, Jira, Vault, environments, providers'},
    {id: 'privacy', label: 'Privacy & security', icon: 'user', summary: 'Telemetry, sign-in and access'},
    {id: 'system', label: 'System', icon: 'wrench', summary: 'Updates, dotfiles, about, restart'},
  ];
  const DEFAULT = 'general';

  // The cards, in order within their category. kind 'fields' lists registry settings; 'service' is one
  // row of the category's service list (an agent CLI or an outside service), so a new service is one
  // more entry here (icon and summary make its row); any other kind is a card settings.js draws itself.
  // words feed the filter for a card whose content isn't registry settings.
  const CARDS = [
    {id: 'general', category: 'general', title: 'General', kind: 'fields'},
    {id: 'sessions', category: 'general', title: 'Sessions', kind: 'fields'},
    {id: 'child-sessions', category: 'general', title: 'Child sessions', kind: 'fields'},
    {
      id: 'session-layouts',
      category: 'general',
      title: 'Session layouts',
      kind: 'layouts',
      words: 'layout panes pane zellij terminal htop shell child pm custom',
    },
    {
      id: 'claude',
      category: 'agents',
      title: 'Claude',
      kind: 'service',
      service: 'agent',
      icon: 'bot',
      summary: 'Remote control, Claude in Chrome, auto-compact',
    },
    {
      id: 'codex',
      category: 'agents',
      title: 'Codex',
      kind: 'service',
      service: 'agent',
      icon: 'bot',
      summary: 'Nothing to set yet',
    },
    {id: 'attention', category: 'attention', title: 'Attention', kind: 'attention'},
    {id: 'nudges', category: 'messages', title: 'Nudges', note: 'What interrupts an agent, and when', kind: 'fields'},
    {
      id: 'pm-wakeups',
      category: 'messages',
      title: 'PM wake-ups',
      note: 'When a PM is woken for its children',
      kind: 'fields',
    },
    {
      id: 'agent-notices',
      category: 'messages',
      title: 'Agent notices',
      note: 'What devbox tells an agent',
      kind: 'fields',
    },
    {
      id: 'appearance',
      category: 'appearance',
      title: 'Appearance',
      kind: 'appearance',
      words: 'theme mode dark light density follow system',
    },
    {
      id: 'widgets',
      category: 'widgets',
      title: 'Default sidebar layout',
      kind: 'widgets',
      words: 'widgets order shown hidden folded worker pm layout',
    },
    {
      id: 'github',
      category: 'integrations',
      title: 'GitHub',
      kind: 'service',
      service: 'github',
      icon: 'pr',
      summary: 'The login the PR watcher and wait-ci use',
      words: 'github login account token gh pr watcher',
    },
    {
      id: 'jira',
      category: 'integrations',
      title: 'Jira',
      kind: 'service',
      service: 'fields',
      needs: 'jira.base_url',
      icon: 'jira',
      summary: 'Links Jira keys on cards and pages',
    },
    {
      id: 'vault',
      category: 'integrations',
      title: 'Vault / OpenBao',
      kind: 'service',
      service: 'fields',
      needs: 'secrets.addr',
      icon: 'plug',
      summary: 'Dashboard login and secrets',
    },
    {
      id: 'environments',
      category: 'integrations',
      title: 'Environments',
      kind: 'service',
      service: 'environments',
      icon: 'terminal',
      summary: 'Targets new sessions can run on',
      words: 'environments targets ssh kubernetes remote',
    },
    {
      id: 'providers',
      category: 'integrations',
      title: 'Model providers',
      kind: 'service',
      service: 'providers',
      icon: 'bot',
      summary: 'Named model endpoints and their key references',
      words: 'providers model openrouter ollama openai anthropic api key endpoint',
    },
    {
      id: 'peers',
      category: 'integrations',
      title: 'Peers',
      kind: 'service',
      service: 'peers',
      icon: 'globe',
      summary: 'Pairing with other devbox gateways ships later',
      words: 'peers pairing gateways',
    },
    {
      id: 'telemetry',
      category: 'privacy',
      title: 'Telemetry',
      kind: 'telemetry',
      words: 'telemetry send anonymous usage data consent collector pair export grafana',
    },
    {
      id: 'security',
      category: 'privacy',
      title: 'Security',
      kind: 'security',
      words: 'security auth token rotate access listener',
    },
    {id: 'updates', category: 'system', title: 'Updates', kind: 'updates', words: 'version release check now'},
    {
      id: 'dotfiles',
      category: 'system',
      title: 'Dotfiles',
      kind: 'dotfiles',
      words: 'dotfiles sync pull installer git',
    },
    {id: 'about', category: 'system', title: 'About', kind: 'about', words: 'version install log doctor'},
    {id: 'restart', category: 'system', title: 'Restart gateway', kind: 'restart', words: 'restart gateway'},
  ];
  // The title over a category's service rows.
  const SERVICE_LISTS = {agents: 'Agent CLIs', integrations: 'Connected services'};

  // The card each registry section lands on. A section not listed gets a card of its own in General,
  // so a new section still shows up.
  const SECTION_CARD = {
    General: 'general',
    Sessions: 'sessions',
    Agents: 'child-sessions',
    Attention: 'attention',
    Messages: 'pm-wakeups',
    Appearance: 'appearance',
    'Work items': 'jira',
    Secrets: 'vault',
    Telemetry: 'telemetry',
    Updates: 'updates',
    Dotfiles: 'dotfiles',
  };
  // Settings that land on another card than their section's: Claude's own settings, and Messages split up.
  const KEY_CARD = {
    'agents.claude_remote_control': 'claude',
    'agents.claude_in_chrome': 'claude',
    'sessions.autocompact': 'claude',
    'sessions.autocompact_pm': 'claude',
    'messages.nudge': 'nudges',
    'messages.nudge_after': 'nudges',
    'messages.batch_window': 'nudges',
  };
  const PREFIX_CARD = [['hooks.', 'agent-notices']];

  const slug = (text) =>
    String(text)
      .toLowerCase()
      .replace(/[^a-z0-9]+/g, '-')
      .replace(/^-|-$/g, '') || 'section';

  function cardOf(setting, section) {
    if (KEY_CARD[setting.key]) return KEY_CARD[setting.key];
    const prefixed = PREFIX_CARD.find(([prefix]) => setting.key.startsWith(prefix));
    return prefixed ? prefixed[1] : SECTION_CARD[section];
  }

  // A card in General for a section the map doesn't know, with an id no fixed card uses.
  function unknownCard(name, taken) {
    let id = slug(name);
    while (taken.has(id)) id = 'section-' + id;
    taken.add(id);
    return {id, category: DEFAULT, title: name, kind: 'fields'};
  }

  // A fields card with nothing on it is left out; the other kinds draw their own content.
  const shown = (card) => card.kind !== 'fields' || card.settings.length > 0;

  // SECTIONS from GET /api/settings as [{...category, cards: [{...card, settings}]}], every setting on
  // exactly one card.
  function layout(sections) {
    const cards = CARDS.map((card) => ({...card, settings: []}));
    const byId = new Map(cards.map((card) => [card.id, card]));
    const taken = new Set(byId.keys());
    const extra = new Map();
    for (const section of sections || []) {
      for (const setting of section.settings) {
        const id = cardOf(setting, section.name);
        if (id) {
          byId.get(id).settings.push(setting);
          continue;
        }
        if (!extra.has(section.name)) extra.set(section.name, {...unknownCard(section.name, taken), settings: []});
        extra.get(section.name).settings.push(setting);
      }
    }
    const all = [...cards, ...extra.values()].filter(shown);
    return CATEGORIES.map((category) => ({...category, cards: all.filter((card) => card.category === category.id)}));
  }

  // {category, card} from a location hash like "#integrations/github". No hash gives category null (the
  // phone's list); an unknown category gives General.
  function parseHash(hash) {
    const [category = '', card = ''] = String(hash || '')
      .replace(/^#/, '')
      .split('/')
      .map((part) => {
        try {
          return decodeURIComponent(part);
        } catch {
          return '';
        }
      });
    if (!category) return {category: null, card: ''};
    if (!CATEGORIES.some((c) => c.id === category)) return {category: DEFAULT, card: ''};
    return {category, card};
  }

  const hashFor = (category, card) => '#' + category + (card ? '/' + card : '');

  const labelOf = (setting) => setting.label || setting.key;

  const has = (text, query) =>
    String(text || '')
      .toLowerCase()
      .includes(query);
  const settingMatches = (setting, query) =>
    [labelOf(setting), setting.key, setting.description].some((t) => has(t, query));
  const cardMatches = (card, query) => [card.title, card.note, card.words].some((t) => has(t, query));

  // What QUERY finds in CATEGORIES (from layout()): [{category, settings: [{setting, card}], cards}],
  // categories with no match left out. cards are the matching cards that aren't registry fields.
  function search(categories, query) {
    const q = String(query || '')
      .trim()
      .toLowerCase();
    if (!q) return [];
    return categories
      .map((category) => ({
        category,
        settings: category.cards.flatMap((card) =>
          card.settings.filter((s) => settingMatches(s, q)).map((setting) => ({setting, card})),
        ),
        cards: category.cards.filter((card) => card.kind !== 'fields' && cardMatches(card, q)),
      }))
      .filter((hit) => hit.settings.length || hit.cards.length);
  }

  const hitCount = (hit) => hit.settings.length + hit.cards.length;

  // The status of a service backed by registry settings: Configured once its NEEDS setting has a value.
  function fieldsStatus(card) {
    const need = card.settings.find((s) => s.key === card.needs);
    return need && need.value !== '' && need.value != null
      ? {text: 'Configured', tone: 'accent'}
      : {text: 'Not set', tone: ''};
  }

  const helpers = {
    CATEGORIES,
    CARDS,
    SERVICE_LISTS,
    DEFAULT,
    layout,
    parseHash,
    hashFor,
    labelOf,
    search,
    hitCount,
    fieldsStatus,
  };
  if (typeof module !== 'undefined') module.exports = helpers;
  root.devboxSettingsCategories = helpers;
})(typeof window !== 'undefined' ? window : globalThis);
