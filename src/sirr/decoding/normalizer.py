"""Conversion of decoded Kaitai objects into generic, parser-independent structures.

The normalizer only relies on conventions of Kaitai Struct generated Python
code, never on protocol-specific field names:

- sequence fields are public instance attributes, assigned in schema order;
- instances are class-level properties;
- ``_raw_<field>`` holds the raw bytes of a size-limited field (for example a
  byte that carries bitfields);
- enum values are ``IntEnum`` members. Values missing from the enum are plain
  integers, so they are normalized as integers.
"""

from __future__ import annotations

from dataclasses import dataclass, replace
from enum import IntEnum
from typing import TypeAlias

from kaitaistruct import KaitaiStruct

from sirr.decoding.decoder import TechnicalError

_RAW_PREFIX = "_raw_"


@dataclass(frozen=True, slots=True)
class EnumValue:
    name: str
    value: int


@dataclass(frozen=True, slots=True)
class NormalizedStruct:
    """A decoded structure with its fields in schema order.

    ``raw`` holds the structure's original bytes when the schema reads it from
    a size-limited substream, which is how raw bitfield bytes are preserved.
    """

    type_name: str
    fields: dict[str, FieldValue]
    raw: bytes | None = None


FieldValue: TypeAlias = (
    "int | float | bool | str | bytes | None | EnumValue | NormalizedStruct | list[FieldValue]"
)


class NormalizationError(Exception):
    """Raised when a decoded object cannot be normalized."""

    def __init__(self, error: TechnicalError) -> None:
        super().__init__(error.message)
        self.error = error


def normalize(message: KaitaiStruct, partial: bool = False) -> NormalizedStruct:
    """Convert a decoded Kaitai object tree into a ``NormalizedStruct``.

    ``partial`` is for the tree of a failed decode (``DecodeResult.partial``): its
    instances that cannot be computed from the fields read are left out.
    """
    return _normalize_struct(message, raw=None, path=type(message).__name__, partial=partial)


def _normalize_struct(
    obj: KaitaiStruct, raw: bytes | None, path: str, partial: bool
) -> NormalizedStruct:
    attributes = vars(obj)
    fields: dict[str, FieldValue] = {}

    for name, value in attributes.items():
        if not name.startswith("_"):
            raw_value = attributes.get(_RAW_PREFIX + name)
            fields[name] = _normalize_value(value, raw_value, f"{path}.{name}", partial)

    for name, member in vars(type(obj)).items():
        if isinstance(member, property) and not name.startswith("_"):
            try:
                value = getattr(obj, name)
            except Exception as exc:
                if partial:
                    continue
                error = TechnicalError.from_exception(exc)
                raise NormalizationError(
                    replace(error, message=f"{path}.{name}: {error.message}")
                ) from exc
            fields[name] = _normalize_value(value, None, f"{path}.{name}", partial)

    return NormalizedStruct(type_name=type(obj).__name__, fields=fields, raw=raw)


def _normalize_value(value: object, raw: object, path: str, partial: bool) -> FieldValue:
    if isinstance(value, KaitaiStruct):
        return _normalize_struct(value, raw if isinstance(raw, bytes) else None, path, partial)
    if isinstance(value, list):
        raws = raw if isinstance(raw, list) and len(raw) == len(value) else [None] * len(value)
        return [
            _normalize_value(item, item_raw, f"{path}[{index}]", partial)
            for index, (item, item_raw) in enumerate(zip(value, raws, strict=True))
        ]
    if isinstance(value, IntEnum):
        return EnumValue(name=value.name, value=int(value))
    if value is None or isinstance(value, (bool, int, float, str)):
        return value
    if isinstance(value, (bytes, bytearray)):
        return bytes(value)
    raise NormalizationError(
        TechnicalError(
            kind="UnsupportedValue",
            message=f"{path}: unsupported value type {type(value).__name__}",
        )
    )
