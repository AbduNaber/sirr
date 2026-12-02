"""Files that another SIRR process reads or writes at the same time, on Windows.

On Windows a file cannot be opened for a moment while another process replaces it
(``os.replace``) or removes it, and a file that another process has open cannot be
replaced, removed or renamed (Python opens files without ``FILE_SHARE_DELETE``): each
fails with ``PermissionError``, and a moment later it works. These helpers try such an
action again a few times, with a short pause that grows, on Windows only. Elsewhere a
``PermissionError`` lasts (a read-only folder) and is raised at once, as before: on
macOS and Linux each helper does exactly what the plain call does.

``sirr.send.progress`` and ``sirr.recording`` (``write_session_file``, the writer's
``_remove``) have their own retries of the same kind.
"""

from __future__ import annotations

import os
import shutil
import sys
import time
from collections.abc import Callable
from pathlib import Path
from typing import TypeVar

# Only Windows refuses a file for a moment.
WINDOWS = sys.platform == "win32"
ATTEMPTS = 5  # a reader that polls, or a writer that a reader holds up: about 0.1 s in all
PAUSE_SECONDS = 0.01
MOVE_ATTEMPTS = 10  # a folder moved to the trash on a user's request: about 0.5 s in all
# A file written once and put in place (a running file, a kept check result, a saved file): a
# virus scanner opens a file just written to scan it, and while it scans, the file cannot take
# another's place. About 2 s in all; a usual replace is done at the first try.
WRITE_ATTEMPTS = 20

T = TypeVar("T")


def retry(action: Callable[[], T], attempts: int = ATTEMPTS) -> T:
    """``action()``; on Windows, a ``PermissionError`` is tried again up to ``attempts``
    times in all, with a pause that grows; the last one is raised."""
    for attempt in range(attempts):
        try:
            return action()
        except PermissionError:
            if not WINDOWS or attempt + 1 >= attempts:
                raise
            time.sleep(PAUSE_SECONDS * (attempt + 1))
    raise AssertionError("unreachable")


def replace(source: Path | str, target: Path | str, attempts: int = ATTEMPTS) -> None:
    """``os.replace``, tried again while a reader holds ``target`` open (Windows)."""
    retry(lambda: os.replace(source, target), attempts)


def remove(path: Path, missing_ok: bool = False, attempts: int = ATTEMPTS) -> None:
    """``path.unlink``, tried again while a reader holds ``path`` open (Windows)."""
    retry(lambda: path.unlink(missing_ok=missing_ok), attempts)


def read_text(path: Path, encoding: str = "utf-8", attempts: int = ATTEMPTS) -> str:
    """``path.read_text``, tried again while a writer replaces or removes ``path`` (Windows)."""
    return retry(lambda: path.read_text(encoding=encoding), attempts)


def read_bytes(path: Path, attempts: int = ATTEMPTS) -> bytes:
    """``path.read_bytes``, tried again while a writer replaces or removes ``path`` (Windows)."""
    return retry(path.read_bytes, attempts)


def write_atomically(path: Path, text: str, temporary: Path, encoding: str = "utf-8",
                     attempts: int = WRITE_ATTEMPTS) -> None:
    """Write ``text`` to ``temporary``, then replace ``path`` with it: a reader sees the old
    or the new file, never a part. The replace is tried again while a reader holds ``path``
    open or a virus scanner the new file (Windows); a temporary file that could not take
    ``path``'s place is removed."""
    temporary.write_text(text, encoding=encoding)
    try:
        replace(temporary, path, attempts)
    except BaseException:
        try:
            temporary.unlink(missing_ok=True)
        except OSError:
            pass
        raise


def move(source: Path, target: Path, attempts: int = MOVE_ATTEMPTS) -> None:
    """``shutil.move``. On Windows a folder with a file that another process has open cannot
    be renamed for a moment: the rename is tried again, and a refusal that lasts is raised.
    ``shutil.move`` would copy the folder then and remove it file by file, which stops at
    the open file and leaves part of the folder at each place. Another error of the rename
    (another drive) is left to ``shutil.move``, as before."""
    if not WINDOWS:
        shutil.move(str(source), target)
        return
    try:
        retry(lambda: os.rename(source, target), attempts)
    except PermissionError:
        raise
    except OSError:
        shutil.move(str(source), target)


def remove_tree(path: Path, attempts: int = MOVE_ATTEMPTS) -> None:
    """``shutil.rmtree(path, ignore_errors=True)``. On Windows a file that another process
    has open stays, and so does its folder: the removal is tried again, and ``PermissionError``
    is raised when the folder is still there after the last try."""
    shutil.rmtree(path, ignore_errors=True)
    if not WINDOWS:
        return
    for attempt in range(attempts - 1):
        if not os.path.lexists(path):
            return
        time.sleep(PAUSE_SECONDS * (attempt + 1))
        shutil.rmtree(path, ignore_errors=True)
    if os.path.lexists(path):
        raise PermissionError(f"{path} could not be removed: a file in it is open in another program")
