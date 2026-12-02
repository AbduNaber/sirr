"""``LiveSession``: what the report server keeps of a session that is recorded now (D-37).

Without it, each request about a session that is recorded read the session's files from
their start, so a request cost more the longer the session was. A LiveSession reads the
files of the session from where its last read stopped, and keeps what the requests of a
look need:

- the data files and their message counts: each index from where it stopped, then the
  frames not indexed yet (as ``SessionReader`` counts them);
- for the latest KEPT_MESSAGES messages: the anomaly lines (as bytes, at most
  KEPT_ANOMALY_BYTES) and what a row says changed (``queries.RowChange``);
- the rule hits (``queries.RuleHits``: for each rule and data file a count and the
  positions hit, 4 bytes a message, at most HITS_RULES rules);
- the drop events of ``events.jsonl`` (the latest).

Each request reads only what is new, then answers with the functions of ``queries`` on a
``SessionReader`` made from what is kept (``SessionReader.known``), so the answers are
those of a ``SessionReader`` for the same files. A request about older messages than
what is kept is read from the files, as for a session that ended.

``fields``, ``changes`` (the whole session) and ``chart`` count on. A
``_Follower`` for each (the fields, What changes by group, at most CHARTS_FOLLOWED
charts; dropped after FOLLOWED_IDLE_SECONDS without a request) reads the change and
anomaly lines of each data file from where it stopped and counts the messages indexed
since its last request (``queries.ChartCounter``, ``queries.ChangeCounter``). They count
the indexed messages only: frames not indexed yet come with the next request. A chart's
time slices and the bins of What changes do not move as the session grows
(``queries.GrowingSlices``, ``queries.GrowingBins``); everything else is the answer of
``queries.chart`` and ``queries.change_summary`` for the same messages. A change file
that is not current (``CannotCount``) is answered from the files.

The removal of the oldest data files for the disk limit does not start the
counts again. Each counter keeps what each data file added (a "share", ``begin_file``) and
the removal takes the part of the files removed away (``remove_files``): the answers are
those of a count of the files left, and no file left is read again. When that cannot be
done exactly (``queries.CannotJoin``: the paths of a structure came in another order in an
older file, or a chart's shares grew over ``queries.CHART_SHARES_BYTES``), that counter is
counted again from the files left, as before. The LiveSession also keeps the message counts
of the data files it saw removed: a look of a client whose numbers start at a removed file
says how many messages were removed (``looks.plan``), and the client moves its numbers
instead of reading everything again. It keeps the latest drop events only (2 ×
``queries.DROPS_LIMIT``; older ones are counted), and a look gives only those the client
does not have.

Order of the writer (``SessionWriter._sync``): the frames are on disk first, then the
anomaly and change lines, then the index entries. Thus the index of a data file is read
before its other files: each indexed message has its lines. The frames after the index
are read before the anomaly lines, and served only up to the first frame that needs a line
not read yet (``readable_tail``): a row is never a warning without its text. A data file is complete when
a later one exists (the writer closed it before it made the next one); it is then read
once more and never again. Removal for the disk limit removes the oldest data files; any
other change of the files read (a file replaced, cut, or gone) makes the LiveSession read
everything again.

What a request of a look needs is read in ``_refresh`` and asked in ``_look``.
``look`` answers a whole look of ``/api/live`` (``sirr.report.looks``) in one
``_look``: the session, the new part of the index, the rows, the message and the rule hits
of one moment. What is not kept (older rows and messages, a page of a rule) is read after
the lock, as by the separate requests. The followers take a ``_Snapshot`` in ``_look`` and
count outside it.
"""

from __future__ import annotations

import bisect
import itertools
import json
import threading
import time
from collections import OrderedDict
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from sirr.decoding import KaitaiDecoder
from sirr.recording import SessionReader
from sirr.recording.changes import (
    ChangeEvent,
    ChangeFile,
    ChangeReader,
    changes_path,
    encode_events,
    is_current,
    resume_encoder,
)
from sirr.recording.index import IndexEntry, Status, data_files
from sirr.recording.reader import (
    GrowingFile,
    IndexFollower,
    KnownPart,
    read_json,
    readable_tail,
    unindexed_entries,
)
from sirr.recording.session import ANOMALIES_SUFFIX, EVENTS_FILE, SESSION_FILE
from sirr.report import looks, queries
from sirr.report.events import DropIndex, EventFields, window as event_window

# The memory bound: the rows and anomalies of the latest messages. A live tab shows the
# end of the session; older messages are read from the files (correct, not as fast).
KEPT_MESSAGES = 10_000
KEPT_ANOMALY_BYTES = 8 * 1024 * 1024
# Messages of the growing data file that are on disk before their change lines (the
# writer writes the frames first): decoded for a request, up to this number.
COMPLETE_LIMIT = 256
OLD_CHANGE_FILES = 2  # change files of complete data files kept for older rows
# Counts that go on with the session: the fields, What changes (by group)
# and the charts of the fields asked for, at most CHARTS_FOLLOWED charts (the Field panel
# shows one at a time). One not asked for FOLLOWED_IDLE_SECONDS is dropped.
CHARTS_FOLLOWED = 4
# The value filters followed (a session tab has one filter at a time).
VALUES_FOLLOWED = 4
FOLLOWED_IDLE_SECONDS = 60.0
FILE_COUNTS = 4096  # message counts of removed data files kept


class _SharedLock:
    """Many holders together (``shared``) or one alone (``alone``). One that waits to be alone
    goes before those that come after it to share, so a refresh is never kept waiting by a
    stream of looks. Not reentrant."""

    def __init__(self) -> None:
        self._condition = threading.Condition(threading.Lock())
        self._sharing = 0
        self._alone = False
        self._waiting_alone = 0

    @contextmanager
    def shared(self) -> Iterator[None]:
        with self._condition:
            while self._alone or self._waiting_alone:
                self._condition.wait()
            self._sharing += 1
        try:
            yield
        finally:
            with self._condition:
                self._sharing -= 1
                if not self._sharing:
                    self._condition.notify_all()

    @contextmanager
    def alone(self) -> Iterator[None]:
        with self._condition:
            self._waiting_alone += 1
            try:
                while self._alone or self._sharing:
                    self._condition.wait()
            finally:
                self._waiting_alone -= 1
            self._alone = True
        try:
            yield
        finally:
            with self._condition:
                self._alone = False
                self._condition.notify_all()


