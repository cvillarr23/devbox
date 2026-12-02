"""What each agent's pending-prompt dialogs look like, and how to answer them.

A prompt record (devbox_store) says what an agent waits for. This module holds
the parts that depend on the agent's terminal UI and so on its version:

- `choices(agent, type, tool_name)`: what a prompt card offers.
- `SIGNATURES`: text that must be on screen before anything is typed.
- `idle_box(agent, screen)`: whether an idle agent's empty input box is shown.
- `steps(record, answer)`: the keystrokes for an answer, as steps that are
  checked against the current screen one at a time (`resolve`), so a dialog
  that moved on or changed its wording refuses the answer instead of
  receiving keys meant for something else.

Templates were recorded from real sessions (fixtures under
tests/fixtures/hooks/). Codex templates are taken from the strings in the
Codex 0.160 binary and are unverified on screen.
"""
import re

TEMPLATES = {"claude": "claude/2.1.289", "codex": "codex/0.160"}

# Named keys a delivery step may press, as the bytes the terminal expects.
KEYS = {"ENTER": "\r", "TAB": "\t", "DOWN": "\x1b[B", "UP": "\x1b[A", "ESC": "\x1b"}

SIGNATURES = {
    "claude": {
        # "Do you want to create x?" / "make this edit to x?" for file tools.
        "permission": [r"Do you want to (proceed|create|make this edit|overwrite)"],
        "plan": [r"Would you like to proceed\?"],
        "trust": [r"Quick safety check", r"Yes, I trust this folder"],
        "review": [r"Review your answers", r"Submit answers"],
    },
    "codex": {
        "permission": [r"Would you like to (run the following command|make the following edits"
                       r"|grant these permissions|send input to)"],
    },
}

# The idle input box. Claude 2.1.289: "❯" between two rules, empty or with its
# placeholder ("❯ Try \"fix typecheck errors\""). Codex (unverified): the "›" composer.
_RULE_RE = re.compile(r"^\s*─{20,}\s*$")
_CLAUDE_EMPTY_BOX_RE = re.compile(r'^❯\s*(Try ".*")?\s*$')
_CODEX_COMPOSER_RE = re.compile(r"^\s*›\s")


def idle_box(agent, screen):
    """True when SCREEN shows AGENT's input box ready for a new line, and no known dialog."""
    if any(signature_matches(agent, kind, screen) for kind in SIGNATURES.get(agent, {})):
        return False
    lines = screen.splitlines()
    if agent == "claude":
        return any(_RULE_RE.match(lines[i - 1]) and _CLAUDE_EMPTY_BOX_RE.match(lines[i].strip())
                   and _RULE_RE.match(lines[i + 1]) for i in range(1, len(lines) - 1))
    if agent == "codex":
        return any(_CODEX_COMPOSER_RE.match(line) for line in lines)
    return False


_CLAUDE_PERMISSION = [
    {"id": "yes", "label": "Yes"},
    # The rest of the row names the rule ("always allow access to DIR", "don't ask
    # again for: CMD *"); the card states it from permission_suggestions.
    # The dialog may also offer "Yes, and switch to auto mode"; that row is a mode change, not the rule.
    {"id": "always", "label": "Yes, and", "match": "prefix", "exclude": ["switch to"]},
    # A plain No fires no hook (2.1.289): delivery clears the record itself.
    {"id": "no", "label": "No", "resolves_without_hook": True},
    # Tab on the No row turns it into a text field; the text replaces the label.
    {"id": "no_note", "label": "No", "text": True, "amend": True},
]
_CLAUDE_PLAN = [
    {"id": "yes_auto", "label": "Yes, auto-accept edits"},
    {"id": "yes_manual", "label": "Yes, manually approve edits"},
    # Its digit moves to a text row; the typed text replaces the label, Enter sends.
    {"id": "feedback", "label": "Tell Claude what to change", "text": True},
]
_CLAUDE_TRUST = [
    {"id": "trust", "label": "Yes, I trust this folder"},
    {"id": "exit", "label": "No, exit"},
]
_CODEX_PERMISSION = [
    {"id": "yes", "label": "Yes, just this once", "match": "prefix"},
    {"id": "always", "label": "Yes, and don't ask again", "match": "prefix"},
    {"id": "no_note", "label": "No, and tell Codex what to do differently", "text": True},
]

