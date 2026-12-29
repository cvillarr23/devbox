// The session settings panel's pure parts: its switches, workflow choices and the request each change sends.

export const AUTO_SETTINGS = [
  {key: 'auto_nudge', label: 'Auto-nudge when stalled', hint: 'Message the agent once each time it stalls.'},
  {
    key: 'auto_approve_plans',
    label: 'Auto-approve plans',
    hint: "Answer the agent's plan prompts without asking you. Other prompts still ask.",
  },
];

export const WORKFLOWS = [
  {value: 'auto', label: 'Infer it'},
  {value: 'ticket', label: 'Ticket'},
  {value: 'spike', label: 'Spike'},
  {value: 'pm', label: 'PM'},
  {value: 'none', label: 'None'},
];

// The workflow the select shows: the one in force (recorded or inferred).
export const workflowChoice = (session) => (session.attention && session.attention.workflow) || 'auto';

// A switch change as a request: PATCH the session's meta.
export const metaRequest = (session, key, value) => ({
  path: '/api/sessions/' + encodeURIComponent(session.name) + '/meta',
  options: {method: 'PATCH', headers: {'Content-Type': 'application/json'}, body: JSON.stringify({[key]: value})},
});

// A workflow change as a request: the attention action, sent with the rev the panel last saw.
export const workflowRequest = (session, workflow) => ({
  path: '/api/sessions/' + encodeURIComponent(session.name) + '/attention',
  options: {
    method: 'POST',
    headers: {'Content-Type': 'application/json'},
    body: JSON.stringify({
      action: 'workflow',
      workflow,
      ...(session.attention && session.attention.rev != null ? {base_rev: session.attention.rev} : {}),
    }),
  },
});
