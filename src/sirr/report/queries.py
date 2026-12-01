"""What the viewer asks about recordings, answered from ``SessionReader``.

Everything here is computed from the session's files (format 2): listings from
directories and ``session.json``, message lists from the index, messages by
decoding their frames, and fields, charts and changes from the change files.
Nothing is kept between requests except what ``SessionPaths`` holds; a session that
is recorded now is followed by its ``LiveSession`` (sirr.report.live), which calls these
functions on a ``SessionReader`` made from what it keeps, and keeps the passes of charts
and What changes (``ChartCounter``, ``ChangeCounter``) to count on as the session grows.

Answers have a limit (D-37): the rule hits list each rule's latest messages
and give the others in pages; a chart lists its latest changes and gives the others, and
the messages of all its changes, in pages (``chart_changes``).
"""

from __future__ import annotations

import bisect
import heapq
import itertools
import json
import math
import re
import struct
import threading
from array import array
from collections import Counter, OrderedDict, deque
from collections.abc import Callable, Iterator, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from sirr.core.rules import WILDCARD, RulesError, format_path, parse_path
from sirr.recording import RecordUnavailable, SessionReader
from sirr.recording.index import Status, data_files
from sirr.recording.reader import read_json
from sirr.recording.session import (
    ANOMALIES_SUFFIX,
    DATAGRAMS_DROPPED,
    RECORDS_DROPPED,
    SESSION_FILE,
    is_session_directory,
    session_order,
)

CHART_BUCKETS = 2048
CHART_LANE_LIMIT = 32
CHANGE_LIST = 50000
CHANGE_TRANSITIONS = 200
CHANGE_TEXT_FIELDS = 4

Path_ = tuple[str | int, ...]


class QueryError(ValueError):
    """A request that cannot be answered: an unknown folder, a bad path or message."""


# Listings --------------------------------------------------------------------------


def classify(folder: Path) -> str:
    """``session``, ``config`` (a run's folder of sessions) or ``root``."""
    if (folder / SESSION_FILE).is_file() or any(True for _ in data_files(folder)):
        return "session"
    if any(is_session_directory(path) for path in folder.iterdir()):
        return "config"
    return "root"


def list_configs(folder: Path, root: Path | None = None) -> list[dict[str, Any]]:
    """The run folders (``meter@5005``) of a recording directory; ``running`` when the latest
    session of one is being recorded now (``root``: the served recording directory)."""
    configs = []
    for entry in sorted(folder.iterdir()):
        if not entry.is_dir():
            continue
        sessions = sorted(p.name for p in entry.iterdir() if is_session_directory(p))
        if sessions:
            configs.append({"name": entry.name, "sessions": len(sessions), "latest": sessions[-1],
                            "running": root is not None and is_running(root, entry / sessions[-1])})
    return configs


# Rows of ended sessions kept by a SessionRows (a row is the session.json and a few numbers).
SESSION_ROWS = 4096


class SessionRows:
    """The rows of ``list_sessions`` of the sessions that ended: an ended session
    does not change, so its folder is walked (for its size) and its session.json read once. A
    row is used again while its session.json has the same time and size, so a session that
    ``sirr run`` repaired is read again. At most ``limit`` rows, the latest used kept."""

    def __init__(self, limit: int = SESSION_ROWS) -> None:
        self.limit = limit
        self._rows: OrderedDict[Path, tuple[tuple[int, int], dict[str, Any]]] = OrderedDict()
        self._lock = threading.Lock()
        self.read = 0  # rows made from the files (for tests)

    def get(self, path: Path, signature: tuple[int, int]) -> dict[str, Any] | None:
        with self._lock:
            kept = self._rows.get(path)
            if kept is None or kept[0] != signature:
                return None
            self._rows.move_to_end(path)
            return kept[1]

    def put(self, path: Path, signature: tuple[int, int], row: dict[str, Any]) -> None:
        with self._lock:
            self._rows[path] = (signature, row)
            self._rows.move_to_end(path)
            while len(self._rows) > self.limit:
                self._rows.popitem(last=False)


def list_sessions(folder: Path, root: Path | None = None, rows_kept: SessionRows | None = None) -> list[dict[str, Any]]:
    """The sessions of a run folder, newest first: name, size, ``info`` (the session.json:
    start, end, counters), the time of session.json and ``running``. Only the latest session
    of the folder can be recorded now. ``rows_kept``: the rows of ended sessions are kept
    there and used again (one stat of session.json for each such session)."""
    entries = sorted((p for p in folder.iterdir() if is_session_directory(p)), key=lambda p: p.name, reverse=True)
    latest = max(entries, key=session_order, default=None)
    rows = []
    for entry in entries:
        try:
            stat = (entry / SESSION_FILE).stat()
            signature: tuple[int, int] | None = (stat.st_mtime_ns, stat.st_size)
        except OSError:
            signature = None
        kept = rows_kept.get(entry, signature) if rows_kept is not None and signature is not None else None
        if kept is not None:
            rows.append(dict(kept))
            continue
        size, modified = 0, 0.0
        for path in entry.rglob("*"):
            try:
                stat = path.stat()
            except OSError:
                continue
            if path.is_file():
                size += stat.st_size
            if path.name == SESSION_FILE:
                modified = stat.st_mtime
        info = read_json(entry / SESSION_FILE)
        row = {"name": entry.name, "size": size, "info": info, "modified": modified * 1000,
               "running": root is not None and entry == latest and is_running(root, entry)}
        if rows_kept is not None:
            rows_kept.read += 1
            if signature is not None and info and info.get("end"):
                rows_kept.put(entry, signature, row)
        rows.append(row)
    return rows


# Running sessions (docs/DECISIONS.md, D-22 and D-30) -----------------------------------


def _data_root(root: Path) -> Path | None:
    """The data folder the served recording directory belongs to, if it is one's ``recordings/``."""
    return root.parent if root.name == "recordings" else None


def _run_listens(running: Path, name: str) -> bool:
    """Whether the run ``name`` has a running file. The unmatched session of a port with a
    protocol (``port-N-unmatched``, D-17, D-42) has none of its own: it is recorded while any
    run on port N has one."""
    if (running / f"{name}.json").is_file():
        return True
    bare = re.fullmatch(r"port-(\d+)-unmatched", name)
    return bool(bare) and running.is_dir() and any(running.glob(f"*@{bare.group(1)}.json"))


def is_running(root: Path, session: Path) -> bool:
    """Whether ``session`` is being recorded now: its run (``meter@5005``, or
    ``port-N-unmatched``) has a running file, the session is the latest of that run and its
    ``session.json`` has no end."""
    from sirr.run.running import RUNNING_DIRECTORY

    data_root = _data_root(root)
    if data_root is None or not _run_listens(data_root / RUNNING_DIRECTORY, session.parent.name):
        return False
    latest = max((p for p in session.parent.iterdir() if is_session_directory(p)), key=session_order, default=None)
    if latest is None or latest.name != session.name:
        return False
    info = read_json(session / SESSION_FILE)
    return not (info and info.get("end"))


def running_status(root: Path) -> dict[str, Any]:
    """What listens now, for a UI: the runs of ``.running/`` (dead processes pruned) and one
    line for a status bar, ``lab: 5005, 5006 · ad hoc: 5009``. ``saved``: the saved run a run
    belongs to (``sirr.run.running.saved_owners``) and ``saved_how``: ``started`` (started from
    it) or ``matched`` (started without it; a line of it starts exactly this run); a run of no
    saved run has ``saved: null`` and no ``saved_how``. A run with a protocol has ``unmatched``:
    the datagrams of its port's unmatched session recorded now (``unmatched_now``)."""
    from sirr.protocols.library import DataFolder
    from sirr.run.running import origin_text, prune, saved_owners

    data_root = _data_root(root)
    data = DataFolder(data_root) if data_root is not None else None
    runs = prune(data)[0] if data is not None else []
    owners = saved_owners(data, runs) if data is not None else {}
    unmatched: dict[int, int] = {}
    rows = []
    for run in sorted(runs, key=lambda run: (run.port, run.protocol or "")):
        owner = owners.get(run.name)
        row = {"name": run.name, "protocol": run.protocol, "port": run.port, "rules_file": run.rules_file,
               "origin": origin_text(run, owners), "saved": owner[0] if owner else None, "start": run.start,
               "pid": run.pid, "command": run.command, "no_data_timeout": run.no_data_timeout}
        if owner:
            row["saved_how"] = owner[1]
        if run.protocol is not None:
            if run.port not in unmatched:
                unmatched[run.port] = unmatched_now(root, run.port)
            row["unmatched"] = unmatched[run.port]
        rows.append(row)
    return {"runs": rows, "text": listening_text(rows)}


def unmatched_now(root: Path, port: int) -> int:
    """The datagrams that no protocol of port ``port`` reads, in its unmatched session recorded
    now (``port-N-unmatched``, D-17): the ``received`` counter of the session's session.json,
    which the writer rewrites every few seconds (no data file is read); 0 when the port has no
    such session being recorded. The UI shows the ≠ other row of a port only from the first."""
    folder = root / f"port-{port}-unmatched"
    if not folder.is_dir():
        return 0
    latest = max((path for path in folder.iterdir() if is_session_directory(path)), key=session_order, default=None)
    if latest is None or not is_running(root, latest):
        return 0
    counters = (read_json(latest / SESSION_FILE) or {}).get("counters") or {}
    try:
        return int(counters.get("received", counters.get("recorded", 0)) or 0)
    except (TypeError, ValueError):
        return 0


def listening_text(runs: list[dict[str, Any]]) -> str:
    """``lab: 5005, 5006 · ad hoc: 5009``: the ports that listen, grouped by the saved file
    that started them (D-25 rule 3); ``nothing listens`` when none does."""
    groups: dict[str, list[int]] = {}
    for run in runs:
        saved = run.get("saved") or {}
        name = str(saved.get("file", "")).removesuffix(".run") if saved else "ad hoc"
        ports = groups.setdefault(name, [])
        if run["port"] not in ports:
            ports.append(run["port"])
    if not groups:
        return "nothing listens"
    ordered = sorted(groups, key=lambda name: (name == "ad hoc", name))
    return " · ".join(f"{name}: {', '.join(str(port) for port in sorted(groups[name]))}" for name in ordered)


# Sessions ----------------------------------------------------------------------------


# Rule hits (answers with a limit) ----------------------------------------

# A "rule" of /api/rule-hits is a field and a warning text, as the warnings were recorded
# (``samples[3].value`` and ``912: above maximum 900``). The overview gives each rule its
# count and its latest HITS_LATEST messages; the messages of one rule, or of all rules of a
# section of a rules file, are asked for in pages of HITS_PAGE.
HITS_LATEST = 10
HITS_LISTED = 200  # rules in the overview at most, most hits first
HITS_BYTES = 60 * 1024  # the overview stays below this (a budget of 64 KB)
HITS_PAGE = 5000
# Rules counted one by one, with their messages. The warning text holds the value, so a
# value that is out of range in each message can make a new rule with each message: the
# hits of further rules are counted by section only ("fields") and as "other".
HITS_RULES = 10_000

RuleKey = tuple[str, str]  # (field, warning text)
_WHEN = re.compile(r" \(when (.*)\)$")


def warning_keys(stored: dict[str, Any] | None) -> list[RuleKey]:
    """The rules (field, message) of a message's recorded warnings, one for each warning."""
    return [(str(warning.get("field", "")), str(warning.get("message", "")))
            for warning in (stored or {}).get("warnings") or []]


def rule_section(key: RuleKey) -> tuple[str, str | None]:
    """The section of a rules file a rule's warnings come from, as the rules CodeLens
    matches them: the field with ``[*]`` for each index, and the condition of the rule
    (the warning text ends with ``(when ...)``) or None."""
    found = _WHEN.search(key[1])
    return _ELEMENT.sub("[*]", key[0]), found.group(1) if found else None


# Positions of messages hit kept in memory by one RuleHits (4 bytes each: 8 MB). Over it,
# the positions of the oldest data files are forgotten (their counts stay); a page of their
# messages reads their anomaly file again (``AnomalyLines``).
HITS_KEPT = 2_000_000


@dataclass(slots=True)
class _Rule:
    key: RuleKey
    section: tuple[str, str | None]
    number: int  # its number in the counts of the data files
    total: int = 0  # hits
    messages: int = 0  # messages hit (a message with two warnings of the rule counts once)
    positions: dict[int, array] = field(default_factory=dict)  # data file number -> positions kept
    latest: array = field(default_factory=lambda: array("Q"))  # (data file << 32 | position) of the latest
    last: int = -1  # the latest message hit, as in ``latest``


@dataclass(slots=True)
class _FileHits:
    """The counts of one data file. While the file grows they are dictionaries; when a later
    data file starts they become arrays of (number, count) pairs (8 bytes a pair)."""

    rules: dict[int, list[int]] | array = field(default_factory=dict)  # rule number -> [hits, messages]
    sections: dict[int, list[int]] | array = field(default_factory=dict)  # section number -> [hits, messages]
    other: int = 0  # hits of rules not counted one by one
    kept: int = 0  # positions kept
    forgotten: int = 0  # positions below it are not kept (all of them: FORGOTTEN_ALL)

    def seal(self) -> None:
        for name in ("rules", "sections"):
            counts = getattr(self, name)
            if isinstance(counts, dict):
                setattr(self, name, array("Q", [v for number, (hits, messages) in counts.items()
                                                for v in (number, hits << 32 | messages)]))

    def pairs(self, name: str) -> Iterator[tuple[int, int, int]]:
        counts = getattr(self, name)
        if isinstance(counts, dict):
            for number, (hits, messages) in counts.items():
                yield number, hits, messages
        else:
            for i in range(0, len(counts), 2):
                yield counts[i], counts[i + 1] >> 32, counts[i + 1] & 0xFFFFFFFF


FORGOTTEN_ALL = 1 << 62


