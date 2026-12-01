"""What a running ``sirr send`` has sent (D-40).

Each ``sirr send`` process keeps one small JSON file, ``<data folder>/.sending/<pid>.json``,
while it sends: how many datagrams it sent, its rate over the last two seconds (as the
terminal monitor computes its rate), its target (``--count``) and what is left, and the
time of the last datagram. It rewrites the file at most twice a second (a temporary file,
then ``os.replace``: a reader never sees half a file), so writing costs nothing a send
can measure. On Windows a file that another process has open, or that is being replaced,
cannot be replaced, removed or opened for a moment (``PermissionError``): the writer tries
again (at once for the last state of a line, at the next datagram otherwise) and the
readers (``read_status``) try again a few times; a status file never stops a send. At
the end it writes the file one last time (``ended``, ``exit``) and removes it. A file of a process that does not exist any more (a send that was killed) is
stale: readers ignore it and remove it. Files, not pipes: the same on Windows, macOS
and Linux, and a send started in a terminal is seen as one the report server started.

A saved send (``sirr send --saved NAME``) is one process with one file. Its lines send at
the same time, each in a thread: the file has the totals of all lines (the
sums; ``rate`` is the sum of the lines' rates; ``count`` and ``left`` only when every line has
a count) and each line in ``saved.lines``: line, command, host, port, count, sent, rate, left
and state (sending, ended, failed with its error). ``host`` and ``port`` of a saved send are
``null``: each line has its own.

A ``sirr replay`` keeps the same file (the Send view lists and stops it as a
send): one line, its target and count (the messages of the range), and ``kind: "replay"``,
``session`` (``meter@5005/20261129-101500``), ``first`` and ``until`` (message numbers from 1).
"""

from __future__ import annotations

import json
import os
import sys
import threading
import time
from collections import deque
from collections.abc import Callable
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from sirr.core.state import RATE_WINDOW_SECONDS
from sirr.run.running import process_alive

SENDING_DIRECTORY = ".sending"
WRITE_INTERVAL_SECONDS = 0.5  # at most two writes a second, besides the first and the last
STALE_ENDED_SECONDS = 5.0  # a file that says "ended" and is older than this is left over
_REMOVE_ATTEMPTS = 10  # Windows: a reader may hold the file open for a moment
_REPLACE_ATTEMPTS = 5  # Windows: the same, for the writes that must not be lost (a line's end)
_READ_ATTEMPTS = 5  # Windows: the writer may be replacing the file for a moment
_WINDOWS_PAUSE_SECONDS = 0.01
# Only Windows refuses a file for a moment; elsewhere a PermissionError lasts (a read-only
# folder) and is an error like any other.
_WINDOWS = sys.platform == "win32"


def sending_folder(root: Path) -> Path:
    return root / SENDING_DIRECTORY


def status_path(root: Path, pid: int) -> Path:
    return sending_folder(root) / f"{pid}.json"


def _iso(moment: float, timespec: str = "milliseconds") -> str:
    return datetime.fromtimestamp(moment, timezone.utc).isoformat(timespec=timespec)


class _Line:
    """One send of the process: the only one, or one line of a saved send."""

    __slots__ = ("number", "command", "host", "port", "count", "sent", "state", "error", "rate", "samples")

    def __init__(self, number: int | None, command: str | None, host: str, port: int, count: int) -> None:
        self.number, self.command, self.host, self.port = number, command, host, port
        self.count = count or None
        self.sent = 0
        self.state = "sending"  # sending, ended, failed
        self.error: str | None = None
        self.rate = 0.0
        self.samples: deque[tuple[float, int]] = deque(maxlen=1024)

    def left(self) -> int | None:
        return max(0, self.count - self.sent) if self.count is not None else None

    def update_rate(self, now: float) -> None:
        """The rate of the last two seconds, as the terminal monitor computes it
        (``sirr.core.state``): the newest sample at least one window old is the baseline."""
        if self.state != "sending":
            self.rate = 0.0
            return
        samples = self.samples
        samples.append((now, self.sent))
        while len(samples) > 2 and now - samples[1][0] >= RATE_WINDOW_SECONDS:
            samples.popleft()
        start_time, start_count = samples[0]
        elapsed = now - start_time
        self.rate = (self.sent - start_count) / elapsed if elapsed > 0 else 0.0

    def state_of(self) -> dict[str, Any]:
        state: dict[str, Any] = {"line": self.number, "command": self.command, "host": self.host, "port": self.port,
                                 "count": self.count, "sent": self.sent, "rate": round(self.rate, 2),
                                 "left": self.left(), "state": self.state}
        if self.error is not None:
            state["error"] = self.error
        return state


