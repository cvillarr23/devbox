// Only http(s) links leave the dashboard; anything else (javascript:, data:) renders as text.
export const safeUrl = (u) => (typeof u === 'string' && /^https?:\/\//i.test(u) ? u : '');
