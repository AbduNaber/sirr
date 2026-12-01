"""Opening a file for editing, and checking it while it is edited.

Two ways, chosen by ``choose_editor``:

- ``VISUAL`` or ``EDITOR`` names an editor (or, on Linux without a desktop, nano
  or vi is used): it is started and waited for; the file is checked when it
  closes.
- Otherwise the file opens in the program the system opens it with (Windows'
  file associations, ``open -t`` on macOS, ``xdg-open`` on Linux). Those return
  at once and never say when editing ends, so the file is watched instead: every
  save is checked, until the user presses Enter.
"""

from __future__ import annotations

import os
import shlex
import shutil
import subprocess
import sys
import threading
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

POLL_SECONDS = 0.5


@dataclass(frozen=True, slots=True)
class Editor:
    """``command`` is waited for; None: the system's default program, watched."""

    command: list[str] | None


def choose_editor() -> Editor:
    """The editor to use; ``OSError`` if there is none."""
    for variable in ("VISUAL", "EDITOR"):
        value = os.environ.get(variable, "").strip()
        if value:
            return Editor(shlex.split(value, posix=sys.platform != "win32"))
    if sys.platform in ("win32", "darwin"):
        return Editor(None)
    if shutil.which("xdg-open") and (os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY")):
        return Editor(None)
    for name in ("nano", "vi"):
        if shutil.which(name):
            return Editor([name])
    raise OSError("no editor found; set EDITOR")


def editor_command() -> list[str]:
    """The editor that is waited for (``VISUAL``, ``EDITOR``, nano or vi)."""
    command = choose_editor().command
    if command is None:
        raise OSError("the system's default program is used; it is not waited for")
    return command


def edit_file(path: Path, command: list[str]) -> None:
    """Run ``command`` on ``path`` and return when it ends; ``OSError`` if it cannot start."""
    result = subprocess.run([*command, str(path)], check=False)
    if result.returncode != 0:
        raise OSError(f"the editor ended with exit code {result.returncode}")


def open_with_default_program(path: Path) -> None:
    """Open ``path`` in the program the system opens it with; returns at once."""
    if sys.platform == "win32":
        os.startfile(path)  # type: ignore[attr-defined]  # the file association, like `start`
        return
    command = ["open", "-t"] if sys.platform == "darwin" else ["xdg-open"]  # -t: the text editor
    subprocess.run([*command, str(path)], check=True, stdout=subprocess.DEVNULL,
                   stderr=subprocess.DEVNULL)


def enter_pressed() -> threading.Event:
    """An event set when Enter is pressed (or input ends)."""
    done = threading.Event()

    def wait() -> None:
        try:
            sys.stdin.readline()
        finally:
            done.set()

    threading.Thread(target=wait, name="enter", daemon=True).start()
    return done


def _signature(path: Path) -> tuple[int, int] | None:
    try:
        status = path.stat()
    except OSError:
        return None  # replaced by the editor at this moment
    return status.st_mtime_ns, status.st_size


def watch_edits(
    path: Path,
    check: Callable[[], tuple[bool, list[str]]],
    done: threading.Event,
    print_line: Callable[[str], None] = print,
    interval: float | None = None,
    clock: Callable[[], datetime] = datetime.now,
) -> bool:
    """Check ``path`` after every save until ``done``; returns whether it is fine at the end.

    A save is a change of the file's time or size that has stayed for one poll
    (so that a file being written is not checked half way).
    """
    interval = POLL_SECONDS if interval is None else interval
    last = _signature(path)
    pending: tuple[int, int] | None = None
    ok, _ = check()  # as it was opened
    try:
        while not done.wait(interval):
            current = _signature(path)
            if current is None or current == last:
                pending = None
                continue
            if current != pending:
                pending = current  # wait one poll: the editor may still be writing
                continue
            last, pending = current, None
            ok, lines = check()
            _print_result(print_line, clock(), ok, lines)
    except KeyboardInterrupt:
        pass
    current = _signature(path)
    if current is not None and current != last:  # saved just before Enter
        ok, lines = check()
        _print_result(print_line, clock(), ok, lines)
    return ok


def _print_result(print_line: Callable[[str], None], moment: datetime, ok: bool,
                  lines: list[str]) -> None:
    stamp = moment.strftime("%H:%M:%S")
    first, rest = (lines[0], lines[1:]) if lines else ("OK" if ok else "problems found", [])
    print_line(f"{stamp}  saved: {first}")
    for line in rest:
        print_line(f"          {line}")
