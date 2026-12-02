"""Reading a recorded session (format 2) without the program that recorded it.

``SessionReader`` writes nothing but rebuilt change files (derived, see
``changes.py``) of data files no writer has open. Memory stays bounded: index
entries are read from the index files when needed; only frames missing from an
index (the tail of a session that ended without being shut down properly and
was not repaired yet) are found by scanning the data files, and their entries
kept. Messages are decoded from their frames with the session's parser copy.
"""

from __future__ import annotations

import bisect
import json
import os
import struct
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any, BinaryIO

from sirr import winfiles
from sirr.core import DecodeStatus, ProcessingResult, process_packet
from sirr.decoding import KaitaiDecoder, ParserLoadError, TechnicalError, load_parser_class
from sirr.recording.changes import (
    ChangeFile,
    changes_path,
    encode_events,
    is_current,
    iter_states,
    read_changes,
    rebuild_changes,
    resume_encoder,
)
from sirr.recording.encoding import record_for
from sirr.recording.frames import FRAME_SIZE, FrameHeader, read_frame, timestamp_us
from sirr.recording.index import (
    HEADER_SIZE,
    RECORD_SIZE,
    DataScan,
    IndexEntry,
    IndexFormatError,
    Status,
    check_header,
    data_files,
    index_path,
)
from sirr.recording.session import (
    ANOMALIES_SUFFIX,
    DATAGRAMS_DROPPED,
    EVENTS_FILE,
    PARSER_DIRECTORY,
    RECORDS_DROPPED,
    SESSION_FILE,
    parser_hash,
)

WARNING = "warning"
ERROR = "error"
_CHUNK_RECORDS = 4096


class RecordUnavailable(Exception):
    """The data file of a message is gone (removed for the disk limit) or unreadable,
    or the session has no usable parser copy to decode it."""


@dataclass(frozen=True, slots=True)
class Anomaly:
    kind: str  # WARNING, ERROR, DATAGRAMS_DROPPED or RECORDS_DROPPED
    timestamp_us: int
    message: int | None  # message number; None for events without a message
    count: int = 1


@dataclass(slots=True)
class _Part:
    """The messages of one data file: those in its index, then those after it."""

    file_number: int
    data_file: Path
    indexed: int
    tail: list[IndexEntry] = field(default_factory=list)
    anomalies: dict[int, dict[str, Any]] | None = None  # by position, read when needed
    # Anomalies already known (``KnownPart``): for the positions from known_from on.
    known: Callable[[int], dict[str, Any] | None] | None = None
    known_from: int = 0

    @property
    def count(self) -> int:
        return self.indexed + len(self.tail)


@dataclass(frozen=True, slots=True)
class KnownPart:
    """One data file as a follower of a growing session knows it (``sirr.report.live``):
    the messages in its index, the entries of the frames after them, and, for the
    positions from ``anomalies_from`` on, its anomalies (``anomaly(position)``: the stored
    line or None). The anomalies of earlier positions are read from the file."""

    file_number: int
    data_file: Path
    indexed: int
    tail: list[IndexEntry]
    anomaly: Callable[[int], dict[str, Any] | None] | None = None
    anomalies_from: int = 0


