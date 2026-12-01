"""Random sample payloads for an ImHex pattern, to test a converted schema with.

The payloads follow the layout the converter assumes (see ``ksy.py``): members of
bitfields, nested bitfields and the elements of bitfield arrays are packed bit by
bit; every member of a struct starts at a byte boundary. Fields used in array
sizes get small values so that payloads stay small, all other fields random
values of their full width; chosen fields can be given fixed values instead,
for example the array sizes of a message to get a payload of its size.

Invalid payloads are valid ones that are cut short or that declare more array
elements than they contain.
"""

from __future__ import annotations

import ast
import random
from collections.abc import Mapping
from dataclasses import dataclass, field
from struct import pack

from hexpat2ksy.ksy import kaitai_id
from hexpat2ksy.lexer import CHAR, IDENT, NUMBER, OP, STRING, Token
from hexpat2ksy.model import (
    FieldMember,
    Member,
    PaddingMember,
    Pattern,
    StructDef,
    TypeRef,
    UnsupportedMember,
)

MAX_PAYLOAD_SIZE = 65507  # largest IPv4 UDP payload
WILDCARD = "*"  # in a fixed path: every array index

_INTEGER_TYPES = {
    "u8": (1, False), "u16": (2, False), "u32": (4, False), "u64": (8, False),
    "s8": (1, True), "s16": (2, True), "s32": (4, True), "s64": (8, True),
}
_FLOAT_TYPES = {"float": (4, "f"), "double": (8, "d")}
_PYTHON_OPERATORS = {"&&": " and ", "||": " or ", "!": " not ", "/": "//"}
_ARITHMETIC = frozenset(
    {"+", "-", "*", "%", "<<", ">>", "&", "|", "^", "==", "!=", "<", "<=", ">", ">=",
     "(", ")", "~"}
)

Value = int | float | bool | str | list["Value"] | dict[str, "Value"]


class SampleError(Exception):
    """The pattern uses a construct the generator does not support."""


@dataclass(frozen=True, slots=True)
class Sample:
    payload: bytes
    fields: dict[str, Value]  # by ImHex name; enums and bools as numbers
    valid: bool = True


@dataclass(slots=True)
class _Count:
    bit_offset: int
    bits: int


class _Writer:
    def __init__(self, bit_order: str) -> None:
        self._data = bytearray()
        self._bit = 0  # bits used in the last byte; 0 = byte-aligned
        self._msb_first = bit_order == "msb"

    @property
    def data(self) -> bytes:
        return bytes(self._data)

    @property
    def bit_offset(self) -> int:
        return len(self._data) * 8 - (8 - self._bit) % 8

    def align(self) -> None:
        self._bit = 0

    def bits(self, value: int, width: int) -> None:
        order = range(width - 1, -1, -1) if self._msb_first else range(width)
        for index in order:
            if self._bit == 0:
                self._data.append(0)
            if (value >> index) & 1:
                shift = 7 - self._bit if self._msb_first else self._bit
                self._data[-1] |= 1 << shift
            self._bit = (self._bit + 1) % 8

    def bytes(self, data: bytes) -> None:
        self.align()
        self._data += data

    def overwrite_bits(self, data: bytearray, bit_offset: int, width: int, value: int) -> None:
        for index in range(width):
            position = bit_offset + index
            bit = (value >> (width - 1 - index if self._msb_first else index)) & 1
            byte, within = divmod(position, 8)
            shift = 7 - within if self._msb_first else within
            data[byte] = (data[byte] & ~(1 << shift)) | (bit << shift)


@dataclass(slots=True)
class _Scope:
    values: dict[str, Value]
    parent: _Scope | None = None
    counts: dict[str, int] = field(default_factory=dict)  # value choices for size fields


@dataclass(slots=True)
class _Run:
    """State of generating one payload."""

    writer: _Writer
    max_count: int
    counts: list[_Count] = field(default_factory=list)


FieldPath = tuple[str | int, ...]  # field names and array indexes from the top-level struct


