"""Random messages for a Kaitai Struct schema (.ksy), to try a protocol without its device.

A message is written field by field in the schema's layout: byte order
(``meta/endian`` or a ``le``/``be`` suffix), bit order (``meta/bit-endian``),
fixed ``contents``, enums, strings, byte arrays, nested types, size-limited
substreams, ``if``, ``switch-on`` and ``repeat: expr`` / ``repeat: eos``.

Fields that other fields use as an array size or a byte size get small values
(at most ``max_count``), a field that ``switch-on`` looks at gets one of the
case values, and ``valid`` conditions are kept. All other fields get random
values of their type, unless ``fixed`` gives a value for them or ``choose``
returns one (``send`` uses it to follow a protocol's rules).

What the generator cannot write is refused with a message that names the
field and the construct (``repeat: until``, ``process``, positioned instances,
type parameters, a switching byte order). The monitoring runtime never uses
this module.
"""

from __future__ import annotations

import ast
import dataclasses
import random
import re
import struct
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from sirr.protocols.schema import SchemaError, read_schema

Value = Any
FieldPath = tuple[str | int, ...]  # field names and array indexes from the root type
WILDCARD = "*"
MAX_PAYLOAD_SIZE = 65507  # largest IPv4 UDP payload
MAX_BYTES = 16  # largest value of a field used as a byte size
# The message is refused as soon as it is larger, so its exact size is not known.
TOO_LARGE = (f"the message is larger than {MAX_PAYLOAD_SIZE:,} bytes (the most a UDP datagram holds); "
             "use --max-count or --set to make arrays smaller")

_INTEGERS = {"u1": (1, False), "u2": (2, False), "u4": (4, False), "u8": (8, False),
             "s1": (1, True), "s2": (2, True), "s4": (4, True), "s8": (8, True)}
_ENUM_REF = re.compile(r"\b([a-z_][a-z0-9_]*(?:::[a-z_][a-z0-9_]*)+)\b")
_TERNARY = re.compile(r"\?")


class GenerationError(Exception):
    """The schema uses something the generator cannot write; the message says what and where."""


@dataclass(frozen=True, slots=True)
class Sample:
    payload: bytes
    fields: dict[str, Value]  # by field id; enums and booleans as numbers
    valid: bool = True


@dataclass(slots=True)
class Leaf:
    """What ``choose`` is told about a field it may give a value for."""

    path: FieldPath
    kind: str  # integer, float, boolean, enum, string, bytes
    type_name: str
    minimum: int | None = None
    maximum: int | None = None
    enum_values: tuple[int, ...] = ()
    enum_names: tuple[tuple[str, int], ...] = ()  # name, number
    # The field decides which fields the message has: an array size, a switch-on, an if.
    layout: bool = False
    # The only values the schema allows (valid: eq or any-of); None: any in minimum..maximum.
    choices: tuple[Value, ...] | None = None


Chooser = Callable[[Leaf], Value | None]


class _Writer:
    """Bytes and bits as Kaitai reads them: a byte-aligned read starts a new byte.

    A message never gets smaller while it is made, so the writer stops as soon as the bytes
    made so far (``made``: its own and those of the streams around it) are more than a UDP
    datagram holds: a schema whose message would be huge is refused at once,
    without the rest being made.
    """

    def __init__(self, big_bits: bool, before: int = 0) -> None:
        self.data = bytearray()
        self._bit = 0
        self._big = big_bits
        self._before = before  # the bytes made before this stream, in the streams around it

    @property
    def made(self) -> int:
        return self._before + len(self.data)

    def align(self) -> None:
        self._bit = 0

    def fits(self, length: int) -> None:
        """Raise ``GenerationError`` if ``length`` more bytes are more than a datagram holds."""
        if self._before + len(self.data) + length > MAX_PAYLOAD_SIZE:
            raise GenerationError(TOO_LARGE)

    def write(self, data: bytes) -> None:
        self.align()
        self.data += data
        if self._before + len(self.data) > MAX_PAYLOAD_SIZE:
            raise GenerationError(TOO_LARGE)

    def bits(self, value: int, width: int) -> None:
        order = range(width - 1, -1, -1) if self._big else range(width)
        for index in order:
            if self._bit == 0:
                self.data.append(0)
                if self._before + len(self.data) > MAX_PAYLOAD_SIZE:
                    raise GenerationError(TOO_LARGE)
            if (value >> index) & 1:
                self.data[-1] |= 1 << (7 - self._bit if self._big else self._bit)
            self._bit = (self._bit + 1) % 8


