"""D-40: a send reports what it sent: ``.sending/<pid>.json`` and ``/api/sends``."""

from __future__ import annotations

import json
import os
import signal
import socket
import subprocess
import sys
import time
import urllib.request
from collections.abc import Iterator
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import pytest

from conftest import send_status_file, subprocess_env, wait_for, wait_until
from sirr.protocols.library import DataFolder
from sirr.report import control
from sirr.report.server import ReportServer
from sirr.run.saved import add_line
from sirr.send import progress as progress_module
from sirr.send.progress import (SENDING_DIRECTORY, WRITE_INTERVAL_SECONDS, SendProgress, read_sends, read_status,
                                status_path)


class FakeClock:
    def __init__(self) -> None:
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now


def _state(path: Path) -> dict[str, Any]:
    return json.loads(path.read_text(encoding="utf-8"))


def _live_state(path: Path) -> dict[str, Any]:
    """The file of a running send, read as the readers do: on Windows the send may be
    replacing it for a moment (PermissionError), or it may be gone; then ``{}``."""
    return read_status(path) or {}


def _dead_pid() -> int:
    process = subprocess.Popen([sys.executable, "-c", "pass"])
    process.wait()  # reaped: no zombie keeps the pid alive
    return process.pid


@pytest.fixture
def receiver() -> Iterator[socket.socket]:
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
        sock.bind(("127.0.0.1", 0))
        sock.settimeout(5)
        yield sock


def _port(sock: socket.socket) -> int:
    return sock.getsockname()[1]


# The status file ---------------------------------------------------------------------------


def test_the_status_file_counts_rate_and_what_is_left(tmp_path: Path) -> None:
    clock = FakeClock()
    progress = SendProgress(tmp_path, "sirr send demo --port 5005 --count 50", clock=clock,
                            wall=lambda: 1_800_000_000.0)
    assert not progress.path.exists()  # nothing before the send starts
    progress.line("127.0.0.1", 5005, 50)
    assert progress.path == tmp_path / SENDING_DIRECTORY / f"{os.getpid()}.json"
    first = _state(progress.path)
    assert first["pid"] == os.getpid() and first["parent"] == os.getppid()
    assert first["command"] == "sirr send demo --port 5005 --count 50"
    assert first["started"] == "2027-01-15T08:00:00+00:00"
    assert (first["sent"], first["count"], first["left"], first["last"], first["ended"], first["exit"]) == \
        (0, 50, 50, None, False, None)
    assert (first["host"], first["port"]) == ("127.0.0.1", 5005) and "saved" not in first
    for _ in range(24):  # 8 a second for 3 s
        clock.now += 0.125
        progress.sent()
    state = _state(progress.path)
    assert 20 <= state["sent"] <= 24 and state["left"] == 50 - state["sent"]
    assert state["rate"] == pytest.approx(8.0, abs=0.1)  # the last 2 s, as the terminal computes it
    assert state["last"] == datetime.fromtimestamp(1_800_000_000.0 + state["sent"] * 0.125, timezone.utc) \
        .isoformat(timespec="milliseconds")
    assert progress.writes <= 1 + 3 / WRITE_INTERVAL_SECONDS + 1  # the first, then at most 2 a second
    progress.finish(0)
    assert not progress.path.exists() and not list((tmp_path / SENDING_DIRECTORY).iterdir())


def test_a_send_without_a_count_has_no_target(tmp_path: Path) -> None:
    progress = SendProgress(tmp_path, "sirr send demo --port 5005")
    progress.line("127.0.0.1", 5005, 0)
    progress.sent()
    state = _state(progress.path)
    assert (state["count"], state["left"]) == (None, None)
    progress.finish(0)
    SendProgress(tmp_path, "never started").finish(1)  # no file was written: nothing to do


