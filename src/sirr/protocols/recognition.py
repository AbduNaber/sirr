"""How a protocol's messages can be told apart: its ID checks and its size.

An ID check is a field whose value the schema requires (Kaitai ``valid`` with one
value, or ``contents``). The size is fixed when every field has a size known from the
schema alone; otherwise it depends on the message (counts, conditions) and is checked
for each datagram by reading it. A shared port (docs/DECISIONS.md, D-07) selects a
datagram's protocol with both; it does not decode a datagram first with a protocol whose
exact size is another (``exact_size``).
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml

_PRIMITIVE_BYTES = {"u1": 1, "s1": 1, "u2": 2, "s2": 2, "u4": 4, "s4": 4, "u8": 8, "s8": 8,
                    "f4": 4, "f8": 8}


@dataclass(slots=True)
class Recognition:
    checks: list[tuple[str, str]] = field(default_factory=list)  # (field path, required value)
    fixed_size: int | None = None  # bytes, when the schema alone fixes it
    # Where each check is in the schema (``/seq/0``, ``/types/header/seq/0``): a decoding
    # error names the rule that failed this way (TechnicalError.schema_path).
    places: list[str] = field(default_factory=list)
    # The fixed size when no datagram of another size can be read to its end: what the
    # size pre-check of a shared port uses. None also when a parse instance
    # can move where reading ends, or when one-byte elements fill up to byte N after a
    # part of variable size (when that part is longer than N, they are repeated a negative
    # number of times: none is read).
    exact_size: int | None = None

    @property
    def has_id(self) -> bool:
        return bool(self.checks)

    def describe(self) -> str:
        """``ID: kind = status; size: 17 bytes`` or ``no ID check; size: variable ...``."""
        ids = ("ID: " + ", ".join(f"{path} = {value}" for path, value in self.checks)
               if self.checks else "no ID check")
        size = (f"size: {self.fixed_size} bytes" if self.fixed_size is not None
                else "size: variable, checked for each datagram")
        return f"{ids}; {size}"


def recognition(schema: Path) -> Recognition:
    try:
        document = yaml.safe_load(schema.read_text(encoding="utf-8"))
    except (OSError, yaml.YAMLError):
        return Recognition()
    if not isinstance(document, dict):
        return Recognition()
    types = document.get("types") or {}
    result = Recognition()
    _collect_checks(document, types, "", result.checks, set(), "", result.places)
    types = types if isinstance(types, dict) else {}
    result.fixed_size = _size_bytes(document, types, exact=False)
    result.exact_size = _size_bytes(document, types, exact=True)
    return result


def _collect_checks(kind: dict[str, Any], types: dict[str, Any], prefix: str,
                    checks: list[tuple[str, str]], seen: set[str], place: str = "",
                    places: list[str] | None = None) -> None:
    places = places if places is not None else []
    for number, attribute in enumerate(kind.get("seq") or []):
        if not isinstance(attribute, dict) or "if" in attribute or "repeat" in attribute:
            continue  # a check on a field that is not always there once cannot identify
        name = attribute.get("id")
        path = f"{prefix}{name}" if name else prefix.rstrip(".")
        if "contents" in attribute:
            checks.append((path or "(unnamed)", _contents(attribute["contents"])))
            places.append(f"{place}/seq/{number}")
        valid = attribute.get("valid")
        if isinstance(valid, dict):
            valid = valid.get("eq")
        if valid is not None:
            checks.append((path, str(valid)))
            places.append(f"{place}/seq/{number}")
        nested = attribute.get("type")
        if name and isinstance(nested, str) and nested in types and nested not in seen:
            _collect_checks(types[nested], types, f"{path}.", checks, seen | {nested},
                            f"/types/{nested}", places)


def _contents(value: Any) -> str:
    if isinstance(value, str):
        return f'"{value}"'
    if isinstance(value, list):
        return " ".join(f"{item:02x}" if isinstance(item, int) else str(item) for item in value)
    return str(value)


# The types a type can name, its own local types first, then those of the types it is
# defined in, up to the root's (Kaitai looks names up in this order).
_Scope = tuple[dict[str, Any], ...]


def _size_bytes(document: dict[str, Any], types: dict[str, Any], exact: bool) -> int | None:
    """The bytes that every message has, when the schema alone fixes them.

    The size is counted in bits from the start of the message, as the generated parser
    reads: a byte read (an integer, ``size``, ``contents``) starts at the next byte; a bit
    field and a user type without ``size`` go on in the byte where the read before them
    stopped (the type shares the stream). With ``exact`` (``Recognition.exact_size``), no
    datagram of another size can be read to its end: the pre-check of a shared port leaves
    the protocol out for those without decoding them.
    """
    if exact and _has_parse_instance(document):
        return None  # it can read at the position where the message ends, and move it
    scope: _Scope = (types,)
    bits = _end_bit(document, scope, frozenset(), 0, root=True, exact=exact)
    return None if bits is None else (bits + 7) // 8


def _has_parse_instance(kind: Any) -> bool:
    if not isinstance(kind, dict):
        return False
    instances = kind.get("instances")
    if isinstance(instances, dict) and any(not isinstance(one, dict) or "value" not in one
                                           for one in instances.values()):
        return True
    types = kind.get("types")
    return isinstance(types, dict) and any(_has_parse_instance(one) for one in types.values())


_FILL = re.compile(r"^\s*(\d+)\s*-\s*_io\.pos\s*$")


def _fill_to(attribute: dict[str, Any]) -> tuple[int, bool] | None:
    """(N, repeated) for a read that fills the message up to byte N: ``size: N - _io.pos``,
    or one-byte elements repeated ``N - _io.pos`` times (``padding[N - $]`` / ``u8 fill[N - $]``)."""
    size = attribute.get("size")
    if isinstance(size, str) and "type" not in attribute and (match := _FILL.match(size)):
        return int(match.group(1)), False
    count = attribute.get("repeat-expr")
    if (attribute.get("repeat") == "expr" and isinstance(count, str)
            and attribute.get("type") in ("u1", "s1") and (match := _FILL.match(count))):
        return int(match.group(1)), True
    return None


def _end_bit(kind: dict[str, Any], scope: _Scope, seen: frozenset[int], position: int,
             root: bool = False, exact: bool = False) -> int | None:
    """The bit at which reading a type's seq from bit ``position`` stops, when the schema
    alone fixes it.

    In the root type, a read that fills the message up to byte N fixes the size so far to
    N bytes, whatever came before it (its position counts from the start of the message):
    ``size: N - _io.pos`` cannot be negative (the read fails). One-byte elements repeated
    ``N - _io.pos`` times are none when that is negative; with ``exact`` the size is thus
    fixed only when the part before it is.
    """
    at: int | None = position
    for attribute in kind.get("seq") or []:
        if not isinstance(attribute, dict):
            return None
        fill = _fill_to(attribute) if root and "if" not in attribute else None
        if fill is not None:
            end, repeated = fill
            if not (exact and repeated):
                at = end * 8
            elif at is not None and end - (at + 7) // 8 > 0:
                at = end * 8  # otherwise none is read, and nothing aligns
            continue
        if "if" in attribute or at is None:
            at = None
            continue
        count = 1
        if "repeat" in attribute:
            count = attribute.get("repeat-expr")
            if attribute["repeat"] != "expr" or not isinstance(count, int) or isinstance(count, bool) \
                    or count < 0:
                at = None
                continue
        if count == 0:
            continue  # nothing is read, and nothing aligns
        at = _read_end(attribute, scope, seen, at, count, exact)
    return at


def _align(position: int) -> int:
    return (position + 7) // 8 * 8


def _read_end(attribute: dict[str, Any], scope: _Scope, seen: frozenset[int], position: int,
              count: int, exact: bool) -> int | None:
    """The bit after ``count`` reads of one attribute from bit ``position``, or None."""
    if "contents" in attribute:
        contents = attribute["contents"]
        length = len(contents.encode()) if isinstance(contents, str) else (
            len(contents) if isinstance(contents, list)
            and all(isinstance(item, int) and not isinstance(item, bool) for item in contents) else None)
        return None if length is None else _align(position) + length * 8 * count
    if "size-eos" in attribute or "terminator" in attribute:
        return None
    if "size" in attribute:
        size = attribute["size"]
        if not isinstance(size, int) or isinstance(size, bool) or size < 0:
            return None
        return _align(position) + size * 8 * count
    kind = attribute.get("type")
    if not isinstance(kind, str):
        return None  # a switch, or bytes without a size
    base = kind[:-2] if kind[-2:] in ("be", "le") else kind
    if base in _PRIMITIVE_BYTES:
        return _align(position) + _PRIMITIVE_BYTES[base] * 8 * count
    if base[:1] == "b" and base[1:].isdigit():
        return position + int(base[1:]) * count
    found = _lookup(kind, scope)
    if found is None or id(found[0]) in seen:
        return None
    nested, nested_scope = found
    # What one element reads depends only on where in a byte it starts.
    lengths: dict[int, int] = {}
    for _ in range(count):
        phase = position % 8
        if phase not in lengths:
            end = _end_bit(nested, nested_scope, seen | {id(nested)}, position, exact=exact)
            if end is None:
                return None
            lengths[phase] = end - position
        position += lengths[phase]
    return position


def _lookup(name: str, scope: _Scope) -> tuple[dict[str, Any], _Scope] | None:
    """The type ``name`` names and the scope of its own names, or None (an imported type,
    a type with parameters, ``a::b``)."""
    for depth, types in enumerate(scope):
        found = types.get(name)
        if isinstance(found, dict):
            local = found.get("types")
            return found, ((local if isinstance(local, dict) else {}), *scope[depth:])
    return None