class RuleHits:
    """The rule hits of a session, counted message by message, by data file (so that the
    hits of a data file removed for the disk limit can be forgotten).

    Memory: for each rule (at most HITS_RULES) its totals and its latest HITS_LATEST
    messages (8 bytes each); the positions of the messages hit, at most HITS_KEPT in all
    (4 bytes each; the oldest data files' are forgotten first, also in part); for each data
    file 8 bytes for each rule and each section it has hits of. That last part still grows
    with the number of data files: 400 rules, a data file of 100 MB every 100 s (1,000
    messages of 1 KB a second), is about 2.8 MB a day (10,000 rules: about 70 MB a day); a disk
    limit bounds it. ``SessionReader`` and ``LiveSession`` count with it, so their answers
    agree."""

    def __init__(self) -> None:
        self.rules: dict[RuleKey, _Rule] = {}
        self._by_number: dict[int, _Rule] = {}
        self._numbers = itertools.count()
        self.sections: dict[tuple[str, str | None], list[int]] = {}  # section -> [number, hits, messages]
        self._section_of: dict[int, tuple[str, str | None]] = {}
        self.files: dict[int, _FileHits] = {}  # in message order
        self.kept = 0  # positions kept in all

    @property
    def other(self) -> int:
        return sum(hits.other for hits in self.files.values())

    def add(self, file_number: int, position: int, keys: list[RuleKey]) -> None:
        """The warnings ``keys`` of the message at ``position`` of data file ``file_number``."""
        here = self.files.get(file_number)
        if here is None:
            for earlier in self.files.values():
                earlier.seal()
            here = self.files[file_number] = _FileHits()
        assert isinstance(here.rules, dict) and isinstance(here.sections, dict)
        tracked_sections: set[int] = set()
        encoded = file_number << 32 | position
        for key in keys:
            rule = self.rules.get(key)
            if rule is None and len(self.rules) < HITS_RULES:
                rule = self.rules[key] = _Rule(key, rule_section(key), next(self._numbers))
                self._by_number[rule.number] = rule
            section = rule.section if rule is not None else rule_section(key)
            totals = self.sections.get(section)
            if totals is None:
                totals = self.sections[section] = [len(self._section_of), 0, 0]
                self._section_of[totals[0]] = section
            totals[1] += 1
            counts = here.sections.setdefault(totals[0], [0, 0])
            counts[0] += 1
            if rule is None:
                here.other += 1
                continue
            tracked_sections.add(totals[0])
            rule.total += 1
            counts = here.rules.setdefault(rule.number, [0, 0])
            counts[0] += 1
            if rule.last == encoded:  # two warnings of one rule: one message
                continue
            rule.last = encoded
            rule.messages += 1
            counts[1] += 1
            rule.latest.append(encoded)
            if len(rule.latest) > HITS_LATEST:
                del rule.latest[0]
            if position >= here.forgotten:
                positions = rule.positions.get(file_number)
                if positions is None:
                    positions = rule.positions[file_number] = array("I")
                positions.append(position)
                here.kept += 1
                self.kept += 1
        for number in tracked_sections:  # messages of the counted rules of a section, each once
            self.sections[self._section_of[number]][2] += 1
            here.sections[number][1] += 1
        if self.kept > HITS_KEPT:
            self._forget(file_number)

    def _forget(self, newest: int) -> None:
        """Forget the oldest positions until a quarter of HITS_KEPT is free: whole data files
        first; within the newest data file the positions below a point."""
        target = HITS_KEPT * 3 // 4
        for number, hits in self.files.items():
            if self.kept <= target:
                return
            if not hits.kept:
                continue
            if number != newest:
                for rule in self.rules.values():
                    rule.positions.pop(number, None)
                self.kept -= hits.kept
                hits.kept, hits.forgotten = 0, FORGOTTEN_ALL
                continue
            arrays = [rule.positions[number] for rule in self.rules.values() if number in rule.positions]
            low, high = hits.forgotten, max(positions[-1] for positions in arrays if positions) + 1
            excess = self.kept - target
            while low < high:  # the lowest point below which at least ``excess`` positions are
                middle = (low + high) // 2
                if sum(bisect.bisect_left(positions, middle) for positions in arrays) >= excess:
                    high = middle
                else:
                    low = middle + 1
            for rule in self.rules.values():
                positions = rule.positions.get(number)
                if positions is not None:
                    cut = bisect.bisect_left(positions, low)
                    if cut:
                        rule.positions[number] = positions[cut:]
                        hits.kept -= cut
                        self.kept -= cut
            hits.forgotten = low

    def drop(self, file_number: int) -> None:
        """Forget the hits of a data file (removed for the disk limit)."""
        hits = self.files.pop(file_number, None)
        if hits is None:
            return
        self.kept -= hits.kept
        for number, count, messages in hits.pairs("rules"):
            rule = self._by_number[number]
            rule.total -= count
            rule.messages -= messages
            rule.positions.pop(file_number, None)
            rule.latest = array("Q", (e for e in rule.latest if e >> 32 != file_number))
            if rule.total <= 0:
                del self.rules[rule.key], self._by_number[number]
        for number, count, messages in hits.pairs("sections"):
            section = self._section_of[number]
            totals = self.sections[section]
            totals[1] -= count
            totals[2] -= messages
            if totals[1] <= 0:
                del self.sections[section], self._section_of[number]

    def overview(self, parts: Sequence[tuple[Any, ...]],
                 extra: Sequence[tuple[int, list[RuleKey]]] = ()) -> dict[str, Any]:
        """``/api/rule-hits``: the rules most hit first, each with its count and latest
        messages, at most HITS_LISTED of them and HITS_BYTES in all; ``rules``: how many
        rules were counted, ``more``: the hits of those not listed, ``other``: the hits of
        rules beyond HITS_RULES; ``fields``: the hits of each section (all of them).

        ``parts``: (data file number, first message number, messages, anomaly file) in
        message order; ``extra``: (message number, warnings) of later messages not added (a
        LiveSession's frames not indexed yet), counted for this answer only."""
        counts = {key: rule.total for key, rule in self.rules.items()}
        sections = {section: totals[1] for section, totals in self.sections.items()}
        other = self.other
        latest_extra: dict[RuleKey, list[int]] = {}
        for number, keys in extra:
            for key in keys:
                section = self.rules[key].section if key in self.rules else rule_section(key)
                sections[section] = sections.get(section, 0) + 1
                if key not in counts:
                    if len(counts) >= HITS_RULES:
                        other += 1
                        continue
                    counts[key] = 0
                counts[key] += 1
                numbers = latest_extra.setdefault(key, [])
                if not numbers or numbers[-1] != number:
                    numbers.append(number)
        starts = {part[0]: part[1] for part in parts}
        field_rows = [{"field": section[0], "when": section[1], "count": count}
                      for section, count in sorted(sections.items(), key=lambda item: (item[0][0], item[0][1] or ""))]
        size = len(_dumps(field_rows))
        while size > HITS_BYTES // 2 and field_rows:  # thousands of rules in a rules file: the biggest stay
            field_rows.sort(key=lambda row: -row["count"])
            field_rows.pop()
            size = len(_dumps(field_rows))
        listed: list[dict[str, Any]] = []
        ids = {key: f"{key[0]} · {key[1]}" for key in counts}
        for key in sorted(counts, key=lambda key: (-counts[key], ids[key]))[:HITS_LISTED]:
            rule = self.rules.get(key)
            latest = [starts[e >> 32] + (e & 0xFFFFFFFF) for e in rule.latest if e >> 32 in starts] if rule else []
            latest = (latest + latest_extra.get(key, []))[-HITS_LATEST:]
            entry = {"id": ids[key], "field": key[0], "message": key[1], "count": counts[key], "messages": latest}
            size += len(_dumps(entry)) + 1
            if size > HITS_BYTES - 200:
                break
            listed.append(entry)
        total = sum(counts.values())
        return {"hits": listed, "rules": len(counts), "more": total - sum(hit["count"] for hit in listed),
                "other": other, "fields": field_rows}

    def view(self, chosen: Callable[[RuleKey], bool]) -> _HitsView:
        """What a page of the rules ``chosen`` needs, taken at once (a LiveSession takes it
        under its lock and makes the page without it: a page may read anomaly files). The
        position arrays are shared, with their lengths now: they only grow, and forgetting
        puts new arrays in their place."""
        rules = [rule for key, rule in self.rules.items() if chosen(key)]
        return _HitsView(
            frozenset(self.rules), chosen,
            [{number: (positions, len(positions)) for number, positions in rule.positions.items()} for rule in rules],
            {number: hits.forgotten for number, hits in self.files.items()},
            sum(rule.total for rule in rules),
            self._messages_of(chosen, rules))

    def _messages_of(self, chosen: Callable[[RuleKey], bool], rules: list[_Rule]) -> int:
        if len(rules) == 1:
            return rules[0].messages
        sections = {rule.section for rule in rules}
        if len(sections) == 1:
            (section,) = sections
            if all(rule.section != section or chosen(key) for key, rule in self.rules.items()):
                return self.sections[section][2]  # a whole section: its messages, each once
        return sum(rule.messages for rule in rules)  # (not asked for by a client)

    def page(self, parts: Sequence[tuple[Any, ...]], chosen: Callable[[RuleKey], bool], begin: int,
             extra: Sequence[tuple[int, list[RuleKey]]] = (), latest: bool = False,
             end: int | None = None) -> dict[str, Any]:
        """A page of the messages of the rules ``chosen`` (``_HitsView.page``)."""
        return self.view(chosen).page(parts, begin, extra, latest, end)


@dataclass(frozen=True)
class _HitsView:
    tracked: frozenset[RuleKey]
    chosen: Callable[[RuleKey], bool]
    positions: list[dict[int, tuple[array, int]]]  # for each rule chosen: data file -> (positions, length)
    forgotten: dict[int, int]  # data file -> positions below it are not kept
    count: int  # hits of the rules chosen
    messages: int  # messages of the rules chosen

    def page(self, parts: Sequence[tuple[Any, ...]], begin: int,
             extra: Sequence[tuple[int, list[RuleKey]]] = (), latest: bool = False,
             end: int | None = None) -> dict[str, Any]:
        """The messages of the rules from message ``begin`` on (or with ``latest`` the latest
        ones before message ``end``), at most HITS_PAGE: ``messages`` (in order, each once),
        ``from`` and ``to`` (every message of the rules in that range is listed; the next
        page starts at ``to``, or with ``latest`` ends at ``from``), ``count`` and
        ``messageCount`` (the rules' hits and messages), ``total`` (the session's messages).

        ``parts``: (data file number, first message, messages, anomaly file) in message
        order. The messages of forgotten positions are read from the anomaly file."""
        total = sum(part[2] for part in parts)
        end = total if end is None else max(0, min(end, total))
        begin = max(0, min(begin, end))
        count, messages = self.count, self.messages
        tail: list[int] = []  # the extra messages of the rules (not counted yet)
        new: set[RuleKey] = set()
        for number, keys in extra:
            hit = False
            for key in dict.fromkeys(keys):
                if key not in self.tracked and key not in new:
                    if len(self.tracked) + len(new) >= HITS_RULES:
                        continue
                    new.add(key)
                if self.chosen(key):
                    count += sum(1 for k in keys if k == key)
                    hit = True
            if hit:
                messages += 1
                tail.append(number)
        if latest:
            found: list[int] = [n for n in tail if begin <= n < end][-HITS_PAGE:]
            for part in reversed(parts):
                if len(found) >= HITS_PAGE:
                    break
                number, start, size = part[0], part[1], part[2]
                low, high = max(0, begin - start), min(size, end - start)
                if low >= high:
                    continue
                found[:0] = [start + p for p in self._part(part, low, high, HITS_PAGE - len(found), True)]
            covered = {"from": found[0], "to": end} if len(found) >= HITS_PAGE else {"from": begin, "to": end}
        else:
            found = []
            for part in parts:
                if len(found) >= HITS_PAGE:
                    break
                number, start, size = part[0], part[1], part[2]
                low, high = max(0, begin - start), min(size, end - start)
                if low >= high:
                    continue
                found += [start + p for p in self._part(part, low, high, HITS_PAGE - len(found), False)]
            found += [n for n in tail if begin <= n < end][:HITS_PAGE - len(found)]
            covered = {"from": begin, "to": found[-1] + 1} if len(found) >= HITS_PAGE else {"from": begin, "to": end}
        return {"messages": found, **covered, "count": count, "messageCount": messages, "total": total}

    def _part(self, part: tuple[Any, ...], low: int, high: int, limit: int, latest: bool) -> list[int]:
        """The positions ``low`` to ``high`` of one data file that the rules hit: the first
        ``limit`` (or with ``latest`` the last), in order."""
        number = part[0]
        forgotten = min(self.forgotten.get(number, 0), high)
        kept = self._kept(number, max(low, forgotten), high, limit, latest)
        if low >= forgotten or (latest and len(kept) >= limit):
            return kept
        read = _ANOMALY_LINES.positions(part[3], low, forgotten, self._wanted, limit, latest)
        return (read + kept)[-limit:] if latest else (read + kept)[:limit]

    def _wanted(self, keys: list[RuleKey]) -> bool:
        return any(key in self.tracked and self.chosen(key) for key in keys)

    def _kept(self, number: int, low: int, high: int, limit: int, latest: bool) -> list[int]:
        lists = []
        for by_file in self.positions:
            found = by_file.get(number)
            if found is None:
                continue
            positions, length = found
            first, last = bisect.bisect_left(positions, low, 0, length), bisect.bisect_left(positions, high, 0, length)
            if first < last:
                lists.append(positions[max(first, last - limit):last] if latest else positions[first:min(last, first + limit)])
        merged: list[int] = []
        previous = -1
        for position in heapq.merge(*lists) if len(lists) > 1 else (lists[0] if lists else ()):
            if position != previous:
                merged.append(position)
                previous = position
        return merged[-limit:] if latest else merged[:limit]


class AnomalyLines:
    """Reads the messages hit in a range of positions of a data file again from its anomaly
    file, line by line (the lines come in position order and start with their position).
    It keeps marks (a position and where its line starts, every MARK_LINES lines) for the
    latest MARKED_FILES files, so that the next page of the same file does not read it from
    its start again."""

    MARK_LINES = 1024
    MARKED_FILES = 8

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._marks: OrderedDict[Path, tuple[tuple[int, int], list[tuple[int, int]]]] = OrderedDict()

    def _marks_of(self, path: Path) -> list[tuple[int, int]]:
        try:
            status = path.stat()
        except OSError:
            return []
        identity = (status.st_dev, status.st_ino)
        with self._lock:
            found = self._marks.get(path)
            if found is None or found[0] != identity:
                found = self._marks[path] = (identity, [])
            self._marks.move_to_end(path)
            while len(self._marks) > self.MARKED_FILES:
                self._marks.popitem(last=False)
            return found[1]

    def _scan(self, path: Path, low: int, high: int) -> Iterator[tuple[int, list[RuleKey]]]:
        """(position, warnings) of the lines of positions ``low`` to ``high`` with warnings."""
        marks = self._marks_of(path)
        k = bisect.bisect_right(marks, (low, 1 << 62)) - 1
        position_at, offset = marks[k] if k >= 0 else (0, 0)
        try:
            file = path.open("rb")
        except FileNotFoundError:
            return
        with file:
            file.seek(offset)
            lines = 0
            for line in file:
                if not line.endswith(b"\n"):
                    return  # being written: not complete yet
                found = _LINE_POSITION.match(line)
                position = int(found.group(1)) if found else _position_of(line)
                if position is not None:
                    if lines % self.MARK_LINES == 0 and position >= position_at:
                        with self._lock:
                            if not marks or marks[-1][0] < position:
                                marks.append((position, offset))
                    lines += 1
                    if position >= high:
                        return
                    if position >= low and b'"warnings"' in line:
                        try:
                            value = json.loads(line)
                        except ValueError:
                            value = None
                        keys = warning_keys(value) if isinstance(value, dict) else []
                        if keys:
                            yield position, keys
                offset += len(line)

    def positions(self, path: Path, low: int, high: int, wanted: Callable[[list[RuleKey]], bool],
                  limit: int, latest: bool) -> list[int]:
        """The positions ``low`` to ``high`` whose warnings are ``wanted``: the first ``limit``
        (or with ``latest`` the last), in order."""
        if not latest:
            found = []
            scan = self._scan(path, low, high)
            try:
                for position, keys in scan:
                    if wanted(keys):
                        found.append(position)
                        if len(found) >= limit:
                            break
            finally:
                scan.close()
            return found
        # The latest: from the marks near ``high`` backwards, a stretch of lines at a time.
        found_latest: list[int] = []
        stop = high
        while stop > low:
            marks = self._marks_of(path)
            k = bisect.bisect_left(marks, (stop, 0)) - 1
            start = max(low, marks[k][0]) if k >= 0 else low
            here = [position for position, keys in self._scan(path, start, stop) if wanted(keys)]
            found_latest[:0] = here
            if len(found_latest) >= limit:
                break
            stop = start
        return found_latest[-limit:]


_LINE_POSITION = re.compile(rb'\{"i":\s*(\d+)')
_ANOMALY_LINES = AnomalyLines()


def _position_of(line: bytes) -> int | None:
    try:
        value = json.loads(line)
    except ValueError:
        return None
    return value["i"] if isinstance(value, dict) and isinstance(value.get("i"), int) else None


def count_rule_hits(reader: SessionReader) -> RuleHits:
    """The rule hits of every message of a session (a session that is recorded now is
    counted on by its ``LiveSession``, sirr.report.live)."""
    hits = RuleHits()
    for part in range(reader.parts):
        start, stop = reader.part_range(part)
        number = reader.file_number(part)
        for message, entry in itertools.islice(reader.entries(start), stop - start):
            if entry.status is Status.WARNING:
                keys = warning_keys(reader.anomaly(message))
                if keys:
                    hits.add(number, message - start, keys)
    return hits


def hit_parts(reader: SessionReader) -> list[tuple[int, int, int, Path]]:
    """(data file number, first message, messages, anomaly file) of each data file, for ``RuleHits``."""
    paths = dict(data_files(reader.directory))
    found = []
    for part in range(reader.parts):
        number = reader.file_number(part)
        start, stop = reader.part_range(part)
        data_file = paths.get(number, reader.directory / f"{number:04d}.raw")
        found.append((number, start, stop - start, data_file.with_name(data_file.name.removesuffix(".raw") + ANOMALIES_SUFFIX)))
    return found


def rule_choice(query: dict[str, str]) -> Callable[[RuleKey], bool] | None:
    """The rules a page of ``/api/rule-hits`` asks for: ``rule=<id>`` (one rule), or
    ``field=<path>`` with ``when=<condition>`` or without (the rules of one section of a
    rules file, as its CodeLens counts them); None for the overview."""
    if "rule" in query:
        wanted = query["rule"]
        return lambda key: f"{key[0]} · {key[1]}" == wanted
    if "field" in query:
        section = (_ELEMENT.sub("[*]", query["field"]), query.get("when") or None)
        return lambda key: rule_section(key) == section
    return None


def rule_hits(reader: SessionReader, query: dict[str, str] | None = None,
              hits: RuleHits | None = None) -> dict[str, Any]:
    """``/api/rule-hits`` from the files: the overview, or with ``rule=`` or ``field=`` a page
    of messages from ``from=`` (with ``last=1``: the latest before ``to=``; ``RuleHits.overview``
    and ``_HitsView.page``)."""
    query = query or {}
    hits = hits if hits is not None else count_rule_hits(reader)
    chosen = rule_choice(query)
    if chosen is None:
        return with_unchecked(hits.overview(hit_parts(reader)), reader.directory, reader.info)
    return hits.page(hit_parts(reader), chosen, *page_range(query))


