// Just enough DOM for Preact to mount a page in node and run its effects: elements, text, attributes and
// event listeners. No layout, parsing or selectors.

class Node {
  constructor() {
    this.childNodes = [];
    this.parentNode = null;
  }
  get firstChild() {
    return this.childNodes[0] || null;
  }
  get nextSibling() {
    const s = this.parentNode?.childNodes;
    return (s && s[s.indexOf(this) + 1]) || null;
  }
  insertBefore(node, before) {
    node.parentNode?.removeChild(node);
    const at = before ? this.childNodes.indexOf(before) : this.childNodes.length;
    this.childNodes.splice(at, 0, node);
    node.parentNode = this;
    return node;
  }
  appendChild(node) {
    return this.insertBefore(node, null);
  }
  removeChild(node) {
    this.childNodes.splice(this.childNodes.indexOf(node), 1);
    node.parentNode = null;
    return node;
  }
  contains(node) {
    return node === this || this.childNodes.some((c) => c.contains(node));
  }
  get textContent() {
    return this.childNodes.map((c) => c.textContent).join('');
  }
}

class Text extends Node {
  constructor(data) {
    super();
    this.nodeType = 3;
    this.data = String(data);
  }
  get textContent() {
    return this.data;
  }
}

class Element extends Node {
  constructor(name) {
    super();
    Object.assign(this, {
      nodeType: 1,
      localName: name,
      nodeName: name.toUpperCase(),
      attrs: {},
      listeners: {},
      style: {setProperty() {}},
      onclick: null,
      onchange: null,
    });
    if (name === 'select') this.value = '';
  }
  setAttribute(k, v) {
    this.attrs[k] = String(v);
  }
  getAttribute(k) {
    return this.attrs[k] ?? null;
  }
  removeAttribute(k) {
    delete this.attrs[k];
  }
  addEventListener(type, fn) {
    this.listeners[type] = fn;
  }
  removeEventListener(type) {
    delete this.listeners[type];
  }
  focus() {}
  querySelector() {
    return null;
  }
  querySelectorAll() {
    return [];
  }
  emit(type) {
    this.listeners[type].call(this, {type, target: this, preventDefault() {}, stopPropagation() {}});
  }
  /** Every element under this one, itself included, that passes TEST. */
  all(test) {
    return [
      ...(test(this) ? [this] : []),
      ...this.childNodes.flatMap((c) => (c instanceof Element ? c.all(test) : [])),
    ];
  }
}

/** Puts a fake page at URL into the globals, with one element of id ROOT_ID. Returns that element. */
export function installDom(url, rootId) {
  const body = new Element('body');
  const root = body.appendChild(new Element('div'));
  globalThis.document = {
    body,
    head: new Element('head'),
    documentElement: new Element('html'),
    activeElement: body,
    visibilityState: 'visible',
    createElement: (name) => new Element(name),
    createElementNS: (ns, name) => new Element(name),
    createTextNode: (data) => new Text(data),
    getElementById: (id) => (id === rootId ? root : null),
    querySelector: () => null,
    querySelectorAll: () => [],
    addEventListener() {},
    removeEventListener() {},
  };
  // the page chrome's needs-you count: a worker that never answers
  globalThis.SharedWorker = class {
    port = {postMessage() {}, start() {}};
  };
  globalThis.addEventListener = () => {};
  globalThis.location = new URL(url);
  globalThis.history = {
    replaceState: (state, title, next) => {
      globalThis.location = new URL(next);
    },
  };
  return root;
}
