"""Optional expected-value rules (rules.ini) producing warnings, never decode failures.

Each section of rules.ini is one rule; the section name is a field path such
as ``header.version`` or ``items[*].value`` (``[*]`` applies the rule to every
array element). Keys:

- ``expected``: comma-separated allowed values. Enum fields match by name or
  number, booleans accept true/false spellings, integers accept decimal or
  ``0x`` hex, byte fields accept hex.
- ``min`` / ``max``: inclusive numeric range (enum fields use their number).
- ``never_decreases = true``: the value must not be smaller than in the
  previous decoded message (equal is fine), e.g. a timestamp or a counter.
- ``when``: the rule applies only to messages in which this condition holds
  (``sirr.core.conditions``, D-14). The section name may then carry a label,
  ``[status.flag #valid]``, so that one field can have several rules; the
  rule's ID is ``status.flag#valid``. Every rule whose condition holds is
  checked; a rule whose condition names a field the message does not have is
  skipped. With ``never_decreases`` the value is compared with the last
  message in which the condition held.

No field names or values are built in; everything comes from the file.
"""

from __future__ import annotations

import configparser
import math
import re
from collections.abc import Iterator, Sequence
from dataclasses import dataclass
from pathlib import Path

from sirr.core.changes import FieldPath
from sirr.core.conditions import WILDCARD, Condition, ConditionError, format_path
from sirr.core.conditions import describe as describe_condition
from sirr.decoding import EnumValue, FieldValue, NormalizedStruct

_PATH_TOKEN = re.compile(r"\.?([A-Za-z_][A-Za-z0-9_]*)|\[(\d+|\*)\]")
_KNOWN_KEYS = frozenset({"expected", "min", "max", "never_decreases", "when"})
_CHECKS = _KNOWN_KEYS - {"when"}
_SECTION_NAME = re.compile(r"([^#\s]+)\s*(?:#\s*(\S*))?")
_LABEL = re.compile(r"[A-Za-z0-9_-]+")


class RulesError(Exception):
    """Raised when rules.ini is missing, unreadable or invalid."""


@dataclass(frozen=True, slots=True)
class FieldWarning:
    path: FieldPath
    message: str

    @property
    def field(self) -> str:
        return format_path(self.path)

    def __str__(self) -> str:
        return f"{self.field}: {self.message}" if self.path else self.message


@dataclass(frozen=True, slots=True)
class Rule:
    """``pattern`` is a field path in which ``WILDCARD`` matches every array index."""

    pattern: tuple[str | int, ...]
    expected: tuple[str, ...] = ()
    # int for an integral bound, so that 64-bit values are compared exactly
    minimum: int | float | None = None
    maximum: int | float | None = None
    never_decreases: bool = False
    label: str = ""  # after '#' in the section name
    when: Condition | None = None

    @property
    def id(self) -> str:
        """``field.path`` or ``field.path#label``."""
        path = format_path(self.pattern)
        return f"{path}#{self.label}" if self.label else path

    def same_check(self, other: Rule) -> bool:
        """Whether both rules expect the same of their field."""
        return (self.expected, self.minimum, self.maximum, self.never_decreases) == \
            (other.expected, other.minimum, other.maximum, other.never_decreases)


def parse_path(text: str) -> tuple[str | int, ...]:
    parts: list[str | int] = []
    position = 0
    while position < len(text):
        match = _PATH_TOKEN.match(text, position)
        if match is None:
            raise RulesError(f"invalid field path '{text}'")
        name, index = match.groups()
        if name is not None:
            # Names are separated by dots; only the first one has none.
            if match.group(0).startswith(".") != bool(parts):
                raise RulesError(f"invalid field path '{text}'")
            parts.append(name)
        else:
            parts.append(WILDCARD if index == WILDCARD else int(index))
        position = match.end()
    if not parts or not isinstance(parts[0], str) or parts[0] == WILDCARD:
        raise RulesError(f"invalid field path '{text}'")
    return tuple(parts)


