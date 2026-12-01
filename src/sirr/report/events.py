"""The events of Go to (D-41 point 4; D-45 point 1): ``/api/events``.

The moments of a session a user jumps to with g, in message order:

- a change of an enum or boolean field: its value differs from the one in the decoded message
  before it (the session's schema copy, parser/schema.ksy, says which fields are enums or
  booleans; a session without one: the recorded values say it, an enum is ``{"name", "value"}``
  and a boolean is true or false). A field that is not in the message before is no change;
- every message with warnings: one event, its first warning and how many more it has;
- a gap in reception: no datagram for longer than ``gap`` seconds (the run's
  no_data_timeout_seconds while it records, else GAP_SECONDS), at the first message after it;
- a drop event of events.jsonl, at the first message received at or after its time: the
  message n with ts(n - 1) < time <= ts(n) (the last message of a session that ended takes
  those after it).

Each event depends only on its message and the message before it, so a part of the list can
be found without the rest. The list of a session can be very long (millions of warnings): the
server never holds it. A request asks for a window around a message (``window``): the events
before it (the latest ``before`` of them) and from it on (the first ``after``). It reads the
index, change and anomaly files from there (a binary search in the change and anomaly lines,
which are in position order) and stops after EVENTS_WORK messages or EVENTS_BYTES bytes of
lines on each side; the answer then holds fewer events and says where to go on (``from``,
``to``). The value of each field before the window comes from decoding the decoded message
before it (at most EVENT_LOOKBACK messages back; further back, the next decoded message gives
the first values, as at the start of a session).

Memory: for each change file read, its path table (LRU of PATH_TABLES files); the drop
events of a session as times and counts (``DropIndex``, at most DROPS_INDEXED; older ones are
read from events.jsonl when a window needs them).
"""

from __future__ import annotations

import bisect
import json
import math
import os
import re
import threading
from array import array
from collections import OrderedDict, deque
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import IO, Any

from sirr.recording import RecordUnavailable, SessionReader
from sirr.recording.changes import CHANGES_FORMAT, ChangeEvent, changes_path, flatten
from sirr.recording.index import Status
from sirr.recording.reader import read_json, read_json_lines
from sirr.recording.session import ANOMALIES_SUFFIX, DATAGRAMS_DROPPED, EVENTS_FILE, RECORDS_DROPPED
from sirr.report.queries import QueryError, _data_root, first_file, query_number, same_value, warning_keys

EVENTS_WINDOW = 100  # events on each side of a request, by default
EVENTS_PAGE = 500  # events on each side of a request, at most
EVENTS_WORK = 50_000  # messages looked at on each side of a request, at most
EVENTS_BYTES = 8 * 1024 * 1024  # bytes of change and anomaly lines read on each side, at most
EVENT_LOOKBACK = 65_536  # a change compares with a decoded message at most this far before
SEGMENT = 64  # the first stretch read before a window's message, at least (then twice as long each time)
GAP_SECONDS = 5.0  # the default no_data_timeout_seconds of a run
SCHEMA_COPY = "schema.ksy"
PATH_TABLES = 64  # path tables of change files kept (LRU)
DROPS_INDEXED = 1_000_000  # drop events of a session kept as times (17 bytes each)
SEEK_BLOCK = 64 * 1024  # a binary search in lines stops at this many bytes, then reads on
DROP_EVENTS = (DATAGRAMS_DROPPED, RECORDS_DROPPED)

_LINE_POSITION = re.compile(rb'\{"i":\s*(\d+)')
_PAIR_INDEX = re.compile(rb'[\[,]\[(\d+),')  # the path number of each pair of a "set" line
_ELEMENT = re.compile(r"\[\d+\]")
_MISSING = object()


# Which fields --------------------------------------------------------------------------------