class SampleGenerator:
    """Generates payloads for the struct placed at the top level of a pattern.

    ``fixed`` maps field paths to values used instead of generated ones. A path
    consists of field names (ImHex or Kaitai spelling) and array indexes, where
    ``"*"`` matches every index: ``("aisles", "*", "shelf_count")`` is ``aisles[*].shelf_count``.
    """

    def __init__(
        self, pattern: Pattern, bit_order: str = "msb", max_count: int = 3,
        seed: int | None = None, fixed: Mapping[FieldPath, int] | None = None,
    ) -> None:
        if pattern.root is None:
            raise SampleError("the pattern has no top-level placement such as 'Type x @ 0x00;'")
        root = pattern.structs.get(self._resolve_in(pattern, pattern.root).name)
        if root is None:
            raise SampleError(f"the top-level placement '{pattern.root.name}' is not a struct")
        self._pattern = pattern
        self._root = root
        self._bit_order = bit_order
        self._max_count = max_count
        self._random = random.Random(seed)
        self._size_fields = {
            struct.name: self._size_fields_of(struct) for struct in pattern.structs.values()
        }
        for struct in pattern.structs.values():  # sizes read from a member struct: header.count
            for chain in self._member_chains(struct):
                self._add_nested_size_field(struct, chain)
        self._fixed = [(_kaitai_path(path), path, value) for path, value in (fixed or {}).items()]
        self._matched: set[FieldPath] = set()

    def valid(self) -> Sample:
        sample, _ = self._generate()
        return sample

    def invalid(self) -> Sample:
        """A payload that is cut short or declares more array elements than it contains."""
        sample, counts = self._generate()
        data = bytearray(sample.payload)
        if counts and self._random.random() < 0.5:
            count = max(counts, key=lambda c: c.bits)
            _Writer(self._bit_order).overwrite_bits(data, count.bit_offset, count.bits,
                                                    (1 << count.bits) - 1)
        else:
            del data[self._random.randrange(len(data)):]
        return Sample(bytes(data), sample.fields, valid=False)

    def unmatched(self) -> list[FieldPath]:
        """Fixed paths that matched no field in any payload generated so far."""
        return [path for _, path, _ in self._fixed if path not in self._matched]

    # Generation -------------------------------------------------------------

    def _generate(self) -> tuple[Sample, list[_Count]]:
        max_count = self._max_count
        while True:
            run = _Run(_Writer(self._bit_order), max_count)
            self._current = run
            fields = self._struct(self._root, None, run, ())
            size = len(run.writer.data)
            if size <= MAX_PAYLOAD_SIZE:
                return Sample(run.writer.data, fields), run.counts
            if max_count == 0:
                raise SampleError(f"a message has {size} bytes, more than a UDP datagram holds "
                                  f"({MAX_PAYLOAD_SIZE}); choose smaller fixed sizes")
            max_count //= 2  # nested arrays grow quickly; retry with fewer elements

    def _struct(
        self, struct: StructDef, parent: _Scope | None, run: _Run, path: FieldPath
    ) -> dict[str, Value]:
        scope = _Scope({}, parent)
        for name in self._size_fields[struct.name]:
            scope.counts[name] = self._random.randint(0, run.max_count)
        bit_struct = self._is_bit_struct(struct)
        for member in struct.members:
            if not bit_struct:
                run.writer.align()  # ImHex starts every struct member at a byte boundary
            self._member(member, scope, run, bit_struct, path)
        if not bit_struct:
            run.writer.align()
        return scope.values

    def _member(
        self, member: Member, scope: _Scope, run: _Run, bit_struct: bool, path: FieldPath
    ) -> None:
        writer = run.writer
        if isinstance(member, UnsupportedMember):
            raise SampleError(f"line {member.token.line}: {member.construct} is not supported")
        if not all(self._evaluate(condition, scope) for condition in member.conditions):
            return
        if isinstance(member, PaddingMember):
            if member.bits is not None:
                writer.bits(0, member.bits)
            else:
                assert member.size is not None
                writer.bytes(bytes(int(self._evaluate(member.size, scope))))
            return

        field_path = (*path, member.name)
        if member.bits is not None:
            if member.count is not None:
                raise SampleError(f"line {member.token.line}: array of bit members")
            value = self._fixed_value(field_path, member, 0, (1 << member.bits) - 1)
            if value is None:
                value = self._checked_value(member)
            if member.name in scope.counts:
                run.counts.append(_Count(writer.bit_offset, member.bits))
                value = scope.counts[member.name] if value is None else value
            elif value is None:
                value = self._bit_value(member)
            writer.bits(value, member.bits)
            scope.values[member.name] = value
            return

        assert member.type is not None
        type_ref = self._resolve(member.type)
        if type_ref.name == "char":
            length = 1 if member.count is None else int(self._evaluate(member.count, scope))
            checked = self._checked_value(member)
            text = checked if isinstance(checked, str) and len(checked) == length else "".join(
                self._random.choice("ABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789") for _ in range(length))
            writer.bytes(text.encode("ascii"))
            scope.values[member.name] = text
            return
        nested = self._pattern.structs.get(type_ref.name)
        if member.count is None:
            if nested is not None:
                scope.values[member.name] = self._struct(nested, scope, run, field_path)
                if not bit_struct and self._is_bit_struct(nested):
                    writer.align()
            else:
                scope.values[member.name] = self._scalar(member, type_ref, scope, run, field_path)
            return
        length = int(self._evaluate(member.count, scope))
        elements: list[Value] = []
        for index in range(length):
            element_path = (*field_path, index)
            if nested is not None:
                elements.append(self._struct(nested, scope, run, element_path))
            else:
                elements.append(self._scalar(member, type_ref, None, run, element_path))
        if nested is not None and not bit_struct and self._is_bit_struct(nested):
            writer.align()  # elements of a bitfield array are packed, the array is not
        scope.values[member.name] = elements

    def _scalar(
        self, member: FieldMember, type_ref: TypeRef, scope: _Scope | None, run: _Run,
        path: FieldPath,
    ) -> Value:
        writer = run.writer
        name = type_ref.name
        endian = type_ref.endian or self._pattern.endian or "le"
        order = ">" if endian == "be" else "<"
        enum = self._pattern.enums.get(name)
        if name in _INTEGER_TYPES or enum is not None or name == "bool":
            if enum is not None:
                base = self._resolve(enum.base)
                endian = type_ref.endian or base.endian or self._pattern.endian or "le"
                size, signed = _INTEGER_TYPES[base.name]
            else:
                size, signed = _INTEGER_TYPES.get(name, (1, False))
            bits = size * 8
            low, high = ((-(1 << (bits - 1)), (1 << (bits - 1)) - 1) if signed
                         else (0, (1 << bits) - 1))
            value = self._fixed_value(path, member, low, high)
            if value is None and member.count is None:
                checked = self._checked_value(member)
                value = checked if isinstance(checked, int) else None
            writer.align()
            if scope is not None and member.name in scope.counts:
                run.counts.append(_Count(writer.bit_offset, bits))
                value = scope.counts[member.name] if value is None else value
            elif value is not None:
                pass
            elif enum is not None:
                values = [value for _, value in enum.values]
                value = self._random.choice(values) if values else 0
            elif name == "bool":
                value = self._random.randint(0, 1)
            else:
                value = self._random.randint(low, high)
            writer.bytes(value.to_bytes(size, "big" if endian == "be" else "little",
                                        signed=signed))
            return value
        if name in _FLOAT_TYPES:
            size, code = _FLOAT_TYPES[name]
            number = self._random.randint(-4000, 4000) / 4  # exactly representable
            writer.bytes(pack(order + code, number))
            return number
        raise SampleError(f"line {member.token.line}: type '{name}' is not supported")

    def _fixed_value(
        self, path: FieldPath, member: FieldMember, low: int, high: int
    ) -> int | None:
        """The fixed value for a field, if any; the last matching path wins."""
        result = None
        current = _kaitai_path(path)
        for pattern, original, value in self._fixed:
            if len(pattern) == len(current) and all(
                (expected == WILDCARD and isinstance(actual, int)) or expected == actual
                for expected, actual in zip(pattern, current)
            ):
                if not low <= value <= high:
                    raise SampleError(f"{_format_path(original)} = {value} does not fit "
                                      f"{member.name} (line {member.token.line}): "
                                      f"{low} to {high}")
                self._matched.add(original)
                result = value
        return result

    def _checked_value(self, member: FieldMember) -> int | str | None:
        """The value that a ``std::assert`` on the member requires, if any."""
        literal = member.valid
        if literal is None:
            return None
        if len(literal) == 3:
            return self._enum_value(literal[0].value, literal[2])
        token = literal[-1]
        if token.kind in (STRING, CHAR):
            try:
                text = ast.literal_eval(token.value)
            except (ValueError, SyntaxError):
                return None
            if token.kind == CHAR and not (member.type is not None
                                           and self._resolve(member.type).name == "char"):
                return ord(text) if isinstance(text, str) and len(text) == 1 else None
            return text if isinstance(text, str) else None
        number = int(self._evaluate([token], _Scope({}, None)))
        return -number if len(literal) == 2 else number

    def _bit_value(self, member: FieldMember) -> int:
        assert member.bits is not None
        if member.type is not None:
            type_ref = self._resolve(member.type)
            if type_ref.name == "bool":
                return self._random.randint(0, 1)
            enum = self._pattern.enums.get(type_ref.name)
            if enum is not None:
                fitting = [value for _, value in enum.values if 0 <= value < 1 << member.bits]
                if fitting:
                    return self._random.choice(fitting)
        return self._random.getrandbits(member.bits)

    # Expressions ------------------------------------------------------------

    def _evaluate(self, tokens: list[Token], scope: _Scope) -> int | bool:
        """Evaluate an ImHex expression of numbers, operators, fields and enum constants."""
        parts: list[str] = []
        index = 0
        while index < len(tokens):
            token = tokens[index]
            if token.kind == NUMBER:
                text = token.value.replace("'", "").replace("_", "").rstrip("uUlL")
                parts.append(str(int(text, 0) if not text.isdigit() else int(text, 10)))
            elif token.kind == IDENT and token.value in ("true", "false"):
                parts.append(str(token.value == "true"))
            elif token.kind == IDENT and index + 2 < len(tokens) and tokens[index + 1].is_op("::"):
                parts.append(str(self._enum_value(token.value, tokens[index + 2])))
                index += 2
            elif token.kind == IDENT:
                path = [token.value]
                while (index + 2 < len(tokens) and tokens[index + 1].is_op(".")
                       and tokens[index + 2].kind == IDENT):
                    path.append(tokens[index + 2].value)
                    index += 2
                parts.append(str(int(self._lookup(path, scope, token))))
            elif token.kind == OP and token.value == "$":
                parts.append(str(len(self._current.writer.data)))  # the current offset
            elif token.kind == OP and token.value in _PYTHON_OPERATORS:
                parts.append(_PYTHON_OPERATORS[token.value])
            elif token.kind == OP and token.value in _ARITHMETIC:
                parts.append(f" {token.value} ")
            else:
                raise SampleError(f"line {token.line}: '{token.value}' in an expression")
            index += 1
        # Only numbers and operators are left, so evaluating the text runs no other code.
        result = eval("".join(parts), {"__builtins__": {}}, {})  # noqa: S307
        return result if isinstance(result, bool) else int(result)

    def _lookup(self, path: list[str], scope: _Scope, token: Token) -> Value:
        current: _Scope | None = scope
        while path[0] == "parent":
            current = current.parent if current is not None else None
            path = path[1:]
        if current is None or not path or path[0] not in current.values:
            raise SampleError(f"line {token.line}: '{token.value}' is not a field read before")
        value: Value = current.values[path[0]]
        for name in path[1:]:
            if not isinstance(value, dict) or name not in value:
                raise SampleError(f"line {token.line}: '{'.'.join(path)}' is not a field")
            value = value[name]
        if not isinstance(value, (int, bool)):
            raise SampleError(f"line {token.line}: '{'.'.join(path)}' is not a number")
        return value

    def _enum_value(self, enum_name: str, member: Token) -> int:
        enum = self._pattern.enums.get(enum_name)
        values = dict(enum.values) if enum is not None else {}
        if member.value not in values:
            raise SampleError(f"line {member.line}: unknown constant {enum_name}::{member.value}")
        return values[member.value]

    # Structure --------------------------------------------------------------

    def _size_fields_of(self, struct: StructDef) -> set[str]:
        """Names of the fields of a struct used in array sizes, its own or its children's."""
        names: set[str] = set()
        for member in struct.members:
            if isinstance(member, FieldMember) and member.count is not None:
                names |= _references(member.count, parents=0)
            elif isinstance(member, PaddingMember) and member.size is not None:
                names |= _references(member.size, parents=0)
            if isinstance(member, FieldMember) and member.type is not None:
                child = self._pattern.structs.get(self._resolve(member.type).name)
                for grandchild in child.members if child is not None else []:
                    if isinstance(grandchild, FieldMember) and grandchild.count is not None:
                        names |= _references(grandchild.count, parents=1)
        return names

    def _member_chains(self, struct: StructDef) -> list[list[str]]:
        chains: list[list[str]] = []
        for member in struct.members:
            if isinstance(member, FieldMember) and member.count is not None:
                chains += _chains(member.count)
            elif isinstance(member, PaddingMember) and member.size is not None:
                chains += _chains(member.size)
        return chains

    def _add_nested_size_field(self, struct: StructDef, chain: list[str]) -> None:
        """Make ``b`` of ``a.b`` a size field of the struct that member ``a`` has as its type."""
        current: StructDef | None = struct
        for name in chain[:-1]:
            member = next((m for m in current.members if isinstance(m, FieldMember)
                           and m.name == name and m.type is not None), None) if current else None
            if member is None or member.count is not None:
                return  # not a single member struct: an array element has no one size
            current = self._pattern.structs.get(self._resolve(member.type).name)
        if current is not None and current is not struct:
            self._size_fields[current.name].add(chain[-1])

    def _is_bit_struct(self, struct: StructDef) -> bool:
        if struct.kind == "bitfield":
            return True
        return bool(struct.members) and all(
            (isinstance(m, FieldMember) and m.bits is not None and m.count is None)
            or (isinstance(m, PaddingMember) and m.bits is not None)
            for m in struct.members
        )

    def _resolve(self, type_ref: TypeRef) -> TypeRef:
        return self._resolve_in(self._pattern, type_ref)

    @staticmethod
    def _resolve_in(pattern: Pattern, type_ref: TypeRef) -> TypeRef:
        seen: set[str] = set()
        current = type_ref
        while current.name in pattern.aliases and current.name not in seen:
            seen.add(current.name)
            target = pattern.aliases[current.name]
            current = TypeRef(target.name, current.endian or target.endian)
        return current


