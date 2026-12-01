"""Detection of changed fields between consecutive decoded messages."""

from __future__ import annotations

import math
from typing import TypeAlias

from sirr.decoding import FieldValue, NormalizedStruct

# Location of a field in a normalized message: struct field names and array indexes.
FieldPath: TypeAlias = tuple[str | int, ...]

HIGHLIGHT_STABLE_REFRESHES = 4


class FieldChangeTracker:
    """Compares each decoded message with the previous one.

    Reported paths are the changed leaf values, arrays whose length changed,
    structures whose raw bytes or type changed, and every path that did not
    exist in the previous message. The first message reports no changes.
    """

    def __init__(self) -> None:
        self._previous: NormalizedStruct | None = None

    def update(self, message: NormalizedStruct) -> set[FieldPath]:
        changed: set[FieldPath] = set()
        if self._previous is not None:
            _diff(self._previous, message, (), changed)
        self._previous = message
        return changed


def _diff(previous: FieldValue, current: FieldValue, path: FieldPath, out: set[FieldPath]) -> None:
    if isinstance(previous, NormalizedStruct) and isinstance(current, NormalizedStruct):
        if previous.type_name != current.type_name:
            _add_all(current, path, out)
            return
        if previous.raw != current.raw:
            out.add(path)
        for name, value in current.fields.items():
            if name in previous.fields:
                _diff(previous.fields[name], value, path + (name,), out)
            else:
                _add_all(value, path + (name,), out)
    elif isinstance(previous, list) and isinstance(current, list):
        if len(previous) != len(current):
            out.add(path)
        for index, value in enumerate(current):
            if index < len(previous):
                _diff(previous[index], value, path + (index,), out)
            else:
                _add_all(value, path + (index,), out)
    elif not _same_leaf(previous, current):
        _add_all(current, path, out)


def _same_leaf(previous: FieldValue, current: FieldValue) -> bool:
    if type(previous) is not type(current):
        return False
    if isinstance(previous, float) and isinstance(current, float):
        return previous == current or (math.isnan(previous) and math.isnan(current))
    return previous == current


def _add_all(value: FieldValue, path: FieldPath, out: set[FieldPath]) -> None:
    out.add(path)
    if isinstance(value, NormalizedStruct):
        for name, child in value.fields.items():
            _add_all(child, path + (name,), out)
    elif isinstance(value, list):
        for index, child in enumerate(value):
            _add_all(child, path + (index,), out)


class HighlightTracker:
    """Expires highlights after a number of consecutive stable UI refreshes.

    ``refresh`` is called once per UI refresh interval with the paths that
    changed since the previous call. A path stays highlighted until
    ``stable_refreshes`` consecutive intervals pass without it changing.
    """

    def __init__(self, stable_refreshes: int = HIGHLIGHT_STABLE_REFRESHES) -> None:
        self._stable_refreshes = stable_refreshes
        self._stable_counts: dict[FieldPath, int] = {}

    def refresh(self, changed: set[FieldPath]) -> frozenset[FieldPath]:
        for path in list(self._stable_counts):
            self._stable_counts[path] += 1
            if self._stable_counts[path] >= self._stable_refreshes:
                del self._stable_counts[path]
        for path in changed:
            self._stable_counts[path] = 0
        return frozenset(self._stable_counts)
