"""``sirr run``: monitoring."""

from __future__ import annotations

import argparse
import json
import sys
import threading
from collections.abc import Sequence
from datetime import datetime
from pathlib import Path
from typing import Any

from sirr.run.app import (
    GroupPresenter,
    MonitorApp,
    MonitorGroup,
    Presenter,
    StartupError,
    create_apps,
)
from sirr.protocols.library import DataFolder, LibraryError, delete_session
from sirr.report import open_report
from sirr.recording.session import SESSION_FILE
from sirr.run.runspec import RunError, RunSpec, SettingsError, build_port_runs, build_runs, command_line, parse_ports
from sirr.ui import PlainPresenter, TerminalMonitor
from sirr.cli.common import (
    EXIT_CONFIG_ERROR,
    EXIT_OK,
    EXIT_SHUTDOWN_INCOMPLETE,
    EXIT_STARTUP_ERROR,
    EXIT_USAGE,
    PROG_NAME,
    _print_session,
    _protocol_argument,
    _protocol_list,
    data_folder,
)


def bare_label(run: RunSpec) -> str:
    """The start screen of a port without a protocol, honest about what it does (D-23)."""
    return f"udp/{run.port} · no protocol · datagrams are recorded as bytes"


def format_config_summary(run: RunSpec, unmatched_port: int | None = None) -> str:
    settings = run.settings
    if run.bare:
        limit = f"{settings.max_total_size_mb} MB in all" if settings.max_total_size_mb else "no limit"
        return (f"Run: {bare_label(run)}\n"
                f"  listen:    {run.bind_ip}:{run.port}\n"
                f"  no data:   {settings.no_data_timeout_seconds:g} s\n"
                f"  recording: {run.sessions_directory} ({settings.max_file_size_mb} MB per file, {limit})")
    if unmatched_port is not None:
        return (f"Unmatched datagrams of port {unmatched_port} (other message types: no protocol takes them)\n"
                f"  recording: {run.sessions_directory}")
    limit = f"{settings.max_total_size_mb} MB in all" if settings.max_total_size_mb else "no limit"
    lines = [
        f"Run: {run.name}",
        f"  listen:    {run.bind_ip}:{run.port}",
        f"  parser:    {run.parser_module}",
        f"  rules:     {run.rules_file if run.rules_file is not None else 'none'}",
        f"  queue:     {settings.queue_capacity} datagrams",
        f"  refresh:   {settings.refresh_rate_hz:g} Hz",
        f"  no data:   {settings.no_data_timeout_seconds:g} s",
        f"  recording: {run.sessions_directory}"
        f" ({settings.max_file_size_mb} MB per file, {limit})",
    ]
    return "\n".join(lines)


def trash_session(data: DataFolder, session: Path) -> Path:
    """Move a session of this run into the data folder's trash (D-39), as ``sirr session
    delete`` does: ``<data>/.trash/<time>-<run>-<session>/recordings/<run>/<session>/``.

    Its lock rule holds here too. After r the run goes on: this process holds the run
    folder's lock, so no other run can start there, and the session is not the latest (the
    switch made the next one first), so it is not refused. After q the run has ended and its
    lock is free: the lock is held during the move, so that no run starts meanwhile; a run
    that started since, before its first session, has the session refused (LibraryError)."""
    return delete_session(data, session)


def create_presenter(run: RunSpec, app: MonitorApp | None = None, data: DataFolder | None = None) -> Presenter:
    """Full-screen monitor on an interactive terminal, plain status lines otherwise; r of
    the full-screen monitor needs ``data``, where its trash is."""
    if sys.stdin.isatty() and sys.stdout.isatty():
        return TerminalMonitor(
            listen_address=bare_label(run) if run.bare else f"{run.bind_ip}:{run.port}",
            collapse_threshold=run.settings.array_collapse_threshold,
            switch_session=app.switch_session if app is not None else None,
            open_viewer=open_report,
            trash_session=(lambda session: trash_session(data, session)) if data is not None else None,
        )
    return PlainPresenter(sys.stdout)


