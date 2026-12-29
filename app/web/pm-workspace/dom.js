// The workspace's small DOM helpers: text-only elements and JSON posts.
export const el = (tag, text, cls) => {
  const e = document.createElement(tag);
  if (text !== undefined) e.textContent = text;
  if (cls) e.className = cls;
  return e;
};

// POST BODY as JSON; resolves to {ok, status, data}. A network failure rejects.
export async function post(path, body) {
  const res = await fetch(path, {
    method: 'POST',
    headers: {'Content-Type': 'application/json'},
    body: JSON.stringify(body || {}),
  });
  const data = await res.json().catch(() => ({}));
  return {ok: res.ok, status: res.status, data};
}
