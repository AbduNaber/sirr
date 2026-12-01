from __future__ import annotations

import json
import math
import os
import queue
import sys
import threading
import time
from datetime import datetime, timezone
from pathlib import Path

import pytest

from conftest import payload_from_hex, read_json_now, wait_for, wait_until
from demo_messages import build_message, status_byte
from sirr import __version__
from sirr.core import (
    DecodeStatus,
    FieldWarning,
    ProcessingResult,
    process_packet,
)
from sirr.decoding import EnumValue, KaitaiDecoder, NormalizedStruct, TechnicalError
from sirr.network import RawPacket
from sirr.recording import (
    DATAGRAMS_DROPPED,
    RECORDS_DROPPED,
    SessionWriter,
    SessionLockedError,
    encode_record,
    record_for,
    to_json_value,
)
from sirr.recording import writer as writer_module
from sirr.recording.frames import FRAME_SIZE, Status, scan_frames
from sirr.recording.index import RECORD_SIZE

TIMESTAMP = datetime(2026, 11, 4, 3, 17, 42, 560368, tzinfo=timezone.utc)


def _packet(payload: bytes = b"\x00\x01\xff") -> RawPacket:
    return RawPacket(payload, TIMESTAMP, "192.0.2.10", 40000)


def _failed(payload: bytes = b"\x00") -> ProcessingResult:
    error = TechnicalError("EndOfStreamError", "requested 4 bytes", offset=1)
    return ProcessingResult(_packet(payload), DecodeStatus.ERROR, technical_error=error)


def _data_files(session: Path | None) -> list[Path]:
    assert session is not None
    return sorted(session.glob("[0-9]*.raw"))


def _frame_counts(session: Path | None) -> list[int]:
    return [len(list(scan_frames(path))) for path in _data_files(session)]


def _group_bytes(result: ProcessingResult) -> int:
    """Bytes one message adds to its group: frame, index entry, anomaly line, coverage room."""
    anomaly = writer_module._anomaly_line(0, result, writer_module.status_of(result))
    return FRAME_SIZE + len(result.raw_packet.payload) + RECORD_SIZE + len(anomaly) + 16


class TestEncoding:
    def test_decoded_record(self, demo_decoder: KaitaiDecoder) -> None:
        payload = build_message(sequence=7, status=status_byte(2, True, False, 5), tags=(1,))
        result = process_packet(_packet(payload), demo_decoder)
        result = ProcessingResult(
            result.raw_packet,
            result.decode_status,
            result.decoded_message,
            result.normalized_message,
            warnings=(FieldWarning(("header", "version"), "2: expected 3"),),
        )
        record = json.loads(encode_record(result))

        assert record["timestamp"] == "2026-11-04T03:17:42.560368+00:00"
        assert record["source_ip"] == "192.0.2.10"
        assert record["source_port"] == 40000
        assert record["payload_size"] == len(payload)
        assert payload_from_hex(record["payload_hex"]) == payload
        assert record["payload_hex"].startswith("0x44 0x4d ")  # "DM"
        assert record["decode_status"] == "decoded"
        assert record["root_type"] == "DemoProtocol"
        assert "error" not in record
        fields = record["fields"]
        assert fields["header"]["sequence"] == 7
        assert fields["header"]["magic"] == "444d"
        assert fields["header"]["message_type"] == {"name": "telemetry", "value": 1}
        assert fields["status"] == {
            "mode": {"name": "running", "value": 2},
            "active": True,
            "fault": False,
            "reserved": 5,
            "_raw": "55",
        }
        assert fields["tags"] == [1]
        assert fields["device_name"] == "SENSOR01"
        assert list(fields)[-1] == "is_heartbeat"
        assert record["warnings"] == [{"field": "header.version", "message": "2: expected 3"}]

    def test_failed_record_keeps_payload_and_error(self) -> None:
        record = json.loads(encode_record(_failed(b"\xde\xad")))
        assert record["decode_status"] == "error"
        assert record["payload_hex"] == "0xde 0xad"
        assert record["payload_size"] == 2
        assert record["error"] == {
            "kind": "EndOfStreamError",
            "message": "requested 4 bytes",
            "offset": 1,
            "schema_path": None,
            "field_path": None,
        }
        assert "fields" not in record and "warnings" not in record
        assert "partial_fields" not in record

    def test_failed_record_keeps_the_fields_read_before(self) -> None:
        error = TechnicalError("EndOfStreamError", "requested 8 bytes", offset=12,
                               field_path="header.timestamp_ms")
        partial = NormalizedStruct("DemoProtocol", {"header": NormalizedStruct(
            "Header", {"sequence": 7})})
        result = ProcessingResult(_packet(b"\x01"), DecodeStatus.ERROR, technical_error=error,
                                  partial_message=partial)
        record = record_for(result)
        assert record["decode_status"] == "error"
        assert record["error"]["field_path"] == "header.timestamp_ms"
        assert record["root_type"] == "DemoProtocol"
        assert record["partial_fields"] == {"header": {"sequence": 7}}
        assert "fields" not in record

    def test_empty_payload(self) -> None:
        record = record_for(_failed(b""))
        assert record["payload_hex"] == "" and record["payload_size"] == 0

    @pytest.mark.parametrize(
        ("value", "encoded"),
        [
            (None, None),
            (True, True),
            (2**64 - 1, 2**64 - 1),
            (1.5, 1.5),
            (math.nan, "NaN"),
            (math.inf, "Infinity"),
            (-math.inf, "-Infinity"),
            ("Ünïcode", "Ünïcode"),
            (b"\x00\xff", "00ff"),
            (EnumValue("on", 1), {"name": "on", "value": 1}),
            ([1, [2]], [1, [2]]),
            (NormalizedStruct("S", {"a": 1}), {"a": 1}),
            (NormalizedStruct("S", {"a": 1}, raw=b"\x80"), {"a": 1, "_raw": "80"}),
        ],
    )
    def test_values(self, value: object, encoded: object) -> None:
        assert to_json_value(value) == encoded  # type: ignore[arg-type]

    def test_record_is_one_line_of_valid_json(self) -> None:
        message = NormalizedStruct("Root", {"text": "a\nb", "x": math.nan})
        result = ProcessingResult(_packet(), DecodeStatus.DECODED, normalized_message=message)
        line = encode_record(result)
        assert line.endswith(b"\n") and line.count(b"\n") == 1
        assert json.loads(line)["fields"] == {"text": "a\nb", "x": "NaN"}


