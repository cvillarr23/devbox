import {html} from '../base/html.js';
import {useState, useEffect} from 'preact/hooks';
import {Button} from '../base/button.js';
import {Modal, Overlay} from '../containers/overlay.js';
import {Field, Input, Select, Seg, Textarea} from '../base/fields.js';
import {Empty} from '../base/states.js';
import {ProviderFields, useHarnesses, useSpawnChoices} from './provider-fields.js';
import * as P from './provider-model.js';
import {gatewayCalls} from './gateway-calls.js';

const open = (url) => window.open(url, '_blank', 'noopener');
const openView = (session) => open('/view/' + encodeURIComponent(session.name));
const agentLabel = (agent, harnesses) => {
  const choice = P.agentChoices(harnesses).find((c) => c.value === agent);
  return choice ? choice.label : 'None';
};

const EMPTY_FORM = {
  name: '',
  environment: '',
  agent: 'claude',
  provider: P.PLAN,
  model: '',
  effort: '',
  cwd: '',
  prompt: '',
};
const environmentOption = (env) => ({value: env.name, label: `${env.name} (${env.type})`});

function defaultProviderHint(env) {
  const provider = env && env.config && env.config.default_provider;
  return provider ? `This environment’s default is ${provider}.` : '';
}

// What only a session that starts an agent has: its provider, its model and, where it applies, its effort.
function AgentFields({form, env, providers, harnesses, set, fetchJson}) {
  return html`
    <${ProviderFields}
      id="new"
      agent=${form.agent}
      environment=${form.environment}
      providers=${providers}
      provider=${form.provider}
      model=${form.model}
      onProvider=${set('provider')}
      onModel=${set('model')}
      hint=${defaultProviderHint(env)}
      harnesses=${harnesses}
      fetchJson=${fetchJson}
    />
    ${
      P.effortShown(form.agent, form.provider, harnesses) &&
      html`
        <${EffortField} form=${form} set=${set} harnesses=${harnesses} />
      `
    }
  `;
}

function EffortField({form, set, harnesses}) {
  return html`
    <${Field} id="new-effort" label="Effort">
      <${Select}
        id="new-effort"
        value=${form.effort}
        options=${P.effortOptions(form.agent, harnesses)}
        onChange=${set('effort')}
      />
    <//>
  `;
}

export async function createFromForm(form, {calls = gatewayCalls, openSession = openView, harnesses} = {}) {
  const session = await calls.createSession(P.sessionRequest(form, harnesses));
  openSession(session, 'view');
  return session;
}

// The New session dialog both pages share. It opens a shell, or starts Claude Code, Codex or Pi on the
// plan or a model provider, then opens the new session's view in a tab. With PARENT it starts a
// child of that session: an agent only, in the parent's environment to begin with.
export function NewSessionModal({
  onClose,
  onCreated,
  sub,
  parent,
  showPrompt = false,
  calls = gatewayCalls,
  openSession = openView,
}) {
  const {envs, providers, error: loadError} = useSpawnChoices(calls.fetchJson);
  const [form, setForm] = useState(() =>
    parent ? {...EMPTY_FORM, environment: parent.environment || '', parent: parent.name} : EMPTY_FORM,
  );
  const [error, setError] = useState('');
  const [busy, setBusy] = useState(false);
  const envNamed = (name) => (envs || []).find((e) => e.name === name);
  const env = envNamed(form.environment);
  const {harnesses, error: harnessError, retry: retryHarnesses} = useHarnesses(form.environment, calls.fetchJson);
  const set = (key) => (value) =>
    setForm((f) =>
      P.withField(f, key, value, envNamed(key === 'environment' ? value : f.environment), providers, harnesses),
    );
  useEffect(() => {
    if (!envs || form.environment) return;
    const first = envs.find((i) => i.default) || envs[0];
    if (first) setForm((f) => P.onceLoaded({...f, environment: first.name}, first, providers, harnesses));
  }, [envs]);
  useEffect(() => {
    if (!envs || !form.environment) return;
    setForm((f) => {
      const usable = P.availableHarnesses(harnesses).some((h) => h.id === f.agent);
      const next = f.agent && !usable ? {...f, agent: P.harnessFor('', harnesses).id} : f;
      return P.onceLoaded(next, envNamed(next.environment), providers, harnesses);
    });
  }, [providers, harnesses, envs]);
  const create = async (e) => {
    e.preventDefault();
    setError('');
    setBusy(true);
    try {
      const created = await createFromForm(form, {calls, openSession, harnesses});
      onCreated(created);
    } catch (err) {
      setError(err.message);
    } finally {
      setBusy(false);
    }
  };
  const footer = html`
    <${Button} variant="ghost" onClick=${onClose}>Cancel<//>
    <${Button} variant="primary" type="submit" loading=${busy} disabled=${busy}>Create<//>
  `;
  return html`
    <${Overlay} onClose=${onClose}>
      <form onSubmit=${create}>
        <${Modal}
          title="New session"
          sub=${sub ?? P.sessionSubtitle(form.agent, harnesses)}
          onClose=${onClose}
          footer=${footer}
        >
          <${Field} id="new-name" label="Name">
            <${Input} id="new-name" value=${form.name} onInput=${set('name')} placeholder="acme-web-fix" />
          <//>
          <${Field} id="new-environment" label="Environment">
            <${Select}
              id="new-environment"
              value=${form.environment}
              options=${(envs || []).map(environmentOption)}
              onChange=${set('environment')}
            />
          <//>
          <${Field} id="new-agent" label="Agent">
            <${Seg}
              id="new-agent"
              label="Agent"
              options=${P.agentChoices(harnesses, !parent).map((c) => c.label)}
              value=${agentLabel(form.agent, harnesses)}
              onChange=${(l) => {
                const choice = P.agentChoices(harnesses, !parent).find((c) => c.label === l);
                if (choice) set('agent')(choice.value);
              }}
            />
          <//>
          ${
            form.agent &&
            html`
              <${AgentFields}
                form=${form}
                env=${env}
                providers=${providers}
                harnesses=${harnesses}
                set=${set}
                fetchJson=${calls.fetchJson}
              />
            `
          }
          <${Field} id="new-cwd" label="Working directory" hint="Optional, such as /workspace/project">
            <${Input} id="new-cwd" value=${form.cwd} onInput=${set('cwd')} />
          <//>
          ${
            showPrompt &&
            form.agent &&
            html`
              <${Field} id="new-prompt" label="Prompt" hint="Optional. What the agent should start on.">
                <${Textarea} id="new-prompt" value=${form.prompt} onInput=${set('prompt')} rows=${4} />
              <//>
            `
          }
          ${
            (error || loadError || harnessError) &&
            html`
              <${Empty}
                err
                title=${error || loadError || harnessError}
                action=${
                  harnessError &&
                  html`
                    <${Button} size="sm" aria-label="Retry reading the agent choices" onClick=${retryHarnesses}>
                      Retry
                    <//>
                  `
                }
              />
            `
          }
        <//>
      </form>
    <//>
  `;
}
