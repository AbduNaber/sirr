"""Conditional rules (``when``) against the schema: checks, analysis per field, decision tables.

Used by ``sirr rules check``. Nothing here evaluates messages: the analysis
tries every combination of the values the condition fields can take, using
the same compiled predicate as the monitor (D-15: one engine).

- Each comparison of a condition is checked against the schema: the field
  exists and is not a structure, enum names belong to the enum, booleans are
  compared with true/false, numbers with numbers.
- Per field: two rules that both apply to some combination and expect
  different things are an error when no value can pass both, a note when one
  only narrows the other; two rules that both apply and expect the same are a
  note (a duplicate); combinations no rule covers are a note; a condition that
  no combination makes true is a warning.
- The decision table of a field is a review view of its rules: one column per
  condition field, one row per alternative (``or``) of a rule, and (with the
  schema) one row per gap: condition values no rule of the field covers.
"""

from __future__ import annotations

import difflib
import itertools
import math
from collections.abc import Sequence
from dataclasses import dataclass, field

from sirr.core.conditions import Compare, Literal, comparisons, disjunctive_form
from sirr.core.rules import WILDCARD, Rule, format_path
from sirr.decoding import EnumValue
from sirr.protocols.schema import SchemaField

COMBINATION_LIMIT = 4096  # combinations analysed per field
ROW_LIMIT = 32  # alternatives shown per rule before the table falls back to the when text
GAP_LIMIT = 20  # gap rows shown per table; the rest are counted
_EXAMPLES = 3

Path = tuple[str | int, ...]


@dataclass(frozen=True, slots=True)
class Finding:
    severity: str  # error, warning, info
    rule: Rule
    message: str


def general(path: Path) -> str:
    """A path with every index as ``[*]``, as the schema names fields."""
    return format_path(tuple(WILDCARD if isinstance(part, int) else part for part in path))


# -- comparisons against the schema ----------------------------------------------------


def check_condition(rule: Rule, by_path: dict[str, SchemaField]) -> list[Finding]:
    if rule.when is None:
        return []
    findings: list[Finding] = []
    for compare in comparisons(rule.when.node):
        text = format_path(compare.path)
        item = by_path.get(general(compare.path))
        if item is None:
            close = difflib.get_close_matches(general(compare.path), list(by_path), n=1, cutoff=0.6)
            hint = f" (did you mean {close[0]}?)" if close else ""
            findings.append(Finding("error", rule, f"when: {text}: no such field in the schema{hint}"))
            continue
        problem = _compare_problem(compare, item)
        if problem is not None:
            findings.append(Finding("error", rule, f"when: {text}: {problem}"))
    return findings


def _compare_problem(compare: Compare, item: SchemaField) -> str | None:
    if item.is_structure:
        return "is a structure: compare a field inside it"
    if item.kind in ("string", "bytes"):
        return f"conditions compare numbers, enums and booleans, but this field is {item.describe()}"
    if item.kind in ("computed", "unknown"):
        return None
    for literal in compare.values:
        if item.kind == "boolean":
            if compare.op in ("<", "<=", ">", ">="):
                return f"{compare.op} needs a number, but this field is a boolean"
            if literal.kind != "bool":
                return f"{literal.text!r} is not true or false"
        elif item.kind == "enum":
            names = [name for name, _ in item.enum_values]
            numbers = {number for _, number in item.enum_values}
            choices = ", ".join(names)
            if literal.kind == "bool":
                return f"{literal.text!r} is not a value of enum {item.enum_name} ({choices})"
            if literal.kind == "name" and literal.value not in names:
                close = [name for name in names if name.lower() == literal.text.lower()]
                hint = f" (did you mean {close[0]}?)" if close else ""
                return f"{literal.text!r} is not a value of enum {item.enum_name} ({choices}){hint}"
            if literal.kind == "number" and compare.op not in ("<", "<=", ">", ">=") \
                    and literal.value not in numbers:
                return f"{literal.text} is not a number of enum {item.enum_name} ({item.describe()})"
        elif literal.kind != "number":
            return f"{literal.text!r} is not a number, but this field is {item.describe()}"
    return None


# -- domains: the values a condition field can take, a few representatives each -------


