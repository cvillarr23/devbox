"""Start a child session: validate arguments, make a worktree, launch the agent.

Shared by the gateway (local targets) and the remote helper (managed targets),
so the same checks and the same Zellij layout apply on both sides of the relay.
"""
import contextlib
import json
import os
import re
import signal
import subprocess
import threading
import time
from pathlib import Path

from devbox.install import bootstrap
from devbox.agents import agent_state
from devbox.store import devbox_store as store
from devbox.store import pane_layouts
from devbox.store import work_items
from devbox.agents import pane_input
from devbox.agents import prompt_templates
from devbox import usage
from devbox.messaging import messages
from devbox.secrets import key_ref
from devbox.secrets import secrets_config
from devbox.store import providers
from devbox.store import settings_registry
from devbox.store import user_config
from devbox.paths import APP_ROOT

ROOT = APP_ROOT
AGENTS = ("claude", "codex")
CLAUDE_MODELS = ("opus", "sonnet", "haiku")
EFFORTS = {"claude": ("low", "medium", "high", "xhigh", "max"),
           "codex": ("minimal", "low", "medium", "high", "xhigh")}
PERMISSION_MODES = ("plan", "auto")
# What a Claude spawn gets with no mode named. Claude 2.1.358 itself starts in auto mode; naming it keeps the
# default from changing with the next Claude release.
DEFAULT_PERMISSION_MODE = "auto"
# Modes a resumed Claude is put back into: wider than what spawn offers, since the user
# may have switched. bypassPermissions is left out so a restart never turns it back on.
RESUME_PERMISSION_MODES = PERMISSION_MODES + ("default", "manual", "acceptEdits", "dontAsk")
CODEX_MODEL_RE = re.compile(r"^[A-Za-z0-9._-]{1,64}$")
# A model id on a provider: wider than CODEX_MODEL_RE for OpenRouter's "z-ai/glm-5" and Ollama's "qwen3:32b".
# It reaches Claude Code through the environment only, never a shell line.
PROVIDER_MODEL_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:/@+-]{0,127}$")
BRANCH_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._/-]{0,127}$")
MAX_PROMPT = 100_000
WATCH_SINCE = (0, 44)  # the first Zellij with `zellij watch`
# The built-in attention workflows (runtime/attention.py, which is not in the helper bundle); test_attention keeps them in step.
WORKFLOWS = ("ticket", "spike", "pm", "none")


def plan(args, provider=None):
    """Validate spawn arguments and return them with defaults filled in. PROVIDER is the record (registry_provider,
    provider_of) of the provider the session runs on, None for the Claude plan."""
    agent = args.get("agent") or "claude"
    if agent not in AGENTS:
        raise ValueError("agent must be one of: " + ", ".join(AGENTS))
    model = _provider_model(provider, args.get("model")) if provider else _model(agent, args.get("model"))
    result = {"agent": agent, "model": model, "effort": "" if provider else effort(agent, args.get("effort")),
              "permission_mode": _permission_mode(agent, args.get("permission_mode")),
              "prompt": _prompt(args.get("prompt")), "worktree": _branch(args.get("worktree")),
              "cwd": args.get("cwd") or "", "environment": args.get("environment") or "local",
              "name": args.get("name") or "", "issue": _issue(args.get("issue")),
              "workflow": _workflow(args.get("workflow")),
              "auto_nudge": args.get("auto_nudge") is True, "auto_approve_plans": args.get("auto_approve_plans") is True}
    if result["name"] and not store.valid_new_name(result["name"]):
        raise ValueError("Use 1-64 letters, numbers, underscores or hyphens for the name")
    if result["cwd"] and result["worktree"]:
        raise ValueError("Use --cwd or --worktree, not both")
    result.update(_provider_fields(provider, model))
    return result


def _provider_fields(provider, model):
    """What spawn.json records of the provider: id, URL and key reference, never the key."""
    if not provider:
        return {key: "" for key in agent_state.PROVIDER_KEYS}
    return {"provider": provider["provider"], "base_url": provider["base_url"], "key_ref": provider["key_ref"],
            "small_model": provider["small_model"] or model}


def registry_provider(ident):
    """IDENT's Settings entry as the provider record a new session starts on (see provider_of)."""
    if not isinstance(ident, str) or not providers.ID.fullmatch(ident):
        raise ValueError("--provider is a provider id from Settings, Providers, or %s for the Claude plan" % providers.PLAN)
    config = providers.load().get(ident)
    if config is None:
        raise ValueError("Unknown provider %s; add it in Settings, Providers" % ident)
    if not config.get("anthropic_url"):
        raise ValueError("Provider %s has no anthropic_url, so it can't run Claude Code" % ident)
    return {"provider": ident, "base_url": config["anthropic_url"], "key_ref": config.get("key") or "",
            "model": config.get("model") or "", "small_model": config.get("small_model") or "",
            "context": config.get("context")}


