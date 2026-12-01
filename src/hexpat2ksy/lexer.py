"""Tokenizer for the ImHex pattern language (.hexpat)."""

from __future__ import annotations

import re
from dataclasses import dataclass

IDENT = "ident"
NUMBER = "number"
STRING = "string"
CHAR = "char"
OP = "op"
DIRECTIVE = "directive"
EOF = "eof"

_OPERATORS = sorted(
    [
        "[[", "]]", "::", "...", "<<", ">>", "<=", ">=", "==", "!=", "&&", "||",
        "{", "}", "(", ")", "[", "]", ";", ":", ",", ".", "=", "+", "-", "*", "/",
        "%", "&", "|", "^", "~", "!", "<", ">", "?", "@", "$",
    ],
    key=len,
    reverse=True,
)
_IDENTIFIER = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")
_NUMBER = re.compile(
    r"0[xX][0-9a-fA-F_']+|0[bB][01_']+|0[oO][0-7_']+"
    r"|\d[\d_']*(?:\.\d+)?(?:[eE][+-]?\d+)?[uUlLfFdD]*"
)
_STRING = re.compile(r'"(?:[^"\\\n]|\\.)*"')
_CHAR = re.compile(r"'(?:[^'\\\n]|\\.)+'")


class HexpatSyntaxError(Exception):
    def __init__(self, message: str, line: int, column: int) -> None:
        super().__init__(f"line {line}, column {column}: {message}")
        self.line = line
        self.column = column


@dataclass(frozen=True, slots=True)
class Token:
    kind: str
    value: str
    line: int
    column: int

    def is_op(self, *values: str) -> bool:
        return self.kind == OP and self.value in values

    def is_ident(self, *values: str) -> bool:
        return self.kind == IDENT and (not values or self.value in values)


def tokenize(text: str) -> list[Token]:
    """Split pattern source into tokens. Comments are dropped; ``#`` lines become directives."""
    tokens: list[Token] = []
    index, line, line_start = 0, 1, 0
    at_line_start = True
    length = len(text)
    while index < length:
        char = text[index]
        column = index - line_start + 1
        if char == "\n":
            index += 1
            line += 1
            line_start = index
            at_line_start = True
            continue
        if char in " \t\r\f\v":
            index += 1
            continue
        if text.startswith("//", index):
            end = text.find("\n", index)
            index = length if end == -1 else end
            continue
        if text.startswith("/*", index):
            end = text.find("*/", index + 2)
            if end == -1:
                raise HexpatSyntaxError("unterminated comment", line, column)
            comment = text[index : end + 2]
            newlines = comment.count("\n")
            if newlines:
                line += newlines
                line_start = index + comment.rfind("\n") + 1
            index = end + 2
            continue
        if char == "#" and at_line_start:
            end = text.find("\n", index)
            end = length if end == -1 else end
            tokens.append(Token(DIRECTIVE, text[index:end].strip(), line, column))
            index = end
            continue
        at_line_start = False

        for kind, pattern in ((IDENT, _IDENTIFIER), (NUMBER, _NUMBER), (STRING, _STRING),
                              (CHAR, _CHAR)):
            match = pattern.match(text, index)
            if match:
                tokens.append(Token(kind, match.group(0), line, column))
                index = match.end()
                break
        else:
            for operator in _OPERATORS:
                if text.startswith(operator, index):
                    tokens.append(Token(OP, operator, line, column))
                    index += len(operator)
                    break
            else:
                raise HexpatSyntaxError(f"unexpected character {char!r}", line, column)
    tokens.append(Token(EOF, "", line, index - line_start + 1))
    return tokens
