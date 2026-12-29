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

TEMPLATES = {"claude": "claude/2.1.358", "codex": "codex/0.160"}

# Named keys a delivery step may press, as the bytes the terminal expects.
KEYS = {"ENTER": "\r", "TAB": "\t", "DOWN": "\x1b[B", "UP": "\x1b[A", "ESC": "\x1b",
        "PAGE_UP": "\x1b[5~", "CTRL_END": "\x1b[1;5F"}

SIGNATURES = {
    "claude": {
        # "Do you want to create x?" / "make this edit to x?" for file tools.
        "permission": [r"Do you want to (proceed|create|make this edit|overwrite)"],
        "plan": [r"Would you like to proceed\?"],
        # 2.1.289 headed the dialog "Quick safety check"; 2.1.358 says "Trust this folder?".
        "trust": [r"(Quick safety check|Trust this folder\?)", r"Yes, I trust this folder"],
        # 2.1.289 headed the review "Review your answers"; 2.1.358 has only the tab strip ("Ask  Q1 ✔  Submit").
        "review": [r"(Review your answers|Ask\b.*\bSubmit\b)", r"Submit answers"],
    },
    "codex": {
        "permission": [r"Would you like to (run the following command|make the following edits"
                       r"|grant these permissions|send input to)"],
    },
}

