"""D-53 points 1 and 2: finding a field in the session tab of the VS Code extension.

With no message the message panel shows the protocol's structure from its schema
(/api/schema); a search box, always at the top of the panel, marks the rows that agree and goes
from one to the next. The pure functions of media/session.js run in macOS's JavaScriptCore shell
(skipped elsewhere); the page and its markup are checked as text, as in test_vscode_extension.py."""
from __future__ import annotations

import json
import subprocess
from pathlib import Path
from typing import Any

import pytest

VSCODE = Path(__file__).resolve().parent.parent / "vscode"
JSC = Path("/System/Library/Frameworks/JavaScriptCore.framework/Versions/A/Helpers/jsc")
PAGE = (VSCODE / "media" / "session.js").read_text(encoding="utf-8")
needs_jsc = pytest.mark.skipif(not JSC.exists(), reason="needs JavaScriptCore's jsc (macOS)")

# The fields /api/schema gives for a protocol (schema_fields_of), a shortened demo.
SCHEMA = [
    {"path": "header", "kind": "structure", "type": "header", "describe": "header", "enum": [], "conditional": False},
    {"path": "header.version", "kind": "integer", "type": "u1", "describe": "u1: 0 .. 255", "enum": [], "conditional": False},
    {"path": "header.message_type", "kind": "enum", "type": "u1", "describe": "enum message_type: telemetry (1), status (2)",
     "enum": [["telemetry", 1], ["status", 2]], "conditional": False},
    {"path": "station", "kind": "structure", "type": "station", "describe": "station", "enum": [], "conditional": False},
    {"path": "station.shelf", "kind": "structure", "type": "shelf", "describe": "shelf", "enum": [], "conditional": False},
    {"path": "station.shelf.boxes[*]", "kind": "structure", "type": "box", "describe": "box", "enum": [], "conditional": False},
    {"path": "station.shelf.boxes[*].box_status", "kind": "enum", "type": "u1", "describe": "enum status: ok (0), fault (1)",
     "enum": [["ok", 0], ["fault", 1]], "conditional": False},
    {"path": "station.shelf.boxes[*].temperature", "kind": "float", "type": "f4", "describe": "f4: number", "enum": [], "conditional": False},
    {"path": "device_name", "kind": "string", "type": "str", "describe": "text", "enum": [], "conditional": False},
    {"path": "tags[*]", "kind": "integer", "type": "u2", "describe": "u2: 0 .. 65535", "enum": [], "conditional": True},
    {"path": "is_heartbeat", "kind": "computed", "type": "", "describe": "computed by the schema", "enum": [], "conditional": False},
]
# A decoded message of that protocol (as /api/message gives its fields).
FIELDS = {"header": {"version": 2, "message_type": {"name": "status", "value": 2}},
          "station": {"shelf": {"boxes": [{"box_status": {"name": "ok", "value": 0}, "temperature": 21.5},
                                          {"box_status": {"name": "fault", "value": 1}, "temperature": 80.0},
                                          {"box_status": {"name": "ok", "value": 0}, "temperature": 22.0}]}},
          "device_name": "unit-7", "tags": [], "is_heartbeat": False, "_raw": "ignored"}


def _session(expression: str) -> Any:
    """media/session.js in jsc without acquireVsCodeApi (only its pure functions load); `m` its exports."""
    script = ("const module = { exports: {} };\n" + PAGE + "\nconst m = module.exports;\n"
              + f"print(JSON.stringify({expression}));")
    result = subprocess.run([str(JSC), "-e", script], capture_output=True, text=True, timeout=30)
    assert result.returncode == 0, result.stderr or result.stdout
    return json.loads(result.stdout.strip().splitlines()[-1])


