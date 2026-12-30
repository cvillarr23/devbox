// Draws a gateway's screen. The only file that knows noVNC.
import RFB from '/static/vendor/novnc/core/rfb.js';
import {releaseOnLeave} from './held-keys.js';

/** What noVNC does on a key that goes up, for one whose own event went elsewhere. */
const releaseIn = (canvas) => (key) => canvas.dispatchEvent(new KeyboardEvent('keyup', key));

/**
 * Draws what comes through CHANNEL into HOST, scaled to fit. ONEND is called when noVNC gives up. The
 * clipboards stay apart, because a page in that browser must not write to the user's.
 */
export function drawScreen(host, channel, onEnd) {
  const box = host.appendChild(document.createElement('div'));
  box.className = 'browser-screen';
  const rfb = new RFB(box, channel);
  rfb.scaleViewport = true;
  rfb.background = 'transparent';
  rfb.addEventListener('disconnect', onEnd);
  releaseOnLeave(box, releaseIn(box.querySelector('canvas')));
  const disconnect = () => {
    rfb.disconnect();
    host.removeChild(box);
  };
  return {focus: () => rfb.focus(), disconnect};
}
