"""Parsed representation of the supported ImHex pattern subset, and conversion findings."""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum

from hexpat2ksy.lexer import Token


class Severity(Enum):
    UNSUPPORTED = "unsupported"  # not converted: the draft is incomplete at this point
    REVIEW = "review"  # converted with an assumption or a semantic difference to check
    IGNORED = "ignored"  # no effect on the binary layout (presentation, metadata)


@dataclass(frozen=True, slots=True)
class Finding:
    severity: Severity
    line: int
    column: int
    construct: str
    message: str


@dataclass(frozen=True, slots=True)
class TypeRef:
    name: str
    endian: str | None = None  # "be", "le" or None for the pattern default


@dataclass(slots=True)
class FieldMember:
    """A data member: ``Type name;``, ``Type name[count];`` or ``Type name : bits;``.

    ``type`` is None for bitfield members declared without a type.
    """

    name: str
    type: TypeRef | None
    token: Token
    count: list[Token] | None = None  # array size expression
    bits: int | None = None
    conditions: list[list[Token]] = field(default_factory=list)  # all must hold
    doc: str | None = None
    # The value required by a later ``std::assert(name == value, ...)``: the literal's
    # tokens (a number, a character, a string or ``Enum::Entry``), and the assert itself.
    valid: list[Token] | None = None
    valid_token: Token | None = None


@dataclass(slots=True)
class PaddingMember:
    token: Token
    size: list[Token] | None = None  # padding[size] (bytes)
    bits: int | None = None  # padding : bits
    conditions: list[list[Token]] = field(default_factory=list)


@dataclass(slots=True)
class UnsupportedMember:
    """A member that could not be converted; kept to mark its place in the draft."""

    token: Token
    construct: str
    source: str


Member = FieldMember | PaddingMember | UnsupportedMember


@dataclass(slots=True)
class StructDef:
    name: str
    kind: str  # "struct" or "bitfield"
    token: Token
    members: list[Member] = field(default_factory=list)
    doc: str | None = None


@dataclass(slots=True)
class EnumDef:
    name: str
    base: TypeRef
    token: Token
    values: list[tuple[str, int]] = field(default_factory=list)


@dataclass(slots=True)
class Pattern:
    endian: str | None = None  # from #pragma endian; None when not declared
    structs: dict[str, StructDef] = field(default_factory=dict)
    enums: dict[str, EnumDef] = field(default_factory=dict)
    aliases: dict[str, TypeRef] = field(default_factory=dict)
    root: TypeRef | None = None
    root_token: Token | None = None
    findings: list[Finding] = field(default_factory=list)

    def report(self, severity: Severity, token: Token, construct: str, message: str) -> None:
        self.findings.append(Finding(severity, token.line, token.column, construct, message))
