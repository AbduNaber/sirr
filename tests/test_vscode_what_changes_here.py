"""What changes here (docs/DECISIONS.md, D-53 point 3): the menu of a field in the session tab's
message panel (and of a row of the protocol's structure when the session has no message) opens
SIRR Field in What changes with the field's path in its filter box; a path with [*] turns
Group [*] on. In the filter, [*] agrees with every index and [N] with item N and its grouped row.

As tests/test_vscode_extension.py: the manifest, the sources, and the pure functions in
macOS's JavaScriptCore shell (skipped without it)."""
from __future__ import annotations

import json
import subprocess
from pathlib import Path
from typing import Any

import pytest

VSCODE = Path(__file__).resolve().parent.parent / "vscode"
JSC = Path("/System/Library/Frameworks/JavaScriptCore.framework/Versions/A/Helpers/jsc")
FIELD_MENU = "webviewId == 'sirr.session' && webviewSection == 'field'"


def _manifest() -> dict:
    return json.loads((VSCODE / "package.json").read_text(encoding="utf-8"))["contributes"]


def _run_jsc(script: str) -> Any:
    result = subprocess.run([str(JSC), "-e", script], capture_output=True, text=True, timeout=30)
    assert result.returncode == 0, result.stderr or result.stdout
    return json.loads(result.stdout.strip().splitlines()[-1])


def _when(when: str, facts: dict[str, Any]) -> bool:
    """A when clause of webview/context: terms joined by &&, each `key == 'value'`, a bare key
    (true when the context has it true) or `!key` (true when it has not)."""
    for term in (t.strip() for t in when.split("&&")):
        if "==" in term:
            key, value = (x.strip() for x in term.split("=="))
            if facts.get(key) != value.strip("'"):
                return False
        elif term.startswith("!"):
            if facts.get(term[1:]):
                return False
        elif not facts.get(term):
            return False
    return True


def _menu(facts: dict[str, Any]) -> list[str]:
    """The items of the webview menu for a context, in VS Code's order (group, then @order)."""
    rows = [m for m in _manifest()["menus"]["webview/context"] if _when(m["when"], facts)]

    def order(m: dict) -> tuple[str, int]:
        group, _, at = m.get("group", "").partition("@")
        return group, int(at or 0)
    return [m["command"] for m in sorted(rows, key=order)]


