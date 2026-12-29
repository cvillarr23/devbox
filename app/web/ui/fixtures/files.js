import {html} from '../base/html.js';
import {FileUploads} from '../widgets/files/files.js';
import {HOSTILE} from './data.js';

const noop = () => {};
const MiB = 1024 * 1024;
const item = (key, extra) => ({key, name: 'checkout-error.png', size: 3.4 * MiB, sent: 0, shares: {}, ...extra});
const done = (key, extra = {}) =>
  item(key, {
    state: 'done',
    saved: 'checkout-error.png',
    path: '/work/web/.devbox-uploads/ui-369/checkout-error.png',
    ...extra,
  });
const box = (props) => html`
  <div class="dx-section">
    <${FileUploads} items=${[]} onFiles=${noop} onRemove=${noop} onRetry=${noop} onShare=${noop} ...${props} />
  </div>
`;

export const files = {
  name: 'Files',
  note: 'A drop zone with a file picker, then a row for each upload: its progress, what failed, or its path and what to do with it',
  states: {
    empty: () => box({}),
    touch: () => box({touch: true}),
    'file over it': () => box({over: true}),
    uploading: () =>
      box({
        items: [
          item(1, {state: 'uploading', sent: 1.25 * MiB}),
          item(2, {name: 'server.log', size: 48200, state: 'queued'}),
          item(3, {name: 'old.log', state: 'cancelling'}),
        ],
      }),
    done: () => box({items: [done(1)]}),
    'passed on': () =>
      box({
        items: [
          done(1, {shares: {message: 'done', notes: 'busy'}}),
          done(2, {shareError: 'Could not message the agent: target offline'}),
        ],
      }),
    failed: () =>
      box({
        items: [
          item(1, {state: 'failed', sent: MiB, error: 'target offline'}),
          item(2, {
            name: 'screen-recording.mov',
            size: 80 * MiB,
            state: 'failed',
            tooLarge: true,
            error: 'larger than 25 MiB',
          }),
        ],
      }),
    'long name': () =>
      box({
        items: [
          done(1, {
            saved: 'a-very-long-screenshot-name-'.repeat(5) + '.png',
            path: '/work/web/.devbox-uploads/ui-369/' + 'a-very-long-screenshot-name-'.repeat(5) + '.png',
          }),
        ],
      }),
    hostile: () => box({items: [item(1, {name: HOSTILE, state: 'failed', error: HOSTILE})]}),
  },
};