def _size(path: Path) -> int:
    for _ in range(20):
        try:
            return path.stat().st_size
        except FileNotFoundError:  # removed by the writer meanwhile
            return 0
        except PermissionError:  # Windows: being removed or replaced at this moment
            time.sleep(0.01)
    return 0  # still refused: removed (Windows keeps a removed file listed while it is open)


def _session_bytes(config_directory: Path, removed: list[Path] = []) -> int:  # noqa: B006
    """Bytes in all session directories, without what the writer reported as removed.

    A removed file can still be listed for a moment on Windows, while another
    program (such as a virus scanner) has it open.
    """
    gone = set(removed)
    return sum(
        _size(path)
        for session in config_directory.iterdir() if session.is_dir() and session not in gone
        for path in _listing(session) if path not in gone and not path.name.startswith(".")
    )


def _listing(directory: Path) -> list[Path]:
    try:
        return list(directory.iterdir())
    except OSError:  # a whole session removed by the writer meanwhile (on Windows: refused while it goes)
        return []


class Recorder:
    def __init__(self) -> None:
        self.written: list[tuple[Path, int]] = []
        self.dropped: list[ProcessingResult] = []
        self.errors: list[tuple[Exception, int]] = []
        self.removed: list[Path] = []

    @property
    def written_count(self) -> int:
        return sum(count for _, count in self.written)

    @property
    def lost_count(self) -> int:
        return sum(lost for _, lost in self.errors)

    def writer(
        self,
        directory: Path,
        max_file_bytes: int = 10**6,
        capacity: int = 100,
        max_total_bytes: int = 0,
        **options: object,
    ) -> SessionWriter:
        return SessionWriter(
            directory,
            max_file_bytes,
            capacity,
            max_total_bytes=max_total_bytes,
            on_written=lambda path, count: self.written.append((path, count)),
            on_drop=self.dropped.append,
            on_error=lambda error, lost: self.errors.append((error, lost)),
            on_removed=self.removed.append,
            clock=lambda: TIMESTAMP,
            **options,  # type: ignore[arg-type]
        )


def _payloads(session: Path | None) -> list[bytes]:
    payloads = []
    for path in _data_files(session):
        with path.open("rb") as file:
            for offset, frame in scan_frames(path):
                file.seek(offset + FRAME_SIZE)
                payloads.append(file.read(frame.length))
    return payloads


def _session_file(writer: SessionWriter) -> dict[str, object]:
    """session.json, read whole: the writer replaces it while it runs (on Windows a reader is
    refused for a moment then)."""
    assert writer.session_directory is not None
    path = writer.session_directory / "session.json"
    description = wait_for(lambda: read_json_now(path), lambda value: True, 60)
    assert description is not None, path
    return description  # type: ignore[no-any-return]


