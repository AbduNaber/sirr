"""Which bytes of a payload each field holds, from a position parser.

A position parser is generated from the same .ksy as the monitor's parser, with the Kaitai
compiler's ``--read-pos``. Each structure it reads keeps in ``_debug`` where each field started
and ended in the structure's stream: ``{"name": {"start": s, "end": e}}``, with ``"arr": [{"start",
"end"}, ...]`` for the items of a repeated field, and ``_m_<name>`` for a parse instance. Only
the report server uses this (the hover of the Bytes view); the monitor's parser is generated
without positions, so reception does not pay for them. Nothing here names a field of a protocol.

Positions are relative to the stream a structure was read from. A structure read from a sized
substream (``size:``, ``terminator:``, ``size-eos``) has a stream of its own that starts where
its field starts in the parent's stream: the walk adds that start, so that every range is an
offset in the payload. A field whose bytes were transformed (``process:``) gives its own range
only: what was read inside it is not in the payload. A parse instance read from another stream
(``io:``) is placed only when that stream is one the walk knows.

Bit fields: the compiler records stream positions in bytes, and a bit field read from a byte
that an earlier bit field began has the same start and end (the byte was consumed already); it
is given that byte, the one before its position.
"""

from __future__ import annotations

import inspect
import re
from dataclasses import dataclass, field
from functools import lru_cache
from typing import Any

from kaitaistruct import KaitaiStruct

from sirr.decoding.decoder import KaitaiDecoder, TechnicalError

# At most this many ranges for one message (D-37: an answer has a limit); ``more`` tells there
# are others (a large array of small items).
RANGES_LIMIT = 10_000
_INSTANCE = "_m_"
_PROCESSED = "_raw__raw_"
_MISSING = object()


@dataclass(frozen=True, slots=True)
class FieldRange:
    """The bytes [start, end) of the payload that the field ``path`` holds."""

    path: str
    start: int
    end: int


@dataclass(slots=True)
class FieldRanges:
    ranges: list[FieldRange] = field(default_factory=list)
    more: bool = False  # the limit was reached: other fields have ranges that are not listed
    error: TechnicalError | None = None  # decoding stopped: the ranges of the fields read before


class _Full(Exception):
    pass


def field_ranges(parser_class: type[KaitaiStruct], payload: bytes, limit: int = RANGES_LIMIT) -> FieldRanges:
    """The ranges of every field (structures, arrays, their items and leaves) of ``payload``,
    in the order they were read; paths as the session tab writes them (``samples[2].value``).
    A decoding error gives the ranges of the fields read before it."""
    result = KaitaiDecoder(parser_class).decode(payload)
    root = result.message if result.message is not None else result.partial
    walk = _Walk(limit, len(payload))
    if root is not None:
        walk.known(root._io, 0)
        try:
            walk.struct(root, "", 0)
        except _Full:
            walk.found.more = True
        except Exception:  # noqa: BLE001 - an unusual object: the ranges found so far
            pass
    walk.found.error = result.error
    return walk.found


class _Walk:
    def __init__(self, limit: int, size: int) -> None:
        self.limit = limit
        self.size = size
        self.found = FieldRanges()
        # The streams whose position 0 is known in the payload: id -> (stream, offset). The
        # stream is kept so that its id is not given to another object meanwhile.
        self.streams: dict[int, tuple[Any, int]] = {}

    def known(self, stream: Any, base: int) -> None:
        self.streams.setdefault(id(stream), (stream, base))

    def base_of(self, stream: Any) -> int | None:
        found = self.streams.get(id(stream))
        return found[1] if found is not None and found[0] is stream else None

    def struct(self, obj: KaitaiStruct, prefix: str, base: int) -> None:
        debug = getattr(obj, "_debug", None)
        if not isinstance(debug, dict):
            return
        attributes = vars(obj)
        for key, entry in list(debug.items()):
            if not isinstance(key, str) or not isinstance(entry, dict):
                continue
            if key.startswith(_INSTANCE):
                name = key[len(_INSTANCE):]
                stream_base = self._instance_base(obj, name, base)
                if stream_base is None:
                    continue
            elif key.startswith("_"):
                continue
            else:
                name, stream_base = key, base
            path = f"{prefix}.{name}" if prefix else name
            value = attributes.get(key, _MISSING)
            self.field(path, entry, value, stream_base, inside=(_PROCESSED + name) not in attributes)

    def field(self, path: str, entry: dict[str, Any], value: Any, base: int, inside: bool) -> None:
        start, end = entry.get("start"), entry.get("end")
        if isinstance(start, int) and isinstance(end, int):
            self.add(path, base + start, base + end, value)
        items = entry.get("arr")
        if isinstance(items, list) and isinstance(value, list):
            for index, item in enumerate(items[:len(value)]):
                if not isinstance(item, dict):
                    continue
                element, item_start, item_end = value[index], item.get("start"), item.get("end")
                if isinstance(item_start, int) and isinstance(item_end, int):
                    self.add(f"{path}[{index}]", base + item_start, base + item_end, element)
                if inside and isinstance(element, KaitaiStruct) and isinstance(item_start, int):
                    self.child(element, f"{path}[{index}]", base + item_start)
        elif inside and isinstance(value, KaitaiStruct) and isinstance(start, int):
            self.child(value, path, base + start)

    def child(self, obj: KaitaiStruct, path: str, start: int) -> None:
        """A structure: in a stream the walk knows (its parent's), or in a substream of its own
        that starts at ``start`` in the payload."""
        stream = getattr(obj, "_io", None)
        base = self.base_of(stream)
        if base is None:
            base = start
            self.known(stream, base)
        self.struct(obj, path, base)

    def add(self, path: str, start: int, end: int, value: Any) -> None:
        if end <= start:
            # A bit field read from a byte begun before: that byte. Anything else empty holds no byte.
            if not isinstance(value, int) or start < 1:
                return
            start, end = start - 1, start
        if start < 0 or end > self.size:
            return
        if len(self.found.ranges) >= self.limit:
            raise _Full
        self.found.ranges.append(FieldRange(path, start, end))

    def _instance_base(self, obj: KaitaiStruct, name: str, base: int) -> int | None:
        """Where the stream of parse instance ``name`` starts: its structure's stream, or the
        stream its ``io:`` names when the walk knows that one; None otherwise."""
        member = getattr(type(obj), name, None)
        if not isinstance(member, property) or member.fget is None:
            return None
        chain = _io_chain(member.fget)
        if chain is None:
            return base
        if not chain:
            return None
        target: Any = obj
        try:
            for attribute in chain:
                target = getattr(target, attribute)
        except Exception:  # noqa: BLE001
            return None
        return self.base_of(target)


# The line of a generated parse instance that reads from another stream: "io = self._root._io".
_IO_LINE = re.compile(r"^\s*io = (.+?)\s*$", re.MULTILINE)
_CHAIN = re.compile(r"self((?:\.[A-Za-z_][A-Za-z0-9_]*)+)")


@lru_cache(maxsize=1024)
def _io_chain(getter: Any) -> tuple[str, ...] | None:
    """The attributes from ``self`` to the stream a generated instance reads from: None for its
    structure's own stream, () when it cannot be told."""
    try:
        text = inspect.getsource(getter)
    except (OSError, TypeError):
        return ()
    match = _IO_LINE.search(text)
    if match is None:
        return None
    chain = _CHAIN.fullmatch(match.group(1))
    return tuple(chain.group(1)[1:].split(".")) if chain else ()