class EventFields:
    """Which fields' changes are events: the kind (``enum`` or ``boolean``) of a concrete path,
    from the generic paths of the schema (``samples[*].mode``); ``schema`` None: by the
    recorded value."""

    _cache: OrderedDict[tuple[Path, int, int], EventFields] = OrderedDict()
    _cache_lock = threading.Lock()

    def __init__(self, schema: dict[str, str] | None) -> None:
        self.schema = schema
        self._kinds: dict[str, str | None] = {}

    @classmethod
    def of(cls, session: Path) -> EventFields:
        """From the session's schema copy (``parser/schema.ksy``); by value without one. The
        latest 16 are kept (by the copy's time and size)."""
        from sirr.protocols.schema import SchemaError, schema_fields
        from sirr.recording.session import PARSER_DIRECTORY

        path = session / PARSER_DIRECTORY / SCHEMA_COPY
        try:
            status = path.stat()
        except OSError:
            return cls(None)
        key = (path, status.st_mtime_ns, status.st_size)
        with cls._cache_lock:
            found = cls._cache.get(key)
            if found is not None:
                cls._cache.move_to_end(key)
                return found
        try:
            fields = schema_fields(path)
        except (SchemaError, OSError, ValueError):
            return cls(None)
        made = cls({item.path: item.kind for item in fields if item.kind in ("enum", "boolean")})
        with cls._cache_lock:
            cls._cache[key] = made
            while len(cls._cache) > 16:
                cls._cache.popitem(last=False)
        return made

    def kind(self, path: str, value: Any) -> str | None:
        if self.schema is None:
            if isinstance(value, bool):
                return "boolean"
            if isinstance(value, dict) and value.keys() == {"name", "value"}:
                return "enum"
            return None
        known = self._kinds.get(path, _MISSING)
        if known is _MISSING:
            if len(self._kinds) > 100_000:
                self._kinds.clear()
            known = self._kinds[path] = self.schema.get(_ELEMENT.sub("[*]", path))
        return known  # type: ignore[return-value]

    @property
    def none(self) -> bool:
        """The schema has no enum or boolean field: no change is an event."""
        return self.schema is not None and not self.schema


# The drop events -----------------------------------------------------------------------------

class DropIndex:
    """The drop events of a session as times (µs), counts and kinds, in time order. At most
    DROPS_INDEXED: over it the oldest are forgotten, and a window before the earliest kept
    reads them from events.jsonl (``between``)."""

    def __init__(self, events_file: Path) -> None:
        self.events_file = events_file
        self.times, self.counts, self.records = array("q"), array("q"), array("b")
        self.forgotten_until: int | None = None  # the latest time forgotten
        self._lock = threading.Lock()

    @classmethod
    def read(cls, directory: Path) -> DropIndex:
        """The drop events of a session's events.jsonl."""
        index = cls(directory / EVENTS_FILE)
        for event in read_json_lines(index.events_file):
            index.add(event)
        return index

    def add(self, event: dict[str, Any]) -> None:
        """One line of events.jsonl (other events are left out)."""
        dropped = _drop(event)
        if dropped is None:
            return
        ts, count, records = dropped
        with self._lock:
            if self.times and ts < self.times[-1]:
                at = bisect.bisect_right(self.times, ts)
                self.times.insert(at, ts)
                self.counts.insert(at, count)
                self.records.insert(at, records)
            else:
                self.times.append(ts)
                self.counts.append(count)
                self.records.append(records)
            if len(self.times) > DROPS_INDEXED:
                cut = len(self.times) - DROPS_INDEXED // 2
                self.forgotten_until = max(self.forgotten_until or self.times[cut - 1], self.times[cut - 1])
                del self.times[:cut], self.counts[:cut], self.records[:cut]

    def between(self, low: int | None, high: int | None) -> list[tuple[int, int, bool]]:
        """The drop events of times ``low < ts <= high`` (None: no limit): (ts, count, records)."""
        with self._lock:
            start = 0 if low is None else bisect.bisect_right(self.times, low)
            end = len(self.times) if high is None else bisect.bisect_right(self.times, high)
            found = [(self.times[k], self.counts[k], bool(self.records[k])) for k in range(start, end)]
            forgotten = self.forgotten_until
        if forgotten is not None and (low is None or low < forgotten):
            old = [d for d in (_drop(event) for event in read_json_lines(self.events_file)) if d is not None
                   and d[0] <= forgotten and (low is None or d[0] > low) and (high is None or d[0] <= high)]
            found = sorted(old) + [drop for drop in found if drop[0] > forgotten]
        return found