@dataclass(slots=True)
class _Type:
    name: str
    spec: dict[str, Any]
    parent: _Type | None

    def find(self, name: str) -> _Type | None:
        parts = name.split("::")
        scope: _Type | None = self
        while scope is not None:
            found = scope._descend(parts)
            if found is not None:
                return found
            scope = scope.parent
        return None

    def _descend(self, parts: list[str]) -> _Type | None:
        current = self
        for part in parts:
            types = current.spec.get("types") or {}
            if part not in types:
                return None
            current = _Type(part, types[part] or {}, current)
        return current

    def enum(self, name: str) -> dict[int, str] | None:
        parts = name.split("::")
        scope: _Type | None = self
        while scope is not None:
            owner = scope if len(parts) == 1 else scope._descend(parts[:-1])
            if owner is not None:
                enums = owner.spec.get("enums") or {}
                if parts[-1] in enums:
                    return {int(k): (v.get("id") if isinstance(v, dict) else str(v))
                            for k, v in (enums[parts[-1]] or {}).items()}
            scope = scope.parent
        return None


@dataclass(slots=True)
class _Scope:
    values: dict[str, Value]
    parent: _Scope | None
    root: _Scope | None = None
    io_size: int | None = None
    io: _Writer | None = None  # the stream the type is read from, for _io.pos


@dataclass(slots=True)
class _Hints:
    """Per type: fields used as array or byte sizes, fields a switch looks at."""

    sizes: dict[str, set[str]] = field(default_factory=dict)  # type key -> field ids
    layout: dict[str, set[str]] = field(default_factory=dict)  # type key -> ids read by if or switch-on
    switches: dict[str, dict[str, list[str]]] = field(default_factory=dict)  # type key -> id -> case keys


