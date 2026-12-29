// The Files widget's view: a drop zone with file pickers, and a row for each upload.
import {useRef, useState} from 'preact/hooks';
import {html, cx} from '../../base/html.js';
import {Button, IconButton} from '../../base/button.js';
import {Cmd} from '../../base/cmd.js';
import {Icon} from '../../base/icons.js';
import {Progress} from '../../base/progress.js';
import {List, Row} from '../../containers/list.js';
import {MAX_BYTES, SHARES, sizeText, stateText} from './files-model.js';

const hasFiles = (e) => !!e.dataTransfer && [...e.dataTransfer.types].includes('Files');

// A button that opens the system's file picker. ACCEPT narrows it: with image/* a phone offers its
// camera and its photo library.
export function FilePick({accept, icon, variant, onFiles, children}) {
  const input = useRef(null);
  const picked = (e) => {
    const files = [...e.target.files];
    e.target.value = '';
    if (files.length) onFiles(files);
  }; // emptied, so the same file can be picked again
  return html`
    <${Button} variant=${variant} icon=${icon} onClick=${() => input.current.click()}>${children}<//>
    <input ref=${input} type="file" multiple hidden accept=${accept} onChange=${picked} />
  `;
}

// A box that takes dropped files. OVER forces its highlight, for showing that state in the catalog.
export function DropZone({onFiles, over, children}) {
  const [inside, setInside] = useState(false);
  const drag = (e) => {
    if (!hasFiles(e)) return;
    e.preventDefault();
    e.dataTransfer.dropEffect = 'copy';
    setInside(true);
  };
  const leave = (e) => {
    if (!e.currentTarget.contains(e.relatedTarget)) setInside(false);
  };
  const drop = (e) => {
    if (!hasFiles(e)) return;
    e.preventDefault();
    setInside(false);
    if (e.dataTransfer.files.length) onFiles([...e.dataTransfer.files]);
  };
  return html`
    <div
      class=${cx('dx-drop', (inside || over) && 'over')}
      onDragEnter=${drag}
      onDragOver=${drag}
      onDragLeave=${leave}
      onDrop=${drop}
    >
      ${children}
    </div>
  `;
}

const ICONS = {queued: 'upload', uploading: 'upload', cancelling: 'upload', done: 'check', failed: 'alert'};

function Shares({item, onShare}) {
  return Object.entries(SHARES).map(
    ([kind, words]) => html`
      <${Button}
        key=${kind}
        size="sm"
        loading=${item.shares[kind] === 'busy'}
        disabled=${item.shares[kind] === 'done'}
        aria-label=${`${words.label}: ${item.saved}`}
        onClick=${() => onShare(item.key, kind)}
      >
        ${item.shares[kind] === 'done' ? words.done : words.label}
      <//>
    `,
  );
}

function Detail({item, onRetry, onShare}) {
  if (item.state === 'uploading')
    return html`
      <${Progress} thin label=${false} done=${item.sent} total=${item.size} name=${'Uploading ' + item.name} />
    `;
  if (item.state === 'done') {
    return html`
      <${Cmd} text=${item.path} label="Copy path" />
      <div class="tags"><${Shares} item=${item} onShare=${onShare} /></div>
      ${
        item.shareError &&
        html`
          <p class="dx-note err" role="alert">${item.shareError}</p>
        `
      }
    `;
  }
  if (item.state === 'failed' && !item.tooLarge)
    return html`
      <div class="tags">
        <${Button} size="sm" icon="refresh" aria-label=${'Retry ' + item.name} onClick=${() => onRetry(item.key)}>
          Retry
        <//>
      </div>
    `;
  return null;
}

function Upload({item, onRemove, ...on}) {
  const active = item.state === 'queued' || item.state === 'uploading';
  return html`
    <${Row}
      lead=${html`
        <${Icon} n=${ICONS[item.state]} />
      `}
      title=${item.saved || item.name}
      meta=${html`
        <span class=${cx('dx-note', item.state === 'failed' && 'err')}>${stateText(item)}</span>
      `}
      trail=${
        item.state !== 'cancelling' &&
        html`
          <${IconButton}
            icon="x"
            label=${(active ? 'Cancel ' : 'Remove from list: ') + (item.saved || item.name)}
            onClick=${() => onRemove(item.key)}
          />
        `
      }
      detail=${Detail({item, ...on})}
    />
  `;
}

// ITEMS as createUploads publishes them; TOUCH adds the button that offers a phone's camera.
export function FileUploads({items, touch, over, onFiles, onRemove, onRetry, onShare}) {
  return html`
    <div class="dx-files">
      <${DropZone} onFiles=${onFiles} over=${over}>
        <div class="dx-actions">
          <${FilePick} icon="upload" onFiles=${onFiles}>Choose files<//>
          ${
            touch &&
            html`
              <${FilePick} accept="image/*" onFiles=${onFiles}>Photo or camera<//>
            `
          }
        </div>
        <p class="dx-note">
          ${touch ? '' : 'Or drop them here. '}${`Up to ${sizeText(MAX_BYTES)} each, saved in the session's working directory.`}
        </p>
      <//>
      ${
        items.length > 0 &&
        html`
          <${List}>
            ${items.map(
              (item) => html`
                <${Upload} key=${item.key} item=${item} onRemove=${onRemove} onRetry=${onRetry} onShare=${onShare} />
              `,
            )}
          <//>
        `
      }
    </div>
  `;
}
