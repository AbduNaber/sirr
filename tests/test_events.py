"""The events of Go to (D-41 point 4; D-45 point 1): ``/api/events``.

g lists the changes of enum and boolean fields (the session's schema copy says which), every
message with warnings, the gaps in reception and the drop events. A request asks for a window
around a message (``sirr.report.events.window``): the events before it and from it on, read
from the index, change and anomaly files with a bounded amount of work, and where to go on.
The windows must equal a brute-force pass over the decoded messages, in both directions, for
a session that ended and for one that is recorded now (D-37: the server holds no list).
"""

from __future__ import annotations

import json
import shutil
import urllib.error
from datetime import timedelta
from pathlib import Path
from typing import Any

import pytest

from conftest import wait_until
from demo_messages import DemoSample, build_message, status_byte
from sirr.core import ProcessingResult, process_packet
from sirr.decoding import KaitaiDecoder
from sirr.network import RawPacket
from sirr.recording import SessionReader
from sirr.recording.changes import changes_path, flatten
from sirr.recording.index import Status, data_files
from sirr.recording.reader import _timestamp_us
from sirr.recording.session import PARSER_DIRECTORY
from sirr.report import ReportServer, events, queries
from sirr.report.live import LiveSession
from test_live import START, _get, _indexed, _moments, _record, _Replay, _rules, _Writing

GAP = 5_000_000