def describe_rule(rule: Rule) -> dict[str, object]:
    """A rule as JSON for session.json: the field path, expected values and limits.

    A conditional rule also has its ``id``, ``label``, ``when`` (the text) and
    ``condition`` (the parsed condition as a tree).
    """
    described: dict[str, object] = {
        "field": format_path(rule.pattern),
        "expected": list(rule.expected),
        "min": rule.minimum,
        "max": rule.maximum,
        "never_decreases": rule.never_decreases,
    }
    if rule.label or rule.when is not None:
        described["id"] = rule.id
        described["label"] = rule.label or None
        described["when"] = rule.when.text if rule.when is not None else None
        described["condition"] = describe_condition(rule.when.node) if rule.when is not None else None
    return described


def load_rules(path: str | Path) -> list[Rule]:
    path = Path(path)
    parser = configparser.ConfigParser(interpolation=None)
    try:
        with path.open(encoding="utf-8-sig") as file:  # also as saved by Notepad with a BOM
            parser.read_file(file)
    except FileNotFoundError:
        raise RulesError(f"rules file not found: {path}") from None
    except (OSError, UnicodeDecodeError) as exc:
        raise RulesError(f"cannot read rules file {path}: {exc}") from exc
    except configparser.Error as exc:
        raise RulesError(f"invalid INI syntax in {path}: {exc}") from exc

    if parser.defaults():
        raise RulesError(f"{path}: [DEFAULT] section is not supported")
    rules = [_parse_rule(section, parser[section]) for section in parser.sections()]
    seen: dict[str, str] = {}
    for section, rule in zip(parser.sections(), rules, strict=True):
        if rule.id in seen:
            raise RulesError(f"[{section}] the same rule as [{seen[rule.id]}] ({rule.id})")
        seen[rule.id] = section
    return rules


def split_section(section: str) -> tuple[tuple[str | int, ...], str]:
    """The field path and the label of a section name such as ``status.flag #valid``."""
    match = _SECTION_NAME.fullmatch(section.strip())
    if match is None:
        raise RulesError(f"[{section}] expected a field path, optionally followed by #label")
    path, label = match.group(1), match.group(2)
    if label is not None and not _LABEL.fullmatch(label):
        raise RulesError(f"[{section}] a label after # is letters, digits, _ and -, "
                         f"such as [{path} #valid]")
    return parse_path(path), label or ""


def _parse_rule(section: str, values: configparser.SectionProxy) -> Rule:
    unknown = set(values) - _KNOWN_KEYS
    if unknown:
        raise RulesError(f"[{section}] unknown key '{sorted(unknown)[0]}'")
    if not set(values) & _CHECKS:
        raise RulesError(f"[{section}] needs at least one of: expected, min, max, never_decreases")
    pattern, label = split_section(section)
    when = None
    if "when" in values:
        try:
            when = Condition.build(values["when"], pattern)
        except ConditionError as exc:
            raise RulesError(f"[{section}] when: {exc}") from None

    expected: tuple[str, ...] = ()
    if "expected" in values:
        expected = tuple(item.strip() for item in values["expected"].split(","))
        if not all(expected):
            raise RulesError(f"[{section}] expected: empty value in '{values['expected']}'")
    minimum = _parse_bound(section, "min", values.get("min"))
    maximum = _parse_bound(section, "max", values.get("max"))
    if minimum is not None and maximum is not None and minimum > maximum:
        raise RulesError(f"[{section}] min must not be greater than max")
    never_decreases = False
    if "never_decreases" in values:
        state = configparser.ConfigParser.BOOLEAN_STATES.get(values["never_decreases"].strip().lower())
        if state is None:
            raise RulesError(f"[{section}] never_decreases: expected true or false, "
                             f"got '{values['never_decreases']}'")
        never_decreases = state
    return Rule(pattern, expected, minimum, maximum, never_decreases, label, when)


