// The JSON calls the Settings page makes; a failure throws the server's error text, with the
// response status and body on the error for callers that act on a 409.
export async function api(path, method = 'GET', body) {
  const response = await fetch(path, {
    method,
    headers: {'Content-Type': 'application/json'},
    body: body === undefined ? undefined : JSON.stringify(body),
  });
  const data = await response.json().catch(() => ({}));
  if (!response.ok) throw Object.assign(new Error(data.error || response.statusText), {status: response.status, data});
  return data;
}