def _drop(event: Any) -> tuple[int, int, bool] | None:
    from sirr.recording.reader import _timestamp_us  # same parsing as the reader

    if not isinstance(event, dict) or event.get("event") not in DROP_EVENTS:
        return None
    ts = _timestamp_us(event.get("timestamp"))
    if ts is None:
        return None
    try:
        count = int(event.get("count", 1))
    except (TypeError, ValueError):
        count = 1
    return ts, count, event.get("event") == RECORDS_DROPPED


# Lines in position order ---------------------------------------------------------------------

def _seek(file: IO[bytes], size: int, target: int) -> int:
    """A line start of a change or anomaly file before every line of a position at or after
    ``target``, and near the first one (a binary search: lines are in position order)."""
    low, high = 0, size if target > 0 else 0
    while high - low > SEEK_BLOCK:
        middle = (low + high) // 2
        file.seek(middle)
        file.readline()  # the rest of the line cut
        found = None
        while file.tell() < high:
            start = file.tell()
            line = file.readline()
            if not line.endswith(b"\n"):
                break
            match = _LINE_POSITION.match(line)
            if match:
                found = (int(match.group(1)), start + len(line))
                break
        if found is not None and found[0] < target:
            low = found[1]
        else:
            high = middle
    return low


class _PathTable:
    """The path table of one change file up to ``scanned`` (its ``{"paths"}`` lines)."""

    def __init__(self, identity: tuple[int, int]) -> None:
        self.identity = identity
        self.scanned = 0
        self.paths: list[str] = []
        self.lock = threading.Lock()

    def cover(self, file: IO[bytes], upto: int) -> None:
        """Read the path lines up to byte ``upto`` (the line there included)."""
        with self.lock:
            while self.scanned < upto:
                file.seek(self.scanned)
                data = file.read(min(1 << 20, upto - self.scanned))
                if not data.endswith(b"\n"):
                    data += file.readline()
                end = data.rfind(b"\n") + 1
                if not end:
                    break  # a line being written
                at = 0
                while True:
                    at = data.find(b'{"paths":', at, end)
                    if at < 0:
                        break
                    stop = data.index(b"\n", at)
                    if at == 0 or data[at - 1:at] == b"\n":
                        try:
                            value = json.loads(data[at:stop])
                        except ValueError:
                            value = None
                        if isinstance(value, dict) and isinstance(value.get("paths"), list):
                            self.paths.extend(str(path) for path in value["paths"])
                    at = stop
                self.scanned += end


_TABLES: OrderedDict[Path, _PathTable] = OrderedDict()
_TABLES_LOCK = threading.Lock()


def _table(path: Path, identity: tuple[int, int]) -> _PathTable:
    with _TABLES_LOCK:
        table = _TABLES.get(path)
        if table is None or table.identity != identity:
            table = _TABLES[path] = _PathTable(identity)
        _TABLES.move_to_end(path)
        while len(_TABLES) > PATH_TABLES:
            _TABLES.popitem(last=False)
        return table


@dataclass
class _Budget:
    """What one side of a request has read: messages and bytes of lines."""

    messages: int = 0
    bytes: int = 0

    @property
    def spent(self) -> bool:
        return self.messages >= EVENTS_WORK or self.bytes >= EVENTS_BYTES


class _OverBudget(Exception):
    pass