def _references(tokens: list[Token], parents: int) -> set[str]:
    """Field names an expression reads, ``parents`` levels up (``parent.x`` for 1)."""
    names: set[str] = set()
    for index, token in enumerate(tokens):
        if token.kind != IDENT or (index > 0 and tokens[index - 1].is_op(".", "::")):
            continue  # not the start of a name
        depth, chain = 0, index
        while (tokens[chain].value == "parent" and chain + 2 < len(tokens)
               and tokens[chain + 1].is_op(".") and tokens[chain + 2].kind == IDENT):
            depth, chain = depth + 1, chain + 2
        name = tokens[chain].value
        following = tokens[chain + 1] if chain + 1 < len(tokens) else None
        if (depth == parents and name not in ("parent", "true", "false")
                and not (following is not None and following.is_op("::", "("))):
            names.add(name)
    return names


def _chains(tokens: list[Token]) -> list[list[str]]:
    """Dotted names an expression reads from its own struct's members: ``header.count``."""
    chains: list[list[str]] = []
    index = 0
    while index < len(tokens):
        token = tokens[index]
        if token.kind != IDENT or token.value == "parent" or (
                index > 0 and tokens[index - 1].is_op(".", "::")):
            index += 1
            continue
        chain = [token.value]
        while (index + 2 < len(tokens) and tokens[index + 1].is_op(".")
               and tokens[index + 2].kind == IDENT):
            index += 2
            chain.append(tokens[index].value)
        if len(chain) > 1:
            chains.append(chain)
        index += 1
    return chains


def _kaitai_path(path: FieldPath) -> FieldPath:
    return tuple(kaitai_id(part) if isinstance(part, str) and part != WILDCARD else part
                 for part in path)


def _format_path(path: FieldPath) -> str:
    text = ""
    for part in path:
        if isinstance(part, int) or part == WILDCARD:
            text += f"[{part}]"
        else:
            text += f".{part}" if text else part
    return text
