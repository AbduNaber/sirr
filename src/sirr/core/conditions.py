"""The ``when`` condition of a rule: parsed once, compiled once into Python closures.

Grammar (D-14): comparisons joined with ``and``, ``or``, ``not`` and brackets.
A comparison is ``FIELD OP VALUE`` with ``OP`` one of ``== != < <= > >=``, or
``FIELD in (VALUE, ...)`` / ``FIELD not in (VALUE, ...)``. ``FIELD`` is a field
path as in a section name; ``VALUE`` is a fixed value only: an enum name, a
number (decimal, ``0x`` hex, float) or ``true``/``false``. No arithmetic, no
field compared with another field. ``[*]`` in a condition path means the same
array element as the ``[*]`` at the same place in the rule's own path.

The text is read with Python's ``ast`` and only a small whitelist of node types
is accepted; nothing is ever executed by Python itself. The result is a tree of
plain nodes (for ``rules check`` and ``send``) and a closure that tests the
condition's field values in well under a microsecond or two.
"""

from __future__ import annotations

import ast
import keyword
import operator
import re
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from typing import Union

from sirr.decoding import EnumValue, FieldValue, NormalizedStruct

WILDCARD = "*"
_ANY = "__sirr_any__"
_KEYWORD_SUFFIX = "__sirr_kw"
# Python keywords that may be field or enum names; and/or/not/in are the grammar's own.
_RENAMED = frozenset(keyword.kwlist) - {"and", "or", "not", "in"}
_IDENTIFIER = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")
ORDERING = ("<", "<=", ">", ">=")
_OPERATORS = {ast.Eq: "==", ast.NotEq: "!=", ast.Lt: "<", ast.LtE: "<=", ast.Gt: ">", ast.GtE: ">=",
              ast.In: "in", ast.NotIn: "not in"}
NEGATED = {"==": "!=", "!=": "==", "<": ">=", "<=": ">", ">": "<=", ">=": "<", "in": "not in", "not in": "in"}


class ConditionError(ValueError):
    """The ``when`` text is not a valid condition; the message says why."""


class _Missing:
    def __repr__(self) -> str:
        return "MISSING"


MISSING = _Missing()  # a field of the condition that the message does not have


@dataclass(frozen=True, slots=True)
class Literal:
    """A fixed value of a condition. ``kind`` is name (an enum name), number or bool."""

    text: str
    kind: str
    value: object  # str for a name, int or float for a number, bool for a bool

    def __str__(self) -> str:
        return self.text


@dataclass(frozen=True, slots=True)
class Compare:
    path: tuple[str | int, ...]
    op: str  # == != < <= > >= in "not in"
    values: tuple[Literal, ...]


@dataclass(frozen=True, slots=True)
class And:
    items: tuple[Node, ...]


@dataclass(frozen=True, slots=True)
class Or:
    items: tuple[Node, ...]


@dataclass(frozen=True, slots=True)
class Not:
    item: Node


Node = Union[Compare, And, Or, Not]


def format_path(path: Sequence[str | int]) -> str:
    text = ""
    for part in path:
        if isinstance(part, int) or part == WILDCARD:
            text += f"[{part}]"
        else:
            text += f".{part}" if text else part
    return text


# -- parsing ---------------------------------------------------------------------------


def parse_condition(text: str) -> Node:
    """The tree of a ``when`` text; raises ConditionError."""
    flat = " ".join(text.split())  # a value may continue on indented lines
    if not flat:
        raise ConditionError("empty condition")
    source = _IDENTIFIER.sub(lambda m: m.group(0) + _KEYWORD_SUFFIX if m.group(0) in _RENAMED else m.group(0),
                             flat.replace("[*]", f"[{_ANY}]"))
    try:
        tree = ast.parse(source, mode="eval")
    except SyntaxError:
        raise ConditionError(f"cannot read '{flat}' (write comparisons such as "
                             "'mode == IDLE', joined with and, or, not and brackets)") from None
    return _Reader(source).node(tree.body)