# The rules file of a session as it is now ----------------------------------------------
#
# A session keeps the rules it started with (session.json, ``rules``); its rules file may be
# edited meanwhile. ``/api/session`` says whether the file now gives other rules
# (``rules_changed``, ``rules_problem``), and the overview of ``/api/rule-hits`` which
# sections of it the session did not check (``unchecked``). Both are polled: a rules file is
# parsed again only when its modification time or size changes.

RULES_NOW_KEPT = 32  # rules files parsed and kept


@dataclass(frozen=True, slots=True)
class RulesNow:
    changed: bool
    problem: str | None
    unchecked: tuple[dict[str, Any], ...]


_NO_CHANGE = RulesNow(False, None, ())
_rules_now_lock = threading.Lock()
_rules_now: OrderedDict[tuple[str, int, int], tuple[list[tuple[Any, ...]], list[dict[str, Any]]] | str] = OrderedDict()


def _rule_key(described: dict[str, Any]) -> tuple[Any, ...]:
    """What a rule checks, from its description (``describe_rule``, as session.json keeps it):
    two rules with the same key are the same rule."""
    return (str(described.get("field", "")), tuple(str(value) for value in described.get("expected") or ()),
            described.get("min"), described.get("max"), bool(described.get("never_decreases")),
            described.get("label") or None, described.get("when") or None)


def _parsed_rules(path: Path) -> tuple[list[tuple[Any, ...]], list[dict[str, Any]]] | str:
    """The keys and section items of the rules of ``path`` now, or one line saying why it
    cannot be read; kept while the file's modification time and size stay the same."""
    from sirr.core.rules import describe_rule, load_rules

    try:
        stat = path.stat()
    except FileNotFoundError:
        return f"{path.name} is not there now"
    except OSError as exc:
        return f"cannot read {path.name}: {exc}"
    key = (str(path), stat.st_mtime_ns, stat.st_size)
    with _rules_now_lock:
        found = _rules_now.get(key)
        if found is not None:
            _rules_now.move_to_end(key)
            return found
    try:
        rules = load_rules(path)
        described = [json.loads(json.dumps(describe_rule(rule))) for rule in rules]  # as session.json has it
        found = ([_rule_key(item) for item in described],
                 [{"field": _ELEMENT.sub("[*]", str(item["field"])), "when": item.get("when") or None,
                   "label": item.get("label") or None, "id": rule.id} for rule, item in zip(rules, described, strict=True)])
    except RulesError as exc:
        found = " ".join(str(exc).split()) or f"{path.name} cannot be read"
    with _rules_now_lock:
        _rules_now[key] = found
        while len(_rules_now) > RULES_NOW_KEPT:
            _rules_now.popitem(last=False)
    return found


def rules_now(directory: Path, info: dict[str, Any] | None) -> RulesNow:
    """The session's rules file as it is now against the rules the session started with:
    ``changed`` when it gives another set of rules (compared rule by rule, so that a comment or
    a blank line is no change; the order of the sections neither), or cannot be read now (then
    ``problem`` says why); ``unchecked``: its sections that are not a rule the session started
    with. A session without a protocol, or not in a data folder's recordings, has no change. A
    session started without a rules file is compared with the protocol's own file, if there is
    one now."""
    protocol = (info or {}).get("protocol")
    recordings = directory.parent.parent
    if not protocol or recordings.name != "recordings":
        return _NO_CHANGE
    name = info.get("rules_file") if info else None  # type: ignore[union-attr]
    path = recordings.parent / "protocols" / str(protocol) / str(name or f"{protocol}.rules.ini")
    if not name and not path.is_file():
        return _NO_CHANGE  # no rules then, none now
    found = _parsed_rules(path)
    if isinstance(found, str):
        return RulesNow(True, found, ())
    keys, items = found
    started = [_rule_key(item) for item in (info or {}).get("rules") or [] if isinstance(item, dict)]
    known = set(started)
    unchecked = tuple(item for key, item in zip(keys, items, strict=True) if key not in known)
    return RulesNow(Counter(keys) != Counter(started), None, unchecked)


def with_unchecked(overview: dict[str, Any], directory: Path, info: dict[str, Any] | None) -> dict[str, Any]:
    """The overview of ``/api/rule-hits`` with ``unchecked``: the sections of the session's
    rules file as it is now that the session did not check (``rules_now``), each as its
    ``fields`` items name a section (``field`` with ``[*]`` for each index, ``when``), with its
    ``label`` and ``id``."""
    overview["unchecked"] = [dict(item) for item in rules_now(directory, info).unchecked]
    return overview


def page_range(query: dict[str, str]) -> tuple[int, Sequence[Any], bool, int | None]:
    """``begin``, no extra, ``latest`` and ``end`` of a page of rule hits asked for."""
    latest = query.get("last") == "1"
    end = query_number(query, "to", -1)
    return query_number(query, "from", 0), (), latest, None if end < 0 else end


def query_number(query: dict[str, str], key: str, default: int) -> int:
    text = query.get(key)
    if text in (None, ""):
        return default
    try:
        return int(text)  # type: ignore[arg-type]
    except ValueError:
        raise QueryError(f"not a message number: {text}") from None


def _dumps(value: Any) -> bytes:
    return json.dumps(value, ensure_ascii=False, separators=(",", ":")).encode("utf-8")


DROP_EVENTS = (DATAGRAMS_DROPPED, RECORDS_DROPPED)
# Drop events a look lists at most: the latest (a drop event every second for a
# day is 86,400 of them). All are counted (``dropCount``, ``dropped``). ``/api/session`` lists
# all of them, as before; for a session recorded now the LiveSession keeps the latest 2 ×
# DROPS_LIMIT (older ones are only counted).
DROPS_LIMIT = 10_000


def session_summary(reader: SessionReader, root: Path | None = None, *, drops_from: int | None = None,
                    parts_from: int | None = None,
                    drop_events: tuple[Sequence[dict[str, Any]], int, int] | None = None) -> dict[str, Any]:
    """The session's description, counters, parts and drop events; ``running`` when it is
    being recorded now (then the viewer polls it).

    a look of ``/api/live`` that gives what the client has: ``drops_from``, only
    the drop events from this one on (at most the latest DROPS_LIMIT); ``parts_from``, the data
    file ranges from the one before it on (the last one the client has may have grown). The
    summary then also says ``dropsFrom`` (the first drop event listed), ``dropCount`` (all drop
    events), ``dropped`` (the datagrams and records they lost) and ``partsFrom``.
    ``drop_events``: the drop events, how many came before them and the datagrams lost in all,
    as a LiveSession keeps them (default: read from the files)."""
    if drop_events is None:
        events = [event for event in reader.events() if event.get("event") in DROP_EVENTS]
        before, dropped = 0, sum(int(event.get("count", 1)) for event in events)
    else:
        events, before, dropped = drop_events
    total = before + len(events)
    extra = drops_from is not None or parts_from is not None
    low = max(before, total - DROPS_LIMIT) if drops_from is not None else before
    start = low if drops_from is None or drops_from > total else max(low, drops_from)
    drops = [{"kind": event["event"], "timestamp": event.get("timestamp"), "last": event.get("last"),
              "count": int(event.get("count", 1))} for event in itertools.islice(events, start - before, None)]
    try:
        modified = (reader.directory / SESSION_FILE).stat().st_mtime * 1000
    except OSError:
        modified = 0
    parts = [reader.part_range(part) for part in range(reader.parts)]
    parts_start = 0 if parts_from is None or parts_from > len(parts) else max(0, parts_from - 1)
    summary = {"info": reader.info, "infoModified": modified, "count": len(reader),
               "parts": parts[parts_start:], "drops": drops,
               "running": root is not None and is_running(root, reader.directory),
               "first": first_file(reader)}
    # Whether the rules file now gives other rules than the session started with.
    now = rules_now(reader.directory, reader.info)
    summary["rules_changed"] = now.changed
    if now.problem is not None:
        summary["rules_problem"] = now.problem
    if extra:
        summary.update({"dropsFrom": start, "dropCount": total, "dropped": dropped, "partsFrom": parts_start})
    return summary


def first_file(reader: SessionReader) -> int | None:
    """The number of the session's first data file (None before there is one). Message
    numbers start at it: when it changes, the oldest data files were removed for the disk
    limit and every message has a new number (the clients read theirs again)."""
    return reader.file_number(0) if reader.parts else None


def same_moment(root: Path, session: Path, timestamp_us: int) -> list[dict[str, Any]]:
    """The other runs recording at a moment: for each, its session then and the message
    nearest to that moment.

    Only configs beside ``session``'s (in the same recording folder, below ``root``) are
    looked at. A config's sessions never overlap, so the latest one started before the
    moment is the only one that can cover it; it covers it until its end (or, while it
    runs, its last message).
    """
    config, recordings = session.parent, session.parent.parent
    if recordings != root and root not in recordings.parents:
        return []
    found = []
    for other in sorted(path for path in recordings.iterdir() if path.is_dir() and path != config):
        candidates = sorted((path for path in other.iterdir() if is_session_directory(path)),
                            key=session_order, reverse=True)
        for candidate in candidates:
            span = _session_span(candidate)
            if span is None or span[0] > timestamp_us:
                continue  # started later: look at the one before
            reader = SessionReader(candidate)
            count = len(reader)
            if not count:
                break
            end = span[1] if span[1] is not None else reader.entry(count - 1).timestamp_us
            if timestamp_us <= end:
                number = _nearest(reader, timestamp_us)
                at = reader.entry(number).timestamp_us
                found.append({"config": other.name, "path": candidate.relative_to(root).as_posix(),
                              "n": number, "timestamp_us": at, "delta_us": at - timestamp_us})
            break
    return found


def together(root: Path, session: Path) -> list[dict[str, Any]]:
    """The session and the sessions of the other runs beside it that overlap it in time,
    for the viewer's Together: the session first, then by run and start."""
    def span(path: Path) -> tuple[int, int] | None:
        known = _session_span(path)
        if known is None:
            return None
        start, end = known
        if end is None:  # still recording: up to its last message
            reader = SessionReader(path)
            end = reader.entry(len(reader) - 1).timestamp_us if len(reader) else start
        return start, end

    config, recordings = session.parent, session.parent.parent
    own = span(session)
    found = [{"config": config.name, "path": session.relative_to(root).as_posix()}]
    if own is None or (recordings != root and root not in recordings.parents):
        return found
    for other in sorted(path for path in recordings.iterdir() if path.is_dir() and path != config):
        for candidate in sorted((path for path in other.iterdir() if is_session_directory(path)), key=session_order):
            times = span(candidate)
            if times is not None and times[0] <= own[1] and times[1] >= own[0]:
                found.append({"config": other.name, "path": candidate.relative_to(root).as_posix()})
    return found


def _session_span(session: Path) -> tuple[int, int | None] | None:
    """A session's start and end (None while it runs) in microseconds; None if unknown."""
    from datetime import datetime

    from sirr.recording.frames import timestamp_us

    info = read_json(session / SESSION_FILE) or {}
    try:
        start = timestamp_us(datetime.fromisoformat(info["start"]))
        end = timestamp_us(datetime.fromisoformat(info["end"])) if info.get("end") else None
    except (KeyError, TypeError, ValueError):
        return None
    return start, end


def _nearest(reader: SessionReader, timestamp_us: int) -> int:
    """The message received nearest to ``timestamp_us`` (times are in receive order)."""
    low, high = 0, len(reader) - 1
    while low < high:
        middle = (low + high) // 2
        if reader.entry(middle).timestamp_us < timestamp_us:
            low = middle + 1
        else:
            high = middle
    if low > 0 and (timestamp_us - reader.entry(low - 1).timestamp_us
                    <= reader.entry(low).timestamp_us - timestamp_us):
        return low - 1
    return low


def index_bytes(reader: SessionReader, first: int = 0, end: int | None = None) -> bytes:
    """Every message's time (float64 µs), payload length (uint32) and status (uint8), as columns;
    from message ``first`` on (``/api/index?from=N``: a live view reads only what is new), up
    to message ``end`` (not included; all when None)."""
    times, lengths, statuses = [], [], bytearray()
    first = max(0, first)
    entries = reader.entries(first)
    try:
        for _, entry in entries if end is None else itertools.islice(entries, max(0, end - first)):
            times.append(float(entry.timestamp_us))
            lengths.append(entry.length)
            statuses.append(int(entry.status))
    finally:
        entries.close()  # type: ignore[attr-defined]
    count = len(times)
    return (struct.pack(f"<{count}d", *times) + struct.pack(f"<{count}I", *lengths)
            + bytes(statuses))


def message(reader: SessionReader, number: int) -> dict[str, Any]:
    """A decoded message, where it is, and the fields of the previous decoded message."""
    if not 0 <= number < len(reader):
        raise QueryError(f"no message {number}")
    entry = reader.entry(number)
    candidate = reader.previous_decoded(number)
    previous = reader.fields(candidate) if candidate is not None else None
    return {"record": reader.record(number), "previous": previous,
            "entry": {"file": entry.file_number, "offset": entry.offset, "length": entry.length}}


def source(reader: SessionReader, number: int) -> dict[str, Any]:
    """Where message ``number`` came from (the bar of a live tab), read from its
    frame header alone."""
    if not 0 <= number < len(reader):
        raise QueryError(f"no message {number}")
    header = reader.header(number)
    return {"n": number, "ip": header.source_ip, "port": header.source_port}


ROWS_LIMIT = 2000
ROW_PATHS = 6

# What a row says changed in a decoded message: the paths shown (at most ROW_PATHS) and
# how many changed; None for the first decoded message of the session (``first``).
RowChange = tuple[tuple[str, ...], int] | None
NO_CHANGE: RowChange = ((), 0)


def rows(reader: SessionReader, begin: int, end: int,
         changes: Callable[[int], Any] | None = None,
         change_of: Callable[[int], RowChange] | None = None) -> dict[str, Any]:
    """``/api/rows``: what the message list of a UI shows for messages ``begin`` to
    ``end`` (exclusive, at most ROWS_LIMIT): the status, the first warning and the number
    of warnings, the decoding error, and the paths that changed since the previous decoded
    message (at most ROW_PATHS of them, and their number). ``changes(part)`` gives the
    change file of a data file (a cache); by default the reader's. ``change_of(number)``
    (a ``LiveSession``) says what changed in a decoded message instead of the change files.
    Nothing is decoded when the change files are complete."""
    count = len(reader)
    begin = max(0, begin)
    end = min(count, end, begin + ROWS_LIMIT)
    if change_of is None:
        change_of = _changes_from_files(reader, changes or reader.changes)
    out: list[dict[str, Any]] = []
    for number in range(begin, end):
        entry = reader.entry(number)
        row: dict[str, Any] = {"n": number, "s": int(entry.status)}
        if entry.status is Status.WARNING or not entry.status.decoded:
            stored = reader.anomaly(number) or {}
            warnings = stored.get("warnings") or []
            if warnings:
                first = warnings[0]
                row["w"] = f"{first.get('field', '')}: {first.get('message', '')}"
                row["wn"] = len(warnings)
            error = stored.get("error")
            if isinstance(error, dict):
                row["e"] = f"{error.get('kind', 'error')}: {error.get('message', '')}".strip()
        if entry.status.decoded:
            change = change_of(number)
            if change is None:
                row["first"] = True
            else:
                row["c"], row["cn"] = list(change[0]), change[1]
        out.append(row)
    return {"from": begin, "to": end, "count": count, "rows": out}


def row_change(event: Any, before: dict[str, Any] | None) -> RowChange:
    """What a row says changed for a change file's ``event`` (a ``ChangeEvent``). A data file
    starts with its first message in full (``event.full``): it is compared with
    ``before``, the state at the end of the data files before it (None if there is none)."""
    if event.full:
        if before is None:
            return None
        paths = [p for p, v in event.set.items()
                 if p not in before or before[p] != v or type(before[p]) is not type(v)]
        paths += [p for p in before if p not in event.set]
    else:
        paths = list(event.set) + list(event.removed)
    return tuple(paths[:ROW_PATHS]), len(paths)


def _changes_from_files(reader: SessionReader, get: Callable[[int], Any]) -> Callable[[int], RowChange]:
    """``change_of`` for ``rows`` from the change files ``get(part)``, each read once."""
    events: dict[int, Any] = {}
    loaded: set[int] = set()

    def change_of(number: int) -> RowChange:
        part, _ = _part_of(reader, number)
        if part not in loaded:
            loaded.add(part)
            start, _ = reader.part_range(part)
            for event in get(part).events:
                events[start + event.position] = event
        event = events.get(number)
        if event is None:
            return NO_CHANGE
        return row_change(event, _state_before(get, part) if event.full else None)

    return change_of


def _state_before(get: Callable[[int], Any], part: int) -> dict[str, Any] | None:
    """The leaves of the last decoded message before data file ``part``; None if none."""
    for earlier in range(part - 1, -1, -1):
        found = get(earlier)
        if not found.events:
            continue
        state: dict[str, Any] = {}
        for event in found.events:
            if event.full:
                state = dict(event.set)
            else:
                for path in event.removed:
                    state.pop(path, None)
                state.update(event.set)
        return state
    return None


