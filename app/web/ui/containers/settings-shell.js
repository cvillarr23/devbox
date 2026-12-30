// A settings page in two panes: categories on the left, the picked category's cards on the right. On a
// phone it is one pane at a time, list then detail; the pane out of view is inert, so keys and screen
// readers never land in it. ServiceList is the pane for a list of things you connect or configure one
// by one (agent CLIs, outside services), each row opening to its settings.
import {useEffect, useState} from 'preact/hooks';
import {html, cx} from '../base/html.js';
import {Icon} from '../base/icons.js';
import {Input} from '../base/fields.js';
import {Badge} from '../base/badge.js';

// Matches the density breakpoint in boot.js and the menu's action sheet.
const PHONE = '(max-width: 700px)';

function usePhone() {
  const query = typeof matchMedia === 'function' ? matchMedia(PHONE) : null;
  const [phone, setPhone] = useState(!!query && query.matches);
  useEffect(() => {
    if (!query) return undefined;
    const change = () => setPhone(query.matches);
    query.addEventListener('change', change);
    return () => query.removeEventListener('change', change);
  }, []);
  return phone;
}

// nav: the CategoryNav. detail: the phone shows the pane rather than the list (the desktop shows both).
// title heads the pane; header is a line under it; banner sticks to the top of the pane as it scrolls;
// backHref is where the phone's Back link goes, or null for a page with a Back button of its own.
export function SettingsShell({nav, title, header, banner, detail, backHref = '#', children}) {
  const phone = usePhone();
  return html`
    <div class=${cx('dx-settings', detail ? 'detail' : 'list')}>
      <div class="nav" inert=${phone && detail}>${nav}</div>
      <div class="pane" inert=${phone && !detail}>
        ${
          banner &&
          html`
            <div class="banner">${banner}</div>
          `
        }
        <div class="ph">
          ${
            backHref &&
            html`
              <a class="back" href=${backHref}>
                <${Icon} n="left" />
                Settings
              </a>
            `
          }
          ${
            title &&
            html`
              <h1>${title}</h1>
            `
          }${header}
        </div>
        ${children}
      </div>
    </div>
  `;
}

function CategoryLink({category, current, hits, filtering}) {
  const here = category.id === current;
  return html`
    <a
      class=${cx('cat', filtering && !hits && 'none')}
      href=${'#' + category.id}
      aria-current=${here ? 'page' : undefined}
    >
      <${Icon} n=${category.icon} />
      <span class="tx">
        <span class="nm">${category.label}</span>
        <span class="sm">${category.summary}</span>
      </span>
      ${
        filtering
          ? html`
              <span class="n">
                ${hits || 0}
                <span class="dx-sr">${' '}matches</span>
              </span>
            `
          : html`
              <span class="go"><${Icon} n="right" /></span>
            `
      }
    </a>
  `;
}

// categories: [{id, label, icon, summary}]; current: the picked id. groups: the picked category's
// [{id, title}], listed under it as jump links that call onGroup(id). hits: {categoryId: count} while
// FILTER has text, which dims a category with none.
export function CategoryNav({categories, current, groups = [], onGroup, filter = '', onFilter, hits = {}}) {
  const filtering = filter.trim() !== '';
  const jump = (id) => (e) => {
    e.preventDefault();
    if (onGroup) onGroup(id);
  };
  return html`
    <nav class="dx-catnav" aria-label="Settings categories">
      <div class="find">
        <${Icon} n="search" />
        <${Input}
          id="settings-filter"
          type="search"
          label="Filter settings"
          placeholder="Filter settings"
          value=${filter}
          onInput=${onFilter}
        />
      </div>
      <ul>
        ${categories.map(
          (c) => html`
            <li key=${c.id}>
              <${CategoryLink} category=${c} current=${current} hits=${hits[c.id]} filtering=${filtering} />
              ${
                c.id === current &&
                !filtering &&
                groups.length > 1 &&
                html`
                  <ul class="groups">
                    ${groups.map(
                      (g) => html`
                        <li key=${g.id}><a href=${'#' + c.id + '/' + g.id} onClick=${jump(g.id)}>${g.title}</a></li>
                      `,
                    )}
                  </ul>
                `
              }
            </li>
          `,
        )}
      </ul>
    </nav>
  `;
}

// A titled list of ServiceRows.
export function ServiceList({title, children}) {
  return html`
    <section class="dx-services">
      ${
        title &&
        html`
          <h2 class="hd">${title}</h2>
        `
      }
      <ul>
        ${children}
      </ul>
    </section>
  `;
}

// One service: icon, name, status badge and a one-line summary on a button that opens its body. A row
// with no body is not a button. id lands on the row, so a deep link can scroll to it.
export function ServiceRow({id, name, icon = 'plug', status, summary, open, onToggle, children}) {
  const has = children != null && children !== false;
  const inner = html`
    <${Icon} n=${icon} />
    <span class="tx">
      <span class="nm">${name}</span>
      ${
        summary &&
        html`
          <span class="sm">${summary}</span>
        `
      }
    </span>
    ${
      status &&
      html`
        <${Badge} tone=${status.tone}>${status.text}<//>
      `
    }${
      has &&
      html`
        <span class="tw"><${Icon} n="chev" /></span>
      `
    }
  `;
  return html`
    <li class=${cx('dx-service', open && 'open')} id=${id}>
      ${
        has
          ? html`
              <button
                type="button"
                class="sh"
                aria-expanded=${String(!!open)}
                onClick=${() => onToggle && onToggle(!open)}
              >
                ${inner}
              </button>
            `
          : html`
              <div class="sh">${inner}</div>
            `
      }
      ${
        has &&
        open &&
        html`
          <div class="sb">${children}</div>
        `
      }
    </li>
  `;
}
