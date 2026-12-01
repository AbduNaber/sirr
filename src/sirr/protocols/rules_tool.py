"""The rules file of a protocol: a template with every field, and checking a file against the schema.

The template lists every field of the schema with what it holds, each as a
commented-out rule; removing the ``;`` of a rule's lines turns it on. The check
reads a rules file with the monitor's own parser and then compares every rule
with the schema: fields that do not exist (with the closest names), enum values
the enum does not have, limits on fields that are not numbers, ``min`` above
``max``. Conditional rules (``when``) are checked and analysed by
``sirr.protocols.rules_analysis``. Each problem is an error, a warning or a
note (info); only errors make the check fail.
"""

from __future__ import annotations

import configparser
import difflib
import re
from dataclasses import dataclass
from pathlib import Path

from sirr.core.rules import WILDCARD, Rule, RulesError, format_path, load_rules, split_section
from sirr.protocols.rules_analysis import Table, analyse, check_condition, decision_tables
from sirr.protocols.schema import SchemaField

_SECTION = re.compile(r"^\s*\[(.+)\]\s*$")


def rules_template(protocol: str, fields: list[SchemaField]) -> str:
    lines = [
        f"; Expected-value rules of protocol {protocol}, made by sirr protocol add.",
        "; Every field is listed below with what it holds, its rule commented out.",
        "; To check a field, remove the ';' before its [section] and the keys you use:",
        ";   expected  allowed values, comma-separated (enums by name or number,",
        ";             booleans true/false, integers decimal or 0x hex, bytes as hex)",
        ";   min, max  inclusive limits for numbers (enums use their number)",
        ";   never_decreases = true  the value must not be smaller than in the",
        ";             previous message (a timestamp or a counter)",
        ";   when      the rule applies only when this condition holds, e.g.",
        ";             when = mode in (IDLE, ACTIVE) and level >= 3",
        ";             (== != < <= > >=, in (A, B), not in (A, B), and, or, not)",
        "; Several rules for one field: give each section a label, [field #name].",
        "; A value outside the rule gives a warning; the message still counts as decoded.",
        "; Check the file with: sirr rules check " + protocol + " (--table: as tables)",
        "",
    ]
    for item in fields:
        if item.is_structure:
            lines += [f"; ===== {item.path} ({'one of several structures' if item.type_name == 'switch' else 'structure'}, "
                      f"{item.fields} field{'s' if item.fields != 1 else ''}) =====", ""]
            continue
        note = " (not in every message)" if item.conditional else ""
        lines.append(f"; {item.path}   {item.describe()}{note}")
        lines.append(f";[{item.path}]")
        if item.kind == "enum":
            lines.append(";expected = " + ", ".join(name for name, _ in item.enum_values))
        elif item.kind == "boolean":
            lines.append(";expected = true")
        elif item.kind in ("integer", "float"):
            lines += [";min =", ";max =", ";never_decreases = true"]
        elif item.kind == "computed":
            lines.append(";expected =")
        else:
            lines.append(";expected =")
        lines.append("")
    return "\n".join(lines)


@dataclass(frozen=True, slots=True)
class Problem:
    line: int  # 0 when unknown
    section: str
    message: str
    severity: str = "error"  # error, warning, info

    def __str__(self) -> str:
        where = f"line {self.line}" if self.line else "file"
        prefix = "" if self.severity == "error" else f"{'note' if self.severity == 'info' else 'warning'}: "
        return f"  {where:<9} [{self.section}]  {prefix}{self.message}"

    def as_json(self) -> dict[str, object]:
        return {"line": self.line or None, "section": self.section, "severity": self.severity,
                "message": self.message}


@dataclass(frozen=True, slots=True)
class CheckResult:
    problems: list[Problem]
    rules: int  # rules read
    tables: list[Table] | None = None  # decision tables, when asked for

    @property
    def errors(self) -> list[Problem]:
        return [problem for problem in self.problems if problem.severity == "error"]

    @property
    def ok(self) -> bool:
        return not self.errors

    def summary(self) -> str:
        """``OK: 3 rules active`` or ``2 problems found``, with the warnings and notes counted."""
        def count(number: int, word: str) -> str:
            return f"{number} {word}{'s' if number != 1 else ''}"

        others = [count(n, word) for n, word in (
            (sum(p.severity == "warning" for p in self.problems), "warning"),
            (sum(p.severity == "info" for p in self.problems), "note")) if n]
        extra = f" ({', '.join(others)})" if others else ""
        if self.errors:
            return f"{count(len(self.errors), 'problem')} found{extra}"
        return f"OK: {count(self.rules, 'rule')} active{extra}"

    def as_json(self) -> dict[str, object]:
        data: dict[str, object] = {"ok": self.ok, "rules": self.rules,
                                   "problems": [problem.as_json() for problem in self.problems]}
        if self.tables is not None:
            data["tables"] = [table.as_json() for table in self.tables]
        return data


