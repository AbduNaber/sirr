"""Anomaly mode: the rule warnings, decoding errors and dropped datagrams of a session.

Shown in the terminal by ``a`` (``a`` again or ``q`` closes it) for the session ended last
with ``s`` (New session), and by ``sirr review``
for any recorded session. It reads the session with ``SessionReader`` only, so
it works the same while the program records the next session and without it.
"""

from __future__ import annotations

import queue
from collections.abc import Callable, Iterator
from contextlib import AbstractContextManager
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from rich.console import Console, Group, RenderableType
from rich.live import Live
from rich.rule import Rule
from rich.text import Text

from sirr.core import FieldChangeTracker, FieldPath, RulesError
from sirr.core.rules import parse_path
from sirr.decoding import EnumValue, FieldValue, NormalizedStruct
from sirr.recording import (
    DATAGRAMS_DROPPED,
    Anomaly,
    RecordUnavailable,
    SessionReader,
)
from sirr.recording.index import Status
from sirr.recording.reader import ERROR, WARNING
from sirr.ui.keys import Key, KeyReader
from sirr.ui.tree import WARNING_STYLE, FieldTree

ANOMALY_HELP = (
    "n/N next/prev anomaly  ./, next/prev change  ↑↓ move  Tab/⇧Tab node  PgUp/PgDn  Home/End  "
    "Space toggle  e/c expand/collapse all  o open in the viewer  a/q back to live"
)
REVIEW_HELP = ANOMALY_HELP.replace("a/q back to live", "q quit")
NO_MORE_NOTICE = "No further anomaly"
# How far back to look for the decoded message an anomaly is compared with.
_PREVIOUS_SEARCH = 200
# Lines around the field table besides the header: rule, table header, footer.
_FRAME_LINES = 3

KeySource = Callable[[], AbstractContextManager["queue.Queue[Key]"]]
# Opens the recording viewer for a session; returns lines telling what happened.
ViewerOpener = Callable[[Path], list[str]]


def message_from_record(record: dict[str, Any]) -> NormalizedStruct | None:
    """The fields of a recorded message (or those read before decoding stopped) as a tree."""
    fields = record.get("fields", record.get("partial_fields"))
    if not isinstance(fields, dict):
        return None
    return _struct(str(record.get("root_type") or ""), fields)


def _struct(type_name: str, fields: dict[str, Any]) -> NormalizedStruct:
    raw = fields.get("_raw")
    try:
        raw_bytes = bytes.fromhex(raw) if isinstance(raw, str) else None
    except ValueError:
        raw_bytes = None
    values = {name: _value(value) for name, value in fields.items() if not name.startswith("_")}
    return NormalizedStruct(type_name, values, raw=raw_bytes)


def _value(value: Any) -> FieldValue:
    if isinstance(value, dict):
        if (set(value) == {"name", "value"} and isinstance(value["name"], str)
                and isinstance(value["value"], int) and not isinstance(value["value"], bool)):
            return EnumValue(value["name"], value["value"])
        return _struct("", value)
    if isinstance(value, list):
        return [_value(item) for item in value]
    return value  # type: ignore[no-any-return]


@dataclass(slots=True)
class _Detail:
    lines: list[Text]
    message: NormalizedStruct | None = None
    highlighted: frozenset[FieldPath] = frozenset()
    warnings: dict[FieldPath, str] = field(default_factory=dict)