class KsySampleGenerator:
    """Random messages for the root type of a .ksy schema."""

    def __init__(self, schema: Path | dict[str, Any], max_count: int = 3, seed: int | None = None,
                 fixed: Mapping[FieldPath, Value] | None = None, choose: Chooser | None = None) -> None:
        """``schema`` is the .ksy file, or its contents as ``read_schema`` gives them (not changed)."""
        if isinstance(schema, dict):
            data = schema
        else:
            try:
                data = read_schema(schema)
            except SchemaError as exc:
                raise GenerationError(str(exc)) from exc
        self._root = _Type(str(data["meta"].get("id", "root")), data, None)
        meta = data["meta"]
        self._endian = meta.get("endian")
        if isinstance(self._endian, dict):
            raise GenerationError("meta/endian: a switching byte order is not supported")
        self._big_bits = meta.get("bit-endian", "be") == "be"
        self._max_count = max_count
        self._random = random.Random(seed)
        self._fixed = list((fixed or {}).items())
        self._matched: set[FieldPath] = set()
        self._choose = choose
        # Told every value given to a number or boolean field: observe(leaf, value, chosen),
        # chosen False when choose could not have given it (--set).
        self._observe = getattr(choose, "observe", None)
        # Asked for the content of a text or bytes field: steady(path, make) gives the
        # content to write, ``make()`` a random one (choose then keeps it from message to message).
        self._steady = getattr(choose, "steady", None)
        self._hints = _Hints()
        self._collect_hints(self._root, set())

    # -- public ------------------------------------------------------------------

    def valid(self) -> Sample:
        writer = _Writer(self._big_bits)
        scope = _Scope({}, None)
        scope.root = scope
        self._type(self._root, writer, scope, (), last=True)  # GenerationError(TOO_LARGE) when too large
        return Sample(bytes(writer.data), _plain(scope.values))

    def unmatched(self) -> list[FieldPath]:
        """Fixed paths that matched no field in any message generated so far."""
        return [path for path, _ in self._fixed if path not in self._matched]

    # -- hints ---------------------------------------------------------------------

    def _collect_hints(self, kind: _Type, active: set[int]) -> None:
        if id(kind.spec) in active:
            return
        active = active | {id(kind.spec)}
        for attribute in kind.spec.get("seq") or []:
            if not isinstance(attribute, dict):
                continue
            for key in ("repeat-expr", "size"):
                expression = attribute.get(key)
                if isinstance(expression, str):
                    for chain in _chains(expression):
                        self._mark_size(kind, chain)
            type_spec = attribute.get("type")
            expressions = [str(attribute["if"])] if "if" in attribute else []
            if isinstance(type_spec, dict) and "switch-on" in type_spec:
                expressions.append(str(type_spec["switch-on"]))
            for expression in expressions:
                for chain in _chains(expression):
                    owner, name = self._owner(kind, chain)
                    if owner is not None:
                        self._hints.layout.setdefault(_key(owner), set()).add(name)
            if isinstance(type_spec, dict) and "switch-on" in type_spec:
                chain = _chains(str(type_spec["switch-on"]))
                if len(chain) == 1:
                    owner, name = self._owner(kind, chain[0])
                    if owner is not None:
                        cases = [str(k) for k in (type_spec.get("cases") or {}) if str(k) != "_"]
                        self._hints.switches.setdefault(_key(owner), {})[name] = cases
                for case in (type_spec.get("cases") or {}).values():
                    found = kind.find(str(case))
                    if found is not None:
                        self._collect_hints(found, active)
            elif isinstance(type_spec, str):
                found = kind.find(type_spec)
                if found is not None:
                    self._collect_hints(found, active)

    def _owner(self, kind: _Type, chain: list[str]) -> tuple[_Type | None, str]:
        """The type that holds the last field of ``a.b.c`` read from ``kind``, and its id."""
        current: _Type | None = kind
        for name in chain[:-1]:
            if current is None:
                return None, ""
            if name == "_parent":
                current = current.parent if current.parent is not None else None
                continue
            if name == "_root":
                current = self._root
                continue
            member = next((a for a in current.spec.get("seq") or [] if isinstance(a, dict)
                           and a.get("id") == name and isinstance(a.get("type"), str)
                           and "repeat" not in a), None)
            current = current.find(member["type"]) if member else None
        return current, chain[-1]

    def _mark_size(self, kind: _Type, chain: list[str]) -> None:
        owner, name = self._owner(kind, chain)
        if owner is not None:
            self._hints.sizes.setdefault(_key(owner), set()).add(name)

    # -- writing -------------------------------------------------------------------

    def _type(self, kind: _Type, writer: _Writer, scope: _Scope, path: FieldPath, last: bool) -> None:
        if kind.spec.get("params"):
            raise GenerationError(f"type {kind.name}: type parameters are not supported")
        for name, instance in (kind.spec.get("instances") or {}).items():
            if isinstance(instance, dict) and "pos" in instance:
                raise GenerationError(f"{_show(path + (name,))}: positioned instances are not supported")
        scope.io = writer
        attributes = [a for a in kind.spec.get("seq") or [] if isinstance(a, dict)]
        for number, attribute in enumerate(attributes):
            self._attribute(kind, attribute, writer, scope, path,
                            last=last and number == len(attributes) - 1)

    def _attribute(self, kind: _Type, attribute: dict[str, Any], writer: _Writer, scope: _Scope,
                   path: FieldPath, last: bool) -> None:
        name = str(attribute.get("id", f"_unnamed{len(scope.values)}"))
        here = path + (name,)
        if "process" in attribute:
            raise GenerationError(f"{_show(here)}: 'process' is not supported")
        if "if" in attribute and not self._evaluate(attribute["if"], scope, here):
            return
        repeat = attribute.get("repeat")
        if repeat is None:
            scope.values[name] = self._one(kind, attribute, writer, scope, here, last)
            return
        if repeat == "expr":
            count = int(self._evaluate(attribute.get("repeat-expr"), scope, here))
        elif repeat == "eos":
            if not last:
                raise GenerationError(f"{_show(here)}: 'repeat: eos' is supported only at the end")
            count = self._random.randint(0, self._max_count)
        else:
            raise GenerationError(f"{_show(here)}: 'repeat: {repeat}' is not supported")
        if count < 0 or count > 10000:
            raise GenerationError(f"{_show(here)}: {count} elements; use --set to choose a smaller size")
        scope.values[name] = [self._one(kind, attribute, writer, scope, here + (index,), last)
                              for index in range(count)]

    def _one(self, kind: _Type, attribute: dict[str, Any], writer: _Writer, scope: _Scope,
             path: FieldPath, last: bool) -> Value:
        if "contents" in attribute:
            data = _contents(attribute["contents"])
            writer.write(data)
            return data.hex()
        type_spec = attribute.get("type")
        if isinstance(type_spec, dict):
            selector = self._evaluate(type_spec.get("switch-on"), scope, path)
            cases = type_spec.get("cases") or {}
            chosen = next((case for key, case in cases.items() if str(key) != "_"
                           and self._evaluate(str(key), scope, path) == selector), cases.get("_"))
            if chosen is None:
                if "size" in attribute:
                    return self._bytes(attribute, writer, scope, path, last)
                raise GenerationError(f"{_show(path)}: no case of switch-on matches {selector!r}")
            type_spec = chosen
        size = attribute.get("size")
        if type_spec is None:
            if attribute.get("encoding") is not None:
                return self._string(attribute, writer, scope, path, last)
            return self._bytes(attribute, writer, scope, path, last)
        type_name = str(type_spec)
        if type_name in ("str", "strz"):
            return self._string(attribute, writer, scope, path, last, zero=type_name == "strz")
        primitive = self._primitive(kind, attribute, type_name, writer, scope, path)
        if primitive is not _NOT_PRIMITIVE:
            return primitive
        found = kind.find(type_name)
        if found is None:
            raise GenerationError(f"{_show(path)}: unknown type {type_name}")
        child = _Scope({}, scope, scope.root)
        if size is None and not attribute.get("size-eos"):
            self._type(found, writer, child, path, last)
            return child.values
        inner = _Writer(self._big_bits, writer.made)  # stops with the bytes around it too
        child.io_size = None
        self._type(found, inner, child, path, last=True)
        if size is None:
            writer.write(bytes(inner.data))
            return child.values
        length = int(self._evaluate(size, scope, path))
        if len(inner.data) > length:
            raise GenerationError(f"{_show(path)}: {type_name} needs {len(inner.data)} bytes, "
                                  f"but its size is {length}")
        writer.fits(length)  # before the padding is made
        writer.write(bytes(inner.data) + bytes(length - len(inner.data)))
        return child.values

    def _primitive(self, kind: _Type, attribute: dict[str, Any], name: str, writer: _Writer,
                   scope: _Scope, path: FieldPath) -> Value:
        enum = kind.enum(str(attribute["enum"])) if "enum" in attribute else None
        if "enum" in attribute and enum is None:
            raise GenerationError(f"{_show(path)}: unknown enum {attribute['enum']}")
        bits = re.fullmatch(r"b(\d+)(be|le)?", name)
        if bits:
            width = int(bits.group(1))
            if width == 1 and enum is None:
                leaf = Leaf(path, "boolean", name, 0, 1)
                value = self._value(kind, attribute, leaf, scope, path, lambda: self._random.random() < .5)
                writer.bits(int(bool(value)), 1)
                return bool(value)
            leaf = Leaf(path, "enum" if enum else "integer", name, 0, (1 << width) - 1,
                        tuple(k for k in (enum or {}) if 0 <= k < 1 << width),
                        tuple((v, k) for k, v in (enum or {}).items()))
            value = self._integer(kind, attribute, leaf, scope, path)
            writer.bits(int(value) & ((1 << width) - 1), width)
            return value
        base, suffix = (name[:-2], name[-2:]) if name[-2:] in ("le", "be") and len(name) > 2 else (name, None)
        if base in _INTEGERS:
            size, signed = _INTEGERS[base]
            order = self._order(suffix, size, path)
            low, high = (-(1 << (8 * size - 1)), (1 << (8 * size - 1)) - 1) if signed else (0, (1 << (8 * size)) - 1)
            leaf = Leaf(path, "enum" if enum else "integer", name, low, high,
                        tuple(k for k in (enum or {}) if low <= k <= high),
                        tuple((v, k) for k, v in (enum or {}).items()))
            value = int(self._integer(kind, attribute, leaf, scope, path))
            writer.write(value.to_bytes(size, "big" if order == "be" else "little", signed=signed))
            return value
        if base in ("f4", "f8"):
            order = self._order(suffix, 8, path)
            leaf = Leaf(path, "float", name)
            value = float(self._value(kind, attribute, leaf, scope, path,
                                      lambda: round(self._random.uniform(-1000, 1000), 3)))
            code = (">" if order == "be" else "<") + ("f" if base == "f4" else "d")
            data = struct.pack(code, value)
            writer.write(data)
            return struct.unpack(code, data)[0]
        return _NOT_PRIMITIVE

    def _order(self, suffix: str | None, size: int, path: FieldPath) -> str:
        order = suffix or self._endian
        if order is None and size > 1:
            raise GenerationError(f"{_show(path)}: no byte order (meta/endian or a le/be type)")
        return order or "be"

    def _integer(self, kind: _Type, attribute: dict[str, Any], leaf: Leaf, scope: _Scope,
                 path: FieldPath) -> int:
        name = path[-1] if isinstance(path[-1], str) else path[-2]
        key = _key(kind)
        if name in self._hints.sizes.get(key, set()):
            top = min(leaf.maximum if leaf.maximum is not None else self._max_count, self._max_count)
            leaf = dataclasses.replace(leaf, minimum=0, maximum=top)
            return int(self._value(kind, attribute, leaf, scope, path, lambda: self._random.randint(0, top),
                                   size_field=True))
        cases = self._hints.switches.get(key, {}).get(str(name))
        if cases:
            values = [int(self._evaluate(case, scope, path)) for case in cases]
            return int(self._value(kind, attribute, leaf, scope, path, lambda: self._random.choice(values)))
        if leaf.enum_values:
            return int(self._value(kind, attribute, leaf, scope, path,
                                   lambda: self._random.choice(leaf.enum_values)))
        low = leaf.minimum if leaf.minimum is not None else 0
        high = leaf.maximum if leaf.maximum is not None else 255
        return int(self._value(kind, attribute, leaf, scope, path, lambda: self._random.randint(low, high)))

    def _value(self, kind: _Type, attribute: dict[str, Any], leaf: Leaf, scope: _Scope, path: FieldPath,
               default: Callable[[], Value], size_field: bool = False) -> Value:
        name = path[-1] if isinstance(path[-1], str) else path[-2]
        leaf.layout = size_field or name in self._hints.layout.get(_key(kind), set())
        value, chosen, leaf = self._decide(kind, attribute, leaf, scope, path, default, size_field)
        if self._observe is not None:
            self._observe(leaf, value, chosen)
        return value

    def _decide(self, kind: _Type, attribute: dict[str, Any], leaf: Leaf, scope: _Scope, path: FieldPath,
                default: Callable[[], Value], size_field: bool) -> tuple[Value, bool, Leaf]:
        """The value, whether choose could have given it (not with --set), and the leaf as
        narrowed by a ``valid`` key."""
        fixed = self._fixed_value(path, kind, attribute)
        if fixed is not None:
            return fixed, False, leaf
        valid = attribute.get("valid")
        if valid is not None:
            # choose may pick, among the values the schema allows
            allowed = self._allowed(valid, leaf, scope, path)
            if self._choose is not None:
                chosen = self._choose(allowed)
                if chosen is not None and _within(chosen, allowed):
                    return chosen, True, allowed
            return self._valid(valid, leaf, scope, path), True, allowed
        if self._choose is not None:
            # an array size too: leaf.maximum is then the largest size allowed (max_count)
            chosen = self._choose(leaf)
            if chosen is not None and (not size_field or 0 <= int(chosen) <= (leaf.maximum or 0)):
                return chosen, True, leaf
        return default(), True, leaf

    def _allowed(self, valid: Any, leaf: Leaf, scope: _Scope, path: FieldPath) -> Leaf:
        """The leaf narrowed to the values a ``valid`` key allows."""
        if not isinstance(valid, dict):
            return dataclasses.replace(leaf, choices=(self._evaluate(valid, scope, path),))
        if "eq" in valid:
            return dataclasses.replace(leaf, choices=(self._evaluate(valid["eq"], scope, path),))
        if "any-of" in valid:
            return dataclasses.replace(leaf, choices=tuple(self._evaluate(item, scope, path)
                                                           for item in valid["any-of"]))
        low = self._evaluate(valid["min"], scope, path) if "min" in valid else leaf.minimum
        high = self._evaluate(valid["max"], scope, path) if "max" in valid else leaf.maximum
        return dataclasses.replace(leaf, minimum=low, maximum=high)

    def _valid(self, valid: Any, leaf: Leaf, scope: _Scope, path: FieldPath) -> Value:
        if not isinstance(valid, dict):
            return self._evaluate(valid, scope, path)
        if "eq" in valid:
            return self._evaluate(valid["eq"], scope, path)
        if "any-of" in valid:
            return self._evaluate(self._random.choice(valid["any-of"]), scope, path)
        low = self._evaluate(valid["min"], scope, path) if "min" in valid else leaf.minimum or 0
        high = self._evaluate(valid["max"], scope, path) if "max" in valid else (
            leaf.maximum if leaf.maximum is not None else low + 255)
        if leaf.kind == "float":
            return self._random.uniform(float(low), float(high))
        return self._random.randint(int(low), int(high))

    def _fixed_value(self, path: FieldPath, kind: _Type, attribute: dict[str, Any]) -> Value | None:
        for pattern, value in self._fixed:
            if _path_matches(pattern, path):
                self._matched.add(pattern)
                if isinstance(value, str) and "enum" in attribute:
                    names = {v: k for k, v in (kind.enum(str(attribute["enum"])) or {}).items()}
                    if value in names:
                        return names[value]
                return value
        return None

    def _string(self, attribute: dict[str, Any], writer: _Writer, scope: _Scope, path: FieldPath,
                last: bool, zero: bool = False) -> str:
        encoding = str(attribute.get("encoding", "ASCII"))
        size = attribute.get("size")
        alphabet = "ABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789"
        fixed = None
        for pattern, value in self._fixed:
            if _path_matches(pattern, path):
                self._matched.add(pattern)
                fixed = str(value)
        valid = attribute.get("valid")
        if fixed is None and valid is not None and not isinstance(valid, dict):
            fixed = str(self._evaluate(valid, scope, path))  # an ID check: the one value
        def random_text(length: int) -> str:
            return "".join(self._random.choice(alphabet) for _ in range(length))

        def made(length: int) -> str:
            if self._steady is None:
                return random_text(length)
            return str(self._steady(path, lambda: random_text(length)))

        if size is not None:
            length = int(self._evaluate(size, scope, path))
            writer.fits(length)  # before the text is made
            text = fixed if fixed is not None else made(length)
            data = text.encode(encoding)[:length]
            writer.write(data + bytes(length - len(data)))
            return data.decode(encoding).rstrip("\0")
        terminator = 0 if zero else attribute.get("terminator")
        text = fixed if fixed is not None else made(self._random.randint(0, 8))
        if terminator is None:
            if attribute.get("size-eos") and last:
                writer.write(text.encode(encoding))
                return text
            raise GenerationError(f"{_show(path)}: a string needs a size, a terminator or size-eos")
        writer.write(text.encode(encoding) + bytes([int(terminator)]))
        return text

    def _bytes(self, attribute: dict[str, Any], writer: _Writer, scope: _Scope, path: FieldPath,
               last: bool) -> str:
        size = attribute.get("size")
        if size is None:
            if attribute.get("size-eos") and last:
                length = self._random.randint(0, MAX_BYTES)
            else:
                raise GenerationError(f"{_show(path)}: bytes need a size or size-eos")
        else:
            length = int(self._evaluate(size, scope, path))
        fixed = None
        for pattern, value in self._fixed:
            if _path_matches(pattern, path):
                self._matched.add(pattern)
                fixed = bytes.fromhex(str(value).replace(" ", ""))
        def random_data() -> bytes:
            return bytes(self._random.randrange(256) for _ in range(length))

        writer.fits(length)  # before the bytes are made
        if fixed is not None:
            data = fixed[:length].ljust(length, b"\0")
        elif self._steady is not None:
            data = bytes(self._steady(path, random_data))[:length].ljust(length, b"\0")
        else:
            data = random_data()
        writer.write(data)
        return data.hex()

    # -- expressions ---------------------------------------------------------------

    def _evaluate(self, expression: Any, scope: _Scope, path: FieldPath) -> Value:
        if isinstance(expression, (int, float, bool)):
            return expression
        if expression is None:
            raise GenerationError(f"{_show(path)}: an expression is missing")
        text = str(expression)
        if _TERNARY.search(text):
            raise GenerationError(f"{_show(path)}: the expression '{text}' uses '? :', not supported")
        text = _ENUM_REF.sub(lambda m: str(self._enum_value(m.group(1), path)), text)
        text = re.sub(r"\band\b", " and ", text)
        try:
            tree = ast.parse(text.replace("/", "//") if "/" in text else text, mode="eval")
        except SyntaxError:
            raise GenerationError(f"{_show(path)}: cannot read the expression '{expression}'") from None
        return _Evaluator(scope, path, str(expression)).visit(tree.body)

    def _enum_value(self, reference: str, path: FieldPath) -> int:
        *enum_parts, member = reference.split("::")
        values = self._root.enum("::".join(enum_parts))
        if values is None:
            for kind in _all_types(self._root):
                values = kind.enum("::".join(enum_parts))
                if values is not None:
                    break
        if values is None:
            raise GenerationError(f"{_show(path)}: unknown enum in '{reference}'")
        for number, name in values.items():
            if name == member:
                return number
        raise GenerationError(f"{_show(path)}: {reference} is not a value of the enum")