def test_writer_records_every_result_in_order(tmp_path: Path) -> None:
    recorder = Recorder()
    writer = recorder.writer(tmp_path / "out")
    writer.start()
    for index in range(50):
        writer.submit(_failed(bytes([index])))
    assert writer.stop(timeout=60)

    assert _payloads(writer.session_directory) == [bytes([index]) for index in range(50)]
    assert recorder.written_count == 50 and not recorder.errors and not recorder.dropped
    assert recorder.written[-1][0] == tmp_path / "out" / "20261104-031742" / "0001.raw"


class TestSession:
    def test_start_creates_the_session_directory_and_its_files(self, tmp_path: Path) -> None:
        writer = Recorder().writer(tmp_path / "recordings" / "a")
        writer.start()
        try:
            session = writer.session_directory
            assert session == tmp_path / "recordings" / "a" / "20261104-031742"
            assert sorted(path.name for path in session.iterdir()) == [
                "0001.anomalies.jsonl", "0001.changes.jsonl", "0001.idx", "0001.raw",
                "events.jsonl", "session.json",
            ]
            assert writer.current_file == session / "0001.raw"
            assert (tmp_path / "recordings" / "a" / ".lock").exists()
        finally:
            writer.stop()

    def test_session_file_describes_the_session(self, tmp_path: Path) -> None:
        counters = {"received": 0}
        writer = Recorder().writer(
            tmp_path, describe=lambda: {"config_name": "a", "counters": dict(counters)}
        )
        writer.start()
        running = _session_file(writer)
        assert running == {
            "format_version": 2,
            "program_version": __version__,
            "start": TIMESTAMP.isoformat(),
            "end": None,  # a session without an end was not stopped properly
            "config_name": "a",
            # recording counters come from the writer itself
            "counters": {"received": 0, "recorded": 0, "recording_dropped": 0,
                         "recording_failed": 0, "anomalies_failed": 0},
            "data_files_removed": 0,
        }
        counters["received"] = 5
        writer.submit(_failed())
        assert writer.stop(timeout=60)
        ended = _session_file(writer)
        assert ended["end"] == TIMESTAMP.isoformat()
        assert ended["counters"] == {"received": 5, "recorded": 1, "recording_dropped": 0,
                                     "recording_failed": 0, "anomalies_failed": 0}
        assert not [p for p in writer.session_directory.iterdir() if p.name.endswith(".tmp")]  # type: ignore[union-attr]

    def test_session_file_is_updated_while_recording(self, tmp_path: Path) -> None:
        counters = {"received": 0}
        writer = Recorder().writer(tmp_path, session_update_seconds=0.05,
                                   describe=lambda: {"counters": dict(counters)})
        writer.start()
        try:
            counters["received"] = 3
            assert writer.session_directory is not None
            path = writer.session_directory / "session.json"
            # one read per poll: the value checked is the value kept (the writer replaces the file)
            running = wait_for(lambda: read_json_now(path), lambda value: value["counters"]["received"] == 3, 60)
            assert running is not None and running["end"] is None
        finally:
            assert writer.stop(timeout=60)

    def test_sessions_started_in_the_same_second_get_a_suffix(self, tmp_path: Path) -> None:
        sessions = []
        for _ in range(3):
            writer = Recorder().writer(tmp_path)
            writer.start()
            writer.submit(_failed())  # an empty session would be removed
            assert writer.stop(timeout=60)
            sessions.append(writer.session_directory.name)  # type: ignore[union-attr]
        assert sessions == ["20261104-031742", "20261104-031742-2", "20261104-031742-3"]

    def test_a_session_with_nothing_in_it_is_removed(self, tmp_path: Path) -> None:
        """Started and stopped without a datagram: nothing to keep (0.10.0)."""
        writer = Recorder().writer(tmp_path, describe=lambda: {"counters": {"received": 0}})
        writer.start()
        session = writer.session_directory
        assert writer.stop(timeout=60)
        assert writer.session_removed and session is not None and not session.exists()
        again = Recorder().writer(tmp_path)  # the lock was released
        again.start()
        again.note_event(DATAGRAMS_DROPPED, TIMESTAMP)  # an event is something to keep
        assert again.stop(timeout=60)
        assert not again.session_removed and again.session_directory.exists()  # type: ignore[union-attr]

    def test_an_empty_session_ended_by_a_switch_is_removed(self, tmp_path: Path) -> None:
        from sirr.recording import SessionSwitch

        writer = Recorder().writer(tmp_path)
        writer.start()
        first = writer.session_directory
        marker = SessionSwitch()
        marker.counters = {"received": 0}
        assert writer.switch(marker)
        assert marker.done.wait(60)
        assert marker.ended == first and marker.ended_empty and not first.exists()  # type: ignore[union-attr]
        marker = SessionSwitch()
        marker.counters = {"received": 1}
        second = writer.session_directory
        writer.submit(_failed())
        assert writer.switch(marker) and marker.done.wait(60)
        assert not marker.ended_empty and second.exists()  # type: ignore[union-attr]
        assert writer.stop(timeout=60)

    def test_one_writer_per_config_directory(self, tmp_path: Path) -> None:
        first = Recorder().writer(tmp_path, holder="config /a/config.ini, process 1")
        first.start()
        try:
            second = Recorder().writer(tmp_path)
            with pytest.raises(SessionLockedError) as error:
                second.start()
            assert error.value.holder == "config /a/config.ini, process 1"
            assert error.value.directory == tmp_path
            assert len([p for p in tmp_path.iterdir() if p.is_dir()]) == 1  # no session made
            other = Recorder().writer(tmp_path.parent / "other-config")
            other.start()  # another config directory is independent
            assert other.stop(timeout=60)
        finally:
            assert first.stop(timeout=60)
        third = Recorder().writer(tmp_path)
        third.start()  # the lock is released when the session ends
        assert third.stop(timeout=60)

    def test_start_fails_when_directory_cannot_be_created(self, tmp_path: Path) -> None:
        blocker = tmp_path / "file"
        blocker.write_text("not a directory")
        with pytest.raises(OSError):
            Recorder().writer(blocker / "out").start()

    def test_events_are_counted_per_writer_pass(self, tmp_path: Path) -> None:
        writer = Recorder().writer(tmp_path)
        writer.start()
        later = datetime(2026, 11, 4, 3, 17, 43, tzinfo=timezone.utc)
        for timestamp in (TIMESTAMP, TIMESTAMP, later):
            writer.note_event(DATAGRAMS_DROPPED, timestamp)
        assert writer.stop(timeout=60)
        lines = (writer.session_directory / "events.jsonl").read_text().splitlines()  # type: ignore[operator]
        assert [json.loads(line) for line in lines] == [{
            "timestamp": TIMESTAMP.isoformat(), "last": later.isoformat(),
            "event": DATAGRAMS_DROPPED, "count": 3,
        }]


