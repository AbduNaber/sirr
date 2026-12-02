"""The control API of ``sirr report`` (docs/DECISIONS.md, D-30 rule 1): what every UI needs.

Each action calls the same function as the command of the same name and
answers with the command line it stands for, which the UI shows (D-25 rule
1). A start spawns one ``sirr run`` (or ``sirr send``) process, detached, so
that it outlives the server (D-22: one process per command). The server
serves a data folder's ``recordings/``; the data folder is its parent.
"""

from __future__ import annotations

import itertools
import os
import signal
import subprocess
import sys
import threading
import time
from datetime import datetime
from pathlib import Path
from typing import Any, BinaryIO

from sirr.protocols.library import RULES_SUFFIX, DataFolder
from sirr.run.runspec import RunSpec, command_line

# The longest wait of a start for its runs to listen. The wait ends as soon as they listen or
# the process ends; a first start of large schemas on a shared port checks them before it opens
# the port (D-08), which can take long on Windows (later starts use the kept result).
START_WAIT_SECONDS = 30.0
STOP_WAIT_SECONDS = 5.0


class ControlError(ValueError):
    """A request the control API refuses; the message is what the CLI would print."""


def data_folder_of(root: Path) -> DataFolder:
    """The data folder whose ``recordings/`` the server serves; an error for any other folder."""
    if root.name != "recordings" or not root.parent.is_dir():
        raise ControlError(f"{root} is not the recordings folder of a data folder: no runs can be started here")
    return DataFolder(root.parent)


# Listings ----------------------------------------------------------------------------------


def schema_fields_of(data: DataFolder, protocol: str) -> dict[str, Any]:
    """``/api/schema``: the fields of a protocol's schema for an editor of its rules files
    (hover and completion): each path with its kind, its type and what it
    holds; enums with their values."""
    from sirr.protocols.schema import SchemaError, schema_fields

    if not protocol or "/" in protocol or "\\" in protocol or protocol.startswith("."):
        raise ControlError("schema: give the name of a protocol")
    schema = data.protocol_folder(protocol) / f"{protocol}.ksy"
    if not schema.is_file():
        raise ControlError(f"{protocol} has no schema (.ksy) in the data folder")
    try:
        fields = schema_fields(schema)
    except SchemaError as exc:
        raise ControlError(f"{protocol}: {exc}") from None
    return {"protocol": protocol, "fields": [
        {"path": item.path, "kind": item.kind, "type": item.type_name, "describe": item.describe(),
         "enum": [[name, value] for name, value in item.enum_values], "conditional": item.conditional}
        for item in fields]}


def protocols_status(data: DataFolder) -> list[dict[str, Any]]:
    """Every protocol with its source kind, parser state, rules files and recorded ports."""
    from sirr.protocols.add import list_protocols, remembered_source

    rows = []
    for row in list_protocols(data):
        name = str(row["name"])
        folder = data.protocol_folder(name)
        source = next((folder / f"{name}{suffix}" for suffix in (".hexpat", ".ksy")
                       if (folder / f"{name}{suffix}").is_file()), None)
        report = next((path for path in (folder / f"{name}.report.md", folder / "draft" / f"{name}.report.md")
                       if path.is_file()), None)
        # Paths are for a UI on this computer (an editor opening the files; D-30): only here.
        rows.append({"name": name, "source": row["source"], "parser": row["parser"], "rules": row["rules"],
                     "ports": row["ports"], "folder": str(folder),
                     "source_file": str(source) if source else None, "report": str(report) if report else None,
                     # D-36: the file it was last built from (Build protocol finds it by this path)
                     "built_from": str(remembered_source(data, name) or "") or None,
                     "rules_files": [{"name": path.name[:-len(RULES_SUFFIX)], "path": str(path)}
                                     for path in data.rules_files(name)]})
    return rows


def saved_status(data: DataFolder) -> list[dict[str, Any]]:
    """Every saved file with its kind and lines, each line also as the full command."""
    from sirr.run.saved import SavedError, list_saved, read_lines

    files = []
    for name, kind, _ in list_saved(data):
        try:
            lines = [{"line": number, "args": words, "command": command_line([kind, *words])}
                     for number, words in read_lines(data, name, kind)]
            problem = None
        except SavedError as exc:
            lines, problem = [], str(exc)
        files.append({"name": name, "kind": kind, "lines": lines, "problem": problem})
    return files