class _ChangeLines:
    """The change lines of one data file from a position on, read as they are needed
    (``at``). ``tracked``: the path numbers whose changes can be events, None: any."""

    def __init__(self, path: Path, position: int, budget: _Budget, fields: EventFields) -> None:
        self.budget, self.fields = budget, fields
        self.file: IO[bytes] = path.open("rb")
        status = os.fstat(self.file.fileno())
        self.table = _table(path, (status.st_dev, status.st_ino))
        self.size = status.st_size
        start = _seek(self.file, self.size, position)
        self.table.cover(self.file, start)
        self.file.seek(start)
        self.offset = start
        self.tracked: set[int] | None = None if fields.schema is None else set()
        self._known = 0
        self._next: ChangeEvent | None = None
        self._position = -1
        self._done = False
        self._advance(position)

    def close(self) -> None:
        self.file.close()

    def _tracked(self) -> set[int] | None:
        if self.tracked is not None and self._known < len(self.table.paths):
            paths = self.table.paths
            for number in range(self._known, len(paths)):
                if self.fields.kind(paths[number], None) is not None:
                    self.tracked.add(number)
            self._known = len(paths)
        return self.tracked

    def _advance(self, position: int) -> None:
        """The next line of a position at or after ``position``."""
        while not self._done and self._position < position:
            line = self.file.readline()
            if not line.endswith(b"\n"):
                self._done = True  # the end, or a line being written
                return
            start, self.offset = self.offset, self.offset + len(line)
            self.budget.bytes += len(line)
            match = _LINE_POSITION.match(line)
            if match is None:
                if line.startswith(b'{"paths":') and start >= self.table.scanned:
                    self.table.cover(self.file, self.offset)
                    self.file.seek(self.offset)
                continue
            number = int(match.group(1))
            if number < position:
                continue  # before the window: its values come from the message before it
            self._position = number
            self._next = self._parse(line, number)

    def _parse(self, line: bytes, number: int) -> ChangeEvent | None:
        tracked = self._tracked()
        if tracked is not None and b'"full"' not in line and b'"del"' not in line:
            if not any(int(found) in tracked for found in _PAIR_INDEX.findall(line)):
                return ChangeEvent(number, {}, (), False)  # no change of an event field
        try:
            value = json.loads(line)
        except ValueError:
            self._done = True
            return None
        paths = self.table.paths
        try:
            if "full" in value:
                return ChangeEvent(number, {paths[n]: v for n, v in value["full"]}, (), True)
            return ChangeEvent(number, {paths[n]: v for n, v in value.get("set", ()) if tracked is None or n in tracked},
                               tuple(paths[n] for n in value.get("del", ())), False)
        except (IndexError, TypeError, ValueError):
            self._done = True
            return None

    def at(self, position: int) -> ChangeEvent | None:
        """The change line of the message at ``position`` (None: no change, or not decoded)."""
        self._advance(position)
        if self._position == position and self._next is not None:
            found, self._next = self._next, None
            return found
        return None


class _ListedChanges:
    """The change lines of a data file in memory (a change file made again, ``reader.changes``)."""

    def __init__(self, events: list[ChangeEvent]) -> None:
        self.events = events
        self.positions = [event.position for event in events]

    def at(self, position: int) -> ChangeEvent | None:
        k = bisect.bisect_left(self.positions, position)
        return self.events[k] if k < len(self.events) and self.positions[k] == position else None

    def close(self) -> None:
        pass


class _AnomalyLines:
    """The warnings of the anomaly lines of one data file from a position on (``at``)."""

    def __init__(self, path: Path, position: int, budget: _Budget) -> None:
        self.budget = budget
        try:
            self.file: IO[bytes] | None = path.open("rb")
        except OSError:
            self.file = None
            return
        size = self.file.seek(0, 2)
        self.file.seek(_seek(self.file, size, position))
        self._position, self._line = -1, b""

    def close(self) -> None:
        if self.file is not None:
            self.file.close()

    def at(self, position: int) -> list[tuple[str, str]]:
        """The warnings (field, text) of the message at ``position``."""
        if self.file is None:
            return []
        while self._position < position:
            line = self.file.readline()
            if not line.endswith(b"\n"):
                self.file.seek(-len(line), 1)  # a line being written: maybe complete later
                return []
            self.budget.bytes += len(line)
            match = _LINE_POSITION.match(line)
            if match:
                self._position, self._line = int(match.group(1)), line
        if self._position != position or b'"warnings"' not in self._line:
            return []
        try:
            value = json.loads(self._line)
        except ValueError:
            return []
        return warning_keys(value) if isinstance(value, dict) else []


# The window ----------------------------------------------------------------------------------

