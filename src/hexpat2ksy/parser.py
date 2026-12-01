"""Recursive-descent parser for the supported subset of the ImHex pattern language.

Constructs outside the subset are skipped as whole statements and recorded as
findings, so that a pattern converts partially instead of failing.
"""

from __future__ import annotations

from hexpat2ksy.lexer import (
    CHAR,
    DIRECTIVE,
    EOF,
    IDENT,
    NUMBER,
    OP,
    STRING,
    HexpatSyntaxError,
    Token,
)
from hexpat2ksy.model import (
    EnumDef,
    FieldMember,
    Member,
    PaddingMember,
    Pattern,
    Severity,
    StructDef,
    TypeRef,
    UnsupportedMember,
)

# Pragmas without influence on the binary layout.
_IGNORED_PRAGMAS = frozenset(
    {
        "author", "description", "MIME", "magic", "version", "pattern_limit", "array_limit",
        "loop_limit", "eval_depth", "base_address", "once", "debug", "allow_edits",
    }
)
_DOC_ATTRIBUTES = ("name", "comment")
_PRESENTATION_ATTRIBUTES = frozenset(
    {
        "color", "hidden", "sealed", "highlight_hidden", "single_color", "export",
        "format", "format_read", "format_entries", "format_append",
    }
)
_VALUE_ATTRIBUTES = frozenset({"transform", "transform_entries", "format_write"})
_STATEMENT_KEYWORDS = frozenset(
    {
        "match", "while", "for", "try", "catch", "return", "break", "continue", "fn",
        "struct", "union", "enum", "bitfield", "using", "namespace", "import", "const",
    }
)


def parse(tokens: list[Token]) -> Pattern:
    return _Parser(tokens).parse()


def parse_partial(tokens: list[Token]) -> tuple[Pattern, HexpatSyntaxError | None]:
    """What can be read: the pattern up to a syntax error, and the error (None without one).
    For an outline of a pattern being written; a conversion uses ``parse``."""
    parser = _Parser(tokens)
    try:
        return parser.parse(), None
    except HexpatSyntaxError as exc:
        return parser._pattern, exc


def _source(tokens: list[Token], limit: int = 80) -> str:
    text = " ".join(token.value for token in tokens)
    return text if len(text) <= limit else text[: limit - 3] + "..."


def _int_literal(token: Token) -> int | None:
    if token.kind != NUMBER:
        return None
    text = token.value.replace("'", "").replace("_", "").rstrip("uUlL")
    try:
        return int(text, 0) if not text.isdigit() else int(text, 10)
    except ValueError:
        return None