class _Reader:
    def __init__(self, source: str) -> None:
        self._source = source

    def node(self, item: ast.expr) -> Node:
        if isinstance(item, ast.BoolOp):
            parts = tuple(self.node(value) for value in item.values)
            return And(parts) if isinstance(item.op, ast.And) else Or(parts)
        if isinstance(item, ast.UnaryOp) and isinstance(item.op, ast.Not):
            return Not(self.node(item.operand))
        if isinstance(item, ast.Compare):
            return self._compare(item)
        if self._path(item) is not None:
            raise ConditionError(f"'{self._text(item)}' needs a comparison, "
                                 f"such as {self._text(item)} == true")
        raise ConditionError(f"'{self._text(item)}' is not supported here "
                             "(only comparisons joined with and, or, not)")

    def _compare(self, item: ast.Compare) -> Compare:
        if len(item.ops) != 1:
            raise ConditionError(f"'{self._text(item)}': one comparison at a time "
                                 "(join them with and)")
        op = _OPERATORS.get(type(item.ops[0]))
        if op is None:
            raise ConditionError(f"'{self._text(item)}': operator not supported "
                                 "(use == != < <= > >= in, not in)")
        path = self._path(item.left)
        if path is None:
            raise ConditionError(f"'{self._text(item)}': the left side must be a field path")
        right = item.comparators[0]
        if op in ("in", "not in"):
            elements = right.elts if isinstance(right, (ast.Tuple, ast.List, ast.Set)) else [right]
            if not elements:
                raise ConditionError(f"'{self._text(item)}': the list is empty")
            values = tuple(self._literal(element) for element in elements)
        else:
            if isinstance(right, (ast.Tuple, ast.List, ast.Set)):
                raise ConditionError(f"'{self._text(item)}': a list needs 'in' or 'not in'")
            values = (self._literal(right),)
        if op in ORDERING and values[0].kind != "number":
            raise ConditionError(f"'{self._text(item)}': {op} needs a number")
        return Compare(path, op, values)

    def _path(self, item: ast.expr) -> tuple[str | int, ...] | None:
        if isinstance(item, ast.Name):
            return (_name(item.id),) if item.id != _ANY else None
        if isinstance(item, ast.Attribute):
            base = self._path(item.value)
            return None if base is None else base + (_name(item.attr),)
        if isinstance(item, ast.Subscript):
            base = self._path(item.value)
            index = item.slice
            if base is None:
                return None
            if isinstance(index, ast.Name) and index.id == _ANY:
                return base + (WILDCARD,)
            if isinstance(index, ast.Constant) and type(index.value) is int and index.value >= 0:
                return base + (index.value,)
        return None

    def _literal(self, item: ast.expr) -> Literal:
        text = self._text(item)
        number = item
        sign = 1
        if isinstance(item, ast.UnaryOp) and isinstance(item.op, (ast.USub, ast.UAdd)):
            number, sign = item.operand, -1 if isinstance(item.op, ast.USub) else 1
        if isinstance(number, ast.Constant) and type(number.value) in (int, float):
            return Literal(text, "number", sign * number.value)
        if isinstance(item, ast.Name):
            name = _name(item.id)
            if name in ("true", "false"):
                return Literal(name, "bool", name == "true")
            return Literal(name, "name", name)
        if self._path(item) is not None:
            raise ConditionError(f"'{text}': the right side must be a fixed value "
                                 "(an enum name, a number, true or false), not a field")
        raise ConditionError(f"'{text}' is not a fixed value (an enum name, a number, true or false)")

    def _text(self, item: ast.AST) -> str:
        segment = ast.get_source_segment(self._source, item) or ""
        return segment.replace(_KEYWORD_SUFFIX, "").replace(f"[{_ANY}]", "[*]")


def _name(identifier: str) -> str:
    return identifier.removesuffix(_KEYWORD_SUFFIX)


# -- tree helpers ---------------------------------------------------------------------


def comparisons(node: Node) -> list[Compare]:
    if isinstance(node, Compare):
        return [node]
    if isinstance(node, Not):
        return comparisons(node.item)
    return [found for item in node.items for found in comparisons(item)]


def condition_paths(node: Node) -> tuple[tuple[str | int, ...], ...]:
    """The distinct field paths of a condition, in order of appearance."""
    return tuple(dict.fromkeys(compare.path for compare in comparisons(node)))