def _event_results(decoder: KaitaiDecoder, rules: Any, count: int, pause_at: int = 30) -> list[ProcessingResult]:
    """Demo messages whose enum (status.mode, samples[*].kind) and booleans (status.active,
    status.fault) change, numbers that break a rule (samples[*].value above 10) with changing
    values, decoding errors, and a pause of 20 s before message ``pause_at``."""
    results = []
    for n in range(count):
        samples = [DemoSample(value=n % 4 + (9 if n % 13 in (5, 6) else 0), kind=1 + (n // 7) % 2), DemoSample(value=7)]
        if n % 9 in (4, 5, 6):
            samples.append(DemoSample(channel=3, kind=3, value=11 + n % 3))
        payload = build_message(sequence=n, samples=tuple(samples),
                                status=status_byte(mode=(n // 10) % 4, active=n % 3 == 0, fault=n // 25 % 2 == 1, reserved=0))
        at = START + timedelta(seconds=n / 4 + (20 if n >= pause_at else 0))
        packet = RawPacket(payload if n % 11 != 8 else payload[:12], at, "192.0.2.1", 4000)
        results.append(process_packet(packet, decoder, rules))
    return results


def _brute(reader: SessionReader, gap_us: int = GAP, ended: bool = True) -> list[dict[str, Any]]:
    """The events by decoding every message (what the windows must give), in message order: a
    change compares with the decoded message before (at most EVENT_LOOKBACK before), a gap with
    the message before, every warned message is one event, a drop is at the first message
    received after the message before its time (an ended session's last message takes those
    after it)."""
    fields = events.EventFields.of(reader.directory)
    drops = sorted(t for t in (_drop(e) for e in reader.events()) if t is not None)
    found: list[dict[str, Any]] = []
    before: dict[str, Any] | None = None
    last_decoded: int | None = None
    previous_ts: int | None = None
    total = len(reader)
    for number, entry in reader.entries():
        ts = entry.timestamp_us
        if previous_ts is not None and ts - previous_ts > gap_us:
            found.append({"n": number, "ts": ts, "kind": "gap", "seconds": round((ts - previous_ts) / 1e6, 3)})
        for at, count, what in drops:
            if (previous_ts is None or at > previous_ts) and (at <= ts or (ended and number == total - 1)):
                found.append({"n": number, "ts": at, "kind": "drop", "count": count, "what": what})
        previous_ts = ts
        if entry.status.decoded:
            values = {p: v for p, v in flatten(reader.fields(number) or {}).items() if fields.kind(p, v) is not None}
            if before is not None and last_decoded is not None and number - last_decoded <= events.EVENT_LOOKBACK:
                for path, value in values.items():
                    if path in before and not queries.same_value(before[path], value):
                        found.append({"n": number, "ts": ts, "kind": "change", "field": path, "from": before[path], "to": value})
            before, last_decoded = values, number
        if entry.status is Status.WARNING:
            keys = queries.warning_keys(reader.anomaly(number))
            if keys:
                found.append({"n": number, "ts": ts, "kind": "warning", "field": keys[0][0], "message": keys[0][1],
                              "more": len(keys) - 1})
    return _ordered(found)


def _drop(event: dict[str, Any]) -> tuple[int, int, str] | None:
    if event.get("event") not in events.DROP_EVENTS:
        return None
    ts = _timestamp_us(event["timestamp"])
    assert ts is not None
    return ts, int(event.get("count", 1)), "datagrams" if event["event"] == "datagrams_dropped" else "records"


def _ordered(found: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return sorted(found, key=lambda e: (e["n"], e["kind"], e.get("field", ""), e["ts"]))


def _window(reader: SessionReader, at: int | None, before: int, after: int, live: bool = False,
            gap_us: int = GAP) -> dict[str, Any]:
    return events.window(reader, events.EventFields.of(reader.directory), gap_us, at, before, after,
                         events.DropIndex.read(reader.directory), live=live)


def _all(reader: SessionReader, live: bool = False, gap_us: int = GAP) -> list[dict[str, Any]]:
    return list(events.events_of(reader, events.EventFields.of(reader.directory), gap_us,
                                 events.DropIndex.read(reader.directory), live=live))


def _ended_session(tmp_path: Path, decoder: KaitaiDecoder, count: int = 90, max_file_bytes: int = 4000) -> Path:
    rules, described = _rules(tmp_path)
    return _record(tmp_path / "s", _event_results(decoder, rules, count), max_file_bytes, described)


def _check_window(answer: dict[str, Any], expected: list[dict[str, Any]], at: int, before: int, after: int) -> None:
    """A window lists every event of its messages ``from`` to ``to - 1`` and no other; it stops
    at the message that gave the ``after``-th event (and before the one that would pass
    ``before``), or at the end."""
    start, to = answer["from"], answer["to"]
    assert start <= at <= to or (after == 0 and to == at)
    assert _ordered(answer["events"]) == [e for e in expected if start <= e["n"] < to]
    later = [e for e in expected if e["n"] >= at]
    if after == 0:
        assert to == at
    elif answer["later"]:
        assert len([e for e in later if e["n"] < to - 1]) < after <= len([e for e in later if e["n"] < to])
    else:
        assert to == answer["messages"]
    earlier = [e for e in expected if e["n"] < at]
    listed = [e for e in earlier if e["n"] >= start]
    assert len(listed) <= max(before, len([e for e in earlier if e["n"] == start]))
    if answer["earlier"] and before:
        assert len([e for e in earlier if e["n"] >= start - 1]) > before
    assert answer["earlier"] == (start > 0) and answer["later"] == (to < answer["messages"])


class TestFields:
    def test_the_schema_says_which_fields(self, tmp_path: Path, demo_decoder: KaitaiDecoder) -> None:
        rules, described = _rules(tmp_path)
        directory = _record(tmp_path / "s", _event_results(demo_decoder, rules, 5), 100_000, described)
        fields = events.EventFields.of(directory)
        assert fields.schema is not None and not fields.none
        assert fields.kind("status.mode", 3) == "enum" and fields.kind("samples[2].kind", 1) == "enum"
        assert fields.kind("status.active", True) == "boolean" and fields.kind("status.fault", False) == "boolean"
        # A number is never an event field, also when it looks like an enum or a boolean.
        assert fields.kind("samples[0].value", True) is None and fields.kind("header.sequence", {"name": "a", "value": 1}) is None
        # Without a schema copy: by the recorded value.
        (directory / PARSER_DIRECTORY / events.SCHEMA_COPY).unlink()
        fields = events.EventFields.of(directory)
        assert fields.schema is None and not fields.none
        assert fields.kind("x", True) == "boolean" and fields.kind("x", {"name": "a", "value": 1}) == "enum"
        assert fields.kind("x", 1) is None and fields.kind("x", {"name": "a"}) is None


class TestDrops:
    def test_kept_as_times_and_read_again_over_the_limit(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setattr(events, "DROPS_INDEXED", 4)
        lines = [{"timestamp": (START + timedelta(seconds=n)).isoformat(), "event": kind, "count": n + 1}
                 for n, kind in enumerate(["datagrams_dropped", "records_dropped", "session_note"] * 3)]
        (tmp_path / "events.jsonl").write_text("".join(json.dumps(line) + "\n" for line in lines), encoding="utf-8")
        index = events.DropIndex.read(tmp_path)
        us = [_timestamp_us(line["timestamp"]) for line in lines]
        drops = [(us[n], n + 1, n % 3 == 1) for n in range(9) if n % 3 != 2]
        assert len(index.times) <= 4 and index.forgotten_until is not None  # the oldest forgotten
        assert index.between(None, None) == drops  # and read from events.jsonl again
        assert index.between(us[0], us[4]) == drops[1:4] and index.between(us[7], None) == []
        late = {"timestamp": (START - timedelta(seconds=1)).isoformat(), "event": "datagrams_dropped", "count": 50}
        with (tmp_path / "events.jsonl").open("a", encoding="utf-8") as file:
            file.write(json.dumps(late) + "\n")
        index.add(late)  # a time before the others (as a LiveSession reads the line): in its place, once
        assert index.between(None, us[0]) == [(_timestamp_us(late["timestamp"]), 50, False), drops[0]]
        assert index.between(None, None)[2:] == drops[1:]


class TestEndedSession:
    def test_equal_to_decoding_every_message(self, tmp_path: Path, demo_decoder: KaitaiDecoder) -> None:
        directory = _ended_session(tmp_path, demo_decoder)
        reader = SessionReader(directory)
        assert reader.parts >= 3 and reader.ended
        expected = _brute(reader)
        assert _ordered(_all(reader)) == expected
        assert {event["kind"] for event in expected} == {"change", "warning", "gap", "drop"}
        assert [e["n"] for e in expected if e["kind"] == "gap"] == [30]
        assert {e["field"] for e in expected if e["kind"] == "change"} >= {"status.mode", "status.active", "status.fault"}
        assert not {e["field"] for e in expected if e["kind"] == "change"} & {"header.sequence", "samples[0].value"}
        # Every warned message is one event (D-45 point 1), not only the first of each rule.
        warned = [n for n, entry in reader.entries() if entry.status is Status.WARNING]
        assert len(warned) > 10 and [e["n"] for e in expected if e["kind"] == "warning"] == warned
        assert any(e["more"] for e in expected if e["kind"] == "warning")  # two warnings: the first, +1
        # Without the schema copy, the recorded values say which fields: the same here.
        shutil.copy(directory / PARSER_DIRECTORY / events.SCHEMA_COPY, tmp_path / "schema.ksy")
        (directory / PARSER_DIRECTORY / events.SCHEMA_COPY).unlink()
        assert _ordered(_all(SessionReader(directory))) == expected

    def test_windows_in_both_directions(self, tmp_path: Path, demo_decoder: KaitaiDecoder) -> None:
        directory = _ended_session(tmp_path, demo_decoder)
        reader = SessionReader(directory)
        expected = _brute(reader)
        total = len(reader)
        for at in (0, 1, 7, 29, 30, 31, 45, 63, total - 1, total):
            for before, after in ((0, 5), (5, 0), (3, 3), (1, 1), (40, 40), (500, 500)):
                answer = _window(reader, at, before, after)
                _check_window(answer, expected, at, before, after)
                assert answer["messages"] == total and answer["gap"] == 5.0 and not answer["live"]
                assert answer["first"] == data_files(directory)[0][0]
        # No message given: the end (the latest events before it).
        answer = _window(reader, None, 10, 10)
        assert answer["to"] == total and not answer["later"]
        _check_window(answer, expected, total, 10, 10)

    def test_the_cursor_goes_on_to_the_end_and_to_the_start(self, tmp_path: Path, demo_decoder: KaitaiDecoder) -> None:
        directory = _ended_session(tmp_path, demo_decoder)
        reader = SessionReader(directory)
        expected = _brute(reader)
        middle = len(reader) // 2
        first = _window(reader, middle, 4, 4)
        found = list(first["events"])
        answer = first
        while answer["later"]:
            answer = _window(reader, answer["to"], 0, 4)
            found += answer["events"]
        answer = first
        while answer["earlier"]:
            answer = _window(reader, answer["from"], 4, 0)
            found = answer["events"] + found
        assert _ordered(found) == expected
        assert [(e["n"], e["kind"]) for e in found] == [(e["n"], e["kind"]) for e in sorted(found, key=lambda e: e["n"])]

    def test_the_work_of_a_request_is_bounded(self, tmp_path: Path, demo_decoder: KaitaiDecoder,
                                              monkeypatch: pytest.MonkeyPatch) -> None:
        directory = _ended_session(tmp_path, demo_decoder, count=120)
        reader = SessionReader(directory)
        expected = _brute(reader)
        monkeypatch.setattr(events, "EVENTS_WORK", 9)
        monkeypatch.setattr(events, "SEGMENT", 4)
        at, found, requests = 0, [], 0
        while True:
            answer = _window(reader, at, 0, 500)
            assert answer["to"] - at <= 9  # never more messages than the budget
            found += answer["events"]
            requests += 1
            if not answer["later"]:
                break
            at = answer["to"]
        assert _ordered(found) == expected and requests >= len(reader) // 9
        at, found = len(reader), []
        while at > 0:
            answer = _window(reader, at, 500, 0)
            assert 0 < at - answer["from"] <= 9 or answer["from"] == 0
            found = answer["events"] + found
            at = answer["from"]
        assert _ordered(found) == expected
        # The bytes of lines read too: one stretch at least, then it stops.
        monkeypatch.setattr(events, "EVENTS_WORK", 10_000)
        monkeypatch.setattr(events, "EVENTS_BYTES", 300)
        answer = _window(reader, 0, 0, 500)
        assert 0 < answer["to"] < len(reader) and answer["later"]
        # Before a message: the first stretch (SEGMENT or twice the events asked) is always read
        # whole, so that a request goes on; the next ones stop when the bytes are spent.
        monkeypatch.setattr(events, "SEGMENT", 8)
        answer = _window(reader, len(reader), 4, 0)
        assert len(reader) - 8 <= answer["from"] < len(reader) and answer["earlier"]
        assert _ordered(answer["events"]) == [e for e in expected if e["n"] >= answer["from"]]

    def test_one_message_with_more_events_than_asked(self, tmp_path: Path, demo_decoder: KaitaiDecoder) -> None:
        directory = _ended_session(tmp_path, demo_decoder)
        reader = SessionReader(directory)
        expected = _brute(reader)
        counts: dict[int, int] = {}
        for event in expected:
            counts[event["n"]] = counts.get(event["n"], 0) + 1
        crowded = max(counts, key=lambda n: counts[n])
        assert counts[crowded] >= 3
        later = _window(reader, crowded, 0, 1)
        assert later["to"] == crowded + 1 and len(later["events"]) == counts[crowded]
        earlier = _window(reader, crowded + 1, 1, 0)
        assert earlier["from"] == crowded and len(earlier["events"]) == counts[crowded]

    def test_a_long_session_reads_only_its_window(self, tmp_path: Path, demo_decoder: KaitaiDecoder,
                                                  monkeypatch: pytest.MonkeyPatch) -> None:
        # One data file of 3,000 messages: a window in the middle reads its change and anomaly
        # lines from a binary search, and decodes one message (the values before it).
        rules, described = _rules(tmp_path)
        directory = _record(tmp_path / "s", _event_results(demo_decoder, rules, 3000), 10_000_000, described)
        reader = SessionReader(directory)
        assert reader.parts == 1
        decoded: list[int] = []

        class Counting(events._Look):  # noqa: SLF001
            def values_of(self, number: int) -> dict[str, Any]:
                decoded.append(number)
                return super().values_of(number)

        monkeypatch.setattr(events, "_Look", Counting)
        answer = _window(reader, 2000, 5, 5)
        # the message before 2000 (1999 did not decode: n % 11 == 8) and before the stretch read before it
        assert decoded == [1998, 2000 - max(events.SEGMENT, 10) - 1]
        assert reader._parts[0].anomalies is None  # noqa: SLF001 (the anomaly file was not read whole)
        _check_window(answer, _brute(SessionReader(directory)), 2000, 5, 5)
        assert answer["to"] - answer["from"] < 200

    def test_a_change_file_made_again(self, tmp_path: Path, demo_decoder: KaitaiDecoder) -> None:
        directory = _ended_session(tmp_path, demo_decoder)
        reader = SessionReader(directory)
        expected = _brute(reader)
        for _, data_file in data_files(directory)[1:3]:
            changes_path(data_file).unlink()  # gone: made again from the data file
        path = changes_path(data_files(directory)[0][1])
        path.write_bytes(path.read_bytes().replace(b'"parser":"', b'"parser":"other', 1))  # another parser
        assert _ordered(_all(SessionReader(directory))) == expected

    def test_the_server_answers(self, data_folder: Path, demo_decoder: KaitaiDecoder) -> None:
        recordings = data_folder / "recordings"
        recordings.mkdir(parents=True)
        rules, described = _rules(data_folder)
        directory = _record(recordings / "d@5005", _event_results(demo_decoder, rules, 60), 4000, described)
        path = directory.relative_to(recordings).as_posix()
        server = ReportServer(recordings)
        server.start()
        try:
            reader = SessionReader(directory)
            expected = _brute(reader)
            got = _get(server, "events", path=path)  # the end, EVENTS_WINDOW before it
            assert got["to"] == len(reader) and _ordered(got["events"]) == expected[-events.EVENTS_WINDOW:]
            got = _get(server, "events", path=path, at="20", before="3", after="3")
            _check_window(got, expected, 20, 3, 3)
            assert len(_get(server, "events", path=path, at="0", before="0", after="500", gap="0.1")["events"]) \
                > len([e for e in expected if e["n"] < 60])
            # Only the drop events are kept, like charts; no list of events.
            assert [key[1] for key in server._charts] == ["drops"]  # noqa: SLF001
            # The client's first data file: another one now says reset (it reads again).
            assert "reset" not in _get(server, "events", path=path, first=str(got["first"]))
            assert _get(server, "events", path=path, first=str(got["first"] - 1))["reset"] is True
            for bad in ({"gap": "x"}, {"gap": "0"}, {"gap": "-1"}, {"at": "a"}, {"before": "-1"}, {"after": "x"}):
                with pytest.raises(urllib.error.HTTPError) as error:
                    _get(server, "events", path=path, **bad)
                assert error.value.code == 404
        finally:
            server.stop()


def _assert_live(live: LiveSession, directory: Path, moment: str) -> None:
    """A window of the LiveSession equals the window of the indexed messages read from the
    files, and a brute-force pass over them."""
    reader = _indexed(directory)
    expected = _brute(reader, ended=False)
    for at, before, after in ((None, 6, 6), (len(reader) // 2, 3, 3), (0, 0, 500)):
        got = live.events(GAP, at, before, after)
        assert got == {**_window(reader, at, before, after, live=True)}, moment
        if at is not None:
            _check_window(got, expected, at, before, after)
        assert got["live"] and got["messages"] == len(reader), moment


@pytest.mark.slow  # compares every answer at every moment: seconds each
class TestLiveSession:
    def test_while_it_grows_over_several_data_files(self, tmp_path: Path, demo_decoder: KaitaiDecoder) -> None:
        rules, described = _rules(tmp_path)
        source = _record(tmp_path / "source", _event_results(demo_decoder, rules, 50), 4000, described, synced=True)
        replay = _Replay(source, tmp_path / "copy" / "20261127-090000")
        assert len(replay.groups) >= 3
        live = LiveSession(replay.target)
        for moment in _moments(replay):
            _assert_live(live, replay.target, moment)
        assert not [key for key in live._followers if key[0] == "events"]  # noqa: SLF001 (nothing is followed)

    def test_the_window_grows_at_the_end(self, tmp_path: Path, demo_decoder: KaitaiDecoder) -> None:
        rules, described = _rules(tmp_path)
        source = _record(tmp_path / "source", _event_results(demo_decoder, rules, 50), 4000, described, synced=True)
        replay = _Replay(source, tmp_path / "copy" / "20261127-090000")
        live = LiveSession(replay.target)
        moments = _moments(replay)
        for moment in moments:
            if "complete" in moment and _indexed(replay.target).parts >= 2:
                break
        answer = live.events(GAP, 0, 0, 500)
        found, at = list(answer["events"]), answer["to"]
        assert not answer["later"] and at == answer["messages"] > 0
        for _ in moments:  # the rest of the session comes; the client asks from where it stopped
            answer = live.events(GAP, at, 0, 500)
            found += answer["events"]
            at = answer["to"]
        assert _ordered(found) == _brute(_indexed(replay.target), ended=False)

    def test_the_oldest_data_files_removed_for_the_disk_limit(self, tmp_path: Path, demo_decoder: KaitaiDecoder) -> None:
        rules, described = _rules(tmp_path)
        source = _record(tmp_path / "source", _event_results(demo_decoder, rules, 110), 3000, described, synced=True)
        replay = _Replay(source, tmp_path / "copy" / "20261127-090000")
        live = LiveSession(replay.target)
        known: dict[str, Any] | None = None
        shifted = 0
        for moment in _moments(replay, keep=2):
            reader = _indexed(replay.target)
            got = live.events(GAP, None, 8, 0)
            assert got["messages"] == len(reader), moment
            assert _ordered(got["events"]) == [e for e in _brute(reader, ended=False) if e["n"] >= got["from"]], moment
            if known is not None and known["first"] is not None and got["first"] != known["first"]:
                # A client with the old numbers: its message is moved by the messages removed.
                old = live.events(GAP, known["messages"], 8, 0, known["first"])
                assert old["removed"] > 0 and old["first"] == got["first"], moment
                assert old["events"] == live.events(GAP, max(0, known["messages"] - old["removed"]), 8, 0)["events"]
                shifted += 1
            known = got
        assert shifted >= 3

    def test_through_the_server(self, data_folder: Path, demo_decoder: KaitaiDecoder) -> None:
        writing = _Writing(data_folder, demo_decoder)
        (data_folder / ".running" / "d@5005.json").write_text(json.dumps({"no_data_timeout": 0.1}), encoding="utf-8")
        server = ReportServer(writing.recordings)
        server.start()
        try:
            writing.send(40)
            assert wait_until(writing.settled, 60)
            got = _get(server, "events", path=writing.path, at="0", before="0", after="500")
            assert writing.session in server._live  # noqa: SLF001
            # While it records, a gap is the run's NO DATA timeout (0.1 s): 0.25 s between messages.
            assert got["gap"] == 0.1 and got["messages"] == 40 and got["live"] and not got["later"]
            assert len([e for e in got["events"] if e["kind"] == "gap"]) == 39
            writing.send(20)
            assert wait_until(writing.settled, 60)
            more = _get(server, "events", path=writing.path, at=str(got["to"]), before="0", after="500", gap="5")
            assert more["messages"] == 60 and more["from"] == 40
            whole = _get(server, "events", path=writing.path, at="0", before="0", after="500", gap="5")
            assert _ordered(whole["events"]) == _brute(SessionReader(writing.session), ended=False)
            assert whole["events"][-len(more["events"]):] == more["events"] if more["events"] else True
        finally:
            server.stop()
            writing.writer.stop()
