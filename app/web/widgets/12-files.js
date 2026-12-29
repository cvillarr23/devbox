// Files: upload screenshots and logs into the session's working directory, then hand the path to
// the agent or the notes. Nothing is sent to the agent on its own.
import {html, useState, useEffect, useRef, FileUploads} from 'devbox/ui';
// Relative, so it resolves under the same release-tagged URL as devbox/ui's own import of it.
import {createUploads, badgeText} from '../ui/widgets/files/files-model.js';

// A file dropped beside the drop zone would otherwise replace the page with the file.
function keepPageOnDrop() {
  const refuse = (e) => {
    if (e.defaultPrevented || !e.dataTransfer || ![...e.dataTransfer.types].includes('Files')) return;
    e.preventDefault();
    e.dataTransfer.dropEffect = 'none';
  };
  addEventListener('dragover', refuse);
  addEventListener('drop', refuse);
  return () => {
    removeEventListener('dragover', refuse);
    removeEventListener('drop', refuse);
  };
}

function Files({ctx, setBadge}) {
  const [items, setItems] = useState([]);
  const queue = useRef(null);
  if (!queue.current) queue.current = createUploads({api: ctx.api, onChange: setItems});
  // An upload the user started goes on while the widget is folded, and ends with the widget.
  useEffect(() => () => queue.current.stop(), []);
  useEffect(keepPageOnDrop, []);
  useEffect(() => setBadge(badgeText(items)), [items]);
  const {add, remove, retry, share} = queue.current;
  return html`
    <${FileUploads}
      items=${items}
      touch=${matchMedia('(pointer: coarse)').matches}
      onFiles=${add}
      onRemove=${remove}
      onRetry=${retry}
      onShare=${share}
    />
  `;
}

devbox.registerWidget({id: 'files', title: 'Files', order: 12, component: Files});