class SessionReader:
    def __init__(self, directory: Path, growing: bool = False) -> None:
        """``growing``: the session is recorded now. Its frames not indexed yet are then
        served only up to the first one whose anomaly line is not written yet
        (``readable_tail``): the writer puts a frame on disk before its anomaly line, and a
        message must never be served as a warning or an error without its text. A session
        that ended without being shut down properly is read whole (its lines never come)."""
        parts = [_load_part(number, path) for number, path in data_files(directory)]
        if growing:
            for part in parts:
                if any(entry.status is not Status.DECODED for entry in part.tail):
                    part.anomalies = _read_anomalies(part.data_file)  # after the frames were scanned
                    part.tail = readable_tail(part.tail, part.indexed, part.anomalies.__contains__)
        self._setup(directory, read_json(directory / SESSION_FILE), parts)
        self._events: list[dict[str, Any]] | None = None

    @classmethod
    def known(cls, directory: Path, info: dict[str, Any] | None, parts: list[KnownPart],
              events: list[dict[str, Any]] | None = None, decoder: KaitaiDecoder | None = None) -> SessionReader:
        """A reader of what a follower of a growing session read last (``sirr.report.live``),
        instead of reading the session's files again: its ``session.json``, its data files,
        the anomalies it holds and the lines of ``events.jsonl``. Everything else (index
        entries, frames, change files) is read from the files as by any reader."""
        reader = cls.__new__(cls)
        reader._setup(directory, info, [
            _Part(part.file_number, part.data_file, part.indexed, part.tail, None, part.anomaly,
                  part.anomalies_from) for part in parts])
        reader._events = events
        reader._decoder = decoder
        return reader

    def _setup(self, directory: Path, info: dict[str, Any] | None, parts: list[_Part]) -> None:
        self.directory = directory
        self.info: dict[str, Any] | None = info
        self._parts = parts
        self._starts: list[int] = []
        total = 0
        for part in self._parts:
            self._starts.append(total)
            total += part.count
        self._count = total
        self._decoder: KaitaiDecoder | None = None
        self._parser_hash: str | None = None
        self._kept: dict[Path, BinaryIO] | None = None  # files kept open (keep_files_open)

    def keep_files_open(self) -> None:
        """Keep the index and data files that are read open until ``close_files``, instead of
        opening a file for each message: on Windows each open costs much more than a read
        (a live look reads a few dozen entries and frames, under the LiveSession's lock)."""
        if self._kept is None:
            self._kept = {}

    def close_files(self) -> None:
        kept, self._kept = self._kept, None
        for file in (kept or {}).values():
            try:
                file.close()
            except OSError:
                pass

    @contextmanager
    def _opened(self, path: Path) -> Iterator[BinaryIO]:
        """``path`` opened for reading: one kept open (``keep_files_open``), or a new one closed after."""
        if self._kept is None:
            with path.open("rb") as file:
                yield file
            return
        file = self._kept.get(path)
        if file is None:
            # Unbuffered: a file that grows is read as it is now, never from an older buffer.
            file = self._kept[path] = path.open("rb", buffering=0)
        yield file

    @property
    def ended(self) -> bool:
        """Whether the session was shut down properly (it has an end time)."""
        return bool(self.info and self.info.get("end"))

    def __len__(self) -> int:
        return self._count

    def entry(self, number: int) -> IndexEntry:
        part, position = self._locate(number)
        if position >= part.indexed:
            return part.tail[position - part.indexed]
        try:
            with self._opened(index_path(part.data_file)) as file:
                file.seek(HEADER_SIZE + position * RECORD_SIZE)
                return IndexEntry.unpack(file.read(RECORD_SIZE))
        except (OSError, struct.error) as exc:  # removed for the disk limit meanwhile
            raise RecordUnavailable(f"message {number}: {exc}") from exc

    def previous_decoded(self, number: int, limit: int | None = None) -> int | None:
        """The last message before ``number`` that decoded (with or without warnings).

        Reads the index backwards in chunks, so that a long run of decoding
        errors costs little; None if no earlier message decoded. ``limit``: look at
        the ``limit`` messages before ``number`` at most (None when none of them decoded).
        """
        candidate = min(number, self._count) - 1
        floor = -1 if limit is None else max(-1, number - limit - 1)
        while candidate > floor:
            index = bisect.bisect_right(self._starts, candidate) - 1
            part, start = self._parts[index], self._starts[index]
            position = candidate - start
            low_position = max(0, floor + 1 - start)
            while position >= part.indexed and position >= low_position:
                if part.tail[position - part.indexed].status.decoded:
                    return start + position
                position -= 1
            try:
                with self._opened(index_path(part.data_file)) as file:
                    while position >= low_position:
                        low = max(low_position, position + 1 - _CHUNK_RECORDS)
                        file.seek(HEADER_SIZE + low * RECORD_SIZE)
                        chunk = file.read((position + 1 - low) * RECORD_SIZE)
                        for i in range(position, low - 1, -1):
                            offset = (i - low) * RECORD_SIZE
                            entry = IndexEntry.unpack(chunk[offset:offset + RECORD_SIZE])
                            if entry.status.decoded:
                                return start + i
                        position = low - 1
            except (OSError, struct.error):
                pass  # removed for the disk limit meanwhile: nothing earlier in this part
            candidate = start - 1
        return None

    def entries(self, first: int = 0) -> Iterator[tuple[int, IndexEntry]]:
        """The messages in order, with their numbers; from message ``first`` on (a live view
        asks only for the messages it has not read yet)."""
        for start, part in zip(self._starts, self._parts, strict=True):
            skip = max(0, first - start)
            if skip >= part.indexed + len(part.tail):
                continue
            number = start + skip
            if part.indexed > skip:
                try:
                    file = index_path(part.data_file).open("rb")
                except FileNotFoundError:  # removed meanwhile
                    continue
                with file:
                    file.seek(HEADER_SIZE + skip * RECORD_SIZE)
                    remaining = part.indexed - skip
                    while remaining:
                        chunk = file.read(min(remaining, _CHUNK_RECORDS) * RECORD_SIZE)
                        if not chunk:
                            break
                        for offset in range(0, len(chunk) - RECORD_SIZE + 1, RECORD_SIZE):
                            yield number, IndexEntry.unpack(chunk[offset:offset + RECORD_SIZE])
                            number += 1
                        remaining -= len(chunk) // RECORD_SIZE
            for entry in part.tail[max(0, skip - part.indexed):]:
                yield number, entry
                number += 1

    def frame(self, number: int) -> tuple[FrameHeader, bytes]:
        """The frame header and payload of a message, as received."""
        entry = self.entry(number)
        part, _ = self._locate(number)
        try:
            with self._opened(part.data_file) as file:
                return read_frame(file, entry.offset)
        except (OSError, ValueError) as exc:
            raise RecordUnavailable(f"message {number}: {exc}") from exc

    def header(self, number: int) -> FrameHeader:
        """The frame header of a message alone (its source and time), without its payload."""
        entry = self.entry(number)
        part, _ = self._locate(number)
        try:
            with self._opened(part.data_file) as file:
                file.seek(entry.offset)
                found = FrameHeader.unpack(file.read(FRAME_SIZE))
        except OSError as exc:
            raise RecordUnavailable(f"message {number}: {exc}") from exc
        if found is None:
            raise RecordUnavailable(f"message {number}: no frame at offset {entry.offset}")
        return found

    def anomaly(self, number: int) -> dict[str, Any] | None:
        """The recorded warnings or decoding error of a message (``{"warnings"}``/``{"error"}``)."""
        part, position = self._locate(number)
        if part.known is not None and position >= part.known_from:
            return part.known(position)
        if part.anomalies is None:
            part.anomalies = _read_anomalies(part.data_file)
        return part.anomalies.get(position)

    @property
    def decoder(self) -> KaitaiDecoder:
        """A decoder with the session's parser copy; ``RecordUnavailable`` if it has none."""
        if self._decoder is None:
            copy = self.directory / PARSER_DIRECTORY
            name = (self.info or {}).get("parser_copy", {}).get("file")
            module = copy / name if name else None
            if module is None or not module.is_file():
                candidates = sorted(copy.glob("*.py")) if copy.is_dir() else []
                module = candidates[0] if len(candidates) == 1 else None
            if module is None:
                raise RecordUnavailable(f"{self.directory} has no parser copy to decode it")
            try:
                parser = load_parser_class(module, (self.info or {}).get("parser_class"))
            except ParserLoadError as exc:
                raise RecordUnavailable(str(exc)) from exc
            self._decoder = KaitaiDecoder(parser, whole=bool((self.info or {}).get("whole_datagram")))
        return self._decoder

    def record(self, number: int) -> dict[str, Any]:
        """A message decoded from its frame, in the shape of an exported JSONL record.

        Warnings come from the recording (the rules in effect then); the fields
        and any decoding error from decoding the frame with the parser copy.
        """
        header, payload = self.frame(number)
        try:
            decoder = self.decoder
        except RecordUnavailable:
            # A session without a parser, such as the unmatched datagrams of a port:
            # the raw bytes and the error recorded with them.
            stored = (self.anomaly(number) or {}).get("error")
            if not isinstance(stored, dict) or self.info is None or self.info.get("parser_module"):
                raise
            error = TechnicalError(str(stored.get("kind", "")), str(stored.get("message", "")),
                                   stored.get("offset"), stored.get("schema_path"),
                                   stored.get("field_path"))
            return record_for(ProcessingResult(header.packet(payload), DecodeStatus.ERROR,
                                               technical_error=error))
        result = process_packet(header.packet(payload), decoder)
        record = record_for(result)
        if result.decode_status is not DecodeStatus.DECODED and header.status is Status.UNMATCHED:
            # Recorded as a message of another type: it failed an ID check of the schema (D-17).
            # What was read before it is no field of this protocol.
            record["decode_status"] = DecodeStatus.UNMATCHED.value
            record.pop("partial_fields", None)
            record.pop("root_type", None)
        if result.decode_status is DecodeStatus.DECODED:
            stored = self.anomaly(number) or {}
            record["warnings"] = list(stored.get("warnings", []))
        return record

    def fields(self, number: int) -> dict[str, Any] | None:
        """The decoded fields of a message; None if decoding failed."""
        record = self.record(number)
        return record.get("fields")

    @property
    def parts(self) -> int:
        """The number of data files."""
        return len(self._parts)

    def file_number(self, part: int) -> int:
        """The number of data file ``part`` (0-based): 1 for ``0001.raw``."""
        return self._parts[part].file_number

    def data_file(self, part: int) -> Path:
        """The path of data file ``part`` (0-based)."""
        return self._parts[part].data_file

    def indexed(self, part: int) -> int:
        """The messages of data file ``part`` (0-based) in its index (the frames after them,
        not indexed yet, are left out)."""
        return self._parts[part].indexed

    def part_range(self, part: int) -> tuple[int, int]:
        """The message numbers of data file ``part`` (0-based): ``range(*part_range)``."""
        start = self._starts[part]
        return start, start + self._parts[part].count

    def changes(self, part: int, writable: bool | None = None) -> ChangeFile:
        """The change file of data file ``part``, complete for all its messages.

        A missing change file, one made with another parser, or one cut short is
        completed by decoding the missing messages; it is rewritten on disk when
        no writer can have it open (the session ended, or it is not the last
        data file), otherwise only completed in memory.
        """
        info = self._parts[part]
        path = changes_path(info.data_file)
        expected = self._current_parser_hash()
        found = read_changes(path)
        if is_current(found, expected, info.count):
            assert found is not None
            return found
        start, _ = self.part_range(part)
        if writable is None:
            writable = self.ended or part < len(self._parts) - 1
        usable = (found is not None and found.header is not None
                  and found.header.get("parser") == expected)
        if usable and not writable:
            assert found is not None
            return self._complete_in_memory(found, part, start)
        if writable:
            try:
                rebuild_changes(path, info.file_number, expected,
                                ((position, self._fields_or_none(start + position))
                                 for position in range(info.count)))
                rebuilt = read_changes(path)
                if rebuilt is not None:
                    return rebuilt
            except OSError:
                pass  # read-only or in use: complete in memory
        empty = ChangeFile({"parser": expected}, [], [], 0)
        return self._complete_in_memory(empty, part, start)

    def _complete_in_memory(self, found: ChangeFile, part: int, start: int) -> ChangeFile:
        state: dict[str, Any] | None = None
        for _, state, _ in iter_states(found):
            pass
        encoder = resume_encoder(self._parts[part].file_number,
                                 found.header.get("parser", "") if found.header else "", found.paths, state)
        events = list(found.events)
        paths = list(found.paths)
        count = self._parts[part].count
        events.extend(encode_events(encoder, paths, ((position, self.fields_or_none(start + position))
                                                     for position in range(found.covered, count))))
        return ChangeFile(found.header, events, paths, count)

    def fields_or_none(self, number: int) -> dict[str, Any] | None:
        """The decoded fields of a message; None if it did not decode or cannot be decoded now."""
        return self._fields_or_none(number)

    def _fields_or_none(self, number: int) -> dict[str, Any] | None:
        if not self.entry(number).status.decoded:
            return None
        try:
            return self.fields(number)
        except RecordUnavailable:
            return None

    def decoded_fields(self, number: int) -> dict[str, Any] | None:
        """The decoded fields of a message without its recorded warnings (its anomaly file is
        not read); None if it did not decode or cannot be decoded now."""
        if not self.entry(number).status.decoded:
            return None
        try:
            header, payload = self.frame(number)
            result = process_packet(header.packet(payload), self.decoder)
        except RecordUnavailable:
            return None
        return record_for(result).get("fields") if result.decode_status is DecodeStatus.DECODED else None

    @property
    def loaded_decoder(self) -> KaitaiDecoder | None:
        """The decoder if one was loaded (``decoder``), so that it can be given to the next
        reader of the same session; None otherwise."""
        return self._decoder

    def change_parser_hash(self) -> str:
        """The parser hash of a current change file of this session (``is_current``)."""
        return self._current_parser_hash()

    def _current_parser_hash(self) -> str:
        if self._parser_hash is None:
            recorded = (self.info or {}).get("parser_copy", {}).get("hash")
            self._parser_hash = recorded or parser_hash(self.directory)
        return self._parser_hash

    def events(self) -> list[dict[str, Any]]:
        """Events without a message (dropped datagrams and records), in order."""
        if self._events is not None:
            return list(self._events)
        return read_json_lines(self.directory / EVENTS_FILE)

    def anomalies(self) -> list[Anomaly]:
        """Rule warnings, decoding errors and dropped datagrams or records, in time order."""
        found = [
            Anomaly(WARNING if entry.status is Status.WARNING else ERROR, entry.timestamp_us, number)
            for number, entry in self.entries()
            if entry.status is Status.WARNING or entry.status is Status.ERROR  # not UNMATCHED (D-17)
        ]
        for event in self.events():
            kind = event.get("event")
            if kind in (DATAGRAMS_DROPPED, RECORDS_DROPPED):
                timestamp = _timestamp_us(event.get("timestamp"))
                if timestamp is not None:
                    found.append(Anomaly(kind, timestamp, None, int(event.get("count", 1))))
        found.sort(key=lambda anomaly: anomaly.timestamp_us)  # stable: messages first
        return found

    def _locate(self, number: int) -> tuple[_Part, int]:
        if not 0 <= number < self._count:
            raise IndexError(f"message {number} of {self._count}")
        index = bisect.bisect_right(self._starts, number) - 1
        return self._parts[index], number - self._starts[index]


