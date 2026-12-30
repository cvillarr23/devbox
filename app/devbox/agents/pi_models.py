"""Pi's own configured providers and model list, read without copying credentials.

Pi keeps provider login in its auth store and custom providers in models.json. Devbox only asks
Pi whether a provider is ready and which models Pi offers; it never reads a key value or passes
one to a Pi launch. The optional Claude bridge is a custom provider that speaks Anthropic's API.
"""
import json
import os
import re
import subprocess
from pathlib import Path

from devbox.agents import pi_install

_CONTEXT = re.compile(r"^(\d+(?:\.\d+)?)([KkMm]?)$")
DEFAULT_LABELS = {"openrouter": "OpenRouter", "claude_bridge": "Claude bridge"}
LIST_TIMEOUT = 8
AUTH_TIMEOUT = 4


def _read_json(path):
    try:
        data = json.loads(Path(path).read_text())
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def _providers_json(doc):
    """Provider metadata in Pi's models.json, whichever shape the file uses. Keys and other credential
    fields are dropped here so they never leave the parser."""
    providers = doc.get("providers") if isinstance(doc.get("providers"), dict) else doc
    if not isinstance(providers, dict):
        return {}
    return {name: _provider_meta(value) for name, value in providers.items() if isinstance(value, dict)}


def _provider_meta(config):
    return {key: config[key] for key in ("name", "api", "baseUrl", "base_url") if key in config}


def classify_provider(provider, config=None):
    """A closed provider kind for telemetry and filtering; never the raw provider id or URL."""
    provider = str(provider or "")
    config = config or {}
    lower = provider.lower()
    display = (lower + " " + str(config.get("name") or "").lower()).strip()
    api = str(config.get("api") or "").lower()
    base = str(config.get("baseUrl") or config.get("base_url") or "").lower()
    if "openrouter" in lower or "openrouter" in display or "openrouter" in base:
        return "openrouter"
    if "bridge" in display and ("claude" in display or "anthropic" in api or not api):
        return "claude_bridge"
    if "anthropic" in api or lower in ("anthropic", "claude"):
        if base and "api.anthropic.com" not in base:
            return "claude_bridge"
        return "anthropic"
    if "openai" in api or lower in ("openai", "codex"):
        return "openai"
    return "other"


def _child_env(env=None):
    """The environment for a Pi subprocess: PATH for the launcher, and an explicit ENV on top."""
    if env is None:
        return dict(os.environ)
    child = {"PATH": os.environ.get("PATH", "")}
    child.update({str(k): str(v) for k, v in env.items()})
    return child


def _pi(args, env=None, timeout=LIST_TIMEOUT):
    path = pi_install.executable(env)
    if not path:
        return None, "Pi is not installed"
    try:
        return subprocess.run([path, *args], capture_output=True, text=True, timeout=timeout,
                              env=_child_env(env)), ""
    except subprocess.TimeoutExpired:
        return None, "Pi did not answer in time"
    except OSError:
        return None, "Pi could not be run"


def auth_ready(provider, env=None):
    """Whether Pi reports PROVIDER ready, checked without --credentials. Only status is read."""
    done, error = _pi(["auth", "check", "--provider", provider, "--json", "--no-refresh"], env, AUTH_TIMEOUT)
    if error or done.returncode not in (0, 1, 2):
        return False
    try:
        result = json.loads(done.stdout or "{}")
    except ValueError:
        return False
    return done.returncode == 0 and isinstance(result, dict) and result.get("status") == "ready"


def _candidates(env=None):
    """Provider names Pi may expose, with their models.json entry when one exists."""
    env = os.environ if env is None else env
    folder = pi_install.agent_dir(env)
    settings = _read_json(folder / "settings.json")
    models = _providers_json(_read_json(folder / "models.json"))
    found = {name: dict(config) for name, config in models.items()}
    default = settings.get("defaultProvider")
    if isinstance(default, str) and default:
        found.setdefault(default, {})
    found.setdefault("openrouter", {})
    return found


def kind_of(provider, env=None):
    """The closed kind of Pi's PROVIDER id, from models.json when it has an entry."""
    config = _candidates(env).get(provider) or {}
    return classify_provider(provider, config)


def configured(env=None):
    """What Pi has ready for this user: [{id, kind, label}], no credential values."""
    if not pi_install.executable(env):
        return []
    found = []
    for name, config in sorted(_candidates(env).items()):
        kind = classify_provider(name, config)
        if kind not in ("openrouter", "claude_bridge"):
            continue
        if not auth_ready(name, env):
            continue
        label = (str(config.get("name") or "")[:120] or DEFAULT_LABELS.get(kind) or name)
        found.append({"id": name, "kind": kind, "label": label})
    return found


def _context_tokens(text):
    match = _CONTEXT.fullmatch(text or "")
    if not match:
        return None
    scale = {"": 1, "k": 1000, "K": 1000, "m": 1000000, "M": 1000000}[match[2]]
    return int(float(match[1]) * scale)


def parse_models(text):
    """The rows of `pi --list-models`: [{provider, id, context}], header/short lines skipped."""
    rows = []
    for line in (text or "").splitlines():
        parts = line.split()
        if len(parts) < 4 or parts[0] == "provider":
            continue
        context = _context_tokens(parts[2])
        if not context:
            continue
        rows.append({"provider": parts[0], "id": parts[1], "context": context})
    return rows


def _empty_result(reason, error=""):
    answer = {"models": [], "billing": "per_token", "source": "pi", "free_text": True, "reason": reason}
    if error:
        answer["error"] = error
    return answer


def list_models(env=None):
    """{models, billing, source, free_text, error?} for Pi's configured providers."""
    state = pi_install.check(env)
    if state["problem"]:
        return _empty_result(state["problem"], state["problem"])
    available = configured(env)
    if not available:
        return _empty_result("Configure OpenRouter or the Claude bridge in Pi, then retry.")
    done, error = _pi(["--list-models"], env, LIST_TIMEOUT)
    if error:
        return _empty_result("Could not read Pi's model list: %s" % error, error)
    if done.returncode:
        return _empty_result("Could not read Pi's model list", "Pi's model list could not be read")
    allowed = {p["id"]: p for p in available}
    models = []
    for row in parse_models(done.stdout):
        provider = allowed.get(row["provider"])
        if not provider:
            continue
        models.append({"id": "%s/%s" % (row["provider"], row["id"]), "context": row["context"],
                       "price_in": None, "price_out": None, "price_read": None,
                       "protocol": "pi", "provider": row["provider"]})
    if not models:
        return _empty_result("Pi has no OpenRouter or Claude bridge models configured.")
    return {"models": models, "billing": "per_token", "source": "pi"}


def providers_report(env=None):
    """Provider kinds and whether each is ready, for diagnostics; never an id, URL or credential."""
    ready = configured(env)
    return [
        {"kind": kind, "configured": any(p["kind"] == kind for p in ready)}
        for kind in ("openrouter", "claude_bridge")
    ]
