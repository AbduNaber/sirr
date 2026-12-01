"""``sirr status`` and ``sirr stop``: the running runs of this computer (D-22)."""

from __future__ import annotations

import argparse
import json
import sys
from collections.abc import Sequence
from datetime import datetime, timezone
from typing import TYPE_CHECKING, Any

from sirr.cli.common import EXIT_CONFIG_ERROR, EXIT_OK, PROG_NAME, data_folder

if TYPE_CHECKING:
    from sirr.protocols.library import DataFolder
    from sirr.run.running import RunningRun

STOP_WAIT_SECONDS = 5.0


def status_main(argv: Sequence[str]) -> int:
    """``sirr status``: the runs that listen now, from the running files; dead ones are removed."""
    from sirr.run.running import origin_text, prune, saved_owners

    parser = argparse.ArgumentParser(
        prog=f"{PROG_NAME} status",
        description="List what listens now: each run (a protocol on a port) that a sirr run of "
        "this computer started, with its rules file, where it came from (a saved run and its "
        "line, or ad hoc), since when, and its process. The files of processes that do not "
        "exist any more are removed.")
    parser.add_argument("--json", action="store_true",
                        help="print the runs, and the sends and replays that run now, as one JSON object "
                        "(for programs, such as the Windows installer)")
    args = parser.parse_args(argv)
    data = data_folder()
    alive, dead = prune(data)
    for run in dead:
        print(f"Removed the running file of {run.name}: process {run.pid} does not exist any more "
              "(it did not end properly)", file=sys.stderr)
    if args.json:
        print(json.dumps(status_record(data, alive), indent=1))
        return EXIT_OK
    if not alive:
        print(f"Nothing listens now. Start a run: {PROG_NAME} run NAME --port N")
        return EXIT_OK
    now = datetime.now(timezone.utc)
    owners = saved_owners(data, alive)
    rows = [(str(run.port), run.protocol or "-", run.rules_file or "-", origin_text(run, owners), _since(run.started, now),
             str(run.pid)) for run in sorted(alive, key=lambda run: (run.port, run.protocol or ""))]
    heads = ("PORT", "PROTOCOL", "RULES", "ORIGIN", "SINCE", "PID")
    widths = [max(len(head), *(len(row[i]) for row in rows)) + 2 for i, head in enumerate(heads)]
    for row in (heads, *rows):
        print("".join(cell.ljust(width) for cell, width in zip(row, widths, strict=True)).rstrip())
    print(f"\nStop one: {PROG_NAME} stop --port N; all: {PROG_NAME} stop --all")
    return EXIT_OK


def status_record(data: DataFolder, alive: list[RunningRun]) -> dict[str, Any]:
    """``sirr status --json``: the live runs (by port, then protocol) and the sends and replays
    that run now (``sirr.send.progress``), each with its process and when it started; ``since``
    is that time on this computer's clock, ``YYYY-MM-DD HH:MM``."""
    from sirr.run.running import origin_text, saved_owners
    from sirr.send.progress import read_sends

    owners = saved_owners(data, alive)
    runs = [{"name": run.name, "pid": run.pid, "port": run.port, "protocol": run.protocol,
             "rules": run.rules_file, "origin": origin_text(run, owners), "start": run.start,
             "since": _local(run.start)}
            for run in sorted(alive, key=lambda run: (run.port, run.protocol or ""))]
    sends = []
    for state in read_sends(data.root):
        saved = state.get("saved")
        sends.append({"pid": state.get("pid"), "parent": state.get("parent"), "kind": state.get("kind") or "send",
                      "command": state.get("command"), "host": state.get("host"), "port": state.get("port"),
                      "saved": saved.get("name") if isinstance(saved, dict) else None,
                      "session": state.get("session"), "start": state.get("started"),
                      "since": _local(state.get("started"))})
    return {"runs": runs, "sends": sends}


def _local(moment: Any) -> str | None:
    """An ISO 8601 time as this computer's local time, ``YYYY-MM-DD HH:MM``; None if it is none."""
    try:
        return datetime.fromisoformat(str(moment)).astimezone().strftime("%Y-%m-%d %H:%M") if moment else None
    except ValueError:
        return None


def _since(started: datetime, now: datetime) -> str:
    seconds = max(0, int((now - started).total_seconds()))
    if seconds < 60:
        return f"{seconds} s"
    if seconds < 3600:
        return f"{seconds // 60} min"
    if seconds < 86400:
        return f"{seconds // 3600} h {seconds % 3600 // 60} min"
    return f"{seconds // 86400} d {seconds % 86400 // 3600} h"


def stop_main(argv: Sequence[str]) -> int:
    """``sirr stop --port N | --saved NAME | --all``: end runs as Ctrl+C would, from another terminal."""
    from sirr.run.running import matching, origin_text, prune, request_stop, saved_owners, wait_until_gone

    parser = argparse.ArgumentParser(
        prog=f"{PROG_NAME} stop",
        description="End a run that another terminal started, exactly as Ctrl+C in that terminal "
        "would: its session is kept and closed properly. The request is a file the running process "
        "reads within half a second; nothing is sent to the process, so this works the same on "
        "Windows, macOS and Linux. With --port, every run of that port ends (a process with two "
        "ports keeps the other); with --saved, every run of the saved run (started from it, or "
        "started without one by the command a line of it holds); with --all, every run of this computer.")
    which = parser.add_mutually_exclusive_group(required=True)
    which.add_argument("--port", type=int, metavar="N", help="end the runs of this port")
    which.add_argument("--saved", metavar="NAME", help="end the runs of saved/NAME.run (started from it, "
                       "or by the command a line of it holds)")
    which.add_argument("--all", action="store_true", help="end every run")
    parser.add_argument("--no-wait", action="store_true",
                        help="return at once instead of waiting for the runs to end")
    args = parser.parse_args(argv)
    data = data_folder()
    alive, _ = prune(data)
    owners = saved_owners(data, alive)
    chosen = matching(alive, args.port, args.saved, args.all, owners)
    if not chosen:
        if args.all:
            print("Nothing listens now; nothing to stop.")
        elif args.port is not None:
            others = ", ".join(str(port) for port in sorted({run.port for run in alive})) or "none"
            print(f"Nothing listens on port {args.port} (ports that do: {others}); nothing to stop.")
        else:
            print(f"No run of the saved run {args.saved} listens now; nothing to stop.")
        return EXIT_OK
    for run in chosen:
        request_stop(data, run.name)
        print(f"Asked {run.name} (process {run.pid}, {origin_text(run, owners)}) to stop")
    if args.no_wait:
        return EXIT_OK
    left = wait_until_gone(data, [run.name for run in chosen], STOP_WAIT_SECONDS)
    if left:
        print(f"{PROG_NAME}: still stopping after {STOP_WAIT_SECONDS:g} s: {', '.join(left)} "
              f"({PROG_NAME} status shows what is left)", file=sys.stderr)
        return EXIT_CONFIG_ERROR
    print(f"Stopped: {', '.join(run.name for run in chosen)}")
    return EXIT_OK