def _load_part(number: int, data_file: Path) -> _Part:
    """Count the indexed records of a data file and read the records after them."""
    last: IndexEntry | None = None
    indexed = 0
    try:
        with index_path(data_file).open("rb") as file:
            check_header(file.read(HEADER_SIZE))
            size = file.seek(0, 2)
            indexed = (size - HEADER_SIZE) // RECORD_SIZE
            if indexed:
                file.seek(HEADER_SIZE + (indexed - 1) * RECORD_SIZE)
                last = IndexEntry.unpack(file.read(RECORD_SIZE))
    except (FileNotFoundError, IndexFormatError):
        indexed, last = 0, None
    return _Part(number, data_file, indexed, unindexed_entries(data_file, number, last))


def _read_anomalies(data_file: Path) -> dict[int, dict[str, Any]]:
    """The anomaly lines of a data file, by position."""
    found: dict[int, dict[str, Any]] = {}
    name = data_file.name.removesuffix(".raw") + ANOMALIES_SUFFIX
    for line in read_json_lines(data_file.with_name(name)):
        if isinstance(line.get("i"), int):
            found[line["i"]] = line
    return found


def readable_tail(tail: list[IndexEntry], indexed: int, has_line: Callable[[int], bool]) -> list[IndexEntry]:
    """The entries of the frames not indexed yet of a data file that is written now, up to
    the first one that needs an anomaly line (any status but DECODED) whose line is not
    written yet. The writer puts frames on disk first, then their anomaly lines, then
    their index entries (``SessionWriter._sync``): a frame read before its line would be a
    WARNING without its text. It is served with the next read. ``indexed``: the position
    of the first entry; ``has_line(position)``: whether its line was read (after the frames)."""
    for k, entry in enumerate(tail):
        if entry.status is not Status.DECODED and not has_line(indexed + k):
            return tail[:k]
    return tail


