"""The look of SIRR Field and the time between two messages (docs/DECISIONS.md D-54):
/api/changes gives the time of each field's first and last change (First and Last of What
changes); the fields that never changed are one row that opens; the chart's summary is pills;
a transition chip filters the list of changes; Shift+click keeps a mark and the line below the
list says the time between the two messages.

As tests/test_vscode_watch.py: the sources, and the pure functions of media/field.js in macOS's
JavaScriptCore shell (skipped without it)."""
from __future__ import annotations

import json
import subprocess
from pathlib import Path
from typing import Any

import pytest

from sirr.decoding import KaitaiDecoder
from sirr.recording import SessionReader
from sirr.report import queries
from test_report import _change_session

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
    start = source.index(f"function {name}(")
    line = source[source.rindex("\n", 0, start) + 1:start]
    indent = line[:len(line) - len(line.lstrip())]
    return source[start:source.index(f"\n{indent}}}", start)]


# /api/changes: the times of the first and the last change -------------------------------------


@pytest.fixture
def session(tmp_path: Path, demo_decoder: KaitaiDecoder) -> Path:
    return _change_session(tmp_path / "recordings", demo_decoder)


@pytest.mark.parametrize("group", [False, True])
def test_each_field_and_item_has_the_times_of_its_first_and_last_change(session: Path, group: bool) -> None:
    reader = SessionReader(session)
    summary = queries.change_summary(reader, group=group)
    time = lambda n: None if n is None else reader.entry(n).timestamp_us  # noqa: E731
    rows = summary["fields"]
    assert any(row["changes"] for row in rows) and any(not row["changes"] for row in rows)
    for row in rows:
        assert (row["first_ts"], row["last_ts"]) == (time(row["first"]), time(row["last"])), row["path"]
        if not row["changes"]:
            assert row["first_ts"] is None and row["last_ts"] is None
        for item in row.get("items", []):
            assert (item["first_ts"], item["last_ts"]) == (time(item["first"]), time(item["last"])), item["path"]
    if group:
        assert any(row.get("items") for row in rows)


def test_the_times_in_a_range_and_the_old_keys_stay(session: Path) -> None:
    reader = SessionReader(session)
    summary = queries.change_summary(reader, 12, 30, group=True)
    row = next(row for row in summary["fields"] if row["changes"])
    # backward compatible: only new keys; the message numbers stay as they were
    assert {"path", "changes", "first", "last", "bins", "members", "first_ts", "last_ts"} <= set(row)
    assert 12 <= row["first"] <= row["last"] < 30
    # the demo session: one message every 250 ms from START
    assert row["last_ts"] - row["first_ts"] == (row["last"] - row["first"]) * 250_000


def test_a_message_that_is_gone_has_no_time() -> None:
    answer = {"fields": [{"path": "a", "first": 1, "last": 7, "items": [{"path": "a[0]", "first": 1, "last": 1}]},
                         {"path": "b", "first": None, "last": None}]}
    asked: list[int] = []

    def time_of(n: int) -> int:
        asked.append(n)
        if n == 7:
            raise queries.RecordUnavailable("removed for the disk limit")
        return n * 10

    got = queries.add_change_times(answer, time_of)
    assert [(r["first_ts"], r["last_ts"]) for r in got["fields"]] == [(10, None), (None, None)]
    assert (got["fields"][0]["items"][0]["first_ts"], got["fields"][0]["items"][0]["last_ts"]) == (10, 10)
    assert sorted(asked) == [1, 7]  # each message read once


def test_served(session: Path) -> None:
    from sirr.report import ReportServer

    server = ReportServer(session.parent.parent)
    got = server.change_summary(session, None, None, True)
    assert all("first_ts" in row and "last_ts" in row for row in got["fields"])


# media/field.js: the pure functions ---------------------------------------------------------------


