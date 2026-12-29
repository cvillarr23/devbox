// The Files widget's uploads: a queue that sends one file at a time, a chunk per request, through the
// API function it is given. No DOM, so the tests drive it with a fake API.

export const MAX_BYTES = 25 * 1024 * 1024; // as MAX_BYTES in app/devbox/runtime/uploads.py (a test compares them)
export const CHUNK = 256 * 1024;
const STALLS = 3; // answers in a row that move nothing forward before the upload fails

export function sizeText(bytes) {
  if (bytes < 1024) return `${bytes} B`;
  if (bytes < 1024 * 1024) return `${Math.round(bytes / 1024)} KiB`;
  return `${(bytes / 1024 / 1024).toFixed(1).replace(/\.0$/, '')} MiB`;
}

export const newId = () =>
  Array.from(crypto.getRandomValues(new Uint8Array(16)), (b) => b.toString(16).padStart(2, '0')).join('');

export function toBase64(bytes) {
  let text = '';
  for (let i = 0; i < bytes.length; i += 8192) text += String.fromCharCode(...bytes.subarray(i, i + 8192)); // spread is limited by the stack
  return btoa(text);
}

// What a finished file can be passed on to: the request, and the words while and after it runs.
export const SHARES = {
  message: {
    label: 'Message agent',
    done: 'Sent to agent',
    failed: 'Could not message the agent',
    request: (item) => [
      '/messages',
      {
        method: 'POST',
        body: {to: 'pm', kind: 'update', urgency: 'urgent', body: `I uploaded a file for you: ${item.path}`},
      },
    ],
  },
  notes: {
    label: 'Add to notes',
    done: 'In notes',
    failed: 'Could not add it to the notes',
    request: (item) => [
      '/widgets/notes',
      {method: 'PATCH', body: {ops: [{op: 'append', text: `- Uploaded file: \`${item.path}\``}]}},
    ],
  },
};

// One request, with a network failure as an answer like any other.
async function request(api, path, init) {
  try {
    return await api(path, init);
  } catch {
    return {ok: false, status: 0, data: {error: 'could not reach devbox'}};
  }
}

const readChunk = async (file, from) => toBase64(new Uint8Array(await file.slice(from, from + CHUNK).arrayBuffer()));
const errorOf = (r) => (r.data && r.data.error) || `error ${r.status}`;

// Sends what is left of ITEM's file from item.sent on, a chunk at a time. Resolves to {path, name}, {error, restart} (restart:
// the server has no use for what it got, so a retry begins again) or {stopped}. LIVE() turns false on cancel.
async function sendFile(item, {api, progress, live}) {
  for (let sent = item.sent, stalls = 0; stalls < STALLS;) {
    let data;
    try {
      data = await readChunk(item.file, sent);
    } catch {
      return {error: 'the browser could not read the file', restart: true};
    }
    if (!live()) return {stopped: true};
    const r = await request(api, '/uploads', {
      method: 'POST',
      body: {id: item.id, name: item.name, size: item.size, offset: sent, data},
    });
    if (r.ok && r.data && r.data.path) return {path: r.data.path, name: r.data.name};
    if (!live()) return {stopped: true};
    if (!r.ok || !r.data) return {error: errorOf(r), restart: r.status >= 400 && r.status < 500};
    stalls = r.data.received > sent ? 0 : stalls + 1;
    sent = r.data.received;
    progress(sent);
  }
  return {error: 'the upload made no progress', restart: true};
}

// The queue. Items: {key, id, file, name, size, sent, state, error, path, shares}, state one of queued,
// uploading, cancelling, done and failed. onChange(items) gets a new array after every change.
export function createUploads({api, onChange}) {
  let items = [];
  let keys = 0;
  let running = false;
  let stopped = false;
  const find = (key) => items.find((i) => i.key === key);
  const publish = (next) => {
    items = next;
    if (!stopped) onChange(items);
  };
  const patch = (key, change) => publish(items.map((i) => (i.key === key ? {...i, ...change} : i)));
  const drop = (key) => publish(items.filter((i) => i.key !== key));
  const discard = (id) => request(api, '/uploads/' + id, {method: 'DELETE'});

  async function send(key) {
    patch(key, {state: 'uploading', error: null});
    const live = () => !stopped && find(key).state === 'uploading';
    const result = await sendFile(find(key), {api, live, progress: (sent) => patch(key, {sent})});
    if (result.path)
      patch(key, {state: 'done', path: result.path, saved: result.name, sent: find(key).size, file: null});
    else if (result.stopped) {
      discard(find(key).id);
      drop(key);
    } else patch(key, {state: 'failed', error: result.error, ...(result.restart ? {id: newId(), sent: 0} : {})});
  }

  async function run() {
    if (running) return;
    running = true;
    for (let next; !stopped && (next = items.find((i) => i.state === 'queued'));) await send(next.key);
    running = false;
  }

  const entry = (file) => ({
    key: ++keys,
    id: newId(),
    file,
    name: file.name,
    size: file.size,
    sent: 0,
    shares: {},
    ...(file.size > MAX_BYTES
      ? {state: 'failed', tooLarge: true, error: `larger than ${sizeText(MAX_BYTES)}`}
      : {state: 'queued'}),
  });

  return {
    add(files) {
      publish([...items, ...[...files].map(entry)]);
      return run();
    },
    retry(key) {
      if (find(key).state !== 'failed') return undefined;
      patch(key, {state: 'queued', error: null});
      return run();
    },
    // Cancels an upload under way (its row goes once the chunk in flight is answered, unless that one
    // completed the file), or takes any other row away. The file of a finished one stays.
    remove(key) {
      const item = find(key);
      if (item.state === 'uploading') {
        patch(key, {state: 'cancelling'});
        return;
      }
      if (item.state === 'cancelling') return;
      if (item.state === 'failed' && item.sent) discard(item.id);
      drop(key);
    },
    async share(key, kind) {
      const item = find(key);
      if (item.shares[kind]) return;
      const mark = (state, shareError = null) =>
        find(key) && patch(key, {shareError, shares: {...find(key).shares, [kind]: state}});
      mark('busy');
      const r = await request(api, ...SHARES[kind].request(item));
      mark(r.ok ? 'done' : null, r.ok ? null : `${SHARES[kind].failed}: ${errorOf(r)}`);
    },
    stop() {
      stopped = true;
    },
  };
}

export function badgeText(items) {
  const count = (...states) => items.filter((i) => states.includes(i.state)).length;
  const active = count('queued', 'uploading', 'cancelling');
  if (active) return `${active} uploading`;
  return count('failed') ? `${count('failed')} failed` : null;
}

export function stateText(item) {
  switch (item.state) {
    case 'queued':
      return `Waiting, ${sizeText(item.size)}`;
    case 'uploading':
      return `${sizeText(item.sent)} of ${sizeText(item.size)}`;
    case 'cancelling':
      return 'Cancelling';
    case 'done':
      return `Uploaded, ${sizeText(item.size)}`;
    default:
      return `Upload failed: ${item.error}`;
  }
}
