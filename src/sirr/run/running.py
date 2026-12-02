"""The running runs of this computer (docs/DECISIONS.md, D-22).

Each ``sirr run`` process writes one small JSON file per run (a protocol on a
port) in ``<data folder>/.running/``, ``<protocol>@<port>.json``, and removes
it when the run ends, however it ends. ``sirr status`` lists them and removes
the files of processes that do not exist any more. ``sirr stop`` writes a stop
request next to a file (``<protocol>@<port>.stop``); the process reads it at
its tick and ends that run as Ctrl+C would. Files, not signals: the same on
Windows, macOS and Linux.

D-41 point 4: ``sirr session save`` and ``sirr session reset`` work the
same way. A session request is a file ``<run>.<id>.session`` next to a running file of
the port; the process takes it at its tick (it removes the file, so it acts once), ends
the sessions of the port as the terminal's ``s`` or ``r`` would, and writes its answer
to ``<run>.<id>.answer``, which the command waits for.
"""

from __future__ import annotations

import json
import math
import os
import sys
import time
import uuid
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from sirr import winfiles
from sirr.protocols.library import DataFolder
from sirr.run.runspec import RunSpec, split_run_name

RUNNING_DIRECTORY = ".running"
STOP_SUFFIX = ".stop"
SESSION_REQUEST_SUFFIX = ".session"
SESSION_ANSWER_SUFFIX = ".answer"
SESSION_ACTIONS = ("save", "reset")
# How long a command waits for the answer of a session request. A switch takes well under
# a second; the presentation's own limit for a switch is SWITCH_TIMEOUT_SECONDS (10 s).
SESSION_WAIT_SECONDS = 12.0


@dataclass(frozen=True, slots=True)
class RunningRun:
    """What a running file says."""

    name: str  # meter@5005, or port-5005-unmatched for a port without a protocol (D-23)
    pid: int
    protocol: str | None  # None: a port without a protocol
    port: int
    rules_file: str | None
    saved: dict[str, Any] | None  # {"file": "lab.run", "line": 1}, or None for an ad hoc run
    start: str  # ISO 8601, UTC
    command: str
    # The run's NO DATA timeout in seconds (no_data_timeout_seconds), so that a
    # live view says NO DATA as the terminal does; None in the files of 0.25 and before.
    no_data_timeout: float | None = None
    # The pid of the process that started this one, so that a process that spawned
    # ``python -m sirr run`` knows its run when the pid it got is not the run's: on Windows a
    # virtual environment's python.exe is a launcher that starts the interpreter as its
    # child. None in the files of 1.0.4 and before, and when the pid was given.
    parent: int | None = None

    @property
    def origin(self) -> str:
        return f"{self.saved['file']} line {self.saved['line']}" if self.saved else "ad hoc"

    @property
    def started(self) -> datetime:
        return datetime.fromisoformat(self.start)


_OPTIONAL = frozenset({"no_data_timeout", "parent"})


def running_folder(data: DataFolder) -> Path:
    return data.root / RUNNING_DIRECTORY


def running_path(data: DataFolder, name: str) -> Path:
    return running_folder(data) / f"{name}.json"


def stop_path(data: DataFolder, name: str) -> Path:
    return running_folder(data) / f"{name}{STOP_SUFFIX}"


def register(data: DataFolder, run: RunSpec, pid: int | None = None,
             now: datetime | None = None) -> Path:
    """Write the running file of ``run`` (a stale stop request of the same name goes)."""
    if run.protocol is None and not run.bare:
        raise ValueError("the unmatched session of a port has no running file of its own")
    folder = running_folder(data)
    folder.mkdir(parents=True, exist_ok=True)
    winfiles.remove(stop_path(data, run.name), missing_ok=True)
    _remove_session_files(data, run.name)  # a request to a process that ended is not this one's
    record = RunningRun(
        run.name, pid if pid is not None else os.getpid(), run.protocol, run.port,
        run.rules_file.name if run.rules_file is not None else None,
        {"file": run.saved[0], "line": run.saved[1]} if run.saved else None,
        (now or datetime.now(timezone.utc)).isoformat(timespec="seconds"), run.command,
        run.settings.no_data_timeout_seconds if math.isfinite(run.settings.no_data_timeout_seconds) else None,
        os.getppid() if pid is None else None)
    path = running_path(data, run.name)
    # Atomically: ``sirr status`` and the report server (every second) never read half of it.
    _write_atomically(path, asdict(record))
    return path


def unregister(data: DataFolder, name: str) -> None:
    """Remove the running file of ``name`` (its stop request and session requests too). On
    Windows a reader (the report server, every second) may hold a file open for a moment: the
    removal is tried again, and one that is still refused is left (the process of the file
    ends or has ended, so the next ``prune`` removes it)."""
    try:
        winfiles.remove(running_path(data, name), missing_ok=True)
        winfiles.remove(stop_path(data, name), missing_ok=True)
        _remove_session_files(data, name, answers=False)  # an answer stays for the command that waits
    except PermissionError:
        if not winfiles.WINDOWS:
            raise