class LiveSessionGone(Exception):
    """The session ended, or its folder is gone: ``SessionReader`` answers it now."""


class CannotCount(Exception):
    """A count that cannot go on from what was read (a change file that is not current, or
    frames of a complete data file that are not indexed): this request is answered from
    the files, as for a session that ended."""


class _FromFiles(Exception):
    """An answer needs more than is kept: it is read from the files."""


_LATER = object()  # a part of an answer read from the files, without the lock
_ANY = object()


@dataclass(frozen=True, slots=True)
class _Full:
    """What a row says changed in the first message of a data file (a full line). It
    compares with the data file before it that has a change line (``_Part.before``)."""

    change: queries.RowChange


@dataclass(eq=False)
class _Part:
    """One data file, its index, anomaly and change files read from where they stopped."""

    number: int
    data_file: Path
    index: IndexFollower
    anomalies_file: GrowingFile
    changes_file: GrowingFile
    tail: list[IndexEntry] = field(default_factory=list)
    new_entries: list[IndexEntry] = field(default_factory=list)  # read by this refresh
    final: bool = False  # a later data file exists: this one does not change any more
    done: bool = False  # index and anomalies read after it became final
    changes_done: bool = False  # change file read after it became final
    # Anomaly lines by position, from min(kept_from, hits_done) on.
    anomalies: OrderedDict[int, bytes] = field(default_factory=OrderedDict)
    anomaly_bytes: int = 0
    hits_done: int = 0  # indexed positions counted in the rule hits
    changes: ChangeReader = field(default_factory=ChangeReader)
    changes_started: bool = False
    has_events: bool = False
    state: dict[str, Any] | None = None  # leaves after the last change line (while needed)
    # The nearest earlier data file with a change line when this one's was first read.
    before: _Part | None = None
    rows: OrderedDict[int, queries.RowChange | _Full] = field(default_factory=OrderedDict)
    kept_from: int = 0  # positions below it: nothing kept (read from the files)

    @property
    def count(self) -> int:
        return self.index.count + len(self.tail)


def _part(number: int, data_file: Path) -> _Part:
    name = data_file.name.removesuffix(".raw")
    return _Part(number, data_file, IndexFollower(data_file),
                 GrowingFile(data_file.with_name(name + ANOMALIES_SUFFIX)),
                 GrowingFile(changes_path(data_file)))


def _parse(line: bytes | None) -> dict[str, Any] | None:
    return json.loads(line) if line is not None else None


@dataclass(frozen=True)
class _Snapshot:
    """What a follower needs of a LiveSession's last refresh: the data files with their
    indexed messages (the messages counted on), and the drop events."""

    generation: int
    seq: int  # one more for each snapshot: a later one has read at least as much
    info: dict[str, Any] | None
    parts: tuple[tuple[int, Path, int], ...]  # (data file number, path, indexed messages)
    complete: bool  # no data file but the last has frames that are not indexed
    drops: tuple[int, int] | None  # the earliest and the latest time (µs) of the drop events read so far
    drop_count: int  # how many drop events were read
    expected: str  # the parser hash of a current change file

    @property
    def count(self) -> int:
        return sum(indexed for _, _, indexed in self.parts)

    def reader(self, directory: Path) -> SessionReader:
        """A reader of the indexed messages (the frames after them are left out)."""
        return SessionReader.known(directory, self.info, [KnownPart(number, path, indexed, [])
                                                          for number, path, indexed in self.parts])


@dataclass(eq=False)
class _Followed:
    """One data file as a follower reads it: its change and anomaly lines from where they
    stopped; the events and warnings read but not counted yet, by position."""

    number: int
    changes_file: GrowingFile
    anomalies_file: GrowingFile | None
    base: int = 0  # the counter's number of its first message (it never changes)
    changes: ChangeReader = field(default_factory=ChangeReader)
    events: dict[int, ChangeEvent] = field(default_factory=dict)
    warnings: dict[int, dict[str, Any]] = field(default_factory=dict)
    paths_given: int = 0
    counted: int = 0  # messages counted
    done: bool = False  # complete and counted: never read again


