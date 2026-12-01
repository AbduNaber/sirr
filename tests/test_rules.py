from __future__ import annotations

import math

from datetime import datetime, timezone
from pathlib import Path

import pytest

from conftest import PROJECT_ROOT
from demo_messages import DemoSample, build_message
from sirr.core import (
    DecodeStatus,
    FieldWarning,
    Rule,
    RuleEvaluator,
    RulesError,
    format_path,
    load_rules,
    process_packet,
)
from sirr.core.rules import WILDCARD, parse_path
from sirr.decoding import EnumValue, KaitaiDecoder, NormalizedStruct
from sirr.network import RawPacket




def _struct(type_name: str = "Root", raw: bytes | None = None, **fields: object) -> NormalizedStruct:
    return NormalizedStruct(type_name=type_name, fields=fields, raw=raw)  # type: ignore[arg-type]


def _warnings(rule: Rule, message: NormalizedStruct) -> list[str]:
    return [str(warning) for warning in RuleEvaluator([rule]).evaluate(message)]


@pytest.mark.parametrize(
    ("text", "parts"),
    [
        ("version", ("version",)),
        ("header.version", ("header", "version")),
        ("items[*].value", ("items", WILDCARD, "value")),
        ("items[2]", ("items", 2)),
        ("a[0][*].b_c", ("a", 0, WILDCARD, "b_c")),
    ],
)
def test_parse_path(text: str, parts: tuple[object, ...]) -> None:
    assert parse_path(text) == parts
    assert format_path(parts) == text  # type: ignore[arg-type]


@pytest.mark.parametrize(
    "text", ["", ".a", "a.", "a..b", "a b", "[0]", "a[x]", "a[-1]", "a.[0]", "a]"]
)
def test_invalid_paths(text: str) -> None:
    with pytest.raises(RulesError, match="invalid field path"):
        parse_path(text)


def test_load_rules(tmp_path: Path) -> None:
    path = tmp_path / "rules.ini"
    path.write_text(
        "[header.version]\nexpected = 2\n\n"
        "[items[*].value]\nmin = -10\nmax = 0x20\n\n"
        "[mode]\nexpected = idle, running ,3\n", encoding="utf-8",
    )
    assert load_rules(path) == [
        Rule(("header", "version"), expected=("2",)),
        Rule(("items", WILDCARD, "value"), minimum=-10.0, maximum=32.0),
        Rule(("mode",), expected=("idle", "running", "3")),
    ]


@pytest.mark.parametrize(
    ("content", "message"),
    [
        ("[a]\nexpect = 1\n", "unknown key 'expect'"),
        ("[a]\n", "needs at least one of"),
        ("[a]\nexpected = 1,,2\n", "empty value"),
        ("[a]\nmin = low\n", "expected a number"),
        ("[a]\nmax = inf\n", "must be finite"),
        ("[a]\nmin = 5\nmax = 1\n", "min must not be greater than max"),
        ("[a..b]\nmin = 1\n", "invalid field path"),
        ("[DEFAULT]\nmin = 1\n[a]\nmax = 2\n", r"\[DEFAULT\]"),
        ("min = 1\n", "invalid INI syntax"),
    ],
)
def test_invalid_rules_files(tmp_path: Path, content: str, message: str) -> None:
    path = tmp_path / "rules.ini"
    path.write_text(content, encoding="utf-8")
    with pytest.raises(RulesError, match=message):
        load_rules(path)


def test_missing_rules_file(tmp_path: Path) -> None:
    with pytest.raises(RulesError, match="not found"):
        load_rules(tmp_path / "rules.ini")


def test_example_rules_file_is_valid() -> None:
    assert load_rules(PROJECT_ROOT / "rules.example.ini")


@pytest.mark.parametrize(
    ("value", "expected", "ok"),
    [
        (2, ("2",), True),
        (3, ("2",), False),
        (16, ("0x10",), True),
        (EnumValue("running", 2), ("running",), True),
        (EnumValue("running", 2), ("2",), True),
        (EnumValue("running", 2), ("idle", "fault"), False),
        (True, ("true",), True),
        (True, ("yes",), True),
        (False, ("true",), False),
        (1.5, ("1.5",), True),
        ("ABC", ("ABC",), True),
        ("ABC", ("'ABC'",), True),
        ("ABC", ("abc",), False),
        (b"DM", ("444d",), True),
        (b"DM", ("0x444d",), True),
        (b"DM", ("4445",), False),
        (None, ("none",), True),
        (5, ("five",), False),
    ],
)
def test_expected_values(value: object, expected: tuple[str, ...], ok: bool) -> None:
    rule = Rule(("field",), expected=expected)
    assert (_warnings(rule, _struct(field=value)) == []) is ok


def test_expected_warning_message() -> None:
    message = _struct(mode=EnumValue("fault", 3), version=3)
    assert _warnings(Rule(("mode",), expected=("idle", "running")), message) == [
        "mode: fault (3): expected one of idle, running"
    ]
    assert _warnings(Rule(("version",), expected=("2",)), message) == ["version: 3: expected 2"]


