// The shared worker behind attention-feed.js: one /api/events connection for every open dashboard tab,
// so tabs don't each hold a stream (a browser allows only six connections to a host over HTTP/1.1).
import {createFeed} from './attention-feed-core.js';

const ports = new Set();
let count = -1;
createFeed((msg) => {
  if ('count' in msg) count = msg.count;
  for (const port of ports) port.postMessage(msg);
});

self.onconnect = (e) => {
  const port = e.ports[0];
  ports.add(port);
  port.onmessage = (m) => {
    if (m.data === 'bye') ports.delete(port);
  };
  if (count >= 0) port.postMessage({count});
  port.start();
};
