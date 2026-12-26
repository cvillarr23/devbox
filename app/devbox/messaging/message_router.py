"""Resolve devbox-msg addresses and route messages to each recipient's home store.

Runs in the devbox server. The sender is always the session the request came
from (the Unix-socket URL or the relay connection), never a message field.
"""
import asyncio
import contextlib
import json
import time
from pathlib import Path

from devbox.store import devbox_store as store
from devbox.store import events
from devbox.store import message_edges
from devbox.messaging import messages

RELATIONS = ("parent", "children", "siblings")
WATCHED_KINDS = ("done", "question", "blocker")  # what a sender's messages can end a `devbox watch child` on
TAKE_PAGES = 20  # the most pages remote_unread asks one helper for
TAKE_SECONDS = 30  # and the time after which it asks for no more


def _split(address):
    session, _, pane = address.partition(":")
    if not store.valid_name(session):
        raise ValueError("invalid address: %r (use SESSION or SESSION:PANE)" % address)
    return session, messages._pane_or_none(pane)


def _parent(name):
    """The parent link spawn records: "SESSION" or "SESSION:PANE", else None."""
    meta = store.read_meta(name)
    return meta["parent"] if meta["parent"] and store.link_valid(meta) else None


def _parent_ended(name):
    """The name of NAME's parent when that link no longer resolves, else None."""
    meta = store.read_meta(name)
    return meta["parent"].partition(":")[0] if meta["parent"] and not store.link_valid(meta) else None


def _is_child_of(link, session, pane):
    """A link to SESSION:PANE belongs to that agent; a bare SESSION link (or a
    sender with no pane) matches any agent of the session."""
    if not link:
        return False
    parent_session, parent_pane = _split(link)
    return parent_session == session and (pane is None or parent_pane is None or parent_pane == pane)


def _children(rt, session, pane):
    return sorted(name for name, link in store.child_links(session).items()
                  if name in rt.sessions and _is_child_of(link, session, pane))


def _siblings(rt, session):
    link = _parent(session)
    if not link:
        return []
    parent_session, parent_pane = _split(link)
    return [name for name in _children(rt, parent_session, parent_pane) if name != session]


def _primary_pane(rt, session):
    """The pane of the session's only agent. None when no agent runs (the
    first one to start claims it). Several agents is refused, never guessed."""
    agents = rt.status(session)["agents"]
    panes = sorted({a["pane"] for a in agents}, key=int)
    if len(panes) <= 1:
        return panes[0] if panes else None
    listing = ", ".join("%s (%s)" % (p, "/".join(sorted({a["agent"] for a in agents if a["pane"] == p})))
                        for p in panes)
    raise ValueError("ambiguous: %s has agents in panes %s; use %s:<pane>" % (session, listing, session))


def _addresses(rt, sender, pane, to):
    """Recipient addresses for TO, before primary-agent resolution."""
    if to == "parent":
        link = _parent(sender)
        if not link:
            ended = _parent_ended(sender)
            if ended:
                raise ValueError("parent %s has ended; ask the user to adopt this session or use devbox adopt" % ended)
            raise ValueError("no parent recorded for %s (see devbox-msg who)" % sender)
        return [_split(link)]
    if to == "children":
        return [(name, None) for name in _children(rt, sender, pane)]
    if to == "siblings":
        return [(name, None) for name in _siblings(rt, sender)]
    return [_split(to)]


def _targets(rt, sender, pane, to):
    addresses = [_followed(rt, session, target) for session, target in _addresses(rt, sender, pane, to)]
    if not addresses:
        raise ValueError("no %s recorded for %s (see devbox-msg who)" % (to, sender))
    for session, _ in addresses:
        if session not in rt.sessions:
            raise ValueError("unknown session: %s" % session)
    return [(session, target or _primary_pane(rt, session)) for session, target in addresses]


def _followed(rt, session, pane):
    """(SESSION, PANE), or (its successor, any pane) when SESSION ended by handing over to a live one:
    a pane of the old session means nothing in the new."""
    if session in rt.sessions:
        return session, pane
    heir = store.successor_of(session, rt.sessions)
    return (heir, None) if heir else (session, pane)


def _outbox(name):
    return Path(store.state_dir()) / "outbox" / name


def _queue(name, record):
    folder = _outbox(name)
    folder.mkdir(parents=True, exist_ok=True)
    store._atomic_write(str(folder / ("%d.json" % time.time_ns())), json.dumps(record))


def _remote_connected(rt, name):
    return name in rt.remotes and rt.sessions[name]["connection"] == "connected"


