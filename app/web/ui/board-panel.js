// The PM workspace's bridge to the board components: workspace.js is a classic script, so
// view.html imports this module and hands it over as window.devboxBoard. It carries the model's
// functions (hasBoard, signature, orderItems …) and renderBoard, which draws WorkBoard into a plain element.
import {h, render} from 'preact';
import {WorkBoard} from './board.js';

export * from './board-model.js';

// Draws (or redraws) the board into EL; calling it again with new props updates in place.
export function renderBoard(el, props) {
  render(h(WorkBoard, props), el);
}

// Unmounts the board from EL, so nothing in it (a retry countdown) runs while it is not shown.
export function clearBoard(el) {
  render(null, el);
}
