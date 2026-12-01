"""Overload, queue overflow and shutdown behavior of the complete application."""

from __future__ import annotations

import json
import re
import signal
import subprocess
import sys
import threading
import time
from collections.abc import Callable
from pathlib import Path

import pytest

import udp_test_sender
from conftest import PLAIN_PROTOCOL, free_udp_port, make_run, subprocess_env, wait_until
from sirr.recording import SessionReader
from demo_messages import build_message
from sirr.run.app import MonitorApp
from sirr.core import MonitorSnapshot, ProcessingResult
from sirr.protocols.library import DataFolder

# Floods of datagrams, and real `sirr` processes stopped under load.
pytestmark = pytest.mark.slow

WriteSettings = Callable[..., Path]


def _app(prepared: DataFolder, **settings: object) -> MonitorApp:
    return MonitorApp.create(make_run(prepared, **settings))


def _send(app: MonitorApp, payloads: list[bytes], rate: float = 5000) -> None:
    host, port = app.receiver.address
    assert udp_test_sender.send(host, port, iter(payloads), rate, 0) == len(payloads)


def _consistent(snapshot: MonitorSnapshot) -> bool:
    accounted = snapshot.decoded_count + snapshot.parse_error_count + snapshot.dropped_packet_count
    return snapshot.received_count == accounted


def test_processing_queue_overflow_is_counted_and_recovers(prepared: DataFolder) -> None:
    app = _app(prepared, queue_capacity=8)
    app.receiver.start()  # the worker is not running yet: the queue fills up
    try:
        _send(app, [build_message(sequence=n) for n in range(50)])
        assert wait_until(lambda: app.state.snapshot().received_count == 50, 60)
        assert app.receiver._packets.qsize() == 8  # bounded
        assert app.state.snapshot().dropped_packet_count == 42

        app.worker.start()
        assert wait_until(lambda: app.state.snapshot().decoded_count == 8, 60)
        # No more than the queue holds: a slow worker (a loaded machine) cannot drop any.
        _send(app, [build_message(sequence=n) for n in range(8)])
        assert wait_until(lambda: app.state.snapshot().decoded_count == 16, 60)
    finally:
        assert app.stop()
    snapshot = app.state.snapshot()
    assert snapshot.received_count == 58 and snapshot.dropped_packet_count == 42
    assert _consistent(snapshot)


def test_recording_overflow_does_not_affect_reception(
    prepared: DataFolder, tmp_path: Path
) -> None:
    app = _app(prepared, recording_queue_capacity=4)
    assert app.writer is not None
    release = threading.Event()
    blocked = threading.Event()
    write = app.writer._write

    def slow_disk(result: ProcessingResult) -> None:
        blocked.set()
        release.wait()
        write(result)

    app.writer._write = slow_disk  # type: ignore[method-assign]
    app.start()
    try:
        _send(app, [build_message(sequence=n) for n in range(100)])
        assert blocked.wait(30)
        # Reception and decoding continue at full speed while the disk is stuck.
        assert wait_until(lambda: app.state.snapshot().decoded_count == 100, 60)
        recording = app.state.snapshot().recording
        # 4 queued, plus the batch the writer took before the disk got stuck: at least the
        # record being written, more if others had arrived by then.
        assert recording is not None and 0 < recording.dropped_count <= 95
        accepted = 100 - recording.dropped_count
    finally:
        release.set()
        assert app.stop()
    recording = app.state.snapshot().recording
    assert recording is not None
    assert recording.written_count == accepted
    assert recording.written_count + recording.dropped_count == 100


def test_counters_stay_consistent_under_a_flood(prepared: DataFolder) -> None:
    app = _app(prepared, queue_capacity=64)
    payloads = [build_message(sequence=n) if n % 7 else b"broken" for n in range(20_000)]
    depths: list[int] = []
    app.start()
    try:
        sender = threading.Thread(target=_send, args=(app, payloads, 1_000_000))
        sender.start()
        while sender.is_alive():
            depths.append(app.receiver._packets.qsize())
            time.sleep(0.001)
        sender.join()
        assert wait_until(lambda: _consistent(app.state.snapshot()), 60)
    finally:
        assert app.stop()
    snapshot = app.state.snapshot()
    assert _consistent(snapshot)
    assert snapshot.received_count > 0 and snapshot.parse_error_count > 0
    assert max(depths) <= 64  # memory stays bounded however fast datagrams arrive


_SUMMARY = re.compile(
    r"received=(\d+) decoded=(\d+) errors=(\d+) dropped=(\d+) .*"
    r"recorded=(\d+) recording_dropped=(\d+) recording_failed=(\d+)"
)


@pytest.mark.skipif(sys.platform == "win32", reason="requires POSIX signal delivery")
def test_shutdown_under_load_records_every_accepted_datagram(
    prepared: DataFolder
) -> None:
    port = free_udp_port()
    process = subprocess.Popen(
        [sys.executable, "-m", "sirr", "run", PLAIN_PROTOCOL, "--port", str(port)],
        stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, env=subprocess_env(),
    )
    stop_sending = threading.Event()

    def flood() -> None:
        payloads = udp_test_sender.demo_payloads(invalid_every=9)
        while not stop_sending.is_set():
            try:
                udp_test_sender.send("127.0.0.1", port, payloads, rate=20_000, count=200)
            except OSError:
                pass  # some systems report the closed port after the monitor stopped

    try:
        assert process.stdout is not None
        for line in process.stdout:
            if line.startswith("Listening"):
                break
        sender = threading.Thread(target=flood)
        sender.start()
        time.sleep(1.0)
        process.send_signal(signal.SIGTERM)  # while datagrams are still arriving
        stdout, stderr = process.communicate(timeout=60)
    finally:
        stop_sending.set()
        if process.poll() is None:
            process.kill()
            process.wait()
    sender.join()

    assert process.returncode == 0, stderr
    assert "Traceback" not in stderr
    # The last summary of the run and of the port's unmatched session, which holds the invalid
    # datagrams (D-42): the plain protocol has no ID check.
    counts = {}
    for name in (f"{PLAIN_PROTOCOL}@{port}", f"port-{port}-unmatched"):
        line = [line for line in stdout.splitlines() if line.startswith(f"{name}: received=")][-1]
        match = _SUMMARY.search(line)
        assert match, stdout[-500:]
        received, decoded, errors, dropped, recorded, recording_dropped, failed = map(
            int, match.groups()
        )
        assert received == decoded + errors + dropped
        # Every accepted datagram was handed to recording and either written or counted.
        assert recorded + recording_dropped + failed == decoded + errors
        counts[name] = received, errors, recorded
    received, errors, recorded = counts[f"{PLAIN_PROTOCOL}@{port}"]
    other_received, other_errors, _ = counts[f"port-{port}-unmatched"]
    assert received > 1000 and errors == 0 and other_received > 0 and other_errors > 0
    readers = [SessionReader(session) for session in (prepared.recordings / f"{PLAIN_PROTOCOL}@{port}").iterdir()
               if session.is_dir()]
    assert sum(len(reader) for reader in readers) == recorded
    last = readers[-1]
    assert all(last.frame(n)[1] is not None for n in range(max(0, len(last) - 50), len(last)))