async def _route(rt, sender, session, pane, kind, body, urgency=None, watch=None, refs=None, rollup=None):
    # The server resolves urgency (session setting, user config, children), since a
    # remote helper has none of them; the helper stores the answer.
    record = {"from": sender, "pane": pane, "kind": kind, "body": body,
              "urgent": messages.resolve_urgent(session, kind, urgency)}
    if watch:
        record["watch"] = watch
    record.update(_envelope_fields(refs, rollup))
    address = session + (":" + pane if pane else "")
    reporter = store.ensure_uid(sender["session"]) if kind == "done" and sender["session"] != messages.USER else None
    result = await _deliver(rt, session, pane, kind, body, sender, record, address)  # the sender's name may be reused meanwhile
    if reporter is not None:
        _record_done(session, sender["session"], reporter, result.get("id"))
    if kind in WATCHED_KINDS and sender["session"] in rt.sessions and hasattr(rt, "note_child_message"):
        rt.note_child_message(sender["session"], session, kind, body)  # a watch of the sender may end on it
    return result


def _record_done(pm, child, uid, message_id):
    """The digest's evidence that CHILD reported done to PM, local or remote, and the report step of the
    child's workflow; best effort, after delivery. MESSAGE_ID (None while queued for an offline target) lets
    the digest skip a done the PM has read already."""
    try:
        events.append(pm, "child_done", child=child, child_uid=uid, message_id=message_id)
        store.mark_attention(child, {"report": time.time()})
    except (OSError, ValueError) as exc:
        print("Could not record the done from %s to %s: %s" % (child, pm, exc), flush=True)


def _envelope_fields(refs, rollup):
    """The envelope's REFS and ROLLUP for a record, checked here so a remote target never refuses them."""
    fields = {"refs": messages._refs(refs), "rollup": messages._rollup(rollup)}
    return {k: v for k, v in fields.items() if v}


def _deliver_request(remote, session, record):
    """The helper's `deliver` request for RECORD. A helper without the `envelope` feature would drop the refs
    and rollup, so they are left out for it."""
    if "envelope" not in remote.features:
        record = {k: v for k, v in record.items() if k not in ("refs", "rollup")}
    return {"operation": "deliver", "session": session, **record}


async def _deliver(rt, session, pane, kind, body, sender, record, address):
    if rt.sessions[session]["target"]["type"] == "local":
        ident = messages.deliver(session, sender, pane, kind, body, urgent=record["urgent"],
                                  watch=record.get("watch"), as_user=sender["session"] == messages.USER,
                                  refs=record.get("refs"), rollup=record.get("rollup"))
        return {"to": address, "id": ident, "delivery": "inbox"}
    if _remote_connected(rt, session):
        try:
            result = await rt.remotes[session].call(_deliver_request(rt.remotes[session], session, record))
            return {"to": address, "id": result["id"], "delivery": "inbox"}
        except (RuntimeError, OSError, asyncio.TimeoutError):
            pass
    _queue(session, record)
    return {"to": address, "id": None, "delivery": "queued until %s reconnects" % session}


async def send(rt, sender, args):
    pane = messages._pane_or_none(args.get("from_pane"))
    urgency = args.get("urgency") or None
    origin = messages._validated({"session": sender, "pane": pane}, args.get("kind"), args.get("body"), urgency)
    targets = _targets(rt, sender, pane, args.get("to", ""))
    return {"delivered": [await _send_counted(rt, origin, session, target, args["kind"], args["body"], urgency)
                          for session, target in targets]}


async def _send_counted(rt, origin, session, pane, kind, body, urgency):
    """Route one agent's message, then count it on the edge between the two sessions. The uids are read before
    the send, since either name may be reused while it is awaited."""
    ends = _edge_ends(rt, origin["session"], session)
    result = await _route(rt, origin, session, pane, kind, body, urgency)
    if ends:
        _record_edge(rt, *ends)
    return result


def _edge_ends(rt, sender, recipient):
    """(sender uid, recipient uid), or None for a note to oneself, a sender with no session, or an end without a
    readable uid. Never creates a session folder: one that is gone belongs to a session that just ended."""
    if sender == recipient or sender not in rt.sessions:
        return None
    try:
        ends = store.ensure_uid(sender), store.ensure_uid(recipient)
        return ends if all(ends) else None
    except (OSError, ValueError) as exc:
        print("Could not read the uids of %s and %s: %s" % (sender, recipient, exc), flush=True)
        return None


def _record_edge(rt, from_uid, to_uid):
    """Best effort: the message is already delivered."""
    try:
        message_edges.record(from_uid, to_uid, lambda: live_uids(rt.sessions))
    except (OSError, ValueError) as exc:
        print("Could not count the message from %s to %s: %s" % (from_uid, to_uid, exc), flush=True)


def live_uids(names):
    """The uids of the sessions NAMES."""
    return {store.read_meta(name)["uid"] for name in names} - {""}


async def send_as_user(rt, targets, kind, body, urgency=None):
    """Dashboard user action: send as the reserved `user` sender. TARGETS are
    (session, pane) pairs the caller validated. Routed like any message, so an
    offline remote target queues it."""
    origin = messages._validated({"session": messages.USER}, kind, body, urgency, as_user=True)
    return [await _route(rt, origin, session, pane, kind, body, urgency) for session, pane in targets]