# The idle input box. Claude 2.1.358: "❯" between two rules, empty or with its
# placeholder ("❯ Try \"fix typecheck errors\""). A prefilled suggestion (2.1.358 ghost text) reads the same
# as typed text, so it is not an empty box: delivery reports the pane stale and the sender retries. Spawned
# sessions switch suggestions off (spawn.suggestion_env). Codex (unverified): the "›" composer.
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
    # A file dialog's "Yes, and switch to accept edits" is the session-wide allow, so it counts.
    {"id": "always", "label": "Yes, and", "match": "prefix", "exclude": ["switch to auto mode"]},
    # A plain No fires no hook (2.1.358): delivery clears the record itself.
    {"id": "no", "label": "No", "resolves_without_hook": True},
    # Tab on the No row turns it into a text field; the text replaces the label.
    {"id": "no_note", "label": "No", "text": True, "amend": True},
]
_CLAUDE_PLAN = [
    # Claude words it by whether auto mode is available; earlier builds, or sessions without
    # auto mode, say "Yes, auto-accept edits".
    {"id": "yes_auto", "label": "Yes, and use auto mode", "also": ["Yes, auto-accept edits"]},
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


# Why an answer was refused, as fixed words for the gateway's log: a reason can quote the question or an option.
CODES = {"box", "busy", "changed", "claim-lost", "dialog", "input-box", "not-idle", "option", "options-differ",
         "prompt-changed", "question", "review", "submit-row", "text-row", "too-short", "unreachable"}


class Mismatch(ValueError):
    """The screen doesn't show what the answer expects; nothing was typed. CODE is one of CODES."""

    def __init__(self, reason, code):
        super().__init__(reason)
        self.code = code


def signature_matches(agent, kind, screen):
    patterns = SIGNATURES.get(agent, {}).get(kind)
    # Fold the screen to one line: a narrow pane wraps a signature across rows.
    flat = _one_line(screen)
    return bool(patterns) and all(re.search(p, flat) for p in patterns)


# "❯ 3. No" / "  2. [✔] Banana": the digit, then any checkbox and the label. A short terminal
# marks the row next to hidden ones with an arrow in the cursor's column ("↓ 2. Banana").
_ROW_RE = re.compile(r"^\s*(?:[❯↑↓]\s*)?(?P<digit>\d+)\.\s+(?:\[(?P<box>[ ✔])\]\s+)?(?P<label>.*?)\s*$")


# A preview box drawn right of the options: 2+ spaces, then its first border character.
_PREVIEW_RE = re.compile(r"\s{2,}[┌│└].*$")


def _left_column(line):
    """LINE without the preview box beside the options, so the box can't join a label."""
    return _PREVIEW_RE.sub("", line)


def _row_forms(screen):
    """[(digit, forms, has_cursor)] for each numbered row on SCREEN, top to bottom.

    FORMS is the label as it reads with 0, 1, 2... following lines folded in, since a
    narrow pane wraps a long label. A wrapped line and a description line under the
    option look alike, so a row keeps every reading and a caller picks the one it
    expects. Folding stops at a blank line, another row or a rule."""
    lines = [_left_column(line) for line in screen.splitlines()]
    out = []
    for i, line in enumerate(lines):
        m = _ROW_RE.match(line)
        if not m:
            continue
        forms = [m["label"]]
        for nxt in lines[i + 1:]:
            if not nxt.strip() or _ROW_RE.match(nxt) or _RULE_RE.match(nxt) or "╌" in nxt:
                break
            forms.append(forms[-1] + " " + nxt.strip())
        out.append((m["digit"], forms, line.lstrip().startswith("❯")))
    return out


def rows(screen):
    """[(digit, label, has_cursor)] for each numbered row on SCREEN, top to bottom."""
    return [(digit, forms[0], here) for digit, forms, here in _row_forms(screen)]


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


def _squash(text):
    """TEXT without whitespace. A pane narrower than a path or URL breaks it mid-word, so
    where the spaces were can't be read back from the screen."""
    return "".join(str(text).split())


def _digit_for(screen, label, prefix=False, exclude=()):
    """The digit shown next to LABEL; Mismatch when the label isn't there exactly once.

    LABEL may be a list of wordings of the same choice, of which exactly one row must match.
    EXCLUDE lists substrings that disqualify a row from a prefix match."""
    labels = [label] if isinstance(label, str) else list(label)
    hits = [d for d, forms, _ in _row_forms(screen) if any(_row_reads(forms, one, prefix, exclude) for one in labels)]
    if len(hits) != 1:
        raise Mismatch("%r is not on screen" % labels[0], "option")
    return hits[0]


def _row_reads(forms, label, prefix=False, exclude=()):
    """Whether a row, in one of its readings FORMS, is LABEL (or starts with it, for PREFIX)."""
    read, label = [_squash(f) for f in forms], _squash(label)
    if not prefix:
        return label in read
    return any(f.startswith(label) for f in read) and not any(_squash(x) in f for f in read for x in exclude)


def _ticked(screen, digit):
    """Whether the checkbox of the row numbered DIGIT is ticked."""
    found = [m for m in (_ROW_RE.match(_left_column(line)) for line in screen.splitlines()) if m]
    boxes = [m["box"] for m in found if m["digit"] == digit and m["box"]]
    if len(boxes) != 1:
        raise Mismatch("option %s has no checkbox on screen" % digit, "box")
    return boxes[0] == "✔"


def _text_row(record, dialog, screen):
    """The digit of the text field the cursor is on, or None. A digit typed there goes in as text."""
    row = next(((digit, forms) for digit, forms, here in _row_forms(screen) if here), None)
    if row is None or record.get("agent") != "claude":
        return None
    digit, forms = row
    if record.get("type") == "plan":
        return None if forms[0].startswith("Yes") else digit
    options = (dialog or {}).get("options")
    return digit if options and int(digit) > len(options) else None


def _digit_keys(record, step, screen, dialog):
    """The digit for STEP's row: none when the cursor is already in that text field."""
    digit = _digit_for(screen, step["digit"], step.get("prefix", False), step.get("exclude", ()))
    field = _text_row(record, dialog, screen)
    if field == digit:
        return []
    if field:
        raise Mismatch("the cursor is in a text field", "text-row")
    return [digit]


def _box_keys(record, step, screen, dialog):
    """The digit that brings STEP's checkbox to the wanted state: none when it is already there."""
    digit = _digit_for(screen, step["box"], step.get("prefix", False))
    if _ticked(screen, digit) == step["checked"]:
        return []
    if step.get("only_check"):
        raise Mismatch("%r is not as answered" % step["box"], "box")
    if _text_row(record, dialog, screen):
        raise Mismatch("the cursor is in a text field", "text-row")
    return [digit]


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
      {"expect_text": question, "header": str, "options": [label]}
                                   the dialog must ask exactly QUESTION, with these options
      {"digit": label, "prefix"?, "exclude"?}  press the digit shown next to LABEL
      {"box": label, "checked": bool, "prefix"?, "only_check"?}
                                   press the digit next to LABEL unless its checkbox is as CHECKED
                                   says; with only_check, refuse instead
      {"submit": True}             press Enter, with the cursor on the "Submit" row
      {"move_to": label}           press Down until the cursor is on LABEL's row
      {"key": name}                press a key from KEYS
      {"text": str}                type the text
      {"review": {question: str}, "headers": {question: header}}
                                   the review screen must list exactly these answers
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
    out.append({"digit": [choice["label"], *choice["also"]] if choice.get("also") else choice["label"],
                **({"prefix": True} if choice.get("match") == "prefix" else {}),
                **({"exclude": choice["exclude"]} if choice.get("exclude") else {})})
    if choice.get("text"):
        out += [{"text": text}, {"key": "ENTER"}]
    return out


def _question_steps(record, answer):
    questions = (record.get("question") or {}).get("questions") or []
    answers = answer.get("answers")
    if not questions or not isinstance(answers, dict) or set(answers) != {q.get("question") for q in questions}:
        raise ValueError("answers must name every question exactly once")
    reviewed = len(questions) > 1  # Claude 2.1.358 shows no review for one question, multi-select or not
    out, review = [], {}
    headers = {q["question"]: q.get("header") or q["question"] for q in questions}
    for q in questions:
        given = answers[q["question"]]
        labels = [o.get("label") for o in q.get("options") or []]
        out.append({"expect_text": q["question"], "header": headers[q["question"]], "options": labels})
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
            out += _box_steps(labels, chosen, reviewed)
            review[q["question"]] = ", ".join(sorted(chosen, key=labels.index))
        elif len(chosen) == 1:
            out.append({"digit": chosen[0]})  # selects and moves on
            review[q["question"]] = chosen[0]
        else:
            raise ValueError("%r takes one answer" % q["question"])
    if reviewed:
        out += [{"expect": "review"}, {"review": review, "headers": headers}, {"digit": "Submit answers"}]
    return out


def _box_steps(labels, chosen, reviewed):
    """The steps for a multi-select question. Every box is looked at, since one may have been
    ticked in the terminal before. Tab then moves on: to the next question or the review, or,
    without a review, to the "Submit" row. The ticks are read once more before that."""
    boxes = [{"box": label, "checked": label in chosen} for label in labels]
    if reviewed:
        return boxes + [{"key": "TAB"}]
    ticked = [{**box, "only_check": True} for box in boxes if box["checked"]]
    other = {"box": "Type something", "prefix": True, "checked": False, "only_check": True}
    # From the last row back up, as the cursor is near the end by now.
    return boxes + [other] + ticked[::-1] + [{"key": "TAB"}, {"submit": True}]


def resolve(record, step, screen, dialog=None):
    """The key presses (names from KEYS, or literal text) for STEP on SCREEN. DIALOG is the
    step that named the dialog being answered.

    Raises Mismatch when the screen doesn't fit the step: delivery then stops
    and reports the answer as stale."""
    agent = record.get("agent")
    if step.get("expect") == "input":
        if not idle_box(agent, screen):
            raise Mismatch("no empty input box on screen", "input-box")
        return []
    if "expect" in step:
        if not signature_matches(agent, step["expect"], screen):
            raise Mismatch("no %s dialog on screen" % step["expect"], "dialog")
        return []
    if "expect_text" in step:
        _check_question(screen, step)
        return []
    if "digit" in step:
        return _digit_keys(record, step, screen, dialog)
    if "box" in step:
        return _box_keys(record, step, screen, dialog)
    if "submit" in step:
        if not _ON_SUBMIT_RE.search(screen):
            raise Mismatch("the cursor is not on Submit", "submit-row")
        return ["ENTER"]
    if "move_to" in step:
        found = _row_forms(screen) or [(d, [t], here) for d, t, here in _plain_rows(screen)]
        target = [i for i, (_, forms, _) in enumerate(found) if _row_reads(forms, step["move_to"])]
        cursor = [i for i, (_, _, here) in enumerate(found) if here]
        if len(target) != 1 or len(cursor) != 1 or target[0] < cursor[0]:
            raise Mismatch("%r is not on screen below the cursor" % step["move_to"], "option")
        return ["DOWN"] * (target[0] - cursor[0])
    if "key" in step:
        return [step["key"]]
    if "text" in step:
        return [step["text"]]
    if "review" in step:
        shown = {_squash(k): _squash(v) for k, v in _review_answers(screen).items()}
        if shown not in _expected_reviews(step):
            raise Mismatch("review screen lists different answers", "review")
        return []
    raise ValueError("unknown step %r" % (step,))


# Claude 2.1.358 draws a bar before each line of a question that takes more than one.
_BAR_RE = re.compile(r"^\s*│ ?")


def _menu_start(lines):
    """Index of the first option of the dialog on screen, or None: the topmost row numbered 1 below
    the rule Claude draws above a dialog, or the topmost row when 1 is hidden. The transcript above
    that rule may hold numbered lines, and so may an option's description. A dialog with its top
    cut off has no rule, nor a transcript."""
    first = top = None
    for i, line in reversed(list(enumerate(lines))):
        m = _ROW_RE.match(_left_column(line))
        if m:
            top = i
            first = i if m["digit"] == "1" else first
        elif top is not None and _RULE_RE.match(line):
            break
    return top if first is None else first


# "↑ 2 more" above the first option on screen, "↓ 3 more" below the last.
_MORE_ROWS_RE = re.compile(r"^\s*[↑↓] \d+ more\s*$")


def _question_above(lines, start):
    """The question the dialog asks: the lines right above its first option, without their bars.
    Without bars it ends at a blank line; with them, a paragraph break has a bar as well."""
    end = start
    while end and (not lines[end - 1].strip() or _MORE_ROWS_RE.match(lines[end - 1])):
        end -= 1
    barred = bool(end and _BAR_RE.match(lines[end - 1]))
    top = end
    while top and (_BAR_RE.match(lines[top - 1]) if barred else lines[top - 1].strip()):
        top -= 1
    return "\n".join(_BAR_RE.sub("", line) if barred else line for line in lines[top:end])


def _check_options(lines, start, step):
    """Mismatch when an option's number is on screen, but not beside the recorded option.
    A description can start with a number too, so another row with that number is no mismatch."""
    shown = _row_forms("\n".join(lines[start:]))
    for number, option in enumerate(step.get("options") or [], 1):
        rows_so_numbered = [forms for digit, forms, _ in shown if digit == str(number)]
        if rows_so_numbered and not any(_row_reads(forms, option) for forms in rows_so_numbered):
            raise Mismatch("the options on screen are different", "options-differ")


def _check_question(screen, step):
    """Mismatch unless the dialog itself asks STEP's question. The transcript is not searched:
    it can quote an earlier question above a different dialog."""
    lines = screen.splitlines()
    start = _menu_start(lines)
    if start is None or _squash(_question_above(lines, start)) != _squash(step["expect_text"]):
        raise Mismatch("question not on screen", "question")
    _check_options(lines, start, step)


# --- a dialog taller than the pane ---
#
# Claude 2.1.358 then cuts the dialog's top off and says so above the key hints ("↑ 13 more lines", or
# "↑ 11 more lines · +2 more options" when options are hidden too).
# Page Up scrolls it, with a badge over the last line shown and, at times, the user's last prompt
# over the first. Ctrl+End, which the badge names, scrolls back down.
_CUT_RE = re.compile(r"^\s*↑ \d+ more lines?(?: · [^\n]*)?\n(\s*\n)*[^\n]*\besc to cancel\s*$", re.M)
_SCROLLED_BADGE = "Waiting for your answer"


def can_scroll(record, step, screen):
    """Whether SCREEN shows STEP's dialog with its top cut off, so scrolling can show the rest.
    Only the parts that are on screen are checked here, to not press keys in another program."""
    if record.get("agent") != "claude" or not _CUT_RE.search(screen):
        return False
    if "review" in step or step.get("expect") == "review":
        return any(_row_reads(forms, "Submit answers") for _, forms, _ in _row_forms(screen))
    return "expect_text" in step and _shows_end_of(screen, step)


def _shows_end_of(screen, step):
    lines = screen.splitlines()
    start = _menu_start(lines)
    if start is None or not _squash(step["expect_text"]).endswith(_squash(_question_above(lines, start))):
        return False
    try:
        _check_options(lines, start, step)
    except Mismatch:
        return False
    return True


def whole_dialog(screen):
    """Whether SCREEN reaches up to the rule Claude draws above a dialog."""
    lines = screen.splitlines()
    start = _menu_start(lines)
    return start is not None and any(_RULE_RE.match(line) for line in lines[:start])


def join_scrolled(view, below):
    """BELOW with the lines that VIEW, scrolled up from it, shows above it.
    Mismatch when the two don't overlap, since lines between them could be missing."""
    lines, known = view.splitlines(), below.splitlines()
    badge = next((i for i, line in enumerate(lines) if _SCROLLED_BADGE in line), len(lines))
    lines = [line.rstrip() for line in lines[:badge]]
    known = [line.rstrip() for line in known]
    if lines and lines[0].startswith("❯"):
        lines = lines[1:]
    if known and known[0].startswith("❯"):
        known = known[1:]
    for size in range(min(len(lines), len(known)), 1, -1):
        if lines[-size:] == known[:size] and any(known[:size]):
            return "\n".join(lines[:-size] + known)
    raise Mismatch("the terminal is too short to show the whole dialog", "too-short")


# --- options hidden by a short pane ---
#
# Claude 2.1.358 then shows only some options around the cursor. Down and Up move the cursor one
# option, show its row, stop at the ends and toggle nothing. A question says how many are hidden; a
# permission or plan dialog doesn't.
_HIDDEN_RE = re.compile(r"^\s*(?:[↑↓] \d+ more\s*$|(?:↑ \d+ more lines? · )?\+\d+ more options?\b)", re.M)
_ON_SUBMIT_RE = re.compile(r"^\s*❯\s*Submit\s*$", re.M)


def can_move(record, dialog, screen):
    """Whether SCREEN still shows DIALOG and moving the cursor may show an option that is not on
    screen, or leave a text field."""
    if record.get("agent") != "claude" or not dialog or not _ANY_CURSOR_RE.search(screen):
        return False
    if "expect_text" not in dialog:
        return record.get("type") in ("permission", "plan") and signature_matches("claude", dialog["expect"], screen)
    if not _HIDDEN_RE.search(screen) and not _text_row(record, dialog, screen):
        return False
    return _shows_question(screen, dialog)


def move_order(record, dialog, step, screen):
    """The arrow keys to try for STEP's row, the likelier first. Only a guess from the recorded order
    of the options: the row is still read on screen before its digit is typed."""
    if _text_row(record, dialog, screen):
        return ("UP", "DOWN")  # the text field is the last row
    options = dialog.get("options") or []
    label = step.get("digit") or step.get("box")
    wanted = options.index(label) + 1 if label in options else len(options) + 1
    cursor = next((int(digit) for digit, _, here in _row_forms(screen) if here), len(options) + 2)
    return ("UP", "DOWN") if options and wanted < cursor else ("DOWN", "UP")


_ANY_CURSOR_RE = re.compile(r"^\s*❯\s*(?:\d+\.|Submit|Next)", re.M)


def _shows_question(screen, step):
    if _CUT_RE.search(screen):
        return _shows_end_of(screen, step)
    try:
        _check_question(screen, step)
    except Mismatch:
        return False
    return True


def _expected_reviews(step):
    """The listings a review screen may show for STEP: keyed by question, or by header."""
    headers = step.get("headers", {})
    given = [(_squash(q), _squash(a)) for q, a in step["review"].items()]
    return [dict(given), {_squash(headers.get(q) or q): a for q, (_, a) in zip(step["review"], given)}]


_REVIEW_LINE_RE = re.compile(r"^\s*(\S.*?):\s{2,}(\S.*?)\s*$")


def _review_answers(screen):
    """{key: answer} from the review screen.

    2.1.289 lists " ● Question" then "   → Answer". 2.1.358 lists "  Header:  Answer"
    between its tab strip ("Ask  Q1 ✔  Submit") and the "Submit answers" row, so the key is the question's header."""
    out, question = {}, None
    for line in screen.splitlines():
        text = line.strip()
        if text.startswith("● "):
            question = _one_line(text[2:])
        elif text.startswith("→ ") and question is not None:
            out[question] = _one_line(text[2:])
            question = None
    return out or _tabbed_review_answers(screen)


def _tabbed_review_answers(screen):
    lines = screen.splitlines()
    top = _tab_strip_end(lines)
    if top is None:
        return {}
    out, key, column = {}, None, 0
    for line in lines[top + 1:]:
        if re.match(r"^\s*(❯\s*)?\d+\.", line):
            break
        if key and line.strip() and len(line) - len(line.lstrip()) >= column:
            out[key] += " " + line.strip()  # a wrapped answer goes on in the column it started in
            continue
        m = _REVIEW_LINE_RE.match(line)
        if m:
            key, column = _one_line(m.group(1)), m.start(2)
            out[key] = _one_line(m.group(2))
    return out


def _tab_strip_end(lines):
    """Index of the last line of the dialog's tab strip ("Ask  Q1 ✔  Submit"), which a narrow
    pane wraps over several lines; None without one."""
    for i in reversed(range(len(lines))):
        if not re.match(r"^\s*Ask\s", lines[i]):
            continue
        for j in range(i, len(lines)):
            if not lines[j].strip():
                break
            if re.search(r"\bSubmit\s*$", lines[j]):
                return j
    return None
