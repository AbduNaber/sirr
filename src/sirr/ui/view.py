"""Cursor, scrolling and array collapse state of the field view."""

from __future__ import annotations

from collections.abc import Callable, Sequence
from enum import Enum

from sirr.core import FieldPath
from sirr.ui.rows import Row, RowKind


class ArrayMode(Enum):
    AUTO = "auto"  # collapse arrays longer than the threshold
    EXPANDED = "expanded"
    COLLAPSED = "collapsed"


class ViewState:
    """Tracks the cursor by field path so it stays put while values change."""

    def __init__(self, collapse_threshold: int) -> None:
        self._collapse_threshold = collapse_threshold
        self._mode = ArrayMode.AUTO
        self._overrides: dict[FieldPath, bool] = {}
        self._cursor_path: FieldPath | None = None
        self._cursor = 0
        self._scroll = 0

    @property
    def cursor(self) -> int:
        return self._cursor

    def is_collapsed(self, path: FieldPath, length: int) -> bool:
        if path in self._overrides:
            return self._overrides[path]
        if self._mode is ArrayMode.EXPANDED:
            return False
        if self._mode is ArrayMode.COLLAPSED:
            return True
        return length > self._collapse_threshold

    def expand_all(self) -> None:
        self._mode = ArrayMode.EXPANDED
        self._overrides.clear()

    def collapse_all(self) -> None:
        self._mode = ArrayMode.COLLAPSED
        self._overrides.clear()

    def toggle_at_cursor(self, rows: Sequence[Row]) -> None:
        if not rows:
            return
        row = rows[self._cursor]
        if row.kind is RowKind.ARRAY and row.length is not None:
            self._overrides[row.path] = not self.is_collapsed(row.path, row.length)

    def sync(self, rows: Sequence[Row]) -> None:
        """Re-locate the cursor after rows changed, falling back to the nearest parent."""
        if not rows:
            self._cursor = 0
            return
        if self._cursor_path is not None:
            positions = {row.path: index for index, row in enumerate(rows)}
            for length in range(len(self._cursor_path), 0, -1):
                index = positions.get(self._cursor_path[:length])
                if index is not None:
                    self._cursor = index
                    break
        self._cursor = min(self._cursor, len(rows) - 1)
        self._cursor_path = rows[self._cursor].path

    def jump(self, rows: Sequence[Row], matches: Callable[[Row], bool], forward: bool) -> bool:
        """Move the cursor to the next (or previous) matching row, wrapping around.

        Returns False, leaving the cursor where it is, if no row matches.
        """
        count = len(rows)
        for step in range(1, count + 1):
            index = (self._cursor + (step if forward else -step)) % count
            if matches(rows[index]):
                self._cursor = index
                self._cursor_path = rows[index].path
                return True
        return False

    def move(self, delta: int, rows: Sequence[Row]) -> None:
        if rows:
            self._cursor = max(0, min(len(rows) - 1, self._cursor + delta))
            self._cursor_path = rows[self._cursor].path

    def visible_range(self, row_count: int, height: int) -> tuple[int, int]:
        """Rows to show in a viewport of ``height`` lines, keeping the cursor visible."""
        height = max(1, height)
        if self._cursor < self._scroll:
            self._scroll = self._cursor
        elif self._cursor >= self._scroll + height:
            self._scroll = self._cursor - height + 1
        self._scroll = max(0, min(self._scroll, max(0, row_count - height)))
        return self._scroll, min(row_count, self._scroll + height)