async def flush_outbox(rt, name):
    """Deliver messages queued while NAME's remote target was offline, oldest first."""
    for path in sorted(_outbox(name).glob("*.json")):
        record = json.loads(path.read_text())
        # ValueError is the target rejecting this record; drop it rather than
        # let one bad message fail every later poll. Offline errors propagate.
        with contextlib.suppress(ValueError):
            await rt.remotes[name].call(_deliver_request(rt.remotes[name], name, record))
        path.unlink()


def take_undelivered(name):
    """NAME's messages nobody has read yet: unread ones in its local inbox and any still queued for its
    offline target, as records for forward(). The queued files are removed, since they now go elsewhere."""
    records = [_record(m) for m in messages.inbox(name, unread=True)]
    for path in sorted(_outbox(name).glob("*.json")):
        with contextlib.suppress(OSError, ValueError):
            records.append(json.loads(path.read_text()))
            path.unlink()
    return records


async def remote_unread(remote, name, uid):
    """The unread messages in the helper's inbox of the ended session NAME, a page at a time as (records for
    forward(), how many are still unread there): the helper has marked a page read, so it is forwarded before
    the next one can fail. Stops after TAKE_PAGES pages or TAKE_SECONDS, so a helper that always has more cannot
    keep it going. Nothing from a helper without the `take-unread` feature."""
    if "take-unread" not in remote.features:
        return
    deadline = time.monotonic() + TAKE_SECONDS
    for _ in range(TAKE_PAGES):
        seconds = deadline - time.monotonic()
        if seconds <= 0:
            return
        page = await remote.call({"operation": "take-unread", "session": name, "uid": uid}, timeout=min(seconds, 15))
        yield [_record(m) for m in page["messages"]], page["left"]
        if not page["left"]:
            return


def _record(message):
    """MESSAGE as a record to forward. Its rollup is left behind: those ids belong to the old inbox."""
    return {"from": message["from"], "pane": None, "kind": message["kind"], "body": message["body"],
            "urgent": message.get("urgent", False), **({"refs": message["refs"]} if message.get("refs") else {})}


async def forward(rt, records, old, heir):
    """Deliver RECORDS (from take_undelivered) to HEIR, each marked as sent to OLD. Best effort: a
    message that fails is reported and skipped. Returns how many were delivered."""
    count = 0
    for record in records:
        body = "(forwarded from %s) %s" % (old, record["body"])
        forwarded = {k: v for k, v in record.items() if k != "rollup"}  # a queued record's ids are the old inbox's
        forwarded.update(pane=None, body=body)
        try:
            await _deliver(rt, heir, None, record["kind"], body, record["from"], forwarded, heir)
            count += 1
        except (KeyError, OSError, ValueError, RuntimeError) as exc:
            print("Could not forward a message for %s to %s: %s" % (old, heir, exc), flush=True)
    return count


def queued_count(name):
    return len(list(_outbox(name).glob("*.json")))


def _session_row(rt, name):
    status = rt.status(name)
    return {"name": name, "environment": rt.sessions[name]["environment"],
            "connection": status["connection"], "status": status["state"],
            "parent": _parent(name), "unread": status.get("unread", 0), "stuck": status.get("stuck"),
            "agents": [{k: a.get(k) for k in ("pane", "agent", "state")} for a in status["agents"]]}


def who(rt, sender, args):
    pane = messages._pane_or_none(args.get("from_pane"))
    return {"me": sender + (":" + pane if pane else ""), "parent": _parent(sender),
            "children": _children(rt, sender, pane), "siblings": _siblings(rt, sender),
            "sessions": [_session_row(rt, name) for name in rt.sessions]}


def _kind_list(value):
    kinds = [k for k in (value or []) if k]
    for kind in kinds:
        if kind not in messages.KINDS:
            raise ValueError("kind must be one of: " + ", ".join(messages.KINDS))
    return kinds


def config(rt, sender, args):
    """Show or change which kinds nudge SESSION. `nudge`/`quiet` replace that list; `reset` clears both."""
    session = args.get("session", "")
    if session not in rt.sessions:
        raise ValueError("unknown session: %s" % session)
    setting = dict(messages._setting(session))
    if args.get("reset"):
        setting = {}
    for key in store.MESSAGE_SETTING_KEYS:
        if args.get(key) is not None:
            setting[key] = _kind_list(args[key])
    if args.get("reset") or any(args.get(k) is not None for k in store.MESSAGE_SETTING_KEYS):
        store.update_meta(session, {"messages": setting})
    return {"session": session, "setting": setting,
            "nudges": [k for k in messages.KINDS if messages.resolve_urgent(session, k)]}
