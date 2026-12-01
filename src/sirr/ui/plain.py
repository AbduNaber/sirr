"""Plain-text status output, used when stdout is not an interactive terminal."""

from __future__ import annotations

import threading
import time
from collections.abc import Callable, Sequence
from typing import TextIO

from sirr.core import MonitorSnapshot, MonitorState


def format_counters(snapshot: MonitorSnapshot) -> str:
    text = (
        f"received={snapshot.received_count} decoded={snapshot.decoded_count}"
        f" errors={snapshot.parse_error_count} dropped={snapshot.dropped_packet_count}"
        f" socket_errors={snapshot.socket_error_count} rate={snapshot.current_rate:.1f}/s"
        f" warnings={snapshot.warned_message_count}"
    )
    if snapshot.unmatched_count:
        text += f" unmatched={snapshot.unmatched_count}"
    recording = snapshot.recording
    if recording is not None:
        text += (
            f" recorded={recording.written_count} recording_dropped={recording.dropped_count}"
            f" recording_failed={recording.failed_count} recording_errors={recording.error_count}"
            f" removed={recording.removed_count}"
        )
    return text


class StatusPrinter:
    """Writes counters at most once per ``min_interval``.

    NO DATA transitions and changes of the unmatched rules are written immediately.
    """

    def __init__(
        self,
        out: TextIO,
        min_interval: float = 1.0,
        clock: Callable[[], float] = time.monotonic,
        prefix: str = "",
    ) -> None:
        self._out = out
        self._prefix = prefix  # "name: " when several runs share the output
        self._min_interval = min_interval
        self._clock = clock
        self._no_data = False
        self._unmatched_rules: tuple[str, ...] = ()
        self._printed: MonitorSnapshot | None = None
        self._last_print = float("-inf")

    def update(self, snapshot: MonitorSnapshot, force: bool = False) -> None:
        """Write status changes; ``force`` writes the counters unconditionally."""
        if snapshot.no_data != self._no_data and not force:
            self._no_data = snapshot.no_data
            self._write("NO DATA" if snapshot.no_data else "Receiving data")
        if snapshot.unmatched_rules != self._unmatched_rules and not force:
            self._unmatched_rules = snapshot.unmatched_rules
            if snapshot.unmatched_rules:
                self._write(
                    "Rules without a matching field in any message so far: "
                    + ", ".join(snapshot.unmatched_rules)
                )
            else:
                self._write("All rules have matched a field")

        now = self._clock()
        due = now - self._last_print >= self._min_interval and self._counters_changed(snapshot)
        if not (due or force):
            return
        line = format_counters(snapshot)
        if snapshot.last_packet_timestamp and snapshot.last_packet_source:
            ip, port = snapshot.last_packet_source
            line += f" last={snapshot.last_packet_timestamp:%H:%M:%S.%f} from {ip}:{port}"
        previous = self._printed
        if snapshot.parse_error_count > (previous.parse_error_count if previous else 0):
            if snapshot.latest_error:
                error = snapshot.latest_error
                field = f" in {error.field_path}" if error.field_path else ""
                line += f" | last error: {error.kind}{field}: {error.message}"
        if snapshot.warned_message_count > (previous.warned_message_count if previous else 0):
            if snapshot.latest_warnings:
                line += f" | warning: {snapshot.latest_warnings[0]}"
        recording, previous_recording = snapshot.recording, previous.recording if previous else None
        if recording and recording.error_count > (
            previous_recording.error_count if previous_recording else 0
        ):
            line += f" | recording error: {recording.latest_error}"
        self._write(line)
        self._printed = snapshot
        self._last_print = now

    def _counters_changed(self, snapshot: MonitorSnapshot) -> bool:
        if self._printed is None:
            return snapshot.received_count > 0 or snapshot.socket_error_count > 0
        return _activity(snapshot) != _activity(self._printed)

    def _write(self, line: str) -> None:
        print(self._prefix + line, file=self._out, flush=True)


class PlainPresenter:
    def __init__(self, out: TextIO, names: Sequence[str] = ()) -> None:
        """``names``: the runs of a ``sirr run a b c``, whose lines start with their name."""
        self._printer = StatusPrinter(out)
        self._printers = [StatusPrinter(out, prefix=f"{name}: ") for name in names]

    def run(self, state: MonitorState, stop: threading.Event, interval: float) -> None:
        while not stop.wait(interval):
            self._printer.update(state.refresh())

    def finish(self, snapshot: MonitorSnapshot) -> None:
        self._printer.update(snapshot, force=True)

    def run_many(self, states: Sequence[MonitorState], stop: threading.Event, interval: float) -> None:
        while not stop.wait(interval):
            for printer, state in zip(self._printers, states, strict=True):
                printer.update(state.refresh())

    def finish_many(self, snapshots: Sequence[MonitorSnapshot]) -> None:
        for printer, snapshot in zip(self._printers, snapshots, strict=True):
            printer.update(snapshot, force=True)


def _activity(snapshot: MonitorSnapshot) -> tuple[int, ...]:
    recording = snapshot.recording
    recording_counts = (
        (
            recording.written_count,
            recording.dropped_count,
            recording.failed_count,
            recording.error_count,
            recording.removed_count,
        )
        if recording
        else ()
    )
    return (snapshot.received_count, snapshot.socket_error_count, *recording_counts)