class _Look:
    """What one request needs to find events: the reader, the fields, the gap, the drops."""

    def __init__(self, reader: SessionReader, fields: EventFields, gap_us: int, drops: DropIndex,
                 ended: bool, end: int) -> None:
        self.reader, self.fields, self.gap_us, self.drops, self.ended, self.end = reader, fields, gap_us, drops, ended, end
        self._parts = [reader.part_range(part) for part in range(reader.parts)]
        self._starts = [start for start, _ in self._parts]
        self._checked: dict[int, Any] = {}
        self.decoded = 0  # messages decoded for the values before a window (for tests)

    def tracked(self, leaves: dict[str, Any]) -> dict[str, Any]:
        kind = self.fields.kind
        return {path: value for path, value in leaves.items() if kind(path, value) is not None}

    def values_of(self, number: int) -> dict[str, Any]:
        """The event fields of a decoded message, by decoding it ({} when it cannot be)."""
        self.decoded += 1
        try:
            fields = self.reader.decoded_fields(number)
        except (RecordUnavailable, OSError, IndexError):
            fields = None
        return self.tracked(flatten(fields)) if fields else {}

    def changes(self, part: int, position: int, budget: _Budget) -> _ChangeLines | _ListedChanges | None:
        """The change lines of data file ``part`` from ``position`` on; None when no change
        can be an event (the schema has no enum or boolean field)."""
        if self.fields.none:
            return None
        listed = self._checked.get(part)
        if listed is None:
            listed = self._checked[part] = self._check(part)
        if isinstance(listed, list):
            return _ListedChanges(listed)
        try:
            return _ChangeLines(listed, position, budget, self.fields)
        except OSError:
            return _ListedChanges([])

    def _check(self, part: int) -> Path | list[ChangeEvent]:
        """The change file of a data file when it is current (made with this parser and, but for
        the data file a session that is recorded now writes, complete); else its events made
        again (``SessionReader.changes``: written again when no writer has it)."""
        reader = self.reader
        path = changes_path(reader.data_file(part))
        start, end = self._parts[part]
        growing = not self.ended and part == len(self._parts) - 1
        try:
            with path.open("rb") as file:
                header = json.loads(file.readline() or b"null")
                size = file.seek(0, 2)
                file.seek(max(0, size - 4096))
                tail = file.read().split(b"\n")[:-1]
        except (OSError, ValueError):
            header, tail = None, []
        current = (isinstance(header, dict) and header.get("format") == CHANGES_FORMAT
                   and header.get("parser") == reader.change_parser_hash())
        if current and not growing:
            covered = 0
            for line in reversed(tail):
                if line.startswith(b'{"to":'):
                    try:
                        covered = int(json.loads(line)["to"])
                    except (ValueError, KeyError, TypeError):
                        covered = 0
                    break
            current = covered >= end - start
        if current:
            return path
        try:
            return reader.changes(part).events
        except (OSError, RecordUnavailable):
            return []

    def part_of(self, number: int) -> int:
        return bisect.bisect_right(self._starts, number) - 1

    def part_range(self, part: int) -> tuple[int, int]:
        return self._parts[part]