def _part_of(reader: SessionReader, number: int) -> tuple[int, int]:
    for part in range(reader.parts):
        start, stop = reader.part_range(part)
        if start <= number < stop:
            return part, number - start
    raise QueryError(f"no message {number}")


# Field paths ----------------------------------------------------------------------


def parse(text: str) -> Path_:
    try:
        return parse_path(text.strip())
    except RulesError as exc:
        raise QueryError(str(exc)) from exc


def generic(path: Path_) -> Path_:
    return tuple(WILDCARD if isinstance(part, int) else part for part in path)


def _matches(selection: Path_, path: Path_) -> bool:
    if len(path) < len(selection):
        return False
    for wanted, part in zip(selection, path, strict=False):
        if wanted == WILDCARD:
            if not isinstance(part, int):
                return False
        elif wanted != part:
            return False
    return True


class SessionPaths:
    """The concrete leaf paths of a session's change files, parsed once.

    ``by_file`` (the fields of a ``LiveSession``): the path table of each data
    file is kept too (``begin_file``), so that the removal of the oldest data files gives the
    paths of the files left, in their order (``remove_files``)."""

    def __init__(self, by_file: bool = False) -> None:
        self.order: list[str] = []
        self.parsed: dict[str, Path_] = {}
        self.files: OrderedDict[int, list[str]] | None = OrderedDict() if by_file else None
        self._file: list[str] | None = None

    def add(self, paths: list[str]) -> None:
        if self._file is not None:
            self._file.extend(paths)
        for text in paths:
            if text not in self.parsed:
                self.parsed[text] = parse_path(text) if text else ()
                self.order.append(text)

    add_paths = add  # as the counters of a LiveSession are given new paths

    def begin_file(self, number: int, start: int) -> None:
        """The paths given from now on are those of data file ``number`` (``by_file``)."""
        if self.files is not None:
            self._file = self.files.setdefault(number, [])

    def remove_files(self, numbers: Sequence[int]) -> None:
        """Data files removed for the disk limit: the paths are those of the files left, in
        the order a count of them gives (each file's table in turn). The cost follows the
        path tables kept, not the messages."""
        if self.files is None:
            raise CannotJoin("the paths of each data file are not kept")
        for number in numbers:
            self.files.pop(number, None)
        order: list[str] = []
        seen: set[str] = set()
        before: list[str] | None = None
        for paths in self.files.values():
            if paths == before:
                continue  # the same table as the file before (the usual case): nothing new
            for text in paths:
                if text not in seen:
                    seen.add(text)
                    order.append(text)
            before = paths
        self.order = order
        self.parsed = {text: self.parsed[text] for text in order}


def field_list(reader: SessionReader, paths: SessionPaths) -> dict[str, Any]:
    """Every field and structure of a session, structures first with their members below.

    Paths are generic (``samples[*].value``); an array is listed as its elements
    (``samples[*]``, ``tags[*]``), never as itself, and each array's longest
    length is given for the element choice.
    """
    for part in range(reader.parts):
        paths.add(reader.changes(part).paths)
    return fields_of(paths)


def fields_of(paths: SessionPaths) -> dict[str, Any]:
    """``field_list`` of the paths known (a ``LiveSession`` keeps them as the session grows)."""
    struct: dict[str, bool] = {}
    children: dict[str, list[str]] = {}
    lengths: dict[str, int] = {}
    for text in paths.order:
        concrete = paths.parsed[text]
        parent = ""
        for depth in range(1, len(concrete) + 1):
            prefix = concrete[:depth]
            name = format_path(generic(prefix))
            if isinstance(prefix[-1], int):
                lengths[name] = max(lengths.get(name, 0), prefix[-1] + 1)
            if name not in struct:
                struct[name] = False
                children.setdefault(parent, []).append(name)
            if depth < len(concrete):
                struct[name] = True
            parent = name
    ordered: list[dict[str, Any]] = []

    def visit(parent: str) -> int:
        leaves = 0
        for name in children.get(parent, []):
            if f"{name}[*]" in struct:  # an array: listed as its elements
                leaves += visit(name)
                continue
            depth = sum(1 for part in parse_path(name) if part != WILDCARD) - 1
            node = {"path": name, "struct": struct[name], "depth": depth, "fields": 1}
            ordered.append(node)
            if struct[name]:
                node["fields"] = visit(name)
            leaves += node["fields"]
        return leaves

    visit("")
    return {"fields": ordered, "lengths": lengths}


# Charts and changes ---------------------------------------------------------------


def chart_value(value: Any) -> tuple[str, str | None, float | None]:
    """(kind, lane key, number) of a recorded value: number, category, special or struct."""
    if isinstance(value, bool):
        return "category", "true" if value else "false", None
    if isinstance(value, (int, float)):
        if isinstance(value, float) and not math.isfinite(value):
            return "special", None, None
        return "number", js_number(value), float(value)
    if isinstance(value, dict) and set(value) == {"name", "value"}:
        return "category", f"{value['name']} ({value['value']})", float(value["value"])
    if value is None or value in ("NaN", "Infinity", "-Infinity"):
        return "special", None, None
    if isinstance(value, str):
        return "category", value, None
    return "struct", None, None


def js_number(value: int | float) -> str:
    """A number as JavaScript's String() writes it, for the values recordings hold."""
    if isinstance(value, float) and value.is_integer() and abs(value) < 1e21:
        return str(int(value))
    return repr(value) if isinstance(value, float) else str(value)


def change_text(values: list[Any] | None, as_list: bool) -> str:
    if values is None:
        return "—"

    def one(value: Any) -> str:
        if isinstance(value, dict) and set(value) == {"name", "value"}:
            text = f"{value['name']} ({value['value']})"
        elif isinstance(value, str):
            text = value
        elif isinstance(value, bool):
            text = "true" if value else "false"
        elif value is None:
            text = "null"
        elif isinstance(value, (int, float)):
            text = js_number(value)
        else:
            import json

            text = json.dumps(value, separators=(",", ":"))
        return text if len(text) <= 40 else text[:39] + "…"

    if not as_list:
        return one(values[0]) if values else "—"
    shown = ", ".join(one(value) for value in values[:6])
    return f"[{shown}{', …' if len(values) > 6 else ''}]"


@dataclass(slots=True)
class _Field:
    relative: str
    path: str
    as_list: bool
    changes: int = 0
    counts: list[int] = field(default_factory=lambda: [0] * CHART_BUCKETS)
    transitions: dict[str, int] = field(default_factory=dict)
    other_transitions: int = 0
    first: str = ""
    last_values: list[Any] | None = None


def time_range(reader: SessionReader) -> tuple[int, int, int]:
    times = [entry.timestamp_us for _, entry in reader.entries()]
    drops = drop_times(reader.events())
    candidates = ([times[0], times[-1]] if times else []) + drops
    if not candidates:
        return 0, 0, 1
    start, end = min(candidates), max(candidates)
    return start, end, max(1, end - start)


def drop_times(events: list[dict[str, Any]]) -> list[int]:
    """The times (µs) of the drop events among a session's events."""
    from sirr.recording.reader import _timestamp_us  # same parsing as the reader

    drops = []
    for event in events:
        if event.get("event") in (DATAGRAMS_DROPPED, RECORDS_DROPPED):
            timestamp = _timestamp_us(event.get("timestamp"))
            if timestamp is not None:
                drops.append(timestamp)
    return drops


class ChartCancelled(Exception):
    """A newer chart was asked for meanwhile; this one is not needed any more."""


# Time slices of a chart ------------------------------------------------------------


class ExactSlices:
    """CHART_BUCKETS time slices over the exact span of a session (a session that ended)."""

    first = 0  # (the grid of ``GrowingSlices``: not used)
    width = 1

    def __init__(self, start: int, span: int) -> None:
        self.start, self.span = start, max(1, span)

    def fit(self, low: int, high: int) -> int:
        return 0  # the span is known before the first message

    def bucket(self, ts: int) -> int:
        return min(CHART_BUCKETS - 1, max(0, math.floor((ts - self.start) / self.span * CHART_BUCKETS)))

    def shape(self) -> tuple[int, int, int]:
        """(start, span, slices) of the answer."""
        return self.start, self.span, CHART_BUCKETS