_NOT_PRIMITIVE = object()


class _Evaluator(ast.NodeVisitor):
    """The part of the Kaitai expression language that sizes and conditions use."""

    _BINARY = {ast.Add: lambda a, b: a + b, ast.Sub: lambda a, b: a - b, ast.Mult: lambda a, b: a * b,
               ast.FloorDiv: lambda a, b: a // b, ast.Mod: lambda a, b: a % b,
               ast.LShift: lambda a, b: a << b, ast.RShift: lambda a, b: a >> b,
               ast.BitAnd: lambda a, b: a & b, ast.BitOr: lambda a, b: a | b, ast.BitXor: lambda a, b: a ^ b}
    _COMPARE = {ast.Eq: lambda a, b: a == b, ast.NotEq: lambda a, b: a != b, ast.Lt: lambda a, b: a < b,
                ast.LtE: lambda a, b: a <= b, ast.Gt: lambda a, b: a > b, ast.GtE: lambda a, b: a >= b}

    def __init__(self, scope: _Scope, path: FieldPath, text: str) -> None:
        self._scope, self._path, self._text = scope, path, text

    def generic_visit(self, node: ast.AST) -> Any:
        raise GenerationError(f"{_show(self._path)}: the expression '{self._text}' is not supported")

    def visit_Constant(self, node: ast.Constant) -> Any:
        return node.value

    def visit_Name(self, node: ast.Name) -> Any:
        if node.id == "true":
            return True
        if node.id == "false":
            return False
        return self._lookup(self._scope, node.id)

    def _lookup(self, scope: _Scope | None, name: str) -> Any:
        if scope is None:
            raise GenerationError(f"{_show(self._path)}: '{name}' in '{self._text}' is not known yet")
        if name == "_parent":
            return scope.parent
        if name == "_root":
            return scope.root
        if name == "_io":
            if scope.io is None:
                raise GenerationError(f"{_show(self._path)}: '_io' in '{self._text}' is not supported")
            return {"pos": len(scope.io.data)}
        if name in scope.values:
            return scope.values[name]
        raise GenerationError(f"{_show(self._path)}: '{name}' in '{self._text}' is not known yet")

    def visit_Attribute(self, node: ast.Attribute) -> Any:
        base = self.visit(node.value)
        if node.attr in ("length", "size") and isinstance(base, (list, str, bytes, dict)):
            return len(base)
        if node.attr == "to_i":
            return int(base)
        if isinstance(base, _Scope):
            return self._lookup(base, node.attr)
        if isinstance(base, dict) and node.attr in base:
            return base[node.attr]
        raise GenerationError(f"{_show(self._path)}: '{node.attr}' in '{self._text}' is not known")

    def visit_Subscript(self, node: ast.Subscript) -> Any:
        return self.visit(node.value)[self.visit(node.slice)]

    def visit_BinOp(self, node: ast.BinOp) -> Any:
        operation = self._BINARY.get(type(node.op))
        if operation is None:
            return self.generic_visit(node)
        return operation(self.visit(node.left), self.visit(node.right))

    def visit_UnaryOp(self, node: ast.UnaryOp) -> Any:
        value = self.visit(node.operand)
        if isinstance(node.op, ast.USub):
            return -value
        if isinstance(node.op, ast.Not):
            return not value
        if isinstance(node.op, ast.Invert):
            return ~value
        return self.generic_visit(node)

    def visit_BoolOp(self, node: ast.BoolOp) -> Any:
        values = [self.visit(value) for value in node.values]
        return all(values) if isinstance(node.op, ast.And) else any(values)

    def visit_Compare(self, node: ast.Compare) -> Any:
        left = self.visit(node.left)
        for op, right_node in zip(node.ops, node.comparators, strict=True):
            right = self.visit(right_node)
            operation = self._COMPARE.get(type(op))
            if operation is None or not operation(left, right):
                return False if operation is not None else self.generic_visit(node)
            left = right
        return True