def read_running(data: DataFolder) -> list[RunningRun]:
    """Every running file that can be read, by name; files that cannot are left alone."""
    folder = running_folder(data)
    if not folder.is_dir():
        return []
    found = []
    for path in sorted(folder.glob("*.json")):
        try:
            record = json.loads(winfiles.read_text(path))  # Windows: replaced at this moment
            # A key with a default may be missing (a file of an older version).
            found.append(RunningRun(**{key: record[key] for key in RunningRun.__dataclass_fields__
                                       if key in record or key not in _OPTIONAL}))
        except (OSError, ValueError, KeyError, TypeError):
            continue
    return found


def process_alive(pid: int) -> bool:
    """Whether a process with ``pid`` exists (not whether it is a sirr)."""
    if pid <= 0:
        return False
    if sys.platform == "win32":
        return _windows_process_alive(pid)
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True  # it exists, it is someone else's
    return True


def _windows_process_alive(pid: int) -> bool:
    import ctypes

    process_query_limited_information = 0x1000
    still_active = 259
    kernel32 = ctypes.windll.kernel32  # type: ignore[attr-defined]
    handle = kernel32.OpenProcess(process_query_limited_information, False, pid)
    if not handle:
        return False
    try:
        code = ctypes.c_ulong()
        if not kernel32.GetExitCodeProcess(handle, ctypes.byref(code)):
            return False
        return code.value == still_active
    finally:
        kernel32.CloseHandle(handle)


def prune(data: DataFolder) -> tuple[list[RunningRun], list[RunningRun]]:
    """The running files of live processes, and those of dead ones (removed here)."""
    alive, dead = [], []
    for run in read_running(data):
        if process_alive(run.pid):
            alive.append(run)
        else:
            dead.append(run)
            unregister(data, run.name)
    return alive, dead


def matching(runs: list[RunningRun], port: int | None = None, saved: str | None = None,
             everything: bool = False, owners: dict[str, tuple[dict[str, Any], str]] | None = None) -> list[RunningRun]:
    """The runs a ``sirr stop`` names: one port, the runs of a saved file, or all.
    ``owners`` (``saved_owners``): the saved run each run belongs to; without it, the saved
    run each was started from."""
    if everything:
        return list(runs)
    if port is not None:
        return [run for run in runs if run.port == port]
    if saved is not None:
        found = []
        for run in runs:
            owner = owners.get(run.name) if owners is not None else (run.saved, STARTED) if run.saved else None
            if owner is not None and owner[0].get("file") in (saved, f"{saved}.run"):
                found.append(run)
        return found
    return []


# The saved run a running run belongs to ----------------------------------------------------

STARTED = "started"  # started from the saved run (sirr run --saved NAME)
MATCHED = "matched"  # started without one; a line of the saved run starts exactly this run


def line_run(words: list[str]) -> tuple[frozenset[str], tuple[int, ...]] | None:
    """The protocols and ports of a saved run line (``meter status --port 5005,5006``); None
    for a line that names no port. The words are read as the Monitor tree of the VS Code
    extension reads them (``parseRunArgs``): words before options are protocols, an
    option takes the next word as its value (or ``--option=value``)."""
    protocols: list[str] = []
    ports: list[int] = []
    i = 0
    while i < len(words):
        word = words[i]
        if word.startswith("--"):
            name, equals, value = word.partition("=")
            if not equals:
                i += 1
                value = words[i] if i < len(words) else ""
            if name == "--port":
                try:
                    ports = [int(part) for part in value.split(",") if part.strip()]
                except ValueError:
                    return None
        else:
            protocols.append(word)
        i += 1
    return (frozenset(protocols), tuple(ports)) if ports else None


def saved_run_lines(data: DataFolder) -> list[tuple[str, int, frozenset[str], tuple[int, ...]]]:
    """(saved run, line number, protocols, ports) of every line of every saved run, by name
    and line; a file or line that cannot be read is left out."""
    from sirr.run.saved import SavedError, list_saved, read_lines

    found = []
    for name, kind, _ in list_saved(data):
        if kind != "run":
            continue
        try:
            lines = read_lines(data, name, kind)
        except (SavedError, OSError):
            continue
        for number, words in lines:
            parsed = line_run(words)
            if parsed is not None:
                found.append((name, number, *parsed))
    return found


