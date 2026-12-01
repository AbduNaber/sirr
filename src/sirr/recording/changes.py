"""Change files ``NNNN.changes.jsonl``: the decoded fields of every message as differences.

Derived from the data file (see docs/RECORDING_FORMAT.md). Fields are flattened
to leaf paths with concrete array indexes (``samples[2].value``); an empty
array is a leaf whose value is ``[]``. Paths are numbered in a table that grows
with ``{"paths": [...]}`` lines; a message's line names changed paths by
number::

    {"format": 1, "parser": "<sha256>", "file": 1}
    {"paths": ["header.sequence", "status.mode", ...]}
    {"i": 0, "full": [[0, 1], [1, {"name": "idle", "value": 0}], ...]}
    {"i": 1, "set": [[0, 2]]}
    {"i": 7, "set": [[0, 8]], "del": [5]}
    {"to": 8}

``{"to": n}`` (after every written batch) says that the messages before
position ``n`` are all accounted for, so a reader can tell a complete file from
one cut short by a crash. Each file starts with the full fields of its first decoded message, so it can
be read without the files before it. Messages that failed to decode have no
line and are never the previous message; a decoded message without a line had
no change.
"""

from __future__ import annotations

import json
import os
import tempfile
from collections.abc import Iterable, Iterator
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from sirr import winfiles
from sirr.recording.session import CHANGES_SUFFIX

CHANGES_FORMAT = 1
Leaves = dict[str, Any]


def flatten(fields: dict[str, Any]) -> Leaves:
    """The leaves of a decoded record's ``fields`` object, by concrete path."""
    out: Leaves = {}
    _flatten(fields, "", out)
    return out


def _is_enum(value: Any) -> bool:
    return isinstance(value, dict) and len(value) == 2 and "name" in value and "value" in value


def _flatten(value: Any, path: str, out: Leaves) -> None:
    if isinstance(value, dict) and not _is_enum(value):
        for key, inner in value.items():
            if key != "_raw":
                _flatten(inner, f"{path}.{key}" if path else key, out)
    elif isinstance(value, list) and value:
        for index, item in enumerate(value):
            _flatten(item, f"{path}[{index}]", out)
    else:
        out[path] = value


def changes_path(data_file: Path) -> Path:
    return data_file.with_name(data_file.name.removesuffix(".raw") + CHANGES_SUFFIX)


@dataclass(slots=True)
class ChangeEncoder:
    """Turns the leaves of successive decoded messages into change file lines.

    One encoder per data file; ``previous`` carries the leaves of the last
    decoded message across files, so the first line of a new file is full.
    """

    file_number: int
    parser_hash: str
    previous: Leaves | None = None
    numbers: dict[str, int] = field(default_factory=dict)
    started: bool = False

    def header(self) -> bytes:
        return _line({"format": CHANGES_FORMAT, "parser": self.parser_hash, "file": self.file_number})

    def encode(self, position: int, leaves: Leaves) -> bytes:
        """The lines for the decoded message at ``position`` of this file (maybe none).

        Raises ``TypeError``/``ValueError`` for a value JSON cannot hold, leaving
        the encoder as it was.
        """
        new = [path for path in leaves if path not in self.numbers]
        for path in new:
            self.numbers[path] = len(self.numbers)
        try:
            out = _line({"paths": new}) if new else b""
            if not self.started:
                out += _line({"i": position, "full": [[self.numbers[p], v] for p, v in leaves.items()]})
            else:
                previous = self.previous or {}
                changed = [[self.numbers[p], v] for p, v in leaves.items()
                           if p not in previous or previous[p] != v
                           or type(previous[p]) is not type(v)]
                removed = [self.numbers[p] for p in previous if p not in leaves and p in self.numbers]
                if changed or removed:
                    line: dict[str, Any] = {"i": position, "set": changed}
                    if removed:
                        line["del"] = removed
                    out += _line(line)
        except (TypeError, ValueError):
            for path in new:
                del self.numbers[path]
            raise
        self.started = True
        self.previous = leaves
        return out


def covered_line(count: int) -> bytes:
    return _line({"to": count})


def _line(value: dict[str, Any]) -> bytes:
    return (json.dumps(value, ensure_ascii=False, separators=(",", ":"), allow_nan=False)
            + "\n").encode("utf-8")


@dataclass(frozen=True, slots=True)
class ChangeEvent:
    """One decoded message with changes: its position in the data file, what was set or removed."""

    position: int
    set: Leaves
    removed: tuple[str, ...]
    full: bool


@dataclass(slots=True)
class ChangeFile:
    """A read change file: its header and its events, in order."""

    header: dict[str, Any] | None
    events: list[ChangeEvent]
    paths: list[str]
    covered: int  # messages accounted for (positions below it)