@needs_jsc
def test_the_words_of_the_box_and_which_rows_agree() -> None:
    got = _session("""(() => {
      const agree = (text, path, name) => m.findAgrees(m.findWords(text), path, name);
      return {
        words: [m.findWords("  Box  STATUS "), m.findWords("box_status"), m.findWords("station.shelf.boxes[*].box_status"), m.findWords("")],
        cases: [
          agree("box status", "station.shelf.boxes[3].box_status", "box_status"),   // _ and a space are the same
          agree("box_status", "station.shelf.boxes[3].box_status", "box_status"),
          agree("BOX", "station.shelf.boxes[3].box_status", "box_status"),           // case does not matter
          agree("shelf status", "station.shelf.boxes[3].box_status", "box_status"),      // every word in the path, one in the name
          agree("shelf", "station.shelf.boxes[3].box_status", "box_status"),             // in the path only: not its row
          agree("shelf status", "station.shelf.boxes[3]", "[3]"),                              // "status" not in its path
          agree("boxes 3", "station.shelf.boxes[3]", "[3]"),                                // an item's own name is its index
          agree("boxes 3", "station.shelf.boxes[3].box_status", "box_status"),
          agree("boxes[*] status", "station.shelf.boxes[12].box_status", "box_status"),  // [*] agrees with every index
          agree("station.shelf.boxes[*].box_status", "station.shelf.boxes[12].box_status", "box_status"),  // a path pasted
          agree("boxes[*]", "station.shelf.boxes[*]", "boxes[*]"),                        // the structure's array branch
          agree("status", "", "demo"),                                                         // a protocol's branch: never
          agree("   ", "header.version", "version"),                                           // an empty box: nothing
        ],
      };
    })()""")
    assert got["words"] == [["box", "status"], ["box", "status"], ["station", "shelf", "boxes[*]", "box", "status"], []]
    assert got["cases"] == [True, True, True, True, False, False, True, False, True, True, True, False, False]


@needs_jsc
def test_the_rows_of_a_message_in_the_order_they_are_drawn() -> None:
    got = _session(f"""(() => {{
      const rows = m.messageRows({json.dumps(FIELDS)});
      const found = m.findOn(rows, m.findWords("box status"));
      return {{ rows: rows.map(r => [r.key, r.name, r.parents]),
               found: found.matches.map(r => r.key), keys: [...found.keys], open: [...found.open].sort(),
               none: m.findOn(rows, []).matches.length, items: m.findOn(rows, m.findWords("boxes 1")).matches.map(r => r.key) }};
    }})()""")
    rows = {key: (name, parents) for key, name, parents in got["rows"]}
    assert [key for key, _, _ in got["rows"]][:4] == ["header", "header.version", "header.message_type", "station"]
    assert "_raw" not in rows and rows["header.message_type"] == ("message_type", ["header"])  # an enum is one leaf
    assert rows["station.shelf.boxes[1]"] == ("[1]", ["station", "station.shelf", "station.shelf.boxes"])
    assert rows["station.shelf.boxes[1].box_status"] == ("box_status", ["station", "station.shelf", "station.shelf.boxes", "station.shelf.boxes[1]"])
    assert rows["tags"] == ("tags", [])  # an empty array is a leaf, as the tree draws it
    assert got["found"] == [f"station.shelf.boxes[{i}].box_status" for i in range(3)] == got["keys"]
    assert got["open"] == ["station", "station.shelf", "station.shelf.boxes", "station.shelf.boxes[0]", "station.shelf.boxes[1]", "station.shelf.boxes[2]"]
    assert got["none"] == 0
    assert got["items"] == ["station.shelf.boxes[1]"]


@needs_jsc
def test_the_structure_of_a_schema_with_its_types() -> None:
    got = _session(f"""(() => {{
      const tree = m.schemaTree({json.dumps(SCHEMA)});
      const shape = nodes => nodes.map(n => [n.name, n.path, n.type, shape(n.children)]);
      const one = m.structureRows([{{ name: "demo", tree }}]), two = m.structureRows([{{ name: "meter", tree }}, {{ name: "status", tree: [] }}]);
      const found = m.findOn(two, m.findWords("box status"));
      return {{ tree: shape(tree), one: one.map(r => [r.key, r.name, r.parents]).slice(0, 2), two: two.slice(0, 2).map(r => [r.key, r.path, r.parents]),
               found: found.matches.map(r => r.key), open: [...found.open], last: two[two.length - 1].key,
               missing: shape(m.schemaTree([{{ path: "a.b[*].c", kind: "integer", type: "u1" }}, {{ path: "a.b[*].c", kind: "integer", type: "u4" }}])),
               titles: [m.structureTitle(["demo"]), m.structureTitle(["meter", "status"])] }};
    }})()""")
    assert got["tree"] == [
        ["header", "header", "header", [["version", "header.version", "u1", []],
                                        ["message_type", "header.message_type", "enum message_type · u1", []]]],
        ["station", "station", "station", [["shelf", "station.shelf", "shelf", [
            ["boxes[*]", "station.shelf.boxes[*]", "box", [  # an array is one branch name[*]
                ["box_status", "station.shelf.boxes[*].box_status", "enum status · u1", []],
                ["temperature", "station.shelf.boxes[*].temperature", "f4", []]]]]]]],
        ["device_name", "device_name", "str", []],
        ["tags[*]", "tags[*]", "u2", []],  # an array of numbers: one row with the type of its items
        ["is_heartbeat", "is_heartbeat", "computed", []],
    ]
    # one protocol: its fields at the top; the keys say the protocol
    assert got["one"] == [["demo|header", "header", []], ["demo|header.version", "version", ["demo|header"]]]
    # several (a shared port): a branch for each protocol, never a match itself
    assert got["two"] == [["meter|", "", []], ["meter|header", "header", ["meter|"]]]
    assert got["found"] == ["meter|station.shelf.boxes[*].box_status"]
    assert got["open"] == ["meter|", "meter|station", "meter|station.shelf", "meter|station.shelf.boxes[*]"]
    assert got["last"] == "status|"  # a protocol without fields keeps its branch
    assert got["missing"] == [["a", "a", "", [["b[*]", "a.b[*]", "", [["c", "a.b[*].c", "u1", []]]]]]]  # parents made, a path twice: the first
    assert got["titles"] == ["Protocol structure · demo", "Protocol structure · meter, status"]