@needs_jsc
class TestTheTimeBetweenTwoMessages:
    def test_the_duration(self) -> None:
        got = _pure("[0, 400, 2500, 850000, 999400, 999600, 23_840_000, 59_940_000, 59_960_000, 61_000_000, 754_400_000, -3_000_000]"
                    ".map(F.durationText)")
        assert got == ["0 ms", "0.4 ms", "2.5 ms", "850 ms", "999 ms", "1.0 s", "23.8 s", "59.9 s", "1 min 0 s",
                       "1 min 1 s", "12 min 34 s", "3.0 s"]

    def test_the_line_below_the_list(self) -> None:
        entries = [[3, 0, "a"], [10, 0, "b"], [11, 0, "c"], [40, 0, "d"], [41, 0, "e"]]
        got = _pure(f"""[
          F.spanText({{n: 9, ts: 1_000_000}}, {{n: 40, ts: 24_800_000}}, {json.dumps(entries)}),
          F.spanText({{n: 40, ts: 24_800_000}}, {{n: 9, ts: 1_000_000}}, {json.dumps(entries)}),
          F.spanText({{n: 10, ts: 0}}, {{n: 11, ts: 250_000}}, {json.dumps(entries)}),
          F.spanText({{n: 1, ts: 0}}, {{n: 10, ts: 90_000_000}}, {json.dumps(entries)}, 3),
          F.spanText({{n: 5, ts: null}}, {{n: 6, ts: 1}}, [])]""")
        # the lower number first; the changes after the first up to the second
        assert got[0] == "#10 → #41 · 23.8 s · 31 messages · 3 changes between"
        assert got[1] == got[0]
        assert got[2] == "#11 → #12 · 250 ms · 1 message · 1 change between"
        assert got[3] == "#2 → #11 · 1 min 30 s · 9 messages · at least 2 changes between"  # the list starts at 3
        assert got[4] == "#6 → #7 · — · 1 message · 0 changes between"

    def test_the_mark_in_the_page(self) -> None:
        page = _page()
        mark = _function(page, "setMark")
        assert "event.shiftKey && F.selN >= 0" in mark and "F.mark = { n: F.selN, ts: F.selTs }" in mark
        assert "else F.mark = null;" in mark  # a plain click takes it away
        click = page[page.index('  document.addEventListener("click"'):]
        assert "setMark(event, n); vscode.postMessage({ type: \"selectN\"" in click
        assert 'else if (act === "unmark") { F.mark = null; drawSel(); }' in click
        assert "setMark(event, null);" in _function(page, "chartClick")
        draw = _function(page, "drawList")
        assert 'i - older === mark2 ? "sel2"' in draw and "markedChange(list, F.mark.n)" in draw
        sel = _function(page, "drawSel")
        assert "F.mark ? selLineX(F.result, F.mark.ts" in sel and "durationText(F.selTs - F.mark.ts)" in sel and "drawSpan()" in sel
        span = _function(page, "drawSpan")
        assert "spanText(F.mark, { n: F.selN, ts: F.selTs }, listEntries()" in span  # every change listed, not the filtered ones
        # another field or session, or messages numbered again: no mark
        assert "F.markSeen = null; F.mark = null; F.chip = null; }" in page
        assert "if (renumbered) F.mark = null;" in page


@needs_jsc
class TestTheTransitionChips:
    def test_the_changes_with_one_transition(self) -> None:
        entries = [[1, 0, "status.mode idle → run"], [2, 0, "status.mode run → fault"], [3, 0, "status.mode fault → run"],
                   [4, 0, "status.mode run → fault"]]
        got = _pure(f"""[F.changesWith({json.dumps(entries)}, "status.mode", "run → fault").map(e => e[0]),
                        F.changesWith({json.dumps(entries)}, "status.mode", null).length,
                        F.changesWith({json.dumps(entries)}, "status.mode", "idle → fault").length]""")
        assert got == [[2, 4], 4, 0]

    def test_a_chip_in_the_page(self) -> None:
        page = _page()
        summary = _function(page, "drawSummary")
        assert 'data-a="chip" data-v="${esc(t)}" aria-pressed="${F.chip === t}"' in summary
        assert "✕ all" in summary and "the filter is over the latest" in summary
        click = page[page.index('  document.addEventListener("click"'):]
        assert 'F.chip = v && F.chip !== v ? v : null;' in click  # again: all
        assert "changesWith(all, F.field, F.chip)" in _function(page, "shownEntries")
        assert "const list = shownEntries(), mark = markedChange(list, F.selN);" in _function(page, "drawList")


