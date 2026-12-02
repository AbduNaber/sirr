"""``LiveSession`` (D-37): a session that is recorded now, followed by the report server.

The answers of a LiveSession must be those of a ``SessionReader`` for the same files. The
main test grows a copy of a recorded session in the order the writer makes things visible
(frames, then anomaly and change lines, then index entries; cut lines and frames; new data
files; the oldest removed) and compares both ways at each moment.
"""

from __future__ import annotations

import json
import shutil
import threading
import time
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import pytest

from conftest import wait_until
from demo_messages import DEMO_PARSER_PATH, DemoSample, build_message, status_byte
from sirr.core import DecodeStatus, ProcessingResult, RuleEvaluator, describe_rule, load_rules, process_packet
from sirr.decoding import KaitaiDecoder, TechnicalError
from sirr.network import RawPacket
from sirr.recording import DATAGRAMS_DROPPED, RecordUnavailable, SessionReader, SessionWriter
from sirr.recording.index import HEADER_SIZE, RECORD_SIZE, Status, data_files, read_index
from sirr.recording.session import EVENTS_FILE, PARSER_DIRECTORY, SESSION_FILE
from sirr.report import ReportServer, live as live_module, looks, queries
from sirr.report import server as server_module
from sirr.report.live import LiveSession, LiveSessionGone

START = datetime(2026, 11, 27, 9, 0, tzinfo=timezone.utc)


