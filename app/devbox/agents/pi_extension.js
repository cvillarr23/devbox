/**
 * Managed Pi extension for devbox sessions.
 *
 * Loaded by path with --extension, so it never enters the user's Pi extension directory. It does
 * nothing unless devbox launched this Pi process. It reports normalized lifecycle events to the
 * devbox bridge and asks for devbox messages at session start, before a turn and before settling.
 * Any bridge failure is ignored: a devbox problem must not stop a Pi turn.
 */
import { spawnSync } from "node:child_process";
import { fileURLToPath } from "node:url";
import { resolve } from "node:path";

export const EXTENSION_VERSION = 1;
const BRIDGE_TIMEOUT_MS = 1500;
const SELF = fileURLToPath(import.meta.url);

/** Whether this process is the interactive Pi devbox launched, not a nested Pi or a standalone run. */
export function isActive(env = process.env, argv = process.argv, self = SELF) {
  if (!env.DEVBOX_SESSION || !/^[0-9]{1,6}$/.test(env.ZELLIJ_PANE_ID || "") || !env.DEVBOX_PI_BRIDGE) {
    return false;
  }
  const base = self.split("/").pop();
  return argv.some((arg) => {
    if (typeof arg !== "string") return false;
    if (arg === self || arg === base) return true;
    try {
      return resolve(arg) === resolve(self);
    } catch {
      return false;
    }
  });
}

function bridgeCommand(env) {
  try {
    const command = JSON.parse(env.DEVBOX_PI_BRIDGE || "[]");
    return Array.isArray(command) && command.length && command.every((part) => typeof part === "string")
      ? command
      : null;
  } catch {
    return null;
  }
}

function defaultBridge(args, input, env) {
  const command = bridgeCommand(env);
  if (!command) return null;
  const done = spawnSync(command[0], [...command.slice(1), ...args], {
    input: JSON.stringify(input),
    encoding: "utf8",
    timeout: BRIDGE_TIMEOUT_MS,
    killSignal: "SIGKILL",
    maxBuffer: 1024 * 1024,
    stdio: ["pipe", "pipe", "ignore"],
  });
  if (done.error || done.status !== 0 || !done.stdout) return null;
  try {
    const result = JSON.parse(done.stdout);
    return result && typeof result === "object" ? result : null;
  } catch {
    return null;
  }
}

function messageText(message) {
  if (!message) return "";
  const content = message.content;
  if (typeof content === "string") return content;
  if (Array.isArray(content)) {
    return content
      .filter((part) => part && part.type === "text" && typeof part.text === "string")
      .map((part) => part.text)
      .join("\n");
  }
  return "";
}

function errorText(value) {
  if (typeof value === "string") return value;
  if (value && typeof value === "object") {
    if (typeof value.errorMessage === "string") return value.errorMessage;
    if (Array.isArray(value.content)) return messageText(value);
  }
  return "";
}

function modelFields(model) {
  if (!model || typeof model.id !== "string") return {};
  return {
    model: `${model.provider || "unknown"}/${model.id}`,
    provider: model.provider,
  };
}

function modelOf(ctx) {
  return modelFields(ctx && ctx.model);
}

function sessionOf(ctx) {
  const manager = ctx && ctx.sessionManager;
  const id = manager && typeof manager.getSessionId === "function" ? manager.getSessionId() : "";
  const file = manager && typeof manager.getSessionFile === "function" ? manager.getSessionFile() : "";
  return { session_id: id || "", transcript_path: file || "", cwd: (ctx && ctx.cwd) || process.cwd() };
}

function bridgeFailure(env, what, error) {
  if (env.DEVBOX_STATUS_DEBUG) console.error(`devbox pi extension: ${what}:`, error);
}

/** Install the handlers into a Pi ExtensionAPI. Tests pass their own adapters. */
export function install(pi, options = {}) {
  const env = options.env || process.env;
  const active = options.active !== undefined
    ? options.active
    : isActive(env, options.argv || process.argv, options.self || SELF);
  if (!active) return false;
  const run = options.bridge || ((args, input) => defaultBridge(args, input, env));
  const say = (args, input) => {
    try {
      return run(args, input);
    } catch (error) {
      bridgeFailure(env, args[0] || "bridge", error);
      return null;
    }
  };
  const event = (kind, ctx, extra = {}) => {
    say(["pi-event"], {
      v: 1,
      kind,
      extension_version: EXTENSION_VERSION,
      ...sessionOf(ctx),
      ...modelOf(ctx),
      ...extra,
    });
  };
  const boundary = (kind, ctx) => {
    const result = say(["pi-boundary", "--boundary", kind], {
      ...sessionOf(ctx),
      ...modelOf(ctx),
    });
    return result && typeof result.text === "string" ? result : null;
  };
  let lastSummary = "";

  pi.on("session_start", async (event_, ctx) => {
    event("session_start", ctx);
    const start = boundary("start", ctx);
    if (start && start.text) {
      try {
        await pi.sendMessage({ customType: "devbox-messages", content: start.text, display: false });
      } catch (error) {
        bridgeFailure(env, "session_start inject", error);
      }
    }
  });

  pi.on("before_agent_start", (event_, ctx) => {
    const prompt = boundary("prompt", ctx);
    if (!prompt || !prompt.text) return undefined;
    return {
      message: { customType: "devbox-messages", content: prompt.text, display: false },
    };
  });

  pi.on("agent_start", (event_, ctx) => {
    lastSummary = "";
    event("turn_start", ctx);
  });

  pi.on("tool_execution_start", (event_, ctx) => {
    if (event_.parentToolCallId) return;
    event("tool_start", ctx, { tool: event_.toolName });
  });

  pi.on("tool_execution_end", (event_, ctx) => {
    if (event_.parentToolCallId) return;
    const extra = { tool: event_.toolName, failed: event_.isError === true };
    if (extra.failed) extra.error = errorText(event_.result);
    event("tool_end", ctx, extra);
  });

  pi.on("turn_end", (event_) => {
    const text = messageText(event_.message).trim();
    if (text) lastSummary = text.split("\n")[0].trim();
  });

  pi.on("session_compact", (event_, ctx) => {
    event("compact", ctx, { reason: event_.reason });
  });

  pi.on("model_select", (event_, ctx) => {
    event("model", ctx, modelFields(event_.model));
  });

  pi.on("agent_before_settle", (event_, ctx) => {
    const held = boundary("settle", ctx);
    if (!held || !held.text || !held.hold) return undefined;
    const earlier = Array.isArray(event_.entries) ? event_.entries : [];
    return {
      entries: [
        ...earlier,
        {
          type: "custom_message",
          customType: "devbox-messages",
          content: held.text,
          display: false,
        },
      ],
      continue: true,
    };
  });

  pi.on("agent_settled", (event_, ctx) => {
    const outcome = event_.aborted ? "aborted" : "completed";
    event("turn_end", ctx, { outcome, summary: outcome === "aborted" ? "" : lastSummary });
    lastSummary = "";
  });

  pi.on("session_shutdown", (event_, ctx) => {
    if (event_.reason === "quit") event("session_end", ctx);
  });

  return true;
}

export default function piDevboxExtension(pi) {
  return install(pi);
}