@needs_jsc
class TestWhatChanges:
    FIELDS = [{"path": "a", "changes": 3}, {"path": "b", "changes": 0}, {"path": "c[*]", "changes": 0, "members": 4, "items": []},
              {"path": "d", "changes": 1}]

    def test_the_fields_never_changed_in_one_row(self) -> None:
        fields = json.dumps(self.FIELDS)
        got = _pure(f"""[F.wcNeverRows({fields}, false), F.wcNeverRows({fields}, true).map(r => [r.kind, r.field ? r.field.path : r.count, r.toggle]),
                        F.wcNeverRows([{{"path": "a", "changes": 2}}], true)]""")
        assert got[0] == [{"kind": "nevers", "count": 2, "toggle": False}]
        assert got[1] == [["nevers", 2, True], ["field", "b", None], ["field", "c[*]", None]]
        assert got[2] == []

    def test_the_page(self) -> None:
        page = _page()
        draw = _function(page, "drawWhatChanges")
        assert "const fields = all.filter(f => f.changes > 0);" in draw
        assert "wcRows(fields, F.wcOpen).map(row)" in draw and "wcNeverRows(all, F.wcNever).map(row)" in draw
        assert "when(f.first, f.first_ts)" in draw and "when(f.last, f.last_ts)" in draw
        assert 'class="info" title="A field changes when it differs from the message before.' in draw
        assert "wcNever: Boolean((vscode.getState() || {}).wcNever)" in page
        assert "vscode.setState({ ...(vscode.getState() || {}), wcNever: F.wcNever })" in page
        # the number stands out, the time is pale after it
        when = _function(page, "when")
        assert when.index("<b>#") < when.index("<small>${clock(ts)}")
        # Group [*]: the same state, now a segment
        click = page[page.index('  document.addEventListener("click"'):]
        assert 'else if (act === "wcGroup") {' in click and "F.wc = null; drawWhatChanges(); load();" in click

    def test_watch_has_the_same_table(self) -> None:
        draw = _function(_page(), "drawWatch")
        assert 'class="tblp"' in draw and "meter(n, top)" in draw


@needs_jsc
class TestTheChart:
    def test_the_summary_as_pills(self) -> None:
        chart = {"kind": "band", "low": 1, "high": 2.5, "lanes": [], "rules": {"min": 0, "max": 5, "expected": [], "conditional": []},
                 "totals": {"withValue": 3, "messages": 4, "values": 3, "other": 0, "warned": 1, "structs": 0}}
        got = _pure(f"[F.chartSummaryParts({json.dumps(chart)}), F.chartSummary({json.dumps(chart)})]")
        assert got[0] == [{"text": "3 messages of 4 have it", "tone": ""}, {"text": "range 1 … 2.5", "tone": ""},
                          {"text": "rule: min 0, max 5", "tone": "rule"}, {"text": "1 value warned about (red)", "tone": "bad"}]
        assert got[1] == " · ".join(p["text"] for p in got[0])

    def test_the_gutter_the_axis_the_width_and_the_box(self) -> None:
        got = _pure("""[[F.chartGutter([10, 30], 800), F.chartGutter([], 800), F.chartGutter([500], 800), F.chartGutter([500], 60)],
          [F.axisTimes({start: 0, span: 20e6}).map(t => t.length), F.axisTimes({start: 0, span: 2e6}).map(t => t.length),
           F.axisTimes({start: 0, span: 2e6})[2] === F.clock(2e6)],
          [F.listWidth(undefined), F.listWidth(100), F.listWidth(450.4), F.listWidth(9000), F.LIST_W],
          [F.tipPlace(10, 100, 500, 200, 120, 30), F.tipPlace(450, 20, 500, 200, 120, 30)]]""")
        assert got[0] == [44, 44, 320, 44]  # the widest label + 14, at least 44, at most 40%
        assert got[1] == [[8, 8, 8], [12, 12, 12], True]  # whole seconds from 10 s on
        assert got[2] == [360, 240, 450, 600, 360]
        assert got[3] == [{"left": 24, "top": 62}, {"left": 316, "top": 2}]

    def test_the_page(self) -> None:
        page = _page()
        chart = _function(page, "drawChart")
        assert chart.rstrip().endswith("drawSel();")
        assert "chartGutter(" in chart and "axisTimes(result)" in chart and 'label("changes"' in chart
        assert 'color("--grid")' in chart and "F.frame = { left: x0, width: w, height: bottom };" in chart
        hover = _function(page, "chartHover")
        assert "tipPlace(" in hover and 'hline.hidden = false' in hover
        assert 'id="hover"' not in page  # the line below the chart is gone
        drag = _function(page, "dragSplit")
        assert "listWidth(w0 - (e.clientX - x0))" in drag and "listW: F.listW" in drag
        assert "listW: listWidth((vscode.getState() || {}).listW)" in page

    def test_styles_come_from_the_theme(self) -> None:
        css = (VSCODE / "media" / "field.css").read_text(encoding="utf-8")
        root = css[css.index("  --strong: "):css.index("html, body")]
        assert "#" not in root  # every colour of the look from the theme
        assert "--panel: color-mix(in srgb, var(--fg) 6%, var(--bg))" in root
        assert "grid-template-columns: minmax(120px, 1fr) 7px minmax(0, var(--right, 360px))" in css
        for rule in (".ci.sel {", ".ci.sel2 {", ".wc th {", ".tblp {", ".split {", ".tip {", ".range {"):
            block = css[css.index(rule):css.index("}", css.index(rule))]
            assert "#" not in block, rule
        assert "position: sticky" in css[css.index(".wc th {"):]