class TestManifest:
    def test_the_command_is_contributed_and_not_in_the_palette(self) -> None:
        manifest = _manifest()
        rows = [c for c in manifest["commands"] if c["command"] == "sirr.session.whatChangesHere"]
        assert rows == [{"command": "sirr.session.whatChangesHere", "title": "What changes here", "category": "SIRR"}]
        palette = [m for m in manifest["menus"]["commandPalette"] if m["command"] == "sirr.session.whatChangesHere"]
        assert palette == [{"command": "sirr.session.whatChangesHere", "when": "false"}]

    def test_it_follows_chart_this_field_in_the_same_group(self) -> None:
        menu = _manifest()["menus"]["webview/context"]
        chart = next(m for m in menu if m["command"] == "sirr.session.chartThisField")
        here = next(m for m in menu if m["command"] == "sirr.session.whatChangesHere")
        # Watch before them (tests/test_vscode_watch.py)
        assert chart == {"command": "sirr.session.chartThisField", "when": FIELD_MENU, "group": "1_field@2"}
        assert here == {"command": "sirr.session.whatChangesHere", "when": FIELD_MENU, "group": "1_field@3"}
        items = _menu({"webviewId": "sirr.session", "webviewSection": "field"})
        assert items[items.index("sirr.session.chartThisField") + 1] == "sirr.session.whatChangesHere"

    def test_the_field_menu_with_a_message(self) -> None:
        assert _menu({"webviewId": "sirr.session", "webviewSection": "field"}) == [
            "sirr.session.watch", "sirr.session.chartThisField", "sirr.session.whatChangesHere", "sirr.session.changesAsAnomalies",
            "sirr.session.showOnlyValue", "sirr.session.nextChange", "sirr.session.previousChange",
            "sirr.session.addRule", "sirr.session.copyValue", "sirr.session.copyPath"]

    def test_the_structure_menu_without_a_message(self) -> None:
        # the rows of the protocol's structure (D-53 point 1) carry noMessage: only what works
        # without a message (a chart and a rule take a [*] path)
        assert _menu({"webviewId": "sirr.session", "webviewSection": "field", "noMessage": True}) == [
            "sirr.session.watch", "sirr.session.chartThisField", "sirr.session.whatChangesHere", "sirr.session.addRule", "sirr.session.copyPath"]
        menu = _manifest()["menus"]["webview/context"]
        need = {m["command"] for m in menu if m["when"].startswith(FIELD_MENU) and "&& !noMessage" in m["when"]}
        assert need == {"sirr.session.changesAsAnomalies", "sirr.session.showOnlyValue", "sirr.session.nextChange",
                        "sirr.session.previousChange", "sirr.session.copyValue"}

    def test_the_menu_of_a_branch(self) -> None:
        # a structure or an array in a message (D-53 point 3): the menu of a field less what needs
        # a value (Show only messages with this value, Copy value) and a rule (a rule cannot be
        # applied to a structure); a chart, its changes and ] [ work on a structure's path
        assert _menu({"webviewId": "sirr.session", "webviewSection": "field", "branch": True}) == [
            "sirr.session.watch", "sirr.session.chartThisField", "sirr.session.whatChangesHere", "sirr.session.changesAsAnomalies",
            "sirr.session.nextChange", "sirr.session.previousChange", "sirr.session.copyPath"]
        # a branch of the structure with no message
        assert _menu({"webviewId": "sirr.session", "webviewSection": "field", "branch": True, "noMessage": True}) == [
            "sirr.session.watch", "sirr.session.chartThisField", "sirr.session.whatChangesHere", "sirr.session.copyPath"]
        menu = _manifest()["menus"]["webview/context"]
        leaf_only = {m["command"] for m in menu if m["when"].startswith(FIELD_MENU) and "&& !branch" in m["when"]}
        assert leaf_only == {"sirr.session.showOnlyValue", "sirr.session.copyValue", "sirr.session.addRule"}

    def test_other_places_do_not_get_it(self) -> None:
        for webview, section in (("sirr.field", "change"), ("sirr.field", "point"), ("sirr.together", "field"),
                                 ("sirr.session", "row")):
            assert "sirr.session.whatChangesHere" not in _menu({"webviewId": webview, "webviewSection": section})


class TestSources:
    def test_the_extension_registers_it_on_the_field_view(self) -> None:
        source = (VSCODE / "src" / "field.js").read_text(encoding="utf-8")
        assert 'registerCommand("sirr.session.whatChangesHere", ctx => field.whatChangesHere(ctx))' in source
        here = source[source.index("  async whatChangesHere(ctx) {"):source.index("  /** Changes as anomalies (d)")]
        assert 'this.mode = "wc"' in here and 'group: field.includes("[*]")' in here
        assert "return this.whatChanges();" in here  # no context (or no such tab): What changes of the active tab

    def test_branch_rows_carry_the_menu_context(self) -> None:
        # D-53 point 3: a branch of the message tree has the context of a field (no value) and
        # `branch`; the structure's branches too (with noMessage)
        page = (VSCODE / "media" / "session.js").read_text(encoding="utf-8")
        tree = page[page.index("  function tree(value, path, depth, prev, warned, add) {"):]
        branch = tree[:tree.index("continue;")]
        assert 'menuContext("field", { session: S.path, field: p, n: S.messageFor, branch: true })' in branch
        assert 'data-branch="${esc(p)}" data-vscode-context="${ctx}"' in branch and "value:" not in branch
        structure = page[page.index("  function structureHtml("):page.index("  function findUpdate(")]
        assert 'menuContext("field", { session: S.path, field: node.path, noMessage: true, ...(branch ? { branch: true } : {}) })' in structure

    def test_the_page_takes_the_path_and_group(self) -> None:
        page = (VSCODE / "media" / "field.js").read_text(encoding="utf-8")
        assert "if (m.wcFind !== undefined) F.wcFind = String(m.wcFind);" in page
        assert "if (m.wcGroup && !F.wcGroup) { F.wcGroup = true; F.wc = null; vscode.setState(" in page
        draw = page[page.index("  function drawWhatChanges() {"):page.index("  document.addEventListener(\"click\"")]
        assert "const agrees = wcFilter(F.wcFind);" in draw and "wc.fields.filter(f => agrees(f.path))" in draw
        assert "toLowerCase().includes" not in draw