@dataclass(frozen=True, slots=True)
class Choice:
    value: object  # as the monitor would see it: EnumValue, bool, int or float
    text: str  # what the value stands for, e.g. "mode == IDLE" or "temp 11..19"
    path: str = ""  # the condition field


def _domain(path: str, item: SchemaField, literals: list[Literal]) -> list[Choice] | None:
    if item.kind == "enum":
        return [Choice(EnumValue(name, number), f"{path} == {name}") for name, number in item.enum_values]
    if item.kind == "boolean":
        return [Choice(False, f"{path} == false"), Choice(True, f"{path} == true")]
    numbers = sorted({literal.value for literal in literals if literal.kind == "number"})  # type: ignore[type-var]
    if item.kind == "integer":
        return _integer_domain(path, numbers, item.minimum, item.maximum)  # type: ignore[arg-type]
    if item.kind == "float":
        return _float_domain(path, numbers)  # type: ignore[arg-type]
    return None


def _integer_domain(path: str, numbers: list[int | float], low: int | None, high: int | None) -> list[Choice]:
    cuts = sorted({cut for number in numbers for cut in (math.floor(number), math.ceil(number))})
    low = low if low is not None else (cuts[0] - 1 if cuts else 0)
    high = high if high is not None else (cuts[-1] + 1 if cuts else 0)
    choices: list[Choice] = []

    def segment(start: int, end: int) -> None:
        if start == end:
            text = f"{path} == {start}"
        elif start == low and end != high:
            text = f"{path} <= {end}"
        elif end == high and start != low:
            text = f"{path} >= {start}"
        else:
            text = f"{path} {start}..{end}"
        choices.append(Choice(start, text))

    start = low
    for cut in cuts:
        if cut < low:
            continue
        if cut > high:
            break
        if start <= cut - 1:
            segment(start, cut - 1)
        choices.append(Choice(cut, f"{path} == {cut}"))
        start = cut + 1
    if start <= high:
        segment(start, high)
    return choices


def _float_domain(path: str, numbers: list[float]) -> list[Choice]:
    if not numbers:
        return [Choice(0.0, f"any {path}")]
    choices = [Choice(numbers[0] - 1.0, f"{path} < {numbers[0]:g}")]
    for index, number in enumerate(numbers):
        choices.append(Choice(float(number), f"{path} == {number:g}"))
        if index + 1 < len(numbers):
            following = numbers[index + 1]
            choices.append(Choice((number + following) / 2, f"{number:g} < {path} < {following:g}"))
    choices.append(Choice(numbers[-1] + 1.0, f"{path} > {numbers[-1]:g}"))
    return choices


# -- analysis per field ---------------------------------------------------------------


def analyse(rules: Sequence[Rule], by_path: dict[str, SchemaField]) -> list[Finding]:
    """The findings of the fields that have at least one conditional rule."""
    groups: dict[str, list[Rule]] = {}
    for rule in rules:
        groups.setdefault(general(rule.pattern), []).append(rule)
    findings: list[Finding] = []
    for name, group in groups.items():
        if any(rule.when is not None for rule in group):
            findings += _analyse_field(name, group, by_path)
    return findings


def _domains(group: Sequence[Rule], by_path: dict[str, SchemaField]) -> dict[str, list[Choice]] | None:
    literals: dict[str, list[Literal]] = {}
    for rule in group:
        if rule.when is not None:
            for compare in comparisons(rule.when.node):
                literals.setdefault(format_path(compare.path), []).extend(compare.values)
    domains: dict[str, list[Choice]] = {}
    for path, values in literals.items():
        item = by_path.get(general(_parse(path)))
        domain = _domain(path, item, values) if item is not None else None
        if domain is None:
            return None
        domains[path] = [Choice(choice.value, choice.text, path) for choice in domain]
    return domains


