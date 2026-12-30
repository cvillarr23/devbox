// The Rust core's commands for the control socket (desktop/app/src/control/page.rs). Only this file talks
// to it.
const tauri = () => window.__TAURI__.core;

export const core = {
  /** Calls ONQUESTION with {id, method, params} for each request about the panes. */
  watch: async (onQuestion) => {
    const channel = new (tauri().Channel)();
    channel.onmessage = onQuestion;
    await tauri().invoke('control_watch', {channel});
  },
  /** ANSWER is {result} or {error: {code, message}}. */
  reply: async (id, answer) => tauri().invoke('control_reply', {id, ...answer}),
};
