// The gateway requests the session dialogs and actions make. The dashboard uses these defaults;
// the desktop app passes its own functions so its page never calls a gateway itself.

const enc = encodeURIComponent;
const sessionPath = (session, rest = '') => '/api/sessions/' + enc(session.name) + rest;
const JSON_HEADERS = {'Content-Type': 'application/json'};

async function requestJson(url, options) {
  const r = await fetch(url, options);
  const data = (await r.json().catch(() => ({}))) || {};
  if (!r.ok) throw Object.assign(new Error(data.error || 'Request failed (' + r.status + ')'), {status: r.status});
  return data;
}

const post = (session, rest, body) =>
  requestJson(sessionPath(session, rest), {
    method: 'POST',
    headers: JSON_HEADERS,
    body: JSON.stringify(body || {}),
  });

export const gatewayCalls = {
  createSession: ({path, body}) =>
    requestJson(path, {method: 'POST', headers: JSON_HEADERS, body: JSON.stringify(body)}),
  listSessions: () => requestJson('/api/sessions'),
  openNeeds: (session) => requestJson(sessionPath(session, '/widgets/needs')),
  attention: (session, body) => post(session, '/attention', body),
  message: (session, body) => post(session, '/messages', body),
  input: (session, body) => post(session, '/input', body),
  reconnect: (session, body) => post(session, '/reconnect', body),
  kill: (session) => requestJson(sessionPath(session), {method: 'DELETE'}),
  saveSetting: (session, request) => requestJson(request.path, request.options),
  fetchJson: (url, options) => requestJson(url, options),
};
