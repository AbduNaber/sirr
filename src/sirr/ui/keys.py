"""Non-blocking keyboard input for the terminal monitor (POSIX and Windows)."""

from __future__ import annotations

import os
import queue
import sys
import threading
from enum import Enum
from types import TracebackType


class Key(Enum):
    UP = "up"
    DOWN = "down"
    PAGE_UP = "page_up"
    PAGE_DOWN = "page_down"
    HOME = "home"
    END = "end"
    TOGGLE = "toggle"
    NEXT_NODE = "next_node"  # next expandable node: array or structure
    PREVIOUS_NODE = "previous_node"
    NEXT_CHANGE = "next_change"  # .: next highlighted (changed) field
    PREVIOUS_CHANGE = "previous_change"  # ,
    NEXT_ANOMALY = "next_anomaly"  # n: next anomaly (in the anomaly view; free in the live view)
    PREVIOUS_ANOMALY = "previous_anomaly"  # N
    EXPAND_ALL = "expand_all"
    SWITCH_SESSION = "switch_session"  # s: New session, that is end and keep the session, start the next one
    RESET_SESSION = "reset_session"  # r: discard the session (after y), start the next one
    SAVED_ANOMALIES = "saved_anomalies"  # a: open and close the anomalies of the session ended last with s
    YES = "yes"  # y: the answer to a question
    OPEN_VIEWER = "open_viewer"  # open the recording viewer for the session shown
    COLLAPSE_ALL = "collapse_all"
    QUIT = "quit"
    # Show the Nth run of a `sirr run a b c` (1 to 9).
    CONFIG_1 = "config_1"
    CONFIG_2 = "config_2"
    CONFIG_3 = "config_3"
    CONFIG_4 = "config_4"
    CONFIG_5 = "config_5"
    CONFIG_6 = "config_6"
    CONFIG_7 = "config_7"
    CONFIG_8 = "config_8"
    CONFIG_9 = "config_9"
    NEXT_CONFIG = "next_config"  # 0: the next run, after the last the first (any number of runs, D-42)
    # Not a key: the terminal is gone (end of input or read error on it).
    TERMINAL_CLOSED = "terminal_closed"


_CHARACTER_KEYS = {
    "k": Key.UP,
    "j": Key.DOWN,
    " ": Key.TOGGLE,
    "\r": Key.TOGGLE,
    "\n": Key.TOGGLE,
    "\t": Key.NEXT_NODE,
    # One table of keys (docs/KEYS.md, D-38 point 7): n and N are the anomalies everywhere.
    "n": Key.NEXT_ANOMALY,
    "N": Key.PREVIOUS_ANOMALY,
    ".": Key.NEXT_CHANGE,
    ",": Key.PREVIOUS_CHANGE,
    "e": Key.EXPAND_ALL,
    "c": Key.COLLAPSE_ALL,
    "s": Key.SWITCH_SESSION,
    "r": Key.RESET_SESSION,
    "a": Key.SAVED_ANOMALIES,
    "y": Key.YES,
    "o": Key.OPEN_VIEWER,
    "q": Key.QUIT,
    "Q": Key.QUIT,
    **{str(number): Key[f"CONFIG_{number}"] for number in range(1, 10)},
    "0": Key.NEXT_CONFIG,
}

CONFIG_KEYS = tuple(Key[f"CONFIG_{number}"] for number in range(1, 10))

_ESCAPE_SEQUENCES = {
    "\x1b[A": Key.UP,
    "\x1bOA": Key.UP,
    "\x1b[B": Key.DOWN,
    "\x1bOB": Key.DOWN,
    "\x1b[5~": Key.PAGE_UP,
    "\x1b[6~": Key.PAGE_DOWN,
    "\x1b[H": Key.HOME,
    "\x1bOH": Key.HOME,
    "\x1b[1~": Key.HOME,
    "\x1b[7~": Key.HOME,
    "\x1b[F": Key.END,
    "\x1bOF": Key.END,
    "\x1b[4~": Key.END,
    "\x1b[8~": Key.END,
    "\x1b[Z": Key.PREVIOUS_NODE,  # Shift+Tab
}