def provider_of(spawned):
    """The provider a spawn.json or resume.json names, checked against its Settings entry; None for the plan.

    The session's own agent can write those files, so only the provider id and model are taken from them. The
    URL and key reference come from the Settings entry, and must equal the ones recorded: a record that names
    another (rewritten, or the entry changed since) is a ValueError, so no key goes to a URL the user didn't
    configure. A ValueError is never the plan either: a provider session must not quietly start on the user's
    Claude login."""
    ident = spawned.get("provider")
    if not ident:
        return None
    model, small = spawned.get("model"), spawned.get("small_model") or spawned.get("model")
    if not _recorded_names_ok(ident, model, small):
        raise ValueError("the provider this session was spawned on is recorded wrongly")
    config = providers.load().get(ident)
    if config is None:
        raise ValueError("provider %s is no longer in Settings, Providers" % ident)
    if not _matches_entry(spawned, config):
        raise ValueError("the URL or key reference recorded for provider %s is not the one in Settings, Providers" % ident)
    return {"provider": ident, "base_url": config["anthropic_url"], "key_ref": config.get("key") or "", "model": model,
            "small_model": small, "context": config.get("context")}


def given_provider(record):
    """The provider record a gateway sends a remote helper's ensure-session; None for the plan. It comes from the
    gateway's own session entry, which provider_of checked against Settings there, so here only its shape is
    checked."""
    ident = (record or {}).get("provider")
    if not ident:
        return None
    model, small = record.get("model"), record.get("small_model") or record.get("model")
    if not (_recorded_names_ok(ident, model, small) and _url_and_ref_ok(record)):
        raise ValueError("the gateway sent provider %s wrongly" % ident)
    return {"provider": ident, "base_url": record["base_url"], "key_ref": record.get("key_ref") or "", "model": model,
            "small_model": small, "context": None}


def _url_and_ref_ok(record):
    try:
        url = settings_registry.parse_url(record.get("base_url") if isinstance(record.get("base_url"), str) else "-")
        providers.parse_ref(record.get("key_ref") or None)
    except ValueError:
        return False
    return bool(url)


def _recorded_names_ok(ident, model, small):
    return (isinstance(ident, str) and bool(providers.ID.fullmatch(ident))
            and all(isinstance(m, str) and PROVIDER_MODEL_RE.match(m) for m in (model, small)))


def _matches_entry(spawned, config):
    """Whether the URL and key reference SPAWNED records are the provider entry CONFIG's, as registry_provider
    recorded them."""
    return (bool(config.get("anthropic_url")) and spawned.get("base_url") == config["anthropic_url"]
            and (spawned.get("key_ref") or "") == (config.get("key") or ""))


def _provider_model(provider, model):
    """The model a provider session runs: the one asked for, else the provider's default."""
    model = model or provider["model"]
    if not model:
        raise ValueError("Provider %s has no default model; pass --model" % provider["provider"])
    if not isinstance(model, str) or not PROVIDER_MODEL_RE.match(model):
        raise ValueError("invalid model name for provider %s" % provider["provider"])
    return model


def _workflow(name):
    """The attention workflow a spawned session starts with, or None to infer it."""
    if not name:
        return None
    if name not in WORKFLOWS:
        raise ValueError("--workflow must be one of: " + ", ".join(WORKFLOWS))
    return name


def _issue(issue):
    """The work item a spawned session starts with, or None."""
    if not issue:
        return None
    found = work_items.parse_issue(issue)
    if not found:
        raise ValueError("--issue must look like 12, owner/repo#12 or a Jira key like ACME-123")
    return found


def _model(agent, model):
    if not model:
        return ""
    if agent == "claude" and model not in CLAUDE_MODELS:
        raise ValueError("claude model must be one of: " + ", ".join(CLAUDE_MODELS))
    if agent == "codex" and not CODEX_MODEL_RE.match(model):
        raise ValueError("invalid codex model name")
    return model


def effort(agent, level):
    """LEVEL if it is on AGENT's allow-list, "" if unset; anything else is an error."""
    if not level:
        return ""
    if level not in EFFORTS[agent]:
        raise ValueError("%s effort must be one of: %s" % (agent, ", ".join(EFFORTS[agent])))
    return level


def effort_args(agent, level):
    """The command-line flag for a level already checked against the allow-list."""
    if level not in EFFORTS.get(agent, ()):
        return []
    return ["--effort", level] if agent == "claude" else ["-c", "model_reasoning_effort=" + level]


def autocompact_args(agent, count):
    """Codex takes its compaction limit as a flag; Claude takes it from the environment (autocompact_env)."""
    valid = isinstance(count, int) and not isinstance(count, bool) and usage.AUTOCOMPACT_MIN <= count <= usage.AUTOCOMPACT_MAX
    return ["-c", "model_auto_compact_token_limit=%d" % count] if agent == "codex" and valid else []


def _permission_mode(agent, mode):
    if not mode:
        return DEFAULT_PERMISSION_MODE if agent == "claude" else ""
    if agent != "claude":
        raise ValueError("--permission-mode is only supported for the claude agent")
    if mode not in PERMISSION_MODES:
        raise ValueError("permission mode must be one of: " + ", ".join(PERMISSION_MODES))
    return mode


def _prompt(prompt):
    if prompt is None:
        return ""
    if not isinstance(prompt, str) or len(prompt) > MAX_PROMPT or "\0" in prompt:
        raise ValueError("prompt must be text of at most %d characters" % MAX_PROMPT)
    return prompt


def _branch(branch):
    if not branch:
        return ""
    if (not isinstance(branch, str) or not BRANCH_RE.match(branch) or ".." in branch
            or branch.endswith(("/", ".lock"))):
        raise ValueError("invalid branch name")
    return branch