def saved_owners(data: DataFolder, runs: list[RunningRun]) -> dict[str, tuple[dict[str, Any], str]]:
    """The saved run each running run belongs to, by run name: ({"file": "lab.run", "line":
    N}, how). A run belongs to the saved run it was started from (``STARTED``), or, when it was
    started without one, to the first saved line (by saved run name, then line) that starts
    exactly this run (``MATCHED``): a line that names its port and the same protocols as the
    runs that listen on that port (one process, one command: a shared port is one run; a port
    without a protocol is a line without one). Runs of no saved run are not in the answer.
    ``sirr status``, ``sirr stop --saved``, ``/api/running`` and ``/api/stop`` all use it."""
    owners: dict[str, tuple[dict[str, Any], str]] = {}
    loose: dict[int, list[RunningRun]] = {}
    for run in runs:
        if run.saved:
            owners[run.name] = (dict(run.saved), STARTED)
        else:
            loose.setdefault(run.port, []).append(run)
    if not loose:
        return owners
    lines = saved_run_lines(data)
    for port, here in loose.items():
        protocols = frozenset(run.protocol for run in here if run.protocol)
        for name, number, line_protocols, ports in lines:
            if port in ports and line_protocols == protocols:
                for run in here:
                    owners[run.name] = ({"file": f"{name}.run", "line": number}, MATCHED)
                break
    return owners


def origin_text(run: RunningRun, owners: dict[str, tuple[dict[str, Any], str]]) -> str:
    """Where a run comes from, for ``sirr status`` and ``sirr stop``: ``lab.run line 1``,
    ``lab.run line 1 (matched)`` for a run that a saved line starts but was started without
    it, or ``ad hoc``."""
    owner = owners.get(run.name)
    if owner is None:
        return "ad hoc"
    saved, how = owner
    return f"{saved['file']} line {saved['line']}" + (" (matched)" if how == MATCHED else "")


def request_stop(data: DataFolder, name: str) -> Path:
    """Ask the process of run ``name`` to end it, as Ctrl+C would."""
    path = stop_path(data, name)
    path.write_text(datetime.now(timezone.utc).isoformat(timespec="seconds"), encoding="utf-8")
    return path


def stop_requested(data: DataFolder, name: str) -> bool:
    return stop_path(data, name).exists()


def wait_until_gone(data: DataFolder, names: list[str], timeout: float,
                    clock: Any = time.monotonic, sleep: Any = time.sleep) -> list[str]:
    """Wait until the running files of ``names`` are gone; returns the names still there."""
    deadline = clock() + timeout
    while True:
        left = [name for name in names if running_path(data, name).exists()]
        if not left or clock() >= deadline:
            return left
        sleep(0.1)


def port_of(name: str) -> int | None:
    split = split_run_name(name)
    return split[1] if split else None


# Session requests -------------------------------------------------------------


class SessionRequestError(Exception):
    """A session request that could not be made or was not answered; the message says why."""


def _session_file(data: DataFolder, name: str, request_id: str, suffix: str) -> Path:
    return running_folder(data) / f"{name}.{request_id}{suffix}"


def _write_atomically(path: Path, record: dict[str, Any]) -> None:
    """Write ``record`` as JSON so that a reader never sees half of it (Windows too)."""
    winfiles.write_atomically(path, json.dumps(record, indent=1), path.with_name(path.name + ".tmp"))


def _remove_session_files(data: DataFolder, name: str, answers: bool = True) -> None:
    folder = running_folder(data)
    try:
        entries = os.listdir(folder)
    except OSError:
        return
    suffixes = (SESSION_REQUEST_SUFFIX, SESSION_ANSWER_SUFFIX) if answers else (SESSION_REQUEST_SUFFIX,)
    for entry in entries:
        if entry.startswith(f"{name}.") and entry.endswith(suffixes) and entry.count(".") >= 2:
            winfiles.remove(folder / entry, missing_ok=True)


def request_session(data: DataFolder, name: str, action: str) -> str:
    """Ask the process of run ``name`` to save or reset the sessions of its port; the id of
    the request, whose answer ``wait_for_answer`` waits for."""
    if action not in SESSION_ACTIONS:
        raise ValueError(f"a session request is save or reset, not {action!r}")
    running_folder(data).mkdir(parents=True, exist_ok=True)
    request_id = uuid.uuid4().hex[:12]
    _write_atomically(_session_file(data, name, request_id, SESSION_REQUEST_SUFFIX),
                      {"id": request_id, "action": action,
                       "time": datetime.now(timezone.utc).isoformat(timespec="seconds")})
    return request_id


