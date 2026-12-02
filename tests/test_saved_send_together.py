"""``sirr send --saved NAME`` starts all its lines at the same time, as
``sirr run --saved`` does; one process, one status file, one Stop."""

from __future__ import annotations

import json
import signal
import socket
import subprocess
import sys
import threading
import time
import urllib.request
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

import pytest

from conftest import send_status_file, subprocess_env, wait_for, wait_until
from sirr.cli import EXIT_CONFIG_ERROR, EXIT_OK, main
from sirr.protocols.library import DataFolder
from sirr.report.server import ReportServer
from sirr.run.saved import add_line
from sirr.send.progress import SENDING_DIRECTORY

# A host that fails at once on every platform, without a name lookup: a broadcast without
# SO_BROADCAST is refused by sendto (EACCES; WSAEACCES on Windows).
FAILING_HOST = "255.255.255.255"


class Receiver:
    """A UDP socket on a free port that keeps the arrival time of every datagram."""

    def __init__(self) -> None:
        self.sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        self.sock.bind(("127.0.0.1", 0))
        self.sock.settimeout(0.2)
        self.port = self.sock.getsockname()[1]
        self.times: list[float] = []
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._receive, daemon=True)
        self._thread.start()

    def _receive(self) -> None:
        while not self._stop.is_set():
            try:
                self.sock.recv(65536)
            except (socket.timeout, OSError):
                continue
            self.times.append(time.perf_counter())  # a fine clock: the spacing is checked to 0.15 s

    def close(self) -> None:
        self._stop.set()
        self._thread.join(2)
        self.sock.close()


@pytest.fixture
def receivers() -> Iterator[list[Receiver]]:
    made = [Receiver() for _ in range(3)]
    yield made
    for receiver in made:
        receiver.close()


def _state(path: Path) -> dict[str, Any]:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def _lines(path: Path) -> list[dict[str, Any]]:
    return _state(path).get("saved", {}).get("lines", [])


def _state_when(path: Path, wanted: Callable[[list[dict[str, Any]]], bool], timeout: float) -> dict[str, Any]:
    """The first state read whose lines are ``wanted``; each poll reads the file once (on
    Windows a second read can meet the file while the send replaces it)."""
    found: list[dict[str, Any]] = []

    def check() -> bool:
        state = _state(path)
        lines = state.get("saved", {}).get("lines", [])
        if lines and wanted(lines):
            found.append(state)
            return True
        return False

    assert wait_until(check, timeout=timeout), _state(path)
    return found[0]


def _start(*words: str) -> subprocess.Popen[str]:
    # The child writes UTF-8 and the test reads UTF-8 (on Windows both would use the code page).
    env = {**subprocess_env(), "PYTHONIOENCODING": "utf-8"}
    return subprocess.Popen([sys.executable, "-m", "sirr", "send", *words], stdout=subprocess.PIPE,
                            stderr=subprocess.PIPE, text=True, encoding="utf-8", env=env)


def test_two_lines_with_counts_send_at_the_same_time(
        prepared: DataFolder, receivers: list[Receiver], capsys: pytest.CaptureFixture[str]) -> None:
    one, two, _ = receivers
    add_line(prepared, "bench", "send", ["demo", "--port", str(one.port), "--count", "20", "--rate", "20"])
    add_line(prepared, "bench", "send", ["demo_with_rule", "--port", str(two.port), "--count", "30", "--rate", "20"])
    started = time.perf_counter()
    assert main(["send", "--saved", "bench"]) == EXIT_OK
    took = time.perf_counter() - started
    assert wait_until(lambda: (len(one.times), len(two.times)) == (20, 30), timeout=30)
    # Both start before either ends, and the time is that of the longer line (1.5 s), not the sum (2.5 s).
    assert max(one.times[0], two.times[0]) < min(one.times[-1], two.times[-1])
    assert abs(one.times[0] - two.times[0]) < 0.3
    assert 1.3 < took < 2.2
    # Each line keeps its own pace: 20 a second.
    assert (one.times[-1] - one.times[0]) == pytest.approx(19 / 20, abs=0.15)
    assert (two.times[-1] - two.times[0]) == pytest.approx(29 / 20, abs=0.15)
    out = capsys.readouterr().out.splitlines()
    assert out[0] == "Saved send bench: 2 lines of saved/bench.send, all at the same time."
    assert out[1] == f"Line 1: sirr send demo --port {one.port} --count 20 --rate 20 (no active rules: random values)"
    assert out[2].startswith(f"Line 2: sirr send demo_with_rule --port {two.port} --count 30 --rate 20, following ")
    assert out[3] == "Press Ctrl+C to stop."
    assert out[-2:] == ["Line 1: sent 20 datagrams.", "Line 2: sent 30 datagrams."]  # one total per line
    assert not list((prepared.root / SENDING_DIRECTORY).glob("*.json"))