def child_name(parent, taken):
    """First free `<parent>-<n>` (or `spawn-<n>` for a parentless spawn)."""
    base = parent or "spawn"
    for n in range(1, 1000):
        candidate = ("%s-%d" % (base, n))[:64]
        if candidate not in taken:
            return candidate
    raise ValueError("no free session name; pass --name")


def _ready_when():
    """When a child runs `gh pr ready`, per `spawn.pr_flow`."""
    if settings_registry.get("spawn.pr_flow") == "ready_when_green":
        return ("as soon as it is done from your side and its checks pass, without waiting for a review; "
                "where Copilot review waits for ready PRs, a draft gets none")
    return "only when it is done from your side"


DONE_COMMAND = "`devbox-msg send parent --kind done \"%s\"`"


def _finish_clause():
    """How a child ends its work: with the wake filter, devbox reports a PR child finished, so only the old digest
    still needs every child to send done."""
    return "" if messages.wake_filter() else " Finish with " + DONE_COMMAND % "..." + "."


def _reports(session):
    """What devbox tells the parent about the child's PR, and when the child still sends done."""
    if not messages.wake_filter():
        return "devbox tells the parent about your review, checks and merge itself."
    return ("devbox tells the parent about your PR and CI itself, so send no update or done about it. With no PR, "
            "finish with %s." % (DONE_COMMAND % "<one line>"))


PM_LINE = ("As a PM, don't poll: the digest wakes you for decisions, and for anything else run "
           "`devbox watch child|pr|run ...` and end your turn. No until/sleep loops, and `gh pr view` only to read a "
           "PR you are reviewing.")


def child_prompt(prompt, parent, workflow=None):
    """Append the one context line that tells the child who spawned it, and for a PM (WORKFLOW pm) how it
    waits."""
    if not parent:
        return prompt
    session = parent.partition(":")[0]
    line = ("Your parent is `%s`. To ask it something, run `devbox-msg send parent --kind question \"...\"`. "
            "If you are blocked: `--kind blocker`.%s Open pull requests as drafts (`gh pr create --draft`) and mark "
            "one ready (`gh pr ready`) %s; %s To wait for a PR's checks, run `devbox wait-ci` and end your turn "
            "instead of polling. Messages for you arrive in your prompt; don't check the inbox."
            % (session, _finish_clause(), _ready_when(), _reports(session)))
    if workflow == "pm":
        line += " " + PM_LINE
    return (prompt.rstrip() + "\n\n" if prompt.strip() else "") + line


def worktree_path(repo, branch):
    return str(Path(repo).parent / ("%s-%s" % (Path(repo).name, re.sub(r"[^A-Za-z0-9._-]+", "-", branch))))


def create_worktree(cwd, branch):
    """`git worktree add` a sibling of the repo containing `cwd`; returns its path."""
    top = _git(cwd, "rev-parse", "--show-toplevel").strip()
    path = worktree_path(top, branch)
    if os.path.exists(path):
        raise ValueError("worktree path already exists: " + path)
    exists = subprocess.run(["git", "-C", top, "show-ref", "--verify", "--quiet", "refs/heads/" + branch]).returncode == 0
    _git(top, "worktree", "add", *(() if exists else ("-b", branch)), path, *((branch,) if exists else ()))
    common = _git(top, "rev-parse", "--path-format=absolute", "--git-common-dir").strip()
    inherit_folder_trust((top, str(Path(common).parent)), path)
    return path


def inherit_folder_trust(repos, path):
    """Mark a new worktree trusted for Claude when its repo (checkout or main worktree) already is, so the child skips the trust dialog.

    Never blanket trust: an untrusted repo still prompts. A missing, unparsable or
    symlinked ~/.claude.json is left alone, and failures never fail the spawn.
    """
    _mark_trusted(path, repos)


def _mark_trusted(path, repos):
    """Set hasTrustDialogAccepted for `path`; with `repos`, only if one of them is already trusted."""
    config = Path.home() / ".claude.json"
    try:
        if config.is_symlink() or not config.is_file():
            return
        content = json.loads(config.read_text())
        projects = content.get("projects")
        if not isinstance(projects, dict):
            return
        if repos is not None and not any(
                isinstance(projects.get(r), dict) and projects[r].get("hasTrustDialogAccepted") is True
                for r in repos):
            return
        entry = projects.get(path)
        if isinstance(entry, dict) and entry.get("hasTrustDialogAccepted") is True:
            return
        projects[path] = {**(entry if isinstance(entry, dict) else {}), "hasTrustDialogAccepted": True}
        bootstrap._backup_once(config)
        bootstrap._write_atomic(config, json.dumps(content, indent=2) + "\n")
    except (OSError, ValueError):
        pass


def trusted_roots(env=None):
    """Resolved DEVBOX_TRUSTED_ROOTS (colon-separated). Unset defaults to $DEVBOX_WORKSPACE on Kubernetes only; empty disables."""
    env = os.environ if env is None else env
    raw = env.get("DEVBOX_TRUSTED_ROOTS")
    if raw is None:
        if not env.get("KUBERNETES_SERVICE_HOST"):
            return []
        raw = env.get("DEVBOX_WORKSPACE", "/workspace")
    roots = []
    for item in raw.split(":"):
        if item.strip() and os.path.isabs(item.strip()):
            roots.append(os.path.realpath(item.strip()))
    return roots