# src/field.js in jsc, with stubs for `vscode` and `./formPanel`: what the view is sent.
FIELD_VIEW = """
const module = { exports: {} };
const posted = [];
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
const field = new FieldView({ subscriptions: [], extensionUri: {} }, {}, sessions);
field.view = { webview: { postMessage: m => posted.push(m) }, show() {}, visible: true };
const shows = () => posted.filter(m => m.type === "show").map(m => [m.path, m.view, m.wcFind === undefined ? null : m.wcFind, m.wcGroup === undefined ? null : m.wcGroup]);
const out = {};
(async () => {
  // a page not yet ready: the path waits for its "ready"
  await field.whatChangesHere({ session: tab.path, field: "x.boxes[*].box_status", noMessage: true });
  out.before = shows(); posted.length = 0;
  await field.onMessage({ type: "ready" });
  out.ready = shows(); posted.length = 0;
  field.push(true);  // given once
  out.again = shows(); posted.length = 0;
  // a ready page: at once; a path without [*] does not touch Group [*]
  await field.whatChangesHere({ session: tab.path, field: "header.sequence" });
  out.plain = shows(); posted.length = 0;
  await field.whatChangesHere({ session: tab.path, field: "boxes[3].box_status" });
  out.index = shows(); posted.length = 0;
  // without a context, or another tab: What changes of the active tab, the box as it was
  await field.whatChangesHere(undefined);
  await field.whatChangesHere({ session: "gone@1/x", field: "a" });
  out.none = shows();
  out.mode = field.mode;
})();
drainMicrotasks();
print(JSON.stringify(out));
"""


@pytest.mark.skipif(not JSC.exists(), reason="needs JavaScriptCore's jsc (macOS)")
def test_the_field_view_is_sent_the_path() -> None:
    got = _run_jsc(FIELD_VIEW)
    path = "meter@5005/s1"
    assert got["before"] == [[path, "wc", None, None]]
    assert got["ready"] == [[path, "wc", "x.boxes[*].box_status", True]]
    assert got["again"] == [[path, "wc", None, None]]
    assert got["plain"] == [[path, "wc", "header.sequence", None]]
    assert got["index"] == [[path, "wc", "boxes[3].box_status", None]]
    assert got["none"] == [[path, "wc", None, None], [path, "wc", None, None]]
    assert got["mode"] == "wc"


FILTER_CASES = [  # (filter text, path, agrees)
    ("", "anything.at[2].all", True),
    ("lev", "tank.Level", True),
    ("LEV main", "tank.main.level", True),
    ("lev main", "tank.level", False),
    ("boxes[*].box_status", "x.y.boxes[3].box_status", True),
    ("boxes[*].box_status", "x.y.boxes[*].box_status", True),
    ("boxes[*].box_status", "x.y.boxes[3].other", False),
    ("boxes[*].box_status", "x.y.boxes.box_status", False),
    ("boxes[3].box_status", "x.y.boxes[3].box_status", True),
    ("boxes[3].box_status", "x.y.boxes[*].box_status", True),
    ("boxes[3].box_status", "x.y.boxes[4].box_status", False),
    ("boxes[3].box_status", "x.y.boxes[30].box_status", False),
    ("boxes[3].box_status", "x.y.boxes[13].box_status", False),
    ("a[*].b[2].c", "a[7].b[2].c", True),
    ("a[*].b[2].c", "a[*].b[*].c", True),
    ("a[*].b[2].c", "a[7].b[1].c", False),
    ("[*]", "samples[0].value", True),
    ("[*]", "header.sequence", False),
    ("BOXES[*].Box_Status", "x.boxes[5].box_status", True),
    ("s[1", "s[12].v", True),  # an unfinished index is a plain part of the path, as before
    ("a.b(c)+", "a.b(c)+d", True),  # other characters are taken as they are
    ("a.b", "aXb", False),
    ("  status   mode ", "status.mode", True),
]


@pytest.mark.skipif(not JSC.exists(), reason="needs JavaScriptCore's jsc (macOS)")
def test_the_what_changes_filter() -> None:
    page = (VSCODE / "media" / "field.js").read_text(encoding="utf-8")
    cases = json.dumps([[text, path] for text, path, _ in FILTER_CASES])
    script = ("const module = { exports: {} };\n(function () {\n" + page + "\n})();\nconst F = module.exports;\n"
              f"print(JSON.stringify({cases}.map(([text, path]) => F.wcFilter(text)(path))));")
    got = _run_jsc(script)
    assert got == [agrees for _, _, agrees in FILTER_CASES], [
        (text, path) for (text, path, agrees), had in zip(FILTER_CASES, got, strict=True) if agrees != had]