def test_a_saved_send_has_one_file_with_each_line(tmp_path: Path) -> None:
    clock = FakeClock()
    progress = SendProgress(tmp_path, "sirr send --saved bench", saved="bench", clock=clock)
    # The lines send at the same time; each has its own counts and rate.
    first = progress.line("127.0.0.1", 5005, 100, 1, "sirr send demo --port 5005 --count 100")
    second = progress.line("203.0.113.7", 5006, 50, 2, "sirr send demo --port 5006 --count 50 --host 203.0.113.7")
    assert (first, second) == (0, 1)
    for tick in range(24):  # 3 s: line 1 at 8/s, line 2 at 4/s
        clock.now += 0.125
        progress.sent(first)
        if tick % 2:
            progress.sent(second)
    state = _state(progress.path)
    one, two = state["saved"]["lines"]
    assert state["saved"]["name"] == "bench" and "line" not in state["saved"]  # no line "now": all of them
    assert (state["host"], state["port"]) == (None, None)  # each line has its own target
    assert (one["line"], one["command"], one["host"], one["port"], one["count"], one["state"]) == \
        (1, "sirr send demo --port 5005 --count 100", "127.0.0.1", 5005, 100, "sending")
    assert (two["line"], two["host"], two["port"], two["count"], two["state"]) == (2, "203.0.113.7", 5006, 50, "sending")
    assert one["sent"] > two["sent"] > 0 and one["left"] == 100 - one["sent"] and two["left"] == 50 - two["sent"]
    assert (state["sent"], state["count"], state["left"]) == \
        (one["sent"] + two["sent"], 150, one["left"] + two["left"])  # the totals are the sums
    assert one["rate"] == pytest.approx(8.0, abs=0.2) and two["rate"] == pytest.approx(4.0, abs=0.2)
    assert state["rate"] == pytest.approx(one["rate"] + two["rate"], abs=0.02)
    progress.line_ended(second)  # line 2 sent its count: its rate is 0, the other line goes on
    state = _state(progress.path)
    assert state["saved"]["lines"][1]["state"] == "ended" and state["saved"]["lines"][1]["rate"] == 0
    assert state["rate"] == pytest.approx(state["saved"]["lines"][0]["rate"], abs=0.02)
    third = progress.line("no.such.host", 5007, 0, 3, "sirr send demo --port 5007 --host no.such.host")
    progress.line_ended(third, "cannot send to no.such.host:5007: not known")
    state = _state(progress.path)
    assert (state["count"], state["left"]) == (None, None)  # a line without a count: no total target
    assert state["saved"]["lines"][2] == {
        "line": 3, "command": "sirr send demo --port 5007 --host no.such.host", "host": "no.such.host", "port": 5007,
        "count": None, "sent": 0, "rate": 0, "left": None, "state": "failed",
        "error": "cannot send to no.such.host:5007: not known"}
    progress.finish(1)
    assert not progress.path.exists()


def test_writing_is_at_most_twice_a_second_and_costs_little(tmp_path: Path) -> None:
    progress = SendProgress(tmp_path, "sirr send demo --port 5005")
    progress.line("127.0.0.1", 5005, 0)
    started = time.perf_counter()
    calls = 0
    while time.perf_counter() - started < 1.2:
        for _ in range(1000):
            progress.sent()
        calls += 1000
    took = time.perf_counter() - started
    assert 2 <= progress.writes <= 1 + took / WRITE_INTERVAL_SECONDS + 1  # it writes, but not often
    assert 0 < _state(progress.path)["sent"] <= calls
    assert took / calls < 20e-6  # a datagram's share: far below the time of a sendto
    progress.finish(0)


