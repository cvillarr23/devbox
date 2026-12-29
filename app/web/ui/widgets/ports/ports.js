// The Ports widget's list: each TCP port the session's processes listen on, who can reach it, and
// the ways to see it. `ports` is GET /api/sessions/{name}/ports' list: undefined while loading,
// null when the session's host can't be read. The command is the agent's text, so it renders plain.
import {html} from '../../base/html.js';
import {Icon} from '../../base/icons.js';
import {Badge} from '../../base/badge.js';
import {Button} from '../../base/button.js';
import {Tip} from '../../base/tip.js';
import {Empty, ErrorRetry, Loading} from '../../base/states.js';
import {List, Row} from '../../containers/list.js';

const SCOPES = {
  loopback: {
    label: 'local only',
    tone: '',
    why: (address) => `Bound to ${address}: only its own machine reaches it directly.`,
  },
  all: {
    label: 'all interfaces',
    tone: 'soon',
    why: (address) => `Bound to ${address}: that machine's network reaches it without devbox's token.`,
  },
};

// Only the gateway's stable preview path becomes a link.
const STABLE = /^\/preview\/[\w-]+\/\d+$/;

function Scope({scope, address}) {
  const s = SCOPES[scope] || SCOPES.loopback;
  return html`
    <${Tip} text=${s.why(address)} label=${`${s.label}. ${s.why(address)}`} side="top" align="end">
      <${Badge} tone=${s.tone}>${s.label}<//>
    <//>
  `;
}

function Actions({port, preview, chrome, opening, onChrome}) {
  return html`
    <div class="tags">
      ${
        STABLE.test(preview.path) &&
        html`
          <a
            class="dx-btn sm"
            href=${preview.path}
            target="_blank"
            rel="noopener noreferrer"
            aria-label=${`Preview port ${port}`}
          >
            <${Icon} n="ext" />
            Preview
          </a>
        `
      }
      ${
        chrome &&
        html`
          <${Button}
            size="sm"
            variant="ghost"
            loading=${opening}
            aria-label=${`Open port ${port} in devbox's Chrome`}
            onClick=${() => onChrome(port)}
          >
            Open in devbox's Chrome
          <//>
        `
      }
    </div>
  `;
}

export function PortsList({ports, previews, chrome, error, status, opening, onRetry, onChrome}) {
  const failed =
    error &&
    html`
      <${ErrorRetry} text=${error} onRetry=${onRetry} />
    `;
  if (ports === undefined)
    return (
      failed ||
      html`
        <${Loading} rows=${2} />
      `
    );
  if (ports === null)
    return html`
      ${failed}
      <${Empty} title="Ports can't be read on this session's host." />
    `;
  const off = previews && !previews.enabled && previews.reason;
  return html`
    ${failed}
    ${
      status &&
      html`
        <div class="dx-empty" role="status">${status}</div>
      `
    }
    ${
      off &&
      ports.length > 0 &&
      html`
        <${Empty} title=${`Previews are off. ${off}.`} />
      `
    }
    ${
      ports.length === 0
        ? html`
            <${Empty} title="Nothing in this session is listening." />
          `
        : html`
            <${List}>
              ${ports.map(
                (p) => html`
                  <${Row}
                    key=${p.address + ':' + p.port}
                    title=${`Port ${p.port}`}
                    meta=${p.command}
                    trail=${html`
                      <${Scope} scope=${p.scope} address=${p.address} />
                    `}
                    detail=${html`
                      ${
                        !off &&
                        p.preview.reason &&
                        html`
                          <div class="lbl">${p.preview.reason}</div>
                        `
                      }
                      <${Actions}
                        port=${p.port}
                        preview=${p.preview}
                        chrome=${chrome}
                        opening=${opening === p.port}
                        onChrome=${onChrome}
                      />
                    `}
                  />
                `,
              )}
            <//>
          `
    }
  `;
}