class AnomalyView:
    """Steps through the anomalies of a session, showing each message's field tree."""

    def __init__(self, reader: SessionReader, collapse_threshold: int) -> None:
        self.reader = reader
        self.anomalies = reader.anomalies()
        self.position = 0
        self.tree = FieldTree(collapse_threshold)
        self._detail: tuple[int, _Detail] | None = None

    def open_viewer(self, opener: ViewerOpener) -> None:
        """Open the session in the recording viewer; the footer tells what happened."""
        try:
            self.tree.notice = opener(self.reader.directory)[-1]
        except OSError as exc:
            self.tree.notice = f"The viewer could not be opened: {exc}"

    def handle_key(self, key: Key, page: int) -> None:
        if key in (Key.NEXT_ANOMALY, Key.PREVIOUS_ANOMALY):
            step = 1 if key is Key.NEXT_ANOMALY else -1
            if 0 <= self.position + step < len(self.anomalies):
                self.position += step
                self.tree.notice = None
            else:
                self.tree.notice = NO_MORE_NOTICE
        else:
            self.tree.handle_key(key, page)

    def render(self, height: int, top: list[Text], help_text: str) -> RenderableType:
        if not self.anomalies:
            lines = [*top, Text(f"No anomalies in session {self.reader.directory.name}",
                                style="bold green")]
            self.tree.show(None)
            return Group(*_one_line(lines), Rule(style="dim"),
                         Text(help_text, style="dim", no_wrap=True, overflow="ellipsis"))
        detail = self._current()
        self.tree.show(detail.message, detail.highlighted, detail.warnings)
        header = _one_line([*top, *detail.lines])
        table_height = max(1, height - len(header) - _FRAME_LINES)
        empty = "No fields for this anomaly." if detail.message is None else ""
        return Group(*header, Rule(style="dim"), self.tree.render(table_height, empty),
                     self.tree.footer(table_height, help_text))

    def table_height(self, height: int, top_lines: int) -> int:
        lines = top_lines + (len(self._current().lines) if self.anomalies else 1)
        return max(1, height - lines - _FRAME_LINES)

    def _current(self) -> _Detail:
        if self._detail is None or self._detail[0] != self.position:
            self._detail = (self.position, self._build(self.anomalies[self.position]))
        return self._detail[1]

    def _build(self, anomaly: Anomaly) -> _Detail:
        title = Text.assemble(
            (f"Anomaly {self.position + 1} of {len(self.anomalies)}", "bold"),
            "   ", (_format_time(anomaly.timestamp_us), "bold"),
        )
        if anomaly.message is None:
            what = ("datagram" if anomaly.kind == DATAGRAMS_DROPPED else "record")
            reason = ("the processing queue was full" if anomaly.kind == DATAGRAMS_DROPPED
                      else "the recording queue was full")
            title.append(f"   {anomaly.count} {what}{'' if anomaly.count == 1 else 's'} "
                         f"dropped: {reason}", style=WARNING_STYLE)
            return _Detail([title])
        number = anomaly.message
        title.append(f"   message {number + 1} of {len(self.reader)}")
        try:
            entry = self.reader.entry(number)
            title.append(f"   {entry.file_number:04d}.raw bytes {entry.offset}-{entry.end}",
                         style="dim")
            record = self.reader.record(number)
        except RecordUnavailable as exc:
            return _Detail([title, Text(f"Data no longer available: {exc}", style="red")])
        lines = [title]
        message = message_from_record(record)
        warnings: dict[FieldPath, str] = {}
        if anomaly.kind == ERROR:
            error = record.get("error") or {}
            location = (f" at offset {error['offset']}" if error.get("offset") is not None
                        else "")
            if error.get("field_path"):
                location += f" in {error['field_path']}"
            lines.append(Text(f"Decoding error {error.get('kind', '')}{location}: "
                              f"{error.get('message', '')}", style=WARNING_STYLE))
            if message is not None:
                lines.append(Text("Fields read before decoding stopped:", style="dim"))
        else:
            general = []
            for warning in record.get("warnings") or []:
                try:
                    path = parse_path(str(warning.get("field", "")))
                except RulesError:
                    general.append(str(warning.get("message", "")))
                    continue
                warnings[path] = str(warning.get("message", ""))
            count = len(record.get("warnings") or [])
            text = Text(f"{count} warning{'' if count == 1 else 's'}", style="bold yellow")
            if general:
                text.append(": " + "; ".join(general), style="yellow")
            lines.append(text)
        previous = self._previous_decoded(number)
        highlighted: frozenset[FieldPath] = frozenset()
        if previous is not None and message is not None:
            tracker = FieldChangeTracker()
            tracker.update(previous)
            highlighted = frozenset(tracker.update(message))
            lines.append(Text("Highlighted: changed since the previous decoded message",
                              style="dim"))
        return _Detail(lines, message, highlighted, warnings)

    def _previous_decoded(self, number: int) -> NormalizedStruct | None:
        for candidate in range(number - 1, max(-1, number - 1 - _PREVIOUS_SEARCH), -1):
            try:
                if not self.reader.entry(candidate).status.decoded:
                    continue
                return message_from_record(self.reader.record(candidate))
            except RecordUnavailable:
                return None
        return None


