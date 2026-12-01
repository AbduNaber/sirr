"""Flattening of a normalized message into display rows, independent of Rich."""

from __future__ import annotations

from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass
from enum import Enum

from sirr.core import FieldPath
from sirr.decoding import EnumValue, FieldValue, NormalizedStruct

MAX_INLINE_BYTES = 16
MAX_BINARY_RAW_BYTES = 4


class RowKind(Enum):
    STRUCT = "struct"
    ARRAY = "array"
    VALUE = "value"


@dataclass(frozen=True, slots=True)
class Row:
    path: FieldPath
    depth: int
    label: str
    value: str
    kind: RowKind
    type_name: str | None = None
    length: int | None = None
    collapsed: bool = False
    highlighted: bool = False
    warning: str | None = None


IsCollapsed = Callable[[FieldPath, int], bool]


def build_rows(
    message: NormalizedStruct,
    is_collapsed: IsCollapsed,
    highlighted: frozenset[FieldPath] = frozenset(),
    warnings: Mapping[FieldPath, str] | None = None,
) -> list[Row]:
    """Return one row per visible field of ``message`` in schema order.

    ``warnings`` maps field paths to warning texts. A collapsed array is
    highlighted when anything inside it changed and shows how many warnings
    it hides, so that hidden changes and warnings stay visible.
    """
    context = _Context(is_collapsed, highlighted, warnings or {})
    rows: list[Row] = []
    for name, value in message.fields.items():
        _add_rows(rows, name, value, (name,), 0, context)
    return rows


@dataclass(frozen=True, slots=True)
class _Context:
    is_collapsed: IsCollapsed
    highlighted: frozenset[FieldPath]
    warnings: Mapping[FieldPath, str]


def _inside(path: FieldPath, paths: Iterable[FieldPath]) -> list[FieldPath]:
    """Paths strictly below ``path``."""
    return [other for other in paths if len(other) > len(path) and other[: len(path)] == path]


def _add_rows(
    rows: list[Row],
    label: str,
    value: FieldValue,
    path: FieldPath,
    depth: int,
    context: _Context,
) -> None:
    highlighted = path in context.highlighted
    warning = context.warnings.get(path)
    if isinstance(value, NormalizedStruct):
        raw = format_raw(value.raw) if value.raw is not None else ""
        rows.append(
            Row(path, depth, label, raw, RowKind.STRUCT, value.type_name,
                highlighted=highlighted, warning=warning)
        )
        for name, child in value.fields.items():
            _add_rows(rows, name, child, path + (name,), depth + 1, context)
    elif isinstance(value, list):
        collapsed = context.is_collapsed(path, len(value))
        if collapsed:
            highlighted = highlighted or bool(_inside(path, context.highlighted))
            hidden = len(_inside(path, context.warnings))
            if hidden and warning is None:
                warning = f"{hidden} warning" + ("" if hidden == 1 else "s") + " inside"
        count = f"{len(value)} item" + ("" if len(value) == 1 else "s")
        rows.append(
            Row(path, depth, label, count, RowKind.ARRAY, length=len(value),
                collapsed=collapsed, highlighted=highlighted, warning=warning)
        )
        if not collapsed:
            for index, child in enumerate(value):
                _add_rows(rows, f"[{index}]", child, path + (index,), depth + 1, context)
    else:
        rows.append(
            Row(path, depth, label, format_value(value), RowKind.VALUE,
                highlighted=highlighted, warning=warning)
        )


def format_value(value: FieldValue) -> str:
    if value is None:
        return "-"
    if isinstance(value, EnumValue):
        return f"{value.name} ({value.value})"
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, float):
        return f"{value:.7g}"
    if isinstance(value, str):
        return repr(value)
    if isinstance(value, bytes):
        return format_bytes(value)
    return str(value)


def format_bytes(data: bytes) -> str:
    if not data:
        return "(empty)"
    text = data[:MAX_INLINE_BYTES].hex(" ")
    if len(data) > MAX_INLINE_BYTES:
        text += f" ... ({len(data)} bytes)"
    return text


def format_raw(raw: bytes) -> str:
    """Raw bytes of a structure, with bits for short ones such as bitfields."""
    if 0 < len(raw) <= MAX_BINARY_RAW_BYTES:
        bits = " ".join(f"{byte:08b}" for byte in raw)
        return f"raw 0x{raw.hex()} = 0b{bits}"
    return f"raw {format_bytes(raw)}"
