"""Conditional rules: [field #label] sections with a when condition (D-14, D-15).

Field names here are made up or those of the demo protocol.
"""

from __future__ import annotations

import json
import random
import time
from datetime import datetime, timezone
from pathlib import Path

import pytest

from conftest import PROJECT_ROOT
from sirr.cli import EXIT_CONFIG_ERROR, EXIT_OK, main
from sirr.core import RuleEvaluator, RulesError, describe_rule, load_rules, process_packet
from sirr.core.conditions import ConditionError, Condition, disjunctive_form, parse_condition, render
from sirr.decoding import EnumValue, KaitaiDecoder, NormalizedStruct, load_parser_class
from sirr.network import RawPacket
from sirr.send.ksy_sample import KsySampleGenerator
from sirr.protocols.library import DataFolder
from sirr.protocols.rules_analysis import decision_tables
from sirr.protocols.rules_tool import check_rules
from sirr.protocols.schema import schema_fields
from sirr.report import queries
from sirr.send.send_rules import RuleValues
from sirr.send.sender import MessageSource

DEMO = PROJECT_ROOT / "schemas" / "demo"
FIELDS = schema_fields(DEMO / "demo_protocol.ksy")


def _s(**fields: object) -> NormalizedStruct:
    return NormalizedStruct("T", fields)  # type: ignore[arg-type]


def _rules(tmp_path: Path, text: str) -> list:
    path = tmp_path / "rules.ini"
    path.write_text(text, encoding="utf-8")
    return load_rules(path)


def _message(validity: str = "VALID", flag: bool = False, mode: str = "IDLE", level: int = 0) -> NormalizedStruct:
    numbers = {"VALID": 1, "INVALID": 2, "IDLE": 0, "ACTIVE": 1, "OFF": 2}
    return _s(status=_s(flag=flag, validity=EnumValue(validity, numbers[validity])),
              power=_s(mode=EnumValue(mode, numbers[mode]), level=level))


def _warnings(evaluator: RuleEvaluator, message: NormalizedStruct) -> list[str]:
    return [str(warning) for warning in evaluator.evaluate(message)]


# -- reading ---------------------------------------------------------------------------


class TestReading:
    def test_labels_ids_and_when(self, tmp_path: Path) -> None:
        rules = _rules(tmp_path, "[status.flag #valid]\nwhen = status.validity == VALID\nexpected = true\n\n"
                                 "[status.flag#invalid]\nwhen = status.validity != VALID\nexpected = false\n\n"
                                 "[status.flag]\nexpected = true, false\n")
        assert [rule.id for rule in rules] == ["status.flag#valid", "status.flag#invalid", "status.flag"]
        assert [rule.label for rule in rules] == ["valid", "invalid", ""]
        assert rules[0].when is not None and rules[0].when.text == "status.validity == VALID"
        assert rules[2].when is None

    def test_a_value_continues_on_indented_lines(self, tmp_path: Path) -> None:
        (rule,) = _rules(tmp_path, "[a #x]\nwhen = b == 1 and\n    (c in (X, Y) or\n     d >= -2.5)\nmax = 3\n")
        assert rule.when.text == "b == 1 and (c in (X, Y) or d >= -2.5)"

    @pytest.mark.parametrize(("text", "message"), [
        ("[a #x]\nwhen = b + 1 == 2\nmax = 1\n", "left side must be a field path"),
        ("[a #x]\nwhen = b == c.d\nmax = 1\n", "not a field"),
        ("[a #x]\nwhen = b == len(c)\nmax = 1\n", "not a fixed value"),
        ("[a #x]\nwhen = __import__('os')\nmax = 1\n", "not supported"),
        ("[a #x]\nwhen = 1 < b < 3\nmax = 1\n", "one comparison at a time"),
        ("[a #x]\nwhen = b\nmax = 1\n", "needs a comparison"),
        ("[a #x]\nwhen = b < IDLE\nmax = 1\n", "< needs a number"),
        ("[a #x]\nwhen = b is 1\nmax = 1\n", "cannot read"),
        ("[a #x]\nwhen = b @ 1\nmax = 1\n", "not supported here"),
        ("[a #x]\nwhen = b == 'text'\nmax = 1\n", "not a fixed value"),
        ("[a #x]\nwhen = b == (1, 2)\nmax = 1\n", "a list needs 'in'"),
        ("[a #x]\nwhen = b ==\nmax = 1\n", "cannot read"),
        ("[a #x]\nwhen =\nmax = 1\n", "empty condition"),
        ("[a #x]\nwhen = b == 1\n", "needs at least one of"),
        ("[a #x!]\nmax = 1\n", "a label after #"),
        ("[a #]\nmax = 1\n", "a label after #"),
        ("[a #x]\nmax = 1\n\n[a  #x]\nmax = 2\n", "the same rule as"),
        ("[items[*].v #x]\nwhen = other[*].m == 1\nmax = 1\n", "must be the same array"),
        ("[v #x]\nwhen = items[*].m == 1\nmax = 1\n", "array element of the rule's own path"),
    ])
    def test_invalid_conditions(self, tmp_path: Path, text: str, message: str) -> None:
        with pytest.raises(RulesError, match=message):
            _rules(tmp_path, text)

    def test_python_keywords_are_names(self, tmp_path: Path) -> None:
        (rule,) = _rules(tmp_path, "[from #x]\nwhen = class.if == None\nmax = 1\n")
        assert rule.when.paths == (("class", "if"),)
        assert rule.when.test(_s(**{"class": _s(**{"if": EnumValue("None", 0)})})) is True

    def test_render_and_disjunctive_form(self) -> None:
        node = parse_condition("not (a == X or b in (1, 2)) and c >= 3")
        assert render(node) == "not (a == X or b in (1, 2)) and c >= 3"
        clauses = disjunctive_form(parse_condition("(a == 1 or a == 2) and not (b < 3 or c != Y)"), 10)
        assert [[f"{c.path[0]} {c.op} {c.values[0]}" for c in clause] for clause in clauses] == [
            ["a == 1", "b >= 3", "c == Y"], ["a == 2", "b >= 3", "c == Y"]]
        assert disjunctive_form(parse_condition(" and ".join(f"(a{i} == 1 or b{i} == 2)" for i in range(8))),
                                32) is None

    def test_condition_errors_are_value_errors(self) -> None:
        with pytest.raises(ConditionError):
            Condition.build("a = 1", ("v",))


