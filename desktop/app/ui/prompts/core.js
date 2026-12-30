// The Rust core's commands for prompts and their setting. Only this file talks to them.
const invoke = (name, args) => window.__TAURI__.core.invoke(name, args);

export const core = {
  /** Resolves to {status, data}: what the gateway said. */
  answer: ({gateway, uid}, promptId, answer) => invoke('prompt_answer', {gateway, uid, promptId, answer}),
  settings: () => invoke('prompt_settings'),
  saveSettings: (settings) => invoke('prompt_settings_save', {settings}),
};