def session_title(reader: SessionReader, label: str) -> Text:
    """One line naming a session: its directory, config, parser, time and end state."""
    info = reader.info or {}
    text = Text.assemble(("SIRR", "bold"), "  ",
                         (f" {label} ", "bold black on cyan"), "  ", str(reader.directory))
    parser = info.get("parser_module")
    if parser:
        # ``protocol`` since 0.19; sessions of earlier versions have ``config_name``.
        text.append(f"   {info.get('protocol') or info.get('config_name', '?')}: {parser}", style="dim")
    if not reader.ended:
        text.append("   not shut down properly", style="bold red")
    return text


def run_review(
    reader: SessionReader,
    collapse_threshold: int,
    console: Console | None = None,
    key_source: KeySource = KeyReader,
    open_viewer: ViewerOpener | None = None,
) -> None:
    """Full-screen anomaly mode for a recorded session, until ``q``."""
    console = console or Console()
    view = AnomalyView(reader, collapse_threshold)
    top = [session_title(reader, "REVIEW")]
    with key_source() as keys, Live(console=console, screen=True, auto_refresh=False) as live:
        while True:
            live.update(view.render(console.size.height, top, REVIEW_HELP), refresh=True)
            key = keys.get()
            if key in (Key.QUIT, Key.TERMINAL_CLOSED):
                return
            if key is Key.OPEN_VIEWER:
                if open_viewer is not None:
                    view.open_viewer(open_viewer)
                continue
            view.handle_key(key, max(1, view.table_height(console.size.height, len(top)) - 1))


_LINE_WARNINGS = 5  # per line of plain output; the viewer shows all


def anomaly_lines(reader: SessionReader) -> Iterator[str]:
    """The anomalies of a session as plain text lines, for output that is not a terminal."""
    anomalies = reader.anomalies()
    yield f"Session {reader.directory}: {len(reader)} messages, {len(anomalies)} anomalies" + (
        "" if reader.ended else " (not shut down properly)")
    for anomaly in anomalies:
        time = _format_time(anomaly.timestamp_us)
        if anomaly.message is None:
            yield f"{time}  {anomaly.kind}: {anomaly.count}"
            continue
        detail, place = "", "data no longer available"
        try:
            entry = reader.entry(anomaly.message)
            place = f"{entry.file_number:04d}.raw@{entry.offset}"
            record = reader.record(anomaly.message)
        except RecordUnavailable:
            record = {}
        if anomaly.kind == ERROR:
            error = record.get("error") or {}
            detail = f"{error.get('kind', '')}: {error.get('message', '')}"
            if error.get("field_path"):
                detail += f" (in {error['field_path']})"
        elif anomaly.kind == WARNING:
            warnings = record.get("warnings") or []
            detail = "; ".join(f"{w.get('field')}: {w.get('message')}"
                               for w in warnings[:_LINE_WARNINGS])
            if len(warnings) > _LINE_WARNINGS:
                detail += f"; … and {len(warnings) - _LINE_WARNINGS} more"
        yield f"{time}  {anomaly.kind} in message {anomaly.message + 1} ({place}): {detail}"


def _one_line(lines: list[Text]) -> list[Text]:
    for line in lines:
        line.no_wrap = True
        line.overflow = "ellipsis"
    return lines


def _format_time(timestamp_us: int) -> str:
    moment = datetime.fromtimestamp(timestamp_us / 1_000_000, timezone.utc).astimezone()
    return moment.strftime("%Y-%m-%d %H:%M:%S.%f")[:-3]

