"""``sirr report``, ``review``, ``export`` and ``session delete``: looking at recorded sessions."""

from __future__ import annotations

import argparse
import sys
from collections.abc import Sequence
from pathlib import Path

from sirr.recording import RecordUnavailable, SessionReader
from sirr.report import ReportServer, open_report, recording_root
from sirr.ui.anomalies import anomaly_lines, run_review
from sirr.viewer import open_in_browser
from sirr.cli.common import EXIT_CONFIG_ERROR, EXIT_OK, EXIT_STARTUP_ERROR, PROG_NAME, _session_argument, _sessions_of, data_folder


def review_main(argv: Sequence[str]) -> int:
    """``sirr review SESSION``: the anomalies of a recorded session."""
    parser = argparse.ArgumentParser(
        prog=f"{PROG_NAME} review",
        description="Show the anomalies of a recorded session: rule warnings, decoding "
        "errors and dropped datagrams, each with its message.",
    )
    parser.add_argument("session", metavar="NAME", help="a protocol (its sessions are listed to choose "
                        "from), protocol@port, or a session folder")
    parser.add_argument("--collapse-threshold", type=int, default=16, metavar="N",
                        help="arrays longer than this start collapsed (default: %(default)s)")
    args = parser.parse_args(argv)
    session = _session_argument(args.session)
    if isinstance(session, str):
        print(f"{PROG_NAME}: {session}", file=sys.stderr)
        return EXIT_CONFIG_ERROR
    reader = SessionReader(session)
    if sys.stdin.isatty() and sys.stdout.isatty():
        run_review(reader, args.collapse_threshold, open_viewer=open_report)
    else:
        for line in anomaly_lines(reader):
            print(line)
    return EXIT_OK