# -- the monitor ---------------------------------------------------------------------


class TestEvaluation:
    RULES = ("[status.flag #valid]\nwhen = status.validity == VALID\nexpected = true\n\n"
             "[status.flag #not-valid]\nwhen = status.validity not in (VALID)\nexpected = false\n\n"
             "[power.level #idle]\nwhen = power.mode == IDLE\nmax = 5\n\n"
             "[power.level #busy]\nwhen = power.mode in (ACTIVE, 9) and not status.flag == false\nmin = 10\n")

    def test_every_rule_whose_condition_holds_is_checked(self, tmp_path: Path) -> None:
        evaluator = RuleEvaluator(_rules(tmp_path, self.RULES))
        assert _warnings(evaluator, _message("VALID", True, "IDLE", 3)) == []
        assert _warnings(evaluator, _message("VALID", False, "IDLE", 7)) == [
            "status.flag: False: expected true (when status.validity == VALID)",
            "power.level: 7: above maximum 5 (when power.mode == IDLE)"]
        assert _warnings(evaluator, _message("INVALID", True, "ACTIVE", 3)) == [
            "status.flag: True: expected false (when status.validity not in (VALID))",
            "power.level: 3: below minimum 10 (when power.mode in (ACTIVE, 9) and not status.flag == false)"]
        # no rule applies: the field is not checked, which is no warning
        assert _warnings(evaluator, _message("VALID", True, "OFF", 99)) == []

    def test_enum_by_number_and_numbers_ordered(self, tmp_path: Path) -> None:
        evaluator = RuleEvaluator(_rules(tmp_path, "[power.level #x]\nwhen = power.mode == 1 and "
                                                   "power.mode >= 1 and power.mode < 0x2\nmax = 0\n"))
        assert _warnings(evaluator, _message(mode="ACTIVE", level=1)) == [
            "power.level: 1: above maximum 0 (when power.mode == 1 and power.mode >= 1 and power.mode < 0x2)"]
        assert _warnings(evaluator, _message(mode="OFF", level=1)) == []

    def test_a_missing_condition_field_skips_the_rule(self, tmp_path: Path) -> None:
        evaluator = RuleEvaluator(_rules(tmp_path, "[a #x]\nwhen = extra == 1 or b == 1\nmax = 0\n"))
        assert _warnings(evaluator, _s(a=5, b=1)) == []  # extra is missing: skipped, even with or
        assert evaluator.unmatched == ("a#x",)
        assert _warnings(evaluator, _s(a=5, b=0, extra=1)) == ["a: 5: above maximum 0 (when extra == 1 or b == 1)"]
        assert evaluator.unmatched == ()

    def test_star_is_the_same_element(self, tmp_path: Path) -> None:
        evaluator = RuleEvaluator(_rules(tmp_path, "[items[*].value #hot]\nwhen = items[*].on == true "
                                                   "and items[0].on == true and top == 1\nmax = 5\n"))
        message = _s(top=1, items=[_s(on=True, value=9), _s(on=False, value=9), _s(on=True, value=7)])
        assert [w.field for w in evaluator.evaluate(message)] == ["items[0].value", "items[2].value"]

    def test_nested_arrays(self, tmp_path: Path) -> None:
        evaluator = RuleEvaluator(_rules(tmp_path, "[a[*].b[*].v #x]\nwhen = a[*].on == true and "
                                                   "a[*].b[*].k == 2\nmax = 0\n"))
        message = _s(a=[_s(on=False, b=[_s(k=2, v=1)]), _s(on=True, b=[_s(k=1, v=1), _s(k=2, v=1)])])
        assert [w.field for w in evaluator.evaluate(message)] == ["a[1].b[1].v"]

    def test_never_decreases_compares_with_the_last_message_where_it_held(self, tmp_path: Path) -> None:
        evaluator = RuleEvaluator(_rules(tmp_path, "[count #idle]\nwhen = mode == 0\nnever_decreases = true\n"))
        mode = lambda n: EnumValue("m", n)  # noqa: E731
        assert _warnings(evaluator, _s(mode=mode(0), count=10)) == []
        assert _warnings(evaluator, _s(mode=mode(1), count=2)) == []  # not checked, not remembered
        assert _warnings(evaluator, _s(count=1)) == []  # condition field missing: skipped
        assert _warnings(evaluator, _s(mode=mode(0), count=8)) == [
            "count: 8: went back from 10 (when mode == 0)"]

    def test_old_rules_files_work_unchanged(self, tmp_path: Path) -> None:
        text = ("[header.version]\nexpected = 1, 2\n\n[samples[*].value]\nmin = -10\nmax = 10\n\n"
                "[header.sequence]\nnever_decreases = true\n")
        rules = _rules(tmp_path, text)
        assert all(rule.when is None and rule.label == "" for rule in rules)
        assert describe_rule(rules[1]) == {"field": "samples[*].value", "expected": [], "min": -10, "max": 10,
                                           "never_decreases": False}
        evaluator = RuleEvaluator(rules)
        message = _s(header=_s(version=3, sequence=5), samples=[_s(value=11)])
        assert _warnings(evaluator, message) == ["header.version: 3: expected one of 1, 2",
                                                 "samples[0].value: 11: above maximum 10"]
        assert _warnings(evaluator, _s(header=_s(version=1, sequence=4), samples=[])) == [
            "header.sequence: 4: went back from 5"]

    def test_describe_rule(self, tmp_path: Path) -> None:
        (rule,) = _rules(tmp_path, "[power.level #idle]\nwhen = power.mode == IDLE and not b in (1, 2)\nmax = 5\n")
        assert describe_rule(rule) == {
            "field": "power.level", "expected": [], "min": None, "max": 5, "never_decreases": False,
            "id": "power.level#idle", "label": "idle", "when": "power.mode == IDLE and not b in (1, 2)",
            "condition": {"and": [{"field": "power.mode", "op": "==", "values": ["IDLE"]},
                                  {"not": {"field": "b", "op": "in", "values": ["1", "2"]}}]}}

    def test_evaluation_stays_in_microseconds(self, tmp_path: Path) -> None:
        (rule,) = _rules(tmp_path, "[power.level #x]\nwhen = status.validity == VALID and "
                                   "(power.mode in (IDLE, ACTIVE) or power.level > 3)\nmax = 5\n")
        message = _message("VALID", True, "OFF", 4)
        assert rule.when.test(message) is True
        count = 20_000
        start = time.perf_counter()
        for _ in range(count):
            rule.when.test(message)
        per_test = (time.perf_counter() - start) / count
        assert per_test < 20e-6, f"{per_test * 1e6:.2f} µs per condition"  # about 0.5 µs on a laptop