def _parse_bound(section: str, key: str, value: str | None) -> int | float | None:
    if value is None:
        return None
    try:
        if _looks_integral(value):
            return int(value, 0)
        number = float(value)
    except ValueError:
        raise RulesError(f"[{section}] {key}: expected a number, got '{value}'") from None
    if not math.isfinite(number):
        raise RulesError(f"[{section}] {key}: must be finite, got '{value}'")
    return number


def _looks_integral(value: str) -> bool:
    return bool(re.fullmatch(r"[+-]?(0[xX][0-9a-fA-F]+|\d+)", value.strip()))


class RuleEvaluator:
    """Checks normalized messages against rules. Never raises for message content.

    Also tracks which rules have never found their field in any evaluated
    message (for a conditional rule: the field and every field of its
    condition), which usually means a mistyped path. Not thread-safe: use it
    from a single thread.
    """

    def __init__(self, rules: Sequence[Rule]) -> None:
        self._rules = tuple(rules)
        self._matched = [False] * len(self._rules)
        self._unmatched = tuple(rule.id for rule in self._rules)
        # The positions of [*] in each rule's path: their indexes bind [*] in its condition.
        self._stars = tuple(tuple(i for i, part in enumerate(rule.pattern) if part == WILDCARD)
                            for rule in self._rules)
        self._ordered = any(rule.never_decreases and rule.when is None for rule in self._rules)
        # never_decreases: the values of the previous evaluated message, per rule and field
        self._previous: dict[tuple[int, FieldPath], int | float] = {}
        # ... and for a conditional rule, of the last message in which its condition held
        self._previous_when: dict[tuple[int, FieldPath], int | float] = {}

    def __bool__(self) -> bool:
        return bool(self._rules)

    def copy(self) -> RuleEvaluator:
        """An evaluator with the same rules and the same state, which changes apart from this one."""
        other = RuleEvaluator.__new__(RuleEvaluator)
        other._rules, other._stars, other._ordered = self._rules, self._stars, self._ordered
        other._matched, other._unmatched = list(self._matched), self._unmatched
        other._previous, other._previous_when = dict(self._previous), dict(self._previous_when)
        return other

    @property
    def unmatched(self) -> tuple[str, ...]:
        """IDs of the rules that have not matched a field in any message so far."""
        return self._unmatched

    def evaluate(self, message: NormalizedStruct) -> tuple[FieldWarning, ...]:
        warnings: list[FieldWarning] = []
        newly_matched = False
        current: dict[tuple[int, FieldPath], int | float] = {}
        for index, rule in enumerate(self._rules):
            when = rule.when
            stars = self._stars[index]
            for path, value in _resolve(message, rule.pattern, ()):
                if when is not None:
                    holds = when.test(message, [path[i] for i in stars] if stars else ())
                    if holds is None:
                        continue  # a field of the condition is not in this message
                    if not self._matched[index]:
                        self._matched[index] = newly_matched = True
                    if not holds:
                        continue
                elif not self._matched[index]:
                    self._matched[index] = newly_matched = True
                problem = _check(rule, value)
                if problem is None and rule.never_decreases:
                    if when is None:
                        problem = self._check_order(index, path, value, self._previous, current)
                    else:
                        problem = self._check_order(index, path, value, self._previous_when,
                                                    self._previous_when)
                if problem is not None:
                    if when is not None:
                        problem = f"{problem} (when {when.text})"
                    warnings.append(FieldWarning(path, problem))
        if self._ordered:
            self._previous = current
        if newly_matched:
            self._unmatched = tuple(
                rule.id for rule, matched in zip(self._rules, self._matched, strict=True) if not matched
            )
        return tuple(warnings)

    @staticmethod
    def _check_order(index: int, path: FieldPath, value: FieldValue,
                     previous: dict[tuple[int, FieldPath], int | float],
                     current: dict[tuple[int, FieldPath], int | float]) -> str | None:
        number = _numeric(value)
        if number is None:
            return f"{_describe(value)}: never_decreases needs a numeric value"
        if isinstance(number, float) and math.isnan(number):
            return None
        before = previous.get((index, path))
        current[(index, path)] = number
        if before is not None and number < before:
            return f"{_describe(value)}: went back from {_format_bound(before)}"
        return None