@pytest.mark.parametrize(
    ("value", "warning"),
    [
        (0, None),
        (10, None),
        (-1, "value: -1: below minimum 0"),
        (11, "value: 11: above maximum 10"),
        (10.5, "value: 10.5: above maximum 10"),
        (EnumValue("high", 12), "value: high (12): above maximum 10"),
        (math.nan, "value: nan: not a number"),
        (True, "value: True: range rule needs a numeric value"),
        ("5", "value: '5': range rule needs a numeric value"),
    ],
)
def test_range(value: object, warning: str | None) -> None:
    rule = Rule(("value",), minimum=0, maximum=10)
    assert _warnings(rule, _struct(value=value)) == ([warning] if warning else [])


def test_wildcard_reports_concrete_paths() -> None:
    message = _struct(items=[_struct("Item", v=1), _struct("Item", v=50), _struct("Item", v=99)])
    warnings = RuleEvaluator([Rule(("items", WILDCARD, "v"), maximum=10)]).evaluate(message)
    assert [warning.path for warning in warnings] == [("items", 1, "v"), ("items", 2, "v")]
    assert warnings[0].field == "items[1].v"


def test_index_and_missing_fields() -> None:
    message = _struct(items=[1, 2], header=_struct("Header", version=1))
    assert _warnings(Rule(("items", 1), expected=("3",)), message) == ["items[1]: 2: expected 3"]
    # Absent fields (conditional fields, short arrays) produce no warning.
    assert _warnings(Rule(("items", 5), expected=("3",)), message) == []
    assert _warnings(Rule(("extension",), expected=("3",)), message) == []
    assert _warnings(Rule(("header", "missing"), expected=("3",)), message) == []
    assert _warnings(Rule(("items", WILDCARD, "x"), expected=("3",)), message) == []


def test_rule_on_structure_or_array_warns() -> None:
    message = _struct(header=_struct("Header", version=1), items=[1])
    assert _warnings(Rule(("header",), expected=("1",)), message) == [
        "header: rule cannot be applied to a structure"
    ]
    assert _warnings(Rule(("items",), minimum=0), message) == [
        "items: rule cannot be applied to an array"
    ]


def test_warnings_never_turn_a_decode_into_a_failure(demo_decoder: KaitaiDecoder) -> None:
    packet = RawPacket(
        build_message(version=3, samples=(DemoSample(value=5000),)),
        datetime.now(timezone.utc),
        "127.0.0.1",
        1,
    )
    rules = RuleEvaluator(
        [
            Rule(("header", "version"), expected=("2",)),
            Rule(("samples", WILDCARD, "value"), maximum=1000),
        ]
    )
    result = process_packet(packet, demo_decoder, rules)
    assert result.decode_status is DecodeStatus.DECODED
    assert result.normalized_message is not None
    assert [str(warning) for warning in result.warnings] == [
        "header.version: 3: expected 2",
        "samples[0].value: 5000: above maximum 1000",
    ]


def test_failing_rule_evaluation_is_a_warning(demo_decoder: KaitaiDecoder) -> None:
    class BrokenRules(RuleEvaluator):
        def evaluate(self, message: NormalizedStruct) -> tuple[FieldWarning, ...]:
            raise RuntimeError("boom")

    packet = RawPacket(build_message(), datetime.now(timezone.utc), "127.0.0.1", 1)
    result = process_packet(packet, demo_decoder, BrokenRules(()))
    assert result.decode_status is DecodeStatus.DECODED
    assert [str(warning) for warning in result.warnings] == [
        "rule evaluation failed: RuntimeError: boom"
    ]


class TestUnmatchedRules:
    RULES = [
        Rule(("header", "version"), expected=("2",)),
        Rule(("header", "verison"), expected=("2",)),  # typo
        Rule(("items", WILDCARD, "v"), maximum=10),
        Rule(("extension",), maximum=10),
    ]

    def test_all_rules_are_unmatched_before_any_message(self) -> None:
        evaluator = RuleEvaluator(self.RULES)
        assert evaluator.unmatched == ("header.version", "header.verison", "items[*].v", "extension")

    def test_rules_leave_the_list_once_their_field_is_found(self) -> None:
        evaluator = RuleEvaluator(self.RULES)
        evaluator.evaluate(_struct(header=_struct("Header", version=2), items=[]))
        # An empty array has no element to match yet.
        assert evaluator.unmatched == ("header.verison", "items[*].v", "extension")

        evaluator.evaluate(_struct(header=_struct("Header", version=2), items=[_struct("I", v=1)]))
        assert evaluator.unmatched == ("header.verison", "extension")

        # A conditional field present in one message is matched for good.
        evaluator.evaluate(_struct(header=_struct("Header", version=3), extension=1))
        evaluator.evaluate(_struct(header=_struct("Header", version=2)))
        assert evaluator.unmatched == ("header.verison",)

    def test_matching_counts_even_when_the_value_is_unexpected(self) -> None:
        evaluator = RuleEvaluator([Rule(("version",), expected=("2",))])
        assert evaluator.evaluate(_struct(version=9))
        assert evaluator.unmatched == ()


