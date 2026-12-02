"""Tests of the viewer file, its page-independent code and the ``o`` key of the anomaly mode.

What the viewer shows comes from ``sirr report`` (tests/test_report.py).
"""

from __future__ import annotations

import io
import json
import re
import shutil
import subprocess
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import pytest
from rich.console import Console

from conftest import make_snapshot
from sirr.recording import DATAGRAMS_DROPPED, SessionWriter
from sirr.ui import TerminalMonitor
from sirr.ui.keys import Key
from sirr.viewer import packaged_viewer, viewer_version

JSC = Path("/System/Library/Frameworks/JavaScriptCore.framework/Versions/A/Helpers/jsc")
HARNESS = Path(__file__).parent / "viewer_harness.js"


def _javascript_runner() -> list[str] | None:
    """macOS's JavaScriptCore shell, or else Node if installed; None if neither."""
    if JSC.exists():
        return [str(JSC)]
    node = shutil.which("node")
    return [node] if node else None


class TestViewerFile:
    def test_a_session_opens_before_its_rows_exist(self) -> None:
        # Regression of 0.21.2's first build: openSession reset the rule filter through
        # applyRuleFilter, which refiltered while state.rows was still null ("Cannot read
        # properties of null (reading '-1')"). The rows are built after the reset.
        body = _function_source(_viewer_script(), "openSession")
        assert "applyRuleFilter(" not in body
        assert body.index("state.ruleFilter = null") < body.index("buildRows()")

    @pytest.mark.skipif(_javascript_runner() is None, reason="needs JavaScriptCore (macOS) or Node")
    def test_rule_filter_and_refilter_without_rows(self, tmp_path: Path) -> None:
        # applyRuleFilter and refilter run with the page stubbed: with no rows (a session on
        # its first open) nothing throws and nothing is refiltered too early; with rows, a
        # rule keeps only its messages.
        script = _viewer_script()
        code = "\n".join(_function_source(script, name) for name in ("refilter", "applyRuleFilter", "shown", "kindShown")) + """
const DECODED = 0, WARNING = 1, ERROR = 2, UNMATCHED = 3;
const calls = [];
const node = () => ({ hidden: true, textContent: "", append() {} });
const nodes = {};
const $ = id => nodes[id] || (nodes[id] = node());
const el = () => ({});
const state = { session: { path: "a@1/s", count: 3, status: [0, 1, 1] }, rows: null, selected: -1, onlyAnomalies: false,
                kinds: { warning: true, error: true, drop: true, unmatched: false }, ruleHits: [], ruleFilter: null };
function isAnomaly(n) { return state.session.status[n] !== DECODED; }
function buildRows() { calls.push("buildRows"); state.rows = [0, 1, 2].filter(shown); }
function drawTimeline() {} function updateStatus() {}
function select(row) { calls.push(`select ${row}`); } function selectAt() { calls.push("selectAt"); }
function tellParent(event, data) { calls.push(`tell ${event} ${data.rule}`); }
async function loadRuleMessages() {}  // the rule's other messages, in pages (not here)
const out = [];
applyRuleFilter(null); out.push([calls.splice(0), state.rows]);
refilter(); out.push([calls.splice(0), state.rows]);
state.ruleHits = [{ id: "v · max", field: "v", message: "max", count: 1, messages: [2] }];
applyRuleFilter("v · max"); out.push([calls.splice(0), state.rows, nodes["kind-rule"].hidden]);
applyRuleFilter(null); out.push([calls.splice(0), state.rows, nodes["kind-rule"].hidden]);
(typeof print === "function" ? print : console.log)(JSON.stringify(out));
"""
        path = tmp_path / "rule_filter.js"
        path.write_text(code, encoding="utf-8")
        result = subprocess.run([*_javascript_runner(), str(path)], capture_output=True, text=True, timeout=60,
                                encoding="utf-8")
        assert result.returncode == 0, result.stderr or result.stdout
        assert json.loads(result.stdout.strip().splitlines()[-1]) == [
            [["tell ruleHits null"], None],                           # no rows: no refilter
            [["buildRows", "select 0"], [0, 1, 2]],                    # refilter with no rows builds them
            [["buildRows", "select 0", "tell ruleHits v · max"], [2], False],  # only the rule's message
            [["buildRows", "select 0", "tell ruleHits null"], [0, 1, 2], True]]

    @pytest.mark.skipif(_javascript_runner() is None, reason="needs JavaScriptCore (macOS) or Node")
    def test_the_latest_messages_of_a_rule_and_of_a_charts_changes(self, tmp_path: Path) -> None:
        # Review: at most a limit of them (here 3), the latest; pages from the end
        # first, then the new ones; the note says how many of how many.
        script = _viewer_script()
        code = "\n".join(_function_source(script, name) for name in (
            "addRuleHits", "ruleHitsNote", "addChangedNumbers", "changedNumbersNote")) + """
const out = [];
const filter = { list: [], messages: new Set([9]), from: null, to: 0, messageCount: 0, done: false };
addRuleHits(filter, { messages: [7, 9], from: 6, to: 10, count: 5, messageCount: 5, total: 10 }, true, 3);
out.push([[...filter.list], filter.from, [...filter.messages], ruleHitsNote(filter)]);
addRuleHits(filter, { messages: [1, 4], from: 0, to: 6, count: 5, messageCount: 5, total: 10 }, true, 3);
out.push([[...filter.list], filter.from, ruleHitsNote(filter)]);
addRuleHits(filter, { messages: [12], from: 10, to: 13, count: 6, messageCount: 6, total: 13 }, false, 3);
out.push([filter.list, filter.from, filter.to, [...filter.messages]]);
const store = { numbers: [], from: null, to: 0, total: 0, done: false };
addChangedNumbers(store, { changed: [3, 5, 8], from: 0, to: 9, count: 9, changes: 3 }, true, 3);
out.push([[...store.numbers], store.from, changedNumbersNote(store)]);
addChangedNumbers(store, { changed: [9], from: 9, to: 10, count: 10, changes: 4 }, false, 3);
out.push([[...store.numbers], store.from, changedNumbersNote(store)]);
(typeof print === "function" ? print : console.log)(JSON.stringify(out));
"""
        path = tmp_path / "latest.js"
        path.write_text(code, encoding="utf-8")
        result = subprocess.run([*_javascript_runner(), str(path)], capture_output=True, text=True, timeout=60,
                                encoding="utf-8")
        assert result.returncode == 0, result.stderr or result.stdout
        assert json.loads(result.stdout.strip().splitlines()[-1]) == [
            [[7, 9], 6, [7, 9], "(the latest 2 of 5 messages) "],
            [[4, 7, 9], 4, "(the latest 3 of 5 messages) "],  # the limit: 1 left out
            [[7, 9, 12], 7, 13, [7, 9, 12]],  # a new one: the oldest went
            [[3, 5, 8], 0, ""],
            [[5, 8, 9], 5, "the latest 3 of 4 messages in which it changed are marked"]]

    @pytest.mark.skipif(_javascript_runner() is None, reason="needs JavaScriptCore (macOS) or Node")
    def test_flattened_fields_for_the_side_bar(self, tmp_path: Path) -> None:
        fields = {"header": {"_raw": "ab", "seq": 7, "mode": {"name": "RUN", "value": 2}}, "samples": [{"value": 11}], "tag": "x"}
        view = _run_viewer({"flat": [[fields, ["header.seq", "samples[0].value"], {"samples[0].value": "max 10"}]]}, tmp_path)
        assert view["flat"] == [[
            {"path": "header.seq", "value": "7", "changed": True, "warned": None},
            {"path": "header.mode", "value": "RUN (2)", "changed": False, "warned": None},
            {"path": "samples[0].value", "value": "11", "changed": True, "warned": "max 10"},
            {"path": "tag", "value": "x", "changed": False, "warned": None}]]

    @pytest.mark.skipif(_javascript_runner() is None, reason="needs JavaScriptCore (macOS) or Node")
    def test_layout_arithmetic_never_exceeds_the_space(self, tmp_path: Path) -> None:
        # The page never scrolls: when a minimum and the space cross, the space wins (fitSize),
        # and the change summary takes its share of what the chart and the heads leave.
        view = _run_viewer({"layout": [
            ["fitSize", 500, 180, 900], ["fitSize", 50, 180, 900], ["fitSize", 500, 180, 120], ["fitSize", 500, 180, -40],
            ["splitHeight", 600, 300, 0.45, 60, 80],   # 300 free: 135
            ["splitHeight", 250, 300, 0.45, 60, 80],   # nothing free: 0, not 60
            ["splitHeight", 400, 300, 0.45, 60, 80],   # 100 free: 45 wanted, raised to 60, capped at 20 -> 20
        ]}, tmp_path)
        assert view["layout"] == [500, 180, 120, 0, 135, 0, 20]

    def test_first_line_has_the_version_and_keeps_standards_mode(self) -> None:
        first_line = packaged_viewer().split(b"\n", 1)[0]
        assert first_line.startswith(b"<!doctype html>")  # a comment before it means quirks mode
        assert viewer_version(packaged_viewer()) == 25

    def test_is_one_page_put_together_from_its_parts(self) -> None:
        from sirr.viewer import SOURCE_FOLDER
        from sirr.viewer import __file__ as package_file

        page = packaged_viewer()
        assert b"<!-- include " not in page  # every part in place
        source = Path(package_file).parent / SOURCE_FOLDER
        parts = sorted(p.name for p in source.iterdir() if p.name != "viewer.html")
        assert parts == ["data.js", "field.js", "input.js", "monitor.js", "screens.js", "together.js", "viewer.css"]
        for name in parts:  # each used once
            assert (source / "viewer.html").read_text(encoding="utf-8").count(f"<!-- include {name} -->") == 1
            assert (source / name).read_bytes() in page

    def test_every_list_drawn_in_view_redraws_when_scrolled(self) -> None:
        """The message list, the change list and Together's list draw only the rows in view;
        without a scroll listener they stay empty below the first screen (fixed in 0.11.1)."""
        page = packaged_viewer().decode("utf-8")
        for box, draw in (("list", "renderList"), ("change-list", "renderChangeList"), ("t-list", "renderTogetherList")):
            assert re.search(rf'\$\("{box}"\)\.addEventListener\("scroll", (\(\) => )?{draw}', page), box

    def test_asks_inside_the_page(self) -> None:
        """prompt() and confirm() do nothing in a VS Code webview (no allow-modals): the
        Monitor asks inside the page."""
        text = _viewer_script()
        assert not re.search(r"(?<![\w.])(prompt|confirm|alert)\(", text)
        assert re.search(r"await ask\(", text)

    def test_screens_off_the_session_stop_following(self) -> None:
        """The Follow button and the live timer stayed on the recordings list and the Monitor;
        Reload left the Monitor; M did nothing on the recordings list."""
        text = _viewer_script()
        assert 'stopLive(); }  // no Follow off the session' in text
        assert '$("reload").hidden = name === "monitor"' in text
        assert re.search(r'if \(key === "m"\).*\n  if \(\$\("session"\)\.hidden', text)

    def test_messages_are_read_with_exact_integers(self) -> None:
        assert 'api("message", { path: this.path, n }, "exact")' in _viewer_script()

    def test_loads_nothing_from_the_internet(self) -> None:
        text = packaged_viewer().decode("utf-8")
        assert not re.search(r"https?://|//cdn|<link|<script[^>]+src|@import|url\(", text)

    def test_asks_only_the_program_that_served_it(self) -> None:
        text = packaged_viewer().decode("utf-8")
        fetches = re.findall(r"fetch\(([^,)]*)", text)
        assert fetches == ["url"]  # api(): relative to the page, with the run's token
        assert "new URL(`api/${name}`, location.href)" in text
        assert not re.search(r"showDirectoryPicker|webkitdirectory|new Worker", text)

    @pytest.mark.skipif(not JSC.exists(), reason="JavaScriptCore's jsc is macOS-only")
    def test_script_is_valid_javascript(self, tmp_path: Path) -> None:
        path = tmp_path / "viewer.js"
        path.write_text(_viewer_script())
        result = subprocess.run([str(JSC), "-e", f"checkSyntax({str(path)!r})"],
                                capture_output=True, text=True, timeout=30, encoding="utf-8")
        assert result.returncode == 0, result.stdout + result.stderr