class SendProgress:
    """The status file of this ``sirr send`` process.

    ``line`` adds a send (the only one, or one line of a saved send; the lines
    of a saved send all send at the same time, each in its own thread) and gives its index;
    ``sent`` is called after each datagram of that line and writes the file when the last
    write is at least ``interval`` old; ``line_ended`` marks a line that ended (its count) or
    failed; ``finish`` writes the end and removes the file. Every call is thread safe.
    """

    def __init__(self, root: Path, command: str, saved: str | None = None, pid: int | None = None,
                 interval: float = WRITE_INTERVAL_SECONDS, clock: Callable[[], float] = time.monotonic,
                 wall: Callable[[], float] = time.time, extra: dict[str, Any] | None = None) -> None:
        self.path = status_path(root, pid if pid is not None else os.getpid())
        self.pid = pid if pid is not None else os.getpid()
        self._parent = os.getppid()
        self.command = command
        self.saved = saved
        self.extra = dict(extra or {})  # more keys of the file (a replay's kind, session, first, until)
        self.interval = interval
        self.writes = 0
        self._clock = clock
        self._offset = wall() - clock()  # wall time = monotonic time + offset
        self._lock = threading.Lock()
        self._started: float | None = None
        self._last: float | None = None
        self._next_write = 0.0
        self._lines: list[_Line] = []

    # Called by the send ---------------------------------------------------------------

    def line(self, host: str, port: int, count: int, number: int | None = None, command: str | None = None) -> int:
        """A send starts: the only one, or line ``number`` of a saved send; its index."""
        with self._lock:
            now = self._clock()
            if self._started is None:
                self._started = now
            self._lines.append(_Line(number, command, host, port, count))
            self._write(now, retry=True)
            return len(self._lines) - 1

    def sent(self, index: int = 0) -> None:
        """One datagram of line ``index`` went out; cheap: the file is written at most every
        ``interval``."""
        with self._lock:
            now = self._clock()
            self._lines[index].sent += 1
            self._last = now
            if now >= self._next_write:
                self._write(now)

    def line_ended(self, index: int, error: str | None = None) -> None:
        """Line ``index`` sent its count (or was stopped), or failed with ``error``."""
        with self._lock:
            line = self._lines[index]
            line.state, line.error = ("failed", error) if error is not None else ("ended", None)
            self._write(self._clock(), retry=True)

    def finish(self, exit_code: int) -> None:
        """The process ends: the last state (``ended``, ``exit``), then the file goes."""
        with self._lock:
            if self._started is None:
                return  # nothing was sent: no file was written
            for line in self._lines:
                if line.state == "sending":
                    line.state = "ended"
            self._write(self._clock(), ended=True, exit_code=exit_code, retry=True)
        for attempt in range(_REMOVE_ATTEMPTS):
            try:
                self.path.unlink(missing_ok=True)
                return
            except PermissionError:  # Windows: a reader has it open; readers skip "ended" files
                if not _WINDOWS:
                    return
                time.sleep(0.02 * (attempt + 1))
            except OSError:
                return

    # The file -------------------------------------------------------------------------

    def state(self, now: float, ended: bool = False, exit_code: int | None = None) -> dict[str, Any]:
        """The status file's text: the totals of all lines (sums; ``count`` and ``left`` only
        when every line has a count), and for a saved send each line (``saved.lines``)."""
        lines = self._lines
        count = sum(line.count for line in lines if line.count) if lines and all(line.count for line in lines) \
            else None
        sent = sum(line.sent for line in lines)
        # A saved send has a target for each line (saved.lines), none of its own.
        first = lines[0] if lines and self.saved is None else None
        state: dict[str, Any] = {
            "pid": self.pid, "parent": self._parent, "command": self.command,
            "started": _iso(self._started + self._offset, "seconds") if self._started is not None else None,
            "updated": _iso(now + self._offset),
            "host": first.host if first else None, "port": first.port if first else None,
            "sent": sent, "rate": round(sum(line.rate for line in lines), 2), "count": count,
            "left": sum(line.left() or 0 for line in lines) if count is not None else None,
            "last": _iso(self._last + self._offset) if self._last is not None else None,
            "ended": ended, "exit": exit_code, **self.extra}
        if self.saved is not None:
            state["saved"] = {"name": self.saved, "lines": [line.state_of() for line in lines]}
        return state

    def _write(self, now: float, ended: bool = False, exit_code: int | None = None, retry: bool = False) -> None:
        """Called with the lock held. ``retry``: a state that no later datagram may write
        again (a line starts or ends, the process ends) is tried again a few times when
        Windows refuses the replace for a moment; a periodic write that fails is written
        again at the next datagram. No error of the file ever stops the send."""
        for line in self._lines:
            line.update_rate(now)
        self._next_write = now + self.interval
        text = json.dumps(self.state(now, ended, exit_code), separators=(",", ":"))
        temporary = self.path.with_name(f"{self.path.stem}.tmp")
        attempts = _REPLACE_ATTEMPTS if retry else 1
        for attempt in range(attempts):
            try:
                self.path.parent.mkdir(parents=True, exist_ok=True)
                temporary.write_text(text, encoding="utf-8")
                os.replace(temporary, self.path)
                self.writes += 1
                return
            except PermissionError:
                if not _WINDOWS:
                    return  # a read-only folder: a lasting error, never one that stops the send
                # Windows: a reader has the file open, or it is still being replaced.
                if attempt + 1 < attempts:
                    time.sleep(_WINDOWS_PAUSE_SECONDS * (attempt + 1))
                else:
                    self._next_write = now  # not written: the next datagram writes it
            except OSError:
                return  # a full disk or a read-only folder must never stop the send either


