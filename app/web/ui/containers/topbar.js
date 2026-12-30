import {html} from '../base/html.js';
import {Button, IconButton} from '../base/button.js';
import {openReport} from '../app/report-dialog.js';
import {mascotArt} from '../app/mascot.js';

// The one bar at the top of every page: brand (the way home), a breadcrumb, then grouped actions on the right.
// Group actions with <span class="tgrp"> and separate groups with <span class="div">.
export function TopBar({crumb, children}) {
  return html`
    <div class="dx-topbar">
      <a class="brand" href="/" aria-label="devbox, all sessions" title="All sessions">
        <svg
          class="mark"
          viewBox="0 0 16 16"
          shape-rendering="crispEdges"
          aria-hidden="true"
          dangerouslySetInnerHTML=${{__html: mascotArt()}}
        />
        devbox
      </a>
      ${
        crumb &&
        html`
          <span class="crumb">${crumb}</span>
        `
      }
      <span class="sp"></span>
      ${children}
    </div>
  `;
}

// New session, Stats, Settings and Report: the actions every page's bar ends with.
export function PageActions({onNew}) {
  return html`
    <${Button} variant="primary" icon="plus" onClick=${onNew}>New session<//>
    <${IconButton}
      icon="chart"
      label="Usage and cost stats"
      onClick=${() => {
        location.href = '/stats';
      }}
    />
    <${IconButton}
      icon="sliders"
      label="Settings"
      onClick=${() => {
        location.href = '/settings';
      }}
    />
    <${IconButton} icon="flag" label="Report a problem" onClick=${() => openReport()} />
  `;
}