def trust_under_roots(path, roots=None):
    """Mark `path` trusted for Claude when its real path is inside a trusted root. Never trusts outside the roots.

    Symlinks and `..` are resolved before the prefix check; the root itself counts.
    Same safety rules as inherit_folder_trust: a missing, unparsable or symlinked
    ~/.claude.json is left alone and failures never raise.
    """
    roots = trusted_roots() if roots is None else roots
    if not roots or not path:
        return
    real = os.path.realpath(path)
    if not any(real == r or real.startswith(r.rstrip("/") + "/") for r in roots):
        return
    _mark_trusted(real, None)


def remove_worktree(cwd, path):
    subprocess.run(["git", "-C", cwd, "worktree", "remove", "--force", path], capture_output=True)


def _git(cwd, *argv):
    done = subprocess.run(["git", "-C", cwd, *argv], capture_output=True, text=True)
    if done.returncode:
        raise ValueError("git %s failed: %s" % (argv[0], done.stderr.strip()[-500:] or "not a git repository"))
    return done.stdout


def agent_script(agent, model, mode, prompt_file, level="", autocompact=None):
    """Shell run in the agent pane. Only validated tokens and a state-dir path are inlined."""
    parts = [agent]
    if model:
        parts += ["--model" if agent == "claude" else "-m", model]
    if mode:
        parts += ["--permission-mode", mode]
    parts += effort_args(agent, level) + autocompact_args(agent, autocompact)
    command = " ".join(parts)
    # The prompt is read from a file so no prompt text is ever shell- or KDL-quoted.
    return '%s -- "$(cat %s)"; exec "${SHELL:-sh}"' % (command, _sh_quote(prompt_file))


def _sh_quote(text):
    return "'" + text.replace("'", "'\\''") + "'"


def _kdl(text):
    return '"' + text.replace("\\", "\\\\").replace('"', '\\"') + '"'


def layout(cwd, script, panes=None):
    """The Zellij layout of a session: the agent's pane, running SCRIPT (a shell when None) in CWD, and the side
    panes of PANES (see pane_layouts; three panes when None). With CWD None, Zellij uses its client's."""
    panes = panes or pane_layouts.BUILT_IN["three"]
    main = _main_tab(cwd, script, panes)
    return """layout {
    default_tab_template {
        pane size=1 borderless=true {
            plugin location="zellij:tab-bar"
        }
        children
        pane size=2 borderless=true {
            plugin location="zellij:status-bar"
        }
    }
    tab name="main" {
%s
    }
}
""" % "\n".join("        " + line for line in main)


def _main_tab(cwd, script, panes):
    """The lines of the tab's panes."""
    side = panes["side"]
    if not side:
        return _agent_pane(cwd, script, "")
    agent = _agent_pane(cwd, script, ' size="%d%%"' % panes["agent_width"])
    column = [line for pane in side for line in _side_pane(pane["command"])]
    return ['pane split_direction="vertical" {', *_indent(agent),
            '    pane split_direction="horizontal" size="%d%%" {' % (100 - panes["agent_width"]),
            *_indent(_indent(column)), "    }", "}"]


def _agent_pane(cwd, script, size):
    where = "" if cwd is None else " cwd=" + _kdl(cwd)
    if script is None:
        return ["pane" + size + where]
    return ["pane" + size + ' command="sh"' + where + " {", '    args "-c" ' + _kdl(script), "}"]


def _side_pane(command):
    if not command:
        return ["pane"]
    return ["pane {", '    command "sh"', '    args "-c" ' + _kdl(command), "    start_suspended false", "}"]


def _indent(lines):
    return ["    " + line for line in lines]


UUID_RE = re.compile(r"^[0-9a-fA-F]{8}(-[0-9a-fA-F]{4}){3}-[0-9a-fA-F]{12}$")
RESUME_HINT = "Could not resume; run '%s' to pick a conversation."


def resume_script(resume):
    """Shell for the main pane that continues the remembered conversation, or None.

    Everything inlined is validated here, since resume.json is plain data on disk.
    `--resume` only reopens the conversation and sends no prompt, so the pane runs it
    straight away; a failure drops to a shell with a hint.
    """
    agent, sid = resume.get("agent"), resume.get("session_id")
    if agent not in AGENTS or not isinstance(sid, str) or not UUID_RE.match(sid):
        return None
    model, mode = resume.get("model"), resume.get("permission_mode")
    # A provider session's model comes from its environment (provider_env).
    model = model if isinstance(model, str) and CODEX_MODEL_RE.match(model) and not resume.get("provider") else ""
    level = effort_args(agent, resume.get("effort")) + autocompact_args(agent, resume.get("autocompact"))
    if agent == "claude":
        command = ["claude", "--resume", sid]
        command += ["--model", model] if model else []
        command += ["--permission-mode", mode] if mode in RESUME_PERMISSION_MODES else []
        command += level
        picker = "claude --resume"
    else:
        command = ["codex", "resume"] + (["-m", model] if model else []) + level + [sid]
        picker = "codex resume"
    return '%s || echo %s; exec "${SHELL:-sh}"' % (" ".join(command), _sh_quote(RESUME_HINT % picker))


