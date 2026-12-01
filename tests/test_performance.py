"""Performance at a reference traffic of 200 messages per second.

Thresholds are deliberately far below the capacity measured during
development (see scripts/benchmark.py) so that slower machines still pass;
they only require headroom over the expected traffic.
"""

from __future__ import annotations

import threading
import time
from collections.abc import Callable
from pathlib import Path

import pytest

import udp_test_sender
from benchmark import (
    MAX_PAYLOAD_SIZE,
    MIN_PAYLOAD_SIZE,
    TARGET_RATE,
    measure_processing,
    measure_recording,
    measure_render,
    realistic_payloads,
)
from conftest import PROJECT_ROOT, make_run, wait_until
from sirr.run.app import MonitorApp
from sirr.protocols.library import DataFolder

pytestmark = pytest.mark.performance

WriteConfig = Callable[..., Path]
REQUIRED_HEADROOM = 3.0


def test_payloads_cover_the_expected_size_range() -> None:
    sizes = [len(payload) for payload in realistic_payloads(300)]
    assert MIN_PAYLOAD_SIZE <= min(sizes) < 600
    assert 1300 < max(sizes) <= MAX_PAYLOAD_SIZE


def test_sustained_expected_traffic_with_recording_and_rules(
    prepared: DataFolder, write_rules: Callable[..., Path]
) -> None:
    write_rules((PROJECT_ROOT / "rules.example.ini").read_text(encoding="utf-8"))
    run = make_run(prepared)
    app = MonitorApp.create(run)
    payloads = realistic_payloads(1000)  # five seconds at 200 msg/s
    depths: list[int] = []
    sampling = threading.Event()

    def sample_queue_depth() -> None:
        while not sampling.wait(0.01):
            depths.append(app.receiver._packets.qsize())

    sampler = threading.Thread(target=sample_queue_depth)
    app.start()
    sampler.start()
    try:
        host, port = app.receiver.address
        started = time.monotonic()
        assert udp_test_sender.send(host, port, iter(payloads), TARGET_RATE, 0) == len(payloads)
        elapsed = time.monotonic() - started
        assert wait_until(lambda: app.state.snapshot().decoded_count == len(payloads), 30)
    finally:
        sampling.set()
        sampler.join()
        assert app.stop()

    snapshot = app.state.snapshot()
    assert 4.5 < elapsed < 6.0
    assert snapshot.received_count == snapshot.decoded_count == len(payloads)
    assert snapshot.dropped_packet_count == snapshot.parse_error_count == 0
    assert snapshot.recording is not None
    assert snapshot.recording.written_count == len(payloads)
    assert snapshot.recording.dropped_count == snapshot.recording.failed_count == 0
    # The worker keeps up: datagrams never pile up in the processing queue.
    assert max(depths) <= 20


def test_processing_capacity_has_headroom() -> None:
    measurement = measure_processing(realistic_payloads(300))
    assert measurement.rate >= REQUIRED_HEADROOM * TARGET_RATE, str(measurement)


def test_recording_capacity_has_headroom(tmp_path: Path) -> None:
    measurement = measure_recording(realistic_payloads(300), tmp_path)
    assert measurement.rate >= REQUIRED_HEADROOM * TARGET_RATE, str(measurement)


def test_rendering_fits_the_refresh_interval() -> None:
    measurement = measure_render(realistic_payloads(50), frames=10)
    milliseconds_per_frame = 1000 / measurement.rate
    assert milliseconds_per_frame < 100  # the default refresh interval is 250 ms