def test_rotation_by_size(tmp_path: Path) -> None:
    # The limit is for the whole group: data file, index, anomalies and changes.
    group = 16 + len(b'{"format":1,"parser":"","file":1}\n')
    limit = group + _group_bytes(_failed()) * 3
    writer = Recorder().writer(tmp_path, max_file_bytes=limit)
    writer.start()
    for _ in range(10):
        writer.submit(_failed())
    assert writer.stop(timeout=60)

    files = _data_files(writer.session_directory)
    assert [path.name for path in files] == [f"{n:04d}.raw" for n in range(1, 5)]
    assert _frame_counts(writer.session_directory) == [3, 3, 3, 1]
    for path in files:
        group_size = sum(file.stat().st_size for file in writer_module.group_files(path))
        assert group_size <= limit
    assert len(_payloads(writer.session_directory)) == 10


def test_record_larger_than_limit_gets_its_own_file(tmp_path: Path) -> None:
    writer = Recorder().writer(tmp_path, max_file_bytes=10)
    writer.start()
    writer.submit(_failed())
    writer.submit(_failed())
    assert writer.stop(timeout=60)
    assert _frame_counts(writer.session_directory) == [1, 1]


def _blocking_writer(
    recorder: Recorder, directory: Path, capacity: int
) -> tuple[SessionWriter, threading.Event, threading.Event]:
    """A writer whose first write blocks until ``release`` is set."""
    writer = recorder.writer(directory, capacity=capacity)
    release, blocked = threading.Event(), threading.Event()
    original_write = writer._write

    def write(result: ProcessingResult) -> None:
        if not blocked.is_set():
            blocked.set()
            release.wait()
        original_write(result)

    writer._write = write  # type: ignore[method-assign]
    return writer, release, blocked