class _Follower:
    """A count that goes on with the session (``queries.ChartCounter``,
    ``queries.ChangeCounter``, or the paths of ``fields``). Each request counts only the
    messages indexed since the last one; its own lock, so that a long first count does not
    stop the requests of a look.

    The counter keeps what each data file added (``begin_file``), so that the
    removal of the oldest data files takes their part away (``remove_files``) and the files
    left are not counted again. The counter numbers the messages as they come (``base`` of
    each data file) and never again; it answers from the first message left. Any other change
    of the files, or counts that cannot be joined exactly (``queries.CannotJoin``), start it
    again from the start (counted from the files left: ``fallbacks``)."""

    def __init__(self, directory: Path, make: Callable[[], Any], messages: bool, anomalies: bool) -> None:
        self.directory = directory
        self.make = make
        self.messages = messages  # counts messages (not only paths)
        self.anomalies = anomalies  # needs the warnings of messages
        self.lock = threading.Lock()
        self.last_used = time.monotonic()
        self.bytes_before_reset = 0
        self.parts: list[_Followed] = []
        self.counter: Any = None
        self.generation = -1
        self.seq = -1
        self.drops_seen = 0
        self.snapshot: _Snapshot | None = None
        self.removals = 0  # removals of the oldest data files joined (for tests)
        self.fallbacks = 0  # removals that counted the files left again
        self._reset()

    def _reset(self) -> None:
        self.bytes_before_reset += self.bytes_read(before=False)
        self.counter = self.make()
        self.parts = []
        self.drops_seen = 0

    def bytes_read(self, before: bool = True) -> int:
        files = [file for part in self.parts for file in (part.changes_file, part.anomalies_file) if file is not None]
        return (self.bytes_before_reset if before else 0) + sum(file.bytes_read for file in files)

    def update(self, snapshot: _Snapshot, cancelled: Callable[[], bool] = lambda: False) -> None:
        """Count what was indexed since the last update."""
        self.last_used = time.monotonic()
        numbers = [number for number, _, _ in snapshot.parts]
        if snapshot.generation == self.generation and snapshot.seq <= self.seq:
            return  # an older snapshot than one counted already (two requests at the same time)
        if snapshot.generation != self.generation:
            self._reset()  # read again from the start
            self.generation = snapshot.generation
        else:
            self._follow_removal(numbers)
        if not snapshot.complete:
            raise CannotCount("a complete data file has frames that are not indexed")
        try:
            self._update(snapshot, cancelled)
        except GrowingFile.Restarted as exc:
            self._reset()
            raise CannotCount(str(exc)) from None
        except queries.ChartCancelled:
            raise  # stopped between two steps: what was counted stays right
        except BaseException:
            self._reset()  # cut in the middle of a step: counted again next time
            raise
        self.snapshot = snapshot
        self.seq = snapshot.seq

    def _follow_removal(self, numbers: list[int]) -> None:
        """The data files of the snapshot: the oldest of those counted may be gone (removed for
        the disk limit; also several, and also all of them); their part is taken away."""
        listed = set(numbers)
        kept = [part for part in self.parts if part.number in listed]
        gone = self.parts[:len(self.parts) - len(kept)]
        if self.parts[len(gone):] != kept or [part.number for part in kept] != numbers[:len(kept)]:
            self._reset()  # not a removal of the oldest: from the start
            return
        if not gone:
            return
        try:
            self.counter.remove_files([part.number for part in gone])
        except queries.CannotJoin:
            self.fallbacks += 1
            self._reset()
            return
        self.removals += 1
        self.bytes_before_reset += sum(file.bytes_read for part in gone
                                       for file in (part.changes_file, part.anomalies_file) if file is not None)
        self.parts = kept

    def _update(self, snapshot: _Snapshot, cancelled: Callable[[], bool]) -> None:
        counter = self.counter
        if isinstance(counter, queries.ChartCounter) and snapshot.drops is not None \
                and snapshot.drop_count > self.drops_seen:
            counter.fit_drops(*snapshot.drops)
            self.drops_seen = snapshot.drop_count
        reader: SessionReader | None = None
        start = 0
        for i, (number, data_file, indexed) in enumerate(snapshot.parts):
            if i == len(self.parts):
                name = data_file.name.removesuffix(".raw")
                if self.parts:  # numbered on from the data file before it
                    base = self.parts[-1].base + snapshot.parts[i - 1][2]
                else:  # the first, or after all files counted were removed: on from where it stopped
                    base = max(0, getattr(counter, "next", 0))
                self.parts.append(_Followed(number, GrowingFile(changes_path(data_file)),
                                            GrowingFile(data_file.with_name(name + ANOMALIES_SUFFIX))
                                            if self.anomalies else None, base))
                counter.begin_file(number, base)
            part = self.parts[i]
            final = i < len(snapshot.parts) - 1
            if not part.done:
                for event in part.changes.read(part.changes_file.lines()):
                    part.events[event.position] = event
                if indexed and (part.changes.stopped or not is_current(
                        ChangeFile(part.changes.header, [], [], part.changes.covered), snapshot.expected, indexed)):
                    raise CannotCount(f"{changes_path(data_file)} is not current")
                if part.anomalies_file is not None:
                    for line in part.anomalies_file.lines():
                        try:
                            value = json.loads(line)
                        except ValueError:
                            continue
                        if isinstance(value, dict) and isinstance(value.get("i"), int) and value.get("warnings") \
                                and value["i"] >= part.counted:
                            part.warnings[value["i"]] = value
                if len(part.changes.paths) > part.paths_given:
                    self.counter.add_paths(part.changes.paths[part.paths_given:])
                    part.paths_given = len(part.changes.paths)
                if not self.messages:
                    part.counted = indexed  # only the paths are followed
                elif part.counted < indexed:
                    if reader is None:
                        reader = snapshot.reader(self.directory)
                    self._count(reader, part, start, indexed, cancelled)
                if final and part.counted >= indexed:
                    part.done = True
                    part.events, part.warnings, part.changes = {}, {}, ChangeReader()
            start += indexed

    def _count(self, reader: SessionReader, part: _Followed, start: int, indexed: int,
               cancelled: Callable[[], bool]) -> None:
        """Count the messages of ``part`` from where it stopped: the reader numbers them from
        ``start``, the counter from ``part.base``."""
        entries = reader.entries(start + part.counted)
        base = part.base
        try:
            while part.counted < indexed:
                if cancelled():
                    raise queries.ChartCancelled
                wanted = min(queries.CHART_CHUNK, indexed - part.counted)
                chunk = [entry for _, entry in itertools.islice(entries, wanted)]
                if len(chunk) < wanted:
                    raise CannotCount(f"the index of data file {part.number} is shorter than read")
                first = base + part.counted

                def event_of(number: int) -> ChangeEvent | None:
                    return part.events.pop(number - base, None)

                if isinstance(self.counter, queries.ChartCounter):
                    self.counter.feed(first, chunk, event_of,
                                      lambda number: part.warnings.pop(number - base, None))
                else:
                    self.counter.feed(first, [entry.status for entry in chunk], event_of)
                part.counted += len(chunk)
                for position in [p for p in part.warnings if p < part.counted]:
                    del part.warnings[position]
        finally:
            entries.close()  # type: ignore[attr-defined]