def _resolve(
    value: FieldValue, pattern: tuple[str | int, ...], path: FieldPath
) -> Iterator[tuple[FieldPath, FieldValue]]:
    """Yield the fields matching ``pattern``. Missing fields match nothing."""
    if not pattern:
        yield path, value
        return
    head, rest = pattern[0], pattern[1:]
    if head == WILDCARD:
        if isinstance(value, list):
            for index, item in enumerate(value):
                yield from _resolve(item, rest, path + (index,))
    elif isinstance(head, int):
        if isinstance(value, list) and head < len(value):
            yield from _resolve(value[head], rest, path + (head,))
    elif isinstance(value, NormalizedStruct) and head in value.fields:
        yield from _resolve(value.fields[head], rest, path + (head,))


def accepts(rule: Rule, value: FieldValue) -> bool:
    """Whether the value passes the rule's expected values and limits (not never_decreases)."""
    return _check(rule, value) is None


def _check(rule: Rule, value: FieldValue) -> str | None:
    if isinstance(value, (NormalizedStruct, list)):
        kind = "a structure" if isinstance(value, NormalizedStruct) else "an array"
        return f"rule cannot be applied to {kind}"
    shown = _describe(value)
    if rule.expected and not any(_matches(item, value) for item in rule.expected):
        allowed = ", ".join(rule.expected)
        prefix = "expected" if len(rule.expected) == 1 else "expected one of"
        return f"{shown}: {prefix} {allowed}"
    if rule.minimum is None and rule.maximum is None:
        return None
    number = _numeric(value)
    if number is None:
        return f"{shown}: range rule needs a numeric value"
    if isinstance(number, float) and math.isnan(number):
        return f"{shown}: not a number"
    if rule.minimum is not None and number < rule.minimum:
        return f"{shown}: below minimum {_format_bound(rule.minimum)}"
    if rule.maximum is not None and number > rule.maximum:
        return f"{shown}: above maximum {_format_bound(rule.maximum)}"
    return None


def _matches(item: str, value: FieldValue) -> bool:
    if isinstance(value, EnumValue):
        return item == value.name or _parse_int(item) == value.value
    if isinstance(value, bool):
        state = configparser.ConfigParser.BOOLEAN_STATES.get(item.lower())
        return state is value
    if isinstance(value, int):
        return _parse_int(item) == value
    if isinstance(value, float):
        try:
            return float(item) == value
        except ValueError:
            return False
    if isinstance(value, str):
        return _unquote(item) == value
    if isinstance(value, bytes):
        try:
            return bytes.fromhex(item.removeprefix("0x")) == value
        except ValueError:
            return False
    return value is None and item.lower() in ("none", "null")


def _parse_int(item: str) -> int | None:
    try:
        return int(item, 0)
    except ValueError:
        return None


def _unquote(item: str) -> str:
    if len(item) >= 2 and item[0] == item[-1] and item[0] in "'\"":
        return item[1:-1]
    return item


def _numeric(value: FieldValue) -> int | float | None:
    """The value as a number; integers stay int (exact, unlike float beyond 2**53)."""
    if isinstance(value, EnumValue):
        return value.value
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return value
    return None


def _describe(value: FieldValue) -> str:
    if isinstance(value, EnumValue):
        return f"{value.name} ({value.value})"
    if isinstance(value, bytes):
        return value.hex(" ") or "(empty)"
    return repr(value) if isinstance(value, str) else str(value)


def _format_bound(bound: int | float) -> str:
    if isinstance(bound, int):
        return str(bound)
    return str(int(bound)) if bound.is_integer() else str(bound)