_CHOICES = {
    ("claude", "permission"): _CLAUDE_PERMISSION,
    ("claude", "plan"): _CLAUDE_PLAN,
    ("claude", "trust"): _CLAUDE_TRUST,
    ("codex", "permission"): _CODEX_PERMISSION,
}


def choices(agent, kind):
    """The card's choices for a prompt TYPE: [{id, label, text?}], [] for questions and input."""
    return [{k: v for k, v in c.items() if k in ("id", "label", "text")} for c in _CHOICES.get((agent, kind), [])]


def _choice(agent, kind, ident):
    return next((c for c in _CHOICES.get((agent, kind), []) if c["id"] == ident), None)


class Mismatch(ValueError):
    """The screen doesn't show what the answer expects; nothing was typed."""


def signature_matches(agent, kind, screen):
    patterns = SIGNATURES.get(agent, {}).get(kind)
    return bool(patterns) and all(re.search(p, screen) for p in patterns)


# "❯ 3. No" / "  2. [✔] Banana": the digit, then the label after any checkbox.
_ROW_RE = re.compile(r"^\s*(?:❯\s*)?(\d+)\.\s+(?:\[[ ✔]\]\s+)?(.*?)\s*$")


def rows(screen):
    """[(digit, label, has_cursor)] for each numbered row on SCREEN, top to bottom."""
    out = []
    for line in screen.splitlines():
        m = _ROW_RE.match(line)
        if m:
            out.append((m.group(1), m.group(2), line.lstrip().startswith("❯")))
    return out


def _plain_rows(screen):
    """Rows of an unnumbered menu (the trust dialog): the cursor line and the lines
    right after it, until a blank line."""
    lines = screen.splitlines()
    start = next((i for i, line in enumerate(lines) if line.lstrip().startswith("❯")), None)
    if start is None:
        return []
    out = []
    for i in range(start, len(lines)):
        text = lines[i].strip()
        if not text:
            break
        out.append(("", text.lstrip("❯").strip(), i == start))
    return out


def _digit_for(screen, label, prefix=False, exclude=()):
    """The digit shown next to LABEL; Mismatch when the label isn't there exactly once.

    EXCLUDE lists substrings that disqualify a row from a prefix match."""
    hits = [d for d, text, _ in rows(screen)
            if (text.startswith(label) and not any(x in text for x in exclude) if prefix else text == label)]
    if len(hits) != 1:
        raise Mismatch("%r is not on screen" % label)
    return hits[0]


def _one_line(text):
    """Typed text with newlines folded, as the terminal field takes one line."""
    return " ".join(str(text).split())


def steps(record, answer):
    """The checked steps that deliver ANSWER to RECORD's dialog.

    ANSWER is {"choice": id, "text"?: str} for permission, plan and trust
    prompts, {"text": str} for idle input, and {"answers": {question: label | [labels] | {"text": str}}} for
    questions. Each step is one of:
      {"expect": kind}             the dialog signature for KIND must be on screen
                                   (for "input": the empty input box, no dialog)
      {"digit": label, "prefix"?, "exclude"?}  press the digit shown next to LABEL
      {"move_to": label}           press Down until the cursor is on LABEL's row
      {"key": name}                press a key from KEYS
      {"text": str}                type the text
      {"review": {question: str}}  the review screen must list exactly these answers
    """
    agent, kind = record.get("agent"), record.get("type")
    if kind == "question":
        return _question_steps(record, answer)
    if kind == "input":
        # Idle input: one line into the empty input box, then Enter.
        text = _one_line(answer.get("text", ""))
        if not text:
            raise ValueError("text is required")
        return [{"expect": "input"}, {"text": text}, {"key": "ENTER"}]
    choice = _choice(agent, kind, answer.get("choice"))
    if not choice:
        raise ValueError("unknown choice %r for %s %s" % (answer.get("choice"), agent, kind))
    text = _one_line(answer.get("text", ""))
    if choice.get("text") and not text:
        raise ValueError("%s needs text" % choice["id"])
    out = [{"expect": kind}]
    if choice.get("amend"):
        # Claude permission "No, and tell Claude…": move to the No row, Tab to amend.
        return out + [{"move_to": choice["label"]}, {"key": "TAB"}, {"text": text}, {"key": "ENTER"}]
    if kind == "trust":
        return out + [{"move_to": choice["label"]}, {"key": "ENTER"}]
    out.append({"digit": choice["label"], **({"prefix": True} if choice.get("match") == "prefix" else {}),
                **({"exclude": choice["exclude"]} if choice.get("exclude") else {})})
    if choice.get("text"):
        out += [{"text": text}, {"key": "ENTER"}]
    return out


