"""The chart follows the selected message (docs/DECISIONS.md D-53): the chart of
SIRR Field has a line at the message selected in the session tab; its header shows the field's
value at that message ("fault (3) · #612"); in the list of changes the change at that
message, or the last one before it, is marked.

As tests/test_vscode_watch.py: the sources, and the pure functions of media/field.js and
src/field.js (with a stubbed `vscode`) in macOS's JavaScriptCore shell (skipped without it)."""
from __future__ import annotations

import json
import re
import subprocess
from pathlib import Path
from typing import Any

import pytest

VSCODE = Path(__file__).resolve().parent.parent / "vscode"
JSC = Path("/System/Library/Frameworks/JavaScriptCore.framework/Versions/A/Helpers/jsc")
needs_jsc = pytest.mark.skipif(not JSC.exists(), reason="needs JavaScriptCore's jsc (macOS)")


def _run_jsc(script: str) -> Any:
    result = subprocess.run([str(JSC), "-e", script], capture_output=True, text=True, timeout=30)
    assert result.returncode == 0, result.stderr or result.stdout
    return json.loads(result.stdout.strip().splitlines()[-1])


def _page() -> str:
    return (VSCODE / "media" / "field.js").read_text(encoding="utf-8")


def _pure(expression: str) -> Any:
    """``expression`` with the exports of media/field.js as ``F``."""
    script = ("const module = { exports: {} };\n(function () {\n" + _page() + "\n})();\nconst F = module.exports;\n"
              f"print(JSON.stringify({expression}));")
    return _run_jsc(script)


def _function(source: str, name: str) -> str:
    """The text of a function of the page (up to the next line at its indentation that closes it)."""
    start = source.index(f"function {name}(")
    line = source[source.rindex("\n", 0, start) + 1:start]
    indent = line[:len(line) - len(line.lstrip())]
    return source[start:source.index(f"\n{indent}}}", start)]


# The line ------------------------------------------------------------------------------------

CHART = {"start": 1_000_000, "span": 1000}  # µs: the chart's time range is 1,000,000 … 1,001,000


@needs_jsc
class TestTheLine:
    def test_its_place_from_the_time_of_the_message(self) -> None:
        chart = json.dumps(CHART)
        got = _pure(f"[0, 500, 1000, 250].map(t => F.selLineX({chart}, {CHART['start']} + t, 1001, false))")
        # (ts - start) / span * (width - 1), less 1 for the middle of 2px, within 0 … width - 2
        assert got == [0, 499, 999, 249]

    def test_none_when_nothing_is_selected_or_outside_the_chart(self) -> None:
        chart = json.dumps(CHART)
        got = _pure(f"[null, undefined, {CHART['start']} - 1, {CHART['start']} + 1001].map(t => F.selLineX({chart}, t, 1001, false))"
                    f".concat([F.selLineX(null, {CHART['start']}, 1001, false), F.selLineX({chart}, {CHART['start']}, 0, false)])")
        assert got == [None] * 6

    def test_a_running_session_after_the_chart_is_at_its_right_edge(self) -> None:
        chart = json.dumps(CHART)
        got = _pure(f"[F.selLineX({chart}, {CHART['start']} + 5000, 1001, true), F.selLineX({chart}, {CHART['start']} - 5, 1001, true)]")
        assert got == [999, None]  # before the chart (messages removed for the disk limit): none


# The marked change ---------------------------------------------------------------------------

LIST = [[3, 0, "a"], [10, 0, "b"], [11, 0, "c"], [40, 0, "d"]]


@needs_jsc
class TestTheMarkedChange:
    def test_the_change_at_the_message_or_the_last_one_before(self) -> None:
        got = _pure(f"[3, 4, 10, 11, 39, 40, 1000].map(n => F.markedChange({json.dumps(LIST)}, n))")
        assert got == [0, 0, 1, 2, 2, 3, 3]

    def test_none_before_the_first_listed_or_with_nothing_selected(self) -> None:
        got = _pure(f"[F.markedChange({json.dumps(LIST)}, 2), F.markedChange({json.dumps(LIST)}, -1),"
                    f" F.markedChange({json.dumps(LIST)}, null), F.markedChange([], 5)]")
        assert got == [-1, -1, -1, -1]

    def test_brought_into_view_only_when_it_is_not_seen(self) -> None:
        # a box 200 high scrolled to 400: rows 400 … 600 are seen
        got = _pure("[F.scrollToRow(400, 200, 400, 20), F.scrollToRow(400, 200, 580, 20), F.scrollToRow(400, 200, 590, 20),"
                    " F.scrollToRow(400, 200, 100, 20), F.scrollToRow(0, 200, 40, 20)]")
        assert got == [None, None, 500, 10, None]  # out of view: in the middle of the box