def existing_dir(cwd):
    """(cwd as given, cwd or its nearest existing parent, else $HOME)."""
    cwd = os.path.expanduser(cwd) if cwd else str(Path.home())
    target = Path(cwd)
    while not target.is_dir() and target != target.parent:
        target = target.parent
    if not target.is_absolute() or not target.is_dir():
        target = Path.home()
    return cwd, target


def enter_cwd(cwd):
    """chdir to cwd, or its nearest existing parent, else $HOME, with a one-line notice."""
    cwd, target = existing_dir(cwd)
    os.chdir(target)
    if str(target) != cwd:
        print(f'devbox: {cwd} no longer exists; starting in {target}', flush=True)


def color_env(env):
    """Default TERM/COLORTERM for zellij and its panes; a value the operator set wins.

    Nothing in the pod sets them and the zellij server (and every pane) inherits the
    environment of whoever created the session. xterm.js in ttyd handles 24-bit color.
    """
    for key, value in (("TERM", "xterm-256color"), ("COLORTERM", "truecolor")):
        if not env.get(key):
            env[key] = value
    return env


def autocompact_for(workflow):
    """The token count a session spawned with WORKFLOW auto-compacts at, or None to leave Claude's own window.

    A PM has its own setting: it hands off instead of compacting."""
    key = "sessions.autocompact_pm" if workflow == "pm" else "sessions.autocompact"
    return usage.parse_autocompact(settings_registry.get(key))


def provider_window(setting, provider):
    """The token count a session compacts at. On a provider it never passes the model's context: Claude Code
    doesn't know a non-Claude model's window and assumes 1M. Claude Code keeps its own autocompact buffer inside
    the window, and raises a window under AUTOCOMPACT_MIN to it."""
    context = (provider or {}).get("context")
    if not context:
        return setting
    window = max(usage.AUTOCOMPACT_MIN, min(context, usage.AUTOCOMPACT_MAX))
    return min(setting, window) if setting else window


def provider_warnings(args, provider, window):
    """What a provider spawn ignores or can't promise, for the spawn's warning. WINDOW is the session's
    compaction window (provider_window)."""
    if not provider:
        return []
    warnings = ["effort is not passed to a provider session"] if args.get("effort") else []
    context = provider.get("context")
    if context and context < usage.AUTOCOMPACT_MIN:
        warnings.append("Claude Code compacts no earlier than %d tokens, past %s's context of %d"
                        % (usage.AUTOCOMPACT_MIN, provider["provider"], context))
    if not context and not window:
        warnings.append("%s sets no context, so Claude Code takes the model's window as 1M tokens and won't compact "
                        "before the provider refuses a long conversation; set context in Settings, Providers"
                        % provider["provider"])
    return warnings


def provider_key(provider, bao=None):
    """The key PROVIDER's reference points at, read now with this home's OpenBao or Vault login, or with BAO, the
    server a gateway names for its helper (see helper_bao). A failure is a key_ref.KeyRefError that names the
    reference, never a key."""
    bao = bao or key_ref.Bao(secrets_config.addr(), secrets_config.namespace(), secrets_config.label())
    return key_ref.resolve(provider["key_ref"], bao)


def helper_bao(settings):
    """The OpenBao or Vault server a gateway's request names, as the `provider-key` operation reads it."""
    settings = settings or {}
    return key_ref.Bao(settings.get("addr") or "", settings.get("namespace") or "", settings.get("label") or "OpenBao")


def provider_env(env, provider, key):
    """Point Claude Code at PROVIDER with KEY. Assigned, not defaulted, so ANTHROPIC_* values the gateway itself
    runs with can't win. The key goes in ANTHROPIC_AUTH_TOKEN: ANTHROPIC_API_KEY would open Claude Code's "use
    this API key?" dialog and stall the session, so it is set empty. Every model alias and the background
    (small) model name the provider's ids, so no request asks it for a Claude model."""
    model, small = provider["model"], provider["small_model"] or provider["model"]
    env.update({"ANTHROPIC_BASE_URL": provider["base_url"], "ANTHROPIC_AUTH_TOKEN": key, "ANTHROPIC_API_KEY": "",
                "ANTHROPIC_MODEL": model, "CLAUDE_CODE_SUBAGENT_MODEL": model,
                "ANTHROPIC_DEFAULT_OPUS_MODEL": model, "ANTHROPIC_DEFAULT_SONNET_MODEL": model,
                "ANTHROPIC_DEFAULT_HAIKU_MODEL": small, "ANTHROPIC_SMALL_FAST_MODEL": small})
    return env


def recreate_env(env, name, given=None):
    """Prepare ENV for recreating NAME from its resume layout: its compaction window, no prompt suggestion and, for a
    provider session, the provider with its key read again (see _recreate_provider). Returns why it can't, so the
    caller starts no agent rather than one on the plan."""
    spawned = agent_state.read_spawn(name)
    autocompact_env(env, spawned)
    suggestion_env(env, spawned)
    try:
        provider, key = _recreate_provider(spawned, given)
        if provider:
            provider_env(env, provider, key)
    except (ValueError, key_ref.KeyRefError) as exc:
        return "devbox: could not resume %s on provider %s: %s" % (name, _provider_id(spawned, given), exc)
    return None