@pytest.mark.skipif(sys.platform == "win32", reason="no SIGINT/SIGTERM to a child process on Windows")
@pytest.mark.parametrize("stop", [signal.SIGINT, signal.SIGTERM], ids=["ctrl-c", "sigterm"])
def test_a_line_without_a_count_sends_on_until_ctrl_c_ends_all(
        prepared: DataFolder, receivers: list[Receiver], stop: signal.Signals) -> None:
    one, two, three = receivers
    add_line(prepared, "bench", "send", ["demo", "--port", str(one.port), "--count", "5", "--rate", "50"])
    add_line(prepared, "bench", "send", ["demo", "--port", str(two.port), "--rate", "50"])
    add_line(prepared, "bench", "send", ["demo", "--port", str(three.port), "--rate", "20"])
    process = _start("--saved", "bench")
    path = send_status_file(prepared.root, process.pid)
    try:
        # Line 1 ends with its count; lines 2 and 3 go on, so the send goes on.
        state = _state_when(path, lambda lines: [line["state"] for line in lines] == ["ended", "sending", "sending"]
                            and lines[1]["sent"] >= 10 and lines[2]["sent"] >= 4, timeout=60)
        assert (state["count"], state["left"]) == (None, None)  # a line without a count: no total target
        assert state["ended"] is False and process.poll() is None
        process.send_signal(stop)
        out, err = process.communicate(timeout=60)
    finally:
        process.kill()
    assert process.returncode == EXIT_OK, err
    assert not path.exists() and err == ""
    lines = out.splitlines()
    assert "Line 1: sent 5 datagrams." in lines
    totals = {line.split(":")[0]: int(line.split()[3]) for line in lines if line.startswith("Line ") and " sent " in line}
    assert set(totals) == {"Line 1", "Line 2", "Line 3"} and totals["Line 2"] >= 10 and totals["Line 3"] >= 4
    assert wait_until(lambda: (len(one.times), len(two.times), len(three.times)) ==
                      (5, totals["Line 2"], totals["Line 3"]), timeout=30)


def test_a_failing_line_does_not_stop_the_others(
        prepared: DataFolder, receivers: list[Receiver], capsys: pytest.CaptureFixture[str]) -> None:
    one, _, three = receivers
    add_line(prepared, "bench", "send", ["demo", "--port", str(one.port), "--count", "10", "--rate", "50"])
    add_line(prepared, "bench", "send", ["demo", "--port", "5005", "--host", FAILING_HOST, "--count", "10"])
    add_line(prepared, "bench", "send", ["demo", "--port", str(three.port), "--count", "15", "--rate", "50"])
    assert main(["send", "--saved", "bench"]) == EXIT_CONFIG_ERROR  # a line failed
    assert wait_until(lambda: (len(one.times), len(three.times)) == (10, 15), timeout=30)
    captured = capsys.readouterr()
    assert f"sirr: saved/bench.send line 2: cannot send to {FAILING_HOST}:5005: " in captured.err
    assert captured.out.splitlines()[-3:] == [
        "Line 1: sent 10 datagrams.", "Line 2: nothing was sent; it failed.", "Line 3: sent 15 datagrams."]


def test_a_single_send_reports_a_target_it_cannot_send_to(prepared: DataFolder,
                                                           capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["send", "demo", "--port", "5005", "--host", FAILING_HOST, "--count", "1"]) == EXIT_CONFIG_ERROR
    assert f"sirr: cannot send to {FAILING_HOST}:5005: " in capsys.readouterr().err  # not a traceback