# -- rules check ----------------------------------------------------------------------


def _check(tmp_path: Path, text: str, table: str | None = None):
    path = tmp_path / "rules.ini"
    path.write_text(text, encoding="utf-8")
    return check_rules(path, FIELDS, table)


class TestCheck:
    def test_condition_fields_and_values_against_the_schema(self, tmp_path: Path) -> None:
        result = _check(tmp_path, "[status.fault #x]\nwhen = status.mod == idle or status.mode == Idle or "
                                  "status.mode == 9 or status.active == 1 or header.version == idle or "
                                  "header.version < 2 or device_name == 1\n"
                                  "expected = false\n")
        messages = [problem.message for problem in result.problems if problem.severity == "error"]
        assert messages == [
            "when: status.mod: no such field in the schema (did you mean status.mode?)",
            "when: status.mode: 'Idle' is not a value of enum operating_mode (idle, standby, running, fault) "
            "(did you mean idle?)",
            "when: status.mode: 9 is not a number of enum operating_mode "
            "(enum operating_mode: idle (0), standby (1), running (2), fault (3))",
            "when: status.active: '1' is not true or false",
            "when: header.version: 'idle' is not a number, but this field is u1: 0 .. 255",
            "when: device_name: conditions compare numbers, enums and booleans, but this field is text",
        ]
        assert result.problems[0].line == 1 and result.problems[0].section == "status.fault #x"

    def test_star_pointing_at_another_array(self, tmp_path: Path) -> None:
        (problem,) = _check(tmp_path, "[samples[*].value #x]\nwhen = tags[*] == 3\nmax = 1\n").problems
        assert problem.line == 1 and problem.section == "samples[*].value #x" and "same array" in problem.message

    def test_analysis(self, tmp_path: Path) -> None:
        result = _check(tmp_path, (
            "[status.active #run]\nwhen = status.mode in (running, standby)\nexpected = true\n\n"
            "[status.active #off]\nwhen = status.mode == idle\nexpected = false\n\n"
            "[status.active #bad]\nwhen = status.mode == idle and status.fault == true\nexpected = true\n\n"
            "[status.active #again]\nwhen = status.mode == running\nexpected = true\n\n"
            "[header.version]\nmax = 10\n\n"
            "[header.version #old]\nwhen = header.sequence < 100\nmax = 5\n\n"
            "[header.version #new]\nwhen = header.sequence >= 100 and header.sequence < 50\nmax = 20\n"))
        found = [(p.severity, p.section, p.message) for p in result.problems]
        assert ("error", "status.active #bad", "contradicts [status.active #off] when status.mode == idle, "
                "status.fault == true: no value passes both") in found
        assert ("info", "status.active #again", "checks the same as [status.active #run] "
                "when status.mode == running") in found
        assert ("info", "status.active #run", "status.active is not checked when status.mode == fault, "
                "status.fault == false; status.mode == fault, status.fault == true (2 of 8 combinations)") in found
        assert ("info", "header.version #old", "[header.version] also applies when header.sequence <= 49: "
                "a value must pass both") in found
        assert ("warning", "header.version #new", "when: the condition can never be true "
                "(header.sequence >= 100 and header.sequence < 50)") in found
        assert not result.ok and result.summary() == "1 problem found (1 warning, 3 notes)"

    def test_notes_and_warnings_do_not_fail_the_check(self, tmp_path: Path) -> None:
        result = _check(tmp_path, "[status.active #run]\nwhen = status.mode == running\nexpected = true\n")
        assert result.ok and [p.severity for p in result.problems] == ["info"]
        assert result.summary() == "OK: 1 rule active (1 note)"
        assert str(result.problems[0]).startswith("  line 1    [status.active #run]  note: status.active is not")

    def test_too_many_combinations(self, tmp_path: Path) -> None:
        result = _check(tmp_path, "[status.active #x]\nwhen = header.sequence in (" +
                        ", ".join(map(str, range(0, 100, 2))) + ") and header.version in (" +
                        ", ".join(map(str, range(0, 200, 2))) + ")\nexpected = true\n")
        (problem,) = result.problems
        assert problem.severity == "info" and "more than 4096" in problem.message

    def test_decision_table(self, tmp_path: Path) -> None:
        result = _check(tmp_path, (
            "[header.version]\nmax = 10\n\n"
            "[header.version #old]\nwhen = header.message_type == heartbeat or\n"
            "   not (status.mode in (fault, idle) or header.sequence < 100)\nmax = 5\n\n"
            "[header.version #range]\nwhen = header.sequence >= 3 and header.sequence <= 9 and "
            "header.sequence != 5\nmax = 7\nnever_decreases = true\n\n"
            "[status.active]\nexpected = true\n"), table="header.version")
        (table,) = result.tables
        assert table.lines() == [
            "header.version:",
            "  rule                  header.message_type  status.mode           header.sequence  max"
            "  never_decreases",
            "  --------------------  -------------------  --------------------  ---------------  ---"
            "  ---------------",
            "  header.version        -                    -                     -                10   -",
            "  header.version#old    == heartbeat         -                     -                5    -",
            "  header.version#old    -                    not in (fault, idle)  >= 100           5    -",
            "  header.version#range  -                    -                     != 5 3..9        7    yes",
        ]
        assert result.as_json()["tables"][0]["rows"][2] == {
            "rule": "header.version#old", "cells": {"status.mode": "not in (fault, idle)",
                                                    "header.sequence": ">= 100"},
            "expected": [], "min": None, "max": 5, "never_decreases": False, "when": None, "line": 4}
        # An unconditional rule covers every combination: no gaps.
        assert result.as_json()["tables"][0]["gaps"] == [] and result.as_json()["tables"][0]["gaps_more"] == 0

    def test_gaps_in_the_decision_table(self, tmp_path: Path) -> None:
        # The combinations no rule covers are rows of the table; a condition
        # field that takes every value there is left out (any value).
        result = _check(tmp_path, (
            "[status.active #working]\nwhen = status.mode == running and status.fault == false\nexpected = true\n\n"
            "[status.active #idle]\nwhen = status.mode == idle\nexpected = false\n"), table="")
        (table,) = result.tables
        assert table.gaps == [{"status.mode": "== standby"}, {"status.mode": "== fault"},
                              {"status.mode": "== running", "status.fault": "== true"}]
        assert [row.line for row in table.rows] == [1, 5]
        assert table.lines()[-3:] == [
            "  gap                    == standby   -             not checked",
            "  gap                    == fault     -             not checked",
            "  gap                    == running   == true       not checked"]
        # Without the schema, the gaps are not looked for.
        path = tmp_path / "rules.ini"
        (bare,) = check_rules(path, None, "").tables
        assert bare.gaps is None and bare.as_json()["gaps"] is None

    def test_cli_checks_unsaved_text_from_stdin(self, data_folder: Path, monkeypatch: pytest.MonkeyPatch,
                                               capsys: pytest.CaptureFixture[str]) -> None:
        import io

        data = DataFolder(data_folder)
        data.ensure()
        saved = data.rules_path("demo").read_text(encoding="utf-8")
        text = "[status.active #run]\nwhen = status.mode == running\nexpected = true\n"
        monkeypatch.setattr("sys.stdin", io.TextIOWrapper(io.BytesIO(text.encode("utf-8"))))
        assert main(["rules", "check", "demo", "--table", "--json", "--stdin"]) == EXIT_OK
        result = json.loads(capsys.readouterr().out)
        assert result["file"] == str(data.rules_path("demo").resolve()) and result["rules"] == 1
        (table,) = result["tables"]
        assert table["rows"][0]["line"] == 1 and len(table["gaps"]) == 3
        # The file itself is untouched and no copy is left behind.
        assert data.rules_path("demo").read_text(encoding="utf-8") == saved
        assert list(data.temp.iterdir()) == []
        assert sorted(p.name for p in data.protocol_folder("demo").iterdir()) == sorted(
            p.name for p in data.protocol_folder("demo").iterdir() if not p.name.startswith("rules-check-"))

    def test_a_table_falls_back_to_the_when_text(self, tmp_path: Path) -> None:
        when = " and ".join(f"(header.version == {i} or header.sequence == {i})" for i in range(6))
        (rule,) = _rules(tmp_path, f"[status.active #wide]\nwhen = {when}\nexpected = true\n")
        (table,) = decision_tables([rule])
        (row,) = table.rows
        assert row.when == when and "when" in table.lines()[1]

    def test_cli_table_and_json(self, data_folder: Path, capsys: pytest.CaptureFixture[str]) -> None:
        data = DataFolder(data_folder)
        data.ensure()
        data.rules_path("demo").write_text(
            "[status.active #run]\nwhen = status.mode == running\nexpected = true\n\n"
            "[status.active #rest]\nwhen = status.mode != running\nexpected = false\n", encoding="utf-8")
        assert main(["rules", "check", "demo", "--table"]) == EXIT_OK
        out = capsys.readouterr().out
        assert "status.active#rest  != running   false" in out and out.rstrip().endswith("OK: 2 rules active")
        assert main(["rules", "check", "demo", "--table", "status.active", "--json"]) == EXIT_OK
        result = json.loads(capsys.readouterr().out)
        assert result["ok"] and result["rules"] == 2 and result["schema_checked"]
        assert [row["cells"] for row in result["tables"][0]["rows"]] == [
            {"status.mode": "== running"}, {"status.mode": "!= running"}]
        assert main(["rules", "check", "demo", "--table", "nothing"]) == EXIT_OK
        assert "no rules for nothing" in capsys.readouterr().out
        data.rules_path("demo").write_text("[status.active #x]\nwhen = status.mode == runing\nexpected = true\n",
                                           encoding="utf-8")
        assert main(["rules", "check", "demo", "--json"]) == EXIT_CONFIG_ERROR
        (problem,) = json.loads(capsys.readouterr().out)["problems"]
        assert problem == {"line": 1, "section": "status.active #x", "severity": "error", "message":
                           "when: status.mode: 'runing' is not a value of enum operating_mode "
                           "(idle, standby, running, fault)"}

    def test_a_load_error_names_the_labelled_section(self, tmp_path: Path) -> None:
        result = _check(tmp_path, "[a]\nmax = 1\n\n[items[*].value #hot]\nwhen = items[*].m ==\nmax = 2\n")
        (problem,) = result.problems
        assert (problem.line, problem.section) == (4, "items[*].value #hot")


