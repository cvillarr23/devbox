#!/usr/bin/env python3
"""Read/write this devbox session's notepad (shown in the dashboard's Notes
session widget).

The session is detected from the attached pane, Zellij environment or exact agent
registration. Detection fails if no unique live session can be identified.

  devbox-notes cat              print the notes
  devbox-notes append TEXT      append TEXT as a new line (or `append -` for stdin)
  devbox-notes write            replace the whole notepad with stdin
  devbox-notes path             print the notes file path
  devbox-notes handoff          print on or off: whether the devbox-handoff skill is enabled
  devbox-notes --session NAME … target another session
"""
import argparse
import sys

from devbox.store import devbox_store as store  # noqa: E402
from devbox.agents.current_session import detect, SessionDetectionError  # noqa: E402


def main():
    p = argparse.ArgumentParser(prog="devbox-notes", description=__doc__,
                                formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--session", help="session name (default: automatic detection)")
    sub = p.add_subparsers(dest="cmd", required=True)
    sub.add_parser("cat")
    sub.add_parser("path")
    sub.add_parser("handoff")
    ap = sub.add_parser("append")
    ap.add_argument("text", help="text to append, or - to read stdin")
    wp = sub.add_parser("write")
    wp.add_argument("source", nargs="?", default="-", help="- (stdin, the default)")
    args = p.parse_args()

    try:
        session = detect(args.session)["session"]
    except SessionDetectionError as exc:
        p.error(str(exc))

    if args.cmd == "cat":
        sys.stdout.write(store.read_notes(session)[0])
    elif args.cmd == "path":
        print(store.notes_path(session))
    elif args.cmd == "handoff":
        print(store.read_meta(session)["handoff"])
    elif args.cmd == "append":
        text = sys.stdin.read() if args.text == "-" else args.text
        store.append_notes(session, text)
    elif args.cmd == "write":
        if args.source != "-":
            p.error("write only reads stdin (use `-` or nothing)")
        store.write_notes(session, sys.stdin.read())


if __name__ == "__main__":
    main()