def _analyse_field(name: str, group: list[Rule], by_path: dict[str, SchemaField]) -> list[Finding]:
    first = next(rule for rule in group if rule.when is not None)
    domains = _domains(group, by_path)
    if domains is None:
        return []  # a condition field the analysis cannot enumerate (or one the check reported)
    names = list(domains)
    total = math.prod(len(domains[path]) for path in names)
    if total > COMBINATION_LIMIT:
        return [Finding("info", first, f"{name}: {total} combinations of condition values, more than "
                        f"{COMBINATION_LIMIT}: overlaps and gaps not analysed")]
    item = by_path.get(name)
    findings: list[Finding] = []
    ever_true = [rule.when is None for rule in group]
    pairs: dict[tuple[int, int], list[Choice]] = {}
    uncovered: list[list[Choice]] = []
    for combination in itertools.product(*(domains[path] for path in names)):
        values = dict(zip(names, combination, strict=True))
        applying = [index for index, rule in enumerate(group) if _holds(rule, values)]
        for index in applying:
            ever_true[index] = True
        if not applying:
            uncovered.append(list(combination))
        for a, b in itertools.combinations(applying, 2):
            pairs.setdefault((a, b), list(combination))
    for index, rule in enumerate(group):
        if not ever_true[index]:
            findings.append(Finding("warning", rule, f"when: the condition can never be true ({rule.when.text})"
                                    if rule.when else "never applies"))
    for (a, b), combination in pairs.items():
        left, right = group[a], group[b]
        where = _show(combination, left, right)
        if left.same_check(right):
            findings.append(Finding("info", right, f"checks the same as [{_section(left)}] {where}"))
        elif _compatible(left, right, item):
            findings.append(Finding("info", right, f"[{_section(left)}] also applies {where}: "
                                    "a value must pass both"))
        else:
            findings.append(Finding("error", right, f"contradicts [{_section(left)}] {where}: "
                                    "no value passes both"))
    if uncovered:
        examples = "; ".join(", ".join(choice.text for choice in combination)
                             for combination in uncovered[:_EXAMPLES])
        more = f" and {len(uncovered) - _EXAMPLES} more" if len(uncovered) > _EXAMPLES else ""
        findings.append(Finding("info", first, f"{name} is not checked when {examples}{more} "
                                f"({len(uncovered)} of {total} combinations)"))
    return findings


def _holds(rule: Rule, values: dict[str, Choice]) -> bool:
    if rule.when is None:
        return True
    return rule.when.predicate([values[format_path(path)].value for path in rule.when.paths])  # type: ignore[misc]


def _show(combination: list[Choice], *rules: Rule) -> str:
    used = {format_path(path) for rule in rules if rule.when is not None for path in rule.when.paths}
    shown = [choice.text for choice in combination if choice.path in used]
    return f"when {', '.join(shown)}" if shown else "always"


def _section(rule: Rule) -> str:
    return f"{format_path(rule.pattern)} #{rule.label}" if rule.label else format_path(rule.pattern)


def _compatible(left: Rule, right: Rule, item: SchemaField | None) -> bool:
    """Whether some value passes both rules (as far as the schema tells)."""
    low = max((bound for bound in (left.minimum, right.minimum) if bound is not None), default=None)
    high = min((bound for bound in (left.maximum, right.maximum) if bound is not None), default=None)
    if low is not None and high is not None and low > high:
        return False
    numbers = {name.lower(): number for name, number in item.enum_values} if item is not None else {}

    def key(text: str) -> object:
        lowered = text.lower()
        if lowered in numbers:
            return numbers[lowered]
        try:
            return int(text, 0)
        except ValueError:
            pass
        try:
            return float(text)
        except ValueError:
            return lowered

    sets = [{key(value) for value in rule.expected} for rule in (left, right) if rule.expected]
    allowed = set.intersection(*sets) if sets else None
    if allowed is not None and not allowed:
        return False
    if allowed is not None:
        numeric = [value for value in allowed if isinstance(value, (int, float))]
        if len(numeric) == len(allowed) and not any(
                (low is None or value >= low) and (high is None or value <= high) for value in numeric):
            return False
    return True


# -- decision tables ------------------------------------------------------------------


@dataclass(slots=True)
class Row:
    rule: str  # the rule's ID; several rows when its condition has alternatives (or)
    cells: dict[str, str]  # condition field -> constraint; a field not in the dict: any value
    expected: list[str]
    minimum: int | float | None
    maximum: int | float | None
    never_decreases: bool
    when: str | None = None  # the raw condition when it has too many alternatives to show
    line: int | None = None  # the line of the rule's [section] in the file, when known