class TestNeverDecreases:
    """``never_decreases = true``: compared with the previous evaluated message (0.8.0)."""

    def _run(self, rule: Rule, *messages: NormalizedStruct) -> list[list[str]]:
        evaluator = RuleEvaluator([rule])
        return [[str(w) for w in evaluator.evaluate(m)] for m in messages]

    def test_going_back_warns_equal_and_up_do_not(self) -> None:
        rule = Rule(("t",), never_decreases=True)
        results = self._run(rule, _struct(t=10), _struct(t=10), _struct(t=12), _struct(t=11), _struct(t=11))
        assert results == [[], [], [], ["t: 11: went back from 12"], []]

    def test_each_array_element_is_compared_with_itself(self) -> None:
        rule = Rule(("items", WILDCARD, "n"), never_decreases=True)
        first = _struct(items=[_struct(n=5), _struct(n=1)])
        second = _struct(items=[_struct(n=6), _struct(n=0), _struct(n=0)])
        assert self._run(rule, first, second) == [[], ["items[1].n: 0: went back from 1"]]

    def test_a_missing_field_is_not_compared(self) -> None:
        rule = Rule(("t",), never_decreases=True)
        assert self._run(rule, _struct(t=9), _struct(other=1), _struct(t=3)) == [[], [], []]

    def test_needs_a_number(self) -> None:
        rule = Rule(("name",), never_decreases=True)
        assert self._run(rule, _struct(name="a")) == [["name: 'a': never_decreases needs a numeric value"]]

    def test_enums_use_their_number(self) -> None:
        rule = Rule(("mode",), never_decreases=True)
        results = self._run(rule, _struct(mode=EnumValue("running", 2)), _struct(mode=EnumValue("idle", 0)))
        assert results == [[], ["mode: idle (0): went back from 2"]]

    def test_64_bit_values_are_compared_exactly(self) -> None:
        # 2**53 + 1 and 2**53 are the same float: as floats, the step back is not seen.
        rule = Rule(("t",), never_decreases=True)
        results = self._run(rule, _struct(t=2**53 + 1), _struct(t=2**53))
        assert results == [[], [f"t: {2**53}: went back from {2**53 + 1}"]]

    def test_loaded_from_a_file_and_described(self, tmp_path: Path) -> None:
        from sirr.core import describe_rule

        path = tmp_path / "rules.ini"
        path.write_text("[header.timestamp_ms]\nnever_decreases = true\n\n[header.sequence]\nnever_decreases = no\nmin = 0\n",
                        encoding="utf-8")
        first, second = load_rules(path)
        assert first.never_decreases and not second.never_decreases
        assert describe_rule(first)["never_decreases"] is True
        path.write_text("[a]\nnever_decreases = sometimes\n", encoding="utf-8")
        with pytest.raises(RulesError, match="never_decreases: expected true or false"):
            load_rules(path)


def test_never_decreases_on_decoded_demo_messages(demo_decoder: KaitaiDecoder, tmp_path: Path) -> None:
    path = tmp_path / "rules.ini"
    path.write_text("[header.sequence]\nnever_decreases = true\n", encoding="utf-8")
    rules = RuleEvaluator(load_rules(path))
    now = datetime(2026, 11, 12, tzinfo=timezone.utc)
    results = []
    for sequence, payload in [(5, None), (6, None), (0, b"broken"), (4, None)]:
        data = payload or build_message(sequence=sequence)
        result = process_packet(RawPacket(data, now, "127.0.0.1", 4000), demo_decoder, rules)
        results.append((result.decode_status, [str(w) for w in result.warnings]))
    assert results[0][1] == [] and results[1][1] == []
    assert results[2][0] is DecodeStatus.ERROR  # a failed message is never the previous one
    assert results[3][1] == ["header.sequence: 4: went back from 6"]


def test_64_bit_bounds_are_exact(tmp_path: Path) -> None:
    path = tmp_path / "rules.ini"
    path.write_text(f"[t]\nmin = {2**53 + 1}\nmax = 0xFFFFFFFFFFFFFFFE\n", encoding="utf-8")
    (rule,) = load_rules(path)
    assert rule.minimum == 2**53 + 1 and isinstance(rule.minimum, int)
    assert _warnings(rule, _struct(t=2**53)) == [f"t: {2**53}: below minimum {2**53 + 1}"]
    assert _warnings(rule, _struct(t=2**53 + 1)) == []
    assert _warnings(rule, _struct(t=2**64 - 1)) == [f"t: {2**64 - 1}: above maximum {2**64 - 2}"]
    assert _warnings(rule, _struct(t=1e300)) == ["t: 1e+300: above maximum 18446744073709551614"]