def test_stale_files_are_ignored_and_removed(tmp_path: Path) -> None:
    folder = tmp_path / SENDING_DIRECTORY
    folder.mkdir()
    dead = _dead_pid()
    status_path(tmp_path, dead).write_text(json.dumps({"pid": dead, "command": "sirr send x", "sent": 3}))
    (folder / f"{dead}.tmp").write_text("{")
    old = (datetime.now(timezone.utc) - timedelta(seconds=60)).isoformat()
    # A file that says ended and is old: its process could not remove it, its pid may be another's now.
    (folder / "1.json").write_text(json.dumps({"pid": os.getpid(), "command": "sirr send y", "ended": True,
                                               "updated": old}))
    (folder / "2.json").write_text("{half a fi")  # being written by another version: left alone
    live = SendProgress(tmp_path, "sirr send demo --port 5005")
    live.line("127.0.0.1", 5005, 0)
    assert [state["command"] for state in read_sends(tmp_path)] == ["sirr send demo --port 5005"]
    assert sorted(path.name for path in folder.iterdir()) == sorted(["2.json", f"{os.getpid()}.json"])
    live.finish(0)
    assert read_sends(tmp_path / "nothing") == []


# The command ------------------------------------------------------------------------------


def _start_send(*words: str) -> subprocess.Popen[bytes]:
    # UTF-8 out, as the test decodes it (on Windows the child would use the code page)
    return subprocess.Popen([sys.executable, "-m", "sirr", "send", *words], stdout=subprocess.PIPE,
                            stderr=subprocess.STDOUT, env={**subprocess_env(), "PYTHONIOENCODING": "utf-8"})


def test_sirr_send_writes_its_file_and_removes_it_at_the_end(data_folder: Path, receiver: socket.socket) -> None:
    DataFolder(data_folder).ensure()
    process = _start_send("demo", "--port", str(_port(receiver)), "--count", "30", "--rate", "20")
    path = send_status_file(data_folder, process.pid)
    try:
        seen: dict[str, Any] = {}
        assert wait_until(lambda: seen.update(_live_state(path)) or seen.get("sent", 0) >= 5, timeout=60)
        state = seen
        assert state["command"] == f"sirr send demo --port {_port(receiver)} --count 30 --rate 20"
        assert state["count"] == 30 and state["left"] == 30 - state["sent"] and state["ended"] is False
        assert state["rate"] > 0 and state["last"] is not None
        output = process.communicate(timeout=60)[0].decode()
    finally:
        process.kill()
    assert process.returncode == 0 and not path.exists()
    # The terminal output is as before: no progress lines.
    assert output.splitlines()[-1] == "Sent 30 datagrams." and "rate" not in output


@pytest.mark.skipif(sys.platform == "win32", reason="Windows ends a send with taskkill, without a signal")
def test_a_terminated_send_ends_as_ctrl_c_does(data_folder: Path, receiver: socket.socket) -> None:
    DataFolder(data_folder).ensure()
    process = _start_send("demo", "--port", str(_port(receiver)), "--rate", "50")
    path = send_status_file(data_folder, process.pid)
    try:
        assert wait_until(lambda: _live_state(path).get("sent", 0) >= 3, timeout=60)
        process.send_signal(signal.SIGTERM)
        output = process.communicate(timeout=60)[0].decode()
    finally:
        process.kill()
    assert process.returncode == 0 and not path.exists()
    assert output.splitlines()[-1].startswith("Sent ")


def test_a_saved_send_reports_each_line(data_folder: Path, receiver: socket.socket) -> None:
    data = DataFolder(data_folder)
    data.ensure()
    port = str(_port(receiver))
    add_line(data, "bench", "send", ["demo", "--port", port, "--count", "2", "--rate", "100"])
    add_line(data, "bench", "send", ["demo", "--port", port, "--count", "40", "--rate", "20"])
    process = _start_send("--saved", "bench")
    path = send_status_file(data_folder, process.pid)

    seen: dict[str, Any] = {}

    def line_one_ended() -> bool:
        seen.clear()
        seen.update(_live_state(path))
        lines = seen.get("saved", {}).get("lines", [])
        return len(lines) == 2 and lines[0]["state"] == "ended" and lines[1]["sent"] >= 2

    try:
        assert wait_until(line_one_ended, timeout=60)
        state = seen
        assert state["command"] == "sirr send --saved bench" and state["count"] == 42
        lines = state["saved"]["lines"]
        assert [(line["line"], line["count"]) for line in lines] == [(1, 2), (2, 40)] and lines[0]["sent"] == 2
        assert lines[1]["state"] == "sending"  # the lines send at the same time
        assert state["sent"] == 2 + lines[1]["sent"] and state["left"] == 42 - state["sent"]
        process.communicate(timeout=60)
    finally:
        process.kill()
    assert process.returncode == 0 and not path.exists()