def _viewer_script() -> str:
    (script,) = re.findall(r"<script>(.*?)</script>", packaged_viewer().decode("utf-8"), flags=re.S)
    return script


def _function_source(script: str, name: str) -> str:
    """The text of ``function NAME(...) {...}`` in the viewer's script (braces matched)."""
    start = re.search(rf"^(?:async )?function {re.escape(name)}\(", script, flags=re.M)
    assert start, name
    depth, index = 0, script.index("{", start.start())
    for index in range(index, len(script)):
        depth += {"{": 1, "}": -1}.get(script[index], 0)
        if depth == 0:
            return script[start.start():index + 1]
    raise AssertionError(f"{name} has no end")


def _viewer_library() -> str:
    """The viewer's code that needs no page: api, sessions, chart helpers, formatting,
    the field diff and the hex dump."""
    script = _viewer_script()
    data = re.split(r"/\* -+ screens \*/", script)[0]
    fields = script[script.index("function isEnum("):re.search(r"/\* -+ input \*/", script).start()]
    monitor = script[script.index("function runWords("):re.search(r"/\* -+ monitor screen \*/", script).start()]
    return data + fields + monitor


def _run_viewer(checks: dict[str, Any], tmp_path: Path) -> dict[str, Any]:
    runner = _javascript_runner()
    assert runner is not None
    script = tmp_path / "viewer_check.js"
    script.write_text(f"const CHECKS = {json.dumps(checks)};\n"
                      + HARNESS.read_text(encoding="utf-8").replace("/* VIEWER */", _viewer_library()),
                      encoding="utf-8")
    result = subprocess.run([*runner, str(script)], capture_output=True, text=True, timeout=60,
                            encoding="utf-8")
    output = result.stdout.strip()
    assert result.returncode == 0 and output, output + result.stderr
    return json.loads(output.splitlines()[-1])


