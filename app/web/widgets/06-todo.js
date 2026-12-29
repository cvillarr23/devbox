// Agent todo: the agent's plan and progress, from the session's `todo` widget state. Agents write
// it with `devbox todo`; the user ticks, adds and removes steps here. It starts folded (the plan
// is a glance, not the first thing a session page needs). Like Needs me it keeps watching while
// folded, since its done/total badge is on the header. A tick sends only the new state, so it never loses to an agent's edit.
import {html, useState, useEffect, useRef, TodoList} from 'devbox/ui';
// Relative, so it resolves under the same release-tagged URL as devbox/ui's own import of it.
import * as T from '../ui/widgets/todo/todo-model.js';

const failure = (r) => (r.data && r.data.error) || r.status;

// A request with a transport failure as a result ({ok: false, status: 0}), never a rejection.
async function call(ctx, opts) {
  try {
    return await ctx.api('/widgets/todo', opts);
  } catch (e) {
    return {ok: false, status: 0, data: {error: 'could not reach devbox'}};
  }
}

// The session's steps. Reads and writes can overlap, so a response whose rev is older than the one
// already shown is dropped.
function useTodo(ctx, setBadge) {
  const [items, setItems] = useState(null);
  const [error, setError] = useState(null);
  const [status, setStatus] = useState('');
  const [saving, setSaving] = useState(false);
  const rev = useRef(-1);
  const accept = (doc) => {
    if (typeof doc.rev === 'number' && doc.rev < rev.current) return;
    rev.current = typeof doc.rev === 'number' ? doc.rev : rev.current;
    setItems(doc.items || []);
    setError(null);
  };
  const ticket = useRef(0);
  // A read that failed after a newer one started (or a newer one's success) must not put the error back.
  const load = async () => {
    const mine = ++ticket.current;
    const r = await call(ctx);
    if (r.ok) accept(r.data);
    else if (mine === ticket.current) setError('Could not load: ' + failure(r));
  };
  const patch = async (ops, done) => {
    setSaving(true);
    const r = await call(ctx, {method: 'PATCH', body: {ops}});
    if (r.ok) {
      ticket.current++;
      accept(r.data);
      setStatus(done || '');
    } // a read still in flight is older than this write
    else if (r.status === 409) {
      setStatus('It changed meanwhile (probably the agent), so it was reloaded. Try again.');
      await load();
    } else setStatus('Not saved: ' + failure(r));
    setSaving(false);
    return r;
  };
  useEffect(() => ctx.watchWidget('todo', load), []);
  useEffect(() => {
    const b = T.badge(items);
    setBadge(b && b.text, {tone: b && b.tone});
  }, [items]);
  return {items, error, status, saving, patch, load};
}

function Todo({ctx, setBadge}) {
  const todo = useTodo(ctx, setBadge);
  const retry = () => {
    if (!document.hidden) todo.load();
  };
  return html`
    <${TodoList}
      items=${todo.items}
      error=${todo.error}
      status=${todo.status}
      saving=${todo.saving}
      onRetry=${retry}
      onTick=${(item, checked) => todo.patch(T.tickOps(item, checked))}
      onRemove=${(item) => todo.patch(T.removeOps(item), 'Removed.')}
      onAdd=${async (text) => (await todo.patch(T.addOps(text), 'Added.')).ok}
    />
  `;
}

devbox.registerWidget({id: 'todo', title: 'Agent todo', order: 6, defaultOpen: false, component: Todo});