class GrowingSlices:
    """Time slices that do not move while a session grows (a session that is recorded now).

    Slice b covers ``[origin + b·width, origin + (b+1)·width)`` µs, with ``origin`` the
    first time seen and ``width`` a power of two. When a time falls beyond CHART_BUCKETS
    slices, each two neighbours become one slice of twice the width (``fit`` says how many
    times; the chart adds their counts). The answer has the slices used so far: the last
    one holds the latest time. A time before the origin (a clock set back) counts in the
    first slice.

    The slices are those of a grid that does not move, slice ``g`` covering
    ``[origin + g·width, origin + (g+1)·width)``; the chart shows the slices from ``first``
    on. ``first`` is 0 until the oldest data files are removed for the disk limit; then it is
    the slice of the earliest time left (``restart``), so that the removed time takes no
    slice. The width only grows (a fresh count of the files left may have a smaller one)."""

    def __init__(self) -> None:
        self.origin: int | None = None
        self.width = 1
        self.end: int | None = None
        self.first = 0

    def grid(self, ts: int) -> int:
        assert self.origin is not None
        return max(0, (ts - self.origin) // self.width)

    def fit(self, low: int, high: int) -> int:
        """Make the slices hold ``low`` to ``high``; how many times two neighbours became one
        (``first`` may also come earlier: a time before the first slice after a removal)."""
        if self.origin is None:
            self.origin = low
        first = min(self.first, self.grid(low))
        end = high if self.end is None else max(self.end, high)
        merges = 0
        while self.grid(end) - first >= CHART_BUCKETS:
            self.width *= 2
            first //= 2
            merges += 1
        self.first, self.end = first, end
        return merges

    def restart(self, low: int, high: int) -> int:
        """After a removal: the slices from the one of ``low`` (the earliest time left) to the
        one of ``high``; how many times two neighbours became one."""
        if self.origin is None:
            return 0
        self.first, self.end = self.grid(low), high
        merges = 0
        while self.grid(high) - self.first >= CHART_BUCKETS:
            self.width *= 2
            self.first //= 2
            merges += 1
        return merges

    def bucket(self, ts: int) -> int:
        return min(CHART_BUCKETS - 1, max(0, self.grid(ts) - self.first))

    def shape(self) -> tuple[int, int, int]:
        if self.origin is None or self.end is None:
            return 0, 1, CHART_BUCKETS
        used = self.bucket(self.end) + 1
        return self.origin + self.first * self.width, used * self.width, used


Slices = ExactSlices | GrowingSlices

# The changes of a chart: its answer lists the latest CHART_LIST; CHART_KEPT are kept for
# pages of CHART_PAGE (/api/chart-changes); older ones are read from the files. The
# message numbers of all changes are kept (4 bytes each), for pages of CHANGED_PAGE.
CHART_LIST = 500
CHART_KEPT = CHANGE_LIST
CHART_PAGE = 1000
CHANGED_PAGE = 25_000
# The message numbers of the latest changes are kept, at most CHANGED_KEPT (4 bytes each:
# 8 MB; over it the oldest quarter goes); older ones are read again from the data files.
CHANGED_KEPT = 2_000_000
CHART_CHUNK = 4096  # messages counted at a time; ``cancelled`` is asked between them


# Counts that survive a removal ---------------------------------------------
#
# A LiveSession's counters keep what each data file added (a "share"), so that when the
# oldest data files are removed for the disk limit, the counts of the files left are joined
# from the shares instead of counted again from the files. A data file starts with its first
# decoded message in full, so a file's counts do not depend on the files before it, but for:
#
# - the first decoded message, compared with the last decoded message before the file (the
#   "border"): a fresh count of the files left compares the first of them with nothing, so
#   the border of the first file left is left out of the join;
# - what is limited in the order things are first seen: the lanes of a chart (the first
#   CHART_LANE_LIMIT values) and the transitions of each field (the first CHANGE_TRANSITIONS).
#   For each data file r the counter keeps the first ones seen from r on (what a fresh count
#   starting at r keeps), and each file counts every value or transition that is among those
#   of a file at or before it. After a removal the lanes and transitions are those of the
#   first file left, and every count of them is in the shares;
# - the order of the paths: a fresh count orders the paths as the files left list them. When
#   that order is not the order of the count so far (a structure whose fields came in a
#   different order in an older file), the join raises ``CannotJoin`` and the follower counts
#   the files left again (as a count without shares does).
#
# The join costs the shares kept: about the slices of the chart (a data file covers a few of
# them) times its series, and the fields and transitions of each file; not the messages left.


class CannotJoin(Exception):
    """The counts of the data files left cannot be joined into the answer a count of those
    files would give: they are counted again from the files."""


class _Series:
    """The counts of one data file by slice (time slices of a chart, bins of What changes) in
    an array from slice ``lo`` on: a data file covers a few neighbouring slices."""

    __slots__ = ("code", "zero", "lo", "data")

    def __init__(self, code: str = "q", zero: float = 0) -> None:
        self.code, self.zero, self.lo = code, zero, 0
        self.data = array(code)

    def _index(self, g: int) -> int:
        data = self.data
        if not data:
            self.lo = g
            data.append(self.zero)
            return 0
        i = g - self.lo
        if i < 0:  # a time before the others (a clock set back)
            self.data = array(self.code, [self.zero] * -i) + data
            self.lo = g
            return 0
        if i >= len(data):
            data.extend([self.zero] * (i + 1 - len(data)))
        return i

    def add(self, g: int, value: float) -> None:
        i = self._index(g)
        self.data[i] += value

    def lower(self, g: int, value: float) -> None:
        i = self._index(g)
        if value < self.data[i]:
            self.data[i] = value

    def higher(self, g: int, value: float) -> None:
        i = self._index(g)
        if value > self.data[i]:
            self.data[i] = value

    def items(self) -> Iterator[tuple[int, Any]]:
        zero, lo = self.zero, self.lo
        for i, value in enumerate(self.data):
            if value != zero:
                yield lo + i, value

    def halve(self, times: int, combine: Callable[[Any, Any], Any]) -> None:
        """Two neighbours become one, ``times`` times (the grid's width doubled)."""
        if not times or not self.data:
            return
        lo = self.lo >> times
        out = array(self.code, [self.zero] * (((self.lo + len(self.data) - 1) >> times) - lo + 1))
        for g, value in self.items():
            j = (g >> times) - lo
            out[j] = combine(out[j], value)
        self.lo, self.data = lo, out


def _add(a: Any, b: Any) -> Any:
    return a + b


def _halve_share(share: Any, times: int) -> None:
    """Two neighbouring slices of every series of a share become one, ``times`` times."""
    if not times:
        return
    for series in share.series():
        series.halve(times, min if series is share.minimum else max if series is share.maximum else _add)


_SHARE_TOTALS = ("withValue", "values", "numbers", "categories", "special", "structs", "warned")


@dataclass(eq=False, slots=True)
class _ChartShare:
    """What one data file added to a chart (``ChartCounter`` with ``shares``)."""

    number: int  # the data file
    start: int  # the counter's number of its first message
    serial: int  # one more for each share
    messages: int = 0
    decoded: int = 0
    totals: dict[str, int] = field(default_factory=lambda: dict.fromkeys(_SHARE_TOTALS, 0))
    low_ts: int | None = None
    high_ts: int | None = None
    minimum: _Series = field(default_factory=lambda: _Series("d", math.inf))
    maximum: _Series = field(default_factory=lambda: _Series("d", -math.inf))
    total: _Series = field(default_factory=lambda: _Series("d", 0.0))
    counted: _Series = field(default_factory=_Series)
    warned: _Series = field(default_factory=_Series)
    keyed: _Series = field(default_factory=_Series)  # values of a lane key (a lane or "other")
    changes: _Series = field(default_factory=_Series)  # changes, the border left out
    lanes: dict[str, list[Any]] = field(default_factory=dict)  # key -> [counts, warned] of the values counted
    # The first CHART_LANE_LIMIT lane keys from this file on, with their numbers (None until
    # its first decoded message): the lanes when it is the first file left.
    lane_set: dict[str, float | None] | None = None
    first_decoded: int | None = None
    first_texts: dict[str, str] = field(default_factory=dict)  # each key's value at its first decoded message
    appear: dict[str, str] = field(default_factory=dict)  # keys that appeared in it later, with their value then
    fields: dict[str, list[Any]] = field(default_factory=dict)  # key -> [changes, counts, transitions counted]
    transition_sets: dict[str, dict[str, None]] = field(default_factory=dict)  # as lane_set, for each key
    changes_total: int = 0
    first_change: int = -1
    last_change: int = -1
    border: tuple[int, int, dict[str, str]] | None = None  # (message, time, key -> transition) of the border's change
    paths: list[str] = field(default_factory=list)  # the paths of its path table under the selection
    size: int = 0  # about the bytes it keeps

    def series(self) -> Iterator[_Series]:
        yield from (self.minimum, self.maximum, self.total, self.counted, self.warned, self.keyed, self.changes)
        for counts, _ in self.lanes.values():
            yield counts
        for record in self.fields.values():
            yield record[1]

    def measure(self) -> int:
        cells = sum(len(series.data) for series in self.series())
        # About the bytes in CPython: a dictionary entry with a short text and a number about 100
        # (160 counted), a series about 200 and 8 for each slice.
        entries = (len(self.lane_set or ()) + len(self.first_texts) + len(self.appear) + len(self.fields)
                   + sum(len(record[2]) for record in self.fields.values())
                   + sum(len(members) for members in self.transition_sets.values()))
        series = 7 + len(self.lanes) + len(self.fields)
        self.size = 8 * cells + 200 * series + 160 * entries + 60 * len(self.paths)
        return self.size


# What the shares of one chart keep at most (``_ChartShare.measure``, about the bytes). Over it
# the shares are dropped: a removal counts that chart again from the files (as a
# count without shares does). Measured (tracemalloc, the benchmark's messages): a field of 50 values, about
# 13 KB for each data file; a structure of 40 fields, 18 KB; a counter that repeats 200 values
# (each file counts all of them as lanes of some file, and keeps 200 transitions), 100 KB; with
# 100 data files (the default limits) 1.3, 1.8 and 10 MB. The estimate is above what is
# measured (1.5 to 4 times). A structure of hundreds of fields that change often goes over it.
CHART_SHARES_BYTES = 32 * 1024 * 1024


class ChartCounter:
    """The one pass of ``chart`` over a session, in steps: ``feed`` counts the next
    messages, ``answer`` gives the chart of the messages counted so far. A ``LiveSession``
    keeps one for a session that is recorded now and feeds it what is new.

    Values are counted by runs of messages that hold them (a run covers whole time slices
    at a time), and at the end of each ``feed`` every run is counted up to there, so that a
    run never needs more than the messages of one feed. ``list_only``: only the changes are
    found (for pages of older changes, ``chart_changes``).

    ``shares`` (a LiveSession): what each data file adds is kept too
    (``begin_file`` starts a file), so that ``remove_files`` takes away the oldest files
    without counting the others again. The counter numbers the messages as they come and
    never again; ``offset`` is the number of the first message left (the answers start at 0)."""

    def __init__(self, paths: SessionPaths, text: str, slices: Slices, list_only: bool = False,
                 on_change: Callable[[int, int, str], None] | None = None, shares: bool = False) -> None:
        self.paths = paths
        self.selection = parse(text)
        self.text = text
        self.selection_text = format_path(self.selection)
        self.slices = slices
        self.list_only = list_only
        self.on_change = on_change or self._keep
        size = CHART_BUCKETS
        self.minimum = [math.inf] * size
        self.maximum = [-math.inf] * size
        self.total = [0.0] * size
        self.counted = [0] * size
        self.warned = [0] * size
        self.other = [0] * size
        self.change_counts = [0] * size
        self.lanes: dict[str, dict[str, Any]] = {}
        self.totals = dict.fromkeys(("messages", "withValue", "values", "numbers", "categories", "special",
                                     "structs", "warned", "other"), 0)
        self.low, self.high = math.inf, -math.inf
        self.fields: dict[str, _Field] = {}
        self.kept: deque[list[Any]] = deque(maxlen=CHART_KEPT)
        self.changed = array("I")  # the messages of the latest changes of the path, in order
        self.changed_from = 0  # the numbers of all changes from this message on are in ``changed``
        self.changes_total = 0
        self.first_change = self.last_change = -1
        self.decoded = 0
        self.next = -1  # the next message to count; -1 before the first
        self.matched_order: dict[str, int] = {}  # concrete path -> position in path order
        self.leaf_key: dict[str, str] = {}  # concrete path -> its key relative to the selection
        self.structure_of: dict[str, Path_] = {}  # concrete path below a structure -> that structure
        self.key_paths: dict[str, list[str]] = {}  # key -> its concrete paths in path order
        self.state: dict[str, Any] = {}  # the values of the matched leaves
        # Leaves at the path itself: the value each has, how it is counted, and since when.
        self.value_since: dict[str, int] = {}
        self.value_kind: dict[str, tuple[str, str | None, float | None]] = {}
        # Structures under the path that have a value: how many, and since when.
        self.structure_leaves: dict[Path_, int] = {}
        self.present_leaves = 0
        self.shape_since = 0
        self.current_keys: dict[str, list[Any]] = {}
        self.seen_decoded = False
        self._chunk: tuple[Any, ...] = ()
        # The shares of the data files (None: not kept), and what joins them.
        self.shares: OrderedDict[int, _ChartShare] | None = OrderedDict() if shares else None
        self.share: _ChartShare | None = None  # the data file counted now
        self.offset = 0  # the counter's number of the first message left
        self.removals = 0  # removals joined (for tests)
        self._serial = 0
        self._border = False  # the message counted now is the first decoded one of its data file
        self._lane_union: dict[str, int] = {}  # lane key -> lane sets that hold it
        self._lane_open: list[_ChartShare] = []  # shares whose lane set is not full (each holds the next ones)
        self._transition_union: dict[str, dict[str, int]] = {}
        self._transition_open: dict[str, list[_ChartShare]] = {}
        self._transition_made: dict[str, int] = {}  # key -> the serial of the newest share with its set
        self._shares_size = 0
        self._drop_floor: int | None = None  # after a removal: drop events before it are of removed time
        self._drop_high: int | None = None

    @property
    def messages(self) -> int:
        return self.totals["messages"]

    def _keep(self, number: int, ts: int, text: str) -> None:
        self.kept.append([number, ts, text])

    def add_paths(self, new_paths: list[str]) -> None:
        """Paths of a change file's path table (before the events that use them)."""
        self.paths.add(new_paths)
        selection = self.selection
        share = self.share
        for text_path in new_paths:
            concrete = self.paths.parsed[text_path]
            if share is not None and _matches(selection, concrete):
                share.paths.append(text_path)
            if text_path in self.matched_order:
                continue
            if not _matches(selection, concrete):
                continue
            key = _relative_text(generic(concrete[len(selection):]))
            self.matched_order[text_path] = len(self.matched_order)
            self.leaf_key[text_path] = key
            self.key_paths.setdefault(key, []).append(text_path)
            if key != "":
                self.structure_of[text_path] = concrete[:len(selection)]

    def fit_times(self, low: int, high: int) -> None:
        """Make the slices hold the times ``low`` to ``high`` (before they are counted)."""
        before = (self.slices.first, self.slices.width)
        merges = self.slices.fit(low, high)
        if merges or self.slices.first != before[0]:
            self._regrid(before[0], merges)

    def fit_drops(self, low: int, high: int) -> None:
        """The times of the drop events read so far (the earliest and the latest): the slices
        hold them. After a removal, the drop events before the first message left are of the
        removed time and are left out."""
        self._drop_high = high if self._drop_high is None else max(self._drop_high, high)
        if self._drop_floor is not None:
            if high < self._drop_floor:
                return
            low = max(low, self._drop_floor)
        self.fit_times(low, high)

    def _regrid(self, old_first: int, merges: int) -> None:
        """The slices moved (``first``) or two neighbours became one ``merges`` times: every
        count goes to the slice that now holds its time."""
        first = self.slices.first
        if self.shares is not None:
            for share in self.shares.values():
                _halve_share(share, merges)

        def moved(values: list[Any], zero: Any, combine: Callable[[Any, Any], Any] = _add) -> list[Any]:
            out = [zero] * CHART_BUCKETS
            for b, value in enumerate(values):
                if value != zero:
                    j = ((old_first + b) >> merges) - first
                    if 0 <= j < CHART_BUCKETS:
                        out[j] = combine(out[j], value)
            return out

        self.minimum = moved(self.minimum, math.inf, min)
        self.maximum = moved(self.maximum, -math.inf, max)
        self.total = moved(self.total, 0.0)
        self.counted, self.warned, self.other = moved(self.counted, 0), moved(self.warned, 0), moved(self.other, 0)
        self.change_counts = moved(self.change_counts, 0)
        for lane in self.lanes.values():
            lane["counts"] = moved(lane["counts"], 0)
        for record in self.fields.values():
            record.counts = moved(record.counts, 0)

    def feed(self, first: int, entries: Sequence[Any], event_of: Callable[[int], Any],
             anomaly: Callable[[int], dict[str, Any] | None]) -> None:
        """Count messages ``first`` to ``first + len(entries) - 1`` (the next ones):
        ``entries`` are their index entries, ``event_of(number)`` the change event of a
        decoded message (or None), ``anomaly(number)`` the recorded warnings of a message."""
        count = len(entries)
        if not count:
            return
        if self.next < 0:
            self.next = self.shape_since = first
        assert first == self.next, (first, self.next)
        times = [entry.timestamp_us for entry in entries]
        if not self.list_only:
            self.fit_times(min(times), max(times))
        bucket = self.slices.bucket
        buckets = [bucket(ts) for ts in times] if not self.list_only else [0] * count
        statuses = [entry.status for entry in entries]
        decoded_before = [0] * (count + 1)
        for i, status in enumerate(statuses):
            decoded_before[i + 1] = decoded_before[i] + status.decoded
        in_order = all(buckets[i] <= buckets[i + 1] for i in range(count - 1))
        low = buckets[0]
        # first_message[b - low]: the first message of the feed in slice b or later.
        first_message = [count] * (buckets[-1] - low + 2) if in_order else []
        if in_order:
            for i in range(count - 1, -1, -1):
                first_message[buckets[i] - low] = i
            for b in range(len(first_message) - 2, -1, -1):
                first_message[b] = min(first_message[b], first_message[b + 1])
        self._chunk = (first, buckets, statuses, decoded_before, in_order, low, first_message)
        share = self.share
        for i in range(count):
            if statuses[i].decoded:
                self._message(first + i, buckets[i], times[i], event_of(first + i))
                if statuses[i] is Status.WARNING and not self.list_only:
                    self._warnings(anomaly(first + i), buckets[i])
        end = first + count
        self.totals["messages"] += count
        self.decoded += decoded_before[count]
        if not self.list_only:  # every run counted up to here: the next feed starts afresh
            for concrete in list(self.value_since):
                self._count_value(concrete, end)
                self.value_since[concrete] = end
            self._count_shape(end)
            self.shape_since = end
        self.next = end
        self._chunk = ()
        if share is not None:
            share.messages += count
            share.decoded += decoded_before[count]
            low_ts, high_ts = min(times), max(times)
            share.low_ts = low_ts if share.low_ts is None else min(share.low_ts, low_ts)
            share.high_ts = high_ts if share.high_ts is None else max(share.high_ts, high_ts)
            self._measure(share)

    def _slices(self, begin: int, stop: int) -> Iterator[tuple[int, int]]:
        """(time slice, decoded messages in it) of the messages ``begin`` to ``stop - 1`` of
        the current feed."""
        first, buckets, statuses, decoded_before, in_order, low, first_message = self._chunk
        begin, stop = begin - first, stop - first
        if begin >= stop:
            return
        if not in_order:  # a clock set back: message by message
            for i in range(begin, stop):
                if statuses[i].decoded:
                    yield buckets[i], 1
            return
        for b in range(buckets[begin], buckets[stop - 1] + 1):
            low_n, high_n = max(begin, first_message[b - low]), min(stop, first_message[b - low + 1])
            if high_n > low_n:
                k = decoded_before[high_n] - decoded_before[low_n]
                if k:
                    yield b, k

    def _count_value(self, concrete: str, stop: int) -> None:
        """Count a leaf's value over the messages it held it, from ``value_since`` to ``stop``."""
        begin = self.value_since.pop(concrete)
        kind, key, number_value = self.value_kind[concrete]
        totals = self.totals
        share = self.share
        first_slice = self.slices.first
        if share is not None:
            shared = share.totals
            lane_counts = None
            if key is not None and kind in ("number", "category"):
                entry = share.lanes.get(key)
                if entry is None and key in self._lane_union:
                    entry = share.lanes[key] = [_Series(), 0]
                lane_counts = entry[0] if entry is not None else None
        for b, k in self._slices(begin, stop):
            totals["values"] += k
            if share is not None:
                shared["values"] += k
            if kind == "struct":
                totals["structs"] += k
                if share is not None:
                    shared["structs"] += k
                continue
            if kind == "special":
                totals["special"] += k
                if share is not None:
                    shared["special"] += k
                continue
            if kind == "number":
                totals["numbers"] += k
                assert number_value is not None
                self.minimum[b] = min(self.minimum[b], number_value)
                self.maximum[b] = max(self.maximum[b], number_value)
                self.total[b] += number_value * k
                self.counted[b] += k
                if share is not None:
                    g = b + first_slice
                    shared["numbers"] += k
                    share.minimum.lower(g, number_value)
                    share.maximum.higher(g, number_value)
                    share.total.add(g, number_value * k)
                    share.counted.add(g, k)
            else:
                totals["categories"] += k
                if share is not None:
                    shared["categories"] += k
            if share is not None:
                share.keyed.add(b + first_slice, k)
                if lane_counts is not None:
                    lane_counts.add(b + first_slice, k)
            lane = self.lanes.get(key) if key is not None else None
            if lane is not None:
                lane["counts"][b] += k
                lane["total"] += k
            else:
                self.other[b] += k
                totals["other"] += k

    def _hold_value(self, concrete: str, number: int) -> None:
        self.value_since[concrete] = number
        kind, key, number_value = chart_value(self.state[concrete])
        self.value_kind[concrete] = (kind, key, number_value)
        if kind == "number":
            assert number_value is not None
            self.low, self.high = min(self.low, number_value), max(self.high, number_value)
        if kind in ("number", "category") and key is not None:
            if key not in self.lanes and len(self.lanes) < CHART_LANE_LIMIT:
                self.lanes[key] = {"key": key, "number": number_value, "counts": [0] * CHART_BUCKETS,
                                   "total": 0, "warned": 0}
            if self.share is not None:
                self._lane_seen(key, number_value)

    def _lane_seen(self, key: str, number_value: float | None) -> None:
        """A lane key held: it is one of the next lanes of each share whose lane set is not full
        (the sets are nested: the newest holds the fewest)."""
        full = []
        for share in reversed(self._lane_open):
            assert share.lane_set is not None
            if key in share.lane_set:
                break
            share.lane_set[key] = number_value
            self._lane_union[key] = self._lane_union.get(key, 0) + 1
            if len(share.lane_set) >= CHART_LANE_LIMIT:
                full.append(share)
        for share in full:
            self._lane_open.remove(share)

    def _first_of_file(self, share: _ChartShare) -> None:
        """The first decoded message of a data file (its state is set): what a count that starts
        at this file has at once, its lanes and the values of its keys."""
        lanes: dict[str, float | None] = {}
        for concrete in sorted(self.state, key=self.matched_order.__getitem__):
            if self.leaf_key[concrete] != "":
                continue
            kind, key, number_value = chart_value(self.state[concrete])
            if kind in ("number", "category") and key is not None and key not in lanes \
                    and len(lanes) < CHART_LANE_LIMIT:
                lanes[key] = number_value
        share.lane_set = lanes
        for key in lanes:
            self._lane_union[key] = self._lane_union.get(key, 0) + 1
        if len(lanes) < CHART_LANE_LIMIT:
            self._lane_open.append(share)
        for key, values in self._rebuild_keys().items():
            share.first_texts[key] = change_text(values, "[*]" in _join(self.selection_text, key))

    def _count_shape(self, stop: int) -> None:
        first, _, _, decoded_before, *_ = self._chunk
        decoded = decoded_before[stop - first] - decoded_before[self.shape_since - first]
        with_value = decoded if decoded and (self.present_leaves or self.structure_leaves) else 0
        structures = decoded * len(self.structure_leaves)
        self.totals["withValue"] += with_value
        self.totals["values"] += structures
        self.totals["structs"] += structures
        if self.share is not None:
            shared = self.share.totals
            shared["withValue"] += with_value
            shared["values"] += structures
            shared["structs"] += structures

    def _rebuild_keys(self) -> dict[str, list[Any]]:
        values: dict[str, list[Any]] = {}
        for concrete in sorted(self.state, key=self.matched_order.__getitem__):
            values.setdefault(self.leaf_key[concrete], []).append(self.state[concrete])
        return values

    def _field_of(self, key: str) -> _Field:
        record = self.fields.get(key)
        if record is None:
            full_path = _join(self.selection_text, key)
            record = _Field(key, full_path, "[*]" in full_path)
            self.fields[key] = record
        return record

    def _message(self, number: int, b: int, ts: int, event: Any) -> None:
        """One decoded message and its change event (None: nothing changed)."""
        share = self.share
        border = share is not None and share.first_decoded is None
        if border:
            assert share is not None
            share.first_decoded = number
        touched: list[str] = []
        old_state: dict[str, Any] = {}
        if event is not None:
            leaf_key, state = self.leaf_key, self.state
            if event.full:
                touched = [c for c in {*state, *event.set} if c in leaf_key]
                old_state = state
                self.state = state = {c: v for c, v in event.set.items() if c in leaf_key}
            else:
                touched = [c for c in (*event.set, *event.removed) if c in leaf_key]
                old_state = {c: state[c] for c in touched if c in state}
                for removed in event.removed:
                    state.pop(removed, None)
                for c, v in event.set.items():
                    if c in leaf_key:
                        state[c] = v
            # The leaves of the path whose value, or whose being there, changed.
            touched = [c for c in touched
                       if (c in old_state) != (c in state)
                       or (c in state and old_state[c] != state[c])
                       or (c in state and type(old_state[c]) is not type(state[c]))]
        if touched:
            self._border = border
            try:
                self._touched(number, b, ts, touched, old_state)
            finally:
                self._border = False
        if border and not self.list_only:  # after the values it holds are given to the earlier files
            assert share is not None
            self._first_of_file(share)
        self.seen_decoded = True

    def _touched(self, number: int, b: int, ts: int, touched: list[str], old_state: dict[str, Any]) -> None:
        state, leaf_key = self.state, self.leaf_key
        share = self.share
        if not self.list_only:
            self._count_shape(number)
            self.shape_since = number
        touched.sort(key=self.matched_order.__getitem__)
        appeared_or_gone = False
        for concrete in touched:
            if self.list_only:
                pass
            elif leaf_key[concrete] == "":
                if concrete in self.value_since:
                    self._count_value(concrete, number)
                    self.present_leaves -= 1
                if concrete in state:
                    self._hold_value(concrete, number)
                    self.present_leaves += 1
            else:
                structure = self.structure_of[concrete]
                if concrete in old_state and concrete not in state:
                    self.structure_leaves[structure] -= 1
                    if not self.structure_leaves[structure]:
                        del self.structure_leaves[structure]
                elif concrete in state and concrete not in old_state:
                    self.structure_leaves[structure] = self.structure_leaves.get(structure, 0) + 1
            if (concrete in old_state) != (concrete in state):
                appeared_or_gone = True
        previous_keys = self.current_keys
        if appeared_or_gone or not self.seen_decoded:
            current_keys = self._rebuild_keys()
            if share is not None:  # keys that appeared: their value, for a count that starts earlier
                for key, values in current_keys.items():
                    if key not in previous_keys and key not in share.appear:
                        share.appear[key] = change_text(values, "[*]" in _join(self.selection_text, key))
        else:
            current_keys = dict(previous_keys)
            for key in dict.fromkeys(leaf_key[c] for c in touched):
                current_keys[key] = [state[c] for c in self.key_paths[key] if c in state]
        self.current_keys = current_keys
        for key, values in current_keys.items():
            if key not in self.fields:
                record = self._field_of(key)
                record.first = change_text(values, record.as_list)
        for key in dict.fromkeys(leaf_key[c] for c in touched):
            if key in current_keys:
                self.fields[key].last_values = current_keys[key]
        if not self.seen_decoded:
            return
        border = self._border
        g = b + self.slices.first
        border_keys: dict[str, str] = {}
        texts = []
        changed_keys = set(leaf_key[c] for c in touched)
        for key in dict.fromkeys([*previous_keys, *current_keys]):
            if key not in changed_keys:
                continue
            before, after = previous_keys.get(key), current_keys.get(key)
            if before == after and _same_types(before, after):
                continue
            record = self._field_of(key)
            transition = f"{change_text(before, record.as_list)} → {change_text(after, record.as_list)}"
            texts.append(f"{record.path} {transition}")
            record.changes += 1
            record.counts[b] += 1
            if transition in record.transitions or len(record.transitions) < CHANGE_TRANSITIONS:
                record.transitions[transition] = record.transitions.get(transition, 0) + 1
            else:
                record.other_transitions += 1
            if share is not None and not self.list_only:
                counted = self._transition_seen(key, transition, border)
                if border:
                    border_keys[key] = transition
                else:
                    shared = share.fields.get(key)
                    if shared is None:
                        shared = share.fields[key] = [0, _Series(), {}]
                    shared[0] += 1
                    shared[1].add(g, 1)
                    if counted:
                        shared[2][transition] = shared[2].get(transition, 0) + 1
        if texts:
            self.changes_total += 1
            self.change_counts[b] += 1
            self.first_change = number if self.first_change < 0 else self.first_change
            self.last_change = number
            if not self.list_only:
                self.changed.append(number)
                if len(self.changed) > CHANGED_KEPT:  # the oldest quarter goes, at once
                    del self.changed[:len(self.changed) - CHANGED_KEPT * 3 // 4]
                    self.changed_from = self.changed[0]
                if share is not None:
                    if border:
                        share.border = (number, ts, border_keys)
                    else:
                        share.changes_total += 1
                        share.changes.add(g, 1)
                        share.first_change = number if share.first_change < 0 else share.first_change
                        share.last_change = number
            more = len(texts) - CHANGE_TEXT_FIELDS
            self.on_change(number, ts, ", ".join(texts[:CHANGE_TEXT_FIELDS]) + (f", +{more} more" if more > 0 else ""))

    def _transition_seen(self, key: str, transition: str, border: bool) -> bool:
        """A transition of ``key``: it is one of the next transitions of each share whose set
        is not full (a border's transition only of the shares before its own). Whether it is
        in a set (then the share counts it)."""
        assert self.shares is not None and self.share is not None
        upto = self.share.serial - (1 if border else 0)
        made = self._transition_made.get(key, -1)
        if made < upto:  # the sets of the shares since the last transition of the key: empty so far
            fresh = []
            for share in reversed(self.shares.values()):
                if share.serial <= made:
                    break
                if share.serial <= upto:
                    share.transition_sets[key] = {}
                    fresh.append(share)
            self._transition_open.setdefault(key, []).extend(reversed(fresh))
            self._transition_made[key] = upto
        union = self._transition_union.setdefault(key, {})
        open_sets = self._transition_open.get(key, [])
        full = []
        for share in reversed(open_sets):
            if share.serial > upto:
                continue
            members = share.transition_sets[key]
            if transition in members:
                break
            members[transition] = None
            union[transition] = union.get(transition, 0) + 1
            if len(members) >= CHANGE_TRANSITIONS:
                full.append(share)
        for share in full:
            open_sets.remove(share)
        return transition in union

    def _warnings(self, stored: dict[str, Any] | None, b: int) -> None:
        share = self.share
        for warning in (stored or {}).get("warnings", []):
            concrete = warning.get("field", "")
            if concrete in self.value_since and self.value_kind[concrete][0] in ("number", "category"):
                self.totals["warned"] += 1
                self.warned[b] += 1
                key = self.value_kind[concrete][1] or ""
                lane = self.lanes.get(key)
                if lane is not None:
                    lane["warned"] += 1
                if share is not None:
                    share.totals["warned"] += 1
                    share.warned.add(b + self.slices.first, 1)
                    entry = share.lanes.get(key)
                    if entry is None and key in self._lane_union:
                        entry = share.lanes[key] = [_Series(), 0]
                    if entry is not None:
                        entry[1] += 1

    def answer(self, info: dict[str, Any] | None, pages: bool = True) -> ChartAnswer:
        """The chart of the messages counted so far (``chart``); ``info``: the session's
        ``session.json``, for the rules of the path. ``pages``: with a copy of what its pages
        are made of (``ChartAnswer.pages``; a ``LiveSession`` makes them when asked)."""
        start, span, used = self.slices.shape()
        totals = dict(self.totals)
        compared = max(0, self.decoded - 1)
        many = len(self.lanes) > 12 or totals["other"] > 0
        kind = ("none" if not totals["numbers"] and not totals["categories"]
                else "band" if totals["numbers"] and not totals["categories"] and many else "states")
        offset = self.offset
        listed = list(itertools.islice(self.kept, max(0, len(self.kept) - CHART_LIST), None))
        if offset:
            listed = [[number - offset, ts, text] for number, ts, text in listed]
        full = self.changes_total > len(listed)
        result = ChartAnswer({
            "kind": kind, "path": self.selection_text, "start": start, "span": span, "buckets": used,
            "min": [None if math.isinf(v) else v for v in self.minimum[:used]],
            "max": [None if math.isinf(v) else v for v in self.maximum[:used]],
            "sum": self.total[:used], "count": self.counted[:used], "warned": self.warned[:used],
            "other": self.other[:used],
            "lanes": [{**lane, "counts": lane["counts"][:used]} for lane in self.lanes.values()], "totals": totals,
            "low": None if math.isinf(self.low) else self.low, "high": None if math.isinf(self.high) else self.high,
            "rules": chart_rules(info, self.text),
            "changes": {
                "path": self.selection_text, "compared": compared, "changes": self.changes_total,
                "counts": self.change_counts[:used],
                "first": self.first_change - offset if self.first_change >= 0 else -1,
                "last": self.last_change - offset if self.last_change >= 0 else -1,
                "fields": [{
                    "path": record.path, "relative": record.relative, "changes": record.changes,
                    "counts": record.counts[:used], "first": record.first,
                    "last": change_text(self.current_keys.get(key, record.last_values), record.as_list),
                    "transitions": sorted(record.transitions.items(), key=lambda item: -item[1])[:8],
                    "otherTransitions": record.other_transitions,
                } for key, record in self.fields.items()],
                "list": listed, "listFull": full, "listFrom": listed[0][0] if full and listed else 0,
            },
        })
        if pages:
            result.pages = self.pages(copy=True)
        return result

    def pages(self, copy: bool = False) -> ChartPages:
        """What the pages of this chart are made of (``chart_changes``); without ``copy``,
        its numbers are this counter's (valid until the next ``feed``)."""
        offset = self.offset
        kept = [[number - offset, ts, text] for number, ts, text in self.kept] if offset else list(self.kept)
        return ChartPages(self.selection_text, self.text, self.messages, self.changes_total,
                          array("I", self.changed) if copy else self.changed, kept,
                          max(0, self.changed_from - offset), offset)

    # Shares ----------------------------------------------------------------

    def begin_file(self, number: int, start: int) -> None:
        """The messages counted from now on are those of data file ``number``, whose first
        message is the counter's number ``start``."""
        if self.shares is None:
            return
        self._serial += 1
        share = self.shares[number] = _ChartShare(number, start, self._serial)
        self.share = share

    def _measure(self, share: _ChartShare) -> None:
        old = share.size
        self._shares_size += share.measure() - old
        if self._shares_size > CHART_SHARES_BYTES:
            self._drop_shares()

    def _forget_state(self) -> None:
        """As before the first decoded message: what the messages held is not known."""
        self.state, self.value_since, self.value_kind = {}, {}, {}
        self.structure_leaves, self.present_leaves, self.current_keys = {}, 0, {}
        self.seen_decoded = False
        self.shape_since = max(0, self.next)

    def _drop_shares(self) -> None:
        """Too much kept: no shares any more; a removal counts this chart again from the files."""
        self.shares, self.share = None, None
        self._lane_union, self._lane_open = {}, []
        self._transition_union, self._transition_open, self._transition_made = {}, {}, {}
        self._shares_size = 0

    def remove_files(self, numbers: Sequence[int]) -> None:
        """Data files removed for the disk limit (the oldest): their shares go, and the chart is
        that of a count of the files left (``CannotJoin`` when it cannot be joined exactly)."""
        if self.shares is None:
            raise CannotJoin("the shares of this chart are not kept")
        for number in numbers:
            share = self.shares.pop(number, None)
            if share is None:
                continue
            if share is self.share:
                self.share = None
            for key in share.lane_set or ():
                self._lane_union[key] -= 1
                if not self._lane_union[key]:
                    del self._lane_union[key]
            if share in self._lane_open:
                self._lane_open.remove(share)
            for key, members in share.transition_sets.items():
                union = self._transition_union[key]
                for transition in members:
                    union[transition] -= 1
                    if not union[transition]:
                        del union[transition]
                open_sets = self._transition_open.get(key, [])
                if share in open_sets:
                    open_sets.remove(share)
            self._shares_size -= share.size
        self.removals += 1
        self._join()

    def _join(self) -> None:
        """The counts of the shares left, as a count of their files gives them."""
        assert self.shares is not None
        shares = list(self.shares.values())
        start = shares[0].start if shares else max(0, self.next)
        # The path order of a fresh count: each file's table in turn.
        fresh: list[str] = []
        seen: set[str] = set()
        for share in shares:
            for path in share.paths:
                if path not in seen:
                    seen.add(path)
                    fresh.append(path)
        if sorted(fresh, key=self.matched_order.__getitem__) != fresh:
            raise CannotJoin("the paths of the files left come in another order")
        first_share = next((share for share in shares if share.first_decoded is not None), None)
        later = [share for share in shares if share is not first_share]
        if first_share is None:
            self._forget_state()  # no decoded message left: the next one is the first
        # Totals.
        totals = dict.fromkeys(self.totals, 0)
        for share in shares:
            totals["messages"] += share.messages
            for name in _SHARE_TOTALS:
                totals[name] += share.totals[name]
        self.decoded = sum(share.decoded for share in shares)
        # The slices: from the earliest time left.
        lows = [share.low_ts for share in shares if share.low_ts is not None]
        if lows and isinstance(self.slices, GrowingSlices) and self.slices.origin is not None:
            low = min(lows)
            high = max(share.high_ts for share in shares if share.high_ts is not None)
            if self._drop_high is not None and self._drop_high >= low:
                high = max(high, self._drop_high)
            self._drop_floor = low
            merges = self.slices.restart(low, high)
            for share in shares:
                _halve_share(share, merges)
        first = self.slices.first
        size = CHART_BUCKETS

        def joined(name: str, zero: Any, combine: Callable[[Any, Any], Any] = _add) -> list[Any]:
            out = [zero] * size
            for share in shares:
                for g, value in getattr(share, name).items():
                    j = g - first
                    if 0 <= j < size:
                        out[j] = combine(out[j], value)
            return out

        self.minimum = joined("minimum", math.inf, min)
        self.maximum = joined("maximum", -math.inf, max)
        self.total = joined("total", 0.0)
        self.counted = joined("counted", 0)
        self.warned = joined("warned", 0)
        keyed = joined("keyed", 0)
        self.change_counts = joined("changes", 0)
        numbers = [v for v in self.minimum if not math.isinf(v)]
        self.low = min(numbers) if numbers else math.inf
        highs = [v for v in self.maximum if not math.isinf(v)]
        self.high = max(highs) if highs else -math.inf
        # The lanes: those of the first file left, counted in every file.
        lanes: dict[str, dict[str, Any]] = {}
        for key, number_value in (first_share.lane_set or {}).items() if first_share is not None else ():
            counts = [0] * size
            total = warned = 0
            for share in shares:
                entry = share.lanes.get(key)
                if entry is None:
                    continue
                for g, value in entry[0].items():
                    j = g - first
                    if 0 <= j < size:
                        counts[j] += value
                    total += value
                warned += entry[1]
            lanes[key] = {"key": key, "number": number_value, "counts": counts, "total": total, "warned": warned}
        self.lanes = lanes
        self.other = list(keyed)
        for lane in lanes.values():
            self.other = [o - c for o, c in zip(self.other, lane["counts"], strict=True)]
        totals["other"] = sum(keyed) - sum(lane["total"] for lane in lanes.values())
        self.totals = totals
        # The changes: the border of the first file left is compared with nothing.
        changes = sum(share.changes_total for share in shares)
        borders = [share.border for share in later if share.border is not None]
        changes += len(borders)
        for _, ts, _ in borders:
            g = self.slices.grid(ts) if isinstance(self.slices, GrowingSlices) else 0
            if 0 <= g - first < size:
                self.change_counts[g - first] += 1
        self.changes_total = changes
        found = []
        for share in shares:
            if share is not first_share and share.border is not None:
                found.append(share.border[0])
            if share.first_change >= 0:
                found.append(share.first_change)
            if found:
                break
        self.first_change = min(found) if found else -1
        self.last_change = -1
        for share in reversed(shares):
            if share.last_change >= 0:
                self.last_change = share.last_change
            elif share is not first_share and share.border is not None:
                self.last_change = share.border[0]
            if self.last_change >= 0:
                break
        border = first_share.border[0] if first_share is not None and first_share.border is not None else None
        while self.kept and (self.kept[0][0] < start or self.kept[0][0] == border):
            self.kept.popleft()
        cut = bisect.bisect_left(self.changed, start)
        if cut < len(self.changed) and self.changed[cut] == border:
            cut += 1
        if cut:
            del self.changed[:cut]
        self.changed_from = max(self.changed_from, start)
        # The fields: in the order a count of the files left meets them, with their first value.
        order: dict[str, str] = {}
        if first_share is not None:
            order.update(first_share.first_texts)
            for share in shares[shares.index(first_share):]:
                for key, text in share.appear.items():
                    order.setdefault(key, text)
        fields: dict[str, _Field] = {}
        for key, text in order.items():
            old = self.fields.get(key)
            full_path = _join(self.selection_text, key)
            record = _Field(key, full_path, "[*]" in full_path)
            record.first = text
            record.last_values = old.last_values if old is not None else None
            counts = [0] * size
            transitions: dict[str, int] = {}
            for transition in (first_share.transition_sets.get(key, {}) if first_share else ()):
                transitions[transition] = 0
            changed = 0
            for share in shares:
                shared = share.fields.get(key)
                if shared is not None:
                    changed += shared[0]
                    for g, value in shared[1].items():
                        if 0 <= g - first < size:
                            counts[g - first] += value
                    for transition, value in shared[2].items():
                        if transition in transitions:
                            transitions[transition] += value
                if share is not first_share and share.border is not None and key in share.border[2]:
                    changed += 1
                    g = self.slices.grid(share.border[1]) if isinstance(self.slices, GrowingSlices) else 0
                    if 0 <= g - first < size:
                        counts[g - first] += 1
                    transition = share.border[2][key]
                    if transition in transitions:
                        transitions[transition] += 1
            record.changes, record.counts, record.transitions = changed, counts, transitions
            record.other_transitions = changed - sum(transitions.values())
            fields[key] = record
        self.fields = fields
        self.offset = start


class ChartAnswer(dict):  # type: ignore[type-arg]
    """The answer of ``/api/chart`` (a dict), with what its pages are made of (``pages``)."""

    pages: ChartPages


@dataclass(slots=True)
class ChartPages:
    """What ``/api/chart-changes`` answers from for one chart: its messages, its changes,
    the message numbers of all changes and the latest CHART_KEPT changes as listed."""

    path: str
    text: str
    messages: int
    changes: int
    changed: array
    kept: list[list[Any]]
    changed_from: int = 0  # the numbers of all changes from this message on are in ``changed``
    offset: int = 0  # the numbers in ``changed`` are message numbers plus this


def chart(reader: SessionReader, paths: SessionPaths, text: str,
          cancelled: Callable[[], bool] = lambda: False) -> ChartAnswer:
    """A field's or structure's chart over the session, with its changes.

    One pass over the change files: each decoded message's values of the
    leaves under the path are counted in its time slice (numbers by minimum,
    maximum, sum and count; every value by its distinct value for up to
    CHART_LANE_LIMIT values); each change of the leaves is counted per field.
    Messages that failed to decode count as messages only. The answer lists the latest
    CHART_LIST changes; ``chart_changes`` gives the others in pages.

    The work follows the changes, not the messages: a leaf's value is counted
    once per run of messages in which it stays the same (a run covers whole
    time slices at a time), and only the fields a message changes are
    compared. ``cancelled`` is asked now and then; ``ChartCancelled`` stops it.
    """
    start, _, span = time_range(reader)
    counter = ChartCounter(paths, text, ExactSlices(start, span))
    feed_chart(counter, reader, 0, len(reader), cancelled)
    return counter.answer(reader.info)


def feed_chart(counter: ChartCounter, reader: SessionReader, first_part: int, end: int,
               cancelled: Callable[[], bool] = lambda: False) -> None:
    """Feed ``counter`` the messages of data files ``first_part`` on, up to message ``end``."""
    for part in range(first_part, reader.parts):
        first, last = reader.part_range(part)
        if first >= end:
            break
        changes = reader.changes(part)
        counter.add_paths(changes.paths)
        events = {first + event.position: event for event in changes.events}
        stop = min(last, end)
        entries = reader.entries(first)
        try:
            number = first
            while number < stop:
                if cancelled():
                    raise ChartCancelled
                chunk = [entry for _, entry in itertools.islice(entries, min(CHART_CHUNK, stop - number))]
                if len(chunk) < min(CHART_CHUNK, stop - number):
                    raise RecordUnavailable(f"data file {reader.file_number(part)} was removed meanwhile")
                counter.feed(number, chunk, events.get, reader.anomaly)
                number += len(chunk)
        finally:
            entries.close()  # type: ignore[attr-defined]


def chart_changes(pages: ChartPages, reader: Callable[[], SessionReader], paths: SessionPaths,
                  begin: int | None, end: int | None, latest: bool, numbers: bool) -> dict[str, Any]:
    """``/api/chart-changes``: a page of a chart's changes between messages ``begin`` and
    ``end`` (excluded; by default the chart's messages): the first ones, or with ``latest``
    the latest ones; as ``changed`` message numbers (``numbers``, at most CHANGED_PAGE) or as
    the chart lists them, ``[number, time, text]`` (at most CHART_PAGE). ``from`` and ``to``:
    every change of that range is in the page (the next page starts at ``to``, or with
    ``latest`` ends at ``from``). Older changes than the kept ones are read again from the
    data files near them (``reader()``)."""
    end = pages.messages if end is None else max(0, min(end, pages.messages))
    begin = 0 if begin is None else max(0, min(begin, end))
    answer: dict[str, Any] = {"path": pages.path, "count": pages.messages, "changes": pages.changes}
    if numbers:
        changed, kept_from, limit, offset = pages.changed, pages.changed_from, CHANGED_PAGE, pages.offset
        low, high = bisect.bisect_left(changed, begin + offset), bisect.bisect_left(changed, end + offset)

        def numbered(part: Any) -> list[int]:
            return [n - offset for n in part] if offset else list(part)

        if latest:
            found = numbered(changed[max(low, high - limit):high])
            if len(found) < limit and begin < kept_from:
                found = (_chart_changes_read(reader(), paths, pages.text, begin, min(end, kept_from), True, limit, True)
                         + found)[-limit:]
        elif begin >= kept_from:
            found = numbered(changed[low:min(high, low + limit)])
        else:
            found = _chart_changes_read(reader(), paths, pages.text, begin, min(end, kept_from), False, limit, True)
            found += numbered(changed[low:high][:limit - len(found)])
        return {**answer, **_covered(found, begin, end, latest, limit, lambda n: n), "changed": found}
    kept = pages.kept
    kept_from = kept[0][0] if kept and len(kept) < pages.changes else 0  # all changes from here on are kept
    starts = [item[0] for item in kept]
    low, high = bisect.bisect_left(starts, begin), bisect.bisect_left(starts, end)
    if latest:
        found = kept[low:high]
        if len(found) < CHART_PAGE and begin < kept_from:
            found = _chart_changes_read(reader(), paths, pages.text, begin, min(end, kept_from), True) + found
        found = found[-CHART_PAGE:]
    elif begin >= kept_from:
        found = kept[low:min(high, low + CHART_PAGE)]
    else:
        found = _chart_changes_read(reader(), paths, pages.text, begin, min(end, kept_from), False)
        found += kept[low:high][:CHART_PAGE - len(found)]
    return {**answer, **_covered(found, begin, end, latest, CHART_PAGE, lambda item: item[0]), "list": found}


def _covered(found: list[Any], begin: int, end: int, latest: bool, limit: int,
             number: Callable[[Any], int]) -> dict[str, int]:
    """The range of messages whose changes are all in a page."""
    if len(found) < limit:
        return {"from": begin, "to": end}
    if latest:
        return {"from": number(found[0]), "to": end}
    return {"from": begin, "to": number(found[-1]) + 1}


class _PageFull(Exception):
    pass


def _chart_changes_read(reader: SessionReader, paths: SessionPaths, text: str, begin: int, end: int,
                        latest: bool, limit: int | None = None, numbers: bool = False) -> list[Any]:
    """The changes between messages ``begin`` and ``end`` as a chart lists them (or with
    ``numbers`` their message numbers), at most ``limit`` (by default CHART_PAGE; the first
    ones, or the latest), counted again from the files. A data file
    starts with its first message in full, so the counting starts at the nearest data file
    before them that has a change line: the cost follows the data files read, not the
    session."""
    limit = CHART_PAGE if limit is None else limit
    if begin >= end or not reader.parts:
        return []
    found: list[Any] = []
    last_part = _part_of(reader, end - 1)[0]
    first_part = _part_of(reader, begin)[0] if not latest else last_part
    stop = end
    while True:
        window_begin = max(begin, reader.part_range(first_part)[0])
        here: list[Any] = []

        def keep(number: int, ts: int, change: str, low: int = window_begin, high: int = stop,
                 here: list[Any] = here) -> None:
            if low <= number < high:
                here.append(number if numbers else [number, ts, change])
                if not latest and len(here) >= limit:
                    raise _PageFull

        counter = ChartCounter(paths, text, ExactSlices(0, 1), list_only=True, on_change=keep)
        start_part = first_part
        for earlier in range(first_part - 1, -1, -1):
            if reader.changes(earlier).events:
                start_part = earlier
                break
        try:
            feed_chart(counter, reader, start_part, stop)
        except _PageFull:
            pass
        if not latest:
            return here
        found = here + found
        if len(found) >= limit or first_part == 0 or window_begin <= begin:
            return found[-limit:]
        stop = window_begin
        first_part -= 1


# What changes -------------------------------------------------------------------------


CHANGE_BINS = 24  # slices of a field's changes in the What changes list


class ExactBins:
    """CHANGE_BINS slices of the messages ``begin`` to ``end`` (a session that ended)."""

    def __init__(self, begin: int, end: int) -> None:
        self.begin, self.span = begin, max(1, end - begin)

    def fit(self, number: int) -> int:
        return 0

    def bin(self, number: int) -> int:
        return min(CHANGE_BINS - 1, (number - self.begin) * CHANGE_BINS // self.span)


class GrowingBins:
    """CHANGE_BINS slices of ``width`` messages each (a power of two) from message 0, for a
    session that is recorded now; when it outgrows them, each two become one (``fit``).

    Bin ``g`` of a grid that does not move holds the messages ``g·width`` to
    ``(g+1)·width - 1`` of the counter's numbers; the answer has the CHANGE_BINS bins from
    ``first`` on, which is 0 until the oldest data files are removed (``restart``)."""

    def __init__(self) -> None:
        self.width = 1
        self.first = 0

    def fit(self, number: int) -> int:
        merges = 0
        while number // self.width - self.first >= CHANGE_BINS:
            self.width *= 2
            self.first //= 2
            merges += 1
        return merges

    def restart(self, begin: int, last: int) -> int:
        """After a removal: the bins from the one of message ``begin`` (the first left)."""
        self.first = begin // self.width
        return self.fit(last)

    def bin(self, number: int) -> int:
        return number // self.width - self.first


@dataclass(eq=False, slots=True)
class _ChangeShare:
    """What one data file added to What changes (``ChangeCounter`` with ``shares``)."""

    number: int  # the data file
    start: int  # the counter's number of its first message
    messages: int = 0
    decoded: int = 0
    first_decoded: int | None = None
    # key -> [changes, first, last, bins (grid bin -> changes)]: the changes but the border's
    fields: dict[str, list[Any]] = field(default_factory=dict)
    border: list[str] = field(default_factory=list)  # the keys that changed in its first decoded message
    paths: list[str] = field(default_factory=list)  # its path table
    # D-53 point 5, grouped: an array member's path -> [changes, first, last], the border's apart
    items: dict[str, list[int]] = field(default_factory=dict)
    item_border: list[str] = field(default_factory=list)  # the members that changed in its first decoded message


class ChangeCounter:
    """The pass of ``change_summary``, in steps (``feed``), as ``ChartCounter``.

    ``shares`` (a LiveSession): what each data file adds is kept too, so that
    ``remove_files`` takes away the oldest files without counting the others again; the
    counter numbers the messages as they come, ``offset`` is the number of the first left."""

    def __init__(self, group: bool, begin: int = 0, end: int | None = None,
                 bins: ExactBins | GrowingBins | None = None, shares: bool = False) -> None:
        self.group, self.begin, self.end = group, begin, end
        self.bins = bins if bins is not None else GrowingBins()
        self.fields: dict[str, dict[str, Any]] = {}
        self.decoded = 0
        self.messages = 0
        self.state: dict[str, Any] = {}
        self.seen = False
        self.next = -1  # the next message; -1 before the first
        self.shares: OrderedDict[int, _ChangeShare] | None = OrderedDict() if shares else None
        self.share: _ChangeShare | None = None
        self.offset = 0
        self.removals = 0
        # D-53 point 5, grouped: each array member that changed -> [changes, first, last]
        self.items: dict[str, list[int]] = {}

    def _key(self, path: str) -> str:
        return _ELEMENT.sub("[*]", path) if self.group else path

    def _field_of(self, path: str) -> dict[str, Any]:
        key = self._key(path)
        record = self.fields.get(key)
        if record is None:
            record = self.fields[key] = {"path": key, "members": set(), "changes": 0, "first": None,
                                         "last": None, "bins": [0] * CHANGE_BINS}
        record["members"].add(path)
        return record

    def add_paths(self, paths: list[str]) -> None:
        if self.share is not None:
            self.share.paths.extend(paths)
        for path in paths:
            self._field_of(path)

    def _fit(self, number: int) -> None:
        """Make the bins hold message ``number``: when two neighbours become one, every count
        goes to the bin that now holds its messages."""
        if not isinstance(self.bins, GrowingBins):
            self.bins.fit(number)
            return
        old_first = self.bins.first
        merges = self.bins.fit(number)
        if not merges:
            return
        first = self.bins.first
        for record in self.fields.values():
            out = [0] * CHANGE_BINS
            for b, value in enumerate(record["bins"]):
                if value:
                    j = ((old_first + b) >> merges) - first
                    if 0 <= j < CHANGE_BINS:
                        out[j] += value
            record["bins"] = out
        if self.shares is not None:
            for share in self.shares.values():
                for stats in share.fields.values():
                    stats[3] = _halved(stats[3], merges)

    def feed(self, first: int, statuses: Sequence[Status], event_of: Callable[[int], Any]) -> None:
        """Count messages ``first`` to ``first + len(statuses) - 1`` (the next ones)."""
        if not statuses:
            return
        self._fit(first + len(statuses) - 1)
        begin, end = self.begin, self.end
        share = self.share
        for i, status in enumerate(statuses):
            if not status.decoded:
                continue
            number = first + i
            border = share is not None and share.first_decoded is None
            if border:
                assert share is not None
                share.first_decoded = number
            event = event_of(number)
            changed: list[str] = []
            state = self.state
            if event is not None:
                if event.full:
                    new_state = dict(event.set)
                    if self.seen:
                        changed = [path for path in {*state, *new_state}
                                   if (path in state) != (path in new_state)
                                   or (path in new_state and (state[path] != new_state[path]
                                       or type(state[path]) is not type(new_state[path])))]
                    self.state = new_state
                else:  # a change file records only what changed
                    changed = [*event.set, *event.removed]
                    for path in event.removed:
                        state.pop(path, None)
                    state.update(event.set)
            self.seen = True
            if number < begin or (end is not None and number >= end):
                continue
            self.decoded += 1
            bin_ = self.bins.bin(number)
            records: dict[int, dict[str, Any]] = {}
            for path in changed:
                record = self._field_of(path)
                records[id(record)] = record
                if self.group and record["path"] != path:  # an array member: its own count too
                    self._count_item(path, number, share, border)
            for record in records.values():
                record["changes"] += 1
                record["first"] = number if record["first"] is None else record["first"]
                record["last"] = number
                record["bins"][bin_] += 1
                if share is not None:
                    key = record["path"]
                    if border:
                        share.border.append(key)
                    else:
                        stats = share.fields.get(key)
                        if stats is None:
                            stats = share.fields[key] = [0, number, number, {}]
                        stats[0] += 1
                        stats[2] = number
                        g = bin_ + self.bins.first if isinstance(self.bins, GrowingBins) else bin_
                        stats[3][g] = stats[3].get(g, 0) + 1
        self.messages += len(statuses)
        self.next = first + len(statuses)
        if share is not None:
            share.messages += len(statuses)
            share.decoded += sum(1 for status in statuses if status.decoded)

    def _count_item(self, path: str, number: int, share: _ChangeShare | None, border: bool) -> None:
        stats = self.items.get(path)
        if stats is None:
            self.items[path] = [1, number, number]
        elif stats[2] != number:  # once per message
            stats[0] += 1
            stats[2] = number
        else:
            return
        if share is not None:
            if border:
                share.item_border.append(path)
            else:
                kept = share.items.get(path)
                if kept is None:
                    share.items[path] = [1, number, number]
                else:
                    kept[0] += 1
                    kept[2] = number

    def answer(self, begin: int, end: int) -> dict[str, Any]:
        """What changes. Grouped (D-53 point 5), a ``[*]`` row also lists its ``items``: the
        members that changed (``path``, ``changes``, ``first``, ``last``), the most changed first
        (ties: the lower index first); ``members`` less their number never changed."""
        offset = self.offset
        items: dict[str, list[dict[str, Any]]] = {}
        for path, (changes, first, last) in self.items.items():
            items.setdefault(self._key(path), []).append(
                {"path": path, "changes": changes, "first": first - offset, "last": last - offset})
        for rows in items.values():
            rows.sort(key=lambda row: (-row["changes"], _indexes(row["path"]), row["path"]))
        return {"begin": begin, "end": end, "decoded": self.decoded, "group": self.group,
                "fields": [{**record, "bins": list(record["bins"]), "members": len(record["members"]),
                            "first": record["first"] - offset if record["first"] is not None else None,
                            "last": record["last"] - offset if record["last"] is not None else None,
                            **({"items": items.get(record["path"], [])}
                               if self.group and WILDCARD_TEXT in record["path"] else {})}
                           for record in self.fields.values()]}

    # Shares ----------------------------------------------------------------

    def begin_file(self, number: int, start: int) -> None:
        """The messages counted from now on are those of data file ``number``, whose first
        message is the counter's number ``start``."""
        if self.shares is not None:
            self.share = self.shares[number] = _ChangeShare(number, start)

    def remove_files(self, numbers: Sequence[int]) -> None:
        """Data files removed for the disk limit (the oldest): their shares go, and the counts
        are those of a count of the files left. The cost follows the shares kept (the fields
        that changed in each data file and its path table), not the messages."""
        if self.shares is None or not isinstance(self.bins, GrowingBins):
            raise CannotJoin("the shares of What changes are not kept")
        for number in numbers:
            share = self.shares.pop(number, None)
            if share is self.share:
                self.share = None
        self.removals += 1
        shares = list(self.shares.values())
        start = shares[0].start if shares else max(0, self.next)
        first_share = next((share for share in shares if share.first_decoded is not None), None)
        if first_share is None:
            self.state, self.seen = {}, False  # no decoded message left: the next one is the first
        merges = self.bins.restart(start, max(start, self.next - 1))
        for share in shares:
            for stats in share.fields.values():
                stats[3] = _halved(stats[3], merges)
        # The fields: those of the path tables of the files left, in their order.
        fields: dict[str, dict[str, Any]] = {}
        before: list[str] | None = None
        for share in shares:
            if share.paths == before:
                continue
            for path in share.paths:
                key = self._key(path)
                record = fields.get(key)
                if record is None:
                    record = fields[key] = {"path": key, "members": set(), "changes": 0, "first": None,
                                            "last": None, "bins": [0] * CHANGE_BINS}
                record["members"].add(path)
            before = share.paths
        first_bin = self.bins.first
        for share in shares:
            border = share.border if share is not first_share else []
            for key in border:
                record = fields[key]
                record["changes"] += 1
                record["first"] = share.first_decoded if record["first"] is None else record["first"]
                record["last"] = share.first_decoded
                b = (share.first_decoded or 0) // self.bins.width - first_bin
                if 0 <= b < CHANGE_BINS:
                    record["bins"][b] += 1
            for key, (changes, first, last, bins) in share.fields.items():
                record = fields[key]
                record["changes"] += changes
                record["first"] = first if record["first"] is None else record["first"]
                record["last"] = last
                for g, value in bins.items():
                    if 0 <= g - first_bin < CHANGE_BINS:
                        record["bins"][g - first_bin] += value
        self.fields = fields
        # the array members' own counts, the same way
        items: dict[str, list[int]] = {}
        for share in shares:
            border_items = share.item_border if share is not first_share else []
            counted = [(path, 1, share.first_decoded or 0, share.first_decoded or 0) for path in border_items]
            counted += [(path, *kept) for path, kept in share.items.items()]
            for path, changes, first, last in counted:
                stats = items.get(path)
                if stats is None:
                    items[path] = [changes, first, last]
                else:
                    stats[0] += changes
                    stats[2] = last
        self.items = items
        self.decoded = sum(share.decoded for share in shares)
        self.messages = sum(share.messages for share in shares)
        self.offset = start


WILDCARD_TEXT = "[*]"
_INDEX = re.compile(r"\[(\d+)\]")


def _indexes(path: str) -> tuple[int, ...]:
    """The array indexes of a concrete path, for the order of a group's items."""
    return tuple(int(index) for index in _INDEX.findall(path))


def _halved(bins: dict[int, int], times: int) -> dict[int, int]:
    if not times:
        return bins
    out: dict[int, int] = {}
    for g, value in bins.items():
        out[g >> times] = out.get(g >> times, 0) + value
    return out


def add_change_times(answer: dict[str, Any], time_of: Callable[[int], int]) -> dict[str, Any]:
    """D-54: the time (µs, as ``ts`` elsewhere) of the first and the last change
    of each field of What changes and of each ``[*]`` item: ``first_ts`` and ``last_ts``, None
    with no change or when the message is gone (removed for the disk limit meanwhile).
    ``time_of``: the receive time of a message of the answer's numbers. Each message is read once."""
    times: dict[int, int | None] = {}

    def time(number: int | None) -> int | None:
        if number is None:
            return None
        if number not in times:
            try:
                times[number] = time_of(number)
            except (RecordUnavailable, IndexError, KeyError, ValueError, OSError):
                times[number] = None
        return times[number]

    for row in answer["fields"]:
        for target in (row, *row.get("items", ())):
            target["first_ts"], target["last_ts"] = time(target["first"]), time(target["last"])
    return answer


def change_summary(reader: SessionReader, begin: int | None = None, end: int | None = None,
                   group: bool = False) -> dict[str, Any]:
    """How often each field changed: the viewer's What changes list and the tree's counts.

    A field changes in a message when its value differs from the previous decoded
    message, as the change files record it; the first decoded message changes nothing.
    Fields that never change are listed too, with 0. ``begin`` and ``end`` (excluded)
    limit it to a range of messages; ``group`` counts the elements of an array together
    (``samples[*].value``: the messages in which any of them changed).
    """
    count = len(reader)
    begin = max(0, min(count, 0 if begin is None else begin))
    end = max(begin, min(count, count if end is None else end))
    counter = ChangeCounter(group, begin, end, ExactBins(begin, end))
    for part in range(reader.parts):
        first, last = reader.part_range(part)
        changes = reader.changes(part)
        counter.add_paths(changes.paths)
        if first >= end:
            continue  # its paths are listed; its messages are after the range
        events = {first + event.position: event for event in changes.events}
        statuses = [entry.status for _, entry in itertools.islice(reader.entries(first), min(last, end) - first)]
        counter.feed(first, statuses, events.get)
    return add_change_times(counter.answer(begin, end), lambda number: reader.entry(number).timestamp_us)


# Value matches (D-38 point 11) ----------------------------------------------
#
# "Show only messages with this value": the messages in which one field (the concrete path
# clicked, ``samples[1].kind``) has one value (as recorded: an enum ``{"name", "value"}``, a
# number, a bool, a string, ``[]``). They are found in the change files, which hold every
# leaf with its array indexes: the value of a field in message N is the value of its last
# change at or before N; a decoding error has no fields (never a match) and is never the
# previous message. The matches are kept as runs of message numbers; a page lists their
# numbers (``/api/value-matches``, as a page of ``/api/rule-hits``).
VALUE_PAGE = HITS_PAGE
# Runs of matches kept (two 8-byte numbers each: 16 MB). Over it the oldest runs are
# forgotten (their count stays): a page below them lists nothing, and the client says it has
# the latest of more messages.
VALUE_RUNS = 1_000_000


def value_choice(query: dict[str, str]) -> tuple[str, Any]:
    """The field (a concrete path, in the change files' form) and the value (JSON text) of a
    ``/api/value-matches`` request; ``QueryError`` for anything else."""
    text = query.get("field", "")
    if not text:
        raise QueryError("value-matches: give field= (a path such as samples[1].kind)")
    path = parse(text)
    if WILDCARD in path:
        raise QueryError(f"value-matches: one field, not [*]: {text}")
    if "value" not in query:
        raise QueryError("value-matches: give value= (the field's value as JSON)")
    try:
        value = json.loads(query["value"])
    except ValueError:
        raise QueryError(f"value-matches: the value is not JSON: {query['value']}") from None
    return format_path(path), value


def same_value(a: Any, b: Any) -> bool:
    """Whether two recorded values are the same: of the same JSON type (``True`` is not ``1``,
    ``1`` is not ``1.0``, as the change files tell a change), and equal; an enum by its name
    and its number."""
    if type(a) is not type(b):
        return False
    if isinstance(a, dict):
        return a.keys() == b.keys() and all(same_value(a[key], b[key]) for key in a)
    if isinstance(a, list):
        return len(a) == len(b) and all(same_value(x, y) for x, y in zip(a, b, strict=True))
    return bool(a == b)


class ValueMatches:
    """The messages in which ``path`` has ``value``, counted in steps (``feed``) as
    ``ChangeCounter``: a session that ended is fed once, a ``LiveSession`` feeds the messages
    indexed since its last request (its ``_Follower``).

    Memory: the runs of matching messages (consecutive message numbers), at most VALUE_RUNS
    (16 bytes each); for each data file its first number and its matches. The counter numbers
    the messages as they come; ``remove_files`` (the oldest data files removed for the disk
    limit) takes their runs and matches away, ``offset`` is the number of the first message left."""

    def __init__(self, path: str, value: Any) -> None:
        self.path, self.value = path, value
        self.equal = False  # whether the field has the value after the last decoded message
        self.starts = array("Q")  # runs of matches: [starts[k], ends[k]) in the counter's numbers
        self.ends = array("Q")
        self.count = 0  # matches (also those of forgotten runs)
        self.forgotten = 0  # numbers below it: their runs are not kept
        self.next = -1  # the next message; -1 before the first
        self.offset = 0
        self.files: OrderedDict[int, list[int]] = OrderedDict()  # data file -> [first number, matches]
        self._file: list[int] | None = None

    def add_paths(self, paths: list[str]) -> None:
        pass  # (the follower gives the path tables; a value needs none)

    def begin_file(self, number: int, start: int) -> None:
        self._file = self.files[number] = [start, 0]

    def feed(self, first: int, statuses: Sequence[Status], event_of: Callable[[int], Any]) -> None:
        """Count messages ``first`` to ``first + len(statuses) - 1`` (the next ones)."""
        path, value, equal = self.path, self.value, self.equal
        starts, ends = self.starts, self.ends
        matched = 0
        for i, status in enumerate(statuses):
            if not status.decoded:
                continue
            number = first + i
            event = event_of(number)
            if event is not None:
                found = event.set.get(path, _MISSING)
                if found is not _MISSING:
                    equal = same_value(found, value)
                elif event.full or path in event.removed:
                    equal = False
            if equal:
                matched += 1
                if ends and ends[-1] == number:
                    ends[-1] = number + 1
                else:
                    starts.append(number)
                    ends.append(number + 1)
        self.equal = equal
        self.count += matched
        if self._file is not None:
            self._file[1] += matched
        if statuses:
            self.next = first + len(statuses)
        if len(starts) > VALUE_RUNS:
            cut = len(starts) - VALUE_RUNS * 3 // 4
            self.forgotten = max(self.forgotten, ends[cut - 1])
            del starts[:cut], ends[:cut]

    def remove_files(self, numbers: Sequence[int]) -> None:
        """Data files removed for the disk limit (the oldest): their runs and matches go."""
        for number in numbers:
            removed = self.files.pop(number, None)
            if removed is not None:
                self.count -= removed[1]
                if removed is self._file:
                    self._file = None
        start = next(iter(self.files.values()))[0] if self.files else max(0, self.next)
        cut = bisect.bisect_right(self.ends, start)  # the runs that end at or before it
        del self.starts[:cut], self.ends[:cut]
        if self.starts and self.starts[0] < start:
            self.starts[0] = start
        self.forgotten = max(self.forgotten, start)
        self.offset = start

    @property
    def messages(self) -> int:
        """The messages counted (of the data files left)."""
        return max(0, self.next - self.offset)

    def page(self, begin: int, end: int | None = None, latest: bool = False) -> dict[str, Any]:
        """The matches from message ``begin`` on (with ``latest`` the latest before ``end``), at
        most VALUE_PAGE, in the session's numbers: ``messages``, ``from`` and ``to`` (every match
        in that range is listed; the next page starts at ``to``, or with ``latest`` ends at
        ``from``), ``count`` and ``messageCount`` (the matches), ``total`` (the messages);
        ``forgotten`` when the matches before that message are not kept (VALUE_RUNS)."""
        offset, total = self.offset, self.messages
        end = total if end is None else max(0, min(end, total))
        begin = max(0, min(begin, end))
        low, high = begin + offset, end + offset
        starts, ends = self.starts, self.ends
        found: list[int] = []
        if latest:
            k = bisect.bisect_left(starts, high) - 1  # the last run that starts below ``high``
            while k >= 0 and ends[k] > low and len(found) < VALUE_PAGE:
                b = min(ends[k], high)
                a = max(starts[k], low, b - (VALUE_PAGE - len(found)))
                found[:0] = range(a, b)
                k -= 1
            covered = {"from": found[0] - offset, "to": end} if len(found) >= VALUE_PAGE else {"from": begin, "to": end}
        else:
            k = bisect.bisect_right(ends, low)  # the first run that ends after ``low``
            while k < len(starts) and starts[k] < high and len(found) < VALUE_PAGE:
                a = max(starts[k], low)
                found.extend(range(a, min(ends[k], high, a + VALUE_PAGE - len(found))))
                k += 1
            covered = {"from": begin, "to": found[-1] + 1 - offset} if len(found) >= VALUE_PAGE else {"from": begin, "to": end}
        answer = {"messages": [n - offset for n in found], **covered, "count": self.count,
                  "messageCount": self.count, "total": total}
        if self.forgotten > offset:
            answer["forgotten"] = self.forgotten - offset
        return answer


_MISSING = object()


def count_values(reader: SessionReader, path: str, value: Any) -> ValueMatches:
    """The matches of ``path`` = ``value`` in every message of a session, from its change
    files (a session that is recorded now is counted on by its ``LiveSession``)."""
    counter = ValueMatches(path, value)
    for part in range(reader.parts):
        first, last = reader.part_range(part)
        counter.begin_file(reader.file_number(part), first)
        changes = reader.changes(part)
        events = {first + event.position: event for event in changes.events}
        statuses = [entry.status for _, entry in itertools.islice(reader.entries(first), last - first)]
        counter.feed(first, statuses, events.get)
    counter.next = max(counter.next, len(reader))
    return counter


def value_page(counter: ValueMatches, query: dict[str, str]) -> dict[str, Any]:
    """A page of ``/api/value-matches`` (``from=``; ``last=1`` and ``to=``) of a counter."""
    begin, _, latest, end = page_range(query)
    return counter.page(begin, end, latest)


_ELEMENT = re.compile(r"\[\d+\]")


def _relative_text(rest: Path_) -> str:
    """A path below the selection: ``value``, ``position.x``, ``[*].value`` or ``""``."""
    text = ""
    for part in rest:
        text += f"[{part}]" if isinstance(part, int) or part == WILDCARD else (
            f".{part}" if text else part)
    return text


def _same_types(before: list[Any] | None, after: list[Any] | None) -> bool:
    if before is None or after is None:
        return before is after
    return all(type(a) is type(b) for a, b in zip(before, after, strict=False))


def _join(path: str, relative: str) -> str:
    if not relative:
        return path
    return path + relative if relative.startswith("[") else f"{path}.{relative}"


def chart_rules(info: dict[str, Any] | None, text: str) -> dict[str, Any] | None:
    """Limits and expected values of the session's rules for a path (``session.json``).

    ``min``, ``max`` and ``expected`` come from the rules without a condition;
    the rules with one (``when``) are listed in ``conditional`` with their
    condition, and are never drawn as limit lines: whether a value broke one
    is known only from the warnings the monitor recorded (D-15).
    """
    selection = parse(text)
    normalized, general = format_path(selection), format_path(generic(selection))
    rules = [rule for rule in (info or {}).get("rules", [])
             if rule.get("field") in (normalized, general)]
    if not rules:
        return None
    limits: dict[str, Any] = {"min": None, "max": None, "expected": []}
    for rule in rules:
        if rule.get("when"):
            limits.setdefault("conditional", []).append({key: rule.get(key) for key in (
                "id", "when", "min", "max", "expected", "never_decreases")})
            continue
        if rule.get("min") is not None:
            limits["min"] = rule["min"] if limits["min"] is None else max(limits["min"], rule["min"])
        if rule.get("max") is not None:
            limits["max"] = rule["max"] if limits["max"] is None else min(limits["max"], rule["max"])
        limits["expected"].extend(rule.get("expected") or [])
    return limits


# The events of Go to: sirr.report.events.


__all__ = [
    "CannotJoin", "ChangeCounter", "add_change_times", "ChartCounter", "QueryError", "RuleHits", "SessionPaths", "chart", "chart_changes",
    "classify", "field_list", "index_bytes", "list_configs", "list_sessions", "message", "rule_hits",
    "session_summary", "source",
]