def _recreate_provider(spawned, given):
    """The provider a recreated session resumes on, and its key. Without GIVEN: this home's record, checked against
    this home's Settings (provider_of). GIVEN is what a gateway's ensure-session sends a remote helper, and wins over
    the record here, which the agent can write: {"provider": record or None, "key": key}, with "bao" in place of
    the key when the helper reads it with its own login, or "failure" when the gateway couldn't read it."""
    if given is None:
        provider = provider_of(spawned)
        return provider, provider and provider_key(provider)
    if given.get("failure"):
        raise ValueError(given["failure"])
    provider = given_provider(given.get("provider"))
    if not provider:
        return None, None
    key = given.get("key")
    return provider, key if key is not None else provider_key(provider, helper_bao(given.get("bao")))


def _provider_id(spawned, given):
    record = spawned if given is None else given.get("provider")
    return record.get("provider") if isinstance(record, dict) else None


def autocompact_env(env, spawned):
    """Make a spawned Claude compact at the count its spawn record (spec or spawn.json) names; none, another
    agent or a value already in env leaves it alone."""
    if spawned.get("agent", "claude") == "claude" and spawned.get("autocompact"):
        env.setdefault("CLAUDE_CODE_AUTO_COMPACT_WINDOW", str(spawned["autocompact"]))
    return env


def suggestion_env(env, spawned):
    """Switch off Claude's prompt suggestion: 2.1.358 prefills the idle input box with ghost text that screen
    reads can't tell from typed text, so the idle-box check would never see an empty box. A value already in
    env, another agent or no spawn record naming claude leaves it alone."""
    if spawned.get("agent") == "claude":
        env.setdefault("CLAUDE_CODE_ENABLE_PROMPT_SUGGESTION", "false")
    return env


def open_target_env(env):
    """Hand the session the effective DEVBOX_OPEN_TARGET, which may come from local.toml; one already in env wins."""
    env.setdefault("DEVBOX_OPEN_TARGET", settings_registry.get("general.open_target", env))
    return env


def secrets_env(env):
    """Point the session's `bao` or `vault` CLI at the configured server; values already in env win.

    Both CLIs get the same address and namespace: the one already exported, else the [secrets] settings."""
    addr = env.get("BAO_ADDR") or env.get("VAULT_ADDR") or secrets_config.addr(env)
    if addr:
        env.setdefault("BAO_ADDR", addr)
        env.setdefault("VAULT_ADDR", addr)
    space = env.get("BAO_NAMESPACE") or env.get("VAULT_NAMESPACE") or secrets_config.namespace(env)
    if space:
        env.setdefault("BAO_NAMESPACE", space)
        env.setdefault("VAULT_NAMESPACE", space)
    return env


def chrome_device_env(env):
    """Pin Claude in Chrome to the browser chosen in devbox config; a value already in env wins.

    `DEVBOX_CHROME_DEVICE` or `[browser]` in config.toml: `paired_device`, else
    `remote_device` / `local_device` following DEVBOX_OPEN_TARGET. Unset pins nothing.
    """
    if env.get("CLAUDE_CHROME_PAIRED_DEVICE_ID"):
        return env
    browser = user_config.section("browser")
    target = env.get("DEVBOX_OPEN_TARGET", "auto")
    device = env.get("DEVBOX_CHROME_DEVICE") or browser.get("paired_device") \
        or (browser.get(target + "_device") if target in ("local", "remote") else None)
    if isinstance(device, str) and device.strip():
        env["CLAUDE_CHROME_PAIRED_DEVICE_ID"] = device.strip()
    return env


def zellij_config():
    bundled = ROOT / "zellij.kdl"  # remote helper bundle keeps config beside the code
    return str(bundled if bundled.is_file() else ROOT.parent / "config/zellij.kdl")


def zellij_command():
    """`zellij` with devbox's config, and the config dir named explicitly.

    In a home without ~/.config/zellij/config.kdl (a fresh Homebrew install, a CI runner),
    Zellij 0.46 ignores --new-session-with-layout and starts its default single-shell layout,
    so a spawned agent never starts. Naming the config dir, even one that doesn't exist,
    avoids that. It is the dir Zellij would use anyway, so the user's themes and layouts stay.
    """
    config_dir = os.environ.get("ZELLIJ_CONFIG_DIR") or os.path.expanduser("~/.config/zellij")
    return ["zellij", "--config", zellij_config(), "--config-dir", config_dir]


def live_sessions(env=None, timeout=None):
    """Names of running Zellij sessions; EXITED (resurrectable) ones are left out."""
    listed = subprocess.run(["zellij", "list-sessions", "-n"], env=env, timeout=timeout,
                            capture_output=True, text=True).stdout.splitlines()
    return [line.split()[0] for line in listed if line.strip() and "(EXITED" not in line]


def terminal_command(name, layout_file, env=None):
    """Attach to the session if it is running, otherwise start it fresh from the layout, with ENV (os.environ by
    default) prepared by recreate_env.

    Zellij caches each session's tabs, cwds and running commands under ~/.cache/zellij,
    which lives on the persistent volume. After a container or pod replacement the
    session is listed as EXITED, and attaching would resurrect it with the old commands
    one keypress away from running again. Deleting that copy keeps Reconnect a new
    terminal that never replays shell commands.
    """
    command = zellij_command()
    if name in live_sessions():
        return command + ["attach", name]
    subprocess.run(["zellij", "delete-session", name], capture_output=True, text=True)
    failure = recreate_env(os.environ if env is None else env, name)
    return command + ["--new-session-with-layout", str(_reconnect_layout(name, layout_file, failure)), "--session", name]


