"""End-to-end run of the real command with a config in the data folder and synthetic traffic."""

from __future__ import annotations

import json
import queue
import shutil
import signal
import subprocess
import sys
import threading
from collections import Counter
from pathlib import Path

import pytest

from conftest import (
    NESTED_PARSER_PATH,
    NESTED_PATTERN_PATH,
    PROJECT_ROOT,
    SCRIPTS_DIR,
    free_udp_port,
    install_protocol,
    payload_from_hex,
    session_records,
    settings_text,
    subprocess_env,
)
from demo_messages import DEMO_PARSER_PATH
from sirr.protocols.library import DataFolder

pytestmark = [pytest.mark.skipif(sys.platform == "win32", reason="requires POSIX signal delivery"),
              pytest.mark.slow]


class Output:
    """Collects a process's output lines on a thread so that waiting never blocks forever."""

    def __init__(self, stream: object) -> None:
        self.lines: list[str] = []
        self._queue: queue.Queue[str] = queue.Queue()
        threading.Thread(target=self._read, args=(stream,), daemon=True).start()

    def _read(self, stream: object) -> None:
        for line in stream:  # type: ignore[attr-defined]
            self._queue.put(line.rstrip("\n"))

    def wait_for(self, prefix: str, timeout: float = 10.0) -> str:
        while True:
            line = self._queue.get(timeout=timeout)
            self.lines.append(line)
            if line.startswith(prefix):
                return line

    def rest(self) -> list[str]:
        while not self._queue.empty():
            self.lines.append(self._queue.get_nowait())
        return self.lines


def _protocol(data_folder: Path, parser: Path = DEMO_PARSER_PATH) -> list[str]:
    """The arguments of ``sirr run`` for a protocol "e2e" installed from ``parser`` alone
    (no schema) in the test's data folder, listening on 127.0.0.1 with fast NO DATA and,
    for the demo parser, the example rules."""
    data = DataFolder(data_folder)
    data.ensure()
    install_protocol(data_folder, "e2e", parser)
    data.settings_file.write_text(settings_text(network={"bind_ip": "127.0.0.1"},
                                                monitor={"no_data_timeout_seconds": 0.5}), encoding="utf-8")
    if parser == DEMO_PARSER_PATH:
        shutil.copyfile(PROJECT_ROOT / "rules.example.ini", data.rules_path("e2e"))
    return ["e2e"]


def _session(lines: list[str], at: int = -2) -> Path:
    """A session directory printed at the end, before the command to view it: the run's at
    ``-4``, the port's unmatched session at ``-2`` (every port has one)."""
    prefix = "Session: "
    assert lines[at].startswith(prefix), lines[at - 1:]
    assert lines[at + 1] == f'View it: sirr report "{lines[at][len(prefix):]}"'
    session = Path(lines[at][len(prefix):])
    assert session.is_dir()
    return session


def _reasons(session: Path) -> set[str]:
    """The decoding errors named by the reasons of an unmatched session ("e2e: EndOfStreamError
    at byte 9" gives EndOfStreamError)."""
    kinds = set()
    for record in _records(session):
        error = record["error"]
        assert record["decode_status"] == "error" and error["kind"] == "Unmatched"  # type: ignore[index]
        reason = str(error["message"]).rsplit("(e2e: ", 1)[1]  # type: ignore[index]
        kinds.add(reason.split()[0])
    return kinds


def _records(session: Path) -> list[dict[str, object]]:
    return session_records(session)


def _sender(port: int, count: int, *options: str) -> None:
    subprocess.run(
        [sys.executable, str(SCRIPTS_DIR / "udp_test_sender.py"), "--port", str(port),
         "--rate", "1000", "--count", str(count), "--invalid-every", "10", *options],
        check=True, capture_output=True, env=subprocess_env(),
    )


def test_monitor_session_with_synthetic_traffic(data_folder: Path) -> None:
    port = free_udp_port()
    process = subprocess.Popen(
        [sys.executable, "-m", "sirr", "run", *_protocol(data_folder), "--port", str(port)],
        stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, env=subprocess_env(),
    )
    try:
        output = Output(process.stdout)
        output.wait_for("Listening")
        _sender(port, 300)
        output.wait_for(f"e2e@{port}: NO DATA")  # listening continues after NO DATA
        _sender(port, 100)
        output.wait_for(f"e2e@{port}: Receiving data")
        output.wait_for(f"e2e@{port}: NO DATA")
        process.send_signal(signal.SIGINT)
        assert process.wait(timeout=15) == 0
    finally:
        if process.poll() is None:
            process.kill()
            process.wait()
    assert process.stderr is not None
    stderr = process.stderr.read()
    assert "Traceback" not in stderr, stderr
    lines = output.rest()

    assert lines[-5] == "Stopped."
    session, unmatched = _session(lines, -4), _session(lines)
    summary, other = lines[-7], lines[-6]
    # 30 + 10 malformed datagrams (every tenth): the protocol alone on its port does not read
    # them to the end, so they are in the port's unmatched session (D-42).
    # The example rules match the demo fields.
    assert summary.startswith(f"e2e@{port}: received=360 decoded=360 errors=0 dropped=0 socket_errors=0")
    assert "recorded=360 recording_dropped=0 recording_failed=0 recording_errors=0" in summary
    assert other.startswith(f"port-{port}-unmatched: received=40 ") and "recorded=40 " in other
    assert not any("Rules without" in line for line in lines)

    records = _records(session)
    assert len(records) == 360
    assert Counter(record["decode_status"] for record in records) == {"decoded": 360}
    for record in records:
        payload = payload_from_hex(record["payload_hex"])
        assert len(payload) == record["payload_size"]
        assert record["root_type"] == "DemoProtocol"
        assert payload[:2] == b"DM"
    assert len(_records(unmatched)) == 40
    assert _reasons(unmatched) <= {"EndOfStreamError", "ValidationNotEqualError"}


def test_monitor_session_with_nested_bitfield_messages(data_folder: Path) -> None:
    port = free_udp_port()
    process = subprocess.Popen(
        [sys.executable, "-m", "sirr", "run", *_protocol(data_folder, NESTED_PARSER_PATH), "--port", str(port)],
        stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, env=subprocess_env(),
    )
    try:
        output = Output(process.stdout)
        output.wait_for("Listening")
        _sender(port, 200, "--hexpat", str(NESTED_PATTERN_PATH), "--max-count", "2",
                "--seed", "1")
        output.wait_for(f"e2e@{port}: NO DATA")
        process.send_signal(signal.SIGINT)
        assert process.wait(timeout=15) == 0
    finally:
        if process.poll() is None:
            process.kill()
            process.wait()
    assert process.stderr is not None
    stderr = process.stderr.read()
    assert "Traceback" not in stderr, stderr

    # Every tenth datagram is malformed: cut short or with a too large array size. It goes to
    # the port's unmatched session (D-42).
    lines = output.rest()
    assert lines[-7].startswith(f"e2e@{port}: received=180 decoded=180 errors=0 dropped=0")
    assert lines[-6].startswith(f"port-{port}-unmatched: received=20 ")
    records = _records(_session(lines, -4))
    assert Counter(record["decode_status"] for record in records) == {"decoded": 180}
    assert {record["root_type"] for record in records} == {"Root"}
    assert _reasons(_session(lines)) == {"EndOfStreamError"}


def test_no_pcap_features() -> None:
    sources = list((PROJECT_ROOT / "src").rglob("*.py")) + list(SCRIPTS_DIR.glob("*.py"))
    assert sources
    assert not [path for path in sources if "pcap" in path.read_text().lower()]