def _scan(look: _Look, first: int, last: int, budget: _Budget, emit: Callable[[dict[str, Any]], None],
          enough: Callable[[], bool] = lambda: False, spent: str = "stop") -> int:
    """Look at messages ``first`` to ``last - 1`` in order and ``emit`` their events; stop after
    a message when ``enough()``. When the budget is spent (``spent``): "stop" after the message,
    "abort" (bytes only: the messages are counted before) raises ``_OverBudget``, "go on" reads
    on to ``last``. Returns the next message to look at."""
    reader, gap_us, kind = look.reader, look.gap_us, look.fields.kind
    previous = reader.previous_decoded(first, EVENT_LOOKBACK) if first > 0 else None
    values: dict[str, Any] | None = look.values_of(previous) if previous is not None else None
    last_decoded = previous
    try:
        before_us: int | None = reader.entry(first - 1).timestamp_us if first > 0 else None
    except (RecordUnavailable, IndexError):
        before_us = None
    number = first
    while number < last:
        part = look.part_of(number)
        start, end = look.part_range(part)
        stop = min(last, end)
        changes = look.changes(part, number - start, budget)
        anomalies: _AnomalyLines | None = None
        entries = reader.entries(number)
        try:
            for number, entry in entries:  # noqa: B020 (the number goes on)
                if number >= stop:
                    break
                ts, position = entry.timestamp_us, number - start
                if before_us is not None and ts - before_us > gap_us:
                    emit({"n": number, "ts": ts, "kind": "gap", "seconds": round((ts - before_us) / 1e6, 3)})
                drops = look.drops.between(before_us, ts) if before_us is None or ts > before_us else []
                if look.ended and number == look.end - 1:  # the drops after the last message
                    drops += look.drops.between(ts if before_us is None else max(ts, before_us), None)
                for at, count, records in drops:
                    emit({"n": number, "ts": at, "kind": "drop", "count": count,
                          "what": "records" if records else "datagrams"})
                before_us = ts
                change = changes.at(position) if changes is not None else None
                if entry.status.decoded:
                    if last_decoded is not None and number - last_decoded > EVENT_LOOKBACK:
                        values = None
                    if values is None:
                        values = (look.tracked(change.set) if change is not None and change.full
                                  else look.values_of(number))
                    elif change is not None:
                        if change.full:
                            new = look.tracked(change.set)
                            for path, value in new.items():
                                old = values.get(path, _MISSING)
                                if old is not _MISSING and not same_value(old, value):
                                    emit({"n": number, "ts": ts, "kind": "change", "field": path, "from": old, "to": value})
                            values = new
                        else:
                            for path in change.removed:
                                values.pop(path, None)
                            for path, value in change.set.items():
                                if kind(path, value) is None:
                                    values.pop(path, None)
                                    continue
                                old = values.get(path, _MISSING)
                                values[path] = value
                                if old is not _MISSING and not same_value(old, value):
                                    emit({"n": number, "ts": ts, "kind": "change", "field": path, "from": old, "to": value})
                    last_decoded = number
                if entry.status is Status.WARNING:
                    if anomalies is None:
                        data_file = reader.data_file(part)
                        anomalies = _AnomalyLines(data_file.with_name(data_file.name.removesuffix(".raw") + ANOMALIES_SUFFIX),
                                                  position, budget)
                    keys = anomalies.at(position)
                    if keys:
                        emit({"n": number, "ts": ts, "kind": "warning", "field": keys[0][0], "message": keys[0][1],
                              "more": len(keys) - 1})
                budget.messages += 1
                number += 1
                if spent == "abort" and budget.bytes >= EVENTS_BYTES:
                    raise _OverBudget
                if enough() or (spent == "stop" and budget.spent):
                    return number
            else:
                return number  # no more entries (a data file removed meanwhile)
        finally:
            entries.close()  # type: ignore[attr-defined]
            if changes is not None:
                changes.close()
            if anomalies is not None:
                anomalies.close()
    return number


def _earlier(look: _Look, at: int, wanted: int) -> tuple[list[dict[str, Any]], int]:
    """The latest ``wanted`` events of messages before ``at``, and the first message they cover:
    stretches before ``at`` (SEGMENT messages or twice ``wanted``, then twice as many each time), each read in
    order, until enough events or the budget is spent."""
    found: list[dict[str, Any]] = []
    end, budget = at, _Budget()
    size = first = max(SEGMENT, 2 * wanted)
    while end > 0 and len(found) < wanted and budget.messages < EVENTS_WORK:
        start = max(0, end - min(size, EVENTS_WORK - budget.messages))
        need = wanted - len(found)
        kept: deque[dict[str, Any]] = deque(maxlen=need)
        dropped: list[int] = []

        def emit(event: dict[str, Any], kept: deque[dict[str, Any]] = kept, need: int = need,
                 dropped: list[int] = dropped) -> None:
            if len(kept) == need:
                dropped[:] = [kept[0]["n"]]
            kept.append(event)

        try:
            _scan(look, start, end, budget, emit, spent="abort" if size > first else "go on")
        except _OverBudget:
            break
        if dropped:
            cut = dropped[0]
            events = [event for event in kept if event["n"] > cut]
            if not events and not found:  # one message with more events than wanted: all of them
                every: list[dict[str, Any]] = []
                _scan(look, cut, cut + 1, _Budget(), every.append, spent="go on")
                return every, cut
            return events + found, cut + 1
        found = list(kept) + found
        end, size = start, size * 2
    return found, end