def check_rules(path: Path, fields: list[SchemaField] | None, table: str | None = None) -> CheckResult:
    """Problems of a rules file; with ``fields`` (the schema's), against the schema too.

    With ``table`` ("" for every field, or a field path), the result also holds
    the decision tables of the rules.
    """
    lines = _section_lines(path)
    try:
        rules = load_rules(path)
    except RulesError as exc:
        message, section = str(exc), _section_of(str(exc))
        message = message.removeprefix(f"[{section}] ") if section else message
        return CheckResult([Problem(_line_of(str(exc), lines), section, message)], 0)
    by_path = {item.path: item for item in fields} if fields is not None else None
    tables = decision_tables(rules, table or None, by_path) if table is not None else None
    for item in tables or []:
        for row in item.rows:
            row.line = lines.get(row.rule)
    if by_path is None:
        return CheckResult([], len(rules), tables)
    problems: list[Problem] = []
    known: list[Rule] = []
    for rule in rules:
        text = _section_name(rule)
        general = format_path(tuple(WILDCARD if isinstance(p, int) else p for p in rule.pattern))
        line = lines.get(rule.id, 0)
        item = by_path.get(general)
        if item is None:
            close = difflib.get_close_matches(general, list(by_path), n=1, cutoff=0.6)
            hint = f" (did you mean {close[0]}?)" if close else ""
            problems.append(Problem(line, text, f"no such field in the schema{hint}"))
            continue
        found = _check_values(rule, item, text, line)
        found += [Problem(line, text, finding.message, finding.severity)
                  for finding in check_condition(rule, by_path)]
        problems += found
        if not any(problem.severity == "error" for problem in found):
            known.append(rule)
    problems += [Problem(lines.get(finding.rule.id, 0), _section_name(finding.rule), finding.message,
                         finding.severity) for finding in analyse(known, by_path)]
    return CheckResult(problems, len(rules), tables)


def _section_name(rule: Rule) -> str:
    path = format_path(rule.pattern)
    return f"{path} #{rule.label}" if rule.label else path


def _check_values(rule: Rule, item: SchemaField, text: str, line: int) -> list[Problem]:
    problems = []
    if item.is_structure:
        return [Problem(line, text, "is a structure: rules apply to the fields inside it")]
    numeric = item.kind in ("integer", "float", "enum")
    if (rule.minimum is not None or rule.maximum is not None) and not numeric and item.kind != "computed":
        problems.append(Problem(line, text, f"min/max need a number, but this field is {item.describe()}"))
    if rule.never_decreases and item.kind not in ("integer", "float", "computed"):
        problems.append(Problem(line, text, f"never_decreases needs a number, but this field is {item.describe()}"))
    if rule.minimum is not None and rule.maximum is not None and rule.minimum > rule.maximum:
        problems.append(Problem(line, text, f"min {rule.minimum:g} is greater than max {rule.maximum:g}"))
    if item.kind == "integer" and item.minimum is not None and item.maximum is not None:
        for name, limit in (("min", rule.minimum), ("max", rule.maximum)):
            if limit is not None and not item.minimum <= limit <= item.maximum:
                problems.append(Problem(line, text, f"{name} {limit:g} is outside what a "
                                        f"{item.type_name} can hold ({item.minimum} .. {item.maximum})"))
    if item.kind == "enum":
        names = {name.lower() for name, _ in item.enum_values}
        numbers = {value for _, value in item.enum_values}
        for value in rule.expected:
            if value.lower() not in names and not _is_number_in(value, numbers):
                choices = ", ".join(name for name, _ in item.enum_values)
                problems.append(Problem(line, text, f"{value!r} is not a value of enum "
                                        f"{item.enum_name} ({choices})"))
    if item.kind == "boolean":
        for value in rule.expected:
            if value.lower() not in ("true", "false", "yes", "no", "on", "off", "1", "0"):
                problems.append(Problem(line, text, f"{value!r} is not true or false"))
    return problems


def _is_number_in(text: str, numbers: set[int]) -> bool:
    try:
        return int(text, 0) in numbers
    except ValueError:
        return False


def _section_lines(path: Path) -> dict[str, int]:
    """Line numbers of the active ``[section]`` headers, by rule ID."""
    found: dict[str, int] = {}
    try:
        text = path.read_text(encoding="utf-8-sig")
    except (OSError, UnicodeDecodeError):
        return found
    for number, line in enumerate(text.splitlines(), start=1):
        match = _SECTION.match(line)
        if match:
            found.setdefault(_rule_id(match.group(1).strip()), number)
    return found


def _rule_id(section: str) -> str:
    try:
        path, label = split_section(section)
    except RulesError:
        return section
    return f"{format_path(path)}#{label}" if label else format_path(path)


def _section_of(message: str) -> str:
    # The section that starts a message: "[items[*].value #hot] when: ..."; [*] and [2] inside.
    match = re.search(r"\[(\S.*?)\](?=\s|$)", message)
    return match.group(1) if match else ""


def _line_of(message: str, lines: dict[str, int]) -> int:
    section = _section_of(message)
    if section and _rule_id(section) in lines:
        return lines[_rule_id(section)]
    match = re.search(r"line (\d+)", message)
    return int(match.group(1)) if match else 0


__all__ = ["CheckResult", "Problem", "check_rules", "configparser", "rules_template"]
