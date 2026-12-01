"""Durable recording of sessions (format 2, docs/RECORDING_FORMAT.md) on a writer thread."""

from __future__ import annotations

import json
import os
import queue
import sys
import threading
import time
from collections.abc import Callable
from datetime import datetime
from pathlib import Path
from typing import Any, BinaryIO

from sirr import __version__
from sirr.core import ProcessingResult, QueueMarker, ReceiverCounts
from sirr.recording.changes import ChangeEncoder, changes_path, covered_line, flatten
from sirr.recording.encoding import error_json, to_json_value, warning_json
from sirr.recording.frames import Status, encode_frame, status_of, timestamp_us
from sirr.recording.index import HEADER_SIZE, RECORD_SIZE, IndexEntry, header, index_path
from sirr.recording.repair import needs_repair, repair_session
from sirr.recording.session import (
    ANOMALIES_SUFFIX,
    DATA_FILE,
    EVENTS_FILE,
    RECORDS_DROPPED,
    SESSION_FORMAT_VERSION,
    ConfigDirectoryLock,
    ParserSnapshot,
    copy_parser,
    create_session_directory,
    data_file_name,
    data_trash_sessions,
    is_session_directory,
    read_parser,
    session_order,
    trashed_sessions,
    write_session_file,
)

_STOP = object()


class SessionSwitch(QueueMarker):
    """Ends the current session and starts the next one where it passes the queues.

    Records queued before it go to the ending session, those after it to the
    next. ``receiver_counts`` (the receiver's counters where it was queued among
    the datagrams) and ``counters`` (the program's counters of the ending
    session) are set by whoever queues it; ``done`` is set once the next session
    has started, with ``ended`` naming the ended one (None if no new session
    could be created; recording then goes on in the current one).
    """

    def __init__(self) -> None:
        self.done = threading.Event()
        self.ended: Path | None = None
        self.receiver_counts: ReceiverCounts | None = None
        self.counters: dict[str, int] | None = None
        # Records dropped before the switch was queued to the writer: the ending session's.
        self.recording_dropped = 0
        # The ended session held nothing (no datagram, no event) and was removed.
        self.ended_empty = False
# Room counted per frame for the change file's coverage line written after each batch.
_COVERED_LINE_BYTES = 16
# Upper bound of records written between two disk synchronizations.
_MAX_BATCH = 512
# Longest wait of the writer thread for records; also how often events are flushed.
_TICK_SECONDS = 0.5
# On Windows a file cannot be removed while another program, such as a virus scanner
# or anything reading its size, has it open; such locks are usually brief.
_REMOVE_ATTEMPTS = 5
_REMOVE_RETRY_SECONDS = 0.02


def _ignore(*_: object) -> None:
    pass


def _remove_empty_entry(session: Path) -> None:
    """After a session of the data folder's trash was removed: its ``recordings/<run>``,
    ``recordings`` and ``<time>-<run>-<session>`` folders, each only when it is empty."""
    for folder in (session.parent, session.parent.parent, session.parent.parent.parent):
        try:
            folder.rmdir()
        except OSError:  # not empty (or a file still open on Windows): it stays
            return


def _no_description() -> dict[str, Any]:
    return {}


def _now() -> datetime:
    return datetime.now().astimezone()


