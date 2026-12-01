"""Values that follow a protocol's rules, and values that break one, for ``sirr send``.

``RuleValues`` is the generator's ``choose`` callback. For a field with a rule
it returns a value the rule accepts: one of the ``expected`` values, a number
between ``min`` and ``max``, and for ``never_decreases`` a value no smaller
than the one sent before. When a message is to break a rule, one field that
rule covers gets a value it refuses: an expected-list value that is not in the
list, one past ``min`` or ``max``, or one below the previous value.

Rules without ``when`` need nothing more: each field's rules are known when the
generator reaches it. With conditional rules (``when``) a message is solved as
a whole before it is written, because a condition may name a field that comes
later in the message:

1. **Skeleton.** A first pass makes a message and learns its fields: which
   exist, how many array elements, which switch case. Fields that decide this
   (array sizes, ``switch-on``, ``if``) get values that the case chosen for
   this message needs.
2. **Solution.** On that skeleton every field gets a value at once: the
   condition of the chosen case is made true, then each field gets a value
   that every rule applying to it accepts, together with the schema's
   ``valid`` values and the ``--set`` ones, until nothing changes.
3. **Writing.** A second pass writes exactly the solution; a message whose
   written fields differ from it is made again.

The cases are taken in turn, like the rules ``--invalid`` breaks: every
alternative (``or``) of every condition, and a message with no case forced.

Values are steady unless ``wild`` (D-18): a field starts from its value in the
message before and keeps it, unless the rules that apply to it now refuse it.
Numbers with limits move by small steps now and then, other numbers, enums,
booleans, texts and array sizes change rarely, ``never_decreases`` fields count
up by one; a case of the conditions lasts ``CASE_SPAN`` messages. With
``wild``, every value is new in every message and the case changes with every
message, as before 0.18.0.
A case that no skeleton can make true is dropped and reported; when no message
can follow the rules at all, ``send`` stops (``SendError``) and says why.
"""

from __future__ import annotations

import configparser
import math
import random
from dataclasses import dataclass, field
from typing import Any

from sirr.core.conditions import MISSING, Compare, disjunctive_form, value_test
from sirr.core.rules import WILDCARD, Rule, accepts, format_path
from sirr.decoding import EnumValue
from sirr.send.ksy_sample import FieldPath, Leaf

ATTEMPTS = 20  # skeletons tried for one case of one message
_CLAUSE_LIMIT = 16  # alternatives of one condition taken as cases
_ROUNDS = 8  # rounds of the solution before it is given up
CASE_SPAN = 20  # messages for which one case of the conditions is kept (steady values)
_RARE = 0.03  # chance that a steady enum, boolean, size or number without limits changes
_MOVES = 0.3  # chance that a steady number with limits moves a step
_STEPS = 50  # steps from one limit to the other
_TEXT_CHANGES = 0.005  # chance that a steady text or bytes field changes
_NUMERIC = ("integer", "enum", "boolean", "float")


def _matches(pattern: tuple[str | int, ...], path: FieldPath) -> bool:
    return len(pattern) == len(path) and all(
        (p == WILDCARD and isinstance(q, int)) or p == q for p, q in zip(pattern, path, strict=True))


@dataclass(frozen=True, slots=True)
class Case:
    """One alternative of a rule's condition, made true in a message."""

    rule: int
    clause: tuple[Compare, ...]

    def describe(self, rules: list[Rule]) -> str:
        parts = []
        for compare in self.clause:
            values = ", ".join(map(str, compare.values))
            shown = f"({values})" if compare.op in ("in", "not in") else values
            parts.append(f"{format_path(compare.path)} {compare.op} {shown}")
        return f"[{_section(rules[self.rule])}] when {' and '.join(parts)}"


