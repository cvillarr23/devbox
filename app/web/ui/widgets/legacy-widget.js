// Today's widgets (registerWidget({id, title, mount})) as a component, so the widget host
// (app/web/pages/widget-host.js) renders them in a widget-shell unchanged. mount(el, ctx) runs once into this element; a
// function it returns, or widget.unmount, runs on teardown. A throw or rejected promise shows
// the same "Widget failed:" line the view page shows.
import {useEffect, useRef, useState} from 'preact/hooks';
import {html} from '../base/html.js';

// Runs MOUNT and returns its teardown, reporting a failure through FAIL.
export function mountLegacy(widget, el, ctx, fail) {
  let result;
  try {
    result = widget.mount(el, ctx);
  } catch (e) {
    fail(e);
  }
  if (result && typeof result.then === 'function') {
    let dispose = null,
      gone = false;
    result.then((r) => {
      if (typeof r === 'function') {
        if (gone) r();
        else dispose = r;
      }
    }, fail);
    return () => {
      gone = true;
      if (dispose) dispose();
      if (widget.unmount) widget.unmount(el, ctx);
    };
  }
  return () => {
    if (typeof result === 'function') result();
    if (widget.unmount) widget.unmount(el, ctx);
  };
}

export function LegacyWidget({widget, ctx}) {
  const el = useRef(null);
  const [error, setError] = useState(null);
  useEffect(() => mountLegacy(widget, el.current, ctx, setError), [widget]);
  return html`
    <div class="dx-legacy">
      ${
        error &&
        html`
          <div class="widget-error">Widget failed: ${(error && error.message) || String(error)}</div>
        `
      }
      <div class="body" ref=${el}></div>
    </div>
  `;
}