class LiveSession:
    """What the report server keeps of one session that is recorded now. Thread safe: a
    refresh (what is new) changes what is kept alone; the requests read it together, and
    each request about older messages reads the files without the lock. What a request
    changes (the followers, the snapshot count) has a small lock of its own."""

    def __init__(self, directory: Path) -> None:
        self.directory = directory
        self.last_used = time.monotonic()
        self.checked = 0.0  # when the report server last saw that the session is recorded (monotonic)
        self._lock = _SharedLock()
        self._requests_lock = threading.Lock()  # what requests change while they share _lock
        self._old_lock = threading.Lock()
        self._old_changes: OrderedDict[int, ChangeFile] = OrderedDict()
        self._decoder: KaitaiDecoder | None = None
        self._bytes_before_reset = 0
        self._parts: list[_Part] = []
        self._events_file = GrowingFile(directory / EVENTS_FILE)
        self._generation = 0  # one more each time everything is read again
        self._snapshots = 0
        self._followers: OrderedDict[tuple[Any, ...], _Follower] = OrderedDict()
        # Refreshes begun so far. A request notes it before it takes the lock: a refresh
        # numbered above that began after the request came and read everything written before it.
        self._refreshes_begun = 0
        self._clear()

    def _files(self) -> list[GrowingFile]:
        return [self._events_file] + [file for part in self._parts for file in (
            part.index.file, part.anomalies_file, part.changes_file)]

    def _clear(self) -> None:
        """Forget everything read: the next refresh reads the session from its start."""
        self._bytes_before_reset += sum(file.bytes_read for file in self._files())
        self._generation += 1
        self._fresh_from = 0  # the refresh whose reading is kept (its number); 0: none
        self._info: dict[str, Any] | None = None
        self._parts: list[_Part] = []
        self._starts: list[int] = []
        self._count = 0
        self._window_start = 0  # the first message whose rows and anomalies are kept
        self._events_file = GrowingFile(self.directory / EVENTS_FILE)
        # The latest drop events (at most 2 × queries.DROPS_LIMIT), how many came
        # before them, the datagrams and records dropped in all, and the earliest and latest time.
        self._events: list[dict[str, Any]] = []
        self._events_before = 0
        self._dropped = 0
        self._drop_times: tuple[int, int] | None = None
        # Every drop event as a time and a count (the events of Go to)
        self._drop_index = DropIndex(self.directory / EVENTS_FILE)
        # The message count of each complete data file seen, the latest FILE_COUNTS of them:
        # how many messages a removal took away (``removed_between``).
        self._file_counts: OrderedDict[int, int] = OrderedDict()
        self._latest: _Part | None = None  # the latest data file with a change line
        self._hits = queries.RuleHits()  # of the indexed messages, by data file
        self._expected = ""  # the parser hash a current change file has
        self._irregular = False  # a complete data file's change file is not current

    # Requests ---------------------------------------------------------------------------

    def session(self, root: Path | None) -> dict[str, Any]:
        """``/api/session``."""
        with self._look() as reader:
            return queries.session_summary(reader, root)

    def _drop_events(self) -> tuple[list[dict[str, Any]], int, int]:
        return self._events, self._events_before, self._dropped

    def removed_between(self, before: int | None, now: int | None) -> int | None:
        """The messages of the data files from ``before`` up to ``now`` (not included), all
        removed for the disk limit; None when it is not known (a client then reads again)."""
        if before is None or now is None or before >= now or now - before > FILE_COUNTS:
            return None
        with self._lock.shared():
            counts = [self._file_counts.get(number) for number in range(before, now)]
        return None if None in counts else sum(counts)  # type: ignore[arg-type]

    def index(self, first: int) -> bytes:
        """``/api/index?from=first``."""
        with self._look() as reader:
            return queries.index_bytes(reader, first)

    def message(self, number: int) -> dict[str, Any]:
        """``/api/message?n=number``."""
        with self._look() as reader:
            found = self._kept_message(reader, number)
        return found if found is not _LATER else queries.message(SessionReader(self.directory, growing=True), number)

    def ask_message(self, number: int, ask: Callable[[SessionReader], Any]) -> Any:
        """``ask`` about message ``number`` with a reader that has it: what is kept, else the
        files (``/api/field-ranges``)."""
        with self._look() as reader:
            if number >= self._window_start:
                return ask(reader)
        return ask(SessionReader(self.directory, growing=True))

    def rows(self, begin: int, end: int) -> dict[str, Any]:
        """``/api/rows?from=begin&to=end``."""
        with self._look() as reader:
            found = self._kept_rows(reader, begin, end)
            complete = self._complete_numbers()
        return found if found is not _LATER else self._rows_from_files(begin, end, complete)

    def rule_hits(self, query: dict[str, str] | None = None) -> dict[str, Any]:
        """``/api/rule-hits``: the overview, or a page of one rule's messages
        (``queries.rule_hits``). A page is made without the lock: it may read anomaly files."""
        query = query or {}
        chosen = queries.rule_choice(query)
        with self._look() as reader:
            parts, extra = self._hit_parts(reader)
            if chosen is None:
                return queries.with_unchecked(self._hits.overview(parts, extra), self.directory, self._info)
            view = self._hits.view(chosen)
        begin, _, latest, end = queries.page_range(query)
        return view.page(parts, begin, extra, latest, end)

    def look(self, look: looks.Look, root: Path | None, budget: int) -> tuple[dict[str, Any], bytes]:
        """``/api/live``: the parts of one look, from one refresh (``sirr.report.looks``). What
        is not kept (older rows and messages, a page of a rule) is read without the lock (a
        page of a value is counted on by its follower, ``value_matches``);
        when the oldest data files were removed meanwhile, that part says so (409) and the
        next look starts again."""
        chosen = queries.rule_choice(look.rule) if look.rule else None
        with self._look() as reader:
            first, count = queries.first_file(reader), len(reader)
            removed = None
            if look.first is not None and first is not None and look.first < first \
                    and first - look.first <= FILE_COUNTS:
                counts = [self._file_counts.get(number) for number in range(look.first, first)]
                removed = None if None in counts else sum(counts)  # type: ignore[arg-type]
            plan = looks.plan(look, count, first, budget, removed)
            index = queries.index_bytes(reader, plan.start, plan.end)
            summary = queries.session_summary(reader, root, drops_from=look.drops, parts_from=plan.parts_from,
                                              drop_events=self._drop_events())
            answer = looks.head(look, plan, first, count, index, summary)
            rows = message = None
            if plan.rows is not None:
                rows = looks.part(lambda: self._kept_rows(reader, *plan.rows))  # type: ignore[misc]
                complete = self._complete_numbers()
            if plan.message is not None:
                number = plan.message
                message = looks.part(lambda: self._kept_message(reader, number))
            source = None
            if plan.source is not None:
                newest = plan.source
                source = looks.part(lambda: queries.source(reader, newest))
            hits = view = None
            if not answer["more"] and (look.hits or chosen is not None):
                parts, extra = self._hit_parts(reader)
                if look.hits:
                    hits = queries.with_unchecked(self._hits.overview(parts, extra), self.directory, self._info)
                if chosen is not None:
                    view = self._hits.view(chosen)
        if rows is _LATER:
            rows = looks.part(lambda: self._rows_from_files(*plan.rows, complete, first))  # type: ignore[misc]
        if message is _LATER:
            message = looks.part(lambda: self._message_from_files(number, first))
        for key, value in (("rows", rows), ("message", message), ("hits", hits)):
            if value is not None:
                answer[key] = value
        if view is not None and plan.rule is not None:
            begin, _, latest, end = queries.page_range(plan.rule)
            answer["rule"] = looks.part(lambda: view.page(parts, begin, extra, latest, end))
        if plan.value is not None and not answer["more"]:  # Counted on, after the lock
            asked = plan.value
            answer["value"] = looks.part(lambda: self.value_matches(*queries.value_choice(asked), asked, first))
        if source is not None:
            answer["source"] = source
        return answer, index

    def _kept_message(self, reader: SessionReader, number: int) -> Any:
        """A message from what is kept; ``_LATER`` when it is older (read from the files)."""
        return queries.message(reader, number) if number >= self._window_start else _LATER

    def _message_from_files(self, number: int, first: int | None) -> dict[str, Any]:
        fresh = SessionReader(self.directory, growing=True)
        if queries.first_file(fresh) != first:
            raise looks.Renumbered
        return queries.message(fresh, number)

    def _kept_rows(self, reader: SessionReader, begin: int, end: int) -> Any:
        """Rows from what is kept; ``_LATER`` when they are read from the files."""
        if max(0, begin) >= self._window_start and not self._irregular:
            try:
                return queries.rows(reader, begin, end, change_of=self._change_of(reader))
            except _FromFiles:
                pass
        return _LATER

    def _complete_numbers(self) -> set[int]:
        return {part.number for part in self._parts if part.final and part.changes_done}

    def _rows_from_files(self, begin: int, end: int, complete: set[int], first: Any = _ANY) -> dict[str, Any]:
        """Rows read from the files (older messages); with ``first``, ``looks.Renumbered``
        when the files are not numbered as the look was."""
        fresh = SessionReader(self.directory, growing=True)
        if first is not _ANY and queries.first_file(fresh) != first:
            raise looks.Renumbered
        return queries.rows(fresh, begin, end, self._old_change_files(fresh, complete))

    def _hit_parts(self, reader: SessionReader) -> tuple[list[tuple[int, int, int, Path]], list[tuple[int, Any]]]:
        """The data files for ``queries.RuleHits`` and the warnings of frames not indexed yet
        (counted for this answer only)."""
        parts = [(part.number, start, part.count, part.anomalies_file.path)
                 for part, start in zip(self._parts, self._starts, strict=True)]
        extra = []
        for part, start in zip(self._parts, self._starts, strict=True):
            for k, entry in enumerate(part.tail):
                if entry.status is Status.WARNING:
                    number = start + part.index.count + k
                    keys = queries.warning_keys(reader.anomaly(number))
                    if keys:
                        extra.append((number, keys))
        return parts, extra

    def fields(self) -> dict[str, Any]:
        """``/api/fields`` of the indexed messages: the paths of the change files, counted on."""
        follower, snapshot = self._follow(("fields",), lambda: queries.SessionPaths(by_file=True), messages=False)
        with follower.lock:
            follower.update(snapshot)
            return queries.fields_of(follower.counter)

    def changes(self, group: bool) -> dict[str, Any]:
        """``/api/changes`` (the whole session) of the indexed messages, counted on. Its
        ``bins`` are slices of a width that does not move as the session grows
        (``queries.GrowingBins``); everything else is the answer of ``queries.change_summary``."""
        follower, snapshot = self._follow(("changes", group), lambda: queries.ChangeCounter(group, shares=True))
        with follower.lock:
            follower.update(snapshot)
            answer = follower.counter.answer(0, follower.counter.messages)
            reader = (follower.snapshot or snapshot).reader(self.directory)
        # The times of the first and last changes, read from the index (outside the lock)
        return queries.add_change_times(answer, lambda number: reader.entry(number).timestamp_us)

    def chart(self, text: str, cancelled: Callable[[], bool] = lambda: False, first: Any = _ANY) -> dict[str, Any]:
        """``/api/chart`` of the indexed messages, counted on. Its time slices do not move as the
        session grows (``queries.GrowingSlices``); its totals and changes are those of
        ``queries.chart`` for the same messages. ``first``: the first data file of
        the client's numbers; the answer then says the session's (``first``) and how many
        messages were removed since (``removed``), or ``reset`` when that is not known."""
        if cancelled():
            raise queries.ChartCancelled
        follower, snapshot = self._chart_follower(text)
        with follower.lock:
            follower.update(snapshot, cancelled)
            answer = follower.counter.answer(snapshot.info, pages=False)
        return self._numbered(answer, first, snapshot)

    def chart_changes(self, text: str, begin: int | None, end: int | None, latest: bool,
                      numbers: bool, first: Any = _ANY) -> dict[str, Any]:
        """``/api/chart-changes`` of the chart of ``text`` (``queries.chart_changes``)."""
        follower, snapshot = self._chart_follower(text)
        with follower.lock:
            follower.update(snapshot)
            counted = follower.snapshot or snapshot
            answer = queries.chart_changes(follower.counter.pages(), lambda: counted.reader(self.directory),
                                           follower.counter.paths, begin, end, latest, numbers)
        return self._numbered(answer, first, counted)

    def value_matches(self, path: str, value: Any, query: dict[str, str], first: Any = _ANY) -> dict[str, Any]:
        """``/api/value-matches``: a page of the indexed messages in which the
        field ``path`` has ``value`` (``queries.ValueMatches``), counted on as the session grows:
        each request feeds only the messages indexed since the last one. ``first``: the first
        data file of the numbers of a look; another one now: ``looks.Renumbered``."""
        text = json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
        follower, snapshot = self._follow(("value", path, text), lambda: queries.ValueMatches(path, value))
        with follower.lock:
            follower.update(snapshot)
            counted = follower.snapshot or snapshot
            if first is not _ANY and (counted.parts[0][0] if counted.parts else None) != first:
                raise looks.Renumbered
            return queries.value_page(follower.counter, query)

    def events(self, gap_us: int, at: int | None, before: int, after: int, first: int | None = None) -> dict[str, Any]:
        """``/api/events``: a window of the events of the indexed messages
        (``sirr.report.events.window``), read from the files after the lock; the drop events
        are those this LiveSession read (``DropIndex``). Nothing is followed: a window reads
        what it lists, so the end grows with the session. ``first``: the client's first data
        file; when the oldest ones were removed since, ``at`` is in the client's numbers and
        the answer says ``removed`` (or ``reset``)."""
        with self._look():
            with self._requests_lock:
                snapshot = self._snapshot()
            drops, decoder = self._drop_index, self._decoder
        now = snapshot.parts[0][0] if snapshot.parts else None
        if first is not None and first != now and at is not None:
            removed = self.removed_between(first, now)
            if removed is not None:
                at = max(0, at - removed)
        reader = SessionReader.known(self.directory, snapshot.info, [
            KnownPart(number, path, indexed, []) for number, path, indexed in snapshot.parts], None, decoder)
        answer = event_window(reader, EventFields.of(self.directory), gap_us, at, before, after, drops, live=True)
        self._decoder = self._decoder or reader.loaded_decoder
        return self._numbered(answer, first, snapshot)

    def _numbered(self, answer: dict[str, Any], asked: Any, snapshot: _Snapshot) -> dict[str, Any]:
        """``first`` and ``removed`` (or ``reset``) for a client that gave its first data file."""
        if asked is _ANY:
            return answer
        first = snapshot.parts[0][0] if snapshot.parts else None
        answer["first"] = first
        if asked is not None and asked != first:
            removed = self.removed_between(asked, first)
            answer["removed" if removed is not None else "reset"] = removed if removed is not None else True
        return answer

    def followed_bytes(self) -> int:
        """All bytes the followers of ``fields``, ``changes`` and ``chart`` read (for tests)."""
        with self._lock.shared(), self._requests_lock:
            followers = list(self._followers.values())
        return sum(follower.bytes_read() for follower in followers)

    def _chart_follower(self, text: str) -> tuple[_Follower, _Snapshot]:
        queries.parse(text)  # a bad path: QueryError before anything is kept
        return self._follow(("chart", text), lambda: queries.ChartCounter(
            queries.SessionPaths(), text, queries.GrowingSlices(), shares=True), anomalies=True)

    def _follow(self, key: tuple[Any, ...], make: Callable[[], Any], messages: bool = True,
                anomalies: bool = False) -> tuple[_Follower, _Snapshot]:
        """The follower of ``key`` (made when there is none) and the snapshot of a refresh."""
        with self._look(), self._requests_lock:
            now = time.monotonic()
            for old, kept in list(self._followers.items()):
                if now - kept.last_used > FOLLOWED_IDLE_SECONDS:
                    del self._followers[old]
            follower = self._followers.get(key)
            if follower is None:
                follower = self._followers[key] = _Follower(self.directory, make, messages, anomalies)
                for kind, limit in (("chart", CHARTS_FOLLOWED), ("value", VALUES_FOLLOWED)):
                    kept = [old for old in self._followers if old[0] == kind]
                    for old in kept[:max(0, len(kept) - limit)]:
                        del self._followers[old]
            self._followers.move_to_end(key)
            follower.last_used = now
            return follower, self._snapshot()

    def _snapshot(self) -> _Snapshot:
        self._snapshots += 1
        return _Snapshot(self._generation, self._snapshots, self._info,
                         tuple((part.number, part.data_file, part.index.count) for part in self._parts),
                         all(not part.tail for part in self._parts[:-1]), self._drop_times,
                         self._events_before + len(self._events),
                         self._expected)

    def bytes_read(self) -> int:
        """All bytes read so far from the index, anomaly, change and event files (for tests:
        a request reads only what is new)."""
        with self._lock.shared():
            return self._bytes_before_reset + sum(file.bytes_read for file in self._files())

    @contextmanager
    def _look(self) -> Iterator[SessionReader]:
        """A reader of what is kept, once a refresh that began after this request came has read
        what is new; the lock is shared meanwhile.

        A refresh changes what is kept, so it runs alone; the requests then read together.
        Before, each request held the lock alone to the end of its answer: with several tabs
        on a slow file system or a slow machine (Windows), their looks went one after the
        other (9 tabs: about 1 look a second each, 1 tab: 8). Requests that come while a
        refresh runs take the one after it together, instead of each reading again in turn
        (a refresh of L ms let N tabs look at most 1000 / L / N times a second)."""
        asked = self._refreshes_begun  # before the lock: refreshes that began before this request
        while True:
            with self._lock.shared():
                if self._fresh_from > asked:
                    self.last_used = time.monotonic()
                    reader = SessionReader.known(self.directory, self._info, [
                        KnownPart(part.number, part.data_file, part.index.count, part.tail,
                                  self._anomaly_of(part), part.kept_from) for part in self._parts],
                        self._events, self._decoder)
                    reader.keep_files_open()  # closed with the lock: a removal for the disk limit waits no longer
                    try:
                        yield reader
                    finally:
                        reader.close_files()
                    self._decoder = reader.loaded_decoder or self._decoder
                    return
            with self._lock.alone():
                self.last_used = time.monotonic()
                if self._fresh_from <= asked:  # else another request's refresh read it meanwhile
                    self._refresh_now()

    def _refresh_now(self) -> None:
        """A refresh, numbered; called with the lock held alone. A refresh cut in the middle
        reads everything again next time."""
        self._refreshes_begun += 1
        number = self._refreshes_begun
        try:
            try:
                self._refresh()
            except GrowingFile.Restarted:
                self._clear()
                self._refresh()
        except LiveSessionGone:
            raise
        except (GrowingFile.Restarted, OSError) as exc:
            # Changed again while it was read, or a file that cannot be read now (on
            # Windows, one that is being removed): this request is read from the files.
            self._clear()
            raise LiveSessionGone(str(exc)) from None
        except Exception:
            self._clear()
            raise
        self._fresh_from = number

    @staticmethod
    def _anomaly_of(part: _Part) -> Callable[[int], dict[str, Any] | None]:
        return lambda position: _parse(part.anomalies.get(position))

    # Rows -------------------------------------------------------------------------------

    def _change_of(self, reader: SessionReader) -> Callable[[int], queries.RowChange]:
        """``change_of`` for ``queries.rows`` from what is kept; ``_FromFiles`` when it is
        not kept."""
        present = {part.number: part for part in self._parts}
        current: dict[int, bool] = {}
        completed: dict[int, tuple[dict[int, queries.RowChange], bool]] = {}

        def before_present(part: _Part) -> bool:
            # Removal for the disk limit takes the oldest data files: when the one compared
            # with is gone, no earlier one has a change line, and the message is the first.
            return part.before is not None and present.get(part.before.number) is part.before

        def change_of(number: int) -> queries.RowChange:
            index = bisect.bisect_right(self._starts, number) - 1
            part, position = self._parts[index], number - self._starts[index]
            if index not in current:
                current[index] = self._current(part)
            if not current[index]:  # the open data file: its last lines are not written yet
                if index not in completed:
                    before = part.before.state if part.before is not None and before_present(part) else None
                    completed[index] = self._complete(reader, part, self._starts[index], before)
                events, usable = completed[index]
                if position in events:
                    return events[position]
                if not usable:
                    return queries.NO_CHANGE
            if position < part.kept_from:
                raise _FromFiles
            found = part.rows.get(position, queries.NO_CHANGE)
            if isinstance(found, _Full):
                return found.change if before_present(part) else None
            return found

        return change_of

    def _current(self, part: _Part) -> bool:
        return is_current(ChangeFile(part.changes.header, [], [], part.changes.covered), self._expected, part.count)

    def _complete(self, reader: SessionReader, part: _Part, start: int,
                  before: dict[str, Any] | None) -> tuple[dict[int, queries.RowChange], bool]:
        """What the rows of the messages after the last change line of the open data file
        say, decoded as ``SessionReader.changes`` completes the file in memory; and whether
        the file's lines are used (``usable``)."""
        header = part.changes.header
        usable = header is not None and header.get("parser") == self._expected
        first = part.changes.covered if usable else 0
        if part.final or part.count - first > COMPLETE_LIMIT:
            raise _FromFiles  # a complete data file whose change file is not: rebuilt from the files
        paths = list(part.changes.paths) if usable else []
        state = part.state if usable and part.has_events else None
        encoder = resume_encoder(part.number, (header or {}).get("parser", "") if usable else self._expected,
                                 paths, state)
        events = {event.position: queries.row_change(event, before if event.full else None)
                  for event in encode_events(encoder, paths, ((position, reader.fields_or_none(start + position))
                                                              for position in range(first, part.count)))}
        return events, usable

    def _old_change_files(self, reader: SessionReader, complete: set[int]) -> Callable[[int], Any]:
        """``changes`` for ``queries.rows`` of older messages: the change files of complete
        data files are kept (the latest OLD_CHANGE_FILES), the others read."""
        def get(part: int) -> Any:
            number = reader.file_number(part)
            if number not in complete:
                return reader.changes(part)
            with self._old_lock:
                found = self._old_changes.get(number)
                if found is not None:
                    self._old_changes.move_to_end(number)
                    return found
            found = reader.changes(part)
            with self._old_lock:
                self._old_changes[number] = found
                while len(self._old_changes) > OLD_CHANGE_FILES:
                    self._old_changes.popitem(last=False)
            return found
        return get

    # Reading what is new ------------------------------------------------------------------

    def _refresh(self) -> None:
        """Read what was written since the last refresh."""
        info = read_json(self.directory / SESSION_FILE)
        if info is not None and info.get("end"):
            raise LiveSessionGone(f"{self.directory} has ended")
        try:
            listing = data_files(self.directory)
        except FileNotFoundError:
            raise LiveSessionGone(f"{self.directory} is gone") from None
        self._info = info
        recorded = (info or {}).get("parser_copy", {}).get("hash")
        if recorded:
            self._expected = recorded
        elif not self._expected:
            self._expected = SessionReader.known(self.directory, info, []).change_parser_hash()
        self._follow_listing(listing)
        for part in self._parts:  # the index first: each indexed message has its lines
            if not part.done:
                part.new_entries = part.index.read()
                part.tail = unindexed_entries(part.data_file, part.number, part.index.last)
                # The anomaly lines after the frames: a frame is on disk before its line, so
                # the frames are served up to the first whose line is not read yet.
                self._read_anomalies(part)
                part.tail = readable_tail(part.tail, part.index.count, part.anomalies.__contains__)
        self._starts, total = [], 0
        for part in self._parts:
            self._starts.append(total)
            total += part.count
        self._count = total
        boundary = max(0, total - KEPT_MESSAGES)
        first = next((i for i, (part, start) in enumerate(zip(self._parts, self._starts, strict=True))
                      if start + part.count > boundary), len(self._parts) - 1)
        for i in range(first - 1, -1, -1):  # the state before the first data file kept
            part = self._parts[i]
            if not part.changes_done:
                part.kept_from = part.count
                self._read_changes(part)
                part.changes_done = True
            if part.has_events:
                break
        for i, (part, start) in enumerate(zip(self._parts, self._starts, strict=True)):
            part.kept_from = max(part.kept_from, min(part.count, boundary - start))
            if not part.done:
                self._count_hits(part)
                part.done = part.final
            if i >= first and not part.changes_done:
                self._read_changes(part)
                part.changes_done = part.final
            self._trim(part)
        for line in self._events_file.lines():
            try:
                value = json.loads(line)
            except ValueError:
                continue
            if isinstance(value, dict) and value.get("event") in queries.DROP_EVENTS:
                self._events.append(value)
                self._drop_index.add(value)
                self._dropped += int(value.get("count", 1))
                for ts in queries.drop_times([value]):
                    low, high = self._drop_times or (ts, ts)
                    self._drop_times = (min(low, ts), max(high, ts))
        if len(self._events) > 2 * queries.DROPS_LIMIT:  # the oldest are only counted
            cut = len(self._events) - queries.DROPS_LIMIT
            self._events_before += cut
            del self._events[:cut]
        self._keep_anomaly_bytes()
        opened = self._parts[-1] if self._parts else None
        for part in self._parts:  # only the states still needed
            if part is not self._latest and (opened is None or part is not opened.before) and part is not opened:
                part.state = None
        self._irregular = any(part.final and part.changes_done and not self._current(part) for part in self._parts)
        self._window_start = self._count
        for part, start in zip(self._parts, self._starts, strict=True):
            if part.kept_from < part.count:
                self._window_start = start + part.kept_from
                break

    def _follow_listing(self, listing: list[tuple[int, Path]]) -> None:
        """Follow the data files listed now: the oldest may be gone (removed for the disk
        limit), new ones come after the others. Anything else: read everything again."""
        numbers = {number for number, _ in listing}
        known = [part.number for part in self._parts]
        kept = [part for part in self._parts if part.number in numbers]
        if [part.number for part in kept] != known[len(known) - len(kept):]:
            raise GrowingFile.Restarted(str(self.directory))
        for part in self._parts:
            if part.number not in numbers:
                self._hits.drop(part.number)
                if self._latest is part:
                    self._latest = None
                if part.final and part.done:  # its count is final: a client can move its numbers
                    self._file_counts[part.number] = part.count
                    while len(self._file_counts) > FILE_COUNTS:
                        self._file_counts.popitem(last=False)
        newest = known[-1] if known else 0
        old = set(known)
        added = [_part(number, path) for number, path in listing if number not in old]
        if any(part.number < newest for part in added):
            raise GrowingFile.Restarted(str(self.directory))
        self._parts = kept + added
        for part in self._parts[:-1]:
            part.final = True

    def _read_anomalies(self, part: _Part) -> None:
        """The new lines of the anomaly file, as ``SessionReader.anomaly`` reads them."""
        keep = min(part.kept_from, part.hits_done)
        for line in part.anomalies_file.lines():
            try:
                value = json.loads(line)
            except ValueError:
                continue
            if not isinstance(value, dict) or not isinstance(value.get("i"), int):
                continue
            position = value["i"]
            if position < keep:
                continue
            old = part.anomalies.get(position)
            part.anomaly_bytes += len(line) - (len(old) if old is not None else 0)
            part.anomalies[position] = line

    def _count_hits(self, part: _Part) -> None:
        """Count the rule hits of the messages indexed by this refresh."""
        for k, entry in enumerate(part.new_entries):
            if entry.status is Status.WARNING:
                position = part.hits_done + k
                keys = queries.warning_keys(_parse(part.anomalies.get(position)))
                if keys:
                    self._hits.add(part.number, position, keys)
        part.hits_done += len(part.new_entries)
        part.new_entries = []

    def _read_changes(self, part: _Part) -> None:
        """The new lines of the change file: the state after them, and the rows of kept messages."""
        if not part.changes_started:
            part.changes_started = True
            part.before = self._latest
        lines = part.changes_file.lines()
        before = part.before.state if part.before is not None else None
        for event in part.changes.read(lines):
            if event.full:
                part.state = event.set
            else:
                if part.state is None:
                    part.state = {}
                for path in event.removed:
                    part.state.pop(path, None)
                part.state.update(event.set)
            if not part.has_events:
                part.has_events = True
                self._latest = part
            if event.position >= part.kept_from:
                part.rows[event.position] = (_Full(queries.row_change(event, before)) if event.full
                                             else queries.row_change(event, None))

    def _trim(self, part: _Part) -> None:
        """Forget the rows and anomaly lines below ``kept_from`` (lines of messages not
        counted in the rule hits yet stay)."""
        _drop_below(part.rows, part.kept_from)
        limit = min(part.kept_from, part.hits_done)
        while part.anomalies:
            position, line = next(iter(part.anomalies.items()))
            if position >= limit:
                break
            part.anomalies.popitem(last=False)
            part.anomaly_bytes -= len(line)

    def _keep_anomaly_bytes(self) -> None:
        """Keep at most KEPT_ANOMALY_BYTES of anomaly lines: the oldest go first, and with
        them the rows of their messages and of all messages before them."""
        total = sum(part.anomaly_bytes for part in self._parts)
        for i, part in enumerate(self._parts):
            if total <= KEPT_ANOMALY_BYTES:
                return
            dropped = False
            while total > KEPT_ANOMALY_BYTES and part.anomalies:
                position, line = next(iter(part.anomalies.items()))
                if position >= part.hits_done:
                    break  # not counted in the rule hits yet
                part.anomalies.popitem(last=False)
                part.anomaly_bytes -= len(line)
                total -= len(line)
                part.kept_from = max(part.kept_from, position + 1)
                dropped = True
            if dropped:
                for earlier in self._parts[:i]:
                    earlier.kept_from = earlier.count
                    _drop_below(earlier.rows, earlier.kept_from)
                _drop_below(part.rows, part.kept_from)
            if part.anomalies and total > KEPT_ANOMALY_BYTES:
                return  # the rest is not counted yet


def _drop_below(kept: OrderedDict[int, Any], limit: int) -> None:
    while kept:
        position = next(iter(kept))
        if position >= limit:
            break
        kept.popitem(last=False)


__all__ = ["CHARTS_FOLLOWED", "KEPT_ANOMALY_BYTES", "KEPT_MESSAGES", "CannotCount", "LiveSession", "LiveSessionGone"]