# -- sirr send -----------------------------------------------------------------------


SEND_RULES = (
    "[status.active #run]\nwhen = status.mode in (running, standby)\nexpected = true\n\n"
    "[status.active #rest]\nwhen = not (status.mode in (running, standby))\nexpected = false\n\n"
    "[header.version #late]\nwhen = num_tags >= 2 or samples[0].kind == voltage\nmax = 3\n\n"
    "[header.version]\nmax = 200\n\n"
    "[samples[*].value #temp]\nwhen = samples[*].kind == temperature and status.fault == false\n"
    "min = -40\nmax = 125\n\n"
    "[samples[*].value]\nmin = -400\nmax = 400\n\n"
    "[header.sequence #idle]\nwhen = status.mode == idle\nnever_decreases = true\n")


def _send(tmp_path: Path, seed: int, invalid: int = 0, fixed: dict | None = None):
    rules = _rules(tmp_path, SEND_RULES)
    values = RuleValues(rules, random.Random(seed), fixed=list(fixed or {}))
    generator = KsySampleGenerator(DEMO / "demo_protocol.ksy", 3, seed, fixed, values)
    decoder = KaitaiDecoder(load_parser_class(DEMO / "generated" / "demo_protocol.py"))
    return MessageSource(generator, values, rules, decoder, invalid, 0, seed), rules, decoder


