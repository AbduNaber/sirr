"""What the commands share: exit codes, the data folder, choosing a protocol or a session."""

from __future__ import annotations

import os
import sys
from collections.abc import MutableMapping
from pathlib import Path

from sirr.protocols.library import DataFolder, data_directory
from sirr.recording.session import is_session_directory, session_order
from sirr.report import is_session
from sirr.run.runspec import split_run_name


def use_package_tools(executable: str = sys.executable,
                      environ: MutableMapping[str, str] = os.environ) -> list[str]:
    """Put the Kaitai compiler and the Java runtime of the Windows user package first on PATH.

    The package keeps them in ``<install>\\tools`` next to ``<install>\\python\\python.exe``.
    Its ``sirr.exe`` launcher did this alone, so ``python -m sirr`` (the VS Code extension's
    way to start SIRR) did not find the compiler. Returns the folders put on PATH; outside the
    package there are none and nothing changes.
    """
    tools = Path(executable).absolute().parent.parent / "tools"
    found = [str(folder) for folder in (tools / "kaitai-struct-compiler" / "bin", tools / "jre" / "bin")
             if folder.is_dir()]
    if not found:
        return []
    current = environ.get("PATH", "")
    missing = [folder for folder in found if folder not in current.split(os.pathsep)]
    if missing:
        environ["PATH"] = os.pathsep.join([*missing, current]) if current else os.pathsep.join(missing)
    if (tools / "jre").is_dir():
        environ["JAVA_HOME"] = str(tools / "jre")
    return found


def use_utf8_output(windows: bool = sys.platform == "win32") -> list[str]:
    """Write stdout and stderr in UTF-8 on Windows when they go to a pipe or a file.

    A Windows console takes any character, but a pipe or a file gets the ANSI code page
    (cp1252): a character outside it (the terminal's ▸ ● ⚠, an arrow in a message)
    stopped the command with UnicodeEncodeError, and one inside it (µ, —) reached the VS Code
    extension and the run logs, which read UTF-8, as another character. Returns the names of
    the streams changed; elsewhere, and on a console, nothing changes.
    """
    changed = []
    if not windows:
        return changed
    for name in ("stdout", "stderr"):
        stream = getattr(sys, name)
        encoding = (getattr(stream, "encoding", None) or "").lower().replace("-", "").replace("_", "")
        if encoding in ("utf8", "") or not hasattr(stream, "reconfigure"):
            continue
        try:
            stream.reconfigure(encoding="utf-8", errors="backslashreplace")
        except (OSError, ValueError):
            continue
        changed.append(name)
    return changed


PROG_NAME = "sirr"


EXIT_OK = 0


EXIT_CONFIG_ERROR = 1


EXIT_USAGE = 2


EXIT_STARTUP_ERROR = 3


EXIT_SHUTDOWN_INCOMPLETE = 4


def data_folder() -> DataFolder:
    """The data folder, created with the demo protocols and the settings file on first use.

    A folder of a version before 0.19 (it has ``configs/``) stops every command
    but ``sirr migrate`` (D-24): ``MigrationNeeded``, which ``main`` reports.
    """
    from sirr.protocols.migrate import MigrationNeeded, needs_migration

    data = DataFolder(data_directory())
    if needs_migration(data):
        raise MigrationNeeded(data)
    data.ensure()
    return data


def _recording_folders(data: DataFolder, name: str) -> list[Path]:
    """The recording folders ``name`` stands for: ``meter@5005`` is one folder; ``meter`` is
    every port of meter (``meter@*``), and the folder ``meter`` itself when a version before
    0.19 recorded it."""
    if not data.recordings.is_dir():
        return []
    if split_run_name(name) is not None:
        folder = data.recordings / name
        return [folder] if folder.is_dir() else []
    folders = [path for path in data.recordings.iterdir()
               if path.is_dir() and (split_run_name(path.name) or (path.name,))[0] == name]
    return sorted(folders)


def _sessions_of(name: str) -> tuple[list[Path], list[Path]]:
    """The recording folders of a protocol (or of ``protocol@port``) and their sessions,
    newest first."""
    folders = _recording_folders(DataFolder(data_directory()), name)
    sessions = [path for folder in folders for path in folder.iterdir() if is_session_directory(path)]
    return folders, sorted(sessions, key=session_order, reverse=True)