def test_the_status_file_has_each_line_and_the_sums(prepared: DataFolder, receivers: list[Receiver]) -> None:
    one, two, _ = receivers
    add_line(prepared, "bench", "send", ["demo", "--port", str(one.port), "--count", "400", "--rate", "40"])
    add_line(prepared, "bench", "send", ["demo", "--port", str(two.port), "--count", "200", "--rate", "20"])
    process = _start("--saved", "bench")
    path = send_status_file(prepared.root, process.pid)

    def at_their_rates(lines: list[dict[str, Any]]) -> bool:
        # The rate is that of the last 2 s: both lines have sent for more than that. A busy
        # machine can stop the process for a moment, and the send makes up for it after
        # (at the same absolute times): a state of one moment may be below the rate, so
        # wait for one at both rates (10 s of sending).
        return (len(lines) == 2 and lines[1]["sent"] >= 55 and lines[1]["state"] == "sending"
                and lines[0]["rate"] == pytest.approx(40, rel=0.15) and lines[1]["rate"] == pytest.approx(20, rel=0.15))

    try:
        state = _state_when(path, at_their_rates, timeout=60)
        first, second = state["saved"]["lines"]
        assert state["command"] == "sirr send --saved bench" and state["saved"]["name"] == "bench"
        assert (state["host"], state["port"]) == (None, None)  # each line has its own target
        assert (first["line"], first["host"], first["port"], first["count"], first["state"]) == \
            (1, "127.0.0.1", one.port, 400, "sending")
        assert (second["line"], second["port"], second["count"], second["state"]) == (2, two.port, 200, "sending")
        assert first["command"] == f"sirr send demo --port {one.port} --count 400 --rate 40"
        assert state["rate"] == pytest.approx(first["rate"] + second["rate"], abs=0.02)
        assert state["sent"] == first["sent"] + second["sent"] and state["count"] == 600
        assert state["left"] == first["left"] + second["left"] == 600 - state["sent"]
        assert first["left"] == 400 - first["sent"] and second["left"] == 200 - second["sent"]
        assert first["sent"] > second["sent"]  # 40 a second against 20: the same start
        out, err = process.communicate(timeout=60)
    finally:
        process.kill()
    assert process.returncode == EXIT_OK, err
    assert out.splitlines()[-2:] == ["Line 1: sent 400 datagrams.", "Line 2: sent 200 datagrams."]
    assert not path.exists()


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


def test_api_sends_gives_each_line_and_one_stop_ends_all(
        prepared: DataFolder, receivers: list[Receiver], monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("PYTHONPATH", subprocess_env()["PYTHONPATH"])
    one, two, _ = receivers
    add_line(prepared, "bench", "send", ["demo", "--port", str(one.port), "--rate", "20"])
    add_line(prepared, "bench", "send", ["demo", "--port", str(two.port), "--count", "1000", "--rate", "20"])
    prepared.recordings.mkdir(exist_ok=True)
    report = ReportServer(prepared.recordings)
    report.start()
    try:
        started = _post(report, "send", {"saved": "bench"})
        assert started["command"] == "sirr send --saved bench"

        def mine() -> dict[str, Any]:
            return next((send for send in _get(report, "sends")["sends"] if send["pid"] == started["pid"]), {})

        def both_send(send: dict[str, Any]) -> bool:
            lines = send.get("saved", {}).get("lines", [])
            return len(lines) == 2 and all(line["sent"] >= 3 for line in lines)

        # one read per poll: the answer checked is the answer kept (the send rewrites its file)
        send = wait_for(mine, both_send, 60)
        assert send is not None, mine()
        assert send["started_here"] is True and send["log"]
        assert {"started", "host", "port", "sent", "rate", "count", "left", "last", "ended", "exit", "saved"} <= set(send)
        assert (send["host"], send["port"], send["count"], send["left"]) == (None, None, None, None)
        assert send["saved"]["name"] == "bench"
        assert [(line["line"], line["port"], line["count"], line["state"]) for line in send["saved"]["lines"]] == \
            [(1, one.port, None, "sending"), (2, two.port, 1000, "sending")]
        assert set(send["saved"]["lines"][0]) == {"line", "command", "host", "port", "count", "sent", "rate", "left",
                                                  "state"}
        # One Stop (one process) ends all lines.
        _post(report, "send-stop", {"pid": started["pid"]})
        assert wait_until(lambda: _get(report, "sends")["sends"] == [], timeout=60)
        assert wait_until(lambda: not list((prepared.root / SENDING_DIRECTORY).glob("*.json")), timeout=60)
        log = Path(started["log"]).read_text(encoding="utf-8")
        if sys.platform != "win32":  # taskkill /F gives no chance to print the totals
            assert "Line 1: sent " in log and "Line 2: sent " in log
    finally:
        report.stop()