# Second character of Windows console extended keys (after "\x00" or "\xe0").
_WINDOWS_EXTENDED_KEYS = {
    "H": Key.UP,
    "P": Key.DOWN,
    "I": Key.PAGE_UP,
    "Q": Key.PAGE_DOWN,
    "G": Key.HOME,
    "O": Key.END,
    "\x0f": Key.PREVIOUS_NODE,  # Shift+Tab
}


def parse_posix_input(data: str) -> list[Key]:
    """Translate terminal input, including escape sequences, into keys."""
    keys: list[Key] = []
    index = 0
    while index < len(data):
        if data[index] == "\x1b":
            for sequence, key in _ESCAPE_SEQUENCES.items():
                if data.startswith(sequence, index):
                    keys.append(key)
                    index += len(sequence)
                    break
            else:
                index += 1  # unknown sequence or bare Escape: skip it
            continue
        key = _CHARACTER_KEYS.get(data[index])
        if key is not None:
            keys.append(key)
        index += 1
    return keys


def parse_windows_key(first: str, second: str | None = None) -> Key | None:
    if first in ("\x00", "\xe0"):
        return _WINDOWS_EXTENDED_KEYS.get(second or "")
    return _CHARACTER_KEYS.get(first)


class KeyReader:
    """Reads keys on a background thread while the context is active.

    Entering the context returns the queue that receives the keys. On POSIX
    the terminal is switched to cbreak mode, which keeps Ctrl+C generating
    SIGINT, and restored on exit.
    """

    def __init__(self, poll_interval: float = 0.05) -> None:
        self.keys: queue.Queue[Key] = queue.Queue()
        self._poll_interval = poll_interval
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._restore_terminal: list[object] | None = None

    def __enter__(self) -> queue.Queue[Key]:
        if sys.platform == "win32":
            target = self._read_windows
        else:
            import termios
            import tty

            fd = sys.stdin.fileno()
            self._restore_terminal = termios.tcgetattr(fd)
            tty.setcbreak(fd)
            target = self._read_posix
        self._thread = threading.Thread(target=target, name="key-reader", daemon=True)
        self._thread.start()
        return self.keys

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        traceback: TracebackType | None,
    ) -> None:
        self._stop.set()
        if self._thread is not None:
            self._thread.join(1.0)
        if self._restore_terminal is not None:
            import termios

            try:
                termios.tcsetattr(sys.stdin.fileno(), termios.TCSADRAIN, self._restore_terminal)
            except (termios.error, OSError):
                pass  # the terminal is gone (hang-up); nothing left to restore

    def _read_posix(self) -> None:
        import select

        fd = sys.stdin.fileno()
        while not self._stop.is_set():
            readable, _, _ = select.select([fd], [], [], self._poll_interval)
            if not readable:
                continue
            try:
                data = os.read(fd, 64)
            except OSError:
                data = b""
            if not data:
                # In cbreak mode Ctrl+D is an ordinary byte, so end of input means the
                # terminal is gone. On Linux, writing to it still succeeds silently.
                self.keys.put(Key.TERMINAL_CLOSED)
                return
            for key in parse_posix_input(data.decode(errors="ignore")):
                self.keys.put(key)

    def _read_windows(self) -> None:
        import msvcrt

        while not self._stop.is_set():
            if not msvcrt.kbhit():  # type: ignore[attr-defined]
                self._stop.wait(self._poll_interval)
                continue
            first = msvcrt.getwch()  # type: ignore[attr-defined]
            second = msvcrt.getwch() if first in ("\x00", "\xe0") else None  # type: ignore[attr-defined]
            key = parse_windows_key(first, second)
            if key is not None:
                self.keys.put(key)