class _RefusedFor:
    """Windows on any system: the first ``times`` calls of ``call`` raise PermissionError, as
    Windows does while another process has the file open or is replacing it."""

    def __init__(self, call: Any, times: int) -> None:
        self.call, self.left, self.refused = call, times, 0

    def __call__(self, *args: Any, **kwargs: Any) -> Any:
        if self.left > 0:
            self.left -= 1
            self.refused += 1
            raise PermissionError(13, "Permission denied")
        return self.call(*args, **kwargs)

    def __get__(self, instance: Any, owner: Any = None) -> Any:  # as a method of Path
        return self if instance is None else (lambda *args, **kwargs: self(instance, *args, **kwargs))


def test_a_refused_replace_never_stops_the_send_and_the_state_is_written(
        tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(progress_module, "_WINDOWS", True)
    monkeypatch.setattr(progress_module, "_WINDOWS_PAUSE_SECONDS", 0.0)
    clock = FakeClock()
    progress = SendProgress(tmp_path, "sirr send --saved bench", saved="bench", clock=clock, wall=lambda: 0.0)
    replace = _RefusedFor(os.replace, 2)
    monkeypatch.setattr(progress_module.os, "replace", replace)
    first = progress.line("127.0.0.1", 5005, 2, number=1)  # refused twice, then written
    assert replace.refused == 2 and _state(progress.path)["saved"]["lines"][0]["state"] == "sending"
    second = progress.line("127.0.0.1", 5006, 10, number=2)
    # A periodic write that is refused: no sleep, no error; the next datagram writes it.
    replace.left = 1
    clock.now += 1
    progress.sent(first)
    assert _state(progress.path)["sent"] == 0
    progress.sent(first)
    assert _state(progress.path)["sent"] == 2
    # A line's end is written although Windows refuses it a few times.
    replace.left = 3
    progress.line_ended(first)
    assert _state(progress.path)["saved"]["lines"][0]["state"] == "ended"
    # Refused every time: the send goes on, the state is written at the next datagram.
    replace.left = 100
    progress.line_ended(second, error="no route")
    assert _state(progress.path)["saved"]["lines"][1]["state"] == "sending"
    replace.left = 0
    clock.now += 1
    progress.sent(second)
    assert _state(progress.path)["saved"]["lines"][1]["state"] == "failed"
    # The end, and the removal while a reader holds the file for a moment.
    monkeypatch.setattr(Path, "unlink", _RefusedFor(Path.unlink, 2))
    progress.finish(0)
    assert not progress.path.exists()


def test_readers_read_again_while_windows_refuses_the_file(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(progress_module, "_WINDOWS", True)
    monkeypatch.setattr(progress_module, "_WINDOWS_PAUSE_SECONDS", 0.0)
    progress = SendProgress(tmp_path, "sirr send demo", pid=os.getpid())
    progress.line("127.0.0.1", 5005, 3)
    read_text = _RefusedFor(Path.read_text, 2)
    monkeypatch.setattr(Path, "read_text", read_text)
    assert [state["pid"] for state in read_sends(tmp_path)] == [os.getpid()] and read_text.refused == 2
    read_text.left = 100  # refused for longer than a moment: not readable now, no error
    assert read_sends(tmp_path) == [] and read_status(progress.path) is None
    read_text.left = 0
    assert read_status(progress.path)["sent"] == 0
    assert read_status(tmp_path / "missing.json") is None


def test_elsewhere_a_permission_error_is_not_waited_for(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(progress_module, "_WINDOWS", False)
    progress = SendProgress(tmp_path, "sirr send demo")
    replace = _RefusedFor(os.replace, 100)
    monkeypatch.setattr(progress_module.os, "replace", replace)
    progress.line("127.0.0.1", 5005, 3)  # a read-only folder: tried once, no error
    assert replace.refused == 1 and not progress.path.exists()


# /api/sends --------------------------------------------------------------------------------


def _get(report: ReportServer, name: str) -> Any:
    with urllib.request.urlopen(f"http://127.0.0.1:{report.port}/api/{name}?token={report.token}",
                                timeout=30) as response:
        return json.loads(response.read())


def _post(report: ReportServer, name: str, body: dict[str, Any]) -> Any:
    request = urllib.request.Request(f"http://127.0.0.1:{report.port}/api/{name}?token={report.token}",
                                     data=json.dumps(body).encode("utf-8"), method="POST",
                                     headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(request, timeout=40) as response:
        return json.loads(response.read())


def test_api_sends_carries_the_progress_and_lists_a_terminals_send(
        prepared: DataFolder, receiver: socket.socket, monkeypatch: pytest.MonkeyPatch) -> None:
    # The server's children import this source tree, as the terminal's send does.
    monkeypatch.setenv("PYTHONPATH", subprocess_env()["PYTHONPATH"])
    prepared.recordings.mkdir(exist_ok=True)
    report = ReportServer(prepared.recordings)
    report.start()
    port = _port(receiver)
    terminal = None
    try:
        started = _post(report, "send", {"protocol": "demo", "port": port, "rate": 20, "count": 1000})

        def mine() -> dict[str, Any]:
            return next((send for send in _get(report, "sends")["sends"] if send["pid"] == started["pid"]), {})

        # one read per poll: the answer checked is the answer kept (the send rewrites its file)
        send = wait_for(mine, lambda found: found.get("sent", 0) >= 3, 60)
        assert send is not None, mine()
        assert send["command"] == started["command"] and send["started_here"] is True and send["log"]
        assert send["count"] == 1000 and send["left"] == 1000 - send["sent"] and send["port"] == port
        assert {"rate", "last", "started", "ended", "exit"} <= set(send)

        terminal = _start_send("demo", "--port", str(port), "--rate", "20")
        # The send's own pid: in a Windows virtual environment terminal.pid is a launcher's.
        terminal_pid = int(send_status_file(prepared.root, terminal.pid).stem)
        sends = wait_for(lambda: _get(report, "sends")["sends"],
                         lambda found: any(s["pid"] == terminal_pid for s in found), 60)
        assert sends is not None, _get(report, "sends")
        assert [s["pid"] for s in sends] == [started["pid"], terminal_pid]  # the server's first, no duplicate
        other = sends[1]
        assert other["started_here"] is False and other["command"] == f"sirr send demo --port {port} --rate 20"
        assert other["count"] is None and other["left"] is None and "log" not in other

        # A terminal's send is ended by its pid as well; its file goes and so does its line.
        assert _post(report, "send-stop", {"pid": terminal_pid})["message"] == "asked the send to end"
        terminal.communicate(timeout=60)
        assert wait_until(lambda: [s["pid"] for s in _get(report, "sends")["sends"]] == [started["pid"]], timeout=60)
        _post(report, "send-stop", {"pid": started["pid"]})
        assert wait_until(lambda: _get(report, "sends")["sends"] == [], timeout=60)
        assert wait_until(lambda: not list((prepared.root / SENDING_DIRECTORY).glob("*.json")), timeout=60)
    finally:
        if terminal is not None:
            terminal.kill()
        report.stop()


def test_sends_status_without_a_data_folder_lists_the_servers_sends_only(tmp_path: Path) -> None:
    progress = SendProgress(tmp_path, "sirr send demo --port 5005")
    progress.line("127.0.0.1", 5005, 0)
    assert control.sends_status(None) == []
    assert [s["started_here"] for s in control.sends_status(DataFolder(tmp_path))] == [False]
    progress.finish(0)
