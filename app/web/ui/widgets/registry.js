// The components a trusted plugin may replace, each behind a versioned props contract.
// Core always renders them through get(name). An override renders only when it implements the
// core's contract major, and an error boundary falls back to the default if it throws, so a
// broken plugin can never blank a page. errors() feeds Settings › Plugins.
import {Component} from 'preact';
import {html} from '../base/html.js';
import {SessionCard} from '../containers/card.js';
import {Section} from '../containers/section.js';
import {PRBadge, StatusBadge} from '../base/badge.js';
import {AttentionReason, StepTrack} from '../base/attention.js';

const CORE = {
  'session-card': {contract: 1, component: SessionCard},
  'widget-shell': {contract: 1, component: Section},
  'status-badge': {contract: 1, component: StatusBadge},
  'pr-badge': {contract: 1, component: PRBadge},
  'attention-reason': {contract: 1, component: AttentionReason},
  'step-track': {contract: 1, component: StepTrack},
};
export const contracts = Object.fromEntries(Object.entries(CORE).map(([name, c]) => [name, c.contract]));

const overrides = {};
const failures = [];
let revision = 0;
const wrappers = {};

const major = (v) => parseInt(String(v), 10);

function record(name, error, source) {
  failures.push({name, source, message: String((error && error.message) || error), at: Date.now()});
}

// Replaces NAME with COMPONENT, which declares the contract it implements ({contract: 1} or '1.2').
// Returns false, and records why, when the name is unknown or the contract major doesn't match.
export function override(name, {contract, component, source = 'plugin'} = {}) {
  if (!CORE[name]) {
    record(name, new Error(`${name} is not an overridable component`), source);
    return false;
  }
  if (typeof component !== 'function') {
    record(name, new Error('override needs a component'), source);
    return false;
  }
  if (major(contract) !== CORE[name].contract) {
    record(name, new Error(`implements contract ${contract}, core is ${CORE[name].contract}`), source);
    return false;
  }
  overrides[name] = {component, source, revision: ++revision};
  return true;
}

// Removes an override, so the default renders again.
export function reset(name) {
  if (name) delete overrides[name];
  else Object.keys(overrides).forEach((k) => delete overrides[k]);
}

export const errors = () => failures.slice();
export const clearErrors = () => {
  failures.length = 0;
};
export const defaultOf = (name) => CORE[name] && CORE[name].component;
export const overrideOf = (name) => overrides[name] && overrides[name].component;

class Boundary extends Component {
  static getDerivedStateFromError() {
    return {failed: true};
  }
  componentDidCatch(error) {
    record(this.props.name, error, this.props.source);
    this.setState({failed: true});
  }
  render({name, source, Override, Default, props}, {failed}) {
    if (failed || !Override)
      return html`
        <${Default} ...${props} />
      `;
    return html`
      <${Override} ...${props} />
    `;
  }
}

// The component to render for NAME: the override inside an error boundary, else the default.
// The same function is returned every time, so an override added later shows on the next render.
// The boundary is keyed by registration, so a replacement override gets a fresh try.
export function get(name) {
  if (!CORE[name]) throw new Error(`${name} is not an overridable component`);
  if (!wrappers[name]) {
    const Default = CORE[name].component;
    wrappers[name] = function Registered(props) {
      const o = overrides[name];
      if (!o)
        return html`
          <${Default} ...${props} />
        `;
      return html`
        <${Boundary}
          key=${o.revision}
          name=${name}
          source=${o.source}
          Override=${o.component}
          Default=${Default}
          props=${props}
        />
      `;
    };
  }
  return wrappers[name];
}