def _chains(expression: str) -> list[list[str]]:
    """The dotted names an expression reads: ``a.b`` -> [["a", "b"]]; enum references left out."""
    text = _ENUM_REF.sub("0", expression)
    try:
        tree = ast.parse(text, mode="eval")
    except SyntaxError:
        return []
    chains: list[list[str]] = []

    def chain(node: ast.AST) -> list[str] | None:
        if isinstance(node, ast.Name):
            return [node.id]
        if isinstance(node, ast.Attribute):
            inner = chain(node.value)
            return inner + [node.attr] if inner is not None else None
        return None

    for node in ast.walk(tree):
        if isinstance(node, (ast.Name, ast.Attribute)):
            found = chain(node)
            if found and found[-1] not in ("length", "size", "to_i") and found[0] not in ("true", "false"):
                chains.append(found)
    # keep the longest chain of each start: a.b.c rather than a.b and a
    longest = []
    for found in chains:
        if not any(other != found and other[:len(found)] == found for other in chains):
            longest.append(found)
    return longest


def _within(value: Value, leaf: Leaf) -> bool:
    if leaf.choices is not None:
        return any(value == choice for choice in leaf.choices)
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return True
    return (leaf.minimum is None or value >= leaf.minimum) and (leaf.maximum is None or value <= leaf.maximum)