def _results(decoder: KaitaiDecoder, rules: RuleEvaluator, count: int, warn_all: bool = False) -> list[ProcessingResult]:
    """Demo messages that change in many ways: values, a mode, an array that grows and
    shrinks (paths removed), tags that come and go; warnings, decoding errors and one
    unmatched message."""
    results = []
    for n in range(count):
        samples = [DemoSample(value=n // 3 + (20 if warn_all else 0), x=0.5), DemoSample(value=7 + n % 2, y=1.5)]
        if n % 9 in (4, 5, 6):
            samples.append(DemoSample(channel=3, value=11 + n % 4))
        payload = build_message(sequence=n, message_type=1 + n % 2, samples=tuple(samples),
                                tags=() if n % 7 == 3 else (1, n % 5),
                                status=status_byte(mode=(n // 10) % 4, active=n % 3 == 0, fault=False, reserved=0))
        packet = RawPacket(payload if n % 11 != 8 else payload[:12], START + timedelta(seconds=n / 4),
                           "192.0.2.1", 4000)
        if n % 23 == 17:
            results.append(ProcessingResult(packet, DecodeStatus.UNMATCHED, technical_error=TechnicalError(
                "ValidationNotEqualError", "not this protocol", 0, "/seq/0")))
        else:
            results.append(process_packet(packet, decoder, rules))
    return results


def _rules(tmp_path: Path) -> tuple[RuleEvaluator, list[dict[str, Any]]]:
    rules_file = tmp_path / "rules.ini"
    rules_file.write_text("[samples[*].value]\nmax = 10\n")
    rules = load_rules(rules_file)
    return RuleEvaluator(rules), [describe_rule(rule) for rule in rules]


def _record(folder: Path, results: list[ProcessingResult], max_file_bytes: int,
            described: list[dict[str, Any]], synced: bool = False) -> Path:
    """A recorded session. ``synced``: each message written on its own (as at a low rate), so
    that each has its own lines; otherwise the writer writes them in batches."""
    written = [0]

    def count(path: Path, number: int) -> None:
        written[0] += number

    writer = SessionWriter(folder, max_file_bytes, len(results) + 10, clock=lambda: START,
                           parser_module=Path(DEMO_PARSER_PATH), describe=lambda: {"rules": described},
                           on_written=count)
    writer.start()
    writer.note_event(DATAGRAMS_DROPPED, START - timedelta(seconds=1))
    for number, result in enumerate(results):
        writer.submit(result)
        if synced:
            assert wait_until(lambda: written[0] > number, 60)
    assert writer.stop(timeout=60)
    assert writer.session_directory is not None
    return writer.session_directory


def _dumps(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, allow_nan=False, separators=(",", ":"))


# Growing a copy of a session as the writer would ------------------------------------------


@dataclass
class _Group:
    number: int
    raw: bytes
    index: bytes
    anomalies: bytes
    changes: bytes
    frame_ends: list[int]
    anomaly_ends: list[tuple[int, int]]  # (position, end of its line)
    change_lines: list[tuple[int, str, int]]  # (end of the line, kind, position or covered count)

    @property
    def count(self) -> int:
        return len(self.frame_ends)


class _Replay:
    """A copy of a recorded session that grows in the order the writer makes things
    visible. ``show(part, frames, lines, indexed)`` writes the files of data file ``part``
    so that its first ``frames`` frames are on disk, the anomaly and change lines of its
    first ``lines`` messages, and the index entries of its first ``indexed``; ``partial``
    adds the start of the next frame, line and record."""

    def __init__(self, source: Path, target: Path) -> None:
        self.source, self.target = source, target
        target.mkdir(parents=True)
        shutil.copytree(source / PARSER_DIRECTORY, target / PARSER_DIRECTORY)
        info = json.loads((source / SESSION_FILE).read_text(encoding="utf-8"))
        info["end"] = None
        (target / SESSION_FILE).write_text(json.dumps(info), encoding="utf-8")
        (target / EVENTS_FILE).write_bytes(b"")
        self.events = (source / EVENTS_FILE).read_bytes()
        self.groups = [self._group(number, path) for number, path in data_files(source)]

    @staticmethod
    def _group(number: int, raw_path: Path) -> _Group:
        stem = raw_path.name.removesuffix(".raw")
        index = raw_path.with_suffix(".idx").read_bytes()
        anomalies = raw_path.with_name(stem + ".anomalies.jsonl").read_bytes()
        changes = raw_path.with_name(stem + ".changes.jsonl").read_bytes()
        frame_ends = [entry.end for entry in read_index(raw_path.with_suffix(".idx"))]
        anomaly_ends, end = [], 0
        for line in anomalies.split(b"\n")[:-1]:
            end += len(line) + 1
            anomaly_ends.append((json.loads(line)["i"], end))
        change_lines, end = [], 0
        for line in changes.split(b"\n")[:-1]:
            end += len(line) + 1
            value = json.loads(line)
            kind = "event" if "i" in value else "to" if "to" in value else "other"
            change_lines.append((end, kind, int(value.get("i", value.get("to", 0)))))
        return _Group(number, raw_path.read_bytes(), index, anomalies, changes, frame_ends, anomaly_ends, change_lines)

    def paths(self, group: _Group) -> dict[str, Path]:
        stem = f"{group.number:04d}"
        return {"raw": self.target / f"{stem}.raw", "index": self.target / f"{stem}.idx",
                "anomalies": self.target / f"{stem}.anomalies.jsonl",
                "changes": self.target / f"{stem}.changes.jsonl"}

    def show(self, part: int, frames: int, lines: int, indexed: int, partial: bool = False,
             index_file: bool = True) -> None:
        assert indexed <= lines <= frames
        group = self.groups[part]
        paths = self.paths(group)
        raw_end = group.frame_ends[frames - 1] if frames else 0
        if partial and frames < group.count:
            raw_end += 10
        self._grow(paths["raw"], group.raw[:raw_end])
        if not index_file:
            return
        index_end = HEADER_SIZE + RECORD_SIZE * indexed + (7 if partial and indexed < group.count else 0)
        self._grow(paths["index"], group.index[:index_end])
        anomaly_end = max([end for position, end in group.anomaly_ends if position < lines], default=0)
        if partial and anomaly_end < len(group.anomalies):
            anomaly_end += 5
        self._grow(paths["anomalies"], group.anomalies[:anomaly_end])
        change_end = 0
        if lines:
            for end, kind, value in group.change_lines:
                if (kind == "event" and value >= lines) or (kind == "to" and value > lines):
                    break
                change_end = end
            if partial and change_end < len(group.changes):
                change_end += 9
        self._grow(paths["changes"], group.changes[:change_end])

    @staticmethod
    def _grow(path: Path, data: bytes) -> None:
        """Append what is new, as the writer does: a file only grows (a cut frame or line
        shown before stays, and is completed later)."""
        old = path.stat().st_size if path.exists() else 0
        if old >= len(data) and path.exists():
            return
        with path.open("ab") as file:
            file.write(data[old:])

    def remove(self, part: int, raw_only: bool = False) -> None:
        paths = self.paths(self.groups[part])
        for kind in ("raw",) if raw_only else ("raw", "index", "anomalies", "changes"):
            paths[kind].unlink(missing_ok=True)

    def add_events(self) -> None:
        self._grow(self.target / EVENTS_FILE, self.events)


def _moments(replay: _Replay, remove_at: int | None = None, keep: int | None = None, batch: int = 1) -> Any:
    """Each moment of the growing copy; a label for the moment. ``remove_at``: the oldest data
    file is removed once, after data file ``remove_at``. ``keep`` (a session at
    its disk limit): after each data file, the oldest are removed while more than ``keep`` are
    left, ``batch`` at a time (several between two moments)."""
    if keep is not None:
        yield from _moments_at_the_limit(replay, keep, batch)
        return
    yield "nothing yet"
    for part, group in enumerate(replay.groups):
        replay.show(part, 0, 0, 0, index_file=False)
        yield f"{group.number}: an empty data file only"
        replay.show(part, 0, 0, 0)
        yield f"{group.number}: empty files"
        step = 3
        for done in range(0, group.count, step):
            more = min(group.count, done + step)
            replay.show(part, more, done, done, partial=True)
            yield f"{group.number}: frames {more}, lines {done}, cut"
            replay.show(part, more, more, done, partial=True)
            yield f"{group.number}: lines {more}, index {done}, cut"
            replay.show(part, more, more, more)
            yield f"{group.number}: {more} complete"
        if part == 0:
            replay.add_events()
        if remove_at is not None and part == remove_at:
            replay.remove(0, raw_only=True)
            yield "oldest data file: its frames removed"
            replay.remove(0)
            yield "oldest data file removed"


def _moments_at_the_limit(replay: _Replay, keep: int, batch: int) -> Any:
    present: list[int] = []
    yield "nothing yet"
    for part, group in enumerate(replay.groups):
        replay.show(part, 0, 0, 0)
        yield f"{group.number}: empty files"
        step = 3
        for done in range(0, group.count, step):
            more = min(group.count, done + step)
            replay.show(part, more, done, done, partial=True)
            yield f"{group.number}: frames {more}, lines {done}, cut"
            replay.show(part, more, more, more)
            yield f"{group.number}: {more} complete"
        if part == 0:
            replay.add_events()
        present.append(part)
        if len(present) - keep >= batch:
            gone = present[:len(present) - keep]
            del present[:len(gone)]
            for old in gone:
                replay.remove(old, raw_only=True)
            yield f"removed {[replay.groups[old].number for old in gone]}: their frames"
            for old in gone:
                replay.remove(old)
            yield f"removed {[replay.groups[old].number for old in gone]}"


def _numbers(count: int, reader: SessionReader) -> list[int]:
    numbers = {0, max(0, count - 1), count, count // 2}
    for part in range(reader.parts):
        start, stop = reader.part_range(part)
        numbers.update({start, max(start, stop - 1)})
    return sorted(n for n in numbers if n <= count)


def _ranges(count: int, reader: SessionReader) -> list[tuple[int, int]]:
    ranges = [(0, 200), (max(0, count - 7), count), (max(0, count - 30), count + 5), (count, count + 10),
              (count // 3, count // 3 + 4)]
    for part in range(1, reader.parts):
        start, _ = reader.part_range(part)
        ranges.append((max(0, start - 3), start + 3))  # across a new data file
    return ranges


def _outcome(ask: Any) -> Any:
    try:
        return _dumps(ask())
    except (queries.QueryError, RecordUnavailable) as exc:
        return type(exc).__name__


def _assert_same(live: LiveSession, directory: Path, moment: str) -> None:
    """Every answer of the LiveSession equals the one of a SessionReader for the files.

    One SessionReader, made from the files at this moment, gives every answer of the moment
    (here and in ``_assert_same_pages`` and ``_assert_same_looks``): the files do not change
    while they are compared, and a reader for each answer made the suite slow."""
    fresh = SessionReader(directory, growing=True)
    count = len(fresh)
    assert _dumps(live.session(None)) == _dumps(queries.session_summary(fresh, None)), moment
    for first in sorted({0, max(0, count - 5), count, count + 3}):
        assert live.index(first) == queries.index_bytes(fresh, first), (moment, first)
    for begin, end in _ranges(count, fresh):
        assert _dumps(live.rows(begin, end)) == _dumps(queries.rows(fresh, begin, end)), \
            (moment, begin, end)
    # A row is never a warning or a decoding error without its text (a frame is on disk
    # before its anomaly line: it is served when its line can be read).
    for row in live.rows(max(0, count - queries.ROWS_LIMIT), count)["rows"]:
        assert row["s"] != Status.WARNING or "w" in row, (moment, row)
        assert row["s"] != Status.ERROR or "e" in row, (moment, row)
    for number in _numbers(count, fresh):
        assert _outcome(lambda: live.message(number)) == \
            _outcome(lambda: queries.message(fresh, number)), (moment, number)
    overview = live.rule_hits()
    assert _dumps(overview) == _dumps(queries.rule_hits(fresh)), moment
    _assert_same_pages(live, directory, overview, moment)
    _assert_same_looks(live, directory, overview, moment)


def _looks_of(count: int, first: int | None, overview: dict[str, Any]) -> list[tuple[dict[str, Any], int]]:
    """Looks a client asks with the index budget of their answer: from the
    start, following the end, a range, numbers of before a removal, more than there is, and
    an answer in parts."""
    rule = {"rule": overview["hits"][0]["id"], "from": max(0, count - 6)} if overview["hits"] else \
        {"field": "samples[*].value", "when": "", "from": 0}
    return [
        ({"from": 0, "rows": {"tail": 30}, "message": "last", "hits": True, "rule": rule, "source": True},
         looks.INDEX_LIMIT),
        ({"from": max(0, count - 3), "first": first, "rows": {"tail": 5}, "message": "last", "source": True},
         looks.INDEX_LIMIT),
        ({"from": count, "first": first, "rows": {"tail": 5}, "message": "last", "hits": True, "source": True},
         looks.INDEX_LIMIT),
        ({"from": count // 2, "first": first, "rows": {"from": count // 3, "to": count // 3 + 4},
          "message": count // 2}, looks.INDEX_LIMIT),
        ({"from": max(0, count - 2), "first": (first or 0) + 100, "rows": {"tail": 4}, "message": "last"},
         looks.INDEX_LIMIT),
        ({"from": count + 3, "first": first, "message": count + 3}, looks.INDEX_LIMIT),
        ({"from": 1, "first": first, "rows": {"tail": 3}, "message": "last", "hits": True, "source": True}, 7),
    ]


def _assert_same_looks(live: LiveSession, directory: Path, overview: dict[str, Any], moment: str) -> None:
    """An ``/api/live`` look of the LiveSession equals the one from a
    SessionReader, and its parts are the answers of the separate requests."""
    reader = SessionReader(directory, growing=True)
    count, first = len(reader), queries.first_file(reader)
    for asked, budget in _looks_of(count, first, overview):
        look = looks.parse(json.dumps([{"path": "p", **asked}]))[0]
        got, index = live.look(look, None, budget)
        expected, expected_index = looks.from_reader(reader, look, None, budget)
        assert _dumps(got) == _dumps(expected) and index == expected_index, (moment, asked)
        reset = got["reset"]
        assert reset == (asked.get("first") not in (None, first) or asked["from"] > count), (moment, asked)
        start = 0 if reset else asked["from"]
        end = min(count, start + budget)
        assert (got["first"], got["count"], got["from"], got["to"], got["more"]) == \
            (first, count, start, end, end < count), (moment, asked)
        assert index == queries.index_bytes(reader, start, end) and got["index"] == len(index)
        if end == count:
            assert index == live.index(start), (moment, asked)
        assert _dumps(got["session"]) == _dumps(live.session(None)), (moment, asked)
        if got["more"]:
            assert not {"rows", "message", "hits", "rule", "source"} & set(got), (moment, asked)
            continue
        rows = asked.get("rows")
        if rows is not None:
            begin, stop = (max(start, count - rows["tail"]), count) if "tail" in rows else (rows["from"], rows["to"])
            assert _dumps(got["rows"]) == _dumps(live.rows(begin, stop)), (moment, asked)
        wanted = asked.get("message")
        if wanted == "last":
            wanted = count - 1 if count and (count > start or reset) else None
        if wanted is None:
            assert "message" not in got, (moment, asked)
        else:
            separate = _outcome(lambda: live.message(wanted))
            assert (_dumps(got["message"]) if "error" not in got["message"] else "QueryError") == separate or \
                got["message"].get("status") == 410 and separate == "RecordUnavailable", (moment, asked)
        # The source of the latest message, only when the answer has new messages.
        if asked.get("source") and count and (count > start or reset):
            if "error" not in got["source"]:
                record = reader.record(count - 1)
                assert got["source"] == {"n": count - 1, "ip": record["source_ip"], "port": record["source_port"]}, \
                    (moment, asked)
        else:
            assert "source" not in got, (moment, asked)
        if asked.get("hits"):
            assert _dumps(got["hits"]) == _dumps(live.rule_hits()), (moment, asked)
        if "rule" in asked:
            query = {key: str(value) for key, value in asked["rule"].items()}
            assert _dumps(got["rule"]) == _dumps(live.rule_hits(query)), (moment, asked)


def _rule_pages(ask: Any, query: dict[str, Any]) -> list[int]:
    """Every page of one rule's messages from ``from``, one after the other."""
    found: list[int] = []
    begin = int(query.get("from", 0))
    while True:
        page = ask({**query, "from": str(begin)})
        found += page["messages"]
        assert page["from"] == begin and page["to"] >= begin
        if page["to"] >= page["total"]:
            return found
        begin = page["to"]


def _assert_same_pages(live: LiveSession, directory: Path, overview: dict[str, Any], moment: str) -> None:
    """The pages of the rules' messages: the same both ways, and every message of the rule."""
    reader = SessionReader(directory, growing=True)
    count = len(reader)
    expected: dict[str, list[int]] = {}
    for number in range(count):
        for field, message in queries.warning_keys(reader.anomaly(number)):
            numbers = expected.setdefault(f"{field} · {message}", [])
            if not numbers or numbers[-1] != number:
                numbers.append(number)
    queries_ = [{"rule": hit["id"]} for hit in overview["hits"][:4]] + [
        {"field": "samples[0].value"}, {"field": "samples[*].value", "when": ""}]
    # Pages from and to the borders of the data files: with tiny budgets (``window``) the
    # positions of the oldest data files are forgotten and read again from their anomaly files.
    borders = {0, count // 2, count}
    for part in range(reader.parts):
        start, _ = reader.part_range(part)
        borders.update({start, max(0, start - 2), start + 1})
    borders = {n for n in borders if n <= count}
    for query in queries_:
        for begin in sorted(borders):
            for asked in ({**query, "from": str(begin)}, {**query, "last": "1", "to": str(begin)}):
                assert _dumps(live.rule_hits(asked)) == \
                    _dumps(queries.rule_hits(reader, asked)), (moment, asked)
        wanted = expected[query["rule"]] if "rule" in query else sorted({n for numbers in expected.values() for n in numbers})
        assert _rule_pages(live.rule_hits, query) == wanted, (moment, query)
        assert _rule_pages_latest(live.rule_hits, query) == wanted, (moment, query)
        assert live.rule_hits(query)["messageCount"] == len(wanted), (moment, query)
    for hit in overview["hits"]:
        assert hit["messages"] == expected[hit["id"]][-queries.HITS_LATEST:], (moment, hit["id"])
    assert live._hits.kept <= queries.HITS_KEPT, moment  # noqa: SLF001 (the budget of kept positions)


def _rule_pages_latest(ask: Any, query: dict[str, Any]) -> list[int]:
    """Every page of one rule's messages from the end backwards (``last=1``, ``to=``)."""
    found: list[int] = []
    end = None
    while True:
        page = ask({**query, "last": "1", **({"to": str(end)} if end is not None else {})})
        found = page["messages"] + found
        assert page["to"] == (page["total"] if end is None else end)
        if page["from"] == 0:
            return found
        end = page["from"]


@pytest.fixture
def demo_rules(tmp_path: Path) -> tuple[RuleEvaluator, list[dict[str, Any]]]:
    return _rules(tmp_path)


@pytest.fixture(params=["kept", "small window"])
def window(request: pytest.FixtureRequest, monkeypatch: pytest.MonkeyPatch) -> str:
    """Everything kept, or a window so small that older messages are read from the files,
    and answers in small pages."""
    if request.param == "small window":
        monkeypatch.setattr(live_module, "KEPT_MESSAGES", 8)
        monkeypatch.setattr(live_module, "KEPT_ANOMALY_BYTES", 600)
        monkeypatch.setattr(live_module, "COMPLETE_LIMIT", 2)
        _small_pages(monkeypatch)
    return str(request.param)


def _small_pages(monkeypatch: pytest.MonkeyPatch) -> None:
    for name, value in (("HITS_LATEST", 2), ("HITS_PAGE", 4), ("CHART_LIST", 3), ("CHART_KEPT", 5),
                        ("CHART_PAGE", 4), ("CHANGED_PAGE", 6), ("CHART_CHUNK", 7),
                        # Tiny budgets, so that pages read the files again
                        ("HITS_KEPT", 9), ("CHANGED_KEPT", 8)):
        monkeypatch.setattr(queries, name, value)


# Equivalence --------------------------------------------------------------------------------


@pytest.mark.slow  # compares every answer at every moment: seconds each
class TestSameAnswers:
    def test_while_it_grows_over_several_data_files(self, tmp_path: Path, demo_decoder: KaitaiDecoder,
                                                    demo_rules: Any, window: str) -> None:
        rules, described = demo_rules
        source = _record(tmp_path / "source", _results(demo_decoder, rules, 70), 4000, described)
        replay = _Replay(source, tmp_path / "copy" / "20261127-090000")
        assert len(replay.groups) >= 3
        live = LiveSession(replay.target)
        for moment in _moments(replay):
            _assert_same(live, replay.target, moment)
        statuses = {entry.status for _, entry in SessionReader(replay.target).entries()}
        assert statuses == {Status.DECODED, Status.WARNING, Status.ERROR, Status.UNMATCHED}
        # The memory bound: the rows and anomaly lines of the latest messages only.
        parts = live._parts  # noqa: SLF001
        assert sum(len(part.rows) for part in parts) <= live_module.KEPT_MESSAGES
        assert sum(part.anomaly_bytes for part in parts) <= live_module.KEPT_ANOMALY_BYTES
        if window == "small window":
            assert live._window_start > 0  # noqa: SLF001

    def test_a_warning_on_every_message(self, tmp_path: Path, demo_decoder: KaitaiDecoder,
                                        demo_rules: Any, window: str) -> None:
        rules, described = demo_rules
        source = _record(tmp_path / "source", _results(demo_decoder, rules, 45, warn_all=True), 5000, described)
        replay = _Replay(source, tmp_path / "copy" / "20261127-090000")
        live = LiveSession(replay.target)
        for moment in _moments(replay):
            _assert_same(live, replay.target, moment)
        assert len(queries.rule_hits(SessionReader(replay.target))["hits"]) > 1
        if window == "small window":  # the positions of the oldest data files were forgotten
            assert any(hits.forgotten for hits in live._hits.files.values())  # noqa: SLF001

    def test_the_oldest_data_files_removed_for_the_disk_limit(self, tmp_path: Path, demo_decoder: KaitaiDecoder,
                                                              demo_rules: Any, window: str) -> None:
        rules, described = demo_rules
        source = _record(tmp_path / "source", _results(demo_decoder, rules, 60), 4000, described)
        replay = _Replay(source, tmp_path / "copy" / "20261127-090000")
        live = LiveSession(replay.target)
        for moment in _moments(replay, remove_at=1):
            _assert_same(live, replay.target, moment)
        assert data_files(replay.target)[0][0] == 2

    def test_removals_in_a_row(self, tmp_path: Path, demo_decoder: KaitaiDecoder, demo_rules: Any,
                               window: str) -> None:
        """A session at its disk limit, its oldest data file removed after each
        new one (two left)."""
        rules, described = demo_rules
        source = _record(tmp_path / "source", _results(demo_decoder, rules, 90), 3000, described)
        replay = _Replay(source, tmp_path / "copy" / "20261127-090000")
        live = LiveSession(replay.target)
        for moment in _moments(replay, keep=2):
            _assert_same(live, replay.target, moment)
        assert data_files(replay.target)[0][0] >= 3

    def test_a_live_session_made_late_and_one_that_follows(self, tmp_path: Path, demo_decoder: KaitaiDecoder,
                                                           demo_rules: Any, window: str) -> None:
        """A LiveSession made when the session is long already reads it once, then follows."""
        rules, described = demo_rules
        source = _record(tmp_path / "source", _results(demo_decoder, rules, 70), 4000, described)
        replay = _Replay(source, tmp_path / "copy" / "20261127-090000")
        moments = _moments(replay)
        for _ in range(40):
            next(moments)
        late = LiveSession(replay.target)
        for moment in moments:
            _assert_same(late, replay.target, moment)

    def test_a_session_with_no_message(self, tmp_path: Path) -> None:
        directory = tmp_path / "20261127-090000"
        directory.mkdir()
        (directory / SESSION_FILE).write_text(json.dumps({"start": START.isoformat(), "end": None}))
        live = LiveSession(directory)
        _assert_same(live, directory, "only session.json")
        assert live.session(None)["count"] == 0 and live.rows(0, 10)["rows"] == []


def test_a_frame_on_disk_before_its_anomaly_line_is_served_with_its_line(tmp_path: Path, demo_decoder: KaitaiDecoder,
                                                                        demo_rules: Any) -> None:
    """About 1 row in 50 of a live session was a WARNING without its text. The
    writer puts the frames on disk first, then their anomaly lines, then their index entries
    (``SessionWriter._sync``); a frame read in that moment was served without its line, and the
    client kept that row. Now the frames after the index are served up to the first one whose
    line is not written yet; a reader of a session that ended without being shut down properly
    still reads every frame (its lines never come)."""
    rules, described = demo_rules
    source = _record(tmp_path / "source", _results(demo_decoder, rules, 12, warn_all=True), 100_000, described)
    replay = _Replay(source, tmp_path / "copy" / "20261127-090000")
    live = LiveSession(replay.target)
    replay.show(0, 4, 2, 2)  # 4 frames on disk, the lines and index entries of 2
    rows = live.rows(0, 10)
    assert rows["count"] == 2 and [row["n"] for row in rows["rows"]] == [0, 1]
    assert all(row["s"] == Status.WARNING and row["w"] for row in rows["rows"])
    assert live.session(None)["count"] == 2 and len(live.index(0)) == 2 * 13
    assert len(SessionReader(replay.target, growing=True)) == 2
    assert len(SessionReader(replay.target)) == 4  # not shut down properly: every frame
    replay.show(0, 4, 4, 2)  # their lines now; the index entries still not
    rows = live.rows(0, 10)
    assert rows["count"] == 4 and all(row["s"] == Status.WARNING and row["w"] for row in rows["rows"])
    assert rows == queries.rows(SessionReader(replay.target, growing=True), 0, 10)


def test_a_changed_rules_file_is_told_and_its_sections_not_checked_are_listed(tmp_path: Path) -> None:
    """A session keeps the rules it started with. /api/session says when the rules
    file now gives other rules (``rules_changed``; ``rules_problem`` when it cannot be read), and
    the overview of /api/rule-hits lists the sections the session did not check (``unchecked``,
    named as its ``fields`` name a section). A comment, a blank line or another order is no change."""
    rules_file = tmp_path / "data" / "protocols" / "meter" / "meter.rules.ini"
    rules_file.parent.mkdir(parents=True)
    first = "[samples[*].value]\nmax = 10\n\n[status.mode #idle]\nwhen = status.active == 1\nexpected = 0\n"
    rules_file.write_text(first, encoding="utf-8")
    session = tmp_path / "data" / "recordings" / "meter@5005" / "20261201-090000"
    session.mkdir(parents=True)
    info = {"start": START.isoformat(), "end": None, "protocol": "meter", "port": 5005, "rules_file": "meter.rules.ini",
            "rules": [describe_rule(rule) for rule in load_rules(rules_file)]}
    (session / SESSION_FILE).write_text(json.dumps(info), encoding="utf-8")
    live = LiveSession(session)

    def now() -> tuple[bool, str | None, list[dict[str, Any]]]:
        summary, overview = live.session(None), live.rule_hits()
        reader = SessionReader(session)  # the same from the files
        assert summary["rules_changed"] == queries.session_summary(reader)["rules_changed"]
        assert overview["unchecked"] == queries.rule_hits(reader)["unchecked"]
        return summary["rules_changed"], summary.get("rules_problem"), overview["unchecked"]

    assert now() == (False, None, [])
    rules_file.write_text("; a comment\n[status.mode #idle]\nexpected = 0\nwhen = status.active == 1\n\n\n"
                          "[samples[*].value]\nmax = 10\n", encoding="utf-8")
    assert now() == (False, None, [])
    rules_file.write_text(first.replace("max = 10", "max = 12") + "[samples[2].x]\nmin = 0\n", encoding="utf-8")
    assert now() == (True, None, [
        {"field": "samples[*].value", "when": None, "label": None, "id": "samples[*].value"},
        {"field": "samples[*].x", "when": None, "label": None, "id": "samples[2].x"}])
    rules_file.write_text("[samples[*].value]\nmax = 10\n", encoding="utf-8")  # a section removed
    assert now() == (True, None, [])
    rules_file.write_text("[samples[*].value]\nmax = ten\n", encoding="utf-8")
    changed, problem, unchecked = now()
    assert changed and problem and "\n" not in problem and "max" in problem and unchecked == []
    rules_file.unlink()
    assert now() == (True, "meter.rules.ini is not there now", [])
    # A session without a protocol has no rules file: no change.
    other = tmp_path / "data" / "recordings" / "port-5005-unmatched" / "20261201-090000"
    other.mkdir(parents=True)
    (other / SESSION_FILE).write_text(json.dumps({**info, "protocol": None, "rules_file": None, "rules": []}))
    summary = queries.session_summary(SessionReader(other))
    assert summary["rules_changed"] is False and "rules_problem" not in summary
    assert queries.rule_hits(SessionReader(other))["unchecked"] == []


# Counted on: fields, What changes, charts -------------------------------------------------

# Fields that change in every message (sequence), never (magic), in a few (mode), arrays
# whose elements come and go, structures, and nothing at all.
CHART_FIELDS = ["header.sequence", "header.magic", "status.mode", "samples[*].value", "samples",
                "samples[2]", "tags[*]", "no.such.field"]
PAGED_FIELDS = ["header.sequence", "status.mode", "samples"]  # their pages are compared too


def _indexed(directory: Path) -> SessionReader:
    """A reader of the indexed messages: what a LiveSession counts on (frames that are not
    indexed yet are left out)."""
    from sirr.recording.reader import KnownPart, read_json

    return SessionReader.known(directory, read_json(directory / SESSION_FILE), [
        KnownPart(number, path, len(read_index(path.with_suffix(".idx"))), []) for number, path in data_files(directory)])


def _without_bins(summary: dict[str, Any]) -> dict[str, Any]:
    return {**summary, "fields": [{k: v for k, v in f.items() if k != "bins"} for f in summary["fields"]]}


def _all_changes(reader: SessionReader, text: str) -> list[list[Any]]:
    found: list[list[Any]] = []
    counter = queries.ChartCounter(queries.SessionPaths(), text, queries.ExactSlices(0, 1), list_only=True,
                                   on_change=lambda n, ts, change: found.append([n, ts, change]))
    queries.feed_chart(counter, reader, 0, len(reader))
    return found


def _pages(ask: Any, count: int, latest: bool, numbers: bool) -> list[Any]:
    """Every page of a chart's changes, forwards from 0 or backwards from the end."""
    found: list[Any] = []
    begin, end = 0, count
    while True:
        page = ask(begin if not latest else None, end if latest else None, latest, numbers)
        items = page["changed" if numbers else "list"]
        found = (items + found) if latest else (found + items)
        if latest:
            assert page["to"] == end
            if page["from"] == 0:
                return found
            end = page["from"]
        else:
            assert page["from"] == begin
            if page["to"] >= count:
                return found
            begin = page["to"]


def _assert_chart(got: dict[str, Any], expected: dict[str, Any], moment: Any) -> None:
    """A chart counted on: the same totals and changes as one counted from scratch; its own
    time slices (``queries.GrowingSlices``), with the same sums."""
    assert set(got) == set(expected) and set(got["changes"]) == set(expected["changes"]), moment
    for key in ("kind", "path", "totals", "low", "high", "rules"):
        assert got[key] == expected[key], (moment, key)
    lanes = lambda chart: [(lane["key"], lane["number"], lane["total"], lane["warned"], sum(lane["counts"]))  # noqa: E731
                           for lane in chart["lanes"]]
    assert lanes(got) == lanes(expected), moment
    changes, wanted = got["changes"], expected["changes"]
    for key in ("path", "compared", "changes", "first", "last", "list", "listFull", "listFrom"):
        assert changes[key] == wanted[key], (moment, key)
    fields = lambda c: [({k: v for k, v in f.items() if k != "counts"}, sum(f["counts"])) for f in c["fields"]]  # noqa: E731
    assert fields(changes) == fields(wanted), moment
    used = got["buckets"]
    assert 1 <= used <= queries.CHART_BUCKETS, moment
    for key in ("min", "max", "sum", "count", "warned", "other"):
        assert len(got[key]) == used, (moment, key)
    assert len(changes["counts"]) == used and all(len(lane["counts"]) == used for lane in got["lanes"])
    for key in ("count", "warned", "other"):
        assert sum(got[key]) == sum(expected[key]), (moment, key)
    assert sum(changes["counts"]) == sum(wanted["counts"]) == changes["changes"], moment
    assert sum(got["sum"]) == pytest.approx(sum(expected["sum"])), moment
    lowest = [v for v in got["min"] if v is not None]
    assert (min(lowest) if lowest else None) == got["low"], moment
    if got["totals"]["messages"]:  # the slice scheme: a power-of-two width from the origin
        width = got["span"] // used
        assert width & (width - 1) == 0 and got["span"] == used * width, moment
        for n, ts, _ in changes["list"]:
            assert changes["counts"][min(used - 1, max(0, (ts - got["start"]) // width))] > 0, (moment, n)


def _counted(ask: Any) -> Any:
    """As the report server asks: what a LiveSession cannot count on is read from the files."""
    try:
        return ask()
    except live_module.CannotCount:
        return None


def _assert_counted(live: LiveSession, directory: Path, moment: str, synced: bool = True) -> None:
    """``fields``, ``changes`` and ``chart`` of the LiveSession equal those of a SessionReader
    of the indexed messages (``chart`` and ``changes``: but for their slices)."""
    reader = _indexed(directory)
    asked = [live.fields] + [lambda group=group: live.changes(group) for group in (False, True)] + [
        lambda text=text: live.chart(text) for text in CHART_FIELDS]
    answers = [_counted(ask) for ask in asked]
    if synced:
        assert None not in answers, moment  # each message has its own lines: always counted on
    fields, *summaries = answers[:3]
    if fields is not None:
        assert _dumps(fields) == _dumps(queries.field_list(reader, queries.SessionPaths())), moment
    for group, got in zip((False, True), summaries, strict=True):
        if got is None:
            continue
        expected = queries.change_summary(reader, group=group)
        assert _dumps(_without_bins(got)) == _dumps(_without_bins(expected)), (moment, group)
        assert [sum(f["bins"]) for f in got["fields"]] == [sum(f["bins"]) for f in expected["fields"]], moment
    count = len(reader)
    for text, got in zip(CHART_FIELDS, answers[3:], strict=True):
        if got is None:
            continue
        expected = queries.chart(reader, queries.SessionPaths(), text)
        _assert_chart(got, expected, (moment, text))
        if text not in PAGED_FIELDS:
            continue

        def scratch(begin: Any, end: Any, latest: bool, numbers: bool, expected: Any = expected) -> Any:
            return queries.chart_changes(expected.pages, lambda: reader, queries.SessionPaths(), begin, end, latest, numbers)

        def counted(begin: Any, end: Any, latest: bool, numbers: bool, text: str = text) -> Any:
            return live.chart_changes(text, begin, end, latest, numbers)

        for begin, end in ((None, None), (0, count // 2), (count // 3, None), (count, None)):
            for latest in (False, True):
                for numbers in (False, True):
                    assert _dumps(counted(begin, end, latest, numbers)) == \
                        _dumps(scratch(begin, end, latest, numbers)), (moment, text, begin, end, latest, numbers)
        for part in range(reader.parts):  # pages that cross the borders of the data files
            start, _ = reader.part_range(part)
            for latest in (False, True):
                assert _dumps(counted(max(0, start - 2), start + 3, latest, True)) == \
                    _dumps(scratch(max(0, start - 2), start + 3, latest, True)), (moment, text, start, latest)
        counter = live._followers[("chart", text)].counter  # noqa: SLF001
        assert len(counter.changed) <= queries.CHANGED_KEPT, (moment, text)  # the budget of kept numbers
        every = _all_changes(reader, text)
        for latest in (False, True):
            assert _pages(counted, count, latest, False) == every, (moment, text, latest)
            assert _pages(counted, count, latest, True) == [n for n, _, _ in every], (moment, text, latest)


@pytest.mark.slow  # compares every answer at every moment: seconds each
class TestCountedOn:
    """The fields, What changes and the charts of a session that is recorded
    now count on as it grows."""

    def test_while_it_grows_over_several_data_files(self, tmp_path: Path, demo_decoder: KaitaiDecoder,
                                                    demo_rules: Any, window: str) -> None:
        rules, described = demo_rules
        source = _record(tmp_path / "source", _results(demo_decoder, rules, 50), 4000, described, synced=True)
        replay = _Replay(source, tmp_path / "copy" / "20261127-090000")
        assert len(replay.groups) >= 3
        live = LiveSession(replay.target)
        for moment in _moments(replay):
            _assert_counted(live, replay.target, moment)

    def test_a_warning_on_every_message(self, tmp_path: Path, demo_decoder: KaitaiDecoder,
                                        demo_rules: Any, window: str) -> None:
        rules, described = demo_rules
        source = _record(tmp_path / "source", _results(demo_decoder, rules, 36, warn_all=True), 5000, described,
                         synced=True)
        replay = _Replay(source, tmp_path / "copy" / "20261127-090000")
        live = LiveSession(replay.target)
        for moment in _moments(replay):
            _assert_counted(live, replay.target, moment)
        assert live.chart("samples[*].value")["totals"]["warned"] > 30
        if window == "small window":  # older numbers were read again from the files
            assert live._followers[("chart", "header.sequence")].counter.changed_from > 0  # noqa: SLF001

    def test_the_oldest_data_files_removed_for_the_disk_limit(self, tmp_path: Path, demo_decoder: KaitaiDecoder,
                                                              demo_rules: Any, window: str) -> None:
        rules, described = demo_rules
        source = _record(tmp_path / "source", _results(demo_decoder, rules, 45), 4000, described, synced=True)
        replay = _Replay(source, tmp_path / "copy" / "20261127-090000")
        live = LiveSession(replay.target)
        for moment in _moments(replay, remove_at=1):
            _assert_counted(live, replay.target, moment)
        assert data_files(replay.target)[0][0] == 2

    def test_made_late_and_batched_lines(self, tmp_path: Path, demo_decoder: KaitaiDecoder, demo_rules: Any) -> None:
        """Made when the session is long already; and a writer that wrote its lines in
        batches, so that some moments cannot be counted on (they are read from the files)."""
        rules, described = demo_rules
        source = _record(tmp_path / "source", _results(demo_decoder, rules, 50), 4000, described)
        replay = _Replay(source, tmp_path / "copy" / "20261127-090000")
        moments = _moments(replay)
        for _ in range(30):
            next(moments)
        late = LiveSession(replay.target)
        for moment in moments:
            _assert_counted(late, replay.target, moment, synced=False)

    def test_a_bad_path_and_no_message(self, tmp_path: Path) -> None:
        directory = tmp_path / "20261127-090000"
        directory.mkdir()
        (directory / SESSION_FILE).write_text(json.dumps({"start": START.isoformat(), "end": None}))
        live = LiveSession(directory)
        with pytest.raises(queries.QueryError):
            live.chart("samples[")
        assert live.chart("header.sequence")["totals"]["messages"] == 0
        assert live.changes(True)["fields"] == [] and live.fields() == {"fields": [], "lengths": {}}


def _followers(live: LiveSession) -> list[Any]:
    return list(live._followers.values())  # noqa: SLF001


def _look_after(live: LiveSession, directory: Path, had: tuple[int, int | None], removed: int,
                moment: str) -> None:
    """A look of a client that has ``had`` (its count and first data file) from
    before the oldest data files were removed: the answer says how many messages were removed
    and goes on from there; the rest is the answer of the same look in the new numbers."""
    count, first = had
    reader = SessionReader(directory, growing=True)
    now = queries.first_file(reader)
    asked = {"path": "p", "from": count, "first": first, "rows": {"tail": 4}, "message": "last", "hits": True,
             "drops": 0, "parts": 1}
    got, index = live.look(looks.parse(json.dumps([asked]))[0], None, looks.INDEX_LIMIT)
    if first == now or first is None:
        assert "removed" not in got, moment
        return
    assert got["removed"] == removed and not got["reset"] and got["from"] == count - removed, (moment, got["from"])
    moved = {**asked, "from": count - removed, "first": now}
    expected, expected_index = looks.from_reader(reader, looks.parse(json.dumps([moved]))[0], None,
                                                 looks.INDEX_LIMIT)
    assert index == expected_index == queries.index_bytes(reader, count - removed), moment
    expected["removed"] = removed
    assert json.loads(_dumps(got)) == json.loads(_dumps(expected)), moment
    assert got["session"]["partsFrom"] == 0 and len(got["session"]["parts"]) == reader.parts, moment


@pytest.mark.slow  # compares every answer at every moment: seconds each
class TestRemoval:
    """A session at its disk limit. Each removal of the oldest data files takes
    their part away from the counts of the fields, What changes and the charts (no file left is
    read again); the answers equal a count of the files left at every moment (the comparisons
    of ``_assert_counted``: everything but the slices and bins of a running session, whose sums
    are compared). A look of a client from before a removal says how many messages were removed."""

    @pytest.fixture(autouse=True)
    def _every_chart_followed(self, monkeypatch: pytest.MonkeyPatch) -> None:
        # All charts of CHART_FIELDS are followed (by default the latest 4: the others would be
        # counted from the files at each moment, and their removals not joined).
        monkeypatch.setattr(live_module, "CHARTS_FOLLOWED", len(CHART_FIELDS))

    def _replay(self, tmp_path: Path, demo_decoder: KaitaiDecoder, demo_rules: Any, count: int = 110,
                file_bytes: int = 3000, warn_all: bool = False, groups: int = 6) -> _Replay:
        rules, described = demo_rules
        source = _record(tmp_path / "source", _results(demo_decoder, rules, count, warn_all=warn_all), file_bytes,
                         described, synced=True)
        replay = _Replay(source, tmp_path / "copy" / "20261127-090000")
        assert len(replay.groups) >= groups, len(replay.groups)
        return replay

    def test_equal_at_every_moment_with_removals_in_a_row(self, tmp_path: Path, demo_decoder: KaitaiDecoder,
                                                          demo_rules: Any, window: str) -> None:
        """Two data files left, the oldest removed after each new one; also with tiny budgets
        (``window``: CHANGED_KEPT and CHART_KEPT so small that pages read the files). A removal
        alone (no new message) reads no byte of the files left."""
        replay = self._replay(tmp_path, demo_decoder, demo_rules)
        live = LiveSession(replay.target)
        had: tuple[int, int | None] = (0, None)
        removed_counts = {group.number: group.count for group in replay.groups}
        for moment in _moments(replay, keep=2):
            before = live.followed_bytes()
            _assert_counted(live, replay.target, moment)
            if moment.startswith("removed") and moment.endswith("frames"):
                assert live.followed_bytes() == before, moment  # the files left are not read again
            reader = SessionReader(replay.target, growing=True)
            now = queries.first_file(reader)
            gone = sum(removed_counts[n] for n in range(had[1], now)) if had[1] is not None and now else 0
            _look_after(live, replay.target, had, gone, moment)
            had = (len(reader), now)
        followers = _followers(live)
        assert followers and all(f.removals >= 4 and f.fallbacks == 0 for f in followers), \
            [(f.removals, f.fallbacks) for f in followers]
        assert data_files(replay.target)[0][0] >= 5

    @pytest.mark.parametrize(("keep", "batch", "every"), [(2, 2, 17), (1, 1, 50)], ids=["two-at-a-time", "all-counted-gone"])
    def test_several_removed_between_two_requests(self, tmp_path: Path, demo_decoder: KaitaiDecoder,
                                                  demo_rules: Any, monkeypatch: pytest.MonkeyPatch,
                                                  keep: int, batch: int, every: int) -> None:
        """The followers are not asked for a while: several data files are made and removed
        meanwhile (two at a time; or all the files they had counted, so that they go on with
        files they never saw); then they count on. Few lanes and transitions, so that the
        limits come in each data file."""
        monkeypatch.setattr(queries, "CHART_LANE_LIMIT", 3)
        monkeypatch.setattr(queries, "CHANGE_TRANSITIONS", 2)
        replay = self._replay(tmp_path, demo_decoder, demo_rules)
        live = LiveSession(replay.target)
        asked, newest, all_gone = 0, 0, 0
        for k, moment in enumerate(_moments(replay, keep=keep, batch=batch)):
            if k % every == 0:
                listed = [number for number, _ in data_files(replay.target)]
                all_gone += bool(listed) and listed[0] > newest > 0  # every file counted last time is gone
                _assert_counted(live, replay.target, moment)
                asked += 1
                newest = listed[-1] if listed else newest
        _assert_counted(live, replay.target, "at the end")
        assert all_gone >= (1 if keep == 1 else 0), all_gone
        assert asked >= 3 and all(f.removals >= 2 and f.fallbacks == 0 for f in _followers(live)), \
            [(f.removals, f.fallbacks) for f in _followers(live)]

    def test_a_live_session_made_after_removals(self, tmp_path: Path, demo_decoder: KaitaiDecoder,
                                                demo_rules: Any) -> None:
        replay = self._replay(tmp_path, demo_decoder, demo_rules)
        moments = _moments(replay, keep=2)
        for moment in moments:
            if moment.startswith("removed [2]"):
                break
        assert data_files(replay.target)[0][0] > 1
        late = LiveSession(replay.target)
        for moment in moments:
            _assert_counted(late, replay.target, moment)
        assert all(f.removals >= 2 and f.fallbacks == 0 for f in _followers(late))

    def test_the_removed_file_gave_the_extremes_the_first_values_and_the_lanes(
            self, tmp_path: Path, demo_decoder: KaitaiDecoder, demo_rules: Any, monkeypatch: pytest.MonkeyPatch) -> None:
        """The values grow with the messages: the minimum, the first value of a field, the
        lanes (the first sequence numbers: here 6 lanes at most, and 4 transitions of each
        field) and the count of other values came from the file removed; after the removal
        they are those of the files left."""
        monkeypatch.setattr(queries, "CHART_LANE_LIMIT", 6)
        monkeypatch.setattr(queries, "CHANGE_TRANSITIONS", 4)
        replay = self._replay(tmp_path, demo_decoder, demo_rules, count=120, file_bytes=4000, warn_all=True, groups=4)
        live = LiveSession(replay.target)
        charts: dict[str, list[dict[str, Any]]] = {"header.sequence": [], "samples[*].value": []}
        for moment in _moments(replay, keep=1):
            if moment.endswith("complete") or moment.startswith("removed"):
                _assert_counted(live, replay.target, moment)
                for text in charts:
                    charts[text].append(live.chart(text))
        sequence = charts["header.sequence"]
        lows = [chart["low"] for chart in sequence if chart["low"] is not None]
        assert lows == sorted(lows) and lows[-1] > lows[0]
        firsts = [chart["lanes"][0]["key"] for chart in sequence if chart["lanes"]]
        assert len(set(firsts)) >= 3  # the first lane is the first sequence number left
        assert any(chart["totals"]["other"] for chart in sequence)  # more than 32 values
        values = charts["samples[*].value"]
        assert len({chart["changes"]["fields"][0]["first"] for chart in values if chart["changes"]["fields"]}) >= 3
        assert values[-1]["totals"]["warned"] < max(chart["totals"]["warned"] for chart in values)
        assert all(f.fallbacks == 0 for f in _followers(live))

    def test_counts_that_cannot_be_joined_are_counted_from_the_files(
            self, tmp_path: Path, demo_decoder: KaitaiDecoder, demo_rules: Any, monkeypatch: pytest.MonkeyPatch) -> None:
        """When the shares of a chart cannot be joined exactly (another order of the paths; or
        more kept than CHART_SHARES_BYTES), the chart is counted from the files left: as before
        and the same answers."""
        replay = self._replay(tmp_path, demo_decoder, demo_rules, count=80)
        live = LiveSession(replay.target)
        joined = queries.ChartCounter._join  # noqa: SLF001
        calls = [0]

        def sometimes(counter: queries.ChartCounter) -> None:
            calls[0] += 1
            if calls[0] % 3 == 0:
                raise queries.CannotJoin("as if the paths came in another order")
            joined(counter)

        monkeypatch.setattr(queries.ChartCounter, "_join", sometimes)
        for moment in _moments(replay, keep=2):
            _assert_counted(live, replay.target, moment)
        charts = [f for key, f in live._followers.items() if key[0] == "chart"]  # noqa: SLF001
        assert sum(f.fallbacks for f in charts) > 0 and sum(f.removals for f in charts) > 0
        monkeypatch.setattr(queries, "CHART_SHARES_BYTES", -1)  # nothing kept: always counted again
        replay2 = self._replay(tmp_path / "2", demo_decoder, demo_rules, count=80)
        live2 = LiveSession(replay2.target)
        for moment in _moments(replay2, keep=2):
            _assert_counted(live2, replay2.target, moment)
        charts = [f for key, f in live2._followers.items() if key[0] == "chart"]  # noqa: SLF001
        assert all(f.fallbacks > 0 and f.removals == 0 for f in charts)

    def test_paths_in_another_order_cannot_be_joined(self) -> None:
        """A structure whose fields came in another order in the oldest file than in the files
        left: a fresh count of the files left orders them otherwise, so the join is refused."""
        @dataclass
        class Entry:
            timestamp_us: int
            status: Status = Status.DECODED

        from sirr.recording.changes import ChangeEvent

        def counter_with(tables: list[list[str]]) -> queries.ChartCounter:
            counter = queries.ChartCounter(queries.SessionPaths(), "s", queries.GrowingSlices(), shares=True)
            number = 0
            for file, table in enumerate(tables, start=1):
                counter.begin_file(file, number)
                counter.add_paths(table)
                events = {number: ChangeEvent(0, dict.fromkeys(table, file), (), True)}
                counter.feed(number, [Entry(1000 + number)], events.get, lambda n: None)
                number += 1
            return counter

        ordered = counter_with([["s.a", "s.b"], ["s.a", "s.b"], ["s.a", "s.b"]])
        ordered.remove_files([1])
        assert ordered.answer(None)["changes"]["fields"][0]["path"] == "s.a"
        flipped = counter_with([["s.b", "s.a"], ["s.a", "s.b"]])
        with pytest.raises(queries.CannotJoin):
            flipped.remove_files([1])


class TestSlices:
    def test_growing_slices_merge_in_pairs(self) -> None:
        slices = queries.GrowingSlices()
        assert slices.shape() == (0, 1, queries.CHART_BUCKETS)
        assert slices.fit(1000, 1000) == 0 and slices.shape() == (1000, 1, 1)
        assert slices.fit(1000, 1000 + 2047) == 0 and slices.shape() == (1000, 2048, 2048)
        assert slices.fit(1000, 1000 + 2048) == 1 and slices.width == 2 and slices.shape() == (1000, 2050, 1025)
        assert slices.fit(1000, 1000 + 2048 * 7) == 2 and slices.width == 8
        assert slices.bucket(999) == 0 and slices.bucket(1000 + 2048 * 8 + 5) == queries.CHART_BUCKETS - 1

    def test_a_chart_counted_on_holds_each_value_in_its_slice(self, tmp_path: Path, demo_decoder: KaitaiDecoder,
                                                             demo_rules: Any) -> None:
        """Fed one message at a time while the slices merge, a band's slices hold what a
        count message by message gives for the last width."""
        rules, described = demo_rules
        source = _record(tmp_path / "source", _results(demo_decoder, rules, 40), 4000, described)
        reader = SessionReader(source)
        counter = queries.ChartCounter(queries.SessionPaths(), "header.sequence", queries.GrowingSlices())
        for part in range(reader.parts):
            first, last = reader.part_range(part)
            changes = reader.changes(part)
            counter.add_paths(changes.paths)
            events = {first + event.position: event for event in changes.events}
            for number in range(first, last):
                counter.feed(number, [reader.entry(number)], events.get, reader.anomaly)
        chart = counter.answer(reader.info)
        width, start = chart["span"] // chart["buckets"], chart["start"]
        assert width > 1  # the slices merged on the way: 40 messages over 10 s
        counts = [0] * chart["buckets"]
        low: dict[int, int] = {}
        for number in range(len(reader)):
            if reader.entry(number).status.decoded:
                b = (reader.entry(number).timestamp_us - start) // width
                counts[b] += 1
                low[b] = min(low.get(b, number), number)  # the sequence is the message number
        assert chart["count"] == counts
        assert [chart["min"][b] for b in sorted(low)] == [low[b] for b in sorted(low)]

    def test_growing_bins_of_what_changes(self) -> None:
        bins = queries.GrowingBins()
        assert bins.fit(23) == 0 and bins.bin(23) == 23
        assert bins.fit(24) == 1 and bins.width == 2 and bins.bin(24) == 12
        assert bins.fit(24 * 8 - 1) == 2 and bins.width == 8


class TestRuleLimits:
    def test_many_rules_and_the_answer_limit(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """Rules beyond HITS_RULES are counted by section and as other; the overview keeps its
        byte limit with long warning texts."""
        monkeypatch.setattr(queries, "HITS_RULES", 300)
        hits = queries.RuleHits()
        for position in range(400):
            hits.add(1, position, [("samples[3].value", f"{position}.5{'x' * 300}: above maximum 900"),
                                   ("status.mode", "fault (3): expected idle (when header.message_type == 2)")])
        parts = [(1, 0, 400)]
        overview = hits.overview(parts)
        assert len(_dumps(overview).encode()) < queries.HITS_BYTES
        assert overview["rules"] == 300 and overview["other"] == 101
        assert 50 < len(overview["hits"]) < queries.HITS_LISTED  # the byte limit came first
        assert overview["fields"] == [{"field": "samples[*].value", "when": None, "count": 400},
                                      {"field": "status.mode", "when": "header.message_type == 2", "count": 400}]
        assert overview["hits"][0] == {"id": "status.mode · fault (3): expected idle (when header.message_type == 2)",
                                       "field": "status.mode", "message": overview["hits"][0]["message"],
                                       "count": 400, "messages": list(range(390, 400))}
        assert overview["more"] == 299 - len(overview["hits"][1:]) > 0
        page = hits.page(parts, queries.rule_choice({"field": "status.mode", "when": "header.message_type == 2"}), 0)
        assert page["messages"] == list(range(400)) and page["count"] == 400
        hits.drop(1)
        assert hits.overview(parts)["hits"] == [] and not hits.sections


# Incremental, ended, gone ------------------------------------------------------------------


class TestFollowing:
    def test_a_request_reads_only_what_is_new(self, tmp_path: Path, demo_decoder: KaitaiDecoder,
                                              demo_rules: Any) -> None:
        rules, described = demo_rules
        source = _record(tmp_path / "source", _results(demo_decoder, rules, 40), 1_000_000, described)
        replay = _Replay(source, tmp_path / "copy" / "20261127-090000")
        group = replay.groups[0]
        replay.show(0, 30, 30, 30)
        live = LiveSession(replay.target)
        live.rows(25, 30)
        sizes = lambda: sum(path.stat().st_size for kind, path in replay.paths(group).items()  # noqa: E731
                            if kind != "raw")
        before, read = sizes(), live.bytes_read()
        assert read == before  # the first request reads the index, anomaly and change files once
        for shown in (31, 35, 40):
            replay.show(0, shown, shown, shown)
            assert live.rows(shown - 5, shown)["count"] == shown
            live.message(shown - 1)
            live.rule_hits()
            live.session(None)
            now = sizes()
            assert live.bytes_read() - read == now - before, shown  # only the new bytes, once
            before, read = now, live.bytes_read()

    def test_counts_go_on_with_what_is_new(self, tmp_path: Path, demo_decoder: KaitaiDecoder,
                                           demo_rules: Any) -> None:
        """A chart, What changes and the fields read only the new lines of the
        change and anomaly files, and count only the new messages."""
        rules, described = demo_rules
        source = _record(tmp_path / "source", _results(demo_decoder, rules, 40, warn_all=True), 1_000_000,
                         described, synced=True)
        replay = _Replay(source, tmp_path / "copy" / "20261127-090000")
        group = replay.groups[0]
        replay.show(0, 30, 30, 30)
        live = LiveSession(replay.target)
        sizes = lambda: sum(replay.paths(group)[kind].stat().st_size for kind in ("anomalies", "changes"))  # noqa: E731
        live.chart("samples[*].value")
        counter = live._followers[("chart", "samples[*].value")].counter  # noqa: SLF001
        fed: list[int] = []
        feed = counter.feed
        counter.feed = lambda first, entries, *rest: (fed.append(len(entries)), feed(first, entries, *rest))[1]
        assert live.followed_bytes() == sizes()  # the first request reads both files once
        before, read = sizes(), live.followed_bytes()
        for shown in (31, 35, 40):
            replay.show(0, shown, shown, shown)
            assert live.chart("samples[*].value")["totals"]["messages"] == shown
            assert live.followed_bytes() - read == sizes() - before, shown  # only the new bytes, once
            before, read = sizes(), live.followed_bytes()
        assert sum(fed) == 10  # only the new messages were counted
        live.changes(True)
        live.fields()
        read = live.followed_bytes()
        live.changes(True)
        live.fields()
        live.chart("samples[*].value")
        assert live.followed_bytes() == read  # nothing new: nothing read

    def test_followed_charts_are_few_and_dropped_when_idle(self, tmp_path: Path, demo_decoder: KaitaiDecoder,
                                                          demo_rules: Any, monkeypatch: pytest.MonkeyPatch) -> None:
        rules, described = demo_rules
        source = _record(tmp_path / "source", _results(demo_decoder, rules, 10), 1_000_000, described)
        replay = _Replay(source, tmp_path / "copy" / "20261127-090000")
        replay.show(0, 10, 10, 10)
        live = LiveSession(replay.target)
        for text in CHART_FIELDS[:6]:
            live.chart(text)
        live.changes(False)
        followed = list(live._followers)  # noqa: SLF001
        assert [key[1] for key in followed if key[0] == "chart"] == CHART_FIELDS[2:6]  # the latest 4
        monkeypatch.setattr(live_module, "FOLLOWED_IDLE_SECONDS", 0.0)
        time.sleep(0.05)  # more than a step of time.monotonic() on Windows (15.6 ms before Python 3.13)
        live.fields()
        assert list(live._followers) == [("fields",)]  # noqa: SLF001

    def test_an_ended_session_is_given_back(self, tmp_path: Path, demo_decoder: KaitaiDecoder,
                                            demo_rules: Any) -> None:
        rules, described = demo_rules
        source = _record(tmp_path / "source", _results(demo_decoder, rules, 20), 1_000_000, described)
        replay = _Replay(source, tmp_path / "copy" / "20261127-090000")
        replay.show(0, 10, 10, 10)
        live = LiveSession(replay.target)
        assert live.session(None)["count"] == 10
        shutil.copy(source / SESSION_FILE, replay.target / SESSION_FILE)  # with its end
        with pytest.raises(LiveSessionGone):
            live.rows(0, 10)

    def test_a_folder_that_is_gone(self, tmp_path: Path, demo_decoder: KaitaiDecoder, demo_rules: Any) -> None:
        rules, described = demo_rules
        source = _record(tmp_path / "source", _results(demo_decoder, rules, 20), 1_000_000, described)
        replay = _Replay(source, tmp_path / "copy" / "20261127-090000")
        replay.show(0, 10, 10, 10)
        live = LiveSession(replay.target)
        assert live.index(0)
        shutil.rmtree(replay.target)
        with pytest.raises(LiveSessionGone):
            live.session(None)

    def test_a_file_replaced_is_read_again(self, tmp_path: Path, demo_decoder: KaitaiDecoder,
                                           demo_rules: Any) -> None:
        """A change file rebuilt (written to a new file and renamed) is not the file read before."""
        rules, described = demo_rules
        source = _record(tmp_path / "source", _results(demo_decoder, rules, 30), 1_000_000, described)
        replay = _Replay(source, tmp_path / "copy" / "20261127-090000")
        replay.show(0, 20, 20, 20)
        live = LiveSession(replay.target)
        _assert_same(live, replay.target, "before")
        changes = replay.paths(replay.groups[0])["changes"]
        rebuilt = changes.with_name("rebuilt")
        rebuilt.write_bytes(changes.read_bytes())
        rebuilt.replace(changes)
        replay.show(0, 25, 25, 25)
        _assert_same(live, replay.target, "after")


# The report server ---------------------------------------------------------------------------


def _running(data: Path, name: str) -> None:
    folder = data / ".running"
    folder.mkdir(exist_ok=True)
    (folder / f"{name}.json").write_text("{}", encoding="utf-8")


def _get(server: ReportServer, name: str, raw: bool = False, **query: Any) -> Any:
    import urllib.parse
    import urllib.request

    query["token"] = server.token
    url = f"http://127.0.0.1:{server.port}/api/{name}?{urllib.parse.urlencode(query)}"
    with urllib.request.urlopen(url, timeout=30) as answer:  # noqa: S310 (127.0.0.1)
        data = answer.read()
    return data if raw else json.loads(data)


class _Writing:
    """A session recorded now under ``<data>/recordings/d@5005``, as ``sirr run`` records it."""

    def __init__(self, data: Path, decoder: KaitaiDecoder, max_file_bytes: int = 6000,
                 max_total_bytes: int = 0) -> None:
        self.recordings = data / "recordings"
        self.recordings.mkdir(parents=True, exist_ok=True)
        _running(data, "d@5005")
        self.decoder = decoder
        self.rules, described = _rules(data)
        self.writer = SessionWriter(self.recordings / "d@5005", max_file_bytes, 4096, max_total_bytes=max_total_bytes,
                                    parser_module=Path(DEMO_PARSER_PATH), describe=lambda: {"rules": described},
                                    session_update_seconds=3600, on_written=self._count)
        self.written = 0
        self.writer.start()
        assert self.writer.session_directory is not None
        self.session = self.writer.session_directory
        self.path = self.session.relative_to(self.recordings).as_posix()
        self.sent = 0

    def _count(self, path: Path, count: int) -> None:
        self.written += count

    def send(self, count: int) -> None:
        for result in _results(self.decoder, self.rules, self.sent + count)[self.sent:]:
            self.writer.submit(result)
        self.sent += count

    def settled(self) -> bool:
        """Everything sent is written and indexed: the files do not change until more is sent."""
        if self.written != self.sent:
            return False
        try:  # a data file may be removed meanwhile (the disk limit), or refused for a moment on Windows
            for _, path in data_files(self.session):
                entries = read_index(path.with_suffix(".idx"))
                if path.stat().st_size != (entries[-1].end if entries else 0):
                    return False
        except (OSError, ValueError):
            return False
        return True


class TestServer:
    def test_a_running_session_is_answered_by_its_live_session(self, data_folder: Path,
                                                               demo_decoder: KaitaiDecoder) -> None:
        writing = _Writing(data_folder, demo_decoder)
        server = ReportServer(writing.recordings)
        server.start()
        try:
            writing.send(30)
            assert wait_until(writing.settled, 60)
            summary = _get(server, "session", path=writing.path)
            assert summary["running"] is True and summary["count"] == 30
            assert writing.session in server._live  # noqa: SLF001
            reader = SessionReader(writing.session)
            assert summary == json.loads(_dumps(queries.session_summary(reader, writing.recordings)))
            assert _get(server, "index", raw=True, path=writing.path, **{"from": 20}) == \
                queries.index_bytes(SessionReader(writing.session), 20)
            assert _get(server, "rows", path=writing.path, **{"from": 0, "to": 30}) == \
                json.loads(_dumps(queries.rows(SessionReader(writing.session), 0, 30)))
            assert _get(server, "message", path=writing.path, n=29) == \
                json.loads(_dumps(queries.message(SessionReader(writing.session), 29)))
            assert _get(server, "rule-hits", path=writing.path) == \
                json.loads(_dumps(queries.rule_hits(SessionReader(writing.session))))

            # The session ends while its LiveSession exists: nothing written before the end is lost.
            writing.send(7)
            assert writing.writer.stop(timeout=60)
            final = _get(server, "session", path=writing.path)
            assert final["count"] == 37 and final["running"] is False
            assert writing.session not in server._live  # noqa: SLF001
            assert _get(server, "rows", path=writing.path, **{"from": 30, "to": 40})["to"] == 37
            assert len(_get(server, "index", raw=True, path=writing.path, **{"from": 30})) == 7 * 13
        finally:
            server.stop()
            writing.writer.stop()

    def test_counts_while_it_runs_and_after_it_ends(self, data_folder: Path, demo_decoder: KaitaiDecoder) -> None:
        """Fields, changes, chart and its pages of a running session come from
        its LiveSession; when the session ends while followed, the files answer as before."""
        writing = _Writing(data_folder, demo_decoder)
        server = ReportServer(writing.recordings)
        server.start()
        try:
            writing.send(30)
            assert wait_until(writing.settled, 60)
            reader = SessionReader(writing.session)
            assert _get(server, "fields", path=writing.path) == \
                json.loads(_dumps(queries.field_list(reader, queries.SessionPaths())))
            live = server._live[writing.session]  # noqa: SLF001
            assert ("fields",) in live._followers  # noqa: SLF001
            got = _get(server, "changes", path=writing.path, group=1)
            assert _without_bins(got) == json.loads(_dumps(_without_bins(queries.change_summary(reader, group=True))))
            ranged = _get(server, "changes", path=writing.path, **{"from": 5, "to": 20})  # a range: from the files
            assert ranged == json.loads(_dumps(queries.change_summary(reader, 5, 20)))
            chart = _get(server, "chart", path=writing.path, field="header.sequence", client="t", seq=1)
            _assert_chart(chart, json.loads(_dumps(queries.chart(reader, queries.SessionPaths(), "header.sequence"))),
                          "running")
            numbers = _get(server, "chart-changes", path=writing.path, field="header.sequence", numbers=1)
            assert numbers["changed"] == list(queries.chart(reader, queries.SessionPaths(), "header.sequence").pages.changed)
            # A chart asked for after a newer one of the same page: 409, also when counted on.
            _get(server, "chart-stop", path=writing.path, client="t", seq=5)
            import urllib.error

            with pytest.raises(urllib.error.HTTPError) as error:
                _get(server, "chart", path=writing.path, field="header.sequence", client="t", seq=4)
            assert error.value.code == 409

            writing.send(7)
            assert writing.writer.stop(timeout=60)
            final = _get(server, "chart", path=writing.path, field="header.sequence", client="t", seq=6)
            ended = SessionReader(writing.session)
            assert final == json.loads(_dumps(queries.chart(ended, queries.SessionPaths(), "header.sequence")))
            assert final["buckets"] == queries.CHART_BUCKETS and final["totals"]["messages"] == 37
            assert writing.session not in server._live  # noqa: SLF001
            assert _get(server, "changes", path=writing.path, group=1) == \
                json.loads(_dumps(queries.change_summary(ended, group=True)))
        finally:
            server.stop()
            writing.writer.stop()

    def test_a_running_session_whose_folder_is_gone(self, data_folder: Path, demo_decoder: KaitaiDecoder) -> None:
        import urllib.error

        writing = _Writing(data_folder, demo_decoder)
        server = ReportServer(writing.recordings)
        server.start()
        try:
            writing.send(5)
            assert wait_until(writing.settled, 60)
            assert _get(server, "rows", path=writing.path)["count"] == 5
            assert writing.writer.stop(timeout=60)
            info = json.loads((writing.session / SESSION_FILE).read_text(encoding="utf-8"))
            info["end"] = None  # as if it still ran
            (writing.session / SESSION_FILE).write_text(json.dumps(info))
            assert _get(server, "session", path=writing.path)["running"] is True
            shutil.rmtree(writing.session)
            with pytest.raises(urllib.error.HTTPError) as error:
                _get(server, "session", path=writing.path)
            assert error.value.code == 404
            assert server.ask_live(writing.session, LiveSession.rule_hits) is server_module._NOT_LIVE  # noqa: SLF001
            assert writing.session not in server._live  # noqa: SLF001
        finally:
            server.stop()
            writing.writer.stop()

    def test_live_sessions_are_few_and_dropped_when_idle(self, data_folder: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        recordings = data_folder / "recordings"
        sessions = []
        for port in range(5001, 5005):
            session = recordings / f"d@{port}" / "20261127-090000"
            session.mkdir(parents=True)
            (session / SESSION_FILE).write_text(json.dumps({"start": START.isoformat(), "end": None}))
            _running(data_folder, f"d@{port}")
            sessions.append(session)
        server = ReportServer(recordings)
        try:
            monkeypatch.setattr(server_module, "LIVE_SESSIONS", 3)
            for session in sessions:
                assert server.live(session) is not None
            assert list(server._live) == sessions[1:]  # noqa: SLF001
            monkeypatch.setattr(server_module, "LIVE_IDLE_SECONDS", 0.0)
            time.sleep(0.05)  # more than a step of time.monotonic() on Windows (15.6 ms before Python 3.13)
            assert server.live(sessions[0]) is not None
            assert list(server._live) == sessions[:1]  # noqa: SLF001
            (data_folder / ".running" / "d@5001.json").unlink()  # it does not run any more
            monkeypatch.setattr(server_module, "LIVE_RECHECK_SECONDS", 0.0)
            assert server.live(sessions[0]) is None and not server._live  # noqa: SLF001
        finally:
            server.stop()


# Several tabs while the writer writes --------------------------------------------------------


def test_followed_while_the_writer_removes_data_files_for_the_disk_limit(data_folder: Path,
                                                                        demo_decoder: KaitaiDecoder,
                                                                        monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(live_module, "CHARTS_FOLLOWED", len(CHART_FIELDS))
    writing = _Writing(data_folder, demo_decoder, max_file_bytes=4000, max_total_bytes=16_000)
    live = LiveSession(writing.session)
    try:
        for round_ in range(8):
            writing.send(12)
            assert wait_until(writing.settled, 60)
            _assert_same(live, writing.session, f"round {round_}")
            _assert_counted(live, writing.session, f"round {round_}")
        assert data_files(writing.session)[0][0] > 2  # the oldest data files are gone
        # The removals were joined, none counted the files left again.
        followers = list(live._followers.values())  # noqa: SLF001
        assert all(f.fallbacks == 0 for f in followers) and sum(f.removals for f in followers) > 0
    finally:
        writing.writer.stop()


def test_a_chart_and_a_look_say_how_many_messages_were_removed(data_folder: Path, demo_decoder: KaitaiDecoder) -> None:
    """Through the server: a chart asked with the client's first data file says
    the session's and how many messages were removed since (or ``reset`` when the server did
    not see a removed file whole); so does a look."""
    writing = _Writing(data_folder, demo_decoder, max_file_bytes=4000, max_total_bytes=16_000)
    server = ReportServer(writing.recordings)
    server.start()
    counts: dict[int, int] = {}
    first, count, moved = None, 0, 0
    try:
        for round_ in range(10):
            writing.send(8)
            assert wait_until(writing.settled, 60)
            reader = SessionReader(writing.session)
            now = queries.first_file(reader)
            chart = _get(server, "chart", path=writing.path, field="header.sequence", client="t", seq=round_ + 1,
                         first="null" if first is None else first)
            [(look, index)] = _live(server, {"path": writing.path, "from": count, "first": first})
            assert chart["first"] == look["first"] == now, round_
            if first is not None and now != first:
                if "removed" in chart:
                    expected = sum(counts[n] for n in range(first, now))
                    assert chart["removed"] == look["removed"] == expected and not look["reset"], round_
                    assert look["from"] == count - expected and index == queries.index_bytes(reader, count - expected)
                    moved += 1
                else:
                    assert chart["reset"] and look["reset"], round_
            else:
                assert "removed" not in chart and "reset" not in chart and "removed" not in look
            for part in range(reader.parts - 1):  # complete data files: their final counts
                start, stop = reader.part_range(part)
                counts[reader.file_number(part)] = stop - start
            first, count = now, len(reader)
        assert moved >= 2
        old = _get(server, "chart", path=writing.path, field="header.sequence", client="t", seq=99)
        assert "first" not in old  # asked without first: as before
    finally:
        server.stop()
        writing.writer.stop()


def test_tabs_ask_together_while_it_is_recorded(data_folder: Path, demo_decoder: KaitaiDecoder,
                                                monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(live_module, "KEPT_MESSAGES", 40)
    writing = _Writing(data_folder, demo_decoder, max_file_bytes=5000)
    live = LiveSession(writing.session)
    stop = threading.Event()
    failures: list[BaseException] = []

    def tab() -> None:
        counts = []
        try:
            while not stop.is_set():
                count = live.session(None)["count"]
                counts.append(count)
                index = live.index(0)
                statuses = index[-len(index) // 13:] if index else b""
                rows = live.rows(max(0, count - 30), count)
                assert rows["count"] >= count and rows["to"] <= rows["count"]
                for row in rows["rows"]:
                    if row["n"] < len(statuses):
                        assert row["s"] == statuses[row["n"]], row
                if count:
                    live.message(count - 1)
                live.rule_hits()
                # The counts that go on, asked from several threads at once.
                chart = live.chart("header.sequence")
                assert chart["totals"]["messages"] <= live.session(None)["count"]
                live.changes(True)
                live.fields()
            assert counts == sorted(counts), "the count went back"
        except BaseException as exc:  # noqa: BLE001 (reported by the test)
            failures.append(exc)

    threads = [threading.Thread(target=tab) for _ in range(4)]
    for thread in threads:
        thread.start()
    try:
        for _ in range(12):
            writing.send(10)
            time.sleep(0.05)
        assert wait_until(writing.settled, 60)
    finally:
        stop.set()
        for thread in threads:
            thread.join(30)
    assert not failures, failures
    assert SessionReader(writing.session).parts >= 3
    _assert_same(live, writing.session, "after the tabs")
    _assert_counted(live, writing.session, "after the tabs")  # the real writer: always counted on
    assert writing.writer.stop(timeout=60)


def test_looks_that_wait_for_a_refresh_take_the_next_one_together(data_folder: Path, demo_decoder: KaitaiDecoder,
                                                                   monkeypatch: pytest.MonkeyPatch) -> None:
    """While one look reads what is new (slow on Windows), the looks that come wait for the
    lock; the first of them reads again (what came after the first began), the others take that
    one: 9 looks, 2 refreshes. Before, each read again in turn. A look that comes later reads
    again: it sees what was written before it."""
    writing = _Writing(data_folder, demo_decoder)
    writing.send(5)
    assert wait_until(writing.settled, 60)
    live = LiveSession(writing.session)
    refresh = LiveSession._refresh
    refreshes: list[int] = []
    begun, go = threading.Event(), threading.Event()

    def counted(self: LiveSession) -> None:
        refreshes.append(1)
        if len(refreshes) == 1:
            begun.set()
            assert go.wait(30)
        refresh(self)

    monkeypatch.setattr(LiveSession, "_refresh", counted)
    counts: list[int] = []
    first = threading.Thread(target=lambda: counts.append(live.session(None)["count"]))
    first.start()
    assert begun.wait(30)
    writing.send(5)  # written while the first refresh runs: the next one reads it
    assert wait_until(writing.settled, 60)
    waiting = [threading.Thread(target=lambda: counts.append(live.session(None)["count"])) for _ in range(8)]
    for thread in waiting:
        thread.start()
    time.sleep(0.3)  # they wait for the lock
    go.set()
    for thread in [first, *waiting]:
        thread.join(30)
    assert len(refreshes) == 2
    assert sorted(counts)[1:] == [10] * 8
    assert live.session(None)["count"] == 10 and len(refreshes) == 3
    _assert_same(live, writing.session, "after the looks")
    assert writing.writer.stop(timeout=60)


def test_looks_read_together_and_a_refresh_waits_for_them(data_folder: Path, demo_decoder: KaitaiDecoder,
                                                         monkeypatch: pytest.MonkeyPatch) -> None:
    """The looks that waited for the same refresh answer together: the lock is shared while
    they read (slow on a slow machine or file system). Before, each held it alone to the end
    of its answer, so 9 tabs looked one after the other. A look that comes while they read
    needs a refresh, which changes what is kept: it waits until they have ended."""
    from sirr.report import live as live_module

    writing = _Writing(data_folder, demo_decoder)
    writing.send(5)
    assert wait_until(writing.settled, 60)
    live = LiveSession(writing.session)
    assert live.session(None)["count"] == 5
    refresh, summary = LiveSession._refresh, live_module.queries.session_summary
    begun, go, hold = threading.Event(), threading.Event(), threading.Event()
    together = threading.Barrier(3, timeout=30)  # one after the other, it is never reached
    reading: list[str] = []

    def held(self: LiveSession) -> None:
        if not begun.is_set():
            begun.set()
            assert go.wait(30)
        refresh(self)

    def slow(reader: Any, root: Any, **options: Any) -> Any:
        if threading.current_thread().name.startswith("look"):
            together.wait()
            reading.append(threading.current_thread().name)
            assert hold.wait(30)
        return summary(reader, root, **options)

    monkeypatch.setattr(LiveSession, "_refresh", held)
    monkeypatch.setattr(live_module.queries, "session_summary", slow)
    counts: list[int] = []

    def look() -> None:
        counts.append(live.session(None)["count"])

    # A refresh under way (of another request): the three looks that come meanwhile need the
    # one after it, made by one of them; then they read together.
    refreshing = threading.Thread(target=lambda: live.session(None))
    refreshing.start()
    assert begun.wait(30)
    threads = [threading.Thread(target=look, name=f"look {n}") for n in range(3)]
    for thread in threads:
        thread.start()
    time.sleep(0.3)  # they wait for the lock
    go.set()
    refreshing.join(30)
    assert wait_until(lambda: len(reading) == 3 or together.broken, 30)
    assert not together.broken and len(reading) == 3  # the three read at the same time
    writing.send(5)
    assert wait_until(writing.settled, 60)
    later = threading.Thread(target=look)
    later.start()  # it needs a refresh, which waits for the three
    later.join(0.5)
    assert later.is_alive() and counts == []
    hold.set()
    for thread in [*threads, later]:
        thread.join(30)
    assert sorted(counts) == [5, 5, 5, 10]
    assert writing.writer.stop(timeout=60)


def test_a_look_reads_its_entries_and_frames_from_files_kept_open(data_folder: Path,
                                                                  demo_decoder: KaitaiDecoder) -> None:
    """A live look keeps the index and data files it reads open until it ends (one open for each
    file instead of one for each message: slow on Windows). What it reads is what a reader that
    opens the files each time reads, also of a file that grew while it was open; nothing stays
    open after it."""
    writing = _Writing(data_folder, demo_decoder)
    writing.send(20)
    assert wait_until(writing.settled, 60)
    kept = SessionReader(writing.session)
    kept.keep_files_open()
    opened = SessionReader(writing.session)
    count = len(kept)
    numbers = range(count)
    assert [kept.frame(n) for n in numbers] == [opened.frame(n) for n in numbers]
    assert [kept.header(n) for n in numbers] == [opened.header(n) for n in numbers]
    assert [kept.previous_decoded(n) for n in numbers] == [opened.previous_decoded(n) for n in numbers]
    files = list(kept._kept.values())  # noqa: SLF001
    assert files and len(files) <= 2 * kept.parts
    writing.send(20)  # the open files grow
    assert wait_until(writing.settled, 60)
    grown = SessionReader(writing.session)
    assert [kept.frame(n) for n in numbers] == [grown.frame(n) for n in numbers]
    kept.close_files()
    assert all(file.closed for file in files)
    assert kept.frame(count - 1) == grown.frame(count - 1)  # opened again for each read

    live = LiveSession(writing.session)
    assert live.message(len(grown) - 1) == queries.message(grown, len(grown) - 1)
    with live._look() as reader:  # noqa: SLF001
        reader.frame(len(grown) - 1)
        files = list(reader._kept.values())  # noqa: SLF001
    assert files and all(file.closed for file in files)
    assert writing.writer.stop(timeout=60)


# One request for each look, kept connections --------------------------------------------


def _live(server: ReportServer, *asked: dict[str, Any]) -> list[tuple[dict[str, Any], bytes]]:
    return looks.decode(_get(server, "live", raw=True, looks=json.dumps(list(asked))))


class TestLiveRequest:
    def test_numbered_again_while_the_count_grew(self, tmp_path: Path, demo_decoder: KaitaiDecoder,
                                                 demo_rules: Any) -> None:
        """The oldest data file is removed for the disk limit, and the session grows by more
        than it lost between two looks: the count alone does not show it (it grew); the first
        data file does. The LiveSession saw the removed file whole, so the answer
        says how many messages it had and goes on from there (the client moves its numbers);
        a LiveSession that did not see it (made later) starts again from 0."""
        rules, described = demo_rules
        source = _record(tmp_path / "source", _results(demo_decoder, rules, 70), 4000, described)
        replay = _Replay(source, tmp_path / "copy" / "20261127-090000")
        groups = replay.groups
        assert len(groups) >= 3 and groups[1].count + groups[2].count > groups[0].count + 2
        replay.show(0, groups[0].count, groups[0].count, groups[0].count)
        replay.show(1, 2, 2, 2)
        live = LiveSession(replay.target)
        asked = {"path": "p", "rows": {"tail": 10}, "message": "last"}
        before, index = live.look(looks.parse(json.dumps([asked]))[0], None, looks.INDEX_LIMIT)
        assert (before["first"], before["count"], before["reset"]) == (groups[0].number, groups[0].count + 2, False)
        replay.remove(0)
        for part in (1, 2):
            group = groups[part]
            replay.show(part, group.count, group.count, group.count)
        again = {**asked, "from": before["count"], "first": before["first"]}
        after, index = live.look(looks.parse(json.dumps([again]))[0], None, looks.INDEX_LIMIT)
        count = groups[1].count + groups[2].count
        assert after["count"] == count > before["count"]  # it grew: the count alone would not tell
        assert (after["first"], after["reset"], after["removed"], after["from"], after["to"]) == \
            (groups[1].number, False, groups[0].count, 2, count)
        assert index == queries.index_bytes(SessionReader(replay.target), 2)
        assert after["rows"]["from"] == count - 10 and after["message"]["entry"]["file"] == groups[2].number
        assert after["session"]["first"] == groups[1].number
        late, index = LiveSession(replay.target).look(looks.parse(json.dumps([again]))[0], None, looks.INDEX_LIMIT)
        assert (late["first"], late["reset"], late["from"], late["to"]) == (groups[1].number, True, 0, count)
        assert "removed" not in late and index == queries.index_bytes(SessionReader(replay.target))
        # The same look without the first data file: the client had no numbers yet.
        fresh, _ = live.look(looks.parse(json.dumps([{**again, "first": None}]))[0], None, looks.INDEX_LIMIT)
        assert not fresh["reset"] and fresh["from"] == before["count"]

    def test_a_large_index_comes_in_parts(self, tmp_path: Path, demo_decoder: KaitaiDecoder,
                                          demo_rules: Any, monkeypatch: pytest.MonkeyPatch) -> None:
        """A tab that comes back after a long time asks again from where each answer stopped."""
        rules, described = demo_rules
        source = _record(tmp_path / "source", _results(demo_decoder, rules, 40), 1_000_000, described)
        monkeypatch.setattr(looks, "INDEX_LIMIT", 6)
        data = tmp_path / "data"
        recordings = data / "recordings"
        (recordings / "d@5005").mkdir(parents=True)
        shutil.copytree(source, recordings / "d@5005" / source.name)
        server = ReportServer(recordings)
        server.start()
        try:
            path = f"d@5005/{source.name}"
            got, have, answers = b"", 0, 0
            while True:
                (answer, index), (other, other_index) = _live(
                    server, {"path": path, "from": have, "rows": {"tail": 5}, "message": "last"},
                    {"path": path, "from": 38})
                answers += 1
                assert answer["from"] == have and len(index) == 13 * (answer["to"] - have) <= 13 * 6
                assert len(other_index) == 13 * (other["to"] - other["from"])  # what the first left of the limit
                got += index
                have = answer["to"]
                if not answer["more"]:
                    break
                assert "rows" not in answer and "message" not in answer
            assert answers == 7 and have == 40
            assert answer["rows"]["to"] == 40 and answer["message"]["record"] is not None
            columns = queries.index_bytes(SessionReader(source))  # times, lengths, statuses of all
            parts = [got[13 * a:13 * b] for a, b in ((0, 6), (6, 12), (12, 18), (18, 24), (24, 30), (30, 36), (36, 40))]
            joined = b"".join(part[:8 * (len(part) // 13)] for part in parts) + \
                b"".join(part[8 * (len(part) // 13):12 * (len(part) // 13)] for part in parts) + \
                b"".join(part[12 * (len(part) // 13):] for part in parts)
            assert joined == columns
        finally:
            server.stop()

    def test_several_sessions_in_one_request(self, data_folder: Path, demo_decoder: KaitaiDecoder) -> None:
        """Together: one request for its sessions, recorded now or not; a session that is not
        there fails alone."""
        writing = _Writing(data_folder, demo_decoder)
        server = ReportServer(writing.recordings)
        server.start()
        try:
            writing.send(30)
            assert wait_until(writing.settled, 60)
            ended = _record(writing.recordings / "e@5006", _results(demo_decoder, writing.rules, 12), 1_000_000,
                            [])
            ended_path = f"e@5006/{ended.name}"
            answers = _live(server, {"path": writing.path, "from": 25, "message": "last", "hits": True},
                            {"path": ended_path, "message": 3}, {"path": "e@5006/nothing"})
            (running, running_index), (other, other_index), (missing, missing_index) = answers
            assert writing.session in server._live  # noqa: SLF001 (answered by its LiveSession)
            assert running["session"]["running"] is True and running["count"] == 30
            assert running_index == queries.index_bytes(SessionReader(writing.session), 25)
            assert running["message"] == json.loads(_dumps(queries.message(SessionReader(writing.session), 29)))
            assert running["hits"] == json.loads(_dumps(queries.rule_hits(SessionReader(writing.session))))
            assert other["session"]["running"] is False and other_index == queries.index_bytes(SessionReader(ended))
            assert other["message"] == json.loads(_dumps(queries.message(SessionReader(ended), 3)))
            assert missing["status"] == 404 and "error" in missing and missing_index == b""
            # A message that is not there fails alone.
            (answer, _), = _live(server, {"path": ended_path, "from": 12, "message": 99})
            assert answer["message"]["status"] == 404 and answer["count"] == 12
            # The session ends: the same request is answered from the files.
            writing.send(4)
            assert writing.writer.stop(timeout=60)
            (answer, index), = _live(server, {"path": writing.path, "from": 30, "first": running["first"],
                                              "rows": {"tail": 50}, "message": "last"})
            assert answer["session"]["running"] is False and answer["count"] == 34 and len(index) == 4 * 13
            assert [row["n"] for row in answer["rows"]["rows"]] == [30, 31, 32, 33]
            assert writing.session not in server._live  # noqa: SLF001
        finally:
            server.stop()
            writing.writer.stop()

    def test_bad_requests(self, data_folder: Path) -> None:
        import urllib.error

        recordings = data_folder / "recordings"
        recordings.mkdir(parents=True)
        server = ReportServer(recordings)
        server.start()
        try:
            for text in ("", "[]", "{}", "[1]", '[{"path": "a", "from": "x"}]', '[{"path": "a", "rule": {}}]',
                         json.dumps([{"path": "a"}] * (looks.LOOKS_LIMIT + 1))):
                with pytest.raises(urllib.error.HTTPError) as error:
                    _get(server, "live", raw=True, looks=text)
                assert error.value.code == 404, text
        finally:
            server.stop()


class TestConnections:
    @staticmethod
    def _ask(connection: Any, server: ReportServer) -> tuple[Any, bytes]:
        connection.request("GET", f"/api/running?token={server.token}")
        answer = connection.getresponse()
        return answer, answer.read()

    def test_a_connection_is_kept_for_more_requests(self, data_folder: Path) -> None:
        import http.client

        (data_folder / "recordings").mkdir(parents=True)
        server = ReportServer(data_folder / "recordings")
        server.start()
        try:
            connection = http.client.HTTPConnection("127.0.0.1", server.port, timeout=30)
            for _ in range(20):
                answer, body = self._ask(connection, server)
                assert answer.status == 200 and json.loads(body)["runs"] == []
                assert answer.getheader("Connection") == "keep-alive"
                assert answer.getheader("Keep-Alive") == f"timeout={server_module.KEEP_ALIVE_SECONDS}"
            assert server.connections_opened == 1
            # An error answer keeps the connection too; a request without the token as well.
            connection.request("GET", f"/api/nothing?token={server.token}")
            assert connection.getresponse().read() and server.connections_opened == 1
            connection.request("GET", "/api/running")
            answer = connection.getresponse()
            assert answer.status == 403 and answer.read() and server.connections_opened == 1
            connection.close()
            # A client that asks to close (as urllib does) gets one answer.
            assert _get(server, "running")["runs"] == [] and server.connections_opened == 2
        finally:
            server.stop()

    def test_connections_over_the_limit_get_one_answer(self, data_folder: Path,
                                                       monkeypatch: pytest.MonkeyPatch) -> None:
        import http.client

        monkeypatch.setattr(server_module, "KEPT_CONNECTIONS", 2)
        (data_folder / "recordings").mkdir(parents=True)
        server = ReportServer(data_folder / "recordings")
        server.start()
        try:
            kept = [http.client.HTTPConnection("127.0.0.1", server.port, timeout=30) for _ in range(3)]
            headers = [self._ask(connection, server)[0].getheader("Connection") for connection in kept]
            assert headers == ["keep-alive", "keep-alive", "close"]
            assert wait_until(lambda: len(server._connections) == 2, 30)  # noqa: SLF001
            for connection in kept:
                connection.close()
        finally:
            server.stop()

    def test_an_idle_connection_is_closed(self, data_folder: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        import http.client

        monkeypatch.setattr(server_module, "KEEP_ALIVE_SECONDS", 0.3)
        (data_folder / "recordings").mkdir(parents=True)
        server = ReportServer(data_folder / "recordings")
        server.start()
        try:
            connection = http.client.HTTPConnection("127.0.0.1", server.port, timeout=30)
            assert self._ask(connection, server)[0].status == 200
            assert wait_until(lambda: not server._connections, 30)  # noqa: SLF001 (its thread ended)
            connection.close()
        finally:
            server.stop()

    @pytest.mark.parametrize("wakes", [True, False], ids=["shutdown-wakes", "shutdown-does-not-wake"])
    def test_stop_ends_kept_connections_at_once(self, data_folder: Path, monkeypatch: pytest.MonkeyPatch,
                                                wakes: bool) -> None:
        """``sirr report`` ends quickly on Ctrl+C (or when VS Code closes its stdin) while
        clients keep connections open. On Windows a shutdown of a socket does not wake the
        thread that waits on it: here a shutdown that fails stands for that."""
        import http.client

        if not wakes:
            monkeypatch.setattr(server_module.socket, "SHUT_RDWR", 99)  # an invalid way: OSError
        (data_folder / "recordings").mkdir(parents=True)
        server = ReportServer(data_folder / "recordings")
        server.start()
        threads = threading.active_count()
        connections = [http.client.HTTPConnection("127.0.0.1", server.port, timeout=10) for _ in range(5)]
        for connection in connections:
            assert self._ask(connection, server)[0].status == 200
        assert threading.active_count() >= threads + 5
        begin = time.monotonic()
        server.stop()
        assert time.monotonic() - begin < 2
        assert wait_until(lambda: threading.active_count() <= threads - 1, 30)  # the serving thread too
        for connection in connections:  # nothing answers any more
            with pytest.raises((OSError, http.client.HTTPException)):
                self._ask(connection, server)
            connection.close()
