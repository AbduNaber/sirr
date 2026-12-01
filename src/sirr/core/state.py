"""Thread-safe monitoring state shared by reception, processing and presentation."""

from __future__ import annotations

import threading
import time
from collections import deque
from collections.abc import Callable
from dataclasses import dataclass, replace
from datetime import datetime
from pathlib import Path

from sirr.core.changes import FieldChangeTracker, FieldPath, HighlightTracker
from sirr.core.processing import DecodeStatus, ProcessingResult
from sirr.core.rules import FieldWarning
from sirr.decoding import NormalizedStruct, TechnicalError
from sirr.network import RawPacket

RATE_WINDOW_SECONDS = 2.0
_MAX_RATE_SAMPLES = 1024


@dataclass(frozen=True, slots=True)
class RecordingStatus:
    written_count: int = 0  # records synchronized to disk
    dropped_count: int = 0  # records dropped because the writer queue was full
    failed_count: int = 0  # records lost because of write errors
    error_count: int = 0  # recording errors of any kind
    removed_count: int = 0  # old recording files removed to stay within the size limit
    latest_error: str | None = None
    current_file: Path | None = None


@dataclass(frozen=True, slots=True)
class ReceiverCounts:
    """The counters of the receiving thread at one moment."""

    received: int = 0
    dropped: int = 0
    socket_errors: int = 0


@dataclass(frozen=True, slots=True)
class MonitorSnapshot:
    received_count: int
    decoded_count: int
    parse_error_count: int
    dropped_packet_count: int
    socket_error_count: int
    current_rate: float
    last_packet_timestamp: datetime | None
    last_packet_source: tuple[str, int] | None
    # The latest decoded message, or the fields read from a later one that failed.
    latest_message: NormalizedStruct | None
    latest_error: TechnicalError | None
    highlighted_fields: frozenset[FieldPath]
    no_data: bool
    warned_message_count: int = 0
    latest_warnings: tuple[FieldWarning, ...] = ()
    recording: RecordingStatus | None = None  # None when recording is disabled
    # Rule paths that found no field in any decoded message so far (likely typos).
    unmatched_rules: tuple[str, ...] = ()
    # latest_message holds only the fields read before latest_error stopped decoding.
    latest_message_partial: bool = False
    # Datagrams that stopped at an ID check of the schema: messages of another type (D-17).
    unmatched_count: int = 0
    # For a monitor without a parser (a port's unmatched datagrams): the latest datagram and
    # the one before it, shown as bytes.
    raw_view: bool = False
    latest_payload: bytes | None = None
    previous_payload: bytes | None = None