@dataclass(slots=True)
class RuleValues:
    rules: list[Rule]
    random: random.Random
    fixed: list[tuple[str | int, ...]] = field(default_factory=list)  # --set paths: never touched
    wild: bool = False  # every value random in every message (no steady values)
    target: int | None = None  # index of the rule to break in this message
    broken: FieldPath | None = None  # where it was broken
    skipped: list[str] = field(default_factory=list)  # cases no message could make true, and why
    failure: str = ""  # why the last message could not be solved
    _previous: dict[FieldPath, int | float] = field(default_factory=dict)
    _pending: dict[FieldPath, int | float] = field(default_factory=dict)
    # conditional rules (see the module text)
    _phase: str = "plain"  # plain (no conditional rule), learn (skeleton) or write
    _case: Case | None = None
    _leaves: dict[FieldPath, tuple[Leaf, Any, bool]] = field(default_factory=dict)  # leaf, value, choosable
    _order: list[FieldPath] = field(default_factory=list)  # the fields of the skeleton, in layout order
    _seen: dict[FieldPath, Any] = field(default_factory=dict)  # written in the second pass
    _solution: dict[FieldPath, Any] = field(default_factory=dict)
    _cases: list[Case | None] | None = None
    _next_case: int = 0
    # steady values: those of the message sent last, and those of the message being made
    _last: dict[FieldPath, Any] = field(default_factory=dict)
    _last_pending: dict[FieldPath, Any] = field(default_factory=dict)
    _texts: dict[FieldPath, object] = field(default_factory=dict)
    _texts_pending: dict[FieldPath, object] = field(default_factory=dict)
    _loose: bool = False  # this attempt takes random values, not steady ones

    def start(self, target: int | None) -> None:
        """Begin a message; ``target`` is the rule to break, or None."""
        self.target, self.broken, self._pending = target, None, {}
        self._last_pending, self._texts_pending = {}, {}

    def commit(self) -> None:
        """The message was sent whole: its values are the previous ones from now on
        (except a broken value: the next message goes on from the one before it)."""
        self._previous.update(self._pending)
        self._last.update((path, value) for path, value in self._last_pending.items() if path != self.broken)
        self._texts.update(self._texts_pending)

    def breakable(self, index: int) -> bool:
        """False for a rule on a field that --set fixes (its value never changes), and for
        a conditional rule whose condition no message can make true."""
        rule = self.rules[index]
        if rule.pattern in self.fixed:
            return False
        return rule.when is None or self._cases is None or any(
            case is not None and case.rule == index for case in self._cases)

    @property
    def conditional(self) -> bool:
        return any(rule.when is not None for rule in self.rules)

    # -- messages ------------------------------------------------------------------

    def prepare(self, generator: Any) -> None:
        """Try every case once; drop (and report in ``skipped``) those no message can make
        true. Raises NoMessage when no message follows the rules at all."""
        if not self.conditional:
            return
        cases = self._all_cases()
        working: list[Case | None] = []
        for case in cases:
            self.start(None)
            if self._attempt(generator, case) is not None:
                working.append(case)
            elif case is not None:
                self.skipped.append(f"{case.describe(self.rules)} is never sent: {self.failure}")
        self.start(None)
        if not working:
            raise NoMessage(self.failure)
        self._cases = working

    def sample(self, generator: Any) -> Any | None:
        """A message from ``generator`` (``valid()``) that follows the rules, after ``start``;
        breaking rule ``target`` if one was given. None when it cannot be made."""
        if not self.conditional:
            self._phase = "plain"
            return generator.valid()
        if self._cases is None:
            self._cases = self._all_cases()
        if self.target is not None:
            rule = self.rules[self.target]
            options: list[Case | None] = [None] if rule.when is None else \
                [case for case in self._cases if case is not None and case.rule == self.target]
            for case in self.random.sample(options, len(options)):
                found = self._attempt(generator, case)
                if found is not None:
                    return found
            return None
        span = 1 if self.wild else CASE_SPAN
        while self._cases:
            case = self._cases[self._next_case // span % len(self._cases)]
            self._next_case += 1
            found = self._attempt(generator, case)
            if found is not None:
                return found
            if case is None:
                return None
            self.skipped.append(f"{case.describe(self.rules)} is never sent: {self.failure}")
            self._cases.remove(case)
        return None

    def _all_cases(self) -> list[Case | None]:
        cases: list[Case | None] = [None]
        for index, rule in enumerate(self.rules):
            if rule.when is not None:
                clauses = disjunctive_form(rule.when.node, _CLAUSE_LIMIT)
                if clauses is None:
                    continue  # too many alternatives: such a rule applies only when it happens to
                cases += [Case(index, tuple(clause)) for clause in clauses]
        return cases

    def _attempt(self, generator: Any, case: Case | None) -> Any | None:
        try:
            return self._attempts(generator, case)
        finally:
            self._loose = False

    def _attempts(self, generator: Any, case: Case | None) -> Any | None:
        target = self.target
        for attempt in range(ATTEMPTS):
            # Steady values first; when they cannot make the case true (another field of
            # the condition must change too), random ones.
            self._loose = attempt > 0
            self._phase, self._case, self._leaves, self._order = "learn", case, {}, []
            self.start(None)
            try:
                generator.valid()
            finally:
                self._phase = "plain"
            self.start(target)
            solution = self._solve(case, target)
            if solution is None:
                continue
            self._phase, self._solution, self._seen = "write", solution, {}
            try:
                sample = generator.valid()
            finally:
                self._phase = "plain"
            if set(self._seen) == set(self._leaves) and all(
                    self._seen[path] == value for path, value in solution.items()):
                return sample
            self.failure = "the schema wrote other values than the solution"
        self.start(target)
        return None

    # -- the generator's callbacks ---------------------------------------------------

    def steady(self, path: FieldPath, make: Any) -> object:
        """The generator asks for the content of a text or bytes field: the one sent last,
        rarely a new one (``make()``); always a new one when wild."""
        last = self._texts.get(path)
        value = make() if self.wild or last is None or self.random.random() < _TEXT_CHANGES else last
        self._texts_pending[path] = value
        return value

    def observe(self, leaf: Leaf, value: object, chosen: bool) -> None:
        """Called by the generator with every value it writes to a number or boolean field."""
        self._last_pending[leaf.path] = _normalized(leaf, value)
        if self._phase == "learn":
            plannable = chosen and not any(_matches(pattern, leaf.path) for pattern in self.fixed)
            self._leaves[leaf.path] = (leaf, _normalized(leaf, value), plannable)
            self._order.append(leaf.path)
        elif self._phase == "write":
            self._seen[leaf.path] = _normalized(leaf, value)

    def __call__(self, leaf: Leaf) -> object | None:
        if leaf.kind not in _NUMERIC:
            return None
        if self._phase == "write":
            value = self._solution.get(leaf.path)
            return None if value is None else _raw(value)
        if self._phase == "learn":
            return self._learn(leaf)
        rules = [(i, r) for i, r in enumerate(self.rules) if _matches(r.pattern, leaf.path)]
        if not rules:
            kept = self._steady(leaf, [])
            return None if kept is None else _raw(kept)
        if self.target is not None and self.broken is None and any(i == self.target for i, _ in rules):
            value = self._invalid(self.rules[self.target], leaf)
            if value is not None:
                self.broken = leaf.path
                return value
        listed = [r for _, r in rules]
        value = self._steady(leaf, listed)
        if value is None or not self._fits(leaf, value, listed):
            value = self._pick(leaf, listed, [])
        if value is None:
            return None
        if any(rule.never_decreases for _, rule in rules):
            self._pending[leaf.path] = _number(_raw(value))
        return _raw(value)

    def _learn(self, leaf: Leaf) -> object | None:
        """First pass: the rules without a condition, and the comparisons of this message's
        case on fields without [*] (array sizes and switches among them)."""
        rules = [r for r in self.rules if r.when is None and _matches(r.pattern, leaf.path)]
        compares = [c for c in (self._case.clause if self._case else ())
                    if c.path == leaf.path and WILDCARD not in c.path]
        kept = self._steady(leaf, rules)
        if kept is not None and self._fits(leaf, kept, rules, [value_test(c.op, c.values) for c in compares]):
            return _raw(kept)
        if not rules and not compares:
            return None
        value = self._pick(leaf, rules, compares)
        return None if value is None else _raw(value)

    # -- the solution ----------------------------------------------------------------

    def _solve(self, case: Case | None, target: int | None) -> dict[FieldPath, Any] | None:
        values = {path: value for path, (_, value, _) in self._leaves.items()}
        pinned: set[FieldPath] = set()
        where: FieldPath | None = None
        if case is not None:
            rule = self.rules[case.rule]
            places = [path for path in self._order if _matches(rule.pattern, path)]
            if not places:
                self.failure = f"no message has {format_path(rule.pattern)}"
                return None
            where = self.random.choice(places)
            by_path: dict[FieldPath, list[Compare]] = {}
            for compare in case.clause:
                by_path.setdefault(_bind(compare.path, rule.pattern, where), []).append(compare)
            for path, compares in by_path.items():
                if path not in self._leaves:
                    self.failure = f"no message has {format_path(path)} with {format_path(where)}"
                    return None
                tests = [value_test(c.op, c.values) for c in compares]
                if not all(test(values[path]) for test in tests):
                    if not self._choosable(path):
                        self.failure = f"{format_path(path)} is fixed by --set"
                        return None
                    own = [r for r in self.rules if r.when is None and _matches(r.pattern, path)]
                    value = self._pick(self._leaves[path][0], own, compares)
                    if value is None:
                        self.failure = f"no value of {format_path(path)} passes its rules and the condition"
                        return None
                    values[path] = value
                pinned.add(path)
        broken = None
        if target is not None:
            rule = self.rules[target]
            places = [where] if where is not None and case is not None and case.rule == target else \
                [path for path in self._order if _matches(rule.pattern, path)]
            for path in places:
                if path is None or not self._choosable(path):
                    continue
                value = self._invalid(rule, self._leaves[path][0])
                if value is not None:
                    values[path] = _normalized(self._leaves[path][0], value)
                    pinned.add(path)
                    broken = path
                    break
            if broken is None:
                self.failure = f"[{_section(rule)}] cannot be broken in this message"
                return None
        for _ in range(_ROUNDS):
            changed = False
            for path in self._order:
                rules = [r for r in self.rules if _matches(r.pattern, path)]
                if not rules or path == broken:
                    continue
                applying = [r for r in rules if r.when is None or self._holds(r, path, values)]
                leaf = self._leaves[path][0]
                if self._fits(leaf, values[path], applying):
                    continue
                if path in pinned or not self._choosable(path):
                    self.failure = (f"{format_path(path)} = {_shown(values[path])} breaks "
                                    f"{_sections(applying)}, and it is fixed by --set or by the condition")
                    return None
                value = self._steady(leaf, applying)
                if value is None or not self._fits(leaf, value, applying):
                    value = self._pick(leaf, applying, [])
                if value is None:
                    self.failure = f"no value of {format_path(path)} passes {_sections(applying)}"
                    return None
                values[path], changed = value, True
            if not changed:
                break
        else:
            self.failure = "the rules keep changing each other's fields"
            return None
        if case is not None and where is not None and not self._holds(self.rules[case.rule], where, values):
            # e.g. another field of the condition is not in this message: the monitor skips the rule
            self.failure = (f"the condition of [{_section(self.rules[case.rule])}] needs fields "
                            f"this message does not have")
            return None
        for path in self._order:
            if path != broken and any(r.never_decreases for r in self.rules
                                      if _matches(r.pattern, path) and (r.when is None
                                                                        or self._holds(r, path, values))):
                self._pending[path] = _number(_raw(values[path]))
        self.broken = broken
        return values

    def _choosable(self, path: FieldPath) -> bool:
        """Not fixed by --set. A field that decides the skeleton (leaf.layout) may change too:
        when the written message then has other fields, it is made again."""
        return self._leaves[path][2]

    def _holds(self, rule: Rule, path: FieldPath, values: dict[FieldPath, Any]) -> bool:
        assert rule.when is not None
        found = [values.get(_bind(condition, rule.pattern, path), MISSING) for condition in rule.when.paths]
        if any(value is MISSING for value in found):
            return False  # the monitor skips the rule too
        return rule.when.predicate(found)

    def _fits(self, leaf: Leaf, value: Any, rules: list[Rule], tests: list[Any] = ()) -> bool:  # type: ignore[assignment]
        if not all(accepts(rule, value) for rule in rules) or not all(test(value) for test in tests):
            return False
        if leaf.choices is not None and not any(_raw(value) == choice for choice in leaf.choices):
            return False
        previous = self._previous.get(leaf.path) if any(r.never_decreases for r in rules) else None
        return previous is None or _number(_raw(value)) >= previous

    def _steady(self, leaf: Leaf, rules: list[Rule]) -> Any | None:
        """The steady value of a field (as the monitor sees it), from the one sent last;
        None when there is none yet, when wild, or when it is to change at random."""
        last = self._last.get(leaf.path)
        if self.wild or self._loose or last is None:
            return None
        roll = self.random.random()
        if leaf.kind in ("boolean", "enum") or leaf.choices is not None or leaf.layout:
            return last if roll >= _RARE else None
        low, high = _bounds(leaf)
        if any(rule.never_decreases for rule in rules):
            following = _number(self._previous.get(leaf.path, _number(_raw(last)))) + 1
            return _normalized(leaf, following) if following <= high else None
        limited = any(rule.minimum is not None or rule.maximum is not None for rule in rules)
        if roll >= (_MOVES if limited else _RARE):
            return last
        for rule in rules:
            low = max(low, rule.minimum) if rule.minimum is not None else low
            high = min(high, rule.maximum) if rule.maximum is not None else high
        step = (high - low) / _STEPS if limited else 1
        moved = _number(_raw(last)) + self.random.choice((-step, step))
        moved = min(high, max(low, moved))
        if leaf.kind != "float":
            moved = int(round(moved)) if limited else int(moved)
            if moved < low or moved > high:
                return last
        return _normalized(leaf, moved)

    def _pick(self, leaf: Leaf, rules: list[Rule], compares: list[Compare]) -> Any | None:
        """A value (as the monitor sees it) that passes ``rules`` and ``compares``, or None."""
        tests = [value_test(c.op, c.values) for c in compares]
        for _ in range(6):
            raw = self._valid(rules, leaf)
            if raw is None:
                break
            value = _normalized(leaf, raw)
            if self._fits(leaf, value, rules, tests):
                return value
        options = [value for value in _candidates(leaf, rules, compares, self._leaves.get(leaf.path), self.random)
                   if self._fits(leaf, value, rules, tests)]
        return self.random.choice(options) if options else None

    # -- valid ---------------------------------------------------------------------

    def _valid(self, rules: list[Rule], leaf: Leaf) -> object | None:
        """A random value (as written) that the rules accept, or None."""
        low, high = _bounds(leaf)
        for rule in rules:
            if rule.minimum is not None:
                low = max(low, math.ceil(rule.minimum) if leaf.kind != "float" else rule.minimum)
            if rule.maximum is not None:
                high = min(high, math.floor(rule.maximum) if leaf.kind != "float" else rule.maximum)
        never_decreases = any(rule.never_decreases for rule in rules)
        previous = self._previous.get(leaf.path)
        if never_decreases and previous is not None:
            low = max(low, previous)
        expected = next((rule.expected for rule in rules if rule.expected), ())
        if leaf.choices is not None:
            choices = [v for v in leaf.choices if isinstance(v, (int, float)) and low <= _number(v) <= high]
            return self.random.choice(choices) if choices else None
        if expected:
            choices = [v for v in (_parse(item, leaf) for item in expected)
                       if v is not None and low <= _number(v) <= high]
            if not choices:
                return None
            return self.random.choice(choices)
        if low > high:
            return None
        if never_decreases:
            if leaf.kind == "float":
                return low + self.random.uniform(0, min(10.0, high - low))
            start = low if previous is not None else low + (high - low) // 4
            return min(int(high), int(start) + self.random.randint(0, 10))
        if leaf.kind == "float":
            return self.random.uniform(low, high)
        if leaf.kind == "boolean":
            return self.random.random() < .5
        if leaf.kind == "enum" and leaf.enum_values:
            choices = [v for v in leaf.enum_values if low <= v <= high]
            return self.random.choice(choices) if choices else int(low)
        return self.random.randint(int(low), int(high))

    # -- invalid -------------------------------------------------------------------

    def _invalid(self, rule: Rule, leaf: Leaf) -> object | None:
        low, high = _bounds(leaf)
        if rule.expected:
            allowed = {_number(v) for v in (_parse(item, leaf) for item in rule.expected) if v is not None}
            if leaf.kind == "boolean":
                options = [v for v in (False, True) if _number(v) not in allowed]
            elif leaf.kind == "enum":
                options = [v for v in leaf.enum_values if v not in allowed] or \
                    [v for v in (max(leaf.enum_values or (0,)) + 1,) if v <= high]
            elif leaf.kind == "float":
                options = [max(allowed or {0.0}) + 1.0]
            else:
                options = [v for v in (int(max(allowed or {low})) + 1, int(min(allowed or {high})) - 1)
                           if low <= v <= high and v not in allowed]
            if leaf.choices is not None:
                options = [v for v in options if v in leaf.choices]
            if options:
                return self.random.choice(options)
        if rule.minimum is not None:
            value = (rule.minimum - 1.0) if leaf.kind == "float" else math.ceil(rule.minimum) - 1
            if value >= low and (leaf.choices is None or value in leaf.choices):
                return value
        if rule.maximum is not None:
            value = (rule.maximum + 1.0) if leaf.kind == "float" else math.floor(rule.maximum) + 1
            if value <= high and (leaf.choices is None or value in leaf.choices):
                return value
        if rule.never_decreases:
            previous = self._previous.get(leaf.path)
            if previous is not None and previous - 1 >= low:
                value = previous - 1.0 if leaf.kind == "float" else int(previous) - 1
                if leaf.choices is None or value in leaf.choices:
                    self._pending[leaf.path] = _number(value)
                    return value
        return None


class NoMessage(Exception):
    """No message can follow the rules; the message says why."""


def _section(rule: Rule) -> str:
    path = format_path(rule.pattern)
    return f"{path} #{rule.label}" if rule.label else path


def _sections(rules: list[Rule]) -> str:
    return ", ".join(f"[{_section(rule)}]" for rule in rules) or "no rule"


def _shown(value: object) -> str:
    return value.name if isinstance(value, EnumValue) else str(value)


def _bind(condition: tuple[str | int, ...], pattern: tuple[str | int, ...], path: FieldPath) -> FieldPath:
    """A condition path with its [*] set to the indexes of ``path`` (which ``pattern`` matched)."""
    indexes = iter(part for part, wanted in zip(path, pattern, strict=True) if wanted == WILDCARD)
    return tuple(next(indexes) if part == WILDCARD else part for part in condition)


def _normalized(leaf: Leaf, value: object) -> object:
    """A written value as the monitor sees it after decoding: enums as EnumValue."""
    if leaf.kind == "boolean":
        return bool(value)
    if leaf.kind == "enum":
        names = {number: name for name, number in leaf.enum_names}
        number = int(value)  # type: ignore[call-overload]
        return EnumValue(names.get(number, str(number)), number)
    return value


def _raw(value: object) -> object:
    return value.value if isinstance(value, EnumValue) else value


def _candidates(leaf: Leaf, rules: list[Rule], compares: list[Compare], learnt: Any,
                rng: random.Random) -> list[object]:
    """Values worth trying: the enum's, true/false, the schema's choices, or numbers around
    the limits of the rules and the comparisons."""
    if leaf.choices is not None:
        return [_normalized(leaf, choice) for choice in leaf.choices]
    if leaf.kind == "boolean":
        return [False, True]
    if leaf.kind == "enum" and leaf.enum_values:
        return [_normalized(leaf, number) for number in leaf.enum_values]
    low, high = _bounds(leaf)
    numbers: set[float] = {low, high}
    if learnt is not None:
        numbers.add(_number(_raw(learnt[1])))
    bounds = [float(literal.value) for compare in compares for literal in compare.values  # type: ignore[arg-type]
              if literal.kind == "number"]
    bounds += [float(b) for rule in rules for b in (rule.minimum, rule.maximum) if b is not None]
    bounds += [_number(v) for rule in rules for v in (_parse(item, leaf) for item in rule.expected) if v is not None]
    for bound in bounds:
        numbers |= {bound, bound - 1, bound + 1, math.floor(bound), math.ceil(bound)}
    if leaf.kind == "float":
        numbers.add(rng.uniform(low, high))
        return [float(n) for n in numbers if low <= n <= high]
    numbers.add(rng.randint(int(low), int(high)))
    return [_normalized(leaf, n) for n in sorted({int(n) for n in numbers if low <= n <= high
                                                  and float(n).is_integer()})]


def _bounds(leaf: Leaf) -> tuple[float, float]:
    if leaf.kind == "float":
        low = leaf.minimum if leaf.minimum is not None else -1e6
        high = leaf.maximum if leaf.maximum is not None else 1e6
        return low, high
    if leaf.kind == "boolean":
        return 0, 1
    low = leaf.minimum if leaf.minimum is not None else 0
    high = leaf.maximum if leaf.maximum is not None else 255
    return low, high


def _parse(item: str, leaf: Leaf) -> object | None:
    """An expected value of a rules file as the field's value, or None if it cannot be one."""
    if leaf.kind == "boolean":
        return configparser.ConfigParser.BOOLEAN_STATES.get(item.lower())
    if leaf.kind == "enum":
        names = dict(leaf.enum_names)
        if item in names:
            return names[item]
    try:
        return float(item) if leaf.kind == "float" else int(item, 0)
    except ValueError:
        return None


def _number(value: object) -> int | float:
    """A value as a number; integers stay int, exactly (a u8 is beyond what a float holds)."""
    if isinstance(value, int) and not isinstance(value, bool):
        return value
    return float(value)  # type: ignore[arg-type]


def describe_target(rule: Rule) -> str:
    return format_path(rule.pattern)
