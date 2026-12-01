"""Rich full-screen terminal monitor.

Runs in the main thread and only reads ``MonitorState`` snapshots, so it
never touches sockets or parsers and cannot block reception.
"""

from __future__ import annotations

import queue
import threading
import time
from collections.abc import Callable, Sequence
from contextlib import AbstractContextManager
from datetime import datetime
from pathlib import Path

from rich.console import Console, Group, RenderableType
from rich.live import Live
from rich.rule import Rule
from rich.text import Text

from sirr.core import MonitorSnapshot, MonitorState
from sirr.recording import SessionReader
from sirr.ui.anomalies import ANOMALY_HELP, AnomalyView, ViewerOpener
from sirr.ui.keys import CONFIG_KEYS, Key, KeyReader
from sirr.ui.plain import format_counters
from sirr.ui.tree import FieldTree

INFO_STYLE = "cyan"
# Lines around the field table besides the header: rule, table header, footer.
_FRAME_LINES = 3

KEY_HELP = (
    "↑↓ move  Tab/⇧Tab next/prev node  ./, next/prev change  PgUp/PgDn page  Home/End  "
    "Space toggle array  e/c expand/collapse all  s new session  r reset  "
    "a anomalies of the ended session  q quit"
)
CONFIG_KEY_HELP = "1-9 run  0 next  "
SWITCH_FAILED_NOTICE = "The session could not be switched"
EMPTY_SESSION_NOTICE = "The ended session had no messages; it was removed"
NO_SAVED_NOTICE = "No session ended yet: s keeps this session and starts a new one"
RESET_KEPT_NOTICE = "Not discarded: the session goes on"


class TerminalClosedError(OSError):
    """The terminal was closed while the monitor was running."""


# Context manager factory yielding the queue of pressed keys.
KeySource = Callable[[], AbstractContextManager["queue.Queue[Key]"]]
# Ends the current session and starts the next one; returns the ended session's directory.
SessionSwitcher = Callable[[], "Path | None"]
# The same for every run of a `sirr run a b c`, in their order.
SessionsSwitcher = Callable[[], "Sequence[Path | None]"]
# Moves an ended session into the trash (the data folder's .trash, D-39); returns where it is
# now. Raises OSError, or another Exception whose message says why it stays.
SessionTrasher = Callable[[Path], Path]