# D-53 point 5: a grouped [*] row of What changes opens on its items that changed --------------

@pytest.mark.skipif(not JSC.exists(), reason="needs JavaScriptCore's jsc (macOS)")
def test_the_rows_of_what_changes_with_open_groups() -> None:
    page = (VSCODE / "media" / "field.js").read_text(encoding="utf-8")
    fields = [
        {"path": "m[*].status", "changes": 5, "members": 60, "first": 1, "last": 9,
         "items": [{"path": "m[7].status", "changes": 4, "first": 1, "last": 9},
                   {"path": "m[2].status", "changes": 1, "first": 3, "last": 3}]},
        {"path": "m[*].id", "changes": 0, "members": 60, "first": None, "last": None, "items": []},
        {"path": "t[*]", "changes": 2, "members": 2, "first": 1, "last": 2,
         "items": [{"path": "t[0]", "changes": 1, "first": 1, "last": 1}, {"path": "t[1]", "changes": 1, "first": 2, "last": 2}]},
        {"path": "header.seq", "changes": 9, "members": 1, "first": 1, "last": 9},
    ]
    script = ("const module = { exports: {} };\n(function () {\n" + page + "\n})();\nconst F = module.exports;\n"
              f"const fields = {json.dumps(fields)};\n" + """
const show = rows => rows.map(r => r.kind === "never" ? ["never", r.never, r.group] : [r.kind, r.field.path, r.kind === "item" ? r.group : r.toggle]);
print(JSON.stringify({
  closed: show(F.wcRows(fields, {})),
  open: show(F.wcRows(fields, {"m[*].status": true, "m[*].id": true, "t[*]": true, "header.seq": true})),
  // a filter that hides the group row hides its items: they come only under it
  filtered: show(F.wcRows(fields.filter(f => F.wcFilter("t[1]")(f.path)), {"m[*].status": true, "t[*]": true})),
}));
""")
    got = _run_jsc(script)
    assert got["closed"] == [["field", "m[*].status", False], ["field", "m[*].id", False], ["field", "t[*]", False],
                             ["field", "header.seq", None]]
    assert got["open"] == [
        ["field", "m[*].status", True], ["item", "m[7].status", "m[*].status"], ["item", "m[2].status", "m[*].status"],
        ["never", 58, "m[*].status"],
        ["field", "m[*].id", True], ["never", 60, "m[*].id"],
        ["field", "t[*]", True], ["item", "t[0]", "t[*]"], ["item", "t[1]", "t[*]"],  # every item changed: no "never" row
        ["field", "header.seq", None]]  # not a group: never opens
    assert got["filtered"] == [["field", "t[*]", True], ["item", "t[0]", "t[*]"], ["item", "t[1]", "t[*]"]]


def test_the_open_groups_in_the_page() -> None:
    page = (VSCODE / "media" / "field.js").read_text(encoding="utf-8")
    # kept in the webview state by path, so that a redraw and the live updates keep them
    assert "wcOpen: { ...((vscode.getState() || {}).wcOpen || {}) }" in page
    assert 'else if (act === "wcOpen") {' in page and "vscode.setState({ ...(vscode.getState() || {}), wcOpen: F.wcOpen });" in page
    draw = page[page.index("  function drawWhatChanges() {"):page.index("  document.addEventListener(\"click\"")]
    assert "wcRows(fields, F.wcOpen).map(row)" in draw
    # an item row: the same click (its chart) and the same menu as a row
    assert 'data-a="field" data-v="${esc(f.path)}" data-vscode-context="${esc(menuContext("change", { session: F.path, field: f.path }))}"' in draw
    assert "never changed" in draw and 'data-a="wcOpen"' in draw
    # no request when a row opens: the items come with /api/changes
    opened = page[page.index('else if (act === "wcOpen") {'):page.index('else if (act === "field")')]
    assert "call(" not in opened and "load()" not in opened
    css = (VSCODE / "media" / "field.css").read_text(encoding="utf-8")
    assert ".wc tbody td.item { padding-left: 38px; }" in css