class MonitorState:
    """Counters, latest message, warnings, highlighting, recording and NO DATA.

    The latest message is the latest decoded one or, if a later message failed to
    decode, the fields read from that one (``latest_message_partial``). Changes are
    highlighted between decoded messages only.

    NO DATA is reported when no datagram has been received for
    ``no_data_timeout`` seconds, counting from start-up until the first one.
    With ``id_checked`` (the schema has ID checks), only messages of this
    protocol count: datagrams of another type (UNMATCHED, D-17) are counted, but
    neither shown nor taken as data. The latest message is kept during NO DATA.

    Presentation calls ``refresh`` once per refresh interval; it advances
    highlight expiration and the packet rate. ``snapshot`` reads the state
    without advancing either.
    """

    def __init__(
        self,
        no_data_timeout: float,
        clock: Callable[[], float] = time.monotonic,
        recording_enabled: bool = False,
        id_checked: bool = False,
        raw_view: bool = False,
    ) -> None:
        self._raw_view = raw_view
        self._latest_payload: bytes | None = None
        self._previous_payload: bytes | None = None
        self._no_data_timeout = no_data_timeout
        # With ID checks, only the messages of this protocol count against NO DATA (D-17);
        # without, every datagram does, as soon as it is received.
        self._id_checked = id_checked
        self._clock = clock
        self._lock = threading.Lock()
        self._last_activity = clock()
        self._received = 0
        self._decoded = 0
        self._parse_errors = 0
        self._unmatched = 0
        self._dropped = 0
        self._socket_errors = 0
        self._last_timestamp: datetime | None = None
        self._last_source: tuple[str, int] | None = None
        self._latest_message: NormalizedStruct | None = None
        self._latest_error: TechnicalError | None = None
        self._warned_messages = 0
        self._latest_warnings: tuple[FieldWarning, ...] = ()
        self._latest_partial = False
        self._recording = RecordingStatus() if recording_enabled else None
        self._unmatched_rules: tuple[str, ...] = ()
        # Only the processing worker calls record_result, so the change
        # tracker itself needs no locking.
        self._change_tracker = FieldChangeTracker()
        self._pending_changes: set[FieldPath] = set()
        self._highlight_tracker = HighlightTracker()
        self._highlighted: frozenset[FieldPath] = frozenset()
        self._rate_samples: deque[tuple[float, int]] = deque(maxlen=_MAX_RATE_SAMPLES)
        self._rate = 0.0

    def record_received(self, packet: RawPacket) -> None:
        with self._lock:
            self._received += 1
            self._last_timestamp = packet.timestamp
            self._last_source = (packet.source_ip, packet.source_port)
            if not self._id_checked:
                self._last_activity = self._clock()

    def _record_activity(self, packet: RawPacket) -> None:
        """A message of this protocol (lock held): no NO DATA."""
        self._last_activity = self._clock()

    def record_dropped(self, packet: RawPacket) -> None:
        with self._lock:
            self._dropped += 1

    def record_socket_error(self, error: OSError) -> None:
        with self._lock:
            self._socket_errors += 1

    def record_result(self, result: ProcessingResult) -> None:
        message = result.normalized_message
        if result.decode_status is DecodeStatus.UNMATCHED:
            with self._lock:
                self._unmatched += 1
            return
        if result.decode_status is DecodeStatus.DECODED and message is not None:
            changes = self._change_tracker.update(message)
            with self._lock:
                self._record_activity(result.raw_packet)
                self._decoded += 1
                self._latest_message = message
                self._latest_partial = False
                self._latest_warnings = result.warnings
                if result.warnings:
                    self._warned_messages += 1
                self._pending_changes |= changes
        else:
            with self._lock:
                self._record_activity(result.raw_packet)
                self._parse_errors += 1
                if self._raw_view:
                    self._previous_payload = self._latest_payload
                    self._latest_payload = result.raw_packet.payload
                self._latest_error = result.technical_error
                # Shown, but not compared with decoded messages for change highlighting.
                if result.partial_message is not None:
                    self._latest_message = result.partial_message
                    self._latest_partial = True
                    self._latest_warnings = ()

    def receiver_counts(self) -> ReceiverCounts:
        with self._lock:
            return ReceiverCounts(self._received, self._dropped, self._socket_errors)

    def start_session(self, counted: ReceiverCounts) -> None:
        """Count for a new session; the latest message stays shown.

        Runs on the processing worker when it reaches the switch: what it counts
        starts from zero there. The receiver has counted on since the switch was
        queued, at ``counted``; that much belongs to the ending session. The
        writer's counts start over in ``start_recording_session``.
        """
        with self._lock:
            self._received -= counted.received
            self._dropped -= counted.dropped
            self._socket_errors -= counted.socket_errors
            self._decoded = self._parse_errors = self._warned_messages = self._unmatched = 0
            self._latest_error = None
            self._rate_samples.clear()
            self._rate = 0.0
            if self._recording is not None:
                self._recording = replace(self._recording, dropped_count=0)

    def start_recording_session(self) -> None:
        """Count the writer's records anew; runs on the writer when it switches sessions."""
        with self._lock:
            if self._recording is not None:
                self._recording = RecordingStatus(dropped_count=self._recording.dropped_count,
                                                  current_file=self._recording.current_file)

    def record_unmatched_rules(self, paths: tuple[str, ...]) -> None:
        with self._lock:
            self._unmatched_rules = paths

    def record_written(self, path: Path, count: int = 1) -> None:
        with self._lock:
            if self._recording is not None:
                self._recording = replace(
                    self._recording,
                    written_count=self._recording.written_count + count,
                    current_file=path,
                )

    def record_recording_dropped(self, result: ProcessingResult) -> None:
        with self._lock:
            if self._recording is not None:
                self._recording = replace(
                    self._recording, dropped_count=self._recording.dropped_count + 1
                )

    def record_recording_error(self, error: Exception, lost_records: int = 0) -> None:
        with self._lock:
            if self._recording is not None:
                self._recording = replace(
                    self._recording,
                    failed_count=self._recording.failed_count + lost_records,
                    error_count=self._recording.error_count + 1,
                    latest_error=f"{type(error).__name__}: {error}",
                )

    def record_recording_removed(self, path: Path) -> None:
        with self._lock:
            if self._recording is not None:
                self._recording = replace(
                    self._recording, removed_count=self._recording.removed_count + 1
                )

    def refresh(self) -> MonitorSnapshot:
        """Advance one presentation refresh interval and return a snapshot."""
        with self._lock:
            self._highlighted = self._highlight_tracker.refresh(self._pending_changes)
            self._pending_changes = set()
            self._rate = self._update_rate()
            return self._snapshot()

    def snapshot(self) -> MonitorSnapshot:
        with self._lock:
            return self._snapshot()

    def _update_rate(self) -> float:
        now = self._clock()
        samples = self._rate_samples
        samples.append((now, self._received))
        # Keep the newest sample that is at least one window old as the baseline.
        while len(samples) > 2 and now - samples[1][0] >= RATE_WINDOW_SECONDS:
            samples.popleft()
        start_time, start_count = samples[0]
        elapsed = now - start_time
        return (self._received - start_count) / elapsed if elapsed > 0 else 0.0

    def _snapshot(self) -> MonitorSnapshot:
        return MonitorSnapshot(
            received_count=self._received,
            decoded_count=self._decoded,
            parse_error_count=self._parse_errors,
            dropped_packet_count=self._dropped,
            socket_error_count=self._socket_errors,
            current_rate=self._rate,
            last_packet_timestamp=self._last_timestamp,
            last_packet_source=self._last_source,
            latest_message=self._latest_message,
            latest_error=self._latest_error,
            highlighted_fields=self._highlighted,
            no_data=self._clock() - self._last_activity >= self._no_data_timeout,
            warned_message_count=self._warned_messages,
            latest_warnings=self._latest_warnings,
            latest_message_partial=self._latest_partial,
            recording=self._recording,
            unmatched_rules=self._unmatched_rules,
            unmatched_count=self._unmatched,
            raw_view=self._raw_view,
            latest_payload=self._latest_payload,
            previous_payload=self._previous_payload,
        )