def test_full_queue_drops_and_reports_without_blocking(tmp_path: Path) -> None:
    recorder = Recorder()
    writer, release, blocked = _blocking_writer(recorder, tmp_path, capacity=2)
    writer.start()
    writer.submit(_failed(b"\x01"))
    assert blocked.wait(30)
    for index in range(2, 7):
        writer.submit(_failed(bytes([index])))  # never blocks
    release.set()
    assert writer.stop(timeout=60)

    assert _payloads(writer.session_directory) == [b"\x01", b"\x02", b"\x03"]
    assert [result.raw_packet.payload for result in recorder.dropped] == [b"\x04", b"\x05", b"\x06"]
    events = (writer.session_directory / "events.jsonl").read_text().splitlines()  # type: ignore[operator]
    assert [(e["event"], e["count"]) for e in map(json.loads, events)] == [(RECORDS_DROPPED, 3)]


class TestDurability:
    def test_records_are_reported_only_after_sync(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        events: list[str] = []
        recorder = Recorder()
        writer = recorder.writer(tmp_path)
        monkeypatch.setattr(writer_module, "_sync_file", lambda fd: events.append("sync"))
        writer._on_written = lambda path, count: events.append(f"written {count}")  # type: ignore[method-assign]
        writer.start()
        writer.submit(_failed())
        assert writer.stop(timeout=60)
        # index header; then the frame and its anomaly, and only after they are on disk
        # its index entry
        assert events == ["sync", "sync", "sync", "written 1", "sync"]

    def test_queued_records_are_synchronized_in_batches(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        syncs: list[int] = []
        monkeypatch.setattr(writer_module, "_sync_file", syncs.append)
        recorder = Recorder()
        writer, release, blocked = _blocking_writer(recorder, tmp_path, capacity=1000)
        writer.start()
        writer.submit(_failed(b"\x00"))
        assert blocked.wait(30)
        for _ in range(299):
            writer.submit(_failed())
        release.set()
        assert writer.stop(timeout=60)

        assert recorder.written_count == 300
        # index header; the first frame, its anomaly and its index entry; then the queued
        # ones as one batch
        assert len(syncs) <= 7

    def test_new_files_make_their_directory_entry_durable(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        synced_directories: list[Path] = []
        monkeypatch.setattr(writer_module, "_sync_directory", synced_directories.append)
        writer = Recorder().writer(tmp_path, max_file_bytes=10)
        writer.start()
        writer.submit(_failed())
        writer.submit(_failed())
        assert writer.stop(timeout=60)
        session = writer.session_directory
        assert synced_directories == [tmp_path, session, session]  # session, two data files

    def test_sync_failure_reports_lost_records_and_continues(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        calls = {"count": 0}

        def failing_once(fd: int) -> None:
            calls["count"] += 1
            if calls["count"] == 1:
                raise OSError(5, "Input/output error")

        recorder = Recorder()
        writer, release, blocked = _blocking_writer(recorder, tmp_path, capacity=100)
        writer.start()
        monkeypatch.setattr(writer_module, "_sync_file", failing_once)
        writer.submit(_failed(b"\x01"))
        assert blocked.wait(30)
        release.set()
        assert wait_until(lambda: recorder.lost_count == 1, 60)
        writer.submit(_failed(b"\x02"))
        assert writer.stop(timeout=60)

        assert recorder.lost_count == 1 and recorder.written_count == 1
        assert "Input/output error" in str(recorder.errors[0][0])
        assert writer.current_file is not None and writer.current_file.name == "0002.raw"

    def test_anomaly_lines_that_cannot_be_written_are_counted(self, tmp_path: Path) -> None:
        # The frames are synchronized, so they count as recorded; the anomaly details
        # are lost, and session.json says how many.
        recorder = Recorder()
        writer = recorder.writer(tmp_path, describe=lambda: {"counters": {}})
        writer.start()
        assert writer._anomalies is not None
        anomalies = writer._anomalies

        class FailingFile:
            def write(self, data: bytes) -> int:
                raise OSError(28, "No space left on device")

            def close(self) -> None:
                anomalies.close()

        writer._anomalies = FailingFile()  # type: ignore[assignment]
        writer.submit(_failed(b"\x01"))
        writer.submit(_failed(b"\x02"))
        assert wait_until(lambda: recorder.written_count == 2, 60)
        assert writer.stop(timeout=60)
        counters = _session_file(writer)["counters"]
        assert counters["recorded"] == 2 and counters["anomalies_failed"] == 2  # type: ignore[index]
        assert "No space left on device" in str(recorder.errors[0][0])

    def test_write_errors_are_reported_and_recording_continues(self, tmp_path: Path) -> None:
        recorder = Recorder()
        writer = recorder.writer(tmp_path)
        writer.start()
        assert writer._file is not None
        failing_file = writer._file

        class FailingFile:
            def write(self, data: bytes) -> int:
                raise OSError(28, "No space left on device")

            def close(self) -> None:
                failing_file.close()

        writer._file = FailingFile()  # type: ignore[assignment]
        writer.submit(_failed(b"\x01"))
        assert wait_until(lambda: len(recorder.errors) == 1, 60)
        writer.submit(_failed(b"\x02"))
        assert writer.stop(timeout=60)

        assert "No space left on device" in str(recorder.errors[0][0])
        assert recorder.lost_count == 1
        assert _payloads(writer.session_directory) == [b"\x02"]
        assert len(_data_files(writer.session_directory)) == 2  # reopened as a new file

    @pytest.mark.skipif(sys.platform != "darwin", reason="F_FULLFSYNC is macOS-specific")
    def test_macos_flushes_the_drive_cache(self, monkeypatch: pytest.MonkeyPatch) -> None:
        import fcntl

        calls: list[int] = []
        monkeypatch.setattr(fcntl, "fcntl", lambda fd, command: calls.append(command))
        monkeypatch.setattr(os, "fsync", lambda fd: calls.append(-1))
        writer_module._sync_file(3)
        assert calls == [fcntl.F_FULLFSYNC]

    @pytest.mark.skipif(sys.platform != "darwin", reason="F_FULLFSYNC is macOS-specific")
    def test_falls_back_to_fsync_without_full_sync_support(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        import fcntl

        def unsupported(fd: int, command: int) -> None:
            raise OSError(45, "Operation not supported")

        fsynced: list[int] = []
        monkeypatch.setattr(fcntl, "fcntl", unsupported)
        monkeypatch.setattr(os, "fsync", fsynced.append)
        writer_module._sync_file(3)
        assert fsynced == [3]


class TestRetention:
    @staticmethod
    def _old_session(config_directory: Path, name: str, size: int) -> Path:
        """A session that ended properly, of ``size`` bytes."""
        session = config_directory / name
        session.mkdir(parents=True)
        description = b'{"end": "2026-11-01T08:00:00+00:00"}'
        (session / "session.json").write_bytes(description)
        (session / "0001.raw").write_bytes(b"x" * (size - len(description)))
        return session

    def test_oldest_sessions_are_removed_whole_to_stay_within_the_limit(
        self, tmp_path: Path
    ) -> None:
        config = tmp_path / "recordings" / "a"
        oldest = self._old_session(config, "20261101-080000", 400)
        older = self._old_session(config, "20261101-080000-2", 400)
        newer = self._old_session(config, "20261102-080000", 400)
        not_a_session = config / "notes"
        not_a_session.mkdir()
        (not_a_session / "big.jsonl").write_bytes(b"y" * 5000)
        other_config = self._old_session(tmp_path / "recordings" / "b", "20200101-000000", 5000)
        legacy = tmp_path / "recordings" / "sirr-20261001-080000-0001.jsonl"
        legacy.write_bytes(b"z" * 5000)

        recorder = Recorder()
        writer = recorder.writer(config, max_file_bytes=300, max_total_bytes=1400)
        writer.start()
        writer.submit(_failed())  # an empty session would be removed
        assert writer.stop(timeout=60)

        # 1400 - 300 reserved for the current group leaves 1100 bytes for the rest.
        assert recorder.removed == [oldest]
        assert not oldest.exists() and older.exists() and newer.exists()
        assert not_a_session.exists() and other_config.exists() and legacy.exists()
        assert writer.session_directory is not None and writer.session_directory.exists()

    def test_sessions_not_kept_are_removed_first(self, tmp_path: Path) -> None:
        from sirr.recording.session import trashed_sessions

        # The config directory's own trash of older versions (D-39: still emptied first;
        # the data folder's trash before it is tested in test_one_trash.py).
        oldest = self._old_session(tmp_path, "20261101-080000", 400)
        not_kept = self._old_session(tmp_path / ".trash", "20261102-080000", 400)
        assert trashed_sessions(tmp_path) == [not_kept]
        recorder = Recorder()
        writer = recorder.writer(tmp_path, max_file_bytes=300, max_total_bytes=1000)
        writer.start()
        writer.submit(_failed())
        assert writer.stop(timeout=60)
        # 700 bytes allowed besides the current group: the trashed session goes, not the oldest.
        assert recorder.removed == [not_kept] and oldest.exists()

    def test_a_session_with_its_parser_copy_is_removed_whole(self, tmp_path: Path) -> None:
        old = self._old_session(tmp_path, "20261101-080000", 600)
        (old / "parser").mkdir()
        (old / "parser" / "demo.py").write_bytes(b"#" * 400)
        recorder = Recorder()
        writer = recorder.writer(tmp_path, max_file_bytes=300, max_total_bytes=1000)
        writer.start()
        assert writer.stop(timeout=60)
        assert recorder.removed == [old] and not old.exists() and recorder.errors == []

    def test_numeric_session_order(self, tmp_path: Path) -> None:
        later = self._old_session(tmp_path, "20261101-080000-10", 500)
        earlier = self._old_session(tmp_path, "20261101-080000-9", 500)
        recorder = Recorder()
        writer = recorder.writer(tmp_path, max_file_bytes=200, max_total_bytes=1000)
        writer.start()
        assert writer.stop(timeout=60)
        assert recorder.removed == [earlier] and later.exists()

    def test_sizes_are_not_taken_from_the_directory_listing(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        # On Windows the size in a directory listing is updated late for a file
        # that is, or was just, open (by the writer or a virus scanner); here it
        # is always 0, so a writer that trusted it would never remove anything.
        listing = os.scandir

        class StaleEntry:
            def __init__(self, entry: os.DirEntry[str]) -> None:
                self._entry = entry
                self.name, self.path = entry.name, entry.path

            def __getattr__(self, name: str) -> object:
                return getattr(self._entry, name)

            def __fspath__(self) -> str:
                return self.path

            def stat(self, *, follow_symlinks: bool = True) -> os.stat_result:
                values = list(self._entry.stat(follow_symlinks=follow_symlinks))
                values[6] = 0  # st_size
                return os.stat_result(values)

        class StaleListing:
            def __init__(self, path: object = ".") -> None:
                self._entries = listing(path)  # type: ignore[call-overload]

            def __enter__(self) -> StaleListing:
                return self

            def __exit__(self, *_: object) -> None:
                self._entries.close()

            def __iter__(self) -> StaleListing:
                return self

            def __next__(self) -> StaleEntry:
                return StaleEntry(next(self._entries))

            def close(self) -> None:
                self._entries.close()

        line_size = _group_bytes(_failed())
        limit = line_size * 10
        self._old_session(tmp_path, "20261101-080000", line_size * 6)
        monkeypatch.setattr(os, "scandir", StaleListing)
        recorder = Recorder()
        writer = recorder.writer(tmp_path, max_file_bytes=line_size * 2, max_total_bytes=limit)
        writer.start()
        try:
            for _ in range(30):
                writer.submit(_failed())
            assert wait_until(lambda: recorder.written_count == 30, 60)
        finally:
            assert writer.stop(timeout=60)
        monkeypatch.undo()
        assert recorder.errors == []
        assert _session_bytes(tmp_path, recorder.removed) <= limit

    def test_total_size_stays_within_limit_during_a_session(self, tmp_path: Path) -> None:
        line_size = _group_bytes(_failed())
        limit = line_size * 10
        for name in ("20261101-080000", "20261102-080000"):
            self._old_session(tmp_path, name, line_size * 3)
        recorder = Recorder()
        writer = recorder.writer(tmp_path, max_file_bytes=line_size * 2, max_total_bytes=limit)
        writer.start()
        try:
            for _ in range(100):
                writer.submit(_failed())
                total = _session_bytes(tmp_path, recorder.removed)
                assert total <= limit, (total, recorder.removed, recorder.errors)
        finally:
            # also after a failure, so that it cannot affect other tests; 30 s and not 5: about
            # 400 synchronizations to disk, slow while other tests write too (pytest -n auto)
            assert writer.stop(timeout=30)

        assert recorder.errors == []
        assert recorder.written_count == 100
        session = writer.session_directory
        assert session is not None and session.exists()  # the current session stays
        assert len([path for path in tmp_path.iterdir() if path.is_dir()]) == 1
        removed_files = [path for path in recorder.removed if path.parent == session]
        assert removed_files and removed_files[0].name == "0001.raw"  # oldest first
        assert _session_file(writer)["data_files_removed"] == len(removed_files)
        assert _session_bytes(tmp_path, recorder.removed) <= limit

    def test_no_limit_keeps_everything(self, tmp_path: Path) -> None:
        old = self._old_session(tmp_path, "20200101-000000", 10_000)
        writer = Recorder().writer(tmp_path, max_file_bytes=100, max_total_bytes=0)
        writer.start()
        assert writer.stop(timeout=60)
        assert old.exists()

    def test_removal_errors_are_reported(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        old = self._old_session(tmp_path, "20261101-080000", 1000)

        def refuse(self: Path, missing_ok: bool = False) -> None:
            raise PermissionError(13, "Permission denied")

        monkeypatch.setattr(Path, "unlink", refuse)
        recorder = Recorder()
        writer = recorder.writer(tmp_path, max_file_bytes=100, max_total_bytes=500)
        writer.start()
        writer.submit(_failed())  # an empty session would be removed
        assert writer.stop(timeout=60)
        assert recorder.removed == [] and old.exists()
        assert [lost for _, lost in recorder.errors] == [0]
        assert "Permission denied" in str(recorder.errors[0][0])

    def test_briefly_locked_files_are_removed_on_a_retry(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        old = self._old_session(tmp_path, "20261101-080000", 1000)
        unlink = Path.unlink
        attempts: list[Path] = []

        def locked_twice(self: Path, missing_ok: bool = False) -> None:
            if self.parent != old:  # not this test's file
                return unlink(self, missing_ok)
            attempts.append(self)
            if len(attempts) <= 2:  # as Windows does while another program has it open
                raise PermissionError(13, "The process cannot access the file")
            unlink(self, missing_ok)

        monkeypatch.setattr(Path, "unlink", locked_twice)
        recorder = Recorder()
        writer = recorder.writer(tmp_path, max_file_bytes=100, max_total_bytes=500)
        writer.start()
        assert writer.stop(timeout=60)
        assert recorder.removed == [old] and not old.exists()
        assert recorder.errors == [] and attempts[:3] == [attempts[0]] * 3

    def test_files_removed_but_still_listed_are_not_counted_or_removed_again(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        # On Windows, a file removed while another program has it open stays listed.
        line_size = _group_bytes(_failed())
        for name in ("20261101-080000", "20261102-080000"):
            self._old_session(tmp_path, name, line_size * 3)
        removed_calls: list[Path] = []

        def stays_listed(self: Path, missing_ok: bool = False) -> None:
            removed_calls.append(self)

        monkeypatch.setattr(Path, "unlink", stays_listed)
        recorder = Recorder()
        writer = recorder.writer(tmp_path, max_file_bytes=line_size * 2,
                                 max_total_bytes=line_size * 8)
        writer.start()
        try:
            for _ in range(30):
                writer.submit(_failed())
        finally:
            assert writer.stop(timeout=60)
        assert recorder.errors == [] and recorder.written_count == 30
        assert len(removed_calls) == len(set(removed_calls)) > 0
        assert len(recorder.removed) == len(set(recorder.removed)) > 0
        assert _session_bytes(tmp_path, recorder.removed + removed_calls) <= line_size * 8

    def test_size_of_the_file_closed_last_is_known_without_the_directory(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        # On Windows, the size read right after closing a file can still be the old one.
        line_size = _group_bytes(_failed())
        recorder = Recorder()
        writer = recorder.writer(tmp_path, max_file_bytes=line_size * 2,
                                 max_total_bytes=line_size * 7)
        stat = Path.stat

        def stale_after_closing(self: Path, **kwargs: object) -> os.stat_result:
            result = stat(self, **kwargs)  # type: ignore[arg-type]
            if self.suffix != ".raw":
                return result  # glob() stats folders on Python 3.12: no recursion through _data_files
            # The writer sees size 0 for the newest data file before the current one.
            session = writer.session_directory
            earlier = [p for p in _data_files(session) if p != writer.current_file] \
                if session is not None else []
            if threading.current_thread().name == "session-writer" and earlier[-1:] == [self]:
                return os.stat_result((result.st_mode, *([0] * 9)))
            return result

        monkeypatch.setattr(Path, "stat", stale_after_closing)
        writer.start()
        try:
            for _ in range(30):
                writer.submit(_failed())
        finally:
            assert writer.stop(timeout=60)
        assert recorder.errors == [] and recorder.written_count == 30
        assert _session_bytes(tmp_path, recorder.removed) <= line_size * 7


def test_unencodable_record_is_reported(tmp_path: Path) -> None:
    recorder = Recorder()
    writer = recorder.writer(tmp_path)
    writer.start()
    unencodable = NormalizedStruct("R", {"x": object()})  # type: ignore[dict-item]
    writer.submit(ProcessingResult(_packet(), DecodeStatus.DECODED, normalized_message=unencodable))
    writer.submit(_failed())
    assert writer.stop(timeout=60)
    assert recorder.lost_count == 1
    assert len(_payloads(writer.session_directory)) == 1


def test_stop_without_start(tmp_path: Path) -> None:
    assert Recorder().writer(tmp_path).stop()


def test_writer_queue_is_bounded(tmp_path: Path) -> None:
    writer = Recorder().writer(tmp_path, capacity=3)
    assert isinstance(writer._records, queue.Queue) and writer._records.maxsize == 3