def render(node: Node, top: bool = True) -> str:
    """The condition as canonical text."""
    if isinstance(node, Compare):
        if node.op in ("in", "not in"):
            return f"{format_path(node.path)} {node.op} ({', '.join(map(str, node.values))})"
        return f"{format_path(node.path)} {node.op} {node.values[0]}"
    if isinstance(node, Not):
        return f"not ({render(node.item)})" if not isinstance(node.item, Compare) else f"not {render(node.item)}"
    joiner = " and " if isinstance(node, And) else " or "
    text = joiner.join(render(item, False) for item in node.items)
    return text if top else f"({text})"


def describe(node: Node) -> dict[str, object]:
    """The condition as JSON (session.json)."""
    if isinstance(node, Compare):
        return {"field": format_path(node.path), "op": node.op, "values": [value.text for value in node.values]}
    if isinstance(node, Not):
        return {"not": describe(node.item)}
    return {"and" if isinstance(node, And) else "or": [describe(item) for item in node.items]}


def negation_normal_form(node: Node, negate: bool = False) -> Node:
    """``not`` pushed down into the comparisons (``!=``, ``not in``, ``>=`` ...)."""
    if isinstance(node, Compare):
        return Compare(node.path, NEGATED[node.op], node.values) if negate else node
    if isinstance(node, Not):
        return negation_normal_form(node.item, not negate)
    items = tuple(negation_normal_form(item, negate) for item in node.items)
    is_and = isinstance(node, And) != negate
    return And(items) if is_and else Or(items)


def disjunctive_form(node: Node, limit: int) -> list[list[Compare]] | None:
    """The condition as alternatives (``or``) of comparisons that all hold (``and``).

    None when it would have more than ``limit`` alternatives.
    """
    node = negation_normal_form(node)

    def walk(item: Node) -> list[list[Compare]] | None:
        if isinstance(item, Compare):
            return [[item]]
        parts = [walk(part) for part in item.items]  # type: ignore[union-attr]
        if any(part is None for part in parts):
            return None
        if isinstance(item, Or):
            result = [clause for part in parts for clause in part]  # type: ignore[union-attr]
            return result if len(result) <= limit else None
        result = [[]]
        for part in parts:
            result = [left + right for left in result for right in part]  # type: ignore[union-attr]
            if len(result) > limit:
                return None
        return result

    return walk(node)


# -- compiling -------------------------------------------------------------------------


Predicate = Callable[[Sequence[FieldValue]], bool]


def compile_predicate(node: Node, paths: Sequence[tuple[str | int, ...]]) -> Predicate:
    """A closure testing the values of ``paths`` (in that order) against the condition."""
    position = {path: index for index, path in enumerate(paths)}

    def build(item: Node) -> Predicate:
        if isinstance(item, Compare):
            index, test = position[item.path], value_test(item.op, item.values)
            return lambda values: test(values[index])
        if isinstance(item, Not):
            inner = build(item.item)
            return lambda values: not inner(values)
        parts = tuple(build(part) for part in item.items)
        if isinstance(item, And):
            if len(parts) == 2:
                first, second = parts
                return lambda values: first(values) and second(values)
            return lambda values: all(part(values) for part in parts)
        if len(parts) == 2:
            first, second = parts
            return lambda values: first(values) or second(values)
        return lambda values: any(part(values) for part in parts)

    return build(node)


def value_test(op: str, literals: tuple[Literal, ...]) -> Callable[[FieldValue], bool]:
    if op in ORDERING:
        compare = {"<": operator.lt, "<=": operator.le, ">": operator.gt, ">=": operator.ge}[op]
        bound = literals[0].value

        def ordered(value: FieldValue) -> bool:
            kind = type(value)
            if kind is int or kind is float:
                return compare(value, bound)  # type: ignore[no-any-return]
            if kind is EnumValue:
                return compare(value.value, bound)  # type: ignore[union-attr,no-any-return]
            return False

        return ordered
    equal = _equality(literals)
    if op in ("==", "in"):
        return equal
    return lambda value: not equal(value)