# The header ----------------------------------------------------------------------------------

MESSAGE = """{"status": {"mode": {"name": "fault", "value": 3}, "active": false, "volt": 3.25, "name": "pump"},
 "header": {"sequence": 611, "big": 18446744073709551615},
 "samples": [{"value": 7}, {"value": 9}], "_raw": "x"}"""


@needs_jsc
class TestTheHeader:
    def test_the_value_of_each_kind_as_the_message_tree_shows_it(self) -> None:
        paths = ["status.mode", "header.sequence", "status.volt", "status.active", "status.name", "samples[1].value", "header.big"]
        got = _pure(f"(() => {{ const m = F.parseExactJson({json.dumps(MESSAGE)});"
                    f" return {json.dumps(paths)}.map(p => F.headText(F.fieldAt(m, p), 611)); }})()")
        assert got == ["fault (3) · #612", "611 · #612", "3.25 · #612", "false · #612", "pump · #612",
                       "9 · #612", "18446744073709551615 · #612"]  # exact beyond 2^53

    def test_an_absent_field(self) -> None:
        paths = ["status.gone", "samples[5].value", "header.sequence.x", "_raw", "samples[*].value"]
        got = _pure(f"(() => {{ const m = F.parseExactJson({json.dumps(MESSAGE)});"
                    f" return {json.dumps(paths)}.map(p => F.headText(F.fieldAt(m, p), 1233))"
                    f".concat([F.headText(F.fieldAt(undefined, 'status.mode'), 0)]); }})()")
        assert got == ["— · #1,234"] * 5 + ["— · #1"]  # a message with no fields (a decoding error) too

    def test_a_structure_or_no_message_shows_no_value(self) -> None:
        got = _pure(f"(() => {{ const m = F.parseExactJson({json.dumps(MESSAGE)});"
                    " return [F.headText(F.fieldAt(m, 'status'), 3), F.headText(F.fieldAt(m, 'samples'), 3),"
                    " F.headText(F.fieldAt(m, 'status.mode'), -1), F.headText(F.fieldAt(m, 'status.mode'), null),"
                    " F.headText(null, 3)]; })()")
        assert got == ["", "", "", "", ""]

    def test_which_charts_show_a_value(self) -> None:
        structure = {"kind": "none", "changes": {"fields": [{"relative": "mode"}, {"relative": "volt"}]}}
        leaf = {"kind": "none", "changes": {"fields": [{"relative": ""}]}}  # a field that never had a value kind
        states = {"kind": "states", "changes": {"fields": [{"relative": ""}]}}
        got = _pure(f"[['status.mode', null], ['status.mode', {json.dumps(states)}], ['status', {json.dumps(structure)}],"
                    f" ['status.x', {json.dumps(leaf)}], ['samples[*].value', null], ['samples[2].value', null], [null, null]]"
                    ".map(([f, r]) => F.showsValue(f, r))")
        assert got == [True, True, False, True, False, True, False]


# How the selection reaches the view ----------------------------------------------------------

FIELD_VIEW = """
const module = { exports: {} };
const posted = [], asked = [];
const vscodeStub = {
  window: { registerWebviewViewProvider: () => ({}), showInformationMessage: () => {} },
  commands: { executeCommand: async () => {} },
  Uri: { joinPath: () => ({}) },
};
const require = name => name === "vscode" ? vscodeStub : { nonce: () => "n" };
(function () {
""" + (VSCODE / "src" / "field.js").read_text(encoding="utf-8") + """
})();
const { FieldView } = module.exports;
const tab = { path: "meter@5005/s1", panel: { reveal() {} } };
const sessions = { stateListeners: [], fieldListeners: [], deltaAgainListeners: [], deltaListeners: [],
                   tabs: new Map([[tab.path, tab]]), current: () => tab, selectField() {}, selectedField: () => null };
const api = { get: async (name, query) => { asked.push(["get", name, query]); return { json: true }; },
              getText: async (name, query) => { asked.push(["text", name, query]); return '{"n": 18446744073709551615}'; } };
const field = new FieldView({ subscriptions: [], extensionUri: {} }, api, sessions);
field.view = { webview: { postMessage: m => posted.push(m) }, show() {}, visible: true };
field.ready = true;
const out = {};
(async () => {
  sessions.stateListeners.forEach(l => l(tab.path, { ts: 100, sel: 4, running: false, first: 7 }));
  out.first = posted.map(m => [m.type, m.selN, m.selTs, m.reload]); posted.length = 0;
  // the selection moves in the same tab: only "selection", at once, no chart asked again
  sessions.stateListeners.forEach(l => l(tab.path, { ts: 250, sel: 9, running: true, first: 7 }));
  sessions.stateListeners.forEach(l => l(tab.path, { ts: null, sel: -1, running: true, first: 7 }));
  out.moves = posted.map(m => [m.type, m.n, m.ts, m.running, m.reload === undefined]); posted.length = 0;
  // the page's call for the value: as text (exact integers), the rest as JSON
  await field.onMessage({ type: "call", id: 1, name: "message", query: { path: tab.path, n: 9 }, as: "text" });
  await field.onMessage({ type: "call", id: 2, name: "chart", query: { path: tab.path } });
  out.calls = asked; out.replies = posted.map(m => [m.type, m.id, m.data]);
})();
drainMicrotasks();
print(JSON.stringify(out));
"""