@pytest.mark.parametrize("seed", [1, 2])
def test_send_follows_conditional_rules(tmp_path: Path, seed: int) -> None:
    source, rules, decoder = _send(tmp_path, seed, invalid=7)
    monitor = RuleEvaluator(rules)
    now = datetime(2026, 11, 19, tzinfo=timezone.utc)
    modes, broken = set(), set()
    for message, _ in zip(source, range(200), strict=False):
        result = process_packet(RawPacket(message.payload, now, "127.0.0.1", 4000), decoder, monitor)
        warnings = [str(w) for w in result.warnings]
        if message.kind == "invalid":
            assert warnings and message.note == "; ".join(warnings), (message.number, message.note)
            broken |= {w.split(" (when ")[-1] for w in warnings}
        else:
            assert warnings == [] and message.note is None, (message.number, warnings)
            modes.add((message.fields["status"]["mode"], message.fields["status"]["active"]))
    assert monitor.unmatched == ()
    assert {mode for mode, _ in modes} == {0, 1, 2, 3}  # both branches of status.active were sent
    assert {"status.mode in (running, standby))", "num_tags >= 2 or samples[0].kind == voltage)"} <= broken


def test_send_keeps_a_set_condition_field(tmp_path: Path) -> None:
    source, _, _ = _send(tmp_path, 3, invalid=3, fixed={("status", "mode"): "idle"})
    for message, _ in zip(source, range(30), strict=False):
        assert message.fields["status"]["mode"] == 0 and message.fields["status"]["active"] is (
            message.kind == "invalid" and "status.active" in (message.note or ""))
        if message.kind == "valid":
            assert message.note is None