def _question_steps(record, answer):
    questions = (record.get("question") or {}).get("questions") or []
    answers = answer.get("answers")
    if not questions or not isinstance(answers, dict) or set(answers) != {q.get("question") for q in questions}:
        raise ValueError("answers must name every question exactly once")
    tabs = len(questions) > 1 or any(q.get("multiSelect") for q in questions)
    out, review = [], {}
    for q in questions:
        given = answers[q["question"]]
        labels = [o.get("label") for o in q.get("options") or []]
        out.append({"expect_text": q["question"]})
        if isinstance(given, dict):
            # "Type something": its digit moves to the row, the text replaces the label.
            if q.get("multiSelect"):
                raise ValueError("free text in a multi-select question is not supported")
            text = _one_line(given.get("text", ""))
            if not text:
                raise ValueError("free text answer is empty")
            out += [{"digit": "Type something", "prefix": True}, {"text": text}, {"key": "ENTER"}]
            review[q["question"]] = text
            continue
        chosen = given if isinstance(given, list) else [given]
        if not chosen or any(c not in labels for c in chosen) or len(set(chosen)) != len(chosen):
            raise ValueError("unknown option for %r" % q["question"])
        if q.get("multiSelect"):
            # Each digit toggles its box and stays on the tab; Tab moves on.
            out += [{"digit": c} for c in sorted(chosen, key=labels.index)] + [{"key": "TAB"}]
            review[q["question"]] = ", ".join(sorted(chosen, key=labels.index))
        elif len(chosen) == 1:
            out.append({"digit": chosen[0]})  # selects and moves on
            review[q["question"]] = chosen[0]
        else:
            raise ValueError("%r takes one answer" % q["question"])
    if tabs:
        out += [{"expect": "review"}, {"review": review}, {"digit": "Submit answers"}]
    return out


def resolve(record, step, screen):
    """The key presses (names from KEYS, or literal text) for STEP on SCREEN.

    Raises Mismatch when the screen doesn't fit the step: delivery then stops
    and reports the answer as stale."""
    agent = record.get("agent")
    if step.get("expect") == "input":
        if not idle_box(agent, screen):
            raise Mismatch("no empty input box on screen")
        return []
    if "expect" in step:
        if not signature_matches(agent, step["expect"], screen):
            raise Mismatch("no %s dialog on screen" % step["expect"])
        return []
    if "expect_text" in step:
        if _one_line(step["expect_text"]) not in _one_line(screen):
            raise Mismatch("question not on screen")
        return []
    if "digit" in step:
        return [_digit_for(screen, step["digit"], step.get("prefix", False), step.get("exclude", ()))]
    if "move_to" in step:
        found = rows(screen) or _plain_rows(screen)
        target = [i for i, (_, text, _) in enumerate(found) if text == step["move_to"]]
        cursor = [i for i, (_, _, here) in enumerate(found) if here]
        if len(target) != 1 or len(cursor) != 1 or target[0] < cursor[0]:
            raise Mismatch("%r is not on screen below the cursor" % step["move_to"])
        return ["DOWN"] * (target[0] - cursor[0])
    if "key" in step:
        return [step["key"]]
    if "text" in step:
        return [step["text"]]
    if "review" in step:
        listed = _review_answers(screen)
        if listed != {_one_line(q): _one_line(a) for q, a in step["review"].items()}:
            raise Mismatch("review screen lists different answers")
        return []
    raise ValueError("unknown step %r" % (step,))


def _review_answers(screen):
    """{question: answer} from the "Review your answers" screen (" ● Q" then "   → A")."""
    out, question = {}, None
    for line in screen.splitlines():
        text = line.strip()
        if text.startswith("● "):
            question = _one_line(text[2:])
        elif text.startswith("→ ") and question is not None:
            out[question] = _one_line(text[2:])
            question = None
    return out