@pytest.mark.skipif(_javascript_runner() is None, reason="needs JavaScriptCore (macOS) or Node")
class TestViewerCode:
    """The viewer's own JavaScript, outside a browser."""

    def test_field_diff(self, tmp_path: Path) -> None:
        previous = {"a": 1, "kind": {"name": "x", "value": 1}, "flags": {"_raw": "01", "b": 2},
                    "items": [1, 2], "same": {"name": "y", "value": 2}}
        current = {"a": 1, "kind": {"name": "z", "value": 3}, "flags": {"_raw": "02", "b": 2},
                   "items": [1, 2, 3], "same": {"name": "y", "value": 2}}
        view = _run_viewer({"diff": [[previous, current], [None, {"a": 1}]]}, tmp_path)
        assert view["diff"] == [["flags", "items", "items[2]", "kind"], ["a"]]

    def test_hex_dump_marks_where_decoding_stopped(self, tmp_path: Path) -> None:
        payload = bytes(range(0x40, 0x54))  # 20 bytes, printable
        payload_hex = " ".join(f"0x{byte:02x}" for byte in payload)
        view = _run_viewer({"hex": [[payload_hex, 17], [payload_hex, 20], ["", None]]}, tmp_path)
        marked, after, empty = view["hex"]
        first, second = marked.splitlines()
        assert first.startswith("000000  40 41 42 43 44 45 46 47  48 49") and first.endswith("@ABCDEFGHIJKLMNO")
        assert second.startswith("000010  50 [51] 52 53") and second.endswith("PQRS")
        assert "[" not in after and after.endswith("decoding stopped at offset 20, after the last byte\n")
        assert empty == "(empty)"

    def test_field_paths(self, tmp_path: Path) -> None:
        paths = ["a.b[2].c", " a . b [ * ] ", "_raw", "a..b", "[0].a", "a b", "a[x]", "a.b.", ".a"]
        view = _run_viewer({"paths": paths}, tmp_path)
        assert view["paths"][:3] == ["a.b[2].c", "a.b[*]", "_raw"]
        assert all(result.startswith("error: invalid field path") for result in view["paths"][3:])

    def test_bytes_are_copied_as_wireshark_does(self, tmp_path: Path) -> None:
        data = list(b"DM\x02\x01") + list(range(0x41, 0x55))  # 24 bytes
        view = _run_viewer({"copies": [[data, 0, "stream"], [data[:3], 0, "escaped"],
                                       [data[:13], 0, "c"], [data[:20], 16, "hex"],
                                       [data[:18], 0, "hexascii"]]}, tmp_path)
        stream, escaped, array, dump, ascii_dump = view["copies"]
        assert stream == bytes(data).hex()
        assert escaped == "\\x44\\x4d\\x02"
        assert array == ("unsigned char bytes[13] = {\n"
                         "  0x44, 0x4d, 0x02, 0x01, 0x41, 0x42, 0x43, 0x44, 0x45, 0x46, 0x47, 0x48,\n"
                         "  0x49\n};")
        assert dump.splitlines()[1] == "000020  4d 4e 4f 50"  # offsets of the selection
        first, second = ascii_dump.splitlines()
        assert first.endswith(" DM..ABCDEFGHIJKL") and second == "000010  4d 4e" + " " * 43 + " MN"

    def test_a_structure_gets_a_lane_per_changed_field(self, tmp_path: Path) -> None:
        fields = [{"path": f"s.f{n}", "relative": f"f{n}", "changes": n, "counts": [n]}
                  for n in range(15)]
        view = _run_viewer({"changeLanes": [{"fields": fields, "counts": [99]}]}, tmp_path)
        (lanes,) = view["lanes"]
        # Unchanged fields have no lane; beyond 12 lanes the rarest share one.
        assert lanes[:2] == [["f14", 14], ["f13", 13]]
        assert lanes[-1] == ["3 other fields", 1 + 2 + 3] and len(lanes) == 12


    def test_keys_are_off_only_while_typing(self, tmp_path: Path) -> None:
        targets = [{"tagName": "INPUT", "type": "text"}, {"tagName": "INPUT", "type": "checkbox"},
                   {"tagName": "SELECT"}, {"tagName": "BUTTON"}, {"tagName": "TEXTAREA"},
                   {"tagName": "DIV", "isContentEditable": True}, {"tagName": "DIV"}, None]
        view = _run_viewer({"typing": targets}, tmp_path)
        assert view["typing"] == [True, False, False, False, True, True, False, False]

    def test_previous_value_of_a_field(self, tmp_path: Path) -> None:
        fields = {"a": {"b": [{"c": 5}, {"c": 6}]}, "kind": {"name": "idle", "value": 0}}
        view = _run_viewer({"values": [[fields, "a.b[1].c"], [fields, "kind"], [fields, "a.x"],
                                       [fields, "a.b[7].c"]]}, tmp_path)
        assert view["values"] == [6, {"name": "idle", "value": 0}, None, None]

    def test_time_to_another_configs_message(self, tmp_path: Path) -> None:
        view = _run_viewer({"deltas": [0, 300, -12_000, 4_500, 1_500_000, -61_000_000]}, tmp_path)
        assert view["deltas"] == ["same time", "same time", "12 ms earlier", "4.5 ms later",
                                  "1.50 s later", "61.00 s earlier"]

    def test_sessions_merged_by_time(self, tmp_path: Path) -> None:
        """Together: the messages of several sessions in time order (0.11.0)."""
        view = _run_viewer({
            "merges": [[[10, 30, 50], [20, 30, 40], []]],
            "nearest": [[[10, 20, 30], 24], [[10, 20, 30], 26], [[10, 20, 30], 1], [[10, 20, 30], 99], [[], 5]],
        }, tmp_path)
        # equal times: the first session first
        assert view["merges"] == [[[0, 0], [1, 0], [0, 1], [1, 1], [1, 2], [0, 2]]]
        assert view["nearest"] == [1, 2, 0, 2, -1]

    def test_a_running_session_is_a_state_of_its_own(self, tmp_path: Path) -> None:
        """The program says ``running`` (D-30); the page shows it as running, whatever session.json says."""
        view = _run_viewer({"states": [[{"end": None}, 0, True], [{"end": "2026-11-23T10:00:00+00:00"}, 0, False],
                                       [{"end": None}, 0, False], [{"end": None, "recovered": True}, 0, True]]}, tmp_path)
        assert view["states"] == [["running", "running", "state-recording"], ["ended", "ended properly", "state-ended"],
                                  ["broken", "not shut down properly", "state-broken"], ["running", "running", "state-recording"]]

    def test_monitor_helpers(self, tmp_path: Path) -> None:
        """The Monitor screen's pure rules: a run's words, the names a saved line starts, the
        heading with one saved run (D-25 rule 5), the recent runs, a run name back to a start."""
        view = _run_viewer({"monitor": [
            ["runWords", "sirr run meter status --port 5005 --rules bench"],
            # A quoted path stays one word, as sirr.run.runspec.command_line wrote it.
            ["runWords", "sirr run meter --rules 'C:\\my data\\O''Brien.ini'", True],
            ["runWords", "sirr run meter --rules '/my data/O'\"'\"'Brien.ini'", False],
            ["parseRunArgs", ["meter", "--port", "5005,5006", "--rules", "bench", "--save", "lab"]],
            ["lineRunNames", ["meter", "status", "--port", "5005"]],
            ["lineRunNames", ["--port", "5009"]],
            ["savedRunsHeading", [{"name": "lab"}]],
            ["savedRunsHeading", [{"name": "lab"}, {"name": "bench"}]],
            ["savedRunsHeading", []],
            ["recentRuns", [{"name": "a@1", "latest": "20261123-100000"}, {"name": "b@2", "latest": "20261123-120000"},
                            {"name": "c@3", "latest": "20261123-110000"}], [{"name": "b@2"}], 5],
            ["startBodyOf", "meter@5005"], ["startBodyOf", "port-5009-unmatched"],
            ["originText", {"saved": {"file": "lab.run", "line": 2}}], ["originText", {"saved": None}],
        ]}, tmp_path)
        assert view["monitor"] == [
            ["meter", "status", "--port", "5005", "--rules", "bench"],
            ["meter", "--rules", "C:\\my data\\O'Brien.ini"],
            ["meter", "--rules", "/my data/O'Brien.ini"],
            {"protocols": ["meter"], "ports": [5005, 5006], "rules": "bench"},
            ["meter@5005", "status@5005"], ["port-5009-unmatched"],
            "Ports", "Saved runs", "Saved runs",
            [{"name": "c@3", "latest": "20261123-110000"}, {"name": "a@1", "latest": "20261123-100000"}],
            {"protocols": ["meter"], "port": 5005}, {"port": 5009},
            "lab, line 2", "ad hoc",
        ]

    def test_integers_beyond_a_double_stay_exact(self, tmp_path: Path) -> None:
        """A 64-bit field (the demo's header.timestamp_ms) was shown rounded and two values
        compared equal: such integers become their digits."""
        texts = ['{"t": 4611686018427387926, "u": 4611686018427387925, "s": 9007199254740991}',
                 '{"neg": -9223372036854775808, "f": 1.5e300, "x": 12.0, "in": "a 99999999999999999999 b"}',
                 '[1, "q\\"99999999999999999999", 18446744073709551615]']
        view = _run_viewer({"exact": texts, "diff": [[{"t": "4611686018427387925"}, {"t": "4611686018427387926"}]]}, tmp_path)
        assert view["exact"] == [
            {"t": "4611686018427387926", "u": "4611686018427387925", "s": 9007199254740991},
            {"neg": "-9223372036854775808", "f": 1.5e300, "x": 12, "in": "a 99999999999999999999 b"},
            [1, 'q"99999999999999999999', "18446744073709551615"],
        ]
        assert view["diff"] == [["t"]]

    def test_shortcut_keys_ignore_caps_lock(self, tmp_path: Path) -> None:
        """Caps Lock turned every letter key off and reversed N."""
        events = [{"key": "n", "shiftKey": False}, {"key": "N", "shiftKey": False}, {"key": "n", "shiftKey": True},
                  {"key": "N", "shiftKey": True}, {"key": "A"}, {"key": "ArrowDown"}, {"key": "?", "shiftKey": True}]
        view = _run_viewer({"keys": events}, tmp_path)
        assert view["keys"] == [{"key": "n", "back": False}, {"key": "n", "back": False}, {"key": "n", "back": True},
                                {"key": "n", "back": True}, {"key": "a", "back": False},
                                {"key": "ArrowDown", "back": False}, {"key": "?", "back": True}]

    def test_short_names_end_with_an_ellipsis(self, tmp_path: Path) -> None:
        view = _run_viewer({"names": [["demo_with_rule@5001", 13], ["demo@5000", 13], ["abcd", 3]]}, tmp_path)
        assert view["names"] == ["demo_with_ru…", "demo@5000", "ab…"]

    def test_timeline_ticks_stay_round_across_a_clock_change(self, tmp_path: Path) -> None:
        """Ticks were rounded with the offset of the session's start: an hour off after a
        daylight-saving change."""
        hour = 3_600_000_000
        view = _run_viewer({"ticks": [
            [30 * 60_000_000, 4 * hour, hour, 0, 0, None],                   # UTC: 1:00, 2:00, 3:00
            [0, 3 * hour, hour, -90 * 60_000_000, -90 * 60_000_000, None],   # UTC+1:30: round local hours at x:30 UTC
            [0, 5 * hour, hour, -3 * hour, -2 * hour, 2 * hour + 1],         # UTC+3, then UTC+2 after 2:00 UTC
        ]}, tmp_path)
        assert view["ticks"][0] == [hour, 2 * hour, 3 * hour]
        assert view["ticks"][1] == [hour // 2, hour + hour // 2, 2 * hour + hour // 2]
        assert view["ticks"][2] == [0, hour, 2 * hour, 3 * hour, 4 * hour]  # every tick still on a round hour

    def test_index_columns_while_recording(self, tmp_path: Path) -> None:
        # The index came after two more messages than the summary counted.
        rows = [[100, 10, 0], [200, 20, 1], [300, 30, 2], [400, 40, 0], [500, 50, 1]]
        view = _run_viewer({"columns": [[rows, 3], [rows, 5], [rows, 9]]}, tmp_path)
        assert view["columns"] == [
            [3, [100, 200, 300], [10, 20, 30], [0, 1, 2]],
            [5, [100, 200, 300, 400, 500], [10, 20, 30, 40, 50], [0, 1, 2, 0, 1]],
            [5, [100, 200, 300, 400, 500], [10, 20, 30, 40, 50], [0, 1, 2, 0, 1]],
        ]

def test_o_opens_the_viewer_from_the_anomaly_mode(tmp_path: Path) -> None:
    writer = SessionWriter(tmp_path / "recordings" / "a", 10**6, 10)
    writer.start()
    writer.note_event(DATAGRAMS_DROPPED, datetime.now(timezone.utc))
    assert writer.stop(60)
    session = writer.session_directory
    assert session is not None
    opened: list[Path] = []

    def open_viewer(folder: Path) -> list[str]:
        opened.append(folder)
        return ["Viewer: http://127.0.0.1:1234/?token=x (opened in Chrome)"]

    console = Console(file=io.StringIO(), width=200, height=40, color_system=None, record=True)
    monitor = TerminalMonitor("0.0.0.0:5005", 16, console=console,
                              switch_session=lambda: session, open_viewer=open_viewer)
    monitor.handle_key(Key.OPEN_VIEWER)  # nothing in the live view
    assert opened == []
    monitor.handle_key(Key.SWITCH_SESSION)  # s: new session; a shows the ended session's anomalies
    monitor.handle_key(Key.SAVED_ANOMALIES)
    monitor.handle_key(Key.OPEN_VIEWER)
    assert opened == [session]
    console.print(monitor.render(make_snapshot()))
    assert "Viewer: http://127.0.0.1:1234/?token=x (opened in Chrome)" in console.export_text()