def window(reader: SessionReader, fields: EventFields, gap_us: int, at: int | None, before: int, after: int,
           drops: DropIndex, *, live: bool, end: int | None = None) -> dict[str, Any]:
    """``/api/events``: the events around message ``at`` (None: the end) of the first ``end``
    messages (default: all): the latest ``before`` of the messages before it and the first
    ``after`` from it on, in message order. ``from`` and ``to``: every event of the messages
    ``from`` to ``to - 1`` is listed; ``earlier`` and ``later``: there are messages before and
    after them to look at."""
    total = len(reader) if end is None else min(end, len(reader))
    at = total if at is None else max(0, min(at, total))
    before, after = max(0, min(before, EVENTS_PAGE)), max(0, min(after, EVENTS_PAGE))
    look = _Look(reader, fields, gap_us, drops, ended=not live, end=total)
    later: list[dict[str, Any]] = []
    to = at
    if after and at < total:
        to = _scan(look, at, total, _Budget(), later.append, lambda: len(later) >= after)
    earlier, start = _earlier(look, at, before) if before and at > 0 else ([], at)
    return {"events": earlier + later, "from": start, "to": to, "earlier": start > 0, "later": to < total,
            "messages": total, "live": live, "gap": gap_us / 1e6, "first": first_file(reader)}


# The request ---------------------------------------------------------------------------------

@dataclass(frozen=True)
class Asked:
    """What a request of ``/api/events`` asks: the message, how many events on each side, the
    gap, and the client's first data file (``first``; None: not given)."""

    at: int | None
    before: int
    after: int
    first: int | None

    @classmethod
    def of(cls, query: dict[str, str]) -> Asked:
        at = query_number(query, "at", -1)
        before, after = (query_number(query, key, EVENTS_WINDOW) for key in ("before", "after"))
        if before < 0 or after < 0:
            raise QueryError("events: before= and after= take a count of events")
        first = query_number(query, "first", -1)
        return cls(None if at < 0 else at, before, after, None if first < 0 else first)


def gap_of(query: dict[str, str], timeout: float | None) -> float:
    """The seconds without a datagram that make a gap: ``gap=`` of the request, else the run's
    NO DATA timeout (``timeout``, while it records), else GAP_SECONDS."""
    text = query.get("gap")
    if text:
        try:
            seconds = float(text)
        except ValueError:
            raise QueryError(f"events: gap= takes seconds, not {text}") from None
        if not math.isfinite(seconds) or seconds <= 0:
            raise QueryError(f"events: gap= takes seconds above 0, not {text}")
        return seconds
    return timeout if timeout is not None and math.isfinite(timeout) and timeout > 0 else GAP_SECONDS


def run_timeout(root: Path, session: Path) -> float | None:
    """The NO DATA timeout of the run that records ``session`` now, from its running file
    (``no_data_timeout``, D-22); None when it has none (the unmatched session of a shared port
    has no running file; a run of 0.25 or before wrote none)."""
    from sirr.run.running import RUNNING_DIRECTORY

    data_root = _data_root(root)
    if data_root is None:
        return None
    value = (read_json(data_root / RUNNING_DIRECTORY / f"{session.parent.name}.json") or {}).get("no_data_timeout")
    return float(value) if isinstance(value, (int, float)) and not isinstance(value, bool) else None


def events_of(reader: SessionReader, fields: EventFields, gap_us: int, drops: DropIndex, *,
              live: bool = False, end: int | None = None) -> Iterator[dict[str, Any]]:
    """Every event of a session, window by window (for tests and tools: it reads the whole
    session; a request never does)."""
    at, total = 0, len(reader) if end is None else end
    while at < total:
        answer = window(reader, fields, gap_us, at, 0, EVENTS_PAGE, drops, live=live, end=end)
        yield from answer["events"]
        if answer["to"] <= at:
            break
        at = answer["to"]


__all__ = ["DropIndex", "EVENTS_PAGE", "EVENTS_WINDOW", "EVENTS_WORK", "EventFields", "events_of", "gap_of",
           "run_timeout", "window"]
