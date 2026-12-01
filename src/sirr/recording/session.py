"""Session directories: naming, the per-run lock and the session description file.

Every run records into its own session directory
``<recording directory>/<config name>/<YYYYMMDD-HHMMSS>[-N]/``. Only one program
records per config directory at a time; an operating-system lock on
``<config directory>/.lock`` enforces it and is released by the operating system
when the process ends, however it ends.
"""

from __future__ import annotations

import itertools
import json
import os
import re
import sys
import tempfile
import time
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any

SESSION_FILE = "session.json"
EVENTS_FILE = "events.jsonl"
LOCK_FILE = ".lock"
SESSION_FORMAT_VERSION = 2
PARSER_DIRECTORY = "parser"
# The trash (D-39: one trash): the data folder's ``.trash``, where a session the user does not
# keep goes as ``<time>-<run>-<session>/recordings/<run>/<session>/``. A config directory's own
# ``.trash`` is that of older versions (D-39): nothing new goes there, retention still empties it.
TRASH_DIRECTORY = ".trash"
_TRASH_STAMP = re.compile(r"\d{8}-\d{6}-")
ANOMALIES_SUFFIX = ".anomalies.jsonl"
CHANGES_SUFFIX = ".changes.jsonl"

# Event kinds in events.jsonl.
DATAGRAMS_DROPPED = "datagrams_dropped"  # the processing queue was full
RECORDS_DROPPED = "records_dropped"  # the recording queue was full

SESSION_NAME = re.compile(r"(\d{8}-\d{6})(?:-(\d+))?")
DATA_FILE = re.compile(r"(\d+)\.raw")

# The lock covers one byte far past the holder description, so that on Windows,
# where locked bytes cannot be read, others can still read who holds it.
_LOCK_OFFSET = 1 << 20
_REPLACE_ATTEMPTS = 5
_REPLACE_RETRY_SECONDS = 0.02


class SessionLockedError(OSError):
    """Another program records for the same config directory."""

    def __init__(self, directory: Path, holder: str) -> None:
        super().__init__(f"{directory} is in use by another sirr ({holder or 'unknown'})")
        self.directory = directory
        self.holder = holder


class ConfigDirectoryLock:
    """Exclusive lock of a config directory, held while a program records into it."""

    def __init__(self, directory: Path) -> None:
        self._path = directory / LOCK_FILE
        self._fd: int | None = None

    def acquire(self, holder: str) -> None:
        """Take the lock and record ``holder``; raises ``SessionLockedError`` if taken."""
        fd = os.open(self._path, os.O_RDWR | os.O_CREAT, 0o644)
        try:
            if not _try_lock(fd):
                raise SessionLockedError(self._path.parent, _read_holder(fd))
            os.lseek(fd, 0, os.SEEK_SET)
            os.ftruncate(fd, 0)
            os.write(fd, holder.encode("utf-8"))
        except BaseException:
            os.close(fd)
            raise
        self._fd = fd

    def release(self) -> None:
        if self._fd is None:
            return
        fd, self._fd = self._fd, None
        try:
            _unlock(fd)
        finally:
            os.close(fd)


def _try_lock(fd: int) -> bool:
    if sys.platform == "win32":
        import msvcrt

        os.lseek(fd, _LOCK_OFFSET, os.SEEK_SET)
        try:
            msvcrt.locking(fd, msvcrt.LK_NBLCK, 1)  # type: ignore[attr-defined]
        except OSError:
            return False
        return True
    import fcntl

    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        return False
    return True


def _unlock(fd: int) -> None:
    if sys.platform == "win32":
        import msvcrt

        os.lseek(fd, _LOCK_OFFSET, os.SEEK_SET)
        msvcrt.locking(fd, msvcrt.LK_UNLCK, 1)  # type: ignore[attr-defined]
    else:
        import fcntl

        fcntl.flock(fd, fcntl.LOCK_UN)


def _read_holder(fd: int) -> str:
    try:
        os.lseek(fd, 0, os.SEEK_SET)
        return os.read(fd, 4096).decode("utf-8", errors="replace").strip()
    except OSError:
        return ""


def create_session_directory(config_directory: Path, start: datetime) -> Path:
    """Create a new, empty session directory named after the local start time."""
    base = start.strftime("%Y%m%d-%H%M%S")
    for number in itertools.count(1):
        path = config_directory / (base if number == 1 else f"{base}-{number}")
        try:
            path.mkdir()
        except FileExistsError:
            continue
        return path
    raise AssertionError("unreachable")


def session_order(path: Path) -> tuple[str, int]:
    """Chronological order of session directories, ``-2`` after the unsuffixed one."""
    match = SESSION_NAME.fullmatch(path.name)
    assert match is not None
    return match.group(1), int(match.group(2) or 1)


def is_session_directory(path: Path) -> bool:
    return SESSION_NAME.fullmatch(path.name) is not None and path.is_dir()


def trashed_sessions(config_directory: Path) -> list[Path]:
    """The sessions in a config directory's own ``.trash`` (of older versions, D-39), oldest first."""
    trash = config_directory / TRASH_DIRECTORY
    if not trash.is_dir():
        return []
    return sorted((path for path in trash.iterdir() if is_session_directory(path)), key=session_order)


