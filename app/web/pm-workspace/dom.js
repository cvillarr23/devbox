// The workspace's small DOM helpers: text-only elements, buttons, JSON posts and keyed card lists.
export const el = (tag, text, cls) => {
  const e = document.createElement(tag);
  if (text !== undefined) e.textContent = text;
  if (cls) e.className = cls;
  return e;
};

// Puts ITEMS ([{key, sig, build}], in order) in BOX, building only the ones whose sig changed. An
// unchanged card keeps its DOM node, so a tap on it survives a patch to any other card or node.
export function reconcile(box, items) {
  const old = box.cards || new Map();
  const kept = [...old.keys()];
  box.cards = new Map(items.map(({key, sig, build}) => {
    const was = old.get(key);
    return [key, was && was.sig === sig && was.node.parentNode === box ? was : {sig, node: build()}];
  }));
  const keys = items.map((i) => i.key);
  const inPlace = keys.length === kept.length && keys.every((k, i) => k === kept[i] && box.children[i] === old.get(k).node);
  if (!inPlace) { box.replaceChildren(...[...box.cards.values()].map((c) => c.node)); return; }
  keys.forEach((k, i) => { const node = box.cards.get(k).node; if (box.children[i] !== node) box.children[i].replaceWith(node); });
}

// --- actions: shells, New child, links --------------------------------------
export function action(label, onclick) {
  const b = el('button', label, 'btn');
  b.type = 'button';
  b.onclick = onclick;
  return b;
}

export async function post(path, body) {
  const res = await fetch(path, {method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify(body || {})});
  const data = await res.json().catch(() => ({}));
  return {ok: res.ok, status: res.status, data};
}
