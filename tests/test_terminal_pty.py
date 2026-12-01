"""End-to-end test of the full-screen monitor on a pseudo-terminal (POSIX only)."""

from __future__ import annotations

import os
import re
import signal
import subprocess
import sys
import time
from collections.abc import Callable, Iterator
from datetime import datetime, timezone
from pathlib import Path

import pytest

import udp_test_sender
from conftest import PLAIN_PROTOCOL, PROJECT_ROOT, free_udp_port, install_protocol, subprocess_env
from demo_messages import DEMO_PARSER_PATH, build_message
from sirr.recording import DATAGRAMS_DROPPED, SessionWriter, SessionReader

if sys.platform == "win32":
    pytest.skip("pseudo-terminals require POSIX", allow_module_level=True)

import fcntl
import pty
import select
import struct
import termios

WriteSettings = Callable[..., Path]

_ANSI_ESCAPE = re.compile(rb"\x1b\[[0-9;?]*[A-Za-z]")


class PtyProcess:
    def __init__(self, args: list[str]) -> None:
        self.master, self.slave = pty.openpty()
        fcntl.ioctl(self.slave, termios.TIOCSWINSZ, struct.pack("HHHH", 40, 120, 0, 0))
        self.process = subprocess.Popen(
            args,
            stdin=self.slave,
            stdout=self.slave,
            stderr=self.slave,
            env={**subprocess_env(), "TERM": "xterm-256color"},
        )
        self.output = b""

    @property
    def text(self) -> bytes:
        """Output without ANSI control sequences."""
        return _ANSI_ESCAPE.sub(b"", self.output)

    def read_until(self, marker: bytes, timeout: float = 10.0) -> bool:
        deadline = time.monotonic() + timeout
        while marker not in self.text and time.monotonic() < deadline:
            readable, _, _ = select.select([self.master], [], [], 0.05)
            if readable:
                try:
                    self.output += os.read(self.master, 65536)
                except OSError:
                    break
        return marker in self.text

    def read_until_match(self, pattern: bytes, timeout: float = 10.0) -> bool:
        """Wait until the output without control sequences matches ``pattern``."""
        deadline = time.monotonic() + timeout
        while re.search(pattern, self.text) is None and time.monotonic() < deadline:
            self.read_until(b"\x00never\x00", timeout=0.05)
        return re.search(pattern, self.text) is not None

    def write(self, data: bytes) -> None:
        os.write(self.master, data)

    def wait(self, timeout: float = 10.0) -> int:
        deadline = time.monotonic() + timeout
        while self.process.poll() is None and time.monotonic() < deadline:
            self.read_until(b"\x00never\x00", timeout=0.1)
        self.read_until(b"\x00never\x00", timeout=0.2)
        return self.process.wait(timeout=1)

    def hang_up(self) -> None:
        """Make the terminal vanish like a closed window: no reader, writes fail."""
        os.close(self.master)
        self.master = -1

    def close(self) -> None:
        if self.process.poll() is None:
            self.process.kill()
            self.process.wait()
        if self.master != -1:
            os.close(self.master)
        os.close(self.slave)


@pytest.fixture
def monitor(write_settings: WriteSettings) -> Iterator[tuple[PtyProcess, int]]:
    port = free_udp_port()
    write_settings(monitor={"refresh_rate_hz": 10})
    process = PtyProcess([sys.executable, "-m", "sirr", "run", PLAIN_PROTOCOL, "--port", str(port)])
    try:
        yield process, port
    finally:
        process.close()


# The demo protocol with its schema: an ID check (the magic "DM"). Since D-42
# a datagram that a protocol without one does not read whole is in the port's unmatched
# session; with the ID check, a cut demo message stays a decoding error of the run (D-17).
CHECKED = "demo"
DEMO_SCHEMA_PATH = PROJECT_ROOT / "schemas" / "demo" / "demo_protocol.ksy"
CUT = build_message(sequence=1)[:12]  # the magic is right, the rest is cut off