@dataclass(slots=True)
class Table:
    field: str
    columns: list[str]
    rows: list[Row] = field(default_factory=list)
    # Condition values no rule covers, one dict per gap (condition field -> value; a field not
    # in the dict: any value); None when not looked for (no schema, or too many combinations).
    gaps: list[dict[str, str]] | None = None
    gaps_more: int = 0  # gaps not in ``gaps`` (more than GAP_LIMIT)

    def as_json(self) -> dict[str, object]:
        return {"field": self.field, "columns": self.columns, "rows": [
            {"rule": row.rule, "cells": row.cells, "expected": row.expected, "min": row.minimum,
             "max": row.maximum, "never_decreases": row.never_decreases, "when": row.when, "line": row.line}
            for row in self.rows], "gaps": self.gaps, "gaps_more": self.gaps_more}

    def lines(self) -> list[str]:
        checks = [name for name, used in (
            ("expected", any(row.expected for row in self.rows)),
            ("min", any(row.minimum is not None for row in self.rows)),
            ("max", any(row.maximum is not None for row in self.rows)),
            ("never_decreases", any(row.never_decreases for row in self.rows))) if used]
        raw = any(row.when is not None for row in self.rows)
        header = ["rule", *self.columns, *(["when"] if raw else []), *checks]
        body = []
        for row in self.rows:
            values = {"expected": ", ".join(row.expected), "min": _number(row.minimum),
                      "max": _number(row.maximum), "never_decreases": "yes" if row.never_decreases else ""}
            body.append([row.rule, *(row.cells.get(column, "-") if row.when is None else ""
                                     for column in self.columns),
                         *([row.when or ""] if raw else []), *(values[name] or "-" for name in checks)])
        for gap in self.gaps or []:
            body.append(["gap", *(gap.get(column, "-") for column in self.columns), *([""] if raw else []),
                         *(("not checked" if index == 0 else "") for index in range(len(checks)))])
        widths = [max(len(text) for text in column) for column in zip(header, *body, strict=True)]
        rows = [header, ["-" * width for width in widths], *body]
        more = [f"  ... and {self.gaps_more} more gaps"] if self.gaps_more else []
        return [f"{self.field}:", *("  " + "  ".join(text.ljust(width) for text, width in
                                                    zip(row, widths, strict=True)).rstrip() for row in rows),
                *more]


def _number(value: int | float | None) -> str:
    if value is None:
        return ""
    return f"{value:g}" if isinstance(value, float) else str(value)


def decision_tables(rules: Sequence[Rule], only: str | None = None,
                    by_path: dict[str, SchemaField] | None = None) -> list[Table]:
    """The rules of each field (or of the field ``only``) as a decision table; with the
    schema's fields (``by_path``), with its gaps too."""
    groups: dict[str, list[Rule]] = {}
    for rule in rules:
        groups.setdefault(format_path(rule.pattern), []).append(rule)
    if only is not None:
        groups = {name: group for name, group in groups.items() if name in (only, general(_parse(only)))}
    tables = []
    for name, group in groups.items():
        columns = list(dict.fromkeys(format_path(path) for rule in group if rule.when is not None
                                     for path in rule.when.paths))
        table = Table(name, columns)
        for rule in group:
            checks = (list(rule.expected), rule.minimum, rule.maximum, rule.never_decreases)
            if rule.when is None:
                table.rows.append(Row(rule.id, {}, *checks))
                continue
            clauses = disjunctive_form(rule.when.node, ROW_LIMIT)
            if clauses is None:
                table.rows.append(Row(rule.id, {}, *checks, when=rule.when.text))
                continue
            for clause in clauses:
                table.rows.append(Row(rule.id, _cells(clause), *checks))
        if by_path is not None:
            gaps = table_gaps(group, by_path)
            if gaps is not None:
                table.gaps, table.gaps_more = gaps[:GAP_LIMIT], max(0, len(gaps) - GAP_LIMIT)
        tables.append(table)
    return tables


