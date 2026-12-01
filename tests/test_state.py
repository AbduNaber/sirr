from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path

from sirr.core import DecodeStatus, MonitorState, ProcessingResult
from sirr.decoding import NormalizedStruct, TechnicalError
from sirr.network import RawPacket


class FakeClock:
    def __init__(self) -> None:
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now


def _packet(port: int = 40000) -> RawPacket:
    return RawPacket(b"\x00", datetime(2026, 1, 2, 3, 4, 5, tzinfo=timezone.utc), "203.0.113.1", port)


def _decoded(packet: RawPacket, value: int) -> ProcessingResult:
    message = NormalizedStruct(type_name="Root", fields={"value": value})
    return ProcessingResult(packet, DecodeStatus.DECODED, normalized_message=message)


def _failed(packet: RawPacket, kind: str) -> ProcessingResult:
    error = TechnicalError(kind=kind, message="bad")
    return ProcessingResult(packet, DecodeStatus.ERROR, technical_error=error)


def test_initial_snapshot() -> None:
    snapshot = MonitorState(no_data_timeout=5, clock=FakeClock()).snapshot()
    assert snapshot.received_count == snapshot.decoded_count == snapshot.parse_error_count == 0
    assert snapshot.dropped_packet_count == snapshot.socket_error_count == 0
    assert snapshot.last_packet_timestamp is None
    assert snapshot.last_packet_source is None
    assert snapshot.latest_message is None
    assert snapshot.latest_error is None
    assert snapshot.no_data is False


def test_counters_and_latest_values() -> None:
    state = MonitorState(no_data_timeout=5, clock=FakeClock())
    first, second, third = _packet(1), _packet(2), _packet(3)
    for packet in (first, second, third):
        state.record_received(packet)
    state.record_dropped(third)
    state.record_socket_error(ConnectionResetError())
    state.record_result(_decoded(first, 1))
    state.record_result(_failed(second, "EndOfStreamError"))

    snapshot = state.snapshot()
    assert snapshot.received_count == 3
    assert snapshot.decoded_count == 1
    assert snapshot.parse_error_count == 1
    assert snapshot.dropped_packet_count == 1
    assert snapshot.socket_error_count == 1
    assert snapshot.last_packet_source == ("203.0.113.1", 3)
    assert snapshot.last_packet_timestamp == third.timestamp
    assert snapshot.latest_error is not None and snapshot.latest_error.kind == "EndOfStreamError"


def test_decode_error_keeps_last_successful_message() -> None:
    state = MonitorState(no_data_timeout=5, clock=FakeClock())
    state.record_result(_decoded(_packet(), 1))
    state.record_result(_failed(_packet(), "ValidationNotEqualError"))
    latest = state.snapshot().latest_message
    assert latest is not None and latest.fields == {"value": 1}


def test_partial_message_is_shown_until_the_next_decoded_one() -> None:
    state = MonitorState(no_data_timeout=5, clock=FakeClock())
    state.record_result(_decoded(_packet(), 1))
    partial = NormalizedStruct(type_name="Root", fields={"value": 2})
    error = TechnicalError("EndOfStreamError", "bad", field_path="rest")
    state.record_result(
        ProcessingResult(_packet(), DecodeStatus.ERROR, technical_error=error,
                         partial_message=partial)
    )
    snapshot = state.snapshot()
    assert snapshot.latest_message is partial and snapshot.latest_message_partial
    assert snapshot.decoded_count == 1 and snapshot.parse_error_count == 1

    state.record_result(_decoded(_packet(), 1))
    state.refresh()
    snapshot = state.snapshot()
    assert snapshot.latest_message is not None and snapshot.latest_message.fields == {"value": 1}
    assert not snapshot.latest_message_partial
    assert snapshot.highlighted_fields == frozenset()  # compared with the decoded one only


def test_no_data_after_timeout_from_start() -> None:
    clock = FakeClock()
    state = MonitorState(no_data_timeout=2.0, clock=clock)
    clock.now += 1.9
    assert state.snapshot().no_data is False
    clock.now += 0.1
    assert state.snapshot().no_data is True