def unindexed_entries(data_file: Path, file_number: int, last: IndexEntry | None) -> list[IndexEntry]:
    """The entries of the frames of a data file after ``last``, its last index entry (None:
    an empty index): frames already on disk whose entries are not written yet."""
    try:
        complete = last is not None and last.end >= data_file.stat().st_size
    except FileNotFoundError:
        complete = True
    return [] if complete else list(DataScan(data_file, file_number, last))


class GrowingFile:
    """A file that only grows, read from where the last read stopped.

    ``lines`` gives the complete lines that are new; ``read`` the new bytes up to a limit
    (whole records). A file that was replaced by another one, that became shorter or that
    is gone is not the file read before: ``Restarted`` is raised, and the next read starts
    again at its start.
    """

    class Restarted(Exception):
        """The file is not the one read before."""

    def __init__(self, path: Path, offset: int = 0) -> None:
        self.path = path
        self.offset = offset
        self.bytes_read = 0  # all bytes read so far (for tests: a read reads only what is new)
        self._identity: tuple[int, int] | None = None

    def _new_bytes(self) -> bytes:
        try:
            file = self.path.open("rb")
        except FileNotFoundError:
            if self._identity is not None:  # it was there before
                self._restart()
            return b""
        with file:
            status = os.fstat(file.fileno())
            identity = (status.st_dev, status.st_ino)
            if self._identity is None:
                self._identity = identity
            elif identity != self._identity or status.st_size < self.offset:
                self._restart()
            file.seek(self.offset)
            data = file.read()
        self.bytes_read += len(data)
        return data

    def _restart(self) -> None:
        self.offset = 0
        self._identity = None
        raise GrowingFile.Restarted(str(self.path))

    def read(self, whole: Callable[[bytes], int]) -> bytes:
        """The new bytes up to ``whole(new bytes)``; the next read starts after them."""
        data = self._new_bytes()
        size = whole(data)
        self.offset += size
        return data[:size]

    def lines(self) -> list[bytes]:
        """The complete lines written since the last read, without their line ends."""
        data = self.read(lambda new: new.rfind(b"\n") + 1)
        return data.split(b"\n")[:-1]