# Starting and stopping runs -----------------------------------------------------------------


def _text(value: Any, what: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ControlError(f"{what} must be a name")
    return value.strip()


def run_arguments(body: dict[str, Any]) -> list[str]:
    """The arguments of ``sirr run`` a start request stands for."""
    if body.get("saved"):
        return ["--saved", _text(body["saved"], "saved")]
    protocols = body.get("protocols") or ([body["protocol"]] if body.get("protocol") else [])
    if not isinstance(protocols, list) or not all(isinstance(p, str) for p in protocols):
        raise ControlError("protocols must be a list of names")
    ports = body.get("ports") or ([body["port"]] if body.get("port") is not None else [])
    if not isinstance(ports, list) or not ports:
        raise ControlError("a port is needed: sirr run NAME --port N")
    words = [*protocols, "--port", ",".join(str(port) for port in ports)]
    if body.get("rules"):
        words += ["--rules", _text(body["rules"], "rules")]
    if body.get("save"):
        words += ["--save", _text(body["save"], "save")]
    return words


def check_run(data: DataFolder, words: list[str]) -> list[RunSpec]:
    """The runs the arguments describe, checked exactly as ``sirr run`` checks them."""
    from sirr.cli.run import parse_run_line
    from sirr.run.saved import SavedError, read_lines

    try:
        if words[:1] == ["--saved"]:
            runs = []
            for number, line in read_lines(data, words[1], "run"):
                try:
                    runs += parse_run_line(data, line, (f"{words[1]}.run", number))
                except ValueError as exc:
                    raise ControlError(f"saved/{words[1]}.run line {number} ({' '.join(line)}): {exc}") from None
            return runs
        return parse_run_line(data, _without_option(words, "--save"), ("", 0))
    except SavedError as exc:
        raise ControlError(str(exc)) from None
    except ValueError as exc:
        raise ControlError(str(exc)) from None


def _without_option(words: list[str], option: str) -> list[str]:
    from sirr.cli.run import _without_option as without

    return without(words, option)


# Windows: the right to add at the end of a file and no other write right; SYNCHRONIZE for
# ordinary (synchronous) writes. Every share mode: a log is read while it is written.
_FILE_APPEND_DATA = 0x0004
_SYNCHRONIZE = 0x00100000
_SHARE_ALL = 0x0007  # read, write, delete
_OPEN_ALWAYS = 4
_FILE_ATTRIBUTE_NORMAL = 0x80


def open_log(log: Path) -> BinaryIO:
    """``log`` opened to add lines at its end, for this process and every process started
    with it as its output.

    The starts of a run name share its log, and a stopped run writes its last lines after
    its stop has answered, when the next start may have begun. POSIX: the append mode is
    part of the open file, so the started process adds at the end too. Windows: Python's
    append mode moves to the end only for the writes of this process; a started process
    writes at its own place, over the lines added since (the next start's), so the next
    start showed the check line of the earlier one. A handle that may only add at the end
    adds at the end for every process that has it.
    """
    if sys.platform != "win32":
        return log.open("ab")
    import _winapi
    import msvcrt

    handle = _winapi.CreateFile(str(log), _FILE_APPEND_DATA | _SYNCHRONIZE, _SHARE_ALL, 0,
                                _OPEN_ALWAYS, _FILE_ATTRIBUTE_NORMAL, 0)
    try:
        descriptor = msvcrt.open_osfhandle(handle, os.O_APPEND)
    except BaseException:
        _winapi.CloseHandle(handle)
        raise
    return open(descriptor, "ab")


def spawn(data: DataFolder, arguments: list[str], log: Path) -> subprocess.Popen[bytes]:
    """Start ``sirr ARGUMENTS`` as a detached process of this computer (D-22), its output in ``log``."""
    log.parent.mkdir(parents=True, exist_ok=True)
    env = {**os.environ, "SIRR_DATA": str(data.root)}
    command = [sys.executable, "-m", "sirr", *arguments]
    with open_log(log) as output:
        output.write(f"$ {command_line(arguments)}\n".encode())
        output.flush()  # before the lines of the process
        if sys.platform == "win32":
            flags = subprocess.DETACHED_PROCESS | subprocess.CREATE_NEW_PROCESS_GROUP  # type: ignore[attr-defined]
            process = subprocess.Popen(command, stdin=subprocess.DEVNULL, stdout=output, stderr=output,
                                       env=env, creationflags=flags, close_fds=True)
        else:
            process = subprocess.Popen(command, stdin=subprocess.DEVNULL, stdout=output, stderr=output,
                                       env=env, start_new_session=True, close_fds=True)
    # Reap it when it ends, so that no zombie keeps its pid alive for ``sirr status`` or ``send-stop``.
    threading.Thread(target=process.wait, name=f"reap-{process.pid}", daemon=True).start()
    return process


def _log_tail(log: Path, lines: int = 6) -> str:
    try:
        return "\n".join(log.read_text(encoding="utf-8", errors="replace").splitlines()[-lines:])
    except OSError:
        return ""


def _this_start(log: Path) -> list[str]:
    """The lines of the last start in ``log``: after its last ``$ command`` line (the log of a
    run name keeps older starts too)."""
    try:
        lines = log.read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return []
    starts = [i for i, line in enumerate(lines) if line.startswith("$ ")]
    return lines[starts[-1] + 1:] if starts else lines


def _run_problem(log: Path) -> str:
    """Why a spawned ``sirr run`` ended before it listened, from its log: the error lines of this
    start (after the last ``$ command`` line; the log of a run name keeps older starts too),
    without the ``sirr: `` before them, as ``sirr run`` prints them (for example the check
    before start of a shared port, D-08); else the end of this start's output."""
    own = _this_start(log)
    errors = [line[len("sirr: "):] for line in own if line.startswith("sirr: ")]
    return "\n".join(errors) if errors else "\n".join(own[-6:]).strip()


def _check_lines(log: Path) -> list[str]:
    """The lines of this start on the check before start of its ports (for example
    ``Check of udp/9004 (meter, status): 2.41 s``), from its log."""
    return [line for line in _this_start(log) if line.startswith("Check of udp/")]


def _listening(data: DataFolder, names: list[str]) -> str | None:
    """Why a start is refused: one of the runs listens already (a live running file)."""
    from sirr.run.running import prune

    alive, _ = prune(data)
    for run in alive:
        if run.name in names:
            return f"udp/{run.port} listens already ({run.name}, process {run.pid}): stop it first"
    return None


def _run_of(data: DataFolder, name: str, spawned: int) -> int | None:
    """The pid of the run ``name`` when the process ``spawned`` started it: the running file's
    process is ``spawned``, or (a Windows virtual environment's python.exe is a launcher that
    starts the interpreter as its child) its parent is."""
    from sirr.run.running import read_running

    run = next((run for run in read_running(data) if run.name == name), None)
    return run.pid if run is not None and spawned in (run.pid, run.parent) else None


def start_run(data: DataFolder, body: dict[str, Any]) -> dict[str, Any]:
    """``/api/start``: validate as ``sirr run`` would, spawn it, wait for its running files
    (at most ``START_WAIT_SECONDS``; the wait ends when they are there or the process ends).
    ``lines``: the time of the check before start of each shared port, when there is one.

    A run that listens already is refused before anything is spawned, and only
    running files written by the spawned process count: a stale or foreign file
    never makes a start look successful.
    """
    words = run_arguments(body)
    runs = check_run(data, words)
    names = [run.name for run in runs]
    busy = _listening(data, names)
    if busy:
        raise ControlError(busy)
    log = data.root / ".running" / f"{names[0] if len(names) == 1 else words[1] if words[:1] == ['--saved'] else 'run'}.log"
    process = spawn(data, ["run", *words], log)
    deadline = time.monotonic() + START_WAIT_SECONDS
    while time.monotonic() < deadline:
        pids = [_run_of(data, name, process.pid) for name in names]
        if None not in pids:
            # The run's own pid (that of its running files, which other answers name), not a launcher's.
            answer = {"command": command_line(["run", *words]), "runs": names, "pid": pids[0],
                      "log": str(log)}
            checks = _check_lines(log)
            return {**answer, "lines": checks} if checks else answer
        if process.poll() is not None:
            break
        time.sleep(0.05)
    if process.poll() is not None:
        raise ControlError(_run_problem(log) or f"sirr run ended with code {process.returncode} before it listened")
    # Not killed: it may be checking large schemas still, and shows in Monitor once it listens.
    raise ControlError(f"sirr run did not listen within {START_WAIT_SECONDS:g} s; it may still be "
                       f"starting, and shows in Monitor when it listens (see {log})")


def stop_runs(data: DataFolder, body: dict[str, Any]) -> dict[str, Any]:
    """``/api/stop``: the same as ``sirr stop``; the names asked and the ones that ended in time."""
    from sirr.run.running import matching, prune, request_stop, saved_owners, wait_until_gone

    alive, _ = prune(data)
    port = body.get("port")
    saved = body.get("saved")
    everything = bool(body.get("all"))
    if port is None and not saved and not everything:
        raise ControlError("stop needs port, saved or all")
    # A run belongs to a saved run it was started from, or that starts exactly it (saved_owners).
    owners = saved_owners(data, alive) if saved else None
    chosen = matching(alive, int(port) if port is not None else None, saved, everything, owners)
    words = ["--all"] if everything else ["--port", str(port)] if port is not None else ["--saved", str(saved)]
    if not chosen:
        return {"command": command_line(["stop", *words]), "asked": [], "stopped": [], "message": "nothing to stop"}
    for run in chosen:
        request_stop(data, run.name)
    names = [run.name for run in chosen]
    left = wait_until_gone(data, names, STOP_WAIT_SECONDS)
    return {"command": command_line(["stop", *words]), "asked": names,
            "stopped": [name for name in names if name not in left]}


def _port_of_body(body: dict[str, Any], action: str) -> int:
    """The port of a session request: ``port``, or the port of ``run`` (meter@5005,
    port-5005-unmatched) or of a session path of it (meter@5005/20261129-101500)."""
    from sirr.run.running import port_of

    if body.get("port") is not None:
        try:
            return int(body["port"])
        except (TypeError, ValueError):
            raise ControlError("port must be a number") from None
    run = str(body.get("run") or "").split("/")[0]
    port = port_of(run) if run else None
    if port is None:
        raise ControlError(f"session {action} needs port or run: sirr session {action} --port N")
    return port


def session_switch(data: DataFolder, body: dict[str, Any], action: str) -> dict[str, Any]:
    """``/api/session-save`` and ``/api/session-reset``: the same as ``sirr
    session save|reset --port N`` (a reset from the API is asked in the UI first: ``--yes``).
    The answer of the process: for each run of the port, the ended session (``ended``), its
    messages, the next session (``next``) and, after a reset, where it went (``trash``)."""
    from sirr.run.running import SessionRequestError, ask_session, session_answer_lines

    port = _port_of_body(body, action)
    words = ["session", action, "--port", str(port), *(["--yes"] if action == "reset" else [])]
    try:
        answer = ask_session(data, port, action)
    except SessionRequestError as exc:
        raise ControlError(str(exc)) from None
    lines = session_answer_lines(answer)
    return {"command": command_line(words), "port": port, "runs": answer.get("runs", []),
            "ok": bool(answer.get("ok")), "lines": lines, "message": "; ".join(lines)}


def session_save(data: DataFolder, body: dict[str, Any]) -> dict[str, Any]:
    return session_switch(data, body, "save")


def session_reset(data: DataFolder, body: dict[str, Any]) -> dict[str, Any]:
    return session_switch(data, body, "reset")


# Saved runs and sends -----------------------------------------------------------------------


def saved_add(data: DataFolder, body: dict[str, Any]) -> dict[str, Any]:
    from sirr.cli.traffic import check_send_line
    from sirr.run.saved import KINDS, SavedError, add_line, kind_of

    name = _text(body.get("name"), "name")
    words = body.get("args")
    if not isinstance(words, list) or not all(isinstance(word, str) for word in words):
        raise ControlError("args must be a list of words")
    kind = body.get("kind") or kind_of(data, name) or "run"
    if kind not in KINDS:
        raise ControlError(f"kind must be run or send, not {kind!r}")
    try:
        if kind == "run":
            check_run(data, words)
        else:
            check_send_line(data, words)
        number = add_line(data, name, kind, words)
    except (SavedError, ValueError) as exc:
        raise ControlError(str(exc)) from None
    return {"command": command_line(["saved", "add", name, kind, *words]), "name": name, "kind": kind,
            "line": number, "start": command_line([kind, "--saved", name])}


def saved_remove(data: DataFolder, body: dict[str, Any]) -> dict[str, Any]:
    from sirr.run.saved import SavedError, remove

    name = _text(body.get("name"), "name")
    line = body.get("line")
    try:
        message = remove(data, name, int(line) if line is not None else None)
    except (SavedError, ValueError) as exc:
        raise ControlError(str(exc)) from None
    words = ["saved", "remove", name, *([str(line)] if line is not None else [])]
    return {"command": command_line(words), "message": message}


# Sending ------------------------------------------------------------------------------------

_SEND_FLAGS = (("host", "--host"), ("rules", "--rules"), ("rate", "--rate"), ("count", "--count"),
               ("invalid", "--invalid"), ("truncate", "--truncate"), ("seed", "--seed"),
               ("max_count", "--max-count"), ("save", "--save"))


def send_arguments(body: dict[str, Any]) -> list[str]:
    """The arguments of ``sirr send`` a send request stands for."""
    if body.get("saved"):
        return ["--saved", _text(body["saved"], "saved")]
    words = [_text(body.get("protocol"), "protocol")]
    if body.get("port") is None:
        raise ControlError("a port is needed: sirr send NAME --port N")
    words += ["--port", str(body["port"])]
    for key, flag in _SEND_FLAGS:
        if body.get(key) is not None and body.get(key) != "":
            words += [flag, str(body[key])]
    for assignment in body.get("set") or []:
        words += ["--set", str(assignment)]
    if body.get("wild"):
        words.append("--wild")
    if body.get("keep"):
        words.append("--keep")
    return words


def _new_log(folder: Path, stem: str) -> Path:
    """A log file of its own for one send: ``STEM.log``, else ``STEM-2.log``, ... (the
    ▷ of a target starts its lines together, several sends in one second)."""
    folder.mkdir(parents=True, exist_ok=True)
    for number in itertools.count(1):
        log = folder / (f"{stem}.log" if number == 1 else f"{stem}-{number}.log")
        try:
            log.open("xb").close()
        except FileExistsError:
            continue
        return log
    raise AssertionError("unreachable")


def start_send(data: DataFolder, body: dict[str, Any]) -> dict[str, Any]:
    """``/api/send``: validate as ``sirr send`` would and spawn it detached; the command and its pid."""
    from sirr.cli.traffic import check_send_line
    from sirr.run.saved import SavedError, read_lines

    words = send_arguments(body)
    try:
        if words[:1] == ["--saved"]:
            for number, line in read_lines(data, words[1], "send"):
                try:
                    check_send_line(data, line)
                except ValueError as exc:
                    raise ControlError(f"saved/{words[1]}.send line {number} ({' '.join(line)}): {exc}") from None
        else:
            check_send_line(data, _without_option(words, "--save"))
    except SavedError as exc:
        raise ControlError(str(exc)) from None
    except ValueError as exc:
        raise ControlError(str(exc)) from None
    log = _new_log(data.root / ".running", f"send-{datetime.now().strftime('%Y%m%d-%H%M%S')}")
    process = spawn(data, ["send", *words], log)
    time.sleep(0.2)
    if process.poll() is not None and process.returncode != 0:
        raise ControlError(_log_tail(log).replace("$ ", "", 1) or f"sirr send ended with code {process.returncode}")
    answer = {"command": command_line(["send", *words]), "pid": process.pid, "log": str(log)}
    with _SENDS_LOCK:
        _SENDS[process.pid] = (process, answer)
    return answer


def _whole_number(value: Any, what: str) -> int:
    if isinstance(value, bool) or not isinstance(value, (int, str)):
        raise ControlError(f"{what} must be a whole number")
    try:
        return int(value)
    except ValueError:
        raise ControlError(f"{what} must be a whole number") from None


def start_replay(data: DataFolder, body: dict[str, Any]) -> dict[str, Any]:
    """``/api/replay``: ``sirr replay`` of messages ``first`` to ``until`` (from 1,
    both included) of a session, spawned detached like a send; the command and its pid. The
    replay is listed by ``/api/sends`` (``kind: "replay"``, its session, range and target) and
    ``/api/send-stop`` ends it. ``path``: the session as the listings name it
    (``meter@5005/20261124-145800``); ``host`` and ``port``: the options of ``sirr replay``
    (default: 127.0.0.1 and the port the session was recorded on)."""
    from sirr.protocols.library import RECORDING_NAME
    from sirr.recording import SessionReader
    from sirr.report import is_session
    from sirr.run.runspec import split_run_name

    text = _text(body.get("path"), "path")
    parts = text.split("/")
    if len(parts) != 2 or not all(RECORDING_NAME.fullmatch(part) for part in parts):
        raise ControlError(f"not a session of the recordings: {text!r} (RUN/SESSION, meter@5005/20261124-145800)")
    folder = data.recordings / parts[0] / parts[1]
    if not folder.is_dir() or not is_session(folder):
        raise ControlError(f"no session {text} in {data.recordings}")
    first = _whole_number(body.get("first", 1), "first")
    until = _whole_number(body.get("until"), "until") if body.get("until") is not None else None
    count = len(SessionReader(folder))
    if first > count:
        raise ControlError(f"no message in that range: {text} has {count:,} message{'s' if count != 1 else ''}")
    until = count if until is None else until
    if first < 1 or until < first:
        raise ControlError(f"first and until are message numbers from 1, first <= until (not {first} and {until})")
    host = str(body.get("host") or "127.0.0.1")
    recorded_on = split_run_name(parts[0])
    port = _whole_number(body["port"], "port") if body.get("port") is not None else \
        recorded_on[1] if recorded_on is not None else None
    if port is None:
        raise ControlError(f"a port is needed: the run {parts[0]} does not name one")
    if not 1 <= port <= 65535:
        raise ControlError("port must be 1-65535")
    words = [str(folder), "--from", f"#{first}", "--until", f"#{until}"]
    if body.get("host"):
        words += ["--host", host]
    if body.get("port") is not None:
        words += ["--port", str(port)]
    log = _new_log(data.root / ".running", f"replay-{datetime.now().strftime('%Y%m%d-%H%M%S')}")
    process = spawn(data, ["replay", *words], log)
    time.sleep(0.2)
    if process.poll() is not None and process.returncode != 0:
        raise ControlError(_log_tail(log).replace("$ ", "", 1) or f"sirr replay ended with code {process.returncode}")
    answer = {"command": command_line(["replay", *words]), "pid": process.pid, "log": str(log), "kind": "replay",
              "session": text, "first": first, "until": until, "host": host, "port": port}
    with _SENDS_LOCK:
        _SENDS[process.pid] = (process, answer)
    return answer


# The sends this server started and their processes, for ``/api/sends``: the server knows
# their pids and logs at once, before a send writes its status file.
_SENDS: dict[int, tuple[subprocess.Popen[bytes], dict[str, Any]]] = {}
_SENDS_LOCK = threading.Lock()

# What ``/api/sends`` takes from a send's status file (D-40; sirr.send.progress).
SEND_PROGRESS_FIELDS = ("started", "host", "port", "sent", "rate", "count", "left", "last", "ended", "exit",
                        "saved", "kind", "session", "first", "until")


def sends_status(data: DataFolder | None = None) -> list[dict[str, Any]]:
    """``/api/sends``: the sends that run now: those this server spawned (in the order
    started), then, with ``data``, those started elsewhere (a terminal) that have a status
    file in ``.sending/``, oldest first; ``started_here`` says which. Each has what its
    status file says (sent, rate, count, left, last, ...); a send whose file is not
    written yet has the server's fields only. ``kind``: ``send``, or ``replay`` for a ``sirr
    replay`` (``/api/replay``, or a terminal's), which also has its ``session``, ``first`` and
    ``until`` (message numbers from 1)."""
    from sirr.send.progress import read_sends

    with _SENDS_LOCK:
        for pid in [pid for pid, (process, _) in _SENDS.items() if process.poll() is not None]:
            del _SENDS[pid]
        spawned = {pid: {"kind": "send", **answer, "started_here": True} for pid, (_, answer) in _SENDS.items()}
    states = read_sends(data.root) if data is not None else []
    answer = list(spawned.values())
    for state in states:
        # A spawned send is the file's process, or (a Windows venv's python.exe is a launcher
        # that starts the interpreter as its child) the file's parent.
        mine = spawned.get(state["pid"]) or spawned.get(state.get("parent"))  # type: ignore[arg-type]
        fields = {key: state[key] for key in SEND_PROGRESS_FIELDS if key in state}
        if mine is not None:
            mine.update(fields)
        else:
            answer.append({"command": state.get("command"), "pid": state["pid"], "started_here": False,
                           "kind": "send", **fields})
    return answer


def stop_send(body: dict[str, Any]) -> dict[str, Any]:
    """``/api/send-stop``: end a send this computer's user started.

    A send has no session to close, so ending its process is enough: SIGTERM on
    POSIX (its child of this user), ``taskkill /PID`` on Windows. Runs are never
    ended this way; they get a stop request (D-22).
    """
    try:
        pid = int(body.get("pid", ""))
    except (TypeError, ValueError):
        raise ControlError("pid must be a number") from None
    if pid <= 1:
        raise ControlError("not a send of this computer")
    try:
        if sys.platform == "win32":
            subprocess.run(["taskkill", "/PID", str(pid), "/T", "/F"], capture_output=True, check=False)
        else:
            os.kill(pid, signal.SIGTERM)
    except ProcessLookupError:
        return {"pid": pid, "message": "that send had ended already"}
    except PermissionError:
        raise ControlError(f"process {pid} is not one this user may end") from None
    return {"pid": pid, "message": "asked the send to end"}


def rules_name(path: Path | None) -> str | None:
    return path.name[: -len(RULES_SUFFIX)] if path is not None else None


# Protocols and rules files (D-32) ---------------------------------------------------------


def protocol_add(data: DataFolder, body: dict[str, Any]) -> dict[str, Any]:
    """``/api/protocol-add`` (and ``update`` with ``update: true``): ``sirr protocol add FILE``.

    ``file`` is a path on this computer: the UI that asks runs on the same computer
    (127.0.0.1 and the token, D-30). A conversion that ends as a draft is no error:
    the answer has ``ok: false``, the lines, and the report to show.
    """
    from sirr.protocols.add import add_protocol
    from sirr.protocols.library import LibraryError

    file = _text(body.get("file"), "file")
    name = body.get("name") or None
    update = bool(body.get("update"))
    words = ["protocol", "update" if update else "add", file, *(["--name", str(name)] if name else [])]
    try:
        result = add_protocol(data, Path(file), name, None, str(body.get("bit_order") or "msb"), update=update)
    except LibraryError as exc:
        raise ControlError(str(exc)) from None
    folder = data.protocol_folder(result.name)
    report = next((str(path) for path in (folder / "draft" / f"{result.name}.report.md",
                                          folder / f"{result.name}.report.md") if path.is_file()), None)
    return {"command": command_line(words), "name": result.name, "ok": result.ok, "lines": result.lines,
            "report": report, "message": result.lines[-1] if result.lines else None,
            # D-36: where each problem is in the file given, for the editor's Problems
            "problems": [problem.as_dict() for problem in result.problems]}


def protocol_copy(data: DataFolder, body: dict[str, Any]) -> dict[str, Any]:
    """``/api/protocol-copy``: ``sirr protocol copy PROTOCOL NEW``."""
    from sirr.protocols.add import copy_protocol
    from sirr.protocols.library import LibraryError

    protocol, new = _text(body.get("protocol"), "protocol"), _text(body.get("new"), "new")
    try:
        result = copy_protocol(data, protocol, new)
    except LibraryError as exc:
        raise ControlError(str(exc)) from None
    return {"command": command_line(["protocol", "copy", protocol, new]), "name": new, "lines": result.lines,
            "message": result.lines[0]}


def protocol_delete(data: DataFolder, body: dict[str, Any]) -> dict[str, Any]:
    """``/api/protocol-delete``: ``sirr protocol delete NAME --yes`` (the UI asked first)."""
    from sirr.protocols.add import delete_protocol
    from sirr.protocols.library import LibraryError

    name = _text(body.get("name"), "name")
    try:
        target = delete_protocol(data, name)
    except LibraryError as exc:
        raise ControlError(str(exc)) from None
    except OSError as exc:
        raise ControlError(f"cannot move {name} to the trash: {exc}") from None
    return {"command": command_line(["protocol", "delete", name, "--yes"]), "trash": str(target),
            "message": f"Deleted: moved to {target}; recordings stay"}


def session_delete(data: DataFolder, body: dict[str, Any]) -> dict[str, Any]:
    """``/api/session-delete``: ``sirr session delete RUN/SESSION --yes`` (the UI asked first).
    ``path``: the session as the listings name it, ``meter@5005/20261124-145800``; a session that
    is recorded now is refused."""
    from sirr.protocols.library import RECORDING_NAME, LibraryError, delete_session, session_folder

    text = _text(body.get("path"), "path")
    parts = text.split("/")
    if len(parts) != 2 or not all(RECORDING_NAME.fullmatch(part) for part in parts):
        raise ControlError(f"not a session of the recordings: {text!r} (RUN/SESSION, meter@5005/20261124-145800)")
    try:
        session = session_folder(data, str(data.recordings / parts[0] / parts[1]))
        target = delete_session(data, session)
    except LibraryError as exc:
        raise ControlError(str(exc)) from None
    except OSError as exc:
        raise ControlError(f"cannot move {text} to the trash: {exc}") from None
    return {"command": command_line(["session", "delete", text, "--yes"]), "trash": str(target),
            "message": f"Deleted: moved to {target}"}


def rules_copy(data: DataFolder, body: dict[str, Any]) -> dict[str, Any]:
    """``/api/rules-copy``: ``sirr rules copy PROTOCOL NEW [--from NAME]``."""
    from sirr.protocols.add import copy_rules
    from sirr.protocols.library import LibraryError

    protocol, new = _text(body.get("protocol"), "protocol"), _text(body.get("new"), "new")
    source = body.get("from") or None
    if source is not None and source == protocol:
        source = None
    try:
        lines = copy_rules(data, protocol, new, source)
    except LibraryError as exc:
        raise ControlError(str(exc)) from None
    return {"command": command_line(["rules", "copy", protocol, new, *(["--from", str(source)] if source else [])]),
            "path": str(data.rules_path(protocol, new)), "lines": lines, "message": lines[0]}


# The send form's preview -------------------------------------------------------------------

PREVIEW_COUNT = 8
PREVIEW_MAX = 50


def send_preview(data: DataFolder, body: dict[str, Any]) -> dict[str, Any]:
    """``/api/send-preview``: the first messages ``sirr send`` would make with these arguments.

    The same generator as the command (``sirr.cli.traffic.message_source``); nothing is
    sent and nothing is kept. Each message is decoded as the monitor decodes it, so the
    values are the ones the monitor shows. Without ``--seed`` the values are an example:
    the next start makes others. ``fields`` (the protocol's leaf fields, for ``--set``)
    comes also when the messages cannot be made; then ``error`` says why.
    """
    from sirr.cli.traffic import check_send_line, message_source
    from sirr.protocols.schema import SchemaError, schema_fields

    request = {key: value for key, value in body.items() if key not in ("save", "keep", "saved")}
    words = send_arguments(request)
    protocol = words[0]
    count = max(1, min(int(body.get("preview") or PREVIEW_COUNT), PREVIEW_MAX))
    answer: dict[str, Any] = {"command": command_line(["send", *words]), "fields": [], "messages": []}
    try:
        answer["fields"] = [field.path for field in
                            schema_fields(data.protocol_folder(protocol) / f"{protocol}.ksy")
                            if not field.is_structure]
    except (SchemaError, OSError):
        pass
    try:
        args = check_send_line(data, words)
        prepared = message_source(data, args)
    except ValueError as exc:
        answer["error"] = str(exc)
        return answer
    answer["rules_file"] = prepared.rules_file.name if prepared.rules_file is not None else None
    answer["rules"] = [rule.id for rule in prepared.rules] if prepared.rules else []
    try:
        for message in itertools.islice(prepared.messages, count):
            answer["messages"].append(_preview_row(prepared.decoder, message))
    except Exception as exc:  # noqa: BLE001 - SendError, GenerationError: the reason is the message
        answer["error"] = str(exc)
    return answer


def _preview_row(decoder: Any, message: Any) -> dict[str, Any]:
    from sirr.decoding import normalize
    from sirr.recording.changes import flatten
    from sirr.recording.encoding import to_json_value

    row: dict[str, Any] = {"number": message.number, "kind": message.kind, "note": message.note,
                           "size": len(message.payload), "values": {}}
    if decoder is not None and message.kind != "truncated":
        result = decoder.decode(message.payload)
        if result.message is not None:
            fields = to_json_value(normalize(result.message))
            leaves = flatten(fields if isinstance(fields, dict) else {})
            row["values"] = {path: (value["name"] if isinstance(value, dict) and "name" in value else value)
                             for path, value in leaves.items()}
    return row
