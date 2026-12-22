// The PM workspace's bridge to the Needs-me components: workspace.js is a classic script, so
// view.html imports this module and hands it over as window.devboxNeeds. It carries the model's
// functions (rows, treeCount, apply …) and renderPanel, which draws PmNeeds into a plain element.
import {h, render} from 'preact';
import {PmNeeds} from './needs.js';

export * from './needs-model.js';

// Draws (or redraws) the panel into EL; calling it again with new props updates in place.
export function renderPanel(el, props) {
  render(h(PmNeeds, props), el);
}