def test_no_data_clears_on_reception_and_keeps_latest_message() -> None:
    clock = FakeClock()
    state = MonitorState(no_data_timeout=2.0, clock=clock)
    packet = _packet()
    state.record_received(packet)
    state.record_result(_decoded(packet, 7))

    clock.now += 3
    snapshot = state.snapshot()
    assert snapshot.no_data is True
    assert snapshot.latest_message is not None and snapshot.latest_message.fields == {"value": 7}

    state.record_received(_packet())
    assert state.snapshot().no_data is False
    clock.now += 1.5
    assert state.snapshot().no_data is False


def test_dropped_packets_still_count_as_activity() -> None:
    clock = FakeClock()
    state = MonitorState(no_data_timeout=1.0, clock=clock)
    clock.now += 0.9
    packet = _packet()
    state.record_received(packet)
    state.record_dropped(packet)
    clock.now += 0.9
    assert state.snapshot().no_data is False


def test_snapshot_does_not_advance_highlights() -> None:
    state = MonitorState(no_data_timeout=5, clock=FakeClock())
    state.record_result(_decoded(_packet(), 1))
    state.record_result(_decoded(_packet(), 2))
    assert state.snapshot().highlighted_fields == frozenset()
    assert state.refresh().highlighted_fields == {("value",)}
    for _ in range(5):
        assert state.snapshot().highlighted_fields == {("value",)}


def test_highlights_expire_after_four_stable_refreshes() -> None:
    state = MonitorState(no_data_timeout=5, clock=FakeClock())
    state.record_result(_decoded(_packet(), 1))
    state.record_result(_decoded(_packet(), 2))
    assert state.refresh().highlighted_fields == {("value",)}
    for _ in range(3):
        assert state.refresh().highlighted_fields == {("value",)}
    assert state.refresh().highlighted_fields == frozenset()


def test_changes_between_refreshes_are_accumulated() -> None:
    state = MonitorState(no_data_timeout=5, clock=FakeClock())
    state.record_result(_decoded(_packet(), 1))
    # Changes and changes back before the next refresh: still a change.
    state.record_result(_decoded(_packet(), 2))
    state.record_result(_decoded(_packet(), 1))
    assert state.refresh().highlighted_fields == {("value",)}


def test_decode_errors_do_not_affect_change_tracking() -> None:
    state = MonitorState(no_data_timeout=5, clock=FakeClock())
    state.record_result(_decoded(_packet(), 1))
    state.record_result(_failed(_packet(), "EndOfStreamError"))
    state.record_result(_decoded(_packet(), 1))
    assert state.refresh().highlighted_fields == frozenset()


def test_rate_over_sliding_window() -> None:
    clock = FakeClock()
    state = MonitorState(no_data_timeout=5, clock=clock)
    assert state.refresh().current_rate == 0.0
    for _ in range(8):  # 4 refreshes per second, 50 datagrams per refresh
        clock.now += 0.25
        for _ in range(50):
            state.record_received(_packet())
        rate = state.refresh().current_rate
    assert rate == 200.0

    for _ in range(12):  # traffic stops: the rate decays to zero within the window
        clock.now += 0.25
        rate = state.refresh().current_rate
    assert rate == 0.0


def test_recording_status() -> None:
    assert MonitorState(no_data_timeout=5).snapshot().recording is None

    state = MonitorState(no_data_timeout=5, recording_enabled=True)
    first, second = Path("a.jsonl"), Path("b.jsonl")
    state.record_written(first, 10)
    state.record_written(second, 5)
    state.record_recording_dropped(_decoded(_packet(), 1))
    state.record_recording_error(OSError(28, "No space left on device"), lost_records=3)
    state.record_recording_error(PermissionError(13, "Permission denied"))
    state.record_recording_removed(first)

    status = state.snapshot().recording
    assert status is not None
    assert status.written_count == 15
    assert status.current_file == second
    assert status.dropped_count == 1
    assert status.failed_count == 3
    assert status.error_count == 2
    assert status.removed_count == 1
    assert status.latest_error == "PermissionError: [Errno 13] Permission denied"


def test_unmatched_rules_are_part_of_the_snapshot() -> None:
    state = MonitorState(no_data_timeout=5)
    assert state.snapshot().unmatched_rules == ()
    state.record_unmatched_rules(("header.verison",))
    assert state.snapshot().unmatched_rules == ("header.verison",)
    assert state.refresh().unmatched_rules == ("header.verison",)