def data_trash_sessions(data_trash: Path, run: str) -> list[Path]:
    """The sessions of the run folder ``run`` (``meter@5005``) in the data folder's trash
    ``data_trash``, oldest first: each ``<data_trash>/<time>-<run>-<session>/recordings/<run>/
    <session>``. Only the names of the trash are read (one listing, no stat of an entry), and
    only the entries named after ``run`` are looked into; what ``protocol delete`` and
    ``migrate`` put there has no ``recordings/<run>`` folder and is not a session."""
    prefix = f"{run}-"
    sessions = []
    try:
        with os.scandir(data_trash) as entries:
            names = [entry.name for entry in entries
                     if _TRASH_STAMP.match(entry.name) and entry.name[16:].startswith(prefix)]
    except (FileNotFoundError, NotADirectoryError):
        return []
    for name in names:
        folder = data_trash / name / "recordings" / run
        try:
            sessions.extend(path for path in folder.iterdir() if is_session_directory(path))
        except OSError:  # not a session's entry, or removed meanwhile
            continue
    return sorted(sessions, key=session_order)


def data_file_name(number: int) -> str:
    return f"{number:04d}.raw"


def write_session_file(session_directory: Path, content: dict[str, Any]) -> None:
    """Write ``session.json`` atomically: readers see the old or the new file, never a part.

    On Windows, replacing a file that another program has open fails briefly; such
    attempts are retried before the error is raised.
    """
    text = json.dumps(content, ensure_ascii=False, indent=2) + "\n"
    fd, temporary = tempfile.mkstemp(dir=session_directory, prefix=f".{SESSION_FILE}.",
                                     suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as file:
            file.write(text)
            file.flush()
            os.fsync(file.fileno())
        for attempt in range(1, _REPLACE_ATTEMPTS + 1):
            try:
                os.replace(temporary, session_directory / SESSION_FILE)
                break
            except PermissionError:
                if attempt == _REPLACE_ATTEMPTS:
                    raise
                time.sleep(_REPLACE_RETRY_SECONDS)
    except BaseException:
        Path(temporary).unlink(missing_ok=True)
        raise


def parser_files(module_path: Path) -> list[Path]:
    """A generated parser module and the generated modules beside it that it imports."""
    import ast

    found: list[Path] = []
    pending = [module_path.resolve()]
    while pending:
        path = pending.pop()
        if path in found or not path.is_file():
            continue
        found.append(path)
        try:
            tree = ast.parse(path.read_text(encoding="utf-8"))
        except (OSError, SyntaxError, ValueError):
            continue
        for node in ast.walk(tree):
            names = ([alias.name for alias in node.names] if isinstance(node, ast.Import)
                     else [node.module] if isinstance(node, ast.ImportFrom) and node.module
                     and node.level == 0 else [])
            for name in names:
                sibling = path.parent / f"{name.split('.')[0]}.py"
                if sibling.is_file():
                    pending.append(sibling.resolve())
    return found


@dataclass(frozen=True)
class ParserSnapshot:
    """A parser's files as read once, so that every session gets the parser that decodes.

    ``files``: the generated module and the modules it imports, by file name;
    ``schema``: the .ksy beside the parser's folder, if any.
    """

    module: str
    files: tuple[tuple[str, bytes], ...]
    schema: bytes | None = None

    @property
    def hash(self) -> str:
        """SHA-256 over the files' names and contents: tells readers whether a change
        file was made with this parser."""
        import hashlib

        digest = hashlib.sha256()
        for name, content in self.files:
            digest.update(name.encode("utf-8") + b"\0" + content + b"\0")
        return digest.hexdigest()


def read_parser(module_path: Path) -> ParserSnapshot:
    """Read a parser's files. Raises ``OSError``."""
    files = sorted(((path.name, path.read_bytes()) for path in parser_files(module_path)),
                   key=lambda item: item[0])
    # The schema next to the parser's folder: schemas/demo/<module>.ksy in the repository,
    # protocols/<name>/<name>.ksy in the data folder.
    folder = module_path.parent.parent
    schema = None
    for candidate in (folder / f"{module_path.stem}.ksy", folder / f"{folder.name}.ksy"):
        if candidate.is_file():
            schema = candidate.read_bytes()
            break
    return ParserSnapshot(module_path.name, tuple(files), schema)


def copy_parser(parser: Path | ParserSnapshot, session_directory: Path) -> tuple[str, str]:
    """Write the parser into ``parser/``; returns the module's file name and the copy's hash."""
    snapshot = parser if isinstance(parser, ParserSnapshot) else read_parser(parser)
    target = session_directory / PARSER_DIRECTORY
    target.mkdir()
    for name, content in snapshot.files:
        (target / name).write_bytes(content)
    if snapshot.schema is not None:
        (target / "schema.ksy").write_bytes(snapshot.schema)
    return snapshot.module, snapshot.hash


def parser_hash(session_directory: Path) -> str:
    """The hash of a session's parser copy, as ``copy_parser`` computed it ("" if none)."""
    import hashlib

    target = session_directory / PARSER_DIRECTORY
    try:
        paths = sorted((p for p in target.iterdir() if p.suffix == ".py"), key=lambda p: p.name)
    except FileNotFoundError:
        return ""
    digest = hashlib.sha256()
    for path in paths:
        digest.update(path.name.encode("utf-8") + b"\0" + path.read_bytes() + b"\0")
    return digest.hexdigest()
