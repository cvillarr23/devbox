// Git: the branch, uncommitted work, stashes and worktrees where the session's active agent is.
// Git runs only when asked: the widget polls while unfolded, and the gateway caches each read.
import {html, useState, useEffect, useRef, GitStatus} from 'devbox/ui';
// Relative, so it resolves under the same release-tagged URL as devbox/ui's own import of it.
import {badgeText, gitError} from '../ui/widgets/git/git-model.js';

const POLL_MS = 10000;

// The last answer and error while OPEN. A read that a newer one overtook, or that lands after a
// fold, is dropped.
function useGit(ctx, open) {
  const [data, setData] = useState(null);
  const [error, setError] = useState(null);
  const latest = useRef(0);
  const load = async () => {
    const ticket = ++latest.current;
    let r;
    try {
      r = await ctx.api('/git');
    } catch (e) {
      r = {ok: false, data: {error: 'could not reach devbox'}};
    }
    if (ticket !== latest.current) return;
    if (r.ok && r.data && r.data.state) {
      setData(r.data);
      setError(null);
    } else setError(gitError(r));
  };
  useEffect(() => {
    if (!open) return undefined;
    const stop = ctx.poll(load, POLL_MS);
    return () => {
      latest.current++;
      stop();
    };
  }, [open]);
  // A folded shell keeps its body mounted, so the error line's countdown would keep calling this.
  const retry = () => {
    if (open && !document.hidden) load();
  };
  return {data, error, retry};
}

function Git({ctx, open, setBadge}) {
  const {data, error, retry} = useGit(ctx, open);
  useEffect(() => setBadge(data ? badgeText(data) : null), [data]);
  return html`
    <${GitStatus} data=${data} error=${error} onRetry=${retry} />
  `;
}

devbox.registerWidget({id: 'git', title: 'Git', order: 16, component: Git});