class SessionWriter:
    """Records one session: one frame per submitted result, without blocking callers.

    ``start`` takes the lock of ``config_directory`` (the run's folder; ``SessionLockedError`` if
    another program holds it) and creates the session directory in it: groups of
    ``NNNN.raw`` (the datagrams), ``NNNN.idx`` (where each frame is, see
    ``index.py``; an entry is written only after its frame is on disk),
    ``NNNN.anomalies.jsonl`` (rule warnings and decoding errors) and
    ``NNNN.changes.jsonl`` (the decoded fields as changes, see ``changes.py``);
    ``parser/``, a copy of the parser (``parser_module``) so that the session
    can be decoded later; ``events.jsonl`` for events without a message
    (dropped datagrams and records) and ``session.json``, which describes the
    session (``describe`` supplies the configuration, parser and counters). It is
    rewritten every ``session_update_seconds`` and when the session ends; until
    then its ``end`` is null, so a session without an end was not stopped properly.

    ``submit`` never waits: when the bounded queue is full, the record is
    dropped, reported through ``on_drop`` and noted as an event.

    Records are written in batches. A batch is synchronized to the storage
    device (fsync, and F_FULLFSYNC on macOS) before its records are reported
    through ``on_written``, so a reported record survives a crash or power
    loss. Failures are reported through ``on_error`` with the number of
    records lost; recording continues in a new file.

    Data files are rotated before a frame would make them exceed
    ``max_file_bytes`` and are never overwritten; a group is removed as a whole. With ``max_total_bytes``, the
    sessions of this config directory together stay within the limit, its sessions in the
    trash counted too: first its sessions in ``data_trash`` (the data folder's ``.trash``,
    D-39) go, oldest first, each with its ``<time>-<run>-<session>`` folder; then those in the
    config directory's own ``.trash`` (of older versions); then the oldest whole
    sessions; the current session never, but
    when it alone exceeds the limit, its own oldest data files are (their number
    is ``data_files_removed`` in ``session.json``). Removals are reported through ``on_removed``. Other
    config directories, other runs' sessions in the trash and files of earlier versions are
    never touched.
    """

    def __init__(
        self,
        config_directory: Path,
        max_file_bytes: int,
        queue_capacity: int,
        *,
        max_total_bytes: int = 0,
        data_trash: Path | None = None,
        holder: str = "",
        describe: Callable[[], dict[str, Any]] = _no_description,
        parser_module: Path | ParserSnapshot | None = None,
        session_update_seconds: float = 10.0,
        on_written: Callable[[Path, int], None] = _ignore,
        on_drop: Callable[[ProcessingResult], None] = _ignore,
        on_error: Callable[[Exception, int], None] = _ignore,
        on_removed: Callable[[Path], None] = _ignore,
        on_session: Callable[[Path], None] = _ignore,
        clock: Callable[[], datetime] = _now,
    ) -> None:
        self._config_directory = config_directory
        self._max_file_bytes = max_file_bytes
        self._max_total_bytes = max_total_bytes
        self._data_trash = data_trash
        self._holder = holder
        self._describe = describe
        # Read now: a later session gets the parser that decodes, even if its files change.
        self._parser_module = (read_parser(parser_module) if isinstance(parser_module, Path)
                               else parser_module)
        self._parser: dict[str, str] = {}  # file name and hash of the session's parser copy
        self._session_update_seconds = session_update_seconds
        self._records: queue.Queue[object] = queue.Queue(maxsize=queue_capacity)
        self._on_written = on_written
        self._on_drop = on_drop
        self._on_error = on_error
        self._on_removed = on_removed
        self._on_session = on_session  # a switch: what is reported from now on is the new session's
        self._clock = clock
        self._lock = ConfigDirectoryLock(config_directory)
        self._session: Path | None = None
        self._start: datetime | None = None
        self._next_session_update = 0.0
        self._file_index = 0
        self._file: BinaryIO | None = None
        self._file_path: Path | None = None
        self._file_size = 0
        self._events: BinaryIO | None = None
        self._index: BinaryIO | None = None
        self._anomalies: BinaryIO | None = None
        self._changes: BinaryIO | None = None
        self._encoder: ChangeEncoder | None = None
        self._previous_leaves: dict[str, Any] | None = None
        self._position = 0  # of the next frame in the current data file
        # Bytes of the current group (data file, index, anomalies, changes), written or
        # pending; rotation keeps it within max_file_bytes. _group_base: its empty size.
        self._group_size = self._group_base = 0
        # Anomaly and change lines of frames written but not yet synchronized.
        self._pending_anomalies: list[bytes] = []
        self._pending_changes: list[bytes] = []
        # Entries of records written to the current file but not yet synchronized.
        self._pending_index: list[IndexEntry] = []
        # Events noted by other threads, per kind: [count, first, last] timestamps.
        self._pending_events: dict[str, list[Any]] = {}
        self._events_lock = threading.Lock()
        # The file closed last and its size: on Windows, its size read from the directory
        # right after closing it can still be the old one.
        self._closed: tuple[Path, int] | None = None
        # Files and directories removed that are still listed: on Windows, a file removed
        # while another program has it open stays in the directory until that program
        # closes it.
        self._removed: set[Path] = set()
        # Oldest data files of this session removed because it alone exceeded the limit.
        self._removed_data_files = 0
        self._recovered: list[Path] = []
        # Recording counters of the current session, which override those of
        # ``describe``: a record of the ending session may be written after the
        # program has started counting the next one.
        self._recorded = self._recording_failed = self._recording_dropped = 0
        # Records whose warning or error lines could not be written to the anomaly file:
        # their frames are recorded (and their status), the details are not.
        self._anomalies_failed = 0
        self._events_written = False  # events.jsonl of the current session has a line
        self._session_removed = False  # the last session had nothing in it and was removed
        self._unsynced = 0  # records written to the current file but not yet synchronized
        self._thread: threading.Thread | None = None

    @property
    def session_directory(self) -> Path | None:
        return self._session

    @property
    def current_file(self) -> Path | None:
        return self._file_path

    def start(self) -> None:
        """Lock the config directory and create the session. Raises ``OSError`` on failure."""
        if self._thread is not None:
            raise RuntimeError("writer already started")
        self._config_directory.mkdir(parents=True, exist_ok=True)
        self._lock.acquire(self._holder)
        try:
            self._repair_unfinished_sessions()
            self._start = self._clock()
            self._session = create_session_directory(self._config_directory, self._start)
            _sync_directory(self._config_directory)
            self._copy_parser()
            self._events = (self._session / EVENTS_FILE).open("xb")
            self._write_session_file(end=None)
            self._open_next_file()
        except BaseException:
            self._close_files()
            self._lock.release()
            raise
        self._thread = threading.Thread(target=self._run, name="session-writer", daemon=True)
        self._thread.start()

    def _copy_parser(self) -> None:
        assert self._session is not None
        self._parser = {}
        if self._parser_module is not None:
            name, digest = copy_parser(self._parser_module, self._session)
            self._parser = {"file": name, "hash": digest}

    @property
    def session_removed(self) -> bool:
        """Whether the session ended last held nothing (no datagram, no event) and was removed."""
        return self._session_removed

    def _is_empty(self, counters: dict[str, int] | None) -> bool:
        """Nothing received, recorded, lost or noted in the current session."""
        received = int((counters or {}).get("received", 0))
        with self._events_lock:
            dropped = self._recording_dropped
        return (received == 0 and self._recorded == 0 and self._recording_failed == 0
                and dropped == 0 and not self._events_written and not self._pending_events)

    @property
    def recovered_sessions(self) -> list[Path]:
        """Sessions of this config that had ended improperly and were repaired at start."""
        return list(self._recovered)

    def _repair_unfinished_sessions(self) -> None:
        """Repair sessions that ended improperly; holding the lock, none of them is running."""
        sessions = sorted(
            (path for path in self._config_directory.iterdir() if is_session_directory(path)),
            key=session_order,
        )
        for session in sessions:
            try:
                if needs_repair(session):
                    repair_session(session, self._clock())
                    self._recovered.append(session)
            except Exception as exc:  # a damaged old session must not stop recording
                self._on_error(exc, 0)

    def submit(self, result: ProcessingResult) -> None:
        try:
            self._records.put_nowait(result)
        except queue.Full:
            self.note_event(RECORDS_DROPPED, result.raw_packet.timestamp)
            with self._events_lock:
                self._recording_dropped += 1
            self._on_drop(result)

    def note_event(self, kind: str, timestamp: datetime) -> None:
        """Note an event without a message, such as a dropped datagram; never waits on disk.

        Events of one kind are written as one line per writer pass with their
        count and the first and last time.
        """
        with self._events_lock:
            pending = self._pending_events.get(kind)
            if pending is None:
                self._pending_events[kind] = [1, timestamp, timestamp]
            else:
                pending[0] += 1
                pending[2] = timestamp

    def switch(self, marker: SessionSwitch, timeout: float = 5.0) -> bool:
        """Queue a session switch behind the records so far; waits while the queue is full.

        Returns False if there was no room within ``timeout``. Call it from the
        thread that submits records, so that no record is dropped meanwhile.
        """
        # Taken before queuing: the writer may handle the switch at once.
        with self._events_lock:
            marker.recording_dropped, self._recording_dropped = self._recording_dropped, 0
        try:
            self._records.put(marker, timeout=timeout)
        except queue.Full:
            with self._events_lock:
                self._recording_dropped += marker.recording_dropped
            return False
        return True

    def stop(self, timeout: float = 5.0) -> bool:
        """Write and synchronize every queued record, end the session and release the lock.

        Returns False on timeout.
        """
        if self._thread is None:
            return True
        try:
            self._records.put(_STOP, timeout=timeout)
        except queue.Full:
            return False
        self._thread.join(timeout)
        return not self._thread.is_alive()

    def _run(self) -> None:
        stopping = False
        try:
            while not stopping:
                try:
                    batch = [self._records.get(timeout=_TICK_SECONDS)]
                except queue.Empty:
                    batch = []
                while batch and len(batch) < _MAX_BATCH:
                    try:
                        batch.append(self._records.get_nowait())
                    except queue.Empty:
                        break
                for item in batch:
                    if item is _STOP:
                        stopping = True
                    elif isinstance(item, SessionSwitch):
                        self._switch_session(item)
                    else:
                        assert isinstance(item, ProcessingResult)
                        self._write(item)
                self._write_events()
                self._sync()
                if not stopping and time.monotonic() >= self._next_session_update:
                    self._update_session_file(end=None)
        finally:
            self._write_events()
            self._sync()
            self._close_files()
            counters = self._describe().get("counters")
            self._update_session_file(end=self._clock())
            if self._session is not None and self._is_empty(counters):
                self._session_removed = self._remove_session(self._session)
            self._lock.release()

    def _write(self, result: ProcessingResult) -> None:
        status = status_of(result)
        try:
            frame = encode_frame(result.raw_packet, status)
            fields = (to_json_value(result.normalized_message)
                      if result.normalized_message is not None and status.decoded
                      else None)
            leaves = flatten(fields) if isinstance(fields, dict) else None
        except Exception as exc:  # a record that cannot be encoded must not stop recording
            self._recording_failed += 1
            self._on_error(exc, 1)
            return
        try:
            if self._file is None:
                self._open_next_file()
            anomaly, change = self._side_lines(result, status, leaves)
            needed = len(frame) + RECORD_SIZE + len(anomaly) + len(change) + _COVERED_LINE_BYTES
            if self._group_size > self._group_base and self._group_size + needed > self._max_file_bytes:
                # The whole group (data, index, anomalies, changes) stays within the limit.
                self._sync()
                self._open_next_file()
                anomaly, change = self._side_lines(result, status, leaves)
                needed = len(frame) + RECORD_SIZE + len(anomaly) + len(change) + _COVERED_LINE_BYTES
            assert self._file is not None
            self._file.write(frame)
        except OSError as exc:
            self._fail(exc, lost=self._unsynced + 1)
            return
        except (TypeError, ValueError) as exc:  # fields JSON cannot hold: not recorded
            self._recording_failed += 1
            self._on_error(exc, 1)
            return
        self._pending_index.append(IndexEntry(
            self._file_index, self._file_size, len(result.raw_packet.payload),
            timestamp_us(result.raw_packet.timestamp), status,
        ))
        if anomaly:
            self._pending_anomalies.append(anomaly)
        if change:
            self._pending_changes.append(change)
        if leaves is not None:
            self._previous_leaves = leaves
        self._file_size += len(frame)
        self._group_size += needed
        self._position += 1
        self._unsynced += 1

    def _side_lines(
        self, result: ProcessingResult, status: Status, leaves: dict[str, Any] | None
    ) -> tuple[bytes, bytes]:
        """The anomaly and change lines of the next frame of the current file.

        Encoding a change advances the file's encoder; after a rotation the
        lines are made again for the new file (its encoder starts afresh).
        """
        assert self._encoder is not None
        anomaly = _anomaly_line(self._position, result, status)
        change = self._encoder.encode(self._position, leaves) if leaves is not None else b""
        return anomaly, change

    def _write_events(self) -> None:
        with self._events_lock:
            pending, self._pending_events = self._pending_events, {}
        if not pending or self._events is None:
            return
        lines = b"".join(
            (json.dumps({"timestamp": first.isoformat(), "last": last.isoformat(),
                         "event": kind, "count": count}) + "\n").encode("utf-8")
            for kind, (count, first, last) in pending.items()
        )
        try:
            self._events.write(lines)
            self._events.flush()
            _sync_file(self._events.fileno())
            self._events_written = True
        except OSError as exc:
            self._on_error(exc, 0)

    def _sync(self) -> None:
        """Make the records written so far durable, then report them as written."""
        if self._file is None or self._unsynced == 0:
            return
        try:
            self._file.flush()
            _sync_file(self._file.fileno())
        except OSError as exc:
            self._fail(exc, lost=self._unsynced)
            return
        assert self._file_path is not None
        self._write_side_files()
        self._on_written(self._file_path, self._unsynced)
        self._recorded += self._unsynced
        self._unsynced = 0
        self._write_index()

    def _write_side_files(self) -> None:
        """Write the anomaly and change lines of the synchronized frames.

        Anomalies are synchronized (they cannot be recomputed); a change file
        is derived, so a failure there loses nothing: readers rebuild it.
        """
        anomalies, self._pending_anomalies = self._pending_anomalies, []
        changes, self._pending_changes = self._pending_changes, []
        if anomalies and self._anomalies is not None:
            try:
                self._anomalies.write(b"".join(anomalies))
                self._anomalies.flush()
                _sync_file(self._anomalies.fileno())
            except OSError as exc:
                self._anomalies_failed += len(anomalies)
                self._on_error(exc, 0)
        if self._changes is not None:
            try:
                self._changes.write(b"".join(changes) + covered_line(self._position))
                self._changes.flush()
            except OSError as exc:
                self._on_error(exc, 0)

    def _write_index(self) -> None:
        """Index the synchronized records; a failure loses no data, the index is rebuilt."""
        entries, self._pending_index = self._pending_index, []
        if not entries or self._index is None:
            return
        try:
            self._index.write(b"".join(entry.pack() for entry in entries))
            self._index.flush()
            _sync_file(self._index.fileno())
        except OSError as exc:
            self._on_error(exc, 0)

    def _fail(self, error: OSError, lost: int) -> None:
        """Report lost records and drop the file; the next record opens a new one."""
        self._recording_failed += lost
        self._unsynced = 0
        self._pending_index = []
        self._pending_anomalies = []
        self._pending_changes = []
        self._on_error(error, lost)
        self._close_file()

    def _open_next_file(self) -> None:
        assert self._session is not None
        self._close_file()
        while True:
            self._file_index += 1
            path = self._session / data_file_name(self._file_index)
            try:
                self._file = path.open("xb")
            except FileExistsError:
                continue
            break
        self._file_path = path
        self._file_size = 0
        self._position = 0
        self._group_size = 0
        self._index = index_path(path).open("xb")
        self._index.write(header())
        self._index.flush()
        _sync_file(self._index.fileno())
        self._anomalies = anomalies_path(path).open("xb")
        self._changes = changes_path(path).open("xb")
        self._encoder = ChangeEncoder(self._file_index, self._parser.get("hash", ""),
                                      previous=self._previous_leaves)
        header_line = self._encoder.header()
        self._changes.write(header_line)
        self._group_base = self._group_size = HEADER_SIZE + len(header_line)
        try:
            _sync_directory(self._session)  # make the new directory entry durable
        except OSError as exc:
            self._on_error(exc, 0)
        self._remove_old_data()

    def _write_session_file(
        self, end: datetime | None, counters: dict[str, int] | None = None,
        dropped: int | None = None,
    ) -> None:
        assert self._session is not None and self._start is not None
        content: dict[str, Any] = {
            "format_version": SESSION_FORMAT_VERSION,
            "program_version": __version__,
            "start": self._start.isoformat(),
            "end": end.isoformat() if end is not None else None,
        }
        if self._parser:
            content["parser_copy"] = dict(self._parser)
        content.update(self._describe())
        if counters is not None:
            content["counters"] = dict(counters)
        if "counters" in content:
            if dropped is None:
                with self._events_lock:
                    dropped = self._recording_dropped
            content["counters"] = {
                **content["counters"], "recorded": self._recorded,
                "recording_dropped": dropped, "recording_failed": self._recording_failed,
                "anomalies_failed": self._anomalies_failed,
            }
        content["data_files_removed"] = self._removed_data_files
        write_session_file(self._session, content)
        self._next_session_update = time.monotonic() + self._session_update_seconds

    def _update_session_file(
        self, end: datetime | None, counters: dict[str, int] | None = None,
        dropped: int | None = None,
    ) -> None:
        try:
            self._write_session_file(end, counters, dropped)
        except Exception as exc:  # the description must not stop recording
            self._on_error(exc, 0)

    def _switch_session(self, marker: SessionSwitch) -> None:
        """End the current session and continue in a new one, without losing a record."""
        now = self._clock()
        try:
            session = create_session_directory(self._config_directory, now)
        except OSError as exc:
            self._on_error(exc, 0)
            marker.done.set()
            return
        self._write_events()
        self._sync()
        self._close_files()
        ended = self._session
        self._update_session_file(end=now, counters=marker.counters,
                                  dropped=marker.recording_dropped)
        if ended is not None and marker.recording_dropped == 0 and self._is_empty(marker.counters):
            marker.ended_empty = self._remove_session(ended)
        self._events_written = False
        self._session, self._start = session, now
        self._file_index = self._removed_data_files = 0
        self._previous_leaves = None
        self._closed = None
        self._recorded = self._recording_failed = self._anomalies_failed = 0
        self._on_session(session)
        try:
            _sync_directory(self._config_directory)
            self._copy_parser()
            self._events = (session / EVENTS_FILE).open("xb")
            self._write_session_file(end=None)
            self._open_next_file()
        except OSError as exc:
            self._on_error(exc, 0)  # the next record opens a data file again
        marker.ended = ended
        marker.done.set()

    # Retention --------------------------------------------------------------

    def _remove_old_data(self) -> None:
        if not self._max_total_bytes:
            return
        assert self._session is not None
        self._removed = {path for path in self._removed if os.path.lexists(path)}
        in_data_trash: list[Path] = []
        if self._data_trash is not None:
            try:
                in_data_trash = [path for path in data_trash_sessions(self._data_trash, self._config_directory.name)
                                 if path not in self._removed]
            except OSError as exc:  # an unreadable trash must not stop the limit for the rest
                self._on_error(exc, 0)
        try:
            # Sessions the user chose not to keep go first (those in the data folder's trash,
            # then those in an old trash of the config directory), then the oldest kept ones.
            sessions = in_data_trash + [path for path in trashed_sessions(self._config_directory)
                                        if path not in self._removed] + sorted(
                (path for path in self._config_directory.iterdir()
                 if path != self._session and path not in self._removed
                 and is_session_directory(path)),
                key=session_order,
            )
            from_data_trash = set(in_data_trash)
            session_sizes = {path: self._directory_size(path) for path in sessions}
            own_files = sorted(
                (path for path in self._session.iterdir()
                 if DATA_FILE.fullmatch(path.name) and path != self._file_path
                 and path not in self._removed),
                key=lambda path: int(path.stem),
            )
            own_sizes = {path: sum(_size(file) for file in group_files(path)) for path in own_files}
            other_own = self._directory_size(self._session) - sum(own_sizes.values())
        except OSError as exc:
            self._on_error(exc, 0)
            return
        if self._closed is not None and self._closed[0] in own_sizes:
            path, size = self._closed
            own_sizes[path] = max(own_sizes[path],
                                  size + sum(_size(file) for file in group_files(path)[1:]))
        # Reserve room for the current group, which rotation keeps within max_file_bytes
        # (a single larger message gets a group of its own), so that the total never
        # exceeds the limit.
        budget = self._max_total_bytes - self._max_file_bytes
        total = sum(session_sizes.values()) + sum(own_sizes.values()) + other_own
        for session in sessions:
            if total <= budget:
                return
            if self._remove_session(session):
                total -= session_sizes[session]
                if session in from_data_trash:
                    _remove_empty_entry(session)
                self._on_removed(session)
        for path in own_files:  # the current session alone is over the limit
            if total <= budget:
                return
            try:
                for file in group_files(path):
                    try:
                        _remove(file)
                    except FileNotFoundError:
                        pass
                    self._removed.add(file)
            except OSError as exc:
                self._on_error(exc, 0)
                continue
            self._removed_data_files += 1
            total -= own_sizes[path]
            self._on_removed(path)

    def _directory_size(self, directory: Path) -> int:
        total = 0
        with os.scandir(directory) as entries:
            for entry in entries:
                path = Path(entry.path)
                if path in self._removed:
                    continue
                if entry.is_file(follow_symlinks=False):
                    # Not entry.stat(): on Windows that is the size in the directory
                    # listing, updated late for a file that is or was just open.
                    total += _size(path)
                elif entry.is_dir(follow_symlinks=False):  # the parser copy
                    total += self._directory_size(path)
        return total

    def _remove_session(self, directory: Path) -> bool:
        """Remove a whole session directory; False (reported) if a file stays locked."""
        try:
            entries = [(Path(entry.path), entry.is_dir(follow_symlinks=False))
                       for entry in os.scandir(directory)]
        except FileNotFoundError:
            return True
        except OSError as exc:
            self._on_error(exc, 0)
            return False
        for path, is_directory in entries:
            if path in self._removed:
                continue
            if is_directory:  # the parser copy
                if not self._remove_session(path):
                    return False
                continue
            try:
                _remove(path)
            except FileNotFoundError:
                pass
            except OSError as exc:
                self._on_error(exc, 0)
                return False
            self._removed.add(path)
        try:
            directory.rmdir()
        except FileNotFoundError:
            pass
        except OSError:
            # Files removed while another program has them open keep the directory
            # listed on Windows; it disappears with them and is not counted meanwhile.
            self._removed.add(directory)
        return True

    def _close_file(self) -> None:
        """Close the current data file and the other files of its group."""
        if self._file is not None and self._file_path is not None:
            self._closed = (self._file_path, self._file_size)
        self._close("_file")
        self._close("_index")
        self._close("_anomalies")
        self._close("_changes")
        self._encoder = None

    def _close_files(self) -> None:
        self._close_file()
        self._close("_events")

    def _close(self, name: str) -> None:
        file = getattr(self, name)
        if file is None:
            return
        try:
            file.close()
        except OSError as exc:
            self._on_error(exc, 0)
        finally:
            setattr(self, name, None)