# -- viewer ---------------------------------------------------------------------------


def test_chart_rules_list_conditional_rules_apart(tmp_path: Path) -> None:
    rules = _rules(tmp_path, "[v]\nmin = 0\nmax = 100\n\n[v #idle]\nwhen = mode == IDLE\nmax = 5\n")
    info = {"rules": [describe_rule(rule) for rule in rules]}
    assert queries.chart_rules(info, "v") == {
        "min": 0, "max": 100, "expected": [],
        "conditional": [{"id": "v#idle", "when": "mode == IDLE", "min": None, "max": 5, "expected": [],
                         "never_decreases": False}]}


def test_viewer_draws_no_limits_for_conditional_rules(tmp_path: Path) -> None:
    from test_viewer import _javascript_runner, _run_viewer

    if _javascript_runner() is None:
        pytest.skip("needs JavaScriptCore (macOS) or Node")
    chart = {"path": "v", "kind": "band", "low": 0, "high": 9,
             "totals": {"messages": 4, "withValue": 4, "values": 4, "warned": 1, "special": 0, "structs": 0}}
    plain = {"min": 0, "max": 100, "expected": []}
    conditional = {**plain, "conditional": [{"id": "v#idle", "when": "mode == IDLE", "min": None, "max": 5,
                                             "expected": [], "never_decreases": False}]}
    only = {"min": None, "max": None, "expected": [], "conditional": conditional["conditional"]}
    view = _run_viewer({"summaries": [[chart, plain], [chart, conditional], [chart, only]],
                        "limits": [plain, conditional, None]}, tmp_path)
    assert view["limits"] == [[0, 100], [None, None], [None, None]]
    assert view["summaries"][0].endswith("; rule: min 0, max 100; 1 value warned about (red)")
    assert "; rule: min 0, max 100; rule: max 5 when mode == IDLE; 1 value" in view["summaries"][1]
    assert "range 0 … 9; rule: max 5 when mode == IDLE; 1 value" in view["summaries"][2]


