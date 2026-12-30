"""What each agent harness supports. Data only, so the runtime, dashboard and diagnostics describe
agents from one place instead of repeating their names and controls."""

DEFAULT = "claude"

HARNESSES = {
    "claude": {
        "label": "Claude",
        "executable": "claude",
        "default": True,
        "efforts": ("low", "medium", "high", "xhigh", "max"),
        "permission_modes": ("plan", "auto"),
        "model_source": "claude",
        "provider_kinds": ("anthropic", "claude_bridge", "other"),
        "lifecycle": "hook",
        "delivery": "hook",
        "resume": True,
        "provider_source": "devbox",
        "login_provider": "plan",
        "login_label": "Claude plan",
        "provider_in_request": True,
        "plan_models": ("opus", "sonnet", "haiku"),
        "effort_always": False,
        "subtitle": "Starts Claude Code in a fresh session.",
        "model_placeholder": "opus, sonnet or haiku, or the default",
    },
    "codex": {
        "label": "Codex",
        "executable": "codex",
        "default": False,
        "efforts": ("minimal", "low", "medium", "high", "xhigh"),
        "permission_modes": (),
        "model_source": "codex",
        "provider_kinds": ("openai", "other"),
        "lifecycle": "hook",
        "delivery": "hook",
        "resume": True,
        "provider_source": "login",
        "login_provider": "plan",
        "login_label": "Codex login",
        "provider_in_request": True,
        "plan_models": (),
        "effort_always": True,
        "subtitle": "Starts Codex in a fresh session.",
        "model_placeholder": "a codex model, or the default",
    },
    "pi": {
        "label": "Pi",
        "executable": "pi",
        "default": False,
        "efforts": ("off", "minimal", "low", "medium", "high", "xhigh", "max"),
        "permission_modes": (),
        "model_source": "pi",
        "provider_kinds": ("openrouter", "claude_bridge", "anthropic", "other"),
        "lifecycle": "extension",
        "delivery": "boundary",
        "resume": True,
        "provider_source": "login",
        "login_provider": "pi",
        "login_label": "Pi login",
        "provider_in_request": False,
        "plan_models": (),
        "effort_always": True,
        "subtitle": "Starts Pi in a fresh session.",
        "model_placeholder": "the provider’s default model",
    },
}

AGENTS = tuple(HARNESSES)


def get(agent):
    """AGENT's description, or None when it is not a harness devbox knows."""
    return HARNESSES.get(agent)


def exists(agent):
    return agent in HARNESSES


def label(agent):
    item = HARNESSES.get(agent)
    return item["label"] if item else str(agent)


def effort_levels(agent):
    item = HARNESSES.get(agent)
    return item["efforts"] if item else ()


def permission_modes(agent):
    item = HARNESSES.get(agent)
    return item["permission_modes"] if item else ()


def public():
    """The descriptions the dashboard uses for agent choices and their controls."""
    return [
        {
            "id": agent,
            "label": item["label"],
            "default": item["default"],
            "efforts": list(item["efforts"]),
            "permission_modes": list(item["permission_modes"]),
            "model_source": item["model_source"],
            "resume": item["resume"],
            "lifecycle": item["lifecycle"],
            "delivery": item["delivery"],
            "provider_source": item["provider_source"],
            "login_provider": item["login_provider"],
            "login_label": item["login_label"],
            "provider_in_request": item["provider_in_request"],
            "plan_models": list(item["plan_models"]),
            "effort_always": item["effort_always"],
            "subtitle": item["subtitle"],
            "model_placeholder": item["model_placeholder"],
            "available": True,
            "problem": "",
        }
        for agent, item in HARNESSES.items()
    ]