@needs_jsc
def test_the_type_text_is_the_one_of_the_bytes_view() -> None:
    """One type text in the UI: the structure's equals the Bytes card's (schemaTypes in src/bytes.js)."""
    bytes_js = (VSCODE / "src" / "bytes.js").read_text(encoding="utf-8")
    start = bytes_js.index("function schemaTypes(fields) {")
    schema_types = bytes_js[start:bytes_js.index("\n}\n", start) + 2]
    got = _session(f"""(() => {{ {schema_types}
      const fields = {json.dumps(SCHEMA)}, theirs = schemaTypes(fields);
      return fields.map(f => [m.schemaTypeText(f), (theirs[f.path] || [""])[0]]); }})()""")
    assert all(ours == theirs for ours, theirs in got), got


@needs_jsc
def test_the_protocols_of_a_session_and_the_counter() -> None:
    got = _session("""({
      protocols: [
        m.protocolsOf({ protocol: "demo" }, "demo@5005/20261201-140407"),
        m.protocolsOf(null, "meter@5005/20261201-140407"),
        m.protocolsOf({ protocols: ["meter", "status"], protocol: "meter" }, "meter@5005/x"),
        m.protocolsOf({ protocol: null, unmatched_port: 5005 }, "port-5005-unmatched/20261201-140407"),
        m.protocolsOf(null, "port-5005-unmatched/20261201-140407"),
        m.protocolsOf(null, ""),
      ],
      steps: [m.findStep(0, 3, 1), m.findStep(2, 3, 1), m.findStep(0, 3, -1), m.findStep(1, 3, -1), m.findStep(0, 0, 1)],
      counts: [m.findCountText(2, 60, true), m.findCountText(0, 0, true), m.findCountText(0, 0, false), m.findCountText(1199, 1500, true)],
    })""")
    assert got["protocols"] == [["demo"], ["meter"], ["meter", "status"], [], [], []]  # an unmatched session: no structure
    assert got["steps"] == [1, 0, 2, 0, 0]  # both ends wrap
    assert got["counts"] == ["3 / 60", "No match", "", "1,200 / 1,500"]


def test_the_search_box_is_always_under_the_title_of_the_message_panel() -> None:
    tab = (VSCODE / "src" / "session.js").read_text(encoding="utf-8")
    html = tab[tab.index("function sessionHtml("):tab.index("function uiIconInline(")]
    assert html.index('id="msgTitle"') < html.index("${FIND_BOX}</div>") < html.index('<div class="msg" id="msg">')
    box = tab[tab.index("const FIND_BOX = `"):tab.index("/** The page of a session tab;")]
    for needle in ('<input id="find" type="text" placeholder="Find a field"', 'id="findCount" aria-live="polite"',
                   'data-a="findPrev" title="Previous (Shift+Enter)"', 'data-a="findNext" title="Next (Enter)"'):
        assert needle in box, needle
    # the browser harness has the same markup (vscode/test-harness/session.html)
    harness = (VSCODE / "test-harness" / "session.html").read_text(encoding="utf-8")
    assert '<input id="find"' in harness and 'id="findCount"' in harness and 'id="hitsTitle"' not in harness
    css = (VSCODE / "media" / "session.css").read_text(encoding="utf-8")
    assert ".sec { flex-wrap: wrap; }" in css and ".find { flex: 1 0 100%;" in css
    find_input = css[css.index(".find input {"):css.index("}", css.index(".find input {"))]
    for needle in ("background: color-mix(in srgb, var(--bg) 75%, var(--deep));", "border-radius: 4px;", "border: 1px solid var(--vscode-input-border"):
        assert needle in find_input, needle  # the send form's darker well
    assert ".find input:focus { outline: 1px solid var(--acc);" in css
    assert "var(--vscode-editor-findMatchHighlightBackground, #ea5c0055)" in css and "var(--vscode-editor-findMatchBackground, #9e6a03)" in css