# -- sirr send: a message solved as a whole (a condition field after its rule's field) ----


PROBE = """\
meta: {id: probe, endian: be}
seq:
  - id: speed
    type: u1
  - id: level
    type: u1
  - id: gear
    type: u1
  - id: mode
    type: u1
    enum: mode
    valid:
      any-of: ['mode::idle', 'mode::active']
enums:
  mode: {0: idle, 1: active, 2: off}
"""
PROBE_RULES = (
    "[speed #idle]\nwhen = mode == idle\nmax = 5\n\n"            # mode comes later, chosen by valid
    "[speed #active]\nwhen = mode == active\nmin = 100\n\n"
    "[level #geared]\nwhen = gear == 1\nmax = 3\n\n"             # gear comes later and has rules itself
    "[gear #idle]\nwhen = mode == idle\nexpected = 1\n\n"
    "[gear #moving]\nwhen = mode != idle\nexpected = 0\n")
NAMES = {0: "idle", 1: "active", 2: "off"}


def _probe(tmp_path: Path, rules_text: str, seed: int = 5, invalid: int = 0, fixed: dict | None = None,
           wild: bool = False):
    schema = tmp_path / "probe.ksy"
    schema.write_text(PROBE, encoding="utf-8")
    rules = _rules(tmp_path, rules_text)
    values = RuleValues(rules, random.Random(seed), fixed=list(fixed or {}), wild=wild)
    generator = KsySampleGenerator(schema, 3, seed, fixed, values)
    return MessageSource(generator, values, rules, None, invalid, 0, seed), values, rules


def _as_message(fields: dict) -> NormalizedStruct:
    return _s(**{name: EnumValue(NAMES[value], value) if name == "mode" else value
                 for name, value in fields.items()})


@pytest.mark.parametrize("seed", range(5))
def test_send_solves_conditions_on_later_fields(tmp_path: Path, seed: int) -> None:
    source, values, rules = _probe(tmp_path, PROBE_RULES, seed)
    monitor = RuleEvaluator(rules)
    modes = set()
    for message, _ in zip(source, range(60), strict=False):
        assert _warnings(monitor, _as_message(message.fields)) == [], message.fields
        modes.add(message.fields["mode"])
    assert modes == {0, 1} and values.skipped == []