def table_gaps(group: Sequence[Rule], by_path: dict[str, SchemaField]) -> list[dict[str, str]] | None:
    """The combinations of condition values no rule of ``group`` (one field's rules) covers,
    merged where a condition field takes every value (that field then left out: any value);
    None when they cannot be enumerated."""
    if not any(rule.when is not None for rule in group):
        return []  # a rule without a condition always applies
    domains = _domains(group, by_path)
    if domains is None:
        return None
    names = list(domains)
    if math.prod(len(domains[path]) for path in names) > COMBINATION_LIMIT:
        return None
    rows: list[tuple[int, ...]] = []  # an index into each domain; -1: any value
    for combination in itertools.product(*(range(len(domains[path])) for path in names)):
        values = {path: domains[path][index] for path, index in zip(names, combination, strict=True)}
        if not any(_holds(rule, values) for rule in group):
            rows.append(combination)
    for column, path in enumerate(names):
        groups: dict[tuple[int, ...], list[tuple[int, ...]]] = {}
        for row in rows:
            groups.setdefault(row[:column] + row[column + 1:], []).append(row)
        merged: list[tuple[int, ...]] = []
        for key, members in groups.items():
            if len({row[column] for row in members}) == len(domains[path]):
                merged.append(key[:column] + (-1,) + key[column:])
            else:
                merged += members
        rows = merged
    return [{path: _value_text(domains[path][index], path) for path, index in zip(names, row, strict=True)
             if index >= 0} for row in rows]


def _value_text(choice: Choice, path: str) -> str:
    """A domain value as a table cell: ``== idle`` for ``status.mode == idle``."""
    return choice.text[len(path) + 1:] if choice.text.startswith(path + " ") else choice.text


def _parse(text: str) -> Path:
    from sirr.core.rules import RulesError, parse_path

    try:
        return parse_path(text)
    except RulesError:
        return (text,)


def _cells(clause: list[Compare]) -> dict[str, str]:
    by_path: dict[str, list[Compare]] = {}
    for compare in clause:
        by_path.setdefault(format_path(compare.path), []).append(compare)
    return {path: _cell(compares) for path, compares in by_path.items()}


def _cell(compares: list[Compare]) -> str:
    """The comparisons of one field in one alternative, combined into one constraint."""
    allowed: list[str] | None = None
    excluded: list[str] = []
    low: tuple[float, bool] | None = None  # bound, inclusive
    high: tuple[float, bool] | None = None
    for compare in compares:
        texts = [value.text for value in compare.values]
        if compare.op in ("==", "in"):
            allowed = texts if allowed is None else [text for text in allowed if text in texts]
        elif compare.op in ("!=", "not in"):
            excluded += [text for text in texts if text not in excluded]
        else:
            bound = float(compare.values[0].value)  # type: ignore[arg-type]
            if compare.op in (">", ">="):
                candidate = (bound, compare.op == ">=")
                if low is None or candidate[0] > low[0] or (candidate[0] == low[0] and not candidate[1]):
                    low = candidate
            else:
                candidate = (bound, compare.op == "<=")
                if high is None or candidate[0] < high[0] or (candidate[0] == high[0] and not candidate[1]):
                    high = candidate
    parts = []
    if allowed is not None:
        allowed = [text for text in allowed if text not in excluded]
        if not allowed:
            return "never"
        parts.append(f"== {allowed[0]}" if len(allowed) == 1 else f"in ({', '.join(allowed)})")
    elif excluded:
        parts.append(f"!= {excluded[0]}" if len(excluded) == 1 else f"not in ({', '.join(excluded)})")
    if low is not None and high is not None and (low[0] > high[0] or (low[0] == high[0]
                                                                     and not (low[1] and high[1]))):
        return "never"
    if low is not None and high is not None and low[1] and high[1]:
        parts.append(f"{low[0]:g}..{high[0]:g}")
    else:
        if low is not None:
            parts.append(f"{'>=' if low[1] else '>'} {low[0]:g}")
        if high is not None:
            parts.append(f"{'<=' if high[1] else '<'} {high[0]:g}")
    return " ".join(parts)


__all__ = ["COMBINATION_LIMIT", "GAP_LIMIT", "ROW_LIMIT", "Finding", "Row", "Table", "analyse",
           "check_condition", "decision_tables", "table_gaps"]