@needs_jsc
def test_the_selection_reaches_the_view_without_a_new_chart() -> None:
    got = _run_jsc(FIELD_VIEW)
    assert got["first"] == [["show", 4, 100, True]]  # another tab: shown with its selection
    assert got["moves"] == [["selection", 9, 250, True, True], ["selection", -1, None, True, True]]
    assert got["calls"] == [["text", "message", {"path": "meter@5005/s1", "n": 9}], ["get", "chart", {"path": "meter@5005/s1"}]]
    assert got["replies"] == [["reply", 1, '{"n": 18446744073709551615}'], ["reply", 2, {"json": True}]]


class TestThePage:
    def test_a_selection_draws_the_line_value_and_mark_not_the_chart(self) -> None:
        source = _page()
        handler = source[source.index('if (m.type === "selection")'):source.index('if (m.type === "visible")')]
        after = handler[handler.index("if (renumbered) {"):]
        after = after[after.index("\n"):]
        assert "drawSel(); wantValue();" in after
        assert "drawChart" not in after and "load()" not in after

    def test_the_chart_draws_the_line_and_the_old_line_is_gone(self) -> None:
        source = _page()
        chart = _function(source, "drawChart")
        assert chart.rstrip().endswith("drawSel();")
        assert "F.selTs" not in chart
        sel = _function(source, "drawSel")
        assert "selLineX(F.result" in sel and "F.running" in sel and "drawValue()" in sel and "keepMarkSeen()" in sel
        assert 'id="selline"' in source and 'id="selValue"' in source

    def test_the_value_is_asked_once_a_message_waiting_and_not_while_hidden(self) -> None:
        source = _page()
        want = _function(source, "wantValue")
        assert want.index("clearTimeout(valueTimer)") < want.index("setTimeout(")
        assert "!F.visible" in want.split("setTimeout(")[0] and "if (!F.visible) return;" in want  # also when it fires
        assert "key === F.valueKey" in want and "VALUE_WAIT_MS" in want
        # not before the chart's answer (a structure asks nothing); the chart's answer asks it
        assert "!F.result" in want.split("setTimeout(")[0]
        assert "draw();\n    wantValue();" in _function(source, "load")
        assert 'call("message", { path, n }, "text")' in want and "parseExactJson(" in want
        assert "my !== valueNo" in want  # the latest wins
        # shown again: asked for the selection then
        assert re.search(r'm\.type === "visible".*if \(F\.visible\) wantValue\(\)', source)

    def test_the_mark_takes_the_scroll_only_when_it_moves(self) -> None:
        keep = _function(_page(), "keepMarkSeen")
        assert "key === F.markSeen) return" in keep
        assert "userScrollAt < USER_SCROLL_MS" in keep
        assert "scrollToRow(" in keep

    def test_the_list_marks_with_markedChange(self) -> None:
        draw = _function(_page(), "drawList")
        assert "markedChange(list, F.selN)" in draw and 'i - older === mark ? "sel"' in draw
        assert "n === F.selN" not in draw

    def test_styles_come_from_the_theme(self) -> None:
        css = (VSCODE / "media" / "field.css").read_text(encoding="utf-8")
        block = css[css.index("\n.selline {"):]
        block = block[:block.index("\n", block.index(".now.bad"))]
        assert "#" not in block  # no colour of its own
        assert ".selline" in block and "width: 2px" in block and "var(--delta)" in block

    def test_the_harness_can_select(self) -> None:
        harness = (VSCODE / "test-harness" / "field.html").read_text(encoding="utf-8")
        assert "window.harnessSelect = async" in harness and 'q.get("sel")' in harness
        assert 'm.type === "selectN"' in harness and 'm.type === "selectTs"' in harness