def session_requests(data: DataFolder, names: list[str]) -> list[tuple[str, str, str, Path]]:
    """The session requests to the runs ``names`` present now, oldest first: (run, id,
    action, file). A file that cannot be read is left alone (it may be written now)."""
    folder = running_folder(data)
    try:
        entries = os.listdir(folder)
    except OSError:
        return []
    wanted = set(names)
    found = []
    for entry in entries:
        if not entry.endswith(SESSION_REQUEST_SUFFIX):
            continue
        name, _, request_id = entry[: -len(SESSION_REQUEST_SUFFIX)].rpartition(".")
        if name not in wanted or not request_id:
            continue
        path = folder / entry
        try:
            record = json.loads(path.read_text(encoding="utf-8"))
            found.append((path.stat().st_mtime, name, request_id, str(record.get("action", "")), path))
        except (OSError, ValueError, AttributeError):
            continue
    found.sort(key=lambda item: item[0])
    return [(name, request_id, action, path) for _, name, request_id, action, path in found]


def take_request(path: Path) -> bool:
    """Take a request so that it is acted on once: False when it is gone (withdrawn)."""
    try:
        winfiles.remove(path)  # Windows: the other side may be reading it at this moment
    except FileNotFoundError:
        return False
    return True


def answer_session(data: DataFolder, name: str, request_id: str, answer: dict[str, Any]) -> None:
    _write_atomically(_session_file(data, name, request_id, SESSION_ANSWER_SUFFIX), answer)


def wait_for_answer(data: DataFolder, name: str, request_id: str, pid: int, timeout: float,
                    clock: Any = time.monotonic, sleep: Any = time.sleep) -> dict[str, Any]:
    """The answer of a session request (its file is removed). Raises ``SessionRequestError``
    when the process ends first or does not answer in ``timeout`` seconds; a request it has
    not taken yet is withdrawn then, so that it never acts later."""
    answer_file = _session_file(data, name, request_id, SESSION_ANSWER_SUFFIX)
    request_file = _session_file(data, name, request_id, SESSION_REQUEST_SUFFIX)
    deadline = clock() + timeout
    while True:
        try:
            answer = json.loads(answer_file.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            answer = None  # not there yet, or replaced at this moment: the next look reads it
        if isinstance(answer, dict):
            winfiles.remove(answer_file, missing_ok=True)
            return answer
        if not process_alive(pid):
            winfiles.remove(request_file, missing_ok=True)
            raise SessionRequestError(f"the process of {name} (process {pid}) ended before it answered")
        if clock() >= deadline:
            if take_request(request_file):
                raise SessionRequestError(f"{name} (process {pid}) did not take the request within "
                                          f"{timeout:g} s; nothing was changed")
            raise SessionRequestError(f"{name} (process {pid}) took the request but did not answer within "
                                      f"{timeout:g} s; sirr status and the recordings show what happened")
        sleep(0.05)


def ask_session(data: DataFolder, port: int, action: str,
                timeout: float | None = None) -> dict[str, Any]:
    """``sirr session save|reset --port N`` and ``/api/session-save|reset``: ask the process
    that listens on ``port`` and wait for its answer. Raises ``SessionRequestError`` when
    nothing listens there or no answer comes."""
    chosen = runs_on_port(data, port)
    if not chosen:
        alive, _ = prune(data)
        others = ", ".join(str(p) for p in sorted({run.port for run in alive})) or "none"
        raise SessionRequestError(f"nothing listens on port {port} (ports that do: {others}); "
                                  f"no session to {action}")
    run = chosen[0]  # every run of a port is in one process: one request ends all its sessions
    request_id = request_session(data, run.name, action)
    answer = wait_for_answer(data, run.name, request_id, run.pid,
                             SESSION_WAIT_SECONDS if timeout is None else timeout)
    if answer.get("error"):
        raise SessionRequestError(str(answer["error"]))
    return answer


def runs_on_port(data: DataFolder, port: int) -> list[RunningRun]:
    """The live runs of ``port``, by name."""
    alive, _ = prune(data)
    return sorted(matching(alive, port=port), key=lambda run: run.name)


def session_answer_lines(answer: dict[str, Any]) -> list[str]:
    """What ``sirr session save|reset`` prints for an answer: one line for each session of
    the port that ended, with the next one."""
    reset = answer.get("action") == "reset"
    lines = []
    for run in answer.get("runs", []):
        name, ended, after = run.get("run"), run.get("ended"), run.get("next")
        then = f"; the next session: {after}" if after else ""
        if run.get("problem"):
            lines.append(f"{name}: {run['problem']}{then}")
        elif run.get("removed"):
            lines.append(f"{name}: the session had no messages; it was removed{then}")
        elif reset:
            lines.append(f"Discarded {ended} ({_messages(run.get('messages'))}): moved to the trash, "
                         f"{run.get('trash')} (removed first when the disk limit is reached){then}")
        else:
            lines.append(f"New session: {ended} kept ({_messages(run.get('messages'))}){then}")
    return lines


def _messages(count: Any) -> str:
    number = count if isinstance(count, int) else 0
    return f"{number:,} message{'' if number == 1 else 's'}"