class _Parser:
    def __init__(self, tokens: list[Token]) -> None:
        self._tokens = tokens
        self._position = 0
        self._pattern = Pattern()

    # Token access -----------------------------------------------------------

    def _peek(self, offset: int = 0) -> Token:
        return self._tokens[min(self._position + offset, len(self._tokens) - 1)]

    def _advance(self) -> Token:
        token = self._peek()
        if token.kind != EOF:
            self._position += 1
        return token

    def _accept_op(self, value: str) -> Token | None:
        return self._advance() if self._peek().is_op(value) else None

    def _expect_op(self, value: str) -> Token:
        token = self._peek()
        if not token.is_op(value):
            raise HexpatSyntaxError(
                f"expected '{value}', found {token.value or 'end of file'!r}", token.line, token.column
            )
        return self._advance()

    def _expect_ident(self) -> Token:
        token = self._peek()
        if token.kind != IDENT:
            raise HexpatSyntaxError(
                f"expected a name, found {token.value or 'end of file'!r}", token.line, token.column
            )
        return self._advance()

    def _collect_until(self, closing: str) -> list[Token]:
        """Collect a balanced token sequence up to ``closing``, which is consumed."""
        collected: list[Token] = []
        depth = 0
        while True:
            token = self._peek()
            if token.kind == EOF:
                raise HexpatSyntaxError(f"missing '{closing}'", token.line, token.column)
            self._advance()
            if depth == 0 and token.is_op(closing):
                return collected
            if token.is_op("(", "[", "{"):
                depth += 1
            elif token.is_op(")", "]", "}"):
                depth -= 1
            collected.append(token)

    def _collect_expression(self, *stops: str) -> list[Token]:
        """Collect a balanced token sequence up to one of ``stops``, which is not consumed."""
        collected: list[Token] = []
        depth = 0
        while True:
            token = self._peek()
            if token.kind == EOF:
                raise HexpatSyntaxError("unexpected end of file", token.line, token.column)
            if depth == 0 and token.is_op(*stops):
                return collected
            if token.is_op("(", "[", "{"):
                depth += 1
            elif token.is_op(")", "]", "}"):
                depth -= 1
            collected.append(self._advance())

    def _skip_statement(self) -> list[Token]:
        """Consume one statement: up to ';' or a closing '}' (with attributes and ';')."""
        collected: list[Token] = []
        depth = 0
        while True:
            token = self._peek()
            if token.kind == EOF:
                if depth:
                    raise HexpatSyntaxError("unexpected end of file", token.line, token.column)
                return collected
            if depth == 0 and token.is_op("}"):
                return collected  # end of the enclosing block, not part of this statement
            collected.append(self._advance())
            if token.is_op("{", "(", "[", "[["):
                depth += 1
            elif token.is_op(")", "]", "]]"):
                depth -= 1
            elif token.is_op("}"):
                depth -= 1
                if depth == 0:
                    while self._peek().is_op("[["):
                        collected += self._skip_attribute_block()
                    if self._peek().is_op(";"):
                        collected.append(self._advance())
                    return collected
            elif token.is_op(";") and depth == 0:
                return collected

    def _skip_attribute_block(self) -> list[Token]:
        collected = [self._advance()]
        depth = 1
        while depth:
            token = self._advance()
            if token.kind == EOF:
                raise HexpatSyntaxError("missing ']]'", token.line, token.column)
            collected.append(token)
            if token.is_op("[["):
                depth += 1
            elif token.is_op("]]"):
                depth -= 1
        return collected

    def _unsupported(self, start: int, construct: str) -> UnsupportedMember:
        """Rewind to ``start``, skip the statement there and record it as unsupported."""
        self._position = start
        first = self._peek()
        skipped = self._skip_statement()
        source = _source(skipped)
        self._pattern.report(Severity.UNSUPPORTED, first, construct, f"not converted: {source}")
        return UnsupportedMember(first, construct, source)

    # Top level --------------------------------------------------------------

    def parse(self) -> Pattern:
        while self._peek().kind != EOF:
            token = self._peek()
            start = self._position
            if token.kind == DIRECTIVE:
                self._directive(self._advance())
            elif token.is_ident("struct", "bitfield"):
                self._struct()
            elif token.is_ident("enum"):
                self._enum()
            elif token.is_ident("using"):
                self._using()
            elif token.is_ident("fn", "union", "namespace", "import"):
                self._unsupported(start, token.value)
            elif token.is_op(";"):
                self._advance()
            elif token.kind == IDENT:
                self._top_level_variable()
            elif token.is_op("}"):
                raise HexpatSyntaxError("unexpected '}'", token.line, token.column)
            else:
                self._unsupported(start, "statement")
        return self._pattern

    def _directive(self, token: Token) -> None:
        words = token.value[1:].split()
        pattern = self._pattern
        if words[:1] == ["pragma"] and len(words) >= 2:
            name = words[1]
            if name == "endian" and len(words) == 3 and words[2] in ("big", "little"):
                pattern.endian = "be" if words[2] == "big" else "le"
            elif name == "endian" and words[2:] == ["native"]:
                pattern.endian = "le"
                pattern.report(
                    Severity.REVIEW, token, "#pragma endian native",
                    "native byte order assumed to be little-endian",
                )
            elif name == "bitfield_order":
                pattern.report(
                    Severity.REVIEW, token, "#pragma bitfield_order",
                    "not interpreted; the bit order is set with --bit-order",
                )
            elif name in _IGNORED_PRAGMAS:
                pattern.report(Severity.IGNORED, token, f"#pragma {name}", "no effect on the layout")
            else:
                pattern.report(Severity.UNSUPPORTED, token, f"#pragma {name}", token.value)
        elif words[:1] == ["include"]:
            pattern.report(
                Severity.UNSUPPORTED, token, "#include",
                f"included files are not converted: {token.value}",
            )
        else:
            pattern.report(Severity.UNSUPPORTED, token, "directive", token.value)

    def _struct(self) -> None:
        start = self._position
        keyword = self._advance()
        name = self._expect_ident()
        if self._peek().is_op("<"):
            self._unsupported(start, "template")
            return
        if self._peek().is_op(":"):
            self._unsupported(start, "inheritance")
            return
        self._expect_op("{")
        struct = StructDef(name.value, keyword.value, keyword)
        struct.members = self._members(keyword.value == "bitfield", [])
        self._expect_op("}")
        struct.doc = self._attributes(name)
        self._accept_op(";")
        if name.value in self._pattern.structs or name.value in self._pattern.enums:
            raise HexpatSyntaxError(f"'{name.value}' is defined twice", name.line, name.column)
        self._pattern.structs[name.value] = struct

    def _enum(self) -> None:
        start = self._position
        self._advance()
        name = self._expect_ident()
        if not self._peek().is_op(":"):
            self._unsupported(start, "enum without base type")
            return
        self._advance()
        endian = self._advance().value if self._peek().is_ident("be", "le") else None
        base = TypeRef(self._expect_ident().value, endian)
        self._expect_op("{")
        enum = EnumDef(name.value, base, name)
        next_value = 0
        while not self._peek().is_op("}"):
            entry = self._expect_ident()
            value: int | None = next_value
            if self._accept_op("="):
                expression = self._collect_expression(",", "}")
                value = self._enum_value(entry, expression)
            if value is not None:
                enum.values.append((entry.value, value))
                next_value = value + 1
            if not self._accept_op(","):
                break
        self._expect_op("}")
        self._attributes(name)
        self._accept_op(";")
        if name.value in self._pattern.structs or name.value in self._pattern.enums:
            raise HexpatSyntaxError(f"'{name.value}' is defined twice", name.line, name.column)
        self._pattern.enums[name.value] = enum

    def _enum_value(self, entry: Token, expression: list[Token]) -> int | None:
        if any(token.is_op("...") for token in expression):
            self._pattern.report(
                Severity.UNSUPPORTED, entry, "enum range",
                f"{entry.value} = {_source(expression)}: Kaitai enums map single values",
            )
            return None
        sign = 1
        tokens = expression
        if len(tokens) == 2 and tokens[0].is_op("-"):
            sign, tokens = -1, tokens[1:]
        value = _int_literal(tokens[0]) if len(tokens) == 1 else None
        if value is None:
            self._pattern.report(
                Severity.UNSUPPORTED, entry, "enum value expression",
                f"{entry.value} = {_source(expression)}: only integer literals are converted",
            )
            return None
        return sign * value

    def _using(self) -> None:
        start = self._position
        self._advance()
        name = self._expect_ident()
        if self._accept_op(";"):
            return  # forward declaration
        if not self._accept_op("="):
            self._unsupported(start, "using")
            return
        endian = self._advance().value if self._peek().is_ident("be", "le") else None
        target = self._peek()
        if target.kind != IDENT or not self._peek(1).is_op(";"):
            self._unsupported(start, "using")
            return
        self._advance()
        self._advance()
        self._pattern.aliases[name.value] = TypeRef(target.value, endian)

    def _top_level_variable(self) -> None:
        start = self._position
        endian = self._advance().value if self._peek().is_ident("be", "le") else None
        type_token = self._peek()
        name = self._peek(1)
        if type_token.kind != IDENT or name.kind != IDENT:
            self._unsupported(start, "statement")
            return
        self._position += 2
        offset: list[Token] = []
        if self._accept_op("@"):
            offset = self._collect_expression(";", "[[")
        elif not self._peek().is_op(";", "[["):
            self._unsupported(start, "top-level variable")
            return
        self._attributes(name)
        if not self._accept_op(";"):
            self._unsupported(start, "top-level variable")
            return
        at_zero = not offset or (len(offset) == 1 and _int_literal(offset[0]) == 0)
        if self._pattern.root is not None:
            self._pattern.report(
                Severity.UNSUPPORTED, type_token, "additional placement",
                f"{type_token.value} {name.value}: only one top-level structure is converted",
            )
        elif not at_zero:
            self._pattern.report(
                Severity.UNSUPPORTED, type_token, "placement offset",
                f"{type_token.value} {name.value} @ {_source(offset)}: only offset 0 is converted",
            )
        else:
            self._pattern.root = TypeRef(type_token.value, endian)
            self._pattern.root_token = type_token

    # Members ----------------------------------------------------------------

    def _members(self, in_bitfield: bool, conditions: list[list[Token]]) -> list[Member]:
        members: list[Member] = []
        while not self._peek().is_op("}"):
            token = self._peek()
            if token.kind == EOF:
                raise HexpatSyntaxError("missing '}'", token.line, token.column)
            if token.is_op(";"):
                self._advance()
            elif token.is_ident("if"):
                members += self._if(in_bitfield, conditions)
            elif token.is_ident("else"):
                raise HexpatSyntaxError("'else' without 'if'", token.line, token.column)
            elif (token.is_ident("std") and self._peek(1).is_op("::")
                  and self._peek(2).is_ident("assert") and self._peek(3).is_op("(")):
                unsupported = self._assert(members, conditions)
                if unsupported is not None:
                    members.append(unsupported)
            else:
                members.append(self._member(in_bitfield, conditions))
        return members

    def _assert(
        self, members: list[Member], conditions: list[list[Token]]
    ) -> UnsupportedMember | None:
        """``std::assert(field == value, "text");`` after ``field`` in the same struct.

        The required value goes to that member (it becomes ``valid`` in the schema). Any
        other form is unsupported: an assert with a condition, other operators, a field
        declared elsewhere, or a second check on the same field.
        """
        start = self._position
        first = self._peek()
        self._position += 4
        arguments = self._collect_until(")")
        if not self._accept_op(";") or conditions:
            return self._unsupported(start, "std::assert")
        depth = 0
        expression = arguments
        for index, token in enumerate(arguments):
            if token.is_op("(", "[", "{"):
                depth += 1
            elif token.is_op(")", "]", "}"):
                depth -= 1
            elif depth == 0 and token.is_op(","):
                expression = arguments[:index]
                break
        equals = [index for index, token in enumerate(expression) if token.is_op("==")]
        if len(equals) != 1:
            return self._unsupported(start, "std::assert")
        left, right = expression[: equals[0]], expression[equals[0] + 1:]
        if not _is_name(left):
            left, right = right, left
        if not _is_name(left) or not _is_literal(right):
            return self._unsupported(start, "std::assert")
        target = next((m for m in reversed(members)
                       if isinstance(m, FieldMember) and m.name == left[0].value), None)
        if target is None or target.conditions or target.valid is not None:
            return self._unsupported(start, "std::assert")
        target.valid = right
        target.valid_token = first
        return None

    def _if(self, in_bitfield: bool, conditions: list[list[Token]]) -> list[Member]:
        self._advance()
        self._expect_op("(")
        condition = self._collect_until(")")
        members = self._block(in_bitfield, conditions + [condition])
        previous = [condition]
        while self._peek().is_ident("else"):
            self._advance()
            negated = [_negate(earlier) for earlier in previous]
            if self._peek().is_ident("if"):
                self._advance()
                self._expect_op("(")
                condition = self._collect_until(")")
                members += self._block(in_bitfield, conditions + negated + [condition])
                previous.append(condition)
            else:
                members += self._block(in_bitfield, conditions + negated)
                break
        return members

    def _block(self, in_bitfield: bool, conditions: list[list[Token]]) -> list[Member]:
        if self._accept_op("{"):
            members = self._members(in_bitfield, conditions)
            self._expect_op("}")
            return members
        if self._peek().is_ident("if"):
            return self._if(in_bitfield, conditions)
        return [self._member(in_bitfield, conditions)]

    def _member(self, in_bitfield: bool, conditions: list[list[Token]]) -> Member:
        start = self._position
        first = self._peek()
        if first.kind != IDENT:
            return self._unsupported(start, "statement")
        if first.value in _STATEMENT_KEYWORDS:
            return self._unsupported(start, first.value)
        if self._peek(1).is_op("::", "("):
            construct = "function call" if self._peek(1).is_op("(") else "namespaced name"
            return self._unsupported(start, construct)
        if first.is_ident("padding"):
            return self._padding(start, conditions)

        endian = self._advance().value if first.is_ident("be", "le") else None
        if in_bitfield and endian is None and self._peek(1).is_op(":"):
            name = self._advance()  # untyped bitfield member: "name : bits;"
            self._advance()
            bits = self._bits()
            if bits is None:
                return self._unsupported(start, "bit width expression")
            doc = self._attributes(name)
            if not self._accept_op(";"):
                return self._unsupported(start, "bitfield member")
            return FieldMember(name.value, None, name, bits=bits, conditions=conditions, doc=doc)

        type_token = self._peek()
        if type_token.kind != IDENT:
            return self._unsupported(start, "member")
        self._advance()
        if self._peek().is_op("<"):
            return self._unsupported(start, "template arguments")
        if self._peek().is_op("*"):
            return self._unsupported(start, "pointer")
        name = self._peek()
        if name.kind != IDENT:
            return self._unsupported(start, "member")
        self._advance()

        member = FieldMember(name.value, TypeRef(type_token.value, endian), name,
                             conditions=conditions)
        if self._accept_op("["):
            if self._peek().is_op("]"):
                return self._unsupported(start, "unsized array")
            if self._peek().is_ident("while"):
                return self._unsupported(start, "while array")
            member.count = self._collect_until("]")
        if self._accept_op(":"):
            member.bits = self._bits()
            if member.bits is None:
                return self._unsupported(start, "bit width expression")
        if self._peek().is_op("@"):
            return self._unsupported(start, "placement")
        if self._peek().is_op("="):
            return self._unsupported(start, "local variable")
        member.doc = self._attributes(name)
        if not self._accept_op(";"):
            return self._unsupported(start, "member")
        return member

    def _padding(self, start: int, conditions: list[list[Token]]) -> Member:
        token = self._advance()
        member = PaddingMember(token, conditions=conditions)
        if self._accept_op("["):
            member.size = self._collect_until("]")
        elif self._accept_op(":"):
            member.bits = self._bits()
            if member.bits is None:
                return self._unsupported(start, "bit width expression")
        else:
            return self._unsupported(start, "padding")
        self._attributes(token)
        if not self._accept_op(";"):
            return self._unsupported(start, "padding")
        return member

    def _bits(self) -> int | None:
        value = _int_literal(self._peek())
        if value is None or not self._peek(1).is_op(";", "[["):
            return None
        self._advance()
        return value

    def _attributes(self, owner: Token) -> str | None:
        """Parse ``[[...]]`` blocks; return documentation from name/comment attributes."""
        docs: list[str] = []
        while self._accept_op("[["):
            while True:
                attribute = self._expect_ident()
                arguments = self._collect_until(")") if self._accept_op("(") else []
                self._attribute(owner, attribute, arguments, docs)
                if self._accept_op("]]"):
                    break
                self._expect_op(",")
        return " - ".join(docs) or None

    def _attribute(
        self, owner: Token, attribute: Token, arguments: list[Token], docs: list[str]
    ) -> None:
        name = attribute.value
        if name in _DOC_ATTRIBUTES and len(arguments) == 1 and arguments[0].kind == STRING:
            docs.append(_unquote(arguments[0].value))
        elif name in _PRESENTATION_ATTRIBUTES or name in _DOC_ATTRIBUTES:
            self._pattern.report(
                Severity.IGNORED, attribute, f"[[{name}]]", f"presentation only (on {owner.value})"
            )
        elif name in _VALUE_ATTRIBUTES:
            self._pattern.report(
                Severity.REVIEW, attribute, f"[[{name}]]",
                f"ImHex shows {owner.value} transformed; Kaitai shows the raw value",
            )
        elif name == "inline":
            self._pattern.report(
                Severity.REVIEW, attribute, "[[inline]]",
                f"{owner.value} stays a nested structure in Kaitai",
            )
        else:
            self._pattern.report(
                Severity.UNSUPPORTED, attribute, f"[[{name}]]",
                f"attribute on {owner.value} not converted; check whether it affects the layout",
            )


def _is_name(tokens: list[Token]) -> bool:
    return len(tokens) == 1 and tokens[0].kind == IDENT


def _is_literal(tokens: list[Token]) -> bool:
    """A number (optionally negative), a character, a string or ``Enum::Entry``."""
    if len(tokens) == 1:
        return tokens[0].kind in (NUMBER, STRING, CHAR)
    if len(tokens) == 2:
        return tokens[0].is_op("-") and tokens[1].kind == NUMBER
    return (len(tokens) == 3 and tokens[0].kind == IDENT and tokens[1].is_op("::")
            and tokens[2].kind == IDENT)


def _negate(condition: list[Token]) -> list[Token]:
    first = condition[0]
    return [
        Token(OP, "!", first.line, first.column),
        Token(OP, "(", first.line, first.column),
        *condition,
        Token(OP, ")", first.line, first.column),
    ]


def _unquote(text: str) -> str:
    body = text[1:-1]
    return body.replace('\\"', '"').replace("\\\\", "\\").replace("\\n", " ")