def _equality(literals: tuple[Literal, ...]) -> Callable[[FieldValue], bool]:
    names = frozenset(item.value for item in literals if item.kind == "name")
    numbers = frozenset(item.value for item in literals if item.kind == "number")
    flags = frozenset(item.value for item in literals if item.kind == "bool")

    def equal(value: FieldValue) -> bool:
        kind = type(value)
        if kind is EnumValue:
            return value.name in names or value.value in numbers  # type: ignore[union-attr]
        if kind is bool:
            return value in flags
        if kind is int or kind is float:
            return value in numbers
        return False

    return equal


Getter = Callable[[NormalizedStruct, Sequence[int]], object]  # a FieldValue or MISSING


def compile_getter(path: tuple[str | int, ...]) -> Getter:
    """A closure reading a condition path from a message; ``[*]`` takes the given indexes in order."""
    steps: list[tuple[int, object]] = []
    bound = 0
    for part in path:
        if part == WILDCARD:
            steps.append((2, bound))
            bound += 1
        elif isinstance(part, int):
            steps.append((1, part))
        else:
            steps.append((0, part))
    if all(kind == 0 for kind, _ in steps):
        names = tuple(name for _, name in steps)

        def by_name(root: NormalizedStruct, indexes: Sequence[int]) -> object:
            value: object = root
            for name in names:
                if type(value) is not NormalizedStruct:
                    return MISSING
                value = value.fields.get(name, MISSING)  # type: ignore[union-attr]
                if value is MISSING:
                    return MISSING
            return value  # type: ignore[return-value]

        return by_name

    frozen = tuple(steps)

    def get(root: NormalizedStruct, indexes: Sequence[int]) -> object:
        value: object = root
        for kind, key in frozen:
            if kind == 0:
                if type(value) is not NormalizedStruct:
                    return MISSING
                value = value.fields.get(key, MISSING)  # type: ignore[union-attr,arg-type]
                if value is MISSING:
                    return MISSING
            else:
                index = key if kind == 1 else indexes[key]  # type: ignore[index]
                if type(value) is not list or index >= len(value):  # type: ignore[operator]
                    return MISSING
                value = value[index]  # type: ignore[index]
        return value  # type: ignore[return-value]

    return get


def check_wildcards(condition_path: tuple[str | int, ...], rule_path: tuple[str | int, ...]) -> str | None:
    """Why ``[*]`` of a condition path does not point at the rule's own arrays, or None."""
    rule_stars = [index for index, part in enumerate(rule_path) if part == WILDCARD]
    stars = [index for index, part in enumerate(condition_path) if part == WILDCARD]
    if len(stars) > len(rule_stars):
        return (f"{format_path(condition_path)}: [*] in when must be an array element of the rule's "
                f"own path ({format_path(rule_path)})")
    for star, rule_star in zip(stars, rule_stars, strict=False):
        if condition_path[:star + 1] != rule_path[:rule_star + 1]:
            return (f"{format_path(condition_path)}: [*] in when must be the same array as in "
                    f"{format_path(rule_path)} (write an index such as [0] for another array)")
    return None


@dataclass(frozen=True, slots=True, eq=False)
class Condition:
    """A compiled ``when``: its text, its tree and the closures that test a message."""

    text: str  # as written, on one line
    node: Node
    paths: tuple[tuple[str | int, ...], ...]
    predicate: Predicate
    getters: tuple[Getter, ...]

    @classmethod
    def build(cls, text: str, rule_path: tuple[str | int, ...]) -> Condition:
        node = parse_condition(text)
        paths = condition_paths(node)
        for path in paths:
            problem = check_wildcards(path, rule_path)
            if problem is not None:
                raise ConditionError(problem)
        return cls(" ".join(text.split()), node, paths, compile_predicate(node, paths),
                   tuple(compile_getter(path) for path in paths))

    def test(self, message: NormalizedStruct, indexes: Sequence[int] = ()) -> bool | None:
        """Whether the condition holds; None when a field of it is not in the message."""
        values = []
        for get in self.getters:
            value = get(message, indexes)
            if value is MISSING:
                return None
            values.append(value)
        return self.predicate(values)  # type: ignore[arg-type]


__all__ = [
    "MISSING", "And", "Compare", "Condition", "ConditionError", "Literal", "Node", "Not", "Or",
    "check_wildcards", "comparisons", "value_test", "compile_getter", "compile_predicate", "condition_paths",
    "describe", "disjunctive_form", "negation_normal_form", "parse_condition", "render",
]