@dataclass(slots=True)
class ChangeReader:
    """Reads the lines of one change file in order, also a few at a time (a file that grows).

    ``header``, ``paths`` and ``covered`` are what the lines read so far say. A line
    that is not a change line ends the reading: the lines after it are not read
    (``stopped``), also when they come later.
    """

    header: dict[str, Any] | None = None
    paths: list[str] = field(default_factory=list)
    covered: int = 0  # messages accounted for (positions below it)
    stopped: bool = False

    def read(self, lines: list[bytes]) -> Iterator[ChangeEvent]:
        """The events of complete ``lines`` (without their line ends), in order."""
        paths = self.paths
        for line in lines:
            if self.stopped:
                return
            try:
                value = json.loads(line)
            except ValueError:
                self.stopped = True
                return
            if not isinstance(value, dict):
                self.stopped = True
                return
            if "format" in value:
                self.header = value
            elif "to" in value:
                self.covered = int(value["to"])
            elif "paths" in value:
                paths.extend(value["paths"])
            elif "i" in value:
                full = "full" in value
                pairs = value["full"] if full else value.get("set", [])
                yield ChangeEvent(int(value["i"]), {paths[n]: v for n, v in pairs},
                                  tuple(paths[n] for n in value.get("del", ())), full)


def read_changes(path: Path) -> ChangeFile | None:
    """The complete lines of a change file; None if it is missing. On Windows it cannot be
    opened for a moment while another viewer request replaces it (``rebuild_changes``): it is
    read again a few times, and None when it stays refused (it is made again then)."""
    try:
        data = winfiles.read_bytes(path)
    except FileNotFoundError:
        return None
    except PermissionError:
        if not winfiles.WINDOWS:
            raise
        return None
    reader = ChangeReader()
    events = list(reader.read(data.split(b"\n")[:-1]))  # the last piece is incomplete or empty
    return ChangeFile(reader.header, events, reader.paths, reader.covered)


def resume_encoder(file_number: int, parser_hash: str, paths: list[str],
                   state: Leaves | None) -> ChangeEncoder:
    """An encoder that goes on after the last event of a change file: ``state`` holds the
    leaves after that event (None when the file has no event: the next decoded message is
    then written in full), ``paths`` the file's path table."""
    encoder = ChangeEncoder(file_number, parser_hash)
    if state is not None:
        encoder.started = True
        encoder.previous = state
        encoder.numbers = {path: n for n, path in enumerate(paths)}
    return encoder


def encode_events(encoder: ChangeEncoder, paths: list[str],
                  decoded: Iterable[tuple[int, dict[str, Any] | None]]) -> Iterator[ChangeEvent]:
    """The events of the messages ``(position, fields or None)`` that a change file does not
    hold yet, as the writer would write them; new paths are added to ``paths``."""
    known = set(paths)
    for position, fields in decoded:
        if fields is None:
            continue
        leaves = flatten(fields)
        previous = encoder.previous
        full = not encoder.started
        encoder.encode(position, leaves)
        for path in leaves:
            if path not in known:
                known.add(path)
                paths.append(path)
        if full:
            yield ChangeEvent(position, dict(leaves), (), True)
        else:
            prior = previous or {}
            changed = {p: v for p, v in leaves.items()
                       if p not in prior or prior[p] != v or type(prior[p]) is not type(v)}
            removed = tuple(p for p in prior if p not in leaves)
            if changed or removed:
                yield ChangeEvent(position, changed, removed, False)


def iter_states(changes: ChangeFile) -> Iterator[tuple[int, Leaves, ChangeEvent]]:
    """The leaves after each event, with the event (a fresh dict is not made per event)."""
    state: Leaves = {}
    for event in changes.events:
        if event.full:
            state = dict(event.set)
        else:
            for path in event.removed:
                state.pop(path, None)
            state.update(event.set)
        yield event.position, state, event


def rebuild_changes(
    change_file: Path,
    file_number: int,
    parser_hash: str,
    decoded: Iterator[tuple[int, dict[str, Any] | None]],
    previous: Leaves | None = None,
) -> Leaves | None:
    """Write a change file from ``(position, fields)`` of a data file's messages.

    ``fields`` is None for a message that failed to decode. Written to a
    temporary name and renamed, so readers never see a part. Returns the
    leaves of the last decoded message.
    """
    encoder = ChangeEncoder(file_number, parser_hash, previous=previous)
    # A name of its own: two viewer requests may rebuild the same file at the same time.
    fd, name = tempfile.mkstemp(dir=change_file.parent, prefix=change_file.name + ".",
                                suffix=".tmp")
    temporary = Path(name)
    count = 0
    try:
        with os.fdopen(fd, "wb") as out:
            out.write(encoder.header())
            for position, fields in decoded:
                if fields is not None:
                    out.write(encoder.encode(position, flatten(fields)))
                count = position + 1
            out.write(covered_line(count))
        winfiles.replace(temporary, change_file)  # Windows: another request may be reading it
    except BaseException:
        temporary.unlink(missing_ok=True)
        raise
    return encoder.previous


def is_current(changes: ChangeFile | None, parser_hash: str, messages: int) -> bool:
    """Whether a change file was made with this parser and covers all ``messages``."""
    return (changes is not None and changes.header is not None
            and changes.header.get("format") == CHANGES_FORMAT
            and changes.header.get("parser") == parser_hash
            and changes.covered >= messages)