def test_the_page_finds_only_when_the_tree_or_the_words_change() -> None:
    update = PAGE[PAGE.index("function findUpdate(source, makeRows) {"):PAGE.index("function findOpen(")]
    assert "if (!fresh && F.foundFor === F.wordsKey) return;" in update  # a draw of the same tree: nothing found again
    assert "if (fresh) { F.source = source; F.rows = makeRows(); }" in update
    draw = PAGE[PAGE.index("function drawMessageNow() {"):PAGE.index("function branchHas(")]
    assert "findUpdate(answer, () => messageRows(fields));" in draw and draw.index("msgPut(blocks,") < draw.index("findDraw();")  # D-55: in place
    # the box is never drawn again (its text and caret stay); its keys: Enter, Shift+Enter, Esc
    keys = PAGE[PAGE.index('findBox.addEventListener("keydown"'):PAGE.index("// the divider between the list")]
    assert 'if (event.key === "Enter") { event.preventDefault(); findGo(event.shiftKey ? -1 : 1); }' in keys
    assert "event.preventDefault(); event.stopPropagation();" in keys  # Esc: never the tab's (a filter)
    assert 'if (findBox.value) { findBox.value = ""; findSet(""); } else $("list").focus();' in keys
    assert 'findBox.addEventListener("input", () => findSet(findBox.value));' in PAGE
    assert PAGE.count('$("find")') == 1 and "findBox.outerHTML" not in PAGE and 'id="find"' not in PAGE
    # the tab's one-key shortcuts do not work while the focus is in the box (an input)
    keydown = PAGE[PAGE.index('document.addEventListener("keydown"'):]
    assert keydown.index('el.tagName === "INPUT"') < keydown.index('=== "ArrowDown"')
    # while searching, a branch's state is kept apart: the user's own come back when the box is emptied
    assert '(F.words.length ? F.toggled : S.toggled)[p] = !cur; drawMessage();' in PAGE
    assert '(F.words.length ? F.toggled : S.structToggled)[p] = !cur; drawStructure();' in PAGE
    assert "F.words = words; F.wordsKey = key; F.at = null; F.toggled = {};" in PAGE


def test_with_no_message_the_panel_shows_the_structure() -> None:
    show = PAGE[PAGE.index("async function showMessage(n) {"):PAGE.index("let answer;", PAGE.index("async function showMessage(n) {"))]
    assert "showStructure(my);" in show and "No message selected." not in show
    structure = PAGE[PAGE.index("async function showStructure(my) {"):PAGE.index("function drawStructure() {")]
    assert 'const note = S.count ? "No message selected." : "No message yet.", protocols = protocolsOf(S.info, S.path);' in structure
    assert "if (!protocols.length) return;" in structure  # port-N-unmatched: the note alone
    assert "if (my !== messageNo) return;" in structure  # a message meanwhile wins
    assert 'call("schema", { protocol })' in PAGE  # the control API's /api/schema, through the extension
    # a session that has no message yet (a new one, after r) shows it from its first look
    assert "if (S.sel < 0 && !S.noMessage) showMessage(-1);" in PAGE
    # its rows have the menu of a field, with the [*] path and noMessage; a branch also `branch` (D-53 point 3)
    rows = PAGE[PAGE.index("function structureHtml(nodes, protocol, depth, level) {"):PAGE.index("function findUpdate(")]
    assert 'menuContext("field", { session: S.path, field: node.path, noMessage: true, ...(branch ? { branch: true } : {}) })' in rows
    assert 'data-vscode-context="${ctx}"' in rows
    # e and c open and close the structure too
    branches = PAGE[PAGE.index("function allBranches(open) {"):PAGE.index("function command(name, arg) {")]
    assert "if (!S.message) {" in branches and "drawStructure(); return;" in branches