def create_group_presenter(group: MonitorGroup, data: DataFolder | None = None) -> GroupPresenter:
    """``create_presenter`` for several runs: 1-9 choose the one shown."""
    runs = [app.config for app in group.apps]
    if sys.stdin.isatty() and sys.stdout.isatty():
        return TerminalMonitor(
            listen_address="",
            collapse_threshold=runs[0].settings.array_collapse_threshold,
            channels=[(run.name, bare_label(run) if run.bare else f"{run.bind_ip}:{run.port}") for run in runs],
            switch_sessions=group.switch_sessions,
            open_viewer=open_report,
            trash_session=(lambda session: trash_session(data, session)) if data is not None else None,
        )
    return PlainPresenter(sys.stdout, names=[run.name for run in runs])


class _LineParser(argparse.ArgumentParser):
    """The parser of a saved line: a usage error is a ``ValueError``, not an exit."""

    def error(self, message: str) -> None:  # type: ignore[override]
        raise ValueError(message)


def run_parser(cls: type[argparse.ArgumentParser] = argparse.ArgumentParser) -> argparse.ArgumentParser:
    parser = cls(
        prog=f"{PROG_NAME} run",
        usage=f"{PROG_NAME} run [PROTOCOL ...] --port N[,M] [--rules NAME] [--save NAME]\n       "
        f"{PROG_NAME} run --saved NAME [--show]",
        description="Receive, decode, monitor and record UDP datagrams of PROTOCOL on port N "
        "(sirr run meter --port 5005). Several protocols on one port share it: SIRR selects the "
        "protocol of each datagram. Two ports (--port 5005,5006) monitor each protocol on each. "
        "Each protocol on each port records its own sessions (recordings/meter@5005); 1-9 choose "
        "the one shown. Without a protocol (sirr run --port 5005) every datagram of the port is "
        "recorded as bytes in port-5005-unmatched and shown as bytes: to see what arrives before "
        "the format is known. Without --port nothing starts: the command, the ports the protocol "
        "was recorded on and the saved runs that use it are printed. --save NAME also adds the "
        "arguments as a line to saved/NAME.run; --saved NAME starts every line of that file.",
        epilog=f"examples:\n  {PROG_NAME} run meter --port 5005\n  {PROG_NAME} run meter status --port 5005"
        f"\n  {PROG_NAME} run meter --port 5005,5006 --rules bench\n  {PROG_NAME} run --port 5005"
        f"\n  {PROG_NAME} run meter --port 5005 --save lab\n  {PROG_NAME} run --saved lab",
        formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("protocols", nargs="*", metavar="PROTOCOL", help="protocol name (sirr run alone lists them)")
    parser.add_argument("--port", metavar="N[,M]", help="the UDP port, or several separated by commas")
    parser.add_argument("--rules", metavar="NAME", help="another rules file of each protocol "
                        "(protocols/<p>/NAME.rules.ini) instead of <p>.rules.ini")
    parser.add_argument("--save", metavar="NAME", help="also add this command's arguments as a line to "
                        "saved/NAME.run (sirr saved lists the files)")
    parser.add_argument("--saved", metavar="NAME", help="start every line of saved/NAME.run instead")
    parser.add_argument("--show", action="store_true", help="with --saved: print the lines as commands and stop")
    return parser


def parse_run_line(data: DataFolder, words: list[str], saved: tuple[str, int]) -> list[RunSpec]:
    """The runs of one saved line, checked as the command would check it (D-21, rule 5).

    Raises ``ValueError`` with the reason (the caller names the file and line).
    """
    from sirr.run.saved import check_words

    try:
        check_words(words)
    except Exception as exc:  # noqa: BLE001 - SavedError: the reason is the message
        raise ValueError(str(exc)) from None
    args = run_parser(_LineParser).parse_args(words)
    if args.save or args.saved or args.show:
        raise ValueError("a saved line holds a run, not --save, --saved or --show")
    if args.port is None:
        raise ValueError("a saved line needs --port")
    if args.rules and not args.protocols:
        raise ValueError("--rules needs a protocol: a port without a protocol has no rules")
    ports = parse_ports(args.port)
    for name in args.protocols:
        found = _protocol_argument(data, name)
        if found != name:
            raise ValueError(found)
    try:
        if not args.protocols:
            return build_port_runs(data, ports, command_line(["run", *words]), saved)
        return build_runs(data, args.protocols, ports, args.rules, command_line(["run", *words]), saved)
    except (RunError, SettingsError) as exc:
        raise ValueError(str(exc)) from None


def _without_option(argv: Sequence[str], option: str) -> list[str]:
    """``argv`` without ``option`` and its value (``--save lab`` or ``--save=lab``)."""
    words = list(argv)
    kept: list[str] = []
    skip = False
    for word in words:
        if skip:
            skip = False
            continue
        if word == option:
            skip = True
            continue
        if word.startswith(option + "="):
            continue
        kept.append(word)
    return kept


def run_main(argv: Sequence[str]) -> int:
    """``sirr run PROTOCOL [PROTOCOL ...] --port N[,M]``: monitor until Ctrl+C or q."""
    from sirr.run.saved import SavedError, add_line, read_lines

    parser = run_parser()
    args = parser.parse_args(argv)
    data = data_folder()
    if args.saved:
        if args.protocols or args.port or args.rules or args.save:
            parser.error("--saved NAME takes no protocol, port or rules: the file holds them")
        try:
            lines = read_lines(data, args.saved, "run")
        except SavedError as exc:
            print(f"{PROG_NAME}: {exc}", file=sys.stderr)
            return EXIT_CONFIG_ERROR
        if args.show:
            for _, words in lines:
                print(command_line(["run", *words]))
            return EXIT_OK
        runs: list[RunSpec] = []
        for number, words in lines:
            try:
                runs += parse_run_line(data, words, (f"{args.saved}.run", number))
            except ValueError as exc:
                print(f"{PROG_NAME}: saved/{args.saved}.run line {number} ({' '.join(words)}): {exc}",
                      file=sys.stderr)
                return EXIT_CONFIG_ERROR
        seen: dict[str, int] = {}
        for run in runs:
            if run.name in seen and run.saved is not None:
                print(f"{PROG_NAME}: saved/{args.saved}.run: {run.name} is in line {seen[run.name]} and "
                      f"line {run.saved[1]}", file=sys.stderr)
                return EXIT_CONFIG_ERROR
            seen[run.name] = run.saved[1] if run.saved else 0
    else:
        if args.show:
            parser.error("--show goes with --saved NAME")
        if not args.protocols and args.port is None:
            print(f"{PROG_NAME} run needs a protocol and a port, or a port alone to see what arrives.\n"
                  f"{_protocol_list(data)}\n{_saved_list(data)}Example: {PROG_NAME} run "
                  f"{(data.protocol_names() or ['NAME'])[0]} --port 5005", file=sys.stderr)
            return EXIT_USAGE
        for name in args.protocols:
            found = _protocol_argument(data, name)
            if found != name:
                print(f"{PROG_NAME}: {found}", file=sys.stderr)
                return EXIT_CONFIG_ERROR
        if args.port is None:
            print(_without_port(data, args.protocols), file=sys.stderr)
            return EXIT_USAGE
        if args.rules and not args.protocols:
            parser.error("--rules needs a protocol: a port without a protocol has no rules")
        try:
            ports = parse_ports(args.port)
        except ValueError as exc:
            parser.error(str(exc))
        try:
            if not args.protocols:
                runs = build_port_runs(data, ports, command_line(["run", *argv]))
            else:
                runs = build_runs(data, args.protocols, ports, args.rules, command_line(["run", *argv]))
        except (RunError, SettingsError) as exc:
            print(f"{PROG_NAME}: {exc}", file=sys.stderr)
            return EXIT_CONFIG_ERROR
    problem = _conflict(runs)
    if problem:
        print(f"{PROG_NAME}: {problem}", file=sys.stderr)
        return EXIT_CONFIG_ERROR
    if args.save:
        try:
            number = add_line(data, args.save, "run", _without_option(argv, "--save"))
        except SavedError as exc:
            print(f"{PROG_NAME}: {exc}", file=sys.stderr)
            return EXIT_CONFIG_ERROR
        print(f"Saved as line {number} of saved/{args.save}.run: {PROG_NAME} run --saved {args.save}")

    try:
        if all(run.bare for run in runs):
            apps, notes = [MonitorApp.create_bare(run) for run in runs], []
        else:
            # Every port is selected (D-17, D-42). The line of each check at once, in the log
            # too (the control API reads it while it waits).
            apps, notes = create_apps(runs, lambda line: print(line, flush=True))
        for note in notes:
            print(f"Note: {note}")
        group = MonitorGroup(apps)
        if len(apps) == 1:
            apps[0].start()
        else:
            group.start()
    except StartupError as exc:
        print(f"{PROG_NAME}: startup error: {exc}", file=sys.stderr)
        return EXIT_STARTUP_ERROR

    watcher = StopWatcher(data, apps, group if len(apps) > 1 else apps[0])
    watcher.start()
    try:
        return _monitor(args, data, runs, apps, group)
    finally:
        watcher.close()


def _monitor(args: argparse.Namespace, data: DataFolder, runs: list[RunSpec], apps: list[MonitorApp],
             group: MonitorGroup) -> int:
    """Present the started runs until they end; the exit code."""
    if args.saved:
        print(f"Saved run {args.saved}: {len(runs)} run{'s' if len(runs) != 1 else ''} from saved/{args.saved}.run")
    for port, names in _sharing(runs).items():
        print(f"Port {port} is shared by {', '.join(names)}: SIRR selects the protocol of each datagram")
    for app in apps:
        print(format_config_summary(app.config, app.unmatched_port))
        for recovered in app.writer.recovered_sessions:
            print(f"Repaired a session that had not been shut down properly: {recovered}")
        print(f"Session: {app.writer.session_directory}")
    print("Listening. Press Ctrl+C to stop.", flush=True)
    if len(apps) == 1:
        presenter: Presenter | GroupPresenter = create_presenter(runs[0], apps[0], data)
        drained = apps[0].run_until_stopped(presenter)  # type: ignore[arg-type]
    else:
        presenter = create_group_presenter(group, data)
        drained = group.run_until_stopped(presenter)  # type: ignore[arg-type]
    if not drained:
        print(
            f"{PROG_NAME}: shutdown timed out before queued datagrams were decoded",
            file=sys.stderr,
        )
        for app in apps:
            _print_session(app.writer.session_directory)
        return EXIT_SHUTDOWN_INCOMPLETE
    print("Stopped.")
    _report_sessions(data, apps, ask=isinstance(presenter, TerminalMonitor) and presenter.quit_by_key
                     and sys.stdin.isatty())
    return EXIT_OK


class StopWatcher:
    """The running files of a process and its stop requests (D-22).

    Writes one running file per run (not for a port's unmatched session), reads
    ``sirr stop``'s requests every ``POLL_SECONDS`` on a thread of its own, and
    ends the runs of a requested port as Ctrl+C would: the port's monitors stop
    (sessions kept, files closed) and their running files go. When no run is
    left, the process ends. ``close`` removes every file at the end, however the
    process ends.

    It also takes the session requests of ``sirr session save`` and
    ``sirr session reset`` (``check_sessions``): the sessions of the port end at the
    same moment and the next ones start, as the terminal's ``s`` and ``r`` do; reset
    moves the ended sessions into the data folder's trash (D-39). Reception goes on
    meanwhile: the switch passes the queues (``MonitorApp.switch_session``).
    """

    POLL_SECONDS = 0.25

    def __init__(self, data: DataFolder, apps: Sequence[MonitorApp], owner: MonitorApp | MonitorGroup) -> None:
        from sirr.run.running import register

        self._data = data
        self._apps = list(apps)
        self._owner = owner
        # Protocol runs and bare ports have a running file; a port's unmatched companion has none.
        self._names = [app.config.name for app in apps if app.config.protocol is not None or app.config.bare]
        self._closed = threading.Event()
        self._thread = threading.Thread(target=self._run, name="stop-watcher", daemon=True)
        for app in apps:
            if app.config.protocol is not None or app.config.bare:
                register(data, app.config)

    def start(self) -> None:
        self._thread.start()

    def close(self) -> None:
        from sirr.run.running import unregister

        self._closed.set()
        if self._thread.is_alive():
            self._thread.join(self.POLL_SECONDS * 4)
        for name in self._names:
            unregister(self._data, name)

    def check(self) -> list[int]:
        """Act on the stop requests present now; the ports ended."""
        from sirr.run.running import stop_requested

        ports = sorted({app.config.port for app in self._apps
                        if (app.config.protocol is not None or app.config.bare) and not app.stopped
                        and stop_requested(self._data, app.config.name)})
        for port in ports:
            self.stop_port(port)
        return ports

    def stop_port(self, port: int) -> None:
        """End the runs of ``port`` (its unmatched session too) as Ctrl+C would."""
        from sirr.run.running import unregister

        for app in self._apps:
            if app.config.port == port and not app.stopped:
                app.stop()
                if app.config.protocol is not None or app.config.bare:
                    unregister(self._data, app.config.name)
        if all(app.stopped for app in self._apps):
            self._owner.request_stop()  # the process ends with its last run

    def check_sessions(self) -> list[dict[str, Any]]:
        """Act on the session requests present now, each once, oldest first; the answers
        written."""
        from sirr.run.running import SESSION_ACTIONS, answer_session, session_requests, take_request

        answers = []
        for name, request_id, action, path in session_requests(self._data, self._names):
            if not take_request(path):
                continue  # withdrawn by the command that waited too long
            port = next(app.config.port for app in self._apps if app.config.name == name)
            if action not in SESSION_ACTIONS:
                answer: dict[str, Any] = {"error": f"a session request is save or reset, not {action!r}"}
            else:
                try:
                    answer = self.switch_port(port, reset=action == "reset")
                except Exception as exc:  # noqa: BLE001 - the command must get an answer; the run goes on
                    answer = {"error": f"udp/{port}: the sessions could not be switched: {exc}"}
            answer.update(id=request_id, action=action, port=port)
            answer_session(self._data, name, request_id, answer)
            answers.append(answer)
        return answers

    def switch_port(self, port: int, reset: bool) -> dict[str, Any]:
        """End the sessions of ``port`` (its protocols and its unmatched session) at the same
        moment and start the next ones; with ``reset`` the ended sessions go to the trash.
        The answer: for each run, the ended session, its messages, the next session, and
        where it went or why it stays."""
        apps = [app for app in self._apps if app.config.port == port and not app.stopped]
        if not apps:
            return {"error": f"nothing listens on port {port} in this process (it stopped)"}
        ended = MonitorGroup(apps).switch_sessions() if len(apps) > 1 else [apps[0].switch_session()]
        runs = []
        for app, session in zip(apps, ended, strict=True):
            after = app.writer.session_directory
            row: dict[str, Any] = {"run": app.config.name, "ended": _session_name(session), "messages": 0,
                                   "removed": False, "trash": None, "problem": None,
                                   "next": _session_name(after) if session is not None else None}
            if session is None:
                row["problem"] = "the session could not be switched; it goes on"
            elif not session.exists():
                row["removed"] = True  # nothing in it: the switch removed it
            else:
                row["messages"] = _summary(session)[0]
                if reset:
                    try:
                        row["trash"] = str(trash_session(self._data, session))
                    except (LibraryError, OSError) as exc:
                        row["problem"] = f"{row['ended']} not moved to the trash: {exc}"
            runs.append(row)
        return {"runs": runs, "ok": not any(row["problem"] for row in runs)}

    def _run(self) -> None:
        while not self._closed.wait(self.POLL_SECONDS):
            try:
                self.check_sessions()  # first: a request made before a stop is answered
                self.check()
            except OSError:
                continue  # the data folder is unreachable for a moment: try again at the next tick


def _session_name(session: Path | None) -> str | None:
    """``meter@5005/20261129-101500``: a session as the listings and the API name it."""
    return f"{session.parent.name}/{session.name}" if session is not None else None


def _saved_list(data: DataFolder) -> str:
    """The saved runs, for ``sirr run`` given without anything; empty when there are none."""
    from sirr.run.saved import list_saved

    names = [name for name, kind, _ in list_saved(data) if kind == "run"]
    if not names:
        return ""
    return "Saved runs: " + ", ".join(names) + f" ({PROG_NAME} run --saved NAME)\n"


def _without_port(data: DataFolder, protocols: list[str]) -> str:
    """What ``sirr run P`` without ``--port`` prints: the command, the ports P was recorded
    on, and the saved runs that use P (D-20, rule 3)."""
    from sirr.run.saved import runs_using

    names = " ".join(protocols)
    lines = [f"{PROG_NAME} run {names} needs a port: {PROG_NAME} run {names} --port PORT"]
    for protocol in protocols:
        ports = data.recorded_ports(protocol)
        if ports:
            lines.append(f"{protocol} was recorded on port {', '.join(map(str, ports))}: "
                         f"{PROG_NAME} run {names} --port {ports[-1]}")
        else:
            lines.append(f"{protocol} has no recordings yet")
        for saved, number, words in runs_using(data, protocol):
            lines.append(f"saved run {saved}, line {number} ({PROG_NAME} run {' '.join(words)}): "
                         f"{PROG_NAME} run --saved {saved}")
    return "\n".join(lines)


def _conflict(runs: Sequence[RunSpec]) -> str | None:
    """Why the runs cannot run together: one port on two addresses.

    Protocols on the same port and address share it (docs/DECISIONS.md, D-06).
    """
    seen: dict[str, RunSpec] = {}
    for run in runs:
        for other in seen.values():
            if run.port == other.port and run.bind_ip != other.bind_ip:
                return (f"{other.protocol} and {run.protocol} use port {run.port} on different "
                        f"addresses ({other.bind_ip}, {run.bind_ip}): to share the port "
                        "they must listen on the same address (bind_ip in settings.ini or "
                        f"protocols/{run.protocol}/{run.protocol}.ini)")
        seen[run.name] = run
    return None


def _sharing(runs: Sequence[RunSpec]) -> dict[int, list[str]]:
    """The shared ports and the names of their protocols."""
    ports: dict[int, list[str]] = {}
    for run in runs:
        ports.setdefault(run.port, []).append(run.protocol or run.name)
    return {port: names for port, names in ports.items() if len(names) > 1}


def _report_sessions(data: DataFolder, apps: Sequence[MonitorApp], ask: bool) -> None:
    """Say where the sessions are; after q, ask whether to keep them (no: to the data
    folder's trash, D-39)."""
    kept = []
    for app in apps:
        session = app.writer.session_directory
        if app.writer.session_removed or session is None:
            print(f"{app.config.name}: the session had no messages; it was removed.")
        else:
            kept.append((app.config.name, session))
    if not kept:
        return
    if ask and not _keep(kept):
        for name, session in kept:
            try:
                target = trash_session(data, session)
            except (LibraryError, OSError) as exc:
                print(f"{name}: not moved to the trash: {exc}", file=sys.stderr)
                _print_session(session)
                continue
            print(f"{name}: moved to the trash, {target} (removed first when the disk limit is "
                  f"reached; to keep it, move the folder {session.name} in it back into {session.parent})")
        return
    for _, session in kept:
        _print_session(session)


def _keep(sessions: Sequence[tuple[str, Path]]) -> bool:
    """Ask whether to keep the sessions; anything but n keeps them."""
    summaries = [_summary(session) for _, session in sessions]
    if len(sessions) == 1:
        messages, duration = summaries[0]
        question = f"Keep this session ({_messages(messages)}, {duration})? n moves it to the trash [Y/n] "
    else:
        parts = ", ".join(f"{name}: {_messages(messages)}"
                          for (name, _), (messages, _) in zip(sessions, summaries, strict=True))
        question = (f"Keep these {len(sessions)} sessions ({parts}; {summaries[0][1]})? "
                    "n moves them to the trash [Y/n] ")
    try:
        answer = input(question).strip().lower()
    except (EOFError, KeyboardInterrupt):
        print()
        return True
    return answer not in ("n", "no")


def _messages(count: int) -> str:
    return f"{count} message{'' if count == 1 else 's'}"


def _summary(session: Path) -> tuple[int, str]:
    """The number of messages recorded in a session and how long it ran."""
    try:
        info = json.loads((session / SESSION_FILE).read_text(encoding="utf-8"))
        messages = int(info.get("counters", {}).get("recorded", 0))
        start, end = datetime.fromisoformat(info["start"]), datetime.fromisoformat(info["end"])
        seconds = max(0, int((end - start).total_seconds()))
    except (OSError, ValueError, KeyError, TypeError):
        return 0, "?"
    if seconds < 60:
        return messages, f"{seconds} s"
    if seconds < 3600:
        return messages, f"{seconds // 60} min"
    return messages, f"{seconds // 3600} h {seconds % 3600 // 60} min"
