// Ports: what the session's processes listen on, with a preview link per port. It reads only while
// unfolded.
import {html, useState, useEffect, useRef, PortsList} from 'devbox/ui';

const POLL_MS = 3000;
const failure = (r) => (r.data && r.data.error) || r.status;

// A request with a transport failure as a result ({ok: false, status: 0}), never a rejection.
async function call(ctx, path, opts) {
  try {
    return await ctx.api(path, opts);
  } catch (e) {
    return {ok: false, status: 0, data: {error: 'could not reach devbox'}};
  }
}

// The session's ports, polled while OPEN. A response older than a newer request, or landing after a
// fold, is dropped.
function usePorts(ctx, open) {
  const [view, setView] = useState({});
  const [error, setError] = useState(null);
  const latest = useRef(0);
  const load = async () => {
    const ticket = ++latest.current;
    const r = await call(ctx, '/ports');
    if (ticket !== latest.current) return;
    if (r.ok && r.data && r.data.previews) {
      setView(r.data);
      setError(null);
    } else setError('Could not load ports: ' + failure(r));
  };
  useEffect(() => {
    if (!open) return undefined;
    const stop = ctx.poll(load, POLL_MS);
    return () => {
      latest.current++;
      stop();
    };
  }, [open]);
  return {view, error, load};
}

function Ports({ctx, open, setBadge}) {
  const {view, error, load} = usePorts(ctx, open);
  const [opening, setOpening] = useState(null);
  const [status, setStatus] = useState('');
  const count = view.ports && new Set(view.ports.map((p) => p.port)).size;
  useEffect(() => setBadge(count || null), [count]);
  const openInChrome = async (port) => {
    setOpening(port);
    const r = await call(ctx, `/ports/${port}/open`, {method: 'POST', body: {}});
    setStatus(
      r.ok
        ? `Opened port ${port} in devbox's Chrome. See it under Browser.`
        : `Could not open port ${port}: ${failure(r)}`,
    );
    setOpening(null);
  };
  // A folded shell keeps its body mounted, so the error line's countdown would keep calling this.
  const retry = () => {
    if (open && !document.hidden) load();
  };
  return html`
    <${PortsList}
      ports=${view.ports}
      previews=${view.previews}
      chrome=${view.chrome}
      error=${error}
      status=${status}
      opening=${opening}
      onRetry=${retry}
      onChrome=${openInChrome}
    />
  `;
}

devbox.registerWidget({id: 'ports', title: 'Ports', order: 11, component: Ports});