@pytest.fixture
def checked_monitor(write_settings: WriteSettings, data_folder: Path) -> Iterator[tuple[PtyProcess, int]]:
    install_protocol(data_folder, CHECKED, DEMO_PARSER_PATH, DEMO_SCHEMA_PATH)
    port = free_udp_port()
    write_settings(monitor={"refresh_rate_hz": 10})
    process = PtyProcess([sys.executable, "-m", "sirr", "run", CHECKED, "--port", str(port)])
    try:
        yield process, port
    finally:
        process.close()


def test_full_screen_monitor_quits_with_q(checked_monitor: tuple[PtyProcess, int]) -> None:
    terminal, port = checked_monitor
    canonical_before = termios.tcgetattr(terminal.slave)[3] & termios.ICANON
    assert terminal.read_until(b"Waiting for the first decoded message")
    assert b"\x1b[?1049h" in terminal.output  # alternate screen

    payloads = [build_message(sequence=1), CUT, build_message(sequence=2)]
    udp_test_sender.send("127.0.0.1", port, iter(payloads), rate=1000, count=0)
    assert terminal.read_until(b"telemetry (1)")
    assert terminal.read_until(b"Errors 1")

    terminal.write(b"\x1b[B\x1b[Bq")
    assert terminal.read_until(b"Keep this session (3 messages, ")  # the empty unmatched one is removed
    terminal.write(b"\n")  # Enter: keep it
    assert terminal.wait() == 0
    assert b"\x1b[?1049l" in terminal.output  # alternate screen left
    assert b"received=3 decoded=2 errors=1" in terminal.text
    assert b"Stopped." in terminal.text
    assert b"Traceback" not in terminal.text
    assert termios.tcgetattr(terminal.slave)[3] & termios.ICANON == canonical_before


def test_tab_keys_move_the_cursor_between_nodes(monitor: tuple[PtyProcess, int]) -> None:
    terminal, port = monitor
    assert terminal.read_until(b"Waiting for the first decoded message")
    udp_test_sender.send("127.0.0.1", port, iter([build_message()]), rate=1000, count=0)
    assert terminal.read_until(b"telemetry (1)")

    cursor = "›".encode()
    terminal.output = b""
    terminal.write(b"\t\t")  # from header: status, then samples
    assert terminal.read_until_match(cursor + rb" +" + "▾".encode() + rb" samples")
    terminal.output = b""
    terminal.write(b"\x1b[Z")  # Shift+Tab: back to status
    assert terminal.read_until_match(cursor + rb" +status ")

    terminal.write(b"q")
    assert terminal.read_until(b"Keep this session")
    terminal.write(b"\n")
    assert terminal.wait() == 0


def test_s_saves_the_session_and_a_shows_its_anomalies(
    checked_monitor: tuple[PtyProcess, int], data_folder: Path
) -> None:
    terminal, port = checked_monitor
    assert terminal.read_until(b"Waiting for the first decoded message")
    payloads = [build_message(sequence=1), CUT, build_message(sequence=2)]
    udp_test_sender.send("127.0.0.1", port, iter(payloads), rate=1000, count=0)
    assert terminal.read_until(b"Errors 1")

    terminal.output = b""
    terminal.write(b"s")
    assert terminal.read_until(b"0 warned, 1 errors, 0 dropped")
    assert terminal.read_until(b"Received 0")  # the live view of the new session
    terminal.output = b""
    terminal.write(b"a")
    assert terminal.read_until(b"ANOMALIES")
    assert terminal.read_until(b"Anomaly 1 of 1")
    assert terminal.read_until(b"Decoding error EndOfStreamError")
    terminal.output = b""
    terminal.write(b"s")  # ignored here: no second switch
    terminal.write(b"q")  # back to the live view of the new session
    assert terminal.read_until(b"Received 0")
    udp_test_sender.send("127.0.0.1", port, iter([build_message(sequence=3)]), rate=1000,
                         count=0)
    assert terminal.read_until(b"Received 1")
    terminal.write(b"q")
    assert terminal.read_until(b"Keep this session (1 message, ")
    terminal.write(b"y\n")
    assert terminal.wait() == 0

    sessions = sorted(path for path in (data_folder / "recordings" / f"{CHECKED}@{port}").iterdir()
                      if path.is_dir() and not path.name.startswith("."))
    assert len(sessions) == 2
    assert [len(SessionReader(session)) for session in sessions] == [3, 1]