def test_send_takes_every_case_in_turn(tmp_path: Path) -> None:
    source, _, rules = _probe(tmp_path, PROBE_RULES, wild=True)
    applied = []
    for message, _ in zip(source, range(12), strict=False):
        mode = message.fields["mode"]
        applied.append("idle" if mode == 0 else "active")
    # cases: none forced, speed#idle, speed#active, level#geared, gear#idle, gear#moving
    assert applied[1:6] == ["idle", "active", "idle", "idle", "active"]


def test_steady_values_keep_a_case_for_a_while(tmp_path: Path) -> None:
    """Steady values (the default, D-18): a case lasts CASE_SPAN messages; within it the
    condition fields stay as they are, and every message still follows the rules."""
    from sirr.send.send_rules import CASE_SPAN

    source, values, rules = _probe(tmp_path, PROBE_RULES)
    monitor = RuleEvaluator(rules)
    modes = []
    for message, _ in zip(source, range(6 * CASE_SPAN), strict=False):
        assert _warnings(monitor, _as_message(message.fields)) == [], message.fields
        modes.append(message.fields["mode"])
    changes = sum(1 for a, b in zip(modes, modes[1:], strict=False) if a != b)
    assert set(modes) == {0, 1} and changes <= 12 and values.skipped == []


def test_send_breaks_a_rule_whose_condition_comes_later(tmp_path: Path) -> None:
    source, _, rules = _probe(tmp_path, PROBE_RULES, invalid=1)
    monitor = RuleEvaluator(rules)
    broken = set()
    for message, _ in zip(source, range(10), strict=False):
        warnings = _warnings(monitor, _as_message(message.fields))
        assert len(warnings) >= 1, message.fields
        broken |= {w.split(":")[0] + " " + w.split("(when ")[-1] for w in warnings}
    assert {"speed mode == idle)", "speed mode == active)", "level gear == 1)"} <= broken


def test_send_reports_a_case_no_message_can_have(tmp_path: Path) -> None:
    source, values, _ = _probe(tmp_path, PROBE_RULES + "\n[speed #off]\nwhen = mode == off\nmax = 1\n")
    next(iter(source))
    assert values.skipped == ["[speed #off] when mode == off is never sent: no value of mode passes "
                              "its rules and the condition"]


def test_send_stops_when_no_message_follows_the_rules(tmp_path: Path) -> None:
    from sirr.send.sender import SendError

    source, _, _ = _probe(tmp_path, "[speed]\nmin = 10\n\n[speed #idle]\nwhen = mode == idle\nmax = 5\n",
                          fixed={("mode",): "idle"})
    with pytest.raises(SendError, match=r"no message can follow the rules: no value of speed passes "
                                        r"\[speed\], \[speed #idle\]"):
        next(iter(source))


def test_send_with_a_set_condition_field(tmp_path: Path) -> None:
    source, values, rules = _probe(tmp_path, PROBE_RULES, fixed={("mode",): "active"})
    monitor = RuleEvaluator(rules)
    for message, _ in zip(source, range(20), strict=False):
        assert message.fields["mode"] == 1 and message.fields["speed"] >= 100
        assert _warnings(monitor, _as_message(message.fields)) == []
    assert len(values.skipped) == 3  # mode == idle, and so gear == 1, can never be sent


@pytest.mark.parametrize("seed", [3, 4])
def test_the_shipped_demo_with_rules_sends_without_unexpected_warnings(tmp_path: Path, seed: int) -> None:
    """``demo_with_rule`` (installed in every new data folder): send follows its rules,
    the u8 timestamp's never_decreases included, and breaks each in turn."""
    from importlib import resources

    rules_text = resources.files("sirr").joinpath("demo", "demo_with_rule.rules.ini").read_text()
    rules = _rules(tmp_path, rules_text)
    values = RuleValues(rules, random.Random(seed))
    generator = KsySampleGenerator(DEMO / "demo_protocol.ksy", 3, seed, None, values)
    decoder = KaitaiDecoder(load_parser_class(DEMO / "generated" / "demo_protocol.py"))
    source = MessageSource(generator, values, rules, decoder, 5, 0, seed)
    kinds = {}
    for message, _ in zip(source, range(150), strict=False):
        kinds[message.kind] = kinds.get(message.kind, 0) + 1
        assert message.kind == "invalid" or message.note is None, message.note
        assert message.kind == "valid" or message.note and "no rule could be broken" not in message.note
    assert kinds == {"valid": 120, "invalid": 30} and values.skipped == []