def _all_types(kind: _Type) -> list[_Type]:
    found = [kind]
    for name, spec in (kind.spec.get("types") or {}).items():
        found += _all_types(_Type(name, spec or {}, kind))
    return found


def _key(kind: _Type) -> str:
    names = []
    current: _Type | None = kind
    while current is not None:
        names.append(current.name)
        current = current.parent
    return "::".join(reversed(names))


def _contents(value: Any) -> bytes:
    if isinstance(value, str):
        return value.encode("utf-8")
    if isinstance(value, list):
        out = bytearray()
        for item in value:
            out += item.encode("utf-8") if isinstance(item, str) else bytes([int(item)])
        return bytes(out)
    return bytes([int(value)])


def _path_matches(pattern: FieldPath, path: FieldPath) -> bool:
    return len(pattern) == len(path) and all(
        p == WILDCARD and isinstance(q, int) or p == q for p, q in zip(pattern, path, strict=True))


def _show(path: FieldPath) -> str:
    text = ""
    for part in path:
        text += f"[{part}]" if isinstance(part, int) else (f".{part}" if text else part)
    return text or "the message"


def _plain(value: Value) -> Value:
    if isinstance(value, _Scope):
        return _plain(value.values)
    if isinstance(value, dict):
        return {k: _plain(v) for k, v in value.items()}
    if isinstance(value, list):
        return [_plain(v) for v in value]
    return value