# Reading ----------------------------------------------------------------------------------


def read_sends(root: Path, now: datetime | None = None) -> list[dict[str, Any]]:
    """The status files of the sends that run now, oldest first; stale files are removed.

    A file is stale when its process does not exist any more, or when it says ``ended``
    and is older than a few seconds (the process could not remove it, and its pid may
    have been given to another process since).
    """
    folder = sending_folder(root)
    if not folder.is_dir():
        return []
    moment = now or datetime.now(timezone.utc)
    found = []
    for path in folder.glob("*.json"):
        state = read_status(path)
        try:
            pid = int(state["pid"]) if state is not None else -1
        except (ValueError, KeyError, TypeError):
            pid = -1
        if state is None or pid < 0:
            continue  # being written for the first time, removed just now, or not ours: left alone
        if not process_alive(pid) or (state.get("ended") and _age(state, moment) > STALE_ENDED_SECONDS):
            try:
                path.unlink(missing_ok=True)
                path.with_name(f"{path.stem}.tmp").unlink(missing_ok=True)
            except OSError:
                pass  # Windows: open elsewhere for a moment; the next reader removes it
            continue
        found.append(state)
    return sorted(found, key=lambda state: (str(state.get("started") or ""), state["pid"]))


def read_status(path: Path) -> dict[str, Any] | None:
    """The state in one status file, or None when it cannot be read now (removed, not a
    JSON object). On Windows the file cannot be opened for a moment while the send
    replaces or removes it (``PermissionError``): read again a few times."""
    for attempt in range(_READ_ATTEMPTS):
        try:
            state = json.loads(path.read_text(encoding="utf-8"))
        except PermissionError:
            if not _WINDOWS:
                return None
            if attempt + 1 < _READ_ATTEMPTS:
                time.sleep(_WINDOWS_PAUSE_SECONDS * (attempt + 1))
            continue
        except (OSError, ValueError):
            return None
        return state if isinstance(state, dict) else None
    return None


def _age(state: dict[str, Any], now: datetime) -> float:
    try:
        return (now - datetime.fromisoformat(str(state["updated"]))).total_seconds()
    except (KeyError, ValueError, TypeError):
        return float("inf")

