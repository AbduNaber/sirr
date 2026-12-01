"""The value filter (D-38 point 11): ``/api/value-matches``.

"Show only messages with this value" lists the messages in which one field (a concrete path)
has one value. The matches come from the change files (the value of a field in message N is
the value of its last change at or before N); they must equal a brute-force pass over the
decoded messages, for a session that ended and, counted on by its ``LiveSession`` (D-37), for
one that is recorded now: at every moment of a growing copy, also when the oldest data files
are removed for the disk limit.
"""

from __future__ import annotations

import json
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
from sirr.recording.changes import ChangeEvent, flatten
from sirr.recording.index import Status, data_files
from sirr.report import ReportServer, live as live_module, looks, queries
from sirr.report.live import LiveSession
from test_live import START, _get, _indexed, _moments, _record, _Replay, _results, _rules, _Writing

BIG = 2**63 + 5  # a u8 beyond 2^53: exact only as text


def _value_results(decoder: KaitaiDecoder, rules: Any, count: int) -> list[ProcessingResult]:
    """Demo messages with values of every kind: an enum (status.mode), bools, a 64-bit number
    (header.timestamp_ms), floats (samples[0].position.x), a string (device_name), an array
    whose third element comes and goes (samples[2].kind), an empty array (tags); decoding
    errors and an unmatched message among them."""
    results = []
    for n in range(count):
        samples = [DemoSample(value=n % 4, x=0.5 if n % 5 < 3 else 1.25, kind=1 + n % 2),
                   DemoSample(value=7, y=-2.5)]
        if n % 9 in (4, 5, 6):
            samples.append(DemoSample(channel=3, kind=3 if n % 2 else 2, value=11))
        payload = build_message(sequence=n, message_type=1 + n % 2, samples=tuple(samples),
                                timestamp_ms=BIG if n % 6 < 2 else BIG + 1,
                                device_name=b"SENSOR01" if n % 8 < 5 else b"OTHER",
                                tags=() if n % 7 == 3 else (1, n % 5),
                                status=status_byte(mode=(n // 10) % 4, active=n % 3 == 0, fault=False, reserved=0))
        packet = RawPacket(payload if n % 11 != 8 else payload[:12], START + timedelta(seconds=n / 4),
                           "192.0.2.1", 4000)
        result = process_packet(packet, decoder, rules)
        if n % 23 == 17:
            from sirr.core import DecodeStatus
            from sirr.decoding import TechnicalError

            result = ProcessingResult(packet, DecodeStatus.UNMATCHED, technical_error=TechnicalError(
                "ValidationNotEqualError", "not this protocol", 0, "/seq/0"))
        results.append(result)
    return results


def _brute(reader: SessionReader, path: str, value: Any) -> list[int]:
    """The matches by decoding every message (what the change files must give)."""
    found = []
    for number in range(len(reader)):
        fields = reader.fields_or_none(number)
        if fields is None:
            continue
        leaves = flatten(fields)
        if path in leaves and queries.same_value(leaves[path], value):
            found.append(number)
    return found


def _forward(ask: Any, query: dict[str, str]) -> list[int]:
    """Every page from message 0 on, one after the other."""
    found: list[int] = []
    begin = 0
    while True:
        page = ask({**query, "from": str(begin)})
        assert page["from"] == begin and page["to"] >= begin
        found += page["messages"]
        if page["to"] >= page["total"]:
            return found
        begin = page["to"]


def _backward(ask: Any, query: dict[str, str]) -> list[int]:
    """Every page from the end backwards (``last=1``, ``to=``), as the session tab fills its store."""
    found: list[int] = []
    end = None
    while True:
        page = ask({**query, "last": "1", **({"to": str(end)} if end is not None else {})})
        assert page["to"] == (page["total"] if end is None else end)
        found = page["messages"] + found
        if page["from"] == 0:
            return found
        end = page["from"]


def _ended(reader: SessionReader) -> Any:
    def ask(query: dict[str, str]) -> dict[str, Any]:
        return queries.value_page(queries.count_values(reader, *queries.value_choice(query)), query)
    return ask


def _text(value: Any) -> str:
    return json.dumps(value, separators=(",", ":"))


# (path, value) pairs of every kind; the values are those the demo messages have, and one
# that never occurs.
ASKED: list[tuple[str, Any]] = [
    ("status.mode", {"name": "running", "value": 2}),
    ("status.mode", {"name": "idle", "value": 0}),
    ("status.active", True),
    ("status.active", False),
    ("header.timestamp_ms", BIG),
    ("header.timestamp_ms", BIG + 1),
    ("samples[0].position.x", 1.25),
    ("samples[0].value", 3),
    ("samples[2].kind", {"name": "voltage", "value": 3}),
    ("device_name", "OTHER"),
    ("tags", []),
    ("header.message_type", {"name": "heartbeat", "value": 3}),  # never
]


@pytest.fixture
def small_pages(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(queries, "VALUE_PAGE", 4)


class TestCompare:
    def test_same_value_keeps_the_json_types(self) -> None:
        assert queries.same_value(True, True) and not queries.same_value(True, 1) and not queries.same_value(1, True)
        assert not queries.same_value(1, 1.0) and queries.same_value(1.5, 1.5)
        assert queries.same_value(BIG, json.loads(str(BIG))) and not queries.same_value(BIG, BIG + 1)
        assert not queries.same_value(BIG, float(BIG))  # a 64-bit number is not its nearest float
        assert queries.same_value({"name": "fault", "value": 3}, {"value": 3, "name": "fault"})
        assert not queries.same_value({"name": "fault", "value": 3}, {"name": "fault", "value": 2})
        assert not queries.same_value({"name": "fault", "value": 3}, "fault")
        assert queries.same_value([], []) and not queries.same_value([], "[]")
        assert queries.same_value("NaN", "NaN") and not queries.same_value("1", 1)

    def test_the_query(self) -> None:
        assert queries.value_choice({"field": "samples[1].kind", "value": '{"name":"x","value":1}'}) == \
            ("samples[1].kind", {"name": "x", "value": 1})
        assert queries.value_choice({"field": " status.mode ", "value": str(BIG)}) == ("status.mode", BIG)
        for bad in ({"value": "1"}, {"field": "samples[*].kind", "value": "1"}, {"field": "status.mode"},
                    {"field": "status.mode", "value": "fault"}, {"field": "samples[", "value": "1"}):
            with pytest.raises(queries.QueryError):
                queries.value_choice(bad)


def _event(position: int, values: dict[str, Any], full: bool = False, removed: tuple[str, ...] = ()) -> ChangeEvent:
    return ChangeEvent(position, values, removed, full)


class TestCounter:
    def test_runs_errors_and_removed_paths(self) -> None:
        counter = queries.ValueMatches("a", 1)
        counter.begin_file(1, 0)
        statuses = [Status.DECODED] * 12
        statuses[3] = Status.ERROR  # never a match, and never the previous message
        statuses[7] = Status.UNMATCHED
        events = {0: _event(0, {"a": 1, "b": 0}, full=True), 5: _event(5, {"a": 2}), 6: _event(6, {"a": 1}),
                  9: _event(9, {}, removed=("a",)), 11: _event(11, {"a": 1})}
        counter.feed(0, statuses, events.get)
        assert list(counter.starts) == [0, 4, 6, 8, 11] and list(counter.ends) == [3, 5, 7, 9, 12]
        page = counter.page(0)
        assert page == {"messages": [0, 1, 2, 4, 6, 8, 11], "from": 0, "to": 12, "count": 7, "messageCount": 7,
                        "total": 12}
        # The next data file starts with a full line: a path that is not in it has no value.
        counter.begin_file(2, 12)
        counter.feed(12, [Status.DECODED, Status.WARNING], {12: _event(0, {"b": 1}, full=True)}.get)
        assert counter.page(0)["count"] == 7 and counter.page(0)["total"] == 14
        counter.feed(14, [Status.WARNING], {14: _event(2, {"a": 1})}.get)
        assert counter.page(10)["messages"] == [11, 14]

    def test_pages_and_their_limits(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setattr(queries, "VALUE_PAGE", 3)
        counter = queries.ValueMatches("a", True)
        counter.begin_file(1, 0)
        values = [n % 4 != 1 for n in range(20)]
        events = {n: _event(n, {"a": v}, full=n == 0) for n, v in enumerate(values)}
        counter.feed(0, [Status.DECODED] * 20, events.get)
        every = [n for n, v in enumerate(values) if v]
        assert _forward(lambda q: queries.value_page(counter, q), {}) == every
        assert _backward(lambda q: queries.value_page(counter, q), {}) == every
        page = counter.page(0, 10, latest=True)
        assert page["messages"] == [6, 7, 8] and page["from"] == 6 and page["to"] == 10
        assert counter.page(5, 9) == {"messages": [6, 7, 8], "from": 5, "to": 9, "count": 15, "messageCount": 15,
                                      "total": 20}
        assert counter.page(30)["messages"] == [] and counter.page(4, 2)["messages"] == []

    def test_runs_over_the_limit_are_forgotten(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setattr(queries, "VALUE_RUNS", 4)
        counter = queries.ValueMatches("a", 0)
        counter.begin_file(1, 0)
        events = {n: _event(n, {"a": n % 2}, full=n == 0) for n in range(20)}  # a run for each even number
        counter.feed(0, [Status.DECODED] * 20, events.get)
        assert len(counter.starts) <= 4 and counter.count == 10
        page = counter.page(0)
        assert page["messages"] == [n for n in range(page["forgotten"], 20) if n % 2 == 0] and page["forgotten"] > 0
        assert _backward(lambda q: queries.value_page(counter, q), {}) == page["messages"]

    def test_the_oldest_files_removed(self) -> None:
        counter = queries.ValueMatches("a", 1)
        number = 0
        for file in (1, 2, 3):
            counter.begin_file(file, number)
            events = {number: _event(0, {"a": 1}, full=True), number + 3: _event(3, {"a": 0})}
            counter.feed(number, [Status.DECODED] * 5, events.get)
            number += 5
        assert counter.page(0)["messages"] == [0, 1, 2, 5, 6, 7, 10, 11, 12]
        counter.remove_files([1])
        assert counter.page(0) == {"messages": [0, 1, 2, 5, 6, 7], "from": 0, "to": 10, "count": 6,
                                   "messageCount": 6, "total": 10}
        counter.remove_files([2, 3])
        assert counter.page(0)["messages"] == [] and counter.page(0)["total"] == 0
        counter.begin_file(4, 15)
        counter.feed(15, [Status.DECODED] * 2, {15: _event(0, {"a": 1}, full=True)}.get)
        assert counter.page(0)["messages"] == [0, 1] and counter.page(0)["count"] == 2


class TestEndedSession:
    def test_equal_to_decoding_every_message(self, tmp_path: Path, demo_decoder: KaitaiDecoder) -> None:
        rules, described = _rules(tmp_path)
        directory = _record(tmp_path / "s", _value_results(demo_decoder, rules, 90), 4000, described)
        reader = SessionReader(directory)
        assert reader.parts >= 3 and reader.ended
        statuses = {entry.status for _, entry in reader.entries()}
        assert {Status.ERROR, Status.UNMATCHED, Status.WARNING} <= statuses
        ask = _ended(reader)
        for path, value in ASKED:
            query = {"field": path, "value": _text(value)}
            expected = _brute(reader, path, value)
            assert (path, value, ask(query)["messages"]) == (path, value, expected)
            assert ask(query)["count"] == ask(query)["messageCount"] == len(expected)
            assert ask(query)["total"] == len(reader)
            if path == "header.message_type":
                assert expected == []
            else:
                assert 0 < len(expected) < len(reader), (path, value)

    def test_pages_across_the_data_files(self, tmp_path: Path, demo_decoder: KaitaiDecoder, small_pages: None) -> None:
        rules, described = _rules(tmp_path)
        directory = _record(tmp_path / "s", _value_results(demo_decoder, rules, 70), 4000, described)
        reader = SessionReader(directory)
        ask = _ended(reader)
        for path, value in ASKED:
            query = {"field": path, "value": _text(value)}
            expected = _brute(reader, path, value)
            assert _forward(ask, query) == expected, path
            assert _backward(ask, query) == expected, path
            for part in range(reader.parts):  # a page from and to a border of the data files
                start, _ = reader.part_range(part)
                page = ask({**query, "from": str(max(0, start - 2)), "to": str(start + 2)})
                assert page["messages"] == [n for n in expected if max(0, start - 2) <= n < start + 2][:4]

    def test_the_server_answers_and_keeps_it(self, data_folder: Path, demo_decoder: KaitaiDecoder) -> None:
        recordings = data_folder / "recordings"
        recordings.mkdir(parents=True)
        rules, described = _rules(data_folder)
        directory = _record(recordings / "d@5005", _value_results(demo_decoder, rules, 60), 4000, described)
        path = directory.relative_to(recordings).as_posix()
        server = ReportServer(recordings)
        server.start()
        try:
            reader = SessionReader(directory)
            for field, value in ASKED[:5]:
                got = _get(server, "value-matches", path=path, field=field, value=_text(value))
                assert got["messages"] == _brute(reader, field, value)
            # A 64-bit value as the client sends it: the JSON text of /api/message.
            text = _get(server, "message", raw=True, path=path, n=0).decode()
            assert f'"timestamp_ms":{BIG}' in text
            assert _get(server, "value-matches", path=path, field="header.timestamp_ms",
                        value=str(BIG))["messages"] == _brute(reader, "header.timestamp_ms", BIG)
            kept = [key for key in server._charts if key[1].startswith("value ")]  # noqa: SLF001
            assert len(kept) == 5  # the counts of an ended session are kept (like charts)
            for bad in ({"field": "samples[*].kind", "value": "1"}, {"field": "status.mode", "value": "fault"},
                        {"field": "status.mode"}):
                import urllib.error

                with pytest.raises(urllib.error.HTTPError) as error:
                    _get(server, "value-matches", path=path, **bad)
                assert error.value.code == 404
            # The look of a session tab: the value part, as the rule part.
            look = {"path": path, "from": 0, "value": {"field": "status.active", "value": "true", "last": "1"}}
            answer = looks.decode(_get(server, "live", raw=True, looks=json.dumps([look])))[0][0]
            assert answer["value"]["messages"] == _brute(reader, "status.active", True)
        finally:
            server.stop()


def _assert_values(live: LiveSession, directory: Path, moment: str, synced: bool = True) -> None:
    """Every page of the LiveSession equals the one of a count of the indexed messages from the
    files, and every match of a brute-force pass. ``synced``: each message has its own lines,
    so every moment is counted on."""
    reader = _indexed(directory)
    for path, value in ASKED:
        query = {"field": path, "value": _text(value)}
        try:
            got = live.value_matches(path, value, query)
        except live_module.CannotCount:
            assert not synced, (moment, path)
            continue  # read from the files by the server (a change file not current)
        expected = queries.value_page(queries.count_values(reader, path, value), query)
        assert got == expected, (moment, path)
        every = _brute(reader, path, value)

        def ask(asked: dict[str, str], path: str = path, value: Any = value) -> dict[str, Any]:
            return live.value_matches(path, value, asked)

        assert _forward(ask, query) == every, (moment, path)
        assert _backward(ask, query) == every, (moment, path)


@pytest.mark.slow  # compares every answer at every moment: seconds each
class TestLiveSession:
    @pytest.fixture(autouse=True)
    def _every_value_followed(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setattr(live_module, "VALUES_FOLLOWED", len(ASKED))

    def test_while_it_grows_over_several_data_files(self, tmp_path: Path, demo_decoder: KaitaiDecoder,
                                                    small_pages: None) -> None:
        rules, described = _rules(tmp_path)
        source = _record(tmp_path / "source", _value_results(demo_decoder, rules, 50), 4000, described, synced=True)
        replay = _Replay(source, tmp_path / "copy" / "20261127-090000")
        assert len(replay.groups) >= 3
        live = LiveSession(replay.target)
        for moment in _moments(replay):
            _assert_values(live, replay.target, moment)
        followers = [f for key, f in live._followers.items() if key[0] == "value"]  # noqa: SLF001
        assert len(followers) == len(ASKED)
        # Cost follows what is new: asked again with nothing new, no byte is read.
        before = live.followed_bytes()
        _assert_values(live, replay.target, "again")
        assert live.followed_bytes() == before

    def test_the_oldest_data_files_removed_for_the_disk_limit(self, tmp_path: Path, demo_decoder: KaitaiDecoder) -> None:
        rules, described = _rules(tmp_path)
        source = _record(tmp_path / "source", _value_results(demo_decoder, rules, 110), 3000, described, synced=True)
        replay = _Replay(source, tmp_path / "copy" / "20261127-090000")
        assert len(replay.groups) >= 6
        live = LiveSession(replay.target)
        for moment in _moments(replay, keep=2):
            before = live.followed_bytes()
            _assert_values(live, replay.target, moment)
            if moment.startswith("removed") and moment.endswith("frames"):
                assert live.followed_bytes() == before, moment  # the files left are not read again
        followers = [f for key, f in live._followers.items() if key[0] == "value"]  # noqa: SLF001
        assert all(f.removals >= 4 and f.fallbacks == 0 for f in followers)
        assert data_files(replay.target)[0][0] >= 5

    def test_written_in_batches(self, tmp_path: Path, demo_decoder: KaitaiDecoder) -> None:
        """A writer that wrote its lines in batches: some moments cannot be counted on (the
        server reads them from the files); the others are equal."""
        rules, described = _rules(tmp_path)
        source = _record(tmp_path / "source", _results(demo_decoder, rules, 50), 4000, described)
        replay = _Replay(source, tmp_path / "copy" / "20261127-090000")
        live = LiveSession(replay.target)
        for moment in _moments(replay):
            _assert_values(live, replay.target, moment, synced=False)

    def test_through_the_server_and_a_look(self, data_folder: Path, demo_decoder: KaitaiDecoder) -> None:
        writing = _Writing(data_folder, demo_decoder)
        server = ReportServer(writing.recordings)
        server.start()
        try:
            writing.send(40)
            assert wait_until(writing.settled, 60)
            query = {"field": "status.active", "value": "true"}
            got = _get(server, "value-matches", path=writing.path, **query)
            assert writing.session in server._live  # noqa: SLF001
            reader = SessionReader(writing.session)
            assert got["messages"] == _brute(reader, "status.active", True) and got["total"] == 40
            live = server._live[writing.session]  # noqa: SLF001
            assert ("value", "status.active", "true") in live._followers  # noqa: SLF001
            look = {"path": writing.path, "from": 40, "value": {**query, "from": got["to"]}}
            writing.send(20)
            assert wait_until(writing.settled, 60)
            answer = looks.decode(_get(server, "live", raw=True, looks=json.dumps([look])))[0][0]
            reader = SessionReader(writing.session)
            assert answer["value"]["messages"] == [n for n in _brute(reader, "status.active", True) if n >= 40]
            assert answer["value"]["total"] == 60
        finally:
            server.stop()
            writing.writer.stop(60)


def test_a_look_moves_a_value_page_by_the_messages_removed() -> None:
    look = looks.parse(json.dumps([{"path": "p", "from": 50, "first": 1,
                                    "value": {"field": "a", "value": "1", "from": 40}}]))[0]
    assert look.value == {"field": "a", "value": "1", "from": "40"}
    plan = looks.plan(look, 30, 2, looks.INDEX_LIMIT, removed=25)
    assert plan.value == {"field": "a", "value": "1", "from": "15"} and plan.removed == 25
    with pytest.raises(queries.QueryError):
        looks.parse(json.dumps([{"path": "p", "value": {"field": "a[*]", "value": "1"}}]))
