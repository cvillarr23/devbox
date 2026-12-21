import {html} from './html.js';
import {Icon} from './icons.js';

// The one bar at the top of every page: brand, a breadcrumb, then grouped actions on the right.
// Group actions with <span class="tgrp"> and separate groups with <span class="div">.
export function TopBar({crumb, children}) {
  return html`<div class="dx-topbar"><span class="brand"><${Icon} n="terminal"/>devbox</span>${crumb && html`<span class="crumb">${crumb}</span>`}<span class="sp"></span>${children}</div>`;
}