def can_watch():
    """Whether the Zellij here has `zellij watch`, the read-only client that never sets a session's size."""
    try:
        said = subprocess.run(["zellij", "--version"], capture_output=True, text=True, timeout=5).stdout
    except (OSError, subprocess.TimeoutExpired):
        return False
    version = re.search(r"(\d+)\.(\d+)", said)
    return bool(version) and tuple(map(int, version.groups())) >= WATCH_SINCE


def run_watcher(name):
    """Show session NAME read-only on this terminal until either ends; returns the exit code. It never creates
    the session.

    `zellij watch` ignores the hangup of a closed terminal, so it runs as a child that this process kills.

    With TERM=alacritty Zellij puts each drawing between synchronized-output markers, so the gateway can pace
    them (`gateway/watch_pacer.py`)."""
    child, hung_up = None, False

    def end(*_):
        nonlocal hung_up
        hung_up = True
        if child:
            child.kill()

    for sig in (signal.SIGHUP, signal.SIGTERM):
        signal.signal(sig, end)
    child = subprocess.Popen(zellij_command() + ["watch", name], env={**os.environ, "TERM": "alacritty"})
    if hung_up:  # before CHILD was set
        child.kill()
    return child.wait()


def _reconnect_layout(name, default_layout, failure=None):
    """The layout NAME was created with, its main pane resuming the last conversation if there is one;
    DEFAULT_LAYOUT when there is neither. With FAILURE (recreate_env's reason), the main pane shows it and starts
    no agent."""
    resume = agent_state.read_resume(name)
    script = _failure_script(failure) if failure else resume_script(resume) if resume else None
    panes = agent_state.read_panes(name)
    if not script and not panes:
        return default_layout
    cwd = (resume or {}).get("cwd")
    cwd = str(existing_dir(cwd)[1]) if isinstance(cwd, str) and cwd else None
    path = Path(store.session_dir(name)) / ("resume-layout.kdl" if script else "new-layout.kdl")
    path.write_text(layout(cwd, script, panes))
    return path


def _failure_script(failure):
    return 'echo %s; exec "${SHELL:-sh}"' % _sh_quote(failure)


def default_layout():
    bundled = ROOT / "layout.kdl"  # remote helper bundle keeps the layout beside the code
    return bundled if bundled.is_file() else ROOT.parent / "config/layout.kdl"


def bin_dir():
    """The CLI shims sessions get on PATH: DEVBOX_BIN_DIR (a native install's, which outlives
    an upgrade), beside the code in the helper bundle, the repo's bin/ in the image."""
    if os.environ.get("DEVBOX_BIN_DIR"):
        return Path(os.environ["DEVBOX_BIN_DIR"])
    bundled = ROOT / "bin"
    return bundled if bundled.is_dir() else ROOT.parent / "bin"


def devbox_open():
    return str(bin_dir() / "devbox-open")


def restore_session(name, cwd, given=None):
    """Recreate a stopped session without a client: resume layout if there is a record, else default.

    Used on server startup, so sessions survive a restart without anyone opening them, and by a remote helper's
    ensure-session, whose gateway sends GIVEN (see _recreate_provider). A session that is still live is left alone.
    """
    if name in live_sessions():
        return
    subprocess.run(["zellij", "delete-session", name], capture_output=True, text=True)
    env = {**gateway_env(), "DEVBOX_SESSION": name, "SHELL": os.environ.get("SHELL") or "/bin/zsh",
           "BROWSER": devbox_open()}
    env["PATH"] = str(bin_dir()) + ":" + env.get("PATH", "")
    color_env(env)
    open_target_env(env)
    secrets_env(env)
    chrome_device_env(env)
    failure = recreate_env(env, name, given)
    if failure:
        print(failure, flush=True)
    _create_detached(name, cwd, _reconnect_layout(name, default_layout(), failure), env)


TELEMETRY_ENV_PREFIX = "DEVBOX_TELEMETRY"


def gateway_env():
    """The gateway's environment, which a session inherits, minus the telemetry settings: nothing inside a
    session sends telemetry, so it has no use for them."""
    return {k: v for k, v in os.environ.items() if not k.startswith(TELEMETRY_ENV_PREFIX)}


def start_agent(name, cwd, spec, prompt, key=None):
    """Create the detached Zellij session with the agent already running in it. KEY is the key of the provider
    SPEC names; it goes into the session's environment only."""
    if spec.get("provider") and not key:
        raise ValueError("No key was resolved for provider %s" % spec["provider"])
    folder = Path(store.session_dir(name))
    folder.mkdir(parents=True, exist_ok=True)
    prompt_file = folder / "prompt.md"
    prompt_file.write_text(prompt)
    agent_state.write_spawn(name, spec)
    layout_file = folder / "spawn-layout.kdl"
    model = "" if spec.get("provider") else spec["model"]  # a provider's model goes in the environment
    layout_file.write_text(layout(cwd, agent_script(spec["agent"], model, spec["permission_mode"], str(prompt_file), spec.get("effort", ""), spec.get("autocompact")), agent_state.read_panes(name)))
    env = {**gateway_env(), "DEVBOX_SESSION": name, "SHELL": os.environ.get("SHELL") or "/bin/zsh"}
    env["PATH"] = str(bin_dir()) + ":" + env.get("PATH", "")
    color_env(env)
    open_target_env(env)
    secrets_env(env)
    chrome_device_env(env)
    autocompact_env(env, spec)
    suggestion_env(env, spec)
    if spec.get("provider"):
        provider_env(env, spec, key)
    _create_detached(name, cwd, layout_file, env)
    if spec["agent"] == "claude":
        watch_trust(name, cwd)