class IndexFollower:
    """The entries of an index file that grows, read from where the last read stopped, as
    ``SessionReader`` counts them: none while the header is incomplete or not an index's,
    then each whole record. ``GrowingFile.Restarted`` when the file is not the one read
    before."""

    def __init__(self, data_file: Path) -> None:
        self.file = GrowingFile(index_path(data_file))
        self.count = 0
        self.last: IndexEntry | None = None

    def read(self) -> list[IndexEntry]:
        """The entries written since the last read."""
        start = HEADER_SIZE if self.file.offset == 0 else 0
        data = self.file.read(lambda new: self._whole(new, start))
        entries = [IndexEntry.unpack(data[offset:offset + RECORD_SIZE])
                   for offset in range(start, len(data), RECORD_SIZE)]
        if entries:
            self.count += len(entries)
            self.last = entries[-1]
        return entries

    @staticmethod
    def _whole(data: bytes, start: int) -> int:
        if start:  # the header first: without a valid one nothing is read
            try:
                check_header(data[:HEADER_SIZE])
            except IndexFormatError:
                return 0
        return start + (len(data) - start) // RECORD_SIZE * RECORD_SIZE


def read_json(path: Path) -> dict[str, Any] | None:
    """A JSON object file (``session.json``, a running file); None when it cannot be read
    now. On Windows the file cannot be opened for a moment while its writer replaces it
    (the writer rewrites ``session.json`` every few seconds): it is read again a few times."""
    try:
        value = json.loads(winfiles.read_text(path))
    except (OSError, ValueError):
        return None
    return value if isinstance(value, dict) else None


def read_json_lines(path: Path) -> list[dict[str, Any]]:
    """The complete, valid JSON object lines of a file; nothing if it is missing."""
    try:
        data = path.read_bytes()
    except FileNotFoundError:
        return []
    values = []
    for line in data.split(b"\n")[:-1]:  # the last piece is incomplete or empty
        try:
            value = json.loads(line)
        except ValueError:
            continue
        if isinstance(value, dict):
            values.append(value)
    return values


def _timestamp_us(text: object) -> int | None:
    try:
        return timestamp_us(datetime.fromisoformat(str(text)))
    except ValueError:
        return None
