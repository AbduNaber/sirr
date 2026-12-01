from __future__ import annotations

import io
import threading
from datetime import datetime, timezone

from conftest import make_snapshot
from sirr.core import MonitorState
from sirr.decoding import TechnicalError
from sirr.ui import PlainPresenter, StatusPrinter

_snapshot = make_snapshot


class TestStatusPrinter:
    def setup_method(self) -> None:
        self.now = 0.0
        self.out = io.StringIO()
        self.printer = StatusPrinter(self.out, min_interval=1.0, clock=lambda: self.now)

    def lines(self) -> list[str]:
        return self.out.getvalue().splitlines()

    def test_nothing_is_printed_without_traffic(self) -> None:
        self.printer.update(_snapshot())
        assert self.lines() == []

    def test_counters_are_rate_limited(self) -> None:
        timestamp = datetime(2026, 1, 1, 12, 0, 1, 500000, tzinfo=timezone.utc)
        self.printer.update(
            _snapshot(
                received_count=1,
                decoded_count=1,
                last_packet_timestamp=timestamp,
                last_packet_source=("203.0.113.1", 9000),
            )
        )
        self.now = 0.5
        self.printer.update(_snapshot(received_count=2, decoded_count=2))
        self.now = 1.0
        self.printer.update(_snapshot(received_count=3, decoded_count=3))

        assert self.lines() == [
            "received=1 decoded=1 errors=0 dropped=0 socket_errors=0 rate=0.0/s warnings=0"
            " last=12:00:01.500000 from 203.0.113.1:9000",
            "received=3 decoded=3 errors=0 dropped=0 socket_errors=0 rate=0.0/s warnings=0",
        ]

    def test_no_data_transitions_are_immediate(self) -> None:
        self.printer.update(_snapshot(no_data=True))
        self.printer.update(_snapshot(no_data=True))
        self.printer.update(_snapshot(no_data=False))
        assert self.lines() == ["NO DATA", "Receiving data"]

    def test_new_errors_are_described_once(self) -> None:
        error = TechnicalError(kind="EndOfStreamError", message="requested 4 bytes")
        self.printer.update(_snapshot(received_count=1, parse_error_count=1, latest_error=error))
        self.now = 2.0
        self.printer.update(_snapshot(received_count=2, parse_error_count=1, latest_error=error))
        assert self.lines()[0].endswith("| last error: EndOfStreamError: requested 4 bytes")
        assert "last error" not in self.lines()[1]

    def test_forced_update_always_prints_counters(self) -> None:
        self.printer.update(_snapshot(), force=True)
        assert self.lines() == [
            "received=0 decoded=0 errors=0 dropped=0 socket_errors=0 rate=0.0/s warnings=0"
        ]


def test_counters_include_rate() -> None:
    out = io.StringIO()
    StatusPrinter(out).update(_snapshot(received_count=5, current_rate=12.345), force=True)
    assert out.getvalue().strip().endswith("rate=12.3/s warnings=0")


def test_plain_presenter_refreshes_until_stopped() -> None:
    out = io.StringIO()
    state = MonitorState(no_data_timeout=60)
    stop = threading.Event()
    timer = threading.Timer(0.2, stop.set)
    timer.start()
    PlainPresenter(out).run(state, stop, interval=0.01)
    timer.join()
    PlainPresenter(out).finish(state.snapshot())
    assert out.getvalue().splitlines()[-1].startswith("received=0 decoded=0")


def test_recording_counters_and_errors_are_printed() -> None:
    from sirr.core import FieldWarning, RecordingStatus

    out = io.StringIO()
    printer = StatusPrinter(out, min_interval=0)
    printer.update(
        _snapshot(
            received_count=3,
            warned_message_count=1,
            latest_warnings=(FieldWarning(("a",), "1: expected 2"),),
            recording=RecordingStatus(written_count=3, error_count=1, latest_error="OSError: full"),
        )
    )
    line = out.getvalue().strip()
    assert (
        "warnings=1 recorded=3 recording_dropped=0 recording_failed=0 recording_errors=1"
        " removed=0"
    ) in line
    assert "| warning: a: 1: expected 2" in line
    assert "| recording error: OSError: full" in line


def test_recording_progress_alone_triggers_a_line() -> None:
    from sirr.core import RecordingStatus

    out = io.StringIO()
    printer = StatusPrinter(out, min_interval=0)
    printer.update(_snapshot(received_count=1, recording=RecordingStatus(written_count=0)))
    printer.update(_snapshot(received_count=1, recording=RecordingStatus(written_count=1)))
    assert len(out.getvalue().splitlines()) == 2


def test_unmatched_rules_are_reported_when_they_change() -> None:
    out = io.StringIO()
    printer = StatusPrinter(out, min_interval=1000)
    printer.update(_snapshot(unmatched_rules=("a.b", "c[*]")))
    printer.update(_snapshot(unmatched_rules=("a.b", "c[*]")))
    printer.update(_snapshot(unmatched_rules=("a.b",)))
    printer.update(_snapshot(unmatched_rules=()))
    assert out.getvalue().splitlines() == [
        "Rules without a matching field in any message so far: a.b, c[*]",
        "Rules without a matching field in any message so far: a.b",
        "All rules have matched a field",
    ]


def test_several_configs_print_their_name_first() -> None:
    from conftest import make_snapshot

    out = io.StringIO()
    PlainPresenter(out, names=["meter", "status"]).finish_many(
        [make_snapshot(received_count=4), make_snapshot(received_count=1)])
    lines = out.getvalue().splitlines()
    assert lines[0].startswith("meter: received=4 ") and lines[1].startswith("status: received=1 ")