# Claude's folder-trust dialog runs before any hook, so nothing reports that a
# spawned child is stuck on it. Once SessionStart is overdue, look at the screen.
TRUST_AFTER = 15
TRUST_UNTIL = 120
TRUST_EVERY = 2
AGENT_PANE = "0"  # the layout's first terminal pane runs the agent


def watch_trust(name, cwd):
    thread = threading.Thread(target=_watch_trust, args=(name, cwd), daemon=True, name="trust-" + name)
    thread.start()
    return thread


def _watch_trust(name, cwd, sleep=time.sleep, clock=time.monotonic):
    """Record a `trust` prompt if the agent pane shows the trust dialog and no hook came. A session killed
    meanwhile gets none, and its folder stays gone."""
    start = clock()
    sleep(TRUST_AFTER)
    while clock() - start < TRUST_UNTIL:
        if agent_state.reported_panes(name) or agent_state.read_prompt(name, AGENT_PANE) or name not in live_sessions():
            return
        screen = pane_input.dump_screen(name, AGENT_PANE)
        if screen and prompt_templates.signature_matches("claude", "trust", screen):
            if not agent_state.reported_panes(name):
                with contextlib.suppress(FileNotFoundError):
                    agent_state.write_prompt(name, AGENT_PANE, "claude", "trust", create=False, source="screen", trust={"path": cwd})
            return
        sleep(TRUST_EVERY)


# Part of every refusal to create a session: the gateway matches the text, since a helper's error arrives as text only.
ZELLIJ_LEFT_ALONE = "no Zellij session was started or ended"
NAME_CHECK_TIMEOUT = 10


def left_zellij_alone(exc):
    """Whether EXC is a spawn refused before devbox made a Zellij session, so none of that name is devbox's to end."""
    return ZELLIJ_LEFT_ALONE in str(exc)


def _refuse_a_taken_name(name, env):
    """Raise when a Zellij session NAME is running, or may be. The client would fail to create ours and the wait
    for it would take the other one for it. That one may be a kill's survivor or one the user started by hand."""
    try:
        taken = name in live_sessions(env, timeout=NAME_CHECK_TIMEOUT)
    except subprocess.TimeoutExpired:
        raise RuntimeError("Zellij did not list its sessions within %ds, so %s may already be running; %s"
                           % (NAME_CHECK_TIMEOUT, name, ZELLIJ_LEFT_ALONE)) from None
    if taken:
        raise RuntimeError("A Zellij session named %s is already running; %s. End it with "
                           "`zellij delete-session -f %s` where it runs, or use another name"
                           % (name, ZELLIJ_LEFT_ALONE, name))


def _create_detached(name, cwd, layout_file, env):
    """Start the session under a throwaway pty client, then detach it.

    `attach --create-background` can't take a layout and tab actions need a
    client, so a pty client creates the layout and is dropped once the session
    has started. The session and the agent in it keep running. Zellij 0.46's client can ignore
    SIGTERM (seen on a Mac), so it is killed if it has not gone after a few seconds.

    """
    _refuse_a_taken_name(name, env)
    client = pane_input.pty_client(zellij_command() + ["--new-session-with-layout", str(layout_file), "--session", name],
                                   cwd=cwd, env=env)
    try:
        _wait_for_session(name, env)
    except BaseException:
        pane_input._detach(client)
        _remove_unstarted(name, env)
        raise
    pane_input._detach(client)


START_TIMEOUT = 15  # with the clean-up after a failure, still under the 30 seconds a gateway gives a remote spawn


def _wait_for_session(name, env, timeout=START_TIMEOUT):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if _has_started(name, env):
            return
        time.sleep(0.2)
    raise RuntimeError("zellij session %s did not start" % name)


def _has_started(name, env):
    """Whether the client that creates NAME is attached to it.

    Zellij lists a session as soon as its server runs, before the layout is there. A client that leaves in
    between, as on a busy machine, leaves a session that never starts and refuses every later attach."""
    listed = subprocess.run(["zellij", "list-sessions", "-s", "-n"], env=env,
                            capture_output=True, text=True).stdout.splitlines()
    return name in listed and bool(pane_input.focused_panes(name))


def _remove_unstarted(name, env):
    """Delete NAME, which this process just made: still listed, it would pass for a live session, and no
    restore would recreate it. Best effort, without pipes, which Zellij's server could inherit and keep open."""
    with contextlib.suppress(OSError, subprocess.SubprocessError):
        subprocess.run(["zellij", "delete-session", "-f", name], env=env, timeout=5, stdin=subprocess.DEVNULL,
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