def report_main(argv: Sequence[str]) -> int:
    """``sirr report [DIRECTORY]``: serve the recording viewer until Ctrl+C."""
    parser = argparse.ArgumentParser(
        prog=f"{PROG_NAME} report",
        description="Open the recording viewer in Chrome or Edge. The program serves it on "
        "127.0.0.1 only (other computers cannot reach it) until Ctrl+C. Without NAME, all "
        "recordings of the data folder are listed; a protocol or protocol@port opens the list "
        "of its sessions. A session that sirr run is recording is shown live, and the viewer's "
        "Monitor screen starts and stops runs and sends.",
    )
    parser.add_argument("folder", nargs="?", metavar="NAME", help="a protocol, protocol@port, or a "
                        "session or recording folder")
    parser.add_argument("--no-browser", action="store_true", help="only print the address")
    parser.add_argument("--serve", action="store_true",
                        help="for a program that starts the server: print one JSON line with the address, "
                             "the port and the token, open no browser, and stop when standard input closes")
    args = parser.parse_args(argv)
    if args.folder is None:
        folder = data_folder().recordings
    elif Path(args.folder).is_dir():
        folder = Path(args.folder)
    elif Path(args.folder).parent != Path(".") or Path(args.folder).suffix:
        print(f"{PROG_NAME}: not a session folder: {args.folder}", file=sys.stderr)
        return EXIT_CONFIG_ERROR
    else:
        folders, sessions = _sessions_of(args.folder)
        if not sessions:
            print(f"{PROG_NAME}: no session recorded yet for {args.folder} (in {data_folder().recordings})",
                  file=sys.stderr)
            return EXIT_CONFIG_ERROR
        # One folder (meter@5005) opens its session list; several ports open the recordings.
        folder = folders[0] if len(folders) == 1 else data_folder().recordings
    folder = folder.resolve()
    try:
        server = ReportServer(recording_root(folder))
    except OSError as exc:
        print(f"{PROG_NAME}: cannot start the viewer's server: {exc}", file=sys.stderr)
        return EXIT_STARTUP_ERROR
    url = server.url(folder)
    if args.serve:
        import json
        import threading

        print(json.dumps({"url": url, "port": server.port, "token": server.token}), flush=True)

        def until_stdin_closes() -> None:
            try:
                while sys.stdin.readline():
                    pass
            except (OSError, ValueError):
                pass
            server.shutdown()

        threading.Thread(target=until_stdin_closes, name="report-stdin", daemon=True).start()
    else:
        browser = "" if args.no_browser else open_in_browser(url)
        print(f"Viewer: {url}" + (f" (opened in {browser})" if browser else " (open it in Chrome or Edge)"))
        print("Serving on 127.0.0.1 only. Press Ctrl+C to stop.", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.stop()
    if not args.serve:
        print("Stopped.")
    return EXIT_OK


def export_main(argv: Sequence[str]) -> int:
    """``sirr export SESSION``: a session as JSONL or CSV, into the data folder's ``exports/``."""
    from sirr.report.export import ExportError, create_export, message_range, write_csv, write_jsonl

    parser = argparse.ArgumentParser(
        prog=f"{PROG_NAME} export",
        description="Write a recorded session, or part of it, for other tools: JSONL (one "
        "object per message with all decoded fields, as recording format 1 wrote them) or CSV "
        "(one row per message, one column per field). The file goes into the exports folder of "
        "the data folder, named after the session (demo@5000-20261111-090000.csv); a file that "
        f"exists is never replaced. {PROG_NAME} open exports shows the folder.",
    )
    parser.add_argument("session", metavar="NAME", help="a protocol (its sessions are listed to "
                        "choose from), protocol@port, or a session folder")
    output = parser.add_mutually_exclusive_group(required=True)
    output.add_argument("--jsonl", action="store_true", help="write JSONL")
    output.add_argument("--csv", action="store_true", help="write CSV (needs --fields)")
    parser.add_argument("--fields", metavar="A,B", help="CSV columns: field paths, comma-separated")
    parser.add_argument("--from", dest="start", metavar="WHEN",
                        help="first message: #N (message number) or a time, HH:MM[:SS] or ISO 8601")
    parser.add_argument("--to", dest="end", metavar="WHEN", help="last message, as --from")
    parser.add_argument("--only-anomalies", action="store_true",
                        help="only messages with rule warnings or decoding errors")
    args = parser.parse_args(argv)
    session = _session_argument(args.session)
    if isinstance(session, str):
        print(f"{PROG_NAME}: {session}", file=sys.stderr)
        return EXIT_CONFIG_ERROR
    if args.csv and not args.fields:
        print(f"{PROG_NAME}: --csv needs --fields", file=sys.stderr)
        return EXIT_CONFIG_ERROR
    reader = SessionReader(session)
    exports = data_folder().exports
    target: Path | None = None
    try:
        numbers = message_range(reader, args.start, args.end)
        fields = [field.strip() for field in (args.fields or "").split(",") if field.strip()]
        with create_export(exports, session, ".jsonl" if args.jsonl else ".csv") as out:
            target = Path(out.name)
            if args.jsonl:
                count = write_jsonl(reader, numbers, args.only_anomalies, out)
            else:
                count = write_csv(reader, numbers, args.only_anomalies, fields, out)
    except (ExportError, RecordUnavailable) as exc:
        if target is not None:
            target.unlink(missing_ok=True)  # nothing half written is left behind
        print(f"{PROG_NAME}: {exc}", file=sys.stderr)
        return EXIT_CONFIG_ERROR
    except OSError as exc:
        print(f"{PROG_NAME}: cannot write to {target or exports}: {exc}", file=sys.stderr)
        return EXIT_STARTUP_ERROR
    print(f"Wrote {count} messages to {target}")
    print(f"Open the folder: {PROG_NAME} open exports")
    return EXIT_OK


def session_main(argv: Sequence[str]) -> int:
    """``sirr session delete SESSION``: a session folder into the data folder's ``.trash``;
    ``sirr session save|reset --port N``: the terminal's s and r for a run that listens."""
    parser = argparse.ArgumentParser(prog=f"{PROG_NAME} session",
                                     description="Act on one recorded session, or on the sessions a "
                                     "run records now.")
    commands = parser.add_subparsers(dest="command", required=True, metavar="{save,reset,delete}")
    save = commands.add_parser(
        "save", help="New session: keep the sessions of a port that listens and start new ones",
        description="New session, as s in the terminal monitor, for a run that listens anywhere on this computer "
        "(a terminal, VS Code, the background): end the session of each protocol on the port, and "
        "the port's unmatched session, at the same moment; keep them; start the next ones. "
        "Reception goes on: each datagram is recorded in the ended session or in the next one. "
        "The request is a file the running process reads within half a second; this works the "
        "same on Windows, macOS and Linux.")
    save.add_argument("--port", type=int, required=True, metavar="N", help="the port that listens")
    reset = commands.add_parser(
        "reset", help="end the sessions of a port that listens, move them to the trash, start the next ones",
        description="As r in the terminal monitor: after a question, end the sessions of the port "
        "as New session does, move them into the data folder's .trash folder (removed first when the disk "
        "limit is reached) and start the next ones.")
    reset.add_argument("--port", type=int, required=True, metavar="N", help="the port that listens")
    reset.add_argument("--yes", action="store_true", help="do not ask")
    delete = commands.add_parser(
        "delete", help="move a session to the trash",
        description="Move a session folder into the data folder's .trash folder "
        "(.trash/TIME-RUN-SESSION/recordings/RUN/SESSION), after asking. A session that is "
        "recorded now is refused: stop its run first.")
    delete.add_argument("session", metavar="SESSION", help="a session folder, or RUN/SESSION in the "
                        "recordings (meter@5005/20261124-145800); in a terminal also a protocol or "
                        "protocol@port, whose sessions are listed to choose from")
    delete.add_argument("--yes", action="store_true", help="do not ask")
    args = parser.parse_args(argv)
    if args.command in ("save", "reset"):
        return _switch_sessions(args.command, args.port, getattr(args, "yes", False))
    return _delete_session(args.session, args.yes)


def _switch_sessions(action: str, port: int, yes: bool) -> int:
    """``sirr session save|reset --port N``: ask the process that listens on N, wait, report."""
    from sirr.run.running import SessionRequestError, ask_session, runs_on_port, session_answer_lines

    data = data_folder()
    if action == "reset" and not yes:
        runs = runs_on_port(data, port)
        if runs:  # nothing listens: ask_session says so, without a question
            if not sys.stdin.isatty():
                print(f"{PROG_NAME}: nothing was discarded; to reset without a question add --yes",
                      file=sys.stderr)
                return EXIT_CONFIG_ERROR
            try:
                answer = input(f"Discard the sessions of udp/{port} ({', '.join(run.name for run in runs)})? "
                               "They go to the trash and the next ones start. y/N ").strip().lower()
            except EOFError:
                answer = ""
            if answer not in ("y", "yes"):
                print("Nothing was discarded.")
                return EXIT_OK
    try:
        result = ask_session(data, port, action)
    except SessionRequestError as exc:
        print(f"{PROG_NAME}: {exc}", file=sys.stderr)
        return EXIT_CONFIG_ERROR
    for line in session_answer_lines(result):
        print(line)
    return EXIT_OK if result.get("ok") else EXIT_CONFIG_ERROR


def _delete_session(text: str, yes: bool) -> int:
    import json

    from sirr.protocols.library import LibraryError, delete_session, refuse_recorded_now, session_folder

    data = data_folder()
    try:
        session = session_folder(data, text)
    except LibraryError as exc:
        if Path(text).parent != Path(".") or Path(text).suffix or Path(text).is_dir():
            print(f"{PROG_NAME}: {exc}", file=sys.stderr)
            return EXIT_CONFIG_ERROR
        if not sys.stdin.isatty():  # a protocol: never the newest one without a question
            print(f"{PROG_NAME}: give the session to delete: its folder, or RUN/SESSION "
                  f"(meter@5005/20261124-145800); a protocol's sessions are listed to choose from only "
                  f"in a terminal", file=sys.stderr)
            return EXIT_CONFIG_ERROR
        chosen = _session_argument(text)
        if isinstance(chosen, str):
            print(f"{PROG_NAME}: {chosen}", file=sys.stderr)
            return EXIT_CONFIG_ERROR
        session = chosen.resolve()
    name = f"{session.parent.name}/{session.name}"
    try:
        refuse_recorded_now(session)  # said before the question: there is nothing to decide
    except LibraryError as exc:
        print(f"{PROG_NAME}: {exc}", file=sys.stderr)
        return EXIT_CONFIG_ERROR
    try:
        info = json.loads((session / "session.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        info = {}
    count = (info.get("counters") or {}).get("recorded") if isinstance(info, dict) else None
    print(f"Session {name}" + (f" ({count:,} messages)" if isinstance(count, int) else "")
          + f": it goes to the trash ({data.root / '.trash'}).")
    if not yes:
        if not sys.stdin.isatty():
            print(f"{PROG_NAME}: nothing was deleted; to delete without a question add --yes", file=sys.stderr)
            return EXIT_CONFIG_ERROR
        try:
            answer = input(f"Move session {name} to the trash? y/N ").strip().lower()
        except EOFError:
            answer = ""
        if answer not in ("y", "yes"):
            print("Nothing was deleted.")
            return EXIT_OK
    try:
        target = delete_session(data, session)
    except LibraryError as exc:
        print(f"{PROG_NAME}: {exc}", file=sys.stderr)
        return EXIT_CONFIG_ERROR
    except OSError as exc:
        print(f"{PROG_NAME}: cannot move {name} to the trash: {exc}", file=sys.stderr)
        return EXIT_STARTUP_ERROR
    print(f"Deleted: moved to {target}")
    return EXIT_OK