class TerminalMonitor:
    """The live view, and with ``a`` the anomaly mode of the session ended last with ``s``
    (``a`` again or ``q`` goes back).

    ``s`` (New session; its code says "save"): it ends the session, keeps it and starts the
    next one, then says what the kept session holds. ``r`` resets: after ``y`` it ends the session,
    moves it to the trash (``trash_session``) and starts the next one; any other key keeps
    it; without ``trash_session`` r does nothing. With
    several runs both act on all of them at once. The anomaly mode is only a
    view: reception and recording go on, and its header keeps showing the running
    session. ``q`` there returns to the live view; ``s`` and ``r`` are ignored
    there, so that a second press cannot end the next session by accident.
    """

    def __init__(
        self,
        listen_address: str,
        collapse_threshold: int,
        console: Console | None = None,
        key_source: KeySource = KeyReader,
        switch_session: SessionSwitcher | None = None,
        open_viewer: ViewerOpener | None = None,
        channels: Sequence[tuple[str, str]] | None = None,
        switch_sessions: SessionsSwitcher | None = None,
        trash_session: SessionTrasher | None = None,
    ) -> None:
        # (run name, listen address) of each run shown; 1-9 choose one.
        self._channels = list(channels) if channels else [("", listen_address)]
        self._current = 0
        self._collapse_threshold = collapse_threshold
        self._console = console or Console()
        self._key_source = key_source
        self._switch_session = switch_session
        self._switch_sessions = switch_sessions
        self._trash_session = trash_session
        self._open_viewer = open_viewer
        self._trees = [FieldTree(collapse_threshold) for _ in self._channels]
        self._snapshots: list[MonitorSnapshot] = []
        self._anomalies: AnomalyView | None = None
        self._saved: list[Path | None] = [None] * len(self._channels)  # saved last, per run
        self._asking_reset = False  # r asked "Discard ...? y/N"; the next key answers
        self._header_lines = 5  # height of the last rendered header
        self.quit_by_key = False  # ended with q (not Ctrl+C, a signal or a closed terminal)

    @property
    def _tree(self) -> FieldTree:
        return self._trees[self._current]

    @property
    def _listen_address(self) -> str:
        return self._channels[self._current][1]

    @property
    def current_config(self) -> int:
        """The position of the run shown."""
        return self._current

    @property
    def in_anomaly_mode(self) -> bool:
        return self._anomalies is not None

    def run(self, state: MonitorState, stop: threading.Event, interval: float) -> None:
        self.run_many([state], stop, interval)

    def run_many(self, states: Sequence[MonitorState], stop: threading.Event, interval: float) -> None:
        self._snapshots = [state.refresh() for state in states]
        next_refresh = time.monotonic() + interval
        with self._key_source() as keys, Live(
            console=self._console, screen=True, auto_refresh=False
        ) as live:
            while not stop.is_set():
                live.update(self.render(self._snapshots[self._current]), refresh=True)
                try:
                    key: Key | None = keys.get(timeout=max(0.0, next_refresh - time.monotonic()))
                except queue.Empty:
                    key = None
                while key is not None:
                    if key is Key.QUIT and self._anomalies is None:
                        self.quit_by_key = True
                        stop.set()
                        return
                    if key is Key.TERMINAL_CLOSED:
                        raise TerminalClosedError("the terminal was closed")
                    self.handle_key(key)
                    try:
                        key = keys.get_nowait()
                    except queue.Empty:
                        key = None
                # Only scheduled refreshes advance highlight expiration;
                # redraws caused by key presses reuse the current snapshot.
                now = time.monotonic()
                if now >= next_refresh:
                    self._snapshots = [state.refresh() for state in states]
                    next_refresh = max(next_refresh + interval, now)

    def finish(self, snapshot: MonitorSnapshot) -> None:
        self._console.print(format_counters(snapshot))

    def finish_many(self, snapshots: Sequence[MonitorSnapshot]) -> None:
        for (name, _), snapshot in zip(self._channels, snapshots, strict=True):
            self._console.print(f"{name}: {format_counters(snapshot)}")

    def handle_key(self, key: Key) -> None:
        if self._asking_reset:
            self._asking_reset = False
            if key is Key.YES:
                self._reset_sessions()
            else:
                self._tree.notice = RESET_KEPT_NOTICE
            return
        anomalies = self._anomalies
        if anomalies is not None:
            if key in (Key.QUIT, Key.SAVED_ANOMALIES):
                self._anomalies = None  # back to the live view: a opens and closes it
            elif key is Key.OPEN_VIEWER:
                if self._open_viewer is not None:
                    anomalies.open_viewer(self._open_viewer)
            elif key not in (Key.SWITCH_SESSION, Key.RESET_SESSION, Key.YES):
                anomalies.handle_key(key, self._page(anomalies))
            return
        if key is Key.SWITCH_SESSION:
            self._save_session()
            return
        if key is Key.RESET_SESSION:
            self._ask_reset()
            return
        if key is Key.SAVED_ANOMALIES:
            saved = self._saved[self._current]
            if saved is None or not saved.exists():
                self._tree.notice = NO_SAVED_NOTICE
            else:
                self._anomalies = AnomalyView(SessionReader(saved), self._collapse_threshold)
            return
        if key in CONFIG_KEYS:
            chosen = CONFIG_KEYS.index(key)
            if chosen < len(self._channels):
                self._current = chosen
            return
        if key is Key.NEXT_CONFIG:  # 0: the next run; reaches the runs after the ninth (D-42)
            if len(self._channels) > 1:
                self._current = (self._current + 1) % len(self._channels)
            return
        self._tree.handle_key(key, max(1, self._table_height() - 1))

    def _switch(self) -> list[Path | None] | None:
        """End every run's session and start the next; the ended sessions, or None."""
        self._tree.notice = None  # what is shown next is about this switch
        if self._switch_sessions is not None:
            all_ended = list(self._switch_sessions())
        elif self._switch_session is not None:
            all_ended = [self._switch_session()]
        else:
            return None
        failed = [name for (name, _), ended in zip(self._channels, all_ended, strict=True)
                  if ended is None]
        if all_ended[self._current] is None:
            self._tree.notice = SWITCH_FAILED_NOTICE
        elif failed:
            self._tree.notice = f"{SWITCH_FAILED_NOTICE} for {', '.join(failed)}"
        return all_ended

    def _save_session(self) -> None:
        all_ended = self._switch()
        if all_ended is None:
            return
        for index, ended in enumerate(all_ended):
            if ended is not None and ended.exists():
                self._saved[index] = ended
        ended = all_ended[self._current]
        if ended is None or self._tree.notice is not None:
            return
        if not ended.exists():
            self._tree.notice = EMPTY_SESSION_NOTICE
            return
        counters = (SessionReader(ended).info or {}).get("counters", {})
        self._tree.notice = (f"New session started; {ended.name} kept: {counters.get('warned', 0)} warned, "
                             f"{counters.get('errors', 0)} errors, {counters.get('dropped', 0)} dropped"
                             " · a: its anomalies")

    def _ask_reset(self) -> None:
        if self._trash_session is None:
            return
        counts = [snapshot.received_count for snapshot in self._snapshots] or [0]
        if len(self._channels) > 1 and len(counts) == len(self._channels):
            listed = ", ".join(f"{name} {count}" for (name, _), count in zip(self._channels, counts, strict=True))
            question = f"Discard these {len(self._channels)} sessions ({listed} messages)? y/N"
        else:
            count = counts[min(self._current, len(counts) - 1)]
            question = f"Discard this session ({count} message{'' if count == 1 else 's'})? y/N"
        self._tree.notice = question
        self._asking_reset = True

    def _reset_sessions(self) -> None:
        all_ended = self._switch()
        if all_ended is None:
            return
        assert self._trash_session is not None
        moved, kept = [], []
        for index, ended in enumerate(all_ended):
            if ended is not None and ended.exists():
                try:
                    moved.append(self._trash_session(ended))
                except Exception as exc:  # the session stays where it is; the notice says why
                    kept.append(f"{ended.name}: {exc}")
                    continue
                if self._saved[index] == ended:
                    self._saved[index] = None
        if kept:
            self._tree.notice = "Not moved to the trash: " + "; ".join(kept)
        elif self._tree.notice is None:
            self._tree.notice = (f"Discarded: moved to the trash, {moved[0].parent} (removed first when "
                                 "the disk limit is reached)" if moved else "Discarded: the session had no messages")

    def _page(self, anomalies: AnomalyView) -> int:
        return max(1, anomalies.table_height(self._console.size.height, 2) - 1)

    def render(self, snapshot: MonitorSnapshot) -> RenderableType:
        if self._anomalies is not None:
            top = [self._anomaly_title(snapshot), self._render_counters(snapshot)]
            return self._anomalies.render(self._console.size.height, top, ANOMALY_HELP)
        self._tree.show(
            snapshot.latest_message,
            snapshot.highlighted_fields,
            {warning.path: warning.message for warning in snapshot.latest_warnings},
        )
        header = self._render_header(snapshot)
        self._header_lines = len(header)
        height = self._table_height()
        key_help = (CONFIG_KEY_HELP + KEY_HELP) if len(self._channels) > 1 else KEY_HELP
        if snapshot.raw_view:
            body: RenderableType = render_bytes(snapshot.latest_payload, snapshot.previous_payload,
                                                self._console.size.width, height)
        else:
            body = self._tree.render(height, "Waiting for the first decoded message...")
        return Group(
            *header,
            Rule(style="dim"),
            body,
            self._tree.footer(height, key_help),
        )

    def _table_height(self) -> int:
        return max(1, self._console.size.height - self._header_lines - _FRAME_LINES)

    def _anomaly_title(self, snapshot: MonitorSnapshot) -> Text:
        assert self._anomalies is not None
        title = Text.assemble(
            ("SIRR", "bold"), "  ", (" ANOMALIES ", "bold black on cyan"), "  ",
            (f"ended session {self._anomalies.reader.directory.name}", "bold"),
            "   live: ", self._status(snapshot), "  ", (self._listen_address, "cyan"),
        )
        title.no_wrap = True
        title.overflow = "ellipsis"
        return title

    @staticmethod
    def _status(snapshot: MonitorSnapshot) -> Text:
        if snapshot.no_data:
            return Text(" NO DATA ", style="bold white on red")
        return Text(" RECEIVING ", style="bold black on green")

    @staticmethod
    def _render_counters(snapshot: MonitorSnapshot) -> Text:
        text = Text.assemble(
            "Received ", (str(snapshot.received_count), "bold"),
            "   Decoded ", (str(snapshot.decoded_count), "bold green"),
            "   Errors ", (str(snapshot.parse_error_count),
                           "bold red" if snapshot.parse_error_count else "bold"),
            "   Dropped ", (str(snapshot.dropped_packet_count),
                            "bold red" if snapshot.dropped_packet_count else "bold"),
            "   Socket errors ", (str(snapshot.socket_error_count), "bold"),
            "   Rate ", (f"{snapshot.current_rate:.1f} msg/s", "bold"),
            "   Warnings ", (str(snapshot.warned_message_count),
                             "bold yellow" if snapshot.warned_message_count else "bold"),
        )
        if snapshot.unmatched_count:
            # Messages of other types on the port (D-17): counted, never shown.
            text.append_text(Text.assemble("   Unmatched ", (f"{snapshot.unmatched_count:,}", "dim")))
        return text

    def _render_header(self, snapshot: MonitorSnapshot) -> list[Text]:
        title = Text.assemble(
            ("SIRR", "bold"), "  ", self._status(snapshot), "  ",
            (self._listen_address, "cyan"),
        )
        counters = self._render_counters(snapshot)
        last = Text("Last packet ")
        if snapshot.last_packet_timestamp and snapshot.last_packet_source:
            ip, port = snapshot.last_packet_source
            last.append(_format_timestamp(snapshot.last_packet_timestamp), style="bold")
            last.append(f" from {ip}:{port}")
        else:
            last.append("-", style="dim")
        if snapshot.latest_message is not None:
            last.append(f"   Message {snapshot.latest_message.type_name}", style="dim")
            if snapshot.latest_message_partial:
                stopped = snapshot.latest_error.field_path if snapshot.latest_error else None
                last.append("   PARTIAL" + (f": decoding stopped at {stopped}" if stopped
                                             else ": decoding stopped"), style="bold red")
        if snapshot.latest_warnings:
            count = len(snapshot.latest_warnings)
            last.append(f"   {count} warning" + ("" if count == 1 else "s"), style="bold yellow")
            # Warnings not tied to a field (rule evaluation failures) have no row.
            general = [str(warning) for warning in snapshot.latest_warnings if not warning.path]
            if general:
                last.append(": " + "; ".join(general), style="yellow")
        error = Text("Last error ")
        if snapshot.latest_error is not None:
            details = snapshot.latest_error
            location = f" at offset {details.offset}" if details.offset is not None else ""
            if details.field_path:
                location += f" in {details.field_path}"
            error.append(f"{details.kind}{location}: {details.message}", style="red")
        else:
            error.append("-", style="dim")
        recording = _render_recording(snapshot)
        lines = [title, counters, last, error, recording]
        if len(self._channels) > 1:
            lines.insert(0, self._render_configs())
        if snapshot.unmatched_rules:
            lines.append(
                Text(
                    "Rules without a matching field in any message so far: "
                    + ", ".join(snapshot.unmatched_rules),
                    style=INFO_STYLE,
                )
            )
        for line in lines:
            line.no_wrap = True
            line.overflow = "ellipsis"
        return lines


    def _render_configs(self) -> Text:
        """One entry per run: its key, name, state, rate, warnings and errors."""
        line = Text()
        for index, (name, _) in enumerate(self._channels):
            if index:
                line.append("   ")
            label = f" {index + 1} {name} "
            line.append(label, style="bold reverse" if index == self._current else "bold")
            snapshot = self._snapshots[index] if index < len(self._snapshots) else None
            if snapshot is None:
                continue
            if snapshot.no_data:
                line.append(" ○ NO DATA", style="red")
            else:
                line.append(" ● ", style="green")
                line.append(f"{snapshot.current_rate:.0f}/s")
            if snapshot.warned_message_count:
                line.append(f"  ⚠ {snapshot.warned_message_count}", style="yellow")
            if snapshot.parse_error_count:
                line.append(f"  ✗ {snapshot.parse_error_count}", style="red")
        return line


