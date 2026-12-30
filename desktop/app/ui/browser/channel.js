// The core's connection in the shape of a WebSocket, which is what noVNC can use instead of an address.

/**
 * SEND gets the bytes that go to the screen. Gives {channel, receive, end}: `channel` is noVNC's, and the
 * other two pass on what the core says.
 */
export function screenChannel(send) {
  function finish() {
    if (channel.readyState === 'closed') return false;
    channel.readyState = 'closed';
    return true;
  }
  const channel = {
    binaryType: 'arraybuffer',
    protocol: '',
    readyState: 'open',
    onopen: null,
    onmessage: null,
    onerror: null,
    onclose: null,
    /** A copy, because noVNC writes the next message into the same buffer. */
    send(bytes) {
      if (channel.readyState === 'open') send(bytes.slice());
    },
    /** As with a WebSocket, `onclose` comes later: noVNC isn't ready for it during the call. */
    close() {
      if (finish()) queueMicrotask(() => channel.onclose?.({}));
    },
  };
  return {
    channel,
    receive: (data) => channel.readyState === 'open' && channel.onmessage?.({data}),
    end: () => {
      if (finish()) channel.onclose?.({});
    },
  };
}