def test_r_discards_the_session_after_y(monitor: tuple[PtyProcess, int], data_folder: Path) -> None:
    terminal, port = monitor
    assert terminal.read_until(b"Waiting for the first decoded message")
    udp_test_sender.send("127.0.0.1", port, iter([build_message(sequence=1)]), rate=1000, count=0)
    assert terminal.read_until(b"Received 1")
    terminal.output = b""
    terminal.write(b"r")
    # D-42: the port's unmatched session is a second run, discarded together.
    assert terminal.read_until(f"Discard these 2 sessions ({PLAIN_PROTOCOL}@{port} 1, "
                               f"port-{port}-unmatched 0 messages)? y/N".encode())
    terminal.write(b"n")  # anything but y keeps it
    assert terminal.read_until(b"Not discarded")
    terminal.write(b"r")
    terminal.write(b"y")
    assert terminal.read_until(b"Discarded: moved to the trash")
    assert terminal.read_until(b"Received 0")
    terminal.write(b"q")
    terminal.wait()

    # D-39: the data folder's trash, as sirr session delete does
    run = f"{PLAIN_PROTOCOL}@{port}"
    config = data_folder / "recordings" / run
    assert not (config / ".trash").exists()
    (trashed,) = (data_folder / ".trash").iterdir()
    (session,) = (trashed / "recordings" / run).iterdir()
    assert trashed.name.endswith(f"-{run}-{session.name}") and len(SessionReader(session)) == 1


def test_a_session_not_kept_goes_to_the_trash(monitor: tuple[PtyProcess, int], data_folder: Path) -> None:
    terminal, port = monitor
    assert terminal.read_until(b"Waiting for the first decoded message")
    udp_test_sender.send("127.0.0.1", port, iter([build_message(sequence=1)]), rate=1000, count=0)
    assert terminal.read_until(b"Received 1")
    terminal.write(b"q")
    assert terminal.read_until(b"Keep this session (1 message, ")
    assert terminal.read_until(b"n moves it to the trash [Y/n]")
    terminal.write(b"n\n")
    assert terminal.wait() == 0
    run = f"{PLAIN_PROTOCOL}@{port}"
    config = data_folder / "recordings" / run
    assert [p.name for p in config.iterdir() if p.is_dir()] == []
    (trashed,) = (data_folder / ".trash").iterdir()
    (session,) = (trashed / "recordings" / run).iterdir()
    assert len(SessionReader(session)) == 1
    assert f"moved to the trash, {trashed}".encode() in terminal.text


def test_a_session_without_messages_is_removed_without_a_question(
    monitor: tuple[PtyProcess, int], data_folder: Path
) -> None:
    terminal, port = monitor
    assert terminal.read_until(b"Waiting for the first decoded message")
    terminal.write(b"q")
    assert terminal.wait() == 0
    assert b"the session had no messages; it was removed" in terminal.text
    assert b"Keep this session" not in terminal.text
    config = data_folder / "recordings" / f"{PLAIN_PROTOCOL}@{port}"
    assert not [p for p in config.iterdir() if p.is_dir()]


