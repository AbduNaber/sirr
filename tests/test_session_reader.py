"""Tests of the message index, the session reader and the repair of sessions after a crash."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

import udp_test_sender
from conftest import PROJECT_ROOT, free_udp_port, install_protocol, subprocess_env, wait_until
from demo_messages import DEMO_PARSER_PATH, build_message, status_byte
from sirr.core import (
    DecodeStatus,
    FieldWarning,
    ProcessingResult,
    RuleEvaluator,
    load_rules,
    process_packet,
)
from sirr.decoding import KaitaiDecoder
from sirr.decoding import NormalizedStruct, TechnicalError
from sirr.network import RawPacket
from sirr.recording import (
    DATAGRAMS_DROPPED,
    SessionWriter,
    RecordUnavailable,
    SessionReader,
)
from sirr.recording import writer as writer_module
from sirr.recording.frames import FRAME_SIZE, scan_frames
from sirr.recording.index import (
    HEADER_SIZE,
    RECORD_SIZE,
    Status,
    index_path,
    read_index,
    timestamp_us,
)
from sirr.recording import record_for
from sirr.recording.changes import flatten
from sirr.recording.reader import ERROR, WARNING

START = datetime(2026, 11, 9, 14, 2, 10, tzinfo=timezone.utc)


def _result(number: int, status: Status) -> ProcessingResult:
    packet = RawPacket(bytes([number]), START + timedelta(seconds=number), "192.0.2.1", 4000)
    if status is Status.ERROR:
        error = TechnicalError("EndOfStreamError", "requested 4 bytes")
        return ProcessingResult(packet, DecodeStatus.ERROR, technical_error=error)
    message = NormalizedStruct("Root", {"value": number})
    warnings = (FieldWarning(("value",), "too high"),) if status is Status.WARNING else ()
    return ProcessingResult(packet, DecodeStatus.DECODED, normalized_message=message,
                            warnings=warnings)


STATUSES = [Status.DECODED, Status.WARNING, Status.DECODED, Status.ERROR, Status.DECODED] * 4


def _record_session(directory: Path, max_file_bytes: int = 10**6) -> SessionWriter:
    writer = SessionWriter(directory, max_file_bytes, 100, clock=lambda: START)
    writer.start()
    for number, status in enumerate(STATUSES):
        writer.submit(_result(number, status))
    writer.note_event(DATAGRAMS_DROPPED, START + timedelta(seconds=2.5))
    assert writer.stop(timeout=60)
    return writer


def _session(writer: SessionWriter) -> Path:
    assert writer.session_directory is not None
    return writer.session_directory


class TestIndex:
    def test_every_record_is_indexed_with_its_place_time_and_status(self, tmp_path: Path) -> None:
        session = _session(_record_session(tmp_path, max_file_bytes=1000))
        data_files = sorted(session.glob("[0-9]*.raw"))
        assert len(data_files) > 1  # rotated
        entries = []
        for path in data_files:
            index = read_index(index_path(path))
            frames = list(scan_frames(path))
            assert len(index) == len(frames)
            for entry, (offset, frame) in zip(index, frames, strict=True):
                assert (entry.file_number, entry.offset, entry.length) == \
                    (int(path.stem), offset, frame.length)
            entries += index
        assert [entry.status for entry in entries] == STATUSES
        assert [entry.timestamp for entry in entries] == \
            [START + timedelta(seconds=n) for n in range(len(STATUSES))]

    def test_previous_decoded_message_after_a_long_run_of_errors(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        from sirr.recording import reader as reader_module

        monkeypatch.setattr(reader_module, "_CHUNK_RECORDS", 7)  # many chunks per part
        statuses = [Status.WARNING] + [Status.ERROR] * 230 + [Status.DECODED] + [Status.ERROR] * 3
        writer = SessionWriter(tmp_path, 1500, 1000, clock=lambda: START)
        writer.start()
        for number, status in enumerate(statuses):
            writer.submit(_result(number, status))
        assert writer.stop(timeout=60)
        session = _session(writer)
        last_index = index_path(sorted(session.glob("[0-9]*.raw"))[-1])
        last_index.write_bytes(last_index.read_bytes()[:HEADER_SIZE + RECORD_SIZE])  # a tail

        reader = SessionReader(session)
        assert reader.parts > 2 and reader._parts[-1].tail  # noqa: SLF001

        def expected(number: int) -> int | None:
            return next((n for n in range(number - 1, -1, -1) if statuses[n] is not Status.ERROR), None)

        assert [reader.previous_decoded(n) for n in range(len(statuses) + 1)] == \
            [expected(n) for n in range(len(statuses) + 1)]
        assert reader.previous_decoded(231) == 0 and reader.previous_decoded(234) == 231
        # With a limit, at most that many messages before are looked at.
        for limit in (1, 2, 3, 7, 100, 230, 231, 400):
            assert [reader.previous_decoded(n, limit) for n in range(len(statuses) + 1)] == \
                [found if found is not None and n - found <= limit else None
                 for n, found in ((n, expected(n)) for n in range(len(statuses) + 1))], limit

    def test_index_header(self, tmp_path: Path) -> None:
        session = _session(_record_session(tmp_path))
        data = (session / "0001.idx").read_bytes()
        assert data[:4] == b"UMIX" and data[4:8] == bytes([2, 0, 32, 0])
        assert (len(data) - HEADER_SIZE) % RECORD_SIZE == 0

    def test_lost_records_are_never_indexed(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        writer = SessionWriter(tmp_path, 10**6, 100, clock=lambda: START)
        writer.start()
        sync = writer_module._sync_file
        calls = {"count": 0}

        def failing_once(fd: int) -> None:
            calls["count"] += 1
            if calls["count"] == 1:
                raise OSError(5, "Input/output error")
            sync(fd)

        monkeypatch.setattr(writer_module, "_sync_file", failing_once)
        writer.submit(_result(0, Status.DECODED))  # its synchronization fails
        # the next one after that failure, not in its batch: wait for it, not for a fixed time
        assert wait_until(lambda: calls["count"] >= 1, 60)
        writer.submit(_result(1, Status.DECODED))  # recorded in a new data file
        assert writer.stop(timeout=60)
        session = _session(writer)
        assert read_index(session / "0001.idx") == []  # not known to be on disk
        (entry,) = read_index(session / "0002.idx")
        assert entry.timestamp == START + timedelta(seconds=1)


class TestReader:
    def test_messages_records_and_anomalies(self, tmp_path: Path) -> None:
        session = _session(_record_session(tmp_path, max_file_bytes=1000))
        reader = SessionReader(session)
        assert reader.ended and reader.info is not None and reader.info["end"] is not None
        assert len(reader) == len(STATUSES)
        assert [number for number, _ in reader.entries()] == list(range(len(STATUSES)))
        for number in range(len(STATUSES)):
            header, payload = reader.frame(number)
            assert payload == bytes([number]) and header.source_ip == "192.0.2.1"
            assert reader.entry(number).status is STATUSES[number]

        anomalies = reader.anomalies()
        assert [(a.kind, a.message) for a in anomalies[:3]] == [
            (WARNING, 1), (DATAGRAMS_DROPPED, None), (ERROR, 3)  # in time order
        ]
        assert len([a for a in anomalies if a.message is not None]) == \
            STATUSES.count(Status.WARNING) + STATUSES.count(Status.ERROR)
        assert anomalies[1].timestamp_us == timestamp_us(START + timedelta(seconds=2.5))

    def test_reads_past_an_index_that_lacks_the_last_records(self, tmp_path: Path) -> None:
        session = _crashed_copy(_session(_record_session(tmp_path / "rec")), tmp_path / "copy")
        reader = SessionReader(session)
        assert not reader.ended
        assert len(reader) == len(STATUSES)  # the partial last frame is not a message
        last = len(STATUSES) - 1
        assert reader.frame(last)[1] == bytes([last])
        assert [e.status for _, e in reader.entries()] == STATUSES

    @pytest.mark.parametrize("split", [10**6, 120])  # one data file, or several
    def test_entries_from_a_message_number(self, tmp_path: Path, split: int) -> None:
        # 0.23.3: a live view asks only for the messages it has not read (/api/index?from=N).
        session = _session(_record_session(tmp_path / "rec", max_file_bytes=split))
        # A crash's copy: its last records only in the tail (the helper cuts the first data file).
        folders = [session] if split < 10**6 else [session, _crashed_copy(session, tmp_path / "copy")]
        assert split == 10**6 or len(list(session.glob("*.raw"))) > 1
        for folder in folders:
            reader = SessionReader(folder)
            every = list(reader.entries())
            for first in range(len(every) + 2):
                assert list(reader.entries(first)) == every[first:], (folder.name, first)

    def test_reads_a_session_without_index_files(self, tmp_path: Path) -> None:
        session = _session(_record_session(tmp_path))
        for path in session.glob("*.idx"):
            path.unlink()
        reader = SessionReader(session)
        assert len(reader) == len(STATUSES)
        assert reader.entry(3).status is Status.ERROR

    def test_removed_data_file(self, tmp_path: Path) -> None:
        session = _session(_record_session(tmp_path))
        reader = SessionReader(session)
        (session / "0001.raw").unlink()  # removed for the disk limit meanwhile
        with pytest.raises(RecordUnavailable):
            reader.frame(0)
        assert len(SessionReader(session)) == 0  # gone for new readers

    def test_reading_never_writes(self, tmp_path: Path) -> None:
        session = _crashed_copy(_session(_record_session(tmp_path / "rec")), tmp_path / "copy")
        before = {path.name: path.read_bytes() for path in session.iterdir()}
        reader = SessionReader(session)
        reader.anomalies()
        reader.frame(len(reader) - 1)
        reader.anomaly(1)
        assert {path.name: path.read_bytes() for path in session.iterdir()} == before


PARTIAL_FRAME = b"UR\x01\x00\x10\x00\x00\x00" + bytes(9)


def _crashed_copy(session: Path, config_directory: Path, name: str | None = None) -> Path:
    """A copy of a session as a crash leaves it: no end, index and data cut off."""
    copy = config_directory / (name or session.name)
    shutil.copytree(session, copy)
    index = copy / "0001.idx"
    size = index.stat().st_size
    os.truncate(index, size - 3 * RECORD_SIZE - 7)  # three entries lost, a fourth partial
    with (copy / "0001.raw").open("ab") as file:
        file.write(PARTIAL_FRAME)  # a frame cut off
    info = json.loads((copy / "session.json").read_text())
    info["end"] = None
    (copy / "session.json").write_text(json.dumps(info))
    return copy


class TestRepair:
    def test_next_start_repairs_a_session_that_ended_improperly(self, tmp_path: Path) -> None:
        clean = _session(_record_session(tmp_path / "a"))  # ended properly: left alone
        crashed = _crashed_copy(_session(_record_session(tmp_path / "rec")), tmp_path / "a",
                                name="20261109-140209")
        clean_files = {path.name: path.read_bytes() for path in clean.iterdir()}

        writer = SessionWriter(tmp_path / "a", 10**6, 100, clock=lambda: START)
        writer.start()
        assert writer.stop(timeout=60)
        assert writer.recovered_sessions == [crashed]
        assert {path.name: path.read_bytes() for path in clean.iterdir()} == clean_files

        index = read_index(crashed / "0001.idx")
        assert len(index) == len(STATUSES)
        assert (crashed / "0001.idx").stat().st_size == HEADER_SIZE + len(STATUSES) * RECORD_SIZE
        data = (crashed / "0001.raw").read_bytes()
        assert index[-1].end == len(data)

        info = json.loads((crashed / "session.json").read_text())
        assert info["end"] is None  # it still did not end properly
        assert info["recovered"]["records_indexed"] == 4  # three lost, one partial
        assert info["recovered"]["bytes_cut"] == len(PARTIAL_FRAME)
        assert info["counters"]["recorded"] == len(STATUSES)
        assert info["counters"]["errors"] == STATUSES.count(Status.ERROR)
        assert info["counters"]["warned"] == STATUSES.count(Status.WARNING)
        assert info["counters"]["dropped"] == 1

        again = SessionWriter(tmp_path / "a", 10**6, 100, clock=lambda: START)
        again.start()
        assert again.stop(timeout=60)
        assert again.recovered_sessions == []  # repaired once

    def test_missing_index_files_are_rebuilt(self, tmp_path: Path) -> None:
        crashed = _crashed_copy(_session(_record_session(tmp_path / "rec")), tmp_path / "a")
        (crashed / "0001.idx").unlink()
        writer = SessionWriter(tmp_path / "a", 10**6, 100, clock=lambda: START)
        writer.start()
        assert writer.stop(timeout=60)
        assert len(read_index(crashed / "0001.idx")) == len(STATUSES)


def test_session_killed_with_sigkill_is_readable_and_repaired(prepared, data_folder: Path) -> None:  # type: ignore[no-untyped-def]
    # The demo protocol with its schema (an ID check): a cut message stays an error of the
    # run; without an ID check it would go to the port's unmatched session (D-42).
    install_protocol(data_folder, "demo", DEMO_PARSER_PATH, PROJECT_ROOT / "schemas" / "demo" / "demo_protocol.ksy")
    port = free_udp_port()
    command = [sys.executable, "-m", "sirr", "run", "demo", "--port", str(port)]

    def start() -> tuple[subprocess.Popen[str], Path]:
        # UTF-8 both ways (on Windows the child and the test would use the code page)
        process = subprocess.Popen(command, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                   stderr=subprocess.PIPE, text=True, encoding="utf-8",
                                   env={**subprocess_env(), "PYTHONIOENCODING": "utf-8"})
        assert process.stdout is not None
        session = None
        for line in process.stdout:
            if line.startswith("Session: ") and session is None:  # the run's, then the unmatched one
                session = Path(line[len("Session: "):].strip())
            if line.startswith("Listening"):
                break
        assert session is not None
        return process, session

    first, session = start()
    try:
        payloads = [build_message(sequence=n) for n in range(40)] + [build_message(sequence=40)[:12]]
        udp_test_sender.send("127.0.0.1", port, iter(payloads), rate=1000, count=0)
        assert wait_until(lambda: _messages_now(session) == len(payloads), timeout=60)
    finally:
        first.kill()  # SIGKILL, or TerminateProcess on Windows: no shutdown at all
        first.wait()

    reader = SessionReader(session)  # readable before any repair
    assert not reader.ended and len(reader) == 41
    assert reader.record(40)["decode_status"] == "error"

    second, _ = start()
    second.kill()
    second.wait()
    info = json.loads((session / "session.json").read_text())
    assert info["end"] is None and "recovered" in info
    assert info["counters"]["recorded"] == 41 and info["counters"]["errors"] == 1
    assert len(SessionReader(session)) == 41


def _messages_now(session: Path) -> int:
    """The messages of a session another process records, or -1 while its files cannot be
    read (on Windows, refused for a moment while the writer replaces session.json)."""
    try:
        return len(SessionReader(session))
    except OSError:
        return -1


def _demo_session(directory: Path, demo_decoder: KaitaiDecoder, max_file_bytes: int = 10**6) -> Path:
    """Demo messages with a parser copy: modes change every 5 messages, message 7 is
    warned about, message 11 is cut off."""
    rules_file = directory.parent / f"{directory.name}-rules.ini"
    rules_file.write_text("[status.fault]\nexpected = false\n")
    rules = RuleEvaluator(load_rules(rules_file))
    writer = SessionWriter(directory, max_file_bytes, 100, clock=lambda: START,
                           parser_module=Path(DEMO_PARSER_PATH))
    writer.start()
    for n in range(20):
        payload = build_message(sequence=n, status=status_byte(n // 5, True, n == 7, 0))
        if n == 11:
            payload = payload[:12]
        packet = RawPacket(payload, START + timedelta(seconds=n), "192.0.2.7", 4000)
        writer.submit(process_packet(packet, demo_decoder, rules))
    assert writer.stop(timeout=60)
    return _session(writer)


class TestDecoding:
    def test_records_are_decoded_with_the_parser_copy(
        self, tmp_path: Path, demo_decoder: KaitaiDecoder
    ) -> None:
        session = _demo_session(tmp_path, demo_decoder)
        assert sorted(p.name for p in (session / "parser").iterdir()) == ["demo_protocol.py", "schema.ksy"]
        reader = SessionReader(session)
        record = reader.record(7)
        expected = record_for(process_packet(
            RawPacket(build_message(sequence=7, status=status_byte(1, True, True, 0)),
                      START + timedelta(seconds=7), "192.0.2.7", 4000), demo_decoder))
        assert {k: v for k, v in record.items() if k != "warnings"} == \
            {k: v for k, v in expected.items() if k != "warnings"}
        assert [w["field"] for w in record["warnings"]] == ["status.fault"]  # as recorded
        assert reader.record(8)["warnings"] == []
        broken = reader.record(11)
        assert broken["decode_status"] == "error" and broken["error"]["kind"] == "EndOfStreamError"
        assert "partial_fields" in broken

    def test_change_files_hold_every_change(
        self, tmp_path: Path, demo_decoder: KaitaiDecoder
    ) -> None:
        session = _demo_session(tmp_path, demo_decoder, max_file_bytes=4000)
        reader = SessionReader(session)
        assert reader.parts > 1
        for part in range(reader.parts):
            changes = reader.changes(part)
            start, end = reader.part_range(part)
            assert changes.covered == end - start
            decoded = [n for n in range(start, end) if reader.entry(n).status is not Status.ERROR]
            first = changes.events[0]
            assert first.full and first.position == decoded[0] - start  # each file stands alone
            state = dict(first.set)
            assert state == flatten(reader.fields(decoded[0]))
            events = {event.position: event for event in changes.events[1:]}
            previous = state
            for number in decoded[1:]:
                leaves = flatten(reader.fields(number))
                changed = {p: v for p, v in leaves.items() if previous.get(p) != v}
                event = events.get(number - start)
                assert (event.set if event else {}) == changed, number
                previous = leaves

    def test_missing_or_stale_change_files_are_rebuilt(
        self, tmp_path: Path, demo_decoder: KaitaiDecoder
    ) -> None:
        session = _demo_session(tmp_path, demo_decoder)
        written = (session / "0001.changes.jsonl").read_bytes()
        (session / "0001.changes.jsonl").unlink()
        assert SessionReader(session).changes(0).covered == 20
        # The same as recorded, but for the coverage lines ({"to": N}): the writer writes one
        # each time it syncs, so how many it wrote depends on how its thread took the records.
        assert _without_coverage((session / "0001.changes.jsonl").read_bytes()) == _without_coverage(written)

        stale = written.replace(b'"parser":"', b'"parser":"x', 1)
        (session / "0001.changes.jsonl").write_bytes(stale)
        SessionReader(session).changes(0)
        assert _without_coverage((session / "0001.changes.jsonl").read_bytes()) == _without_coverage(written)

    def test_two_rebuilds_of_one_change_file_at_once(
        self, tmp_path: Path, demo_decoder: KaitaiDecoder
    ) -> None:
        # Two viewer requests may rebuild the same change file at the same time.
        from sirr.recording.changes import read_changes, rebuild_changes

        session = _demo_session(tmp_path, demo_decoder)
        target = session / "0001.changes.jsonl"
        target.unlink()
        reader = SessionReader(session)
        parser_hash = reader._current_parser_hash()  # noqa: SLF001

        def decoded(inner: bool):  # type: ignore[no-untyped-def]
            for n in range(len(reader)):
                if not inner and n == 10:  # the other request, while this one writes
                    rebuild_changes(target, 1, parser_hash, decoded(True))
                yield n, reader._fields_or_none(n)  # noqa: SLF001

        rebuild_changes(target, 1, parser_hash, decoded(True))
        alone = target.read_bytes()
        target.unlink()
        rebuild_changes(target, 1, parser_hash, decoded(False))
        assert target.read_bytes() == alone
        assert read_changes(target).covered == len(reader)  # type: ignore[union-attr]
        assert sorted(p.name for p in session.iterdir() if p.suffix == ".tmp") == []

    def test_a_running_session_is_completed_in_memory(
        self, tmp_path: Path, demo_decoder: KaitaiDecoder
    ) -> None:
        session = _demo_session(tmp_path, demo_decoder)
        changes_file = session / "0001.changes.jsonl"
        lines = changes_file.read_bytes().splitlines(keepends=True)
        cut = b"".join(lines[:6])  # a writer is still on its way
        changes_file.write_bytes(cut)
        info = json.loads((session / "session.json").read_text())
        info["end"] = None
        (session / "session.json").write_text(json.dumps(info))
        reader = SessionReader(session)
        changes = reader.changes(0)
        assert changes.covered == 20 and changes_file.read_bytes() == cut  # not written
        assert [e.position for e in changes.events if "status.mode" in e.set][1:] == [5, 10, 15]


def _without_coverage(text: bytes) -> list[bytes]:
    """The lines of a change file without its coverage lines ({"to": N})."""
    return [line for line in text.splitlines() if not line.startswith(b'{"to":')]
