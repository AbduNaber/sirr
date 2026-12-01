"""The field tree of one message in the terminal: rows, cursor navigation and rendering.

Used by the live monitor and by the anomaly mode.
"""

from __future__ import annotations

from collections.abc import Mapping

from rich.console import RenderableType
from rich.table import Table
from rich.text import Text

from sirr.core import FieldPath
from sirr.decoding import NormalizedStruct
from sirr.ui.keys import Key
from sirr.ui.rows import Row, RowKind, build_rows
from sirr.ui.view import ViewState

HIGHLIGHT_STYLE = "bold black on yellow"
CURSOR_STYLE = "reverse"
WARNING_STYLE = "bold red"
NO_CHANGE_NOTICE = "No highlighted field"


class FieldTree:
    """Rows of a message with a cursor and collapsible arrays, kept by field path."""

    def __init__(self, collapse_threshold: int) -> None:
        self._view = ViewState(collapse_threshold)
        self.rows: list[Row] = []
        self.notice: str | None = None  # shown in the footer until the next key

    @property
    def cursor(self) -> int:
        return self._view.cursor

    def show(
        self,
        message: NormalizedStruct | None,
        highlighted: frozenset[FieldPath] = frozenset(),
        warnings: Mapping[FieldPath, str] | None = None,
    ) -> None:
        self.rows = (
            build_rows(message, self._view.is_collapsed, highlighted, warnings)
            if message is not None
            else []
        )
        self._view.sync(self.rows)

    def handle_key(self, key: Key, page: int) -> bool:
        """Move the cursor or toggle arrays; False if the key is not a tree key."""
        rows = self.rows
        self.notice = None
        if key in (Key.NEXT_NODE, Key.PREVIOUS_NODE):
            self._view.jump(rows, _is_node, forward=key is Key.NEXT_NODE)
        elif key in (Key.NEXT_CHANGE, Key.PREVIOUS_CHANGE):
            if not self._view.jump(rows, _is_highlighted, forward=key is Key.NEXT_CHANGE):
                self.notice = NO_CHANGE_NOTICE
        elif key is Key.UP:
            self._view.move(-1, rows)
        elif key is Key.DOWN:
            self._view.move(1, rows)
        elif key is Key.PAGE_UP:
            self._view.move(-page, rows)
        elif key is Key.PAGE_DOWN:
            self._view.move(page, rows)
        elif key is Key.HOME:
            self._view.move(-len(rows), rows)
        elif key is Key.END:
            self._view.move(len(rows), rows)
        elif key is Key.TOGGLE:
            self._view.toggle_at_cursor(rows)
        elif key is Key.EXPAND_ALL:
            self._view.expand_all()
        elif key is Key.COLLAPSE_ALL:
            self._view.collapse_all()
        else:
            return False
        return True

    def render(self, height: int, empty: str) -> RenderableType:
        if not self.rows:
            return Text(empty, style="dim")
        table = Table(box=None, expand=True, pad_edge=False, header_style="bold dim")
        table.add_column("", width=1, no_wrap=True)
        table.add_column("Field", ratio=2, no_wrap=True, overflow="ellipsis")
        table.add_column("Value", ratio=3, no_wrap=True, overflow="ellipsis")
        start, end = self._view.visible_range(len(self.rows), height)
        for index in range(start, end):
            row = self.rows[index]
            is_cursor = index == self._view.cursor
            style = HIGHLIGHT_STYLE if row.highlighted else (CURSOR_STYLE if is_cursor else "")
            marker = "›" if is_cursor else ""
            table.add_row(marker, _field_label(row), _field_value(row), style=style)
        return table

    def footer(self, height: int, help_text: str) -> Text:
        start, end = self._view.visible_range(len(self.rows), height)
        position = f"rows {start + 1}-{end} of {len(self.rows)}   " if self.rows else ""
        footer = Text(no_wrap=True, overflow="ellipsis")
        if self.notice is not None:
            footer.append(self.notice + "   ", style="yellow")
        footer.append(position + help_text, style="dim")
        return footer


def _is_node(row: Row) -> bool:
    """Arrays and structures, including array elements that are structures."""
    return row.kind is not RowKind.VALUE


def _is_highlighted(row: Row) -> bool:
    return row.highlighted


def _field_label(row: Row) -> Text:
    text = Text("  " * row.depth)
    label_style = WARNING_STYLE if row.warning else ""
    if row.kind is RowKind.ARRAY:
        text.append("▸ " if row.collapsed else "▾ ", style="cyan")
        text.append(row.label, style=label_style or "bold")
    elif row.kind is RowKind.STRUCT:
        text.append(row.label, style=label_style or "bold")
    else:
        text.append(row.label, style=label_style)
    return text


def _field_value(row: Row) -> Text:
    if row.kind is RowKind.STRUCT:
        text = Text(row.type_name or "", style="dim")
        if row.value:
            text.append("  " + row.value, style="magenta")
    elif row.kind is RowKind.ARRAY:
        suffix = "  (collapsed)" if row.collapsed else ""
        text = Text(row.value + suffix, style="dim")
    else:
        text = Text(row.value)
    if row.warning:
        text.append(f"  ! {row.warning}", style=WARNING_STYLE)
    return text