def render_bytes(payload: bytes | None, previous: bytes | None, width: int, height: int) -> Text:
    """The latest datagram of a monitor without a parser as bytes (``0x44 0x4d ...``), the
    bytes that differ from the datagram before it (or that it did not have) in color.

    Only the rows that fit are shown; the rest is counted on the last row.
    """
    if payload is None:
        return Text("Waiting for the first datagram...", style="dim")
    per_row = max(4, (width - 8) // 5 // 4 * 4)
    rows = max(1, height - 1)
    text = Text(no_wrap=True, overflow="ellipsis")
    text.append(f"Latest datagram: {len(payload)} bytes"
                + (", bytes that differ from the one before in color" if previous is not None else ""),
                style="dim")
    shown = min(len(payload), rows * per_row)
    for start in range(0, shown, per_row):
        text.append(f"\n{start:06x}  ", style="dim")
        for offset in range(start, min(start + per_row, shown)):
            changed = previous is not None and (offset >= len(previous) or previous[offset] != payload[offset])
            text.append(f"0x{payload[offset]:02x}", style="bold yellow" if changed else "")
            text.append(" ")
    if shown < len(payload):
        text.append(f"\n... {len(payload) - shown} more bytes (a larger terminal shows more)", style="dim")
    return text


def _render_recording(snapshot: MonitorSnapshot) -> Text:
    status = snapshot.recording
    if status is None:
        return Text("Recording off", style="dim")
    text = Text.assemble(
        "Recording ", ("on", "bold green"),
        "   Written ", (str(status.written_count), "bold"),
        "   Dropped ", (str(status.dropped_count),
                        "bold red" if status.dropped_count else "bold"),
        "   Failed ", (str(status.failed_count), "bold red" if status.failed_count else "bold"),
        "   Errors ", (str(status.error_count), "bold red" if status.error_count else "bold"),
        "   Removed ", (str(status.removed_count), "bold"),
    )
    # The error comes before the file name so that a narrow terminal cuts the name first.
    if status.latest_error is not None:
        text.append(f"   Last error: {status.latest_error}", style="red")
    if status.current_file is not None:
        # The session directory and the data file in it.
        file = status.current_file
        text.append(f"   {file.parent.name}/{file.name}", style="dim")
    return text


def _format_timestamp(timestamp: datetime) -> str:
    return timestamp.astimezone().strftime("%Y-%m-%d %H:%M:%S.%f")[:-3]