def anomalies_path(data_file: Path) -> Path:
    return data_file.with_name(data_file.name.removesuffix(".raw") + ANOMALIES_SUFFIX)


def group_files(data_file: Path) -> list[Path]:
    """A data file and the files that belong to it, the data file first."""
    return [data_file, index_path(data_file), anomalies_path(data_file), changes_path(data_file)]


def _anomaly_line(position: int, result: ProcessingResult, status: Status) -> bytes:
    if status is Status.DECODED:
        return b""
    value: dict[str, Any] = {"i": position}
    if status is Status.UNMATCHED:
        # Which ID check it failed: shown when the message is opened.
        value["unmatched"] = error_json(result.technical_error) if result.technical_error else {}
    elif status is Status.ERROR and result.technical_error is not None:
        value["error"] = error_json(result.technical_error)
    else:
        value["warnings"] = [warning_json(warning) for warning in result.warnings]
    return (json.dumps(value, ensure_ascii=False, allow_nan=False) + "\n").encode("utf-8")


def _size(path: Path) -> int:
    try:
        return path.stat().st_size
    except FileNotFoundError:
        return 0


def _remove(path: Path) -> None:
    for attempt in range(1, _REMOVE_ATTEMPTS + 1):
        try:
            path.unlink()
            return
        except PermissionError:
            if attempt == _REMOVE_ATTEMPTS:
                raise
            time.sleep(_REMOVE_RETRY_SECONDS)


def _sync_file(fd: int) -> None:
    if sys.platform == "darwin":
        import fcntl

        try:
            # On macOS fsync does not flush the drive's write cache; F_FULLFSYNC does.
            fcntl.fcntl(fd, fcntl.F_FULLFSYNC)
            return
        except OSError:
            pass  # not supported by this file system
    os.fsync(fd)


def _sync_directory(directory: Path) -> None:
    if sys.platform == "win32":
        return  # directories cannot be opened for synchronization on Windows
    fd = os.open(directory, os.O_RDONLY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)