def _session_line(number: int, path: Path, with_folder: bool) -> str:
    """One line of the session list: number, start, messages, state."""
    import json
    import time

    try:
        info = json.loads((path / "session.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        info = {}
    count = (info.get("counters") or {}).get("recorded")
    if info.get("end"):
        state = "ended properly"
    else:
        try:
            recent = time.time() - (path / "session.json").stat().st_mtime < 30
        except OSError:
            recent = False
        state = "still recording" if recent else "not shut down properly"
    messages = f"{count:>10,} messages" if isinstance(count, int) else ""
    shown = f"{path.parent.name}/{path.name}" if with_folder else path.name
    return f"  {number:>3}  {shown:<32} {messages}   {state}"


def _no_sessions(name: str) -> str:
    data = DataFolder(data_directory())
    if split_run_name(name) is None and not data.protocol_folder(name).is_dir():
        known = ", ".join(data.protocol_names()) or "none"
        return f"there is no protocol {name!r} and no recording of it (protocols: {known})"
    return f"no session recorded yet for {name} (in {data.recordings})"


def _choose_session(name: str) -> Path | str:
    """A session of a protocol (or ``protocol@port``): the only one, or one chosen from a
    list; or an error."""
    folders, sessions = _sessions_of(name)
    if not sessions:
        return _no_sessions(name)
    if len(sessions) == 1:
        return sessions[0]
    if not sys.stdin.isatty():
        print(f"Using the newest session of {name}: {sessions[0].parent.name}/{sessions[0].name} "
              f"(choose another by giving its folder)", file=sys.stderr)
        return sessions[0]
    print(f"Sessions of {name} (newest first):")
    for number, path in enumerate(sessions, start=1):
        print(_session_line(number, path, len(folders) > 1))
    try:
        answer = input(f"Choose 1-{len(sessions)} (Enter: 1): ").strip()
    except (EOFError, KeyboardInterrupt):
        return "nothing chosen"
    if not answer:
        return sessions[0]
    if answer.isdigit() and 1 <= int(answer) <= len(sessions):
        return sessions[int(answer) - 1]
    return f"not a choice: {answer!r}"


def _session_argument(text: str) -> Path | str:
    """A session folder, or a session of a protocol chosen by name; or an error message."""
    path = Path(text)
    if path.is_dir():
        return path if is_session(path) else f"not a session folder: {path}"
    if path.parent == Path(".") and path.suffix == "":
        return _choose_session(text)
    return f"not a session folder: {path}"


def _silence_stdout() -> None:
    import os

    try:
        devnull = os.open(os.devnull, os.O_WRONLY)
        os.dup2(devnull, sys.stdout.fileno())
    except (OSError, ValueError):
        pass


def _protocol_argument(data: DataFolder, name: str) -> str:
    """An installed protocol, by its name; or an error message (a path is refused, D-19)."""
    path = Path(name)
    known = ", ".join(data.protocol_names()) or "none"
    if path.suffix or path.parent != Path("."):
        return (f"a protocol is given by its name, not as a file (the protocols are in "
                f"{data.protocols}; there are: {known})")
    if not data.protocol_folder(name).is_dir():
        if (data.saved / f"{name}.run").is_file():
            # A config of 0.18 that sirr migrate turned into a saved run (D-24, rule 4).
            return (f"{name} was a config; it is the saved run {name} now: {PROG_NAME} run --saved {name} "
                    f"(saved/{name}.run holds the command)")
        return f"no protocol {name!r} in {data.protocols} (there are: {known})"
    return name


def _protocol_list(data: DataFolder) -> str:
    """The protocols of the data folder, for a command given without a name."""
    names = data.protocol_names()
    if not names:
        return f"No protocols yet in {data.protocols}. Add one first: {PROG_NAME} protocol add FILE"
    lines = ["Your protocols:"]
    for name in names:
        ports = ", ".join(map(str, data.recorded_ports(name)))
        lines.append(f"  {name:<20} {'recorded on port ' + ports if ports else ''}".rstrip())
    return "\n".join(lines)


def _print_session(session: Path | None) -> None:
    print(f"Session: {session}")
    print(f'View it: {PROG_NAME} report "{session}"')
