import {html} from '../base/html.js';
import {useEffect, useMemo, useState} from 'preact/hooks';
import {Button} from '../base/button.js';
import {Field, Select} from '../base/fields.js';
import {Combobox} from '../base/combobox.js';
import * as P from './provider-model.js';
import {gatewayCalls} from './gateway-calls.js';

// Prices show only for a provider that bills per token, so only its foot says what they are.
const foot = (result) =>
  'Tool-capable models only' + (result && result.billing === 'per_token' ? ' · per 1M tokens in/out' : '');

// The environments and providers a spawn form offers, read once when it opens (the providers without
// their key checks, which can take seconds). A failed read is shown; the form still works with what it
// has: the plan, when the providers can't be read.
export function useSpawnChoices(fetchJson = gatewayCalls.fetchJson) {
  const [envs, setEnvs] = useState(null);
  const [providers, setProviders] = useState([]);
  const [error, setError] = useState('');
  useEffect(() => {
    let live = true;
    fetchJson('/api/environments').then(
      (items) => {
        if (live) setEnvs(items);
      },
      (e) => {
        if (live) {
          setEnvs([]);
          setError('Could not read the environments: ' + e.message);
        }
      },
    );
    fetchJson('/api/providers?keys=0').then(
      (data) => {
        if (live) setProviders(data.providers || []);
      },
      (e) => {
        if (live) setError('Could not read the model providers: ' + e.message);
      },
    );
    return () => {
      live = false;
    };
  }, []);
  return {envs, providers, error};
}

// The target's harness descriptions (GET /api/harnesses?environment=NAME), with stale responses
// dropped when the environment changes. The fallback descriptions let the form render until they load.
export function useHarnesses(environment, fetchJson = gatewayCalls.fetchJson) {
  const [harnesses, setHarnesses] = useState(null);
  const [error, setError] = useState('');
  const [again, setAgain] = useState(0);
  useEffect(() => {
    let live = true;
    if (!environment) {
      setHarnesses(null);
      setError('');
      return undefined;
    }
    fetchJson('/api/harnesses?environment=' + encodeURIComponent(environment)).then(
      (data) => {
        if (!live) return;
        setHarnesses(data && Array.isArray(data.harnesses) ? data.harnesses : null);
        setError('');
      },
      (e) => {
        if (!live) return;
        setHarnesses(null);
        setError('Could not read the agent choices: ' + e.message);
      },
    );
    return () => {
      live = false;
    };
  }, [environment, fetchJson, again]);
  return {harnesses, error, retry: () => setAgain(again + 1)};
}

// [spend, retry]: PROVIDER's spend against its limit for a session in ENVIRONMENT, null while it loads or with no PROVIDER.
function useSpend(provider, environment, fetchJson) {
  const loader = useMemo(() => P.spendLoader(fetchJson), [fetchJson]);
  const [spend, setSpend] = useState(null);
  const [again, setAgain] = useState(0);
  useEffect(() => {
    setSpend(null);
    if (!provider) return undefined;
    loader.load(provider, environment).then((r) => {
      if (r !== undefined) setSpend(r);
    });
    return () => loader.cancel();
  }, [provider, environment, again]);
  return [spend, () => setAgain(again + 1)];
}

// What a spawn would warn about SPEND, with Retry when it couldn't be read. Nothing under the warning level.
function SpendNote({spend, onRetry}) {
  if (!spend || !spend.message) return null;
  return html`
    <p class="dx-note" role="status">
      ${spend.message}${
        spend.level === 'unknown' &&
        html`
          ${' '}
          <${Button} size="sm" aria-label="Retry checking the spending limit" onClick=${onRetry}>Retry<//>
        `
      }
    </p>
  `;
}

// What an empty Model field means.
function placeholder(onPlan, agent, byDefault, harnesses) {
  if (onPlan) return P.harnessFor(agent, harnesses).model_placeholder;
  return byDefault ? 'default: Automatic' : 'the provider’s default model';
}

// The Provider and Model fields of a spawn form. PROVIDERS is the GET /api/providers listing's rows,
// ENVIRONMENT the environment the session starts in. On a provider the model list loads whenever the
// provider, agent or environment changes; leaving the form cancels a load still running. A list that
// can't be read says so under the field, which takes any text, with Retry. So does Automatic when it is
// wanted and nothing can be picked.
// A provider with a spending limit says when the limit is close, reached (the start is refused) or unreadable.
export function ProviderFields({
  id,
  agent,
  environment,
  providers,
  provider,
  model,
  onProvider,
  onModel,
  hint,
  harnesses,
  fetchJson = gatewayCalls.fetchJson,
}) {
  const loader = useMemo(() => P.modelLoader(fetchJson), [fetchJson]);
  const [result, setResult] = useState(null);
  const [again, setAgain] = useState(0);
  const onPlan = !provider || provider === P.PLAN;
  useEffect(() => {
    setResult(null);
    if (onPlan) return undefined;
    loader.load(provider, agent, environment).then((r) => {
      if (r !== undefined) setResult(r);
    });
    return () => loader.cancel();
  }, [provider, agent, environment, again]);
  const options = onPlan ? P.planModels(agent, harnesses) : P.modelOptions(result);
  const byDefault = !onPlan && P.autoByDefault(provider, providers);
  const note = P.modelNote(result);
  const listError = result && result.error ? note : '';
  const error = listError || (onPlan ? '' : P.autoProblem(result, model, byDefault));
  const [spend, checkSpend] = useSpend(
    !onPlan && P.hasLimit(provider, providers) ? provider : '',
    environment,
    fetchJson,
  );
  const overLimit = !!spend && spend.level === 'reached';
  const loading = !onPlan && !result;
  return html`
    <${Field} id=${id + '-provider'} label="Provider" hint=${hint} error=${overLimit ? spend.message : ''}>
      <${Select}
        id=${id + '-provider'}
        value=${provider || P.PLAN}
        options=${P.providerOptions(agent, providers, harnesses)}
        onChange=${onProvider}
      />
    <//>
    <${SpendNote} spend=${overLimit ? null : spend} onRetry=${checkSpend} />
    <${Field}
      id=${id + '-model'}
      label=${onPlan ? 'Model (optional)' : 'Model'}
      error=${error}
      hint=${loading ? 'Reading the model list…' : note}
    >
      <${Combobox}
        id=${id + '-model'}
        value=${model}
        options=${options}
        onChange=${onModel}
        foot=${onPlan ? undefined : foot(result)}
        placeholder=${placeholder(onPlan, agent, byDefault, harnesses)}
      />
    <//>
    ${
      error &&
      html`
        <div>
          <${Button} size="sm" aria-label="Retry reading the model list" onClick=${() => setAgain(again + 1)}>Retry<//>
        </div>
      `
    }
  `;
}