def test_two_runs_in_one_terminal(write_settings: WriteSettings, data_folder: Path) -> None:
    """``sirr run meter --port A,B``: 1-9 choose the run shown, r and q act on both (0.10.0, D-20)."""
    install_protocol(data_folder, "meter", DEMO_PARSER_PATH)
    write_settings(monitor={"refresh_rate_hz": 10})
    ports = sorted((free_udp_port(), free_udp_port()))
    names = [f"meter@{port}" for port in ports]
    terminal = PtyProcess([sys.executable, "-m", "sirr", "run", "meter", "--port", f"{ports[0]},{ports[1]}"])
    try:
        assert terminal.read_until(f" 1 {names[0]} ".encode()) and terminal.read_until(f" 2 {names[1]} ".encode())
        assert terminal.read_until(f"127.0.0.1:{ports[0]}".encode())
        udp_test_sender.send("127.0.0.1", ports[0], iter([build_message(sequence=1)]), rate=1000, count=0)
        udp_test_sender.send("127.0.0.1", ports[1], iter([build_message(sequence=n) for n in range(3)]),
                             rate=1000, count=0)
        assert terminal.read_until(b"Received 1")
        terminal.output = b""
        terminal.write(b"2")
        assert terminal.read_until(f"127.0.0.1:{ports[1]}".encode())
        assert terminal.read_until(b"Received 3")
        terminal.write(b"q")
        assert terminal.read_until(f"Keep these 2 sessions ({names[0]}: 1 message, {names[1]}: 3 messages; ".encode())
        terminal.write(b"\n")
        assert terminal.wait() == 0
        assert f"{names[0]}: received=1 ".encode() in terminal.text and f"{names[1]}: received=3 ".encode() in terminal.text
        assert b"Traceback" not in terminal.text
    finally:
        terminal.close()
    for name, count in zip(names, (1, 3), strict=True):
        (session,) = [p for p in (data_folder / "recordings" / name).iterdir() if p.is_dir()]
        assert len(SessionReader(session)) == count


def test_review_command_shows_a_session_until_q(tmp_path: Path) -> None:
    writer = SessionWriter(tmp_path / "records", 10**6, 10)
    writer.start()
    writer.note_event(DATAGRAMS_DROPPED, datetime.now(timezone.utc))
    assert writer.stop()
    terminal = PtyProcess([sys.executable, "-m", "sirr", "review",
                           str(writer.session_directory)])
    try:
        assert terminal.read_until(b"REVIEW")
        assert terminal.read_until(b"1 datagram dropped")
        terminal.write(b"q")
        assert terminal.wait() == 0
        assert b"Traceback" not in terminal.text
    finally:
        terminal.close()


@pytest.mark.parametrize("signum", [signal.SIGINT, signal.SIGTERM], ids=["SIGINT", "SIGTERM"])
def test_full_screen_monitor_stops_on_signal(
    monitor: tuple[PtyProcess, int], signum: signal.Signals
) -> None:
    terminal, _ = monitor
    assert terminal.read_until(b"Waiting for the first decoded message")
    terminal.process.send_signal(signum)
    assert terminal.wait() == 0
    assert b"\x1b[?1049l" in terminal.output  # alternate screen left
    assert b"Stopped." in terminal.text
    assert b"Traceback" not in terminal.text
    assert termios.tcgetattr(terminal.slave)[3] & termios.ICANON


def test_hang_up_shuts_down_cleanly(monitor: tuple[PtyProcess, int]) -> None:
    terminal, port = monitor
    assert terminal.read_until(b"Waiting for the first decoded message")
    udp_test_sender.send("127.0.0.1", port, iter([build_message()]), rate=1000, count=0)
    assert terminal.read_until(b"telemetry (1)")

    terminal.hang_up()
    terminal.process.send_signal(signal.SIGHUP)
    # Exit code 0 means the shutdown path finished; a write error on the
    # vanished terminal would end the process with a traceback instead.
    assert terminal.process.wait(timeout=10) == 0


def test_vanished_terminal_without_sighup_shuts_down_cleanly(
    monitor: tuple[PtyProcess, int],
) -> None:
    terminal, _ = monitor
    assert terminal.read_until(b"Waiting for the first decoded message")
    terminal.hang_up()  # the next screen refresh fails to write
    assert terminal.process.wait(timeout=10) == 0
