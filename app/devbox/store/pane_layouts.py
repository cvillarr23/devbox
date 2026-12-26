"""The panes a new session starts with: two built-in layouts, the custom ones from Settings, and which of them
each kind of session gets.

A layout is {"agent_width": percent, "side": [{"command": text}]}. The agent's pane is not listed: it is always
there and always first, so it is terminal pane 0, which the trust watch relies on. The side panes are stacked to
its right, and an empty command is a shell. It runs on Python 3.10: a remote helper uses it too.
"""
import json
import re

KINDS = ("child", "pm", "manual")
MAX_SIDE = 4
MAX_CUSTOM = 20
MAX_COMMAND = 1000
MIN_WIDTH, MAX_WIDTH = 30, 90  # beside side panes; a layout with none gives the agent the whole width
NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9 _-]{0,31}$")
TOP = "command -v htop >/dev/null && exec htop || exec top"
BUILT_IN = {"one": {"agent_width": 100, "side": []},
            "three": {"agent_width": 70, "side": [{"command": ""}, {"command": TOP}]}}
DEFAULTS = {"child": "one", "pm": "three", "manual": "three"}


def kind_of(link, workflow):
    """The kind of a new session: a PM stays one when it has a parent; LINK is that parent, "" for none."""
    if workflow == "pm":
        return "pm"
    return "child" if link else "manual"


def spec_for(setting, kind):
    """The layout SETTING (a parse_setting result) gives a new session of KIND."""
    name = setting.get(kind) or DEFAULTS[kind]
    return BUILT_IN.get(name) or setting["custom"][name]


def parse_setting(raw):
    """{child, pm, manual, custom} from a dict or its JSON text, holding only what it sets; else ValueError with
    the reason."""
    try:
        value = json.loads(raw) if isinstance(raw, str) else raw
    except ValueError:
        raise ValueError("not JSON") from None
    if not isinstance(value, dict) or set(value) - {*KINDS, "custom"}:
        raise ValueError("an object with only child, pm, manual and custom")
    custom = _parse_custom(value.get("custom", {}))
    chosen = {kind: _parse_choice(kind, value[kind], custom) for kind in KINDS if kind in value}
    return {**chosen, "custom": custom} if "custom" in value else chosen


def parse_spec(value):
    """One layout, normalized; else ValueError with the reason."""
    if not isinstance(value, dict) or set(value) - {"agent_width", "side"}:
        raise ValueError("a layout has only agent_width and side")
    side = value.get("side", [])
    if not isinstance(side, list) or len(side) > MAX_SIDE:
        raise ValueError("side must be a list of at most %d panes" % MAX_SIDE)
    panes = [_parse_pane(pane) for pane in side]
    return {"agent_width": _parse_width(value.get("agent_width"), panes), "side": panes}


def _parse_custom(custom):
    if not isinstance(custom, dict) or len(custom) > MAX_CUSTOM:
        raise ValueError("custom must map at most %d names to layouts" % MAX_CUSTOM)
    return {_parse_name(name): _parse_named(name, spec) for name, spec in custom.items()}


def _parse_name(name):
    if name in BUILT_IN:
        raise ValueError("%s is a built-in layout; pick another name" % name)
    if not NAME_RE.match(name):
        raise ValueError("a layout name is 1-32 letters, numbers, spaces, underscores or hyphens")
    return name


def _parse_named(name, spec):
    try:
        return parse_spec(spec)
    except ValueError as exc:
        raise ValueError("layout %s: %s" % (name, exc)) from None


def _parse_choice(kind, name, custom):
    if not isinstance(name, str) or (name not in BUILT_IN and name not in custom):
        raise ValueError("%s uses an unknown layout %s" % (kind, name))
    return name


def _parse_pane(pane):
    if not isinstance(pane, dict) or set(pane) - {"command"}:
        raise ValueError("a side pane has only a command")
    command = pane.get("command", "")
    if not isinstance(command, str) or len(command) > MAX_COMMAND or (command and not command.isprintable()):
        raise ValueError("a command must be one line of at most %d characters" % MAX_COMMAND)
    return {"command": command.strip()}


def _parse_width(width, panes):
    if not panes:
        return 100
    if isinstance(width, bool) or not isinstance(width, int) or not MIN_WIDTH <= width <= MAX_WIDTH:
        raise ValueError("agent_width must be a whole number from %d to %d" % (MIN_WIDTH, MAX_WIDTH))
    return width
