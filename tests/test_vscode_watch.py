"""Watch (docs/DECISIONS.md D-53, "Watch"): an item of the
session tab's field menu, first in its group. On one field (a leaf whose path has no [*]) SIRR Field
opens the field's chart, as Chart this field; on a structure or a [*] path it opens the list of the
fields under that path that changed, grouped by the structure each belongs to, and a click opens a
field's chart, whose header has "← Watch: PATH" back to the list as it was left.

As tests/test_vscode_what_changes_here.py: the manifest, the sources, and the pure functions and
src/field.js (with a stubbed `vscode`) in macOS's JavaScriptCore shell (skipped without it)."""
from __future__ import annotations

import json
import subprocess
from pathlib import Path
from typing import Any

import pytest

VSCODE = Path(__file__).resolve().parent.parent / "vscode"
JSC = Path("/System/Library/Frameworks/JavaScriptCore.framework/Versions/A/Helpers/jsc")
FIELD_MENU = "webviewId == 'sirr.session' && webviewSection == 'field'"
needs_jsc = pytest.mark.skipif(not JSC.exists(), reason="needs JavaScriptCore's jsc (macOS)")


def _manifest() -> dict:
    return json.loads((VSCODE / "package.json").read_text(encoding="utf-8"))["contributes"]


def _run_jsc(script: str) -> Any:
    result = subprocess.run([str(JSC), "-e", script], capture_output=True, text=True, timeout=30)
    assert result.returncode == 0, result.stderr or result.stdout
    return json.loads(result.stdout.strip().splitlines()[-1])


def _when(when: str, facts: dict[str, Any]) -> bool:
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
    rows = [m for m in _manifest()["menus"]["webview/context"] if _when(m["when"], facts)]

    def order(m: dict) -> tuple[str, int]:
        group, _, at = m.get("group", "").partition("@")
        return group, int(at or 0)
    return [m["command"] for m in sorted(rows, key=order)]


def _page() -> str:
    return (VSCODE / "media" / "field.js").read_text(encoding="utf-8")


# The manifest --------------------------------------------------------------------------------

class TestManifest:
    def test_the_command_is_contributed_and_not_in_the_palette(self) -> None:
        manifest = _manifest()
        assert [c for c in manifest["commands"] if c["command"] == "sirr.session.watch"] == [
            {"command": "sirr.session.watch", "title": "Watch", "category": "SIRR"}]
        assert [m for m in manifest["menus"]["commandPalette"] if m["command"] == "sirr.session.watch"] == [
            {"command": "sirr.session.watch", "when": "false"}]

    def test_it_is_first_in_the_field_group(self) -> None:
        menu = _manifest()["menus"]["webview/context"]
        rows = {m["command"]: m for m in menu if m["command"] in (
            "sirr.session.watch", "sirr.session.chartThisField", "sirr.session.whatChangesHere")}
        assert rows["sirr.session.watch"] == {"command": "sirr.session.watch", "when": FIELD_MENU, "group": "1_field@1"}
        assert rows["sirr.session.chartThisField"]["group"] == "1_field@2"
        assert rows["sirr.session.whatChangesHere"]["group"] == "1_field@3"
        # the group's numbers are not used twice
        groups = [m["group"] for m in menu if m["when"].startswith(FIELD_MENU) and m.get("group", "").startswith("1_field@")]
        assert len(groups) == len(set(groups))

    @pytest.mark.parametrize("facts", [{}, {"branch": True}, {"noMessage": True}, {"branch": True, "noMessage": True}],
                             ids=["leaf", "branch", "structure leaf", "structure branch"])
    def test_every_field_menu_starts_with_watch_chart_what_changes(self, facts: dict[str, Any]) -> None:
        items = _menu({"webviewId": "sirr.session", "webviewSection": "field", **facts})
        assert items[:3] == ["sirr.session.watch", "sirr.session.chartThisField", "sirr.session.whatChangesHere"]

    def test_other_places_do_not_get_it(self) -> None:
        for webview, section in (("sirr.field", "change"), ("sirr.field", "point"), ("sirr.together", "field"),
                                 ("sirr.session", "row")):
            assert "sirr.session.watch" not in _menu({"webviewId": webview, "webviewSection": section})


# The sources -----------------------------------------------------------------------------------

class TestSources:
    def test_the_extension_registers_it_on_the_field_view(self) -> None:
        source = (VSCODE / "src" / "field.js").read_text(encoding="utf-8")
        assert 'registerCommand("sirr.session.watch", ctx => field.watch(ctx))' in source

    def test_the_page_draws_the_list_from_one_request(self) -> None:
        page = _page()
        load = page[page.index("  async function load() {"):page.index("  function renumberedBy(")]
        watch = load[load.index('} else if (F.view === "watch" && F.watch) {'):load.index("} else if (F.field) {")]
        assert watch.count("call(") == 1 and 'call("changes", whatChangesQuery(F.path, true))' in watch
        draw = page[page.index("  function drawWatch() {"):page.index("  document.addEventListener(\"click\"")]
        assert "watchList(data, F.watch, ui.open, ui.items)" in draw
        assert "No message yet: nothing changed so far." in draw
        assert 'never changed</td></tr>` : ""}' in draw  # the row of the fields never changed only when N > 0
        assert "main.scrollTop = ui.scroll || 0;" in draw  # the list as it was left
        # no value of the selected message: the list does not need it
        assert "selN" not in draw and "selTs" not in draw and "/api/message" not in draw

    def test_the_header_and_the_back_button(self) -> None:
        page = _page()
        bar = page[page.index("  function draw() {"):page.index("  function color(name)")]
        # the switch gets Watch only while a Watch path exists
        assert '${F.watch ? `<button data-a="view" data-v="watch"' in bar
        assert "Watch: ${esc(F.watch)}</span>" in bar
        # ← only on a chart opened from the list (the extension sends `back` then only)
        assert 'F.view === "chart" && F.field && F.back ? `<button class="back" data-a="back"' in bar
        click = page[page.index("  document.addEventListener(\"click\""):]
        assert 'vscode.postMessage({ type: "choose", path: F.path, field: v, from: "watch" })' in click
        assert 'else if (act === "back") { F.view = "watch"; vscode.postMessage({ type: "view", view: "watch" }); draw(); load(); }' in click
        # the groups opened or closed, the [*] fields opened and the scroll place kept by Watch path
        assert "watchUi: { ...((vscode.getState() || {}).watch || {}) }" in page
        assert "vscode.setState({ ...(vscode.getState() || {}), watch: F.watchUi })" in page
        # a group opens or closes with no request (the list comes with /api/changes)
        group = click[click.index('else if (act === "watchGroup")'):click.index('else if (act === "back")')]
        assert "call(" not in group and "load()" not in group

    def test_styles_come_from_the_theme(self) -> None:
        css = (VSCODE / "media" / "field.css").read_text(encoding="utf-8")
        watch = css[css.index(".wtitle {"):]
        assert "#" not in watch  # no colour of its own


# src/field.js in jsc, with stubs for `vscode` and `./formPanel` ------------------------------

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
const { FieldView, watchOpens } = module.exports;
const tab = { path: "meter@5005/s1", panel: { reveal() {} } }, other = { path: "meter@5005/s2", panel: { reveal() {} } };
const selected = [];
const sessions = { stateListeners: [], fieldListeners: [], deltaAgainListeners: [], deltaListeners: [],
                   tabs: new Map([[tab.path, tab], [other.path, other]]), current: () => tab,
                   selectField(path, field) { selected.push([path, field]); }, selectedField: () => null };
const field = new FieldView({ subscriptions: [], extensionUri: {} }, {}, sessions);
field.view = { webview: { postMessage: m => posted.push(m) }, show() {}, visible: true };
field.ready = true;
const shows = () => { const got = posted.filter(m => m.type === "show").map(m => [m.path, m.view, m.field, m.watch, m.back]); posted.length = 0; return got; };
const out = {};
(async () => {
  out.opens = [["header.sequence", false], ["samples[3].value", false], ["samples[*].value", false], ["header", true],
               ["samples[*]", true], ["samples", true]].map(([f, b]) => watchOpens(f, b));
  // one field: its chart, as Chart this field (the tab's selected field), no ← and no Watch path
  await field.watch({ session: tab.path, field: "header.sequence", value: "7", n: 3 });
  out.leaf = shows(); out.leafSelected = selected.slice();
  // a structure: the Watch list; a [*] leaf of the structure with no message too
  await field.watch({ session: tab.path, field: "header", branch: true, n: 3 });
  out.branch = shows(); out.description = field.view.description;
  await field.watch({ session: tab.path, field: "samples[*].value", noMessage: true });
  out.star = shows();
  // a field chosen in the list: its chart with ← back to that list
  await field.onMessage({ type: "choose", path: tab.path, field: "samples[4].value", from: "watch" });
  out.fromList = shows();
  // the switch back to the list and the chart again: ← stays on that chart
  await field.onMessage({ type: "view", view: "watch" }); out.modeWatch = field.mode;
  await field.onMessage({ type: "view", view: "chart" }); field.push(true);
  out.again = shows();
  // the chart opened another way: no ←
  await field.onMessage({ type: "choose", path: tab.path, field: "samples[1].value" });
  out.otherWay = shows();
  await field.onMessage({ type: "choose", path: tab.path, field: "samples[2].value", from: "watch" }); shows();
  sessions.fieldListeners.forEach(l => l(tab.path, "header.sequence", true));  // Chart this field, f, ∿
  for (let i = 0; i < 5; i++) await null;
  out.explicit = shows();
  // a new Watch path: a chart opened from the old list has no ← to it
  await field.onMessage({ type: "choose", path: tab.path, field: "samples[2].value", from: "watch" }); shows();
  await field.watch({ session: tab.path, field: "samples", branch: true }); shows();
  await field.onMessage({ type: "view", view: "chart" }); field.push(true);
  out.oldBack = shows();
  // another session tab, nothing watched there: no Watch path, never the Watch mode
  field.mode = "watch"; field.onSession(other.path, { ts: [], sel: -1 });
  out.otherTab = shows(); out.otherMode = field.mode;
  await field.onMessage({ type: "view", view: "watch" }); out.otherView = field.mode;
  // the path watched is kept per tab
  field.onSession(tab.path, { ts: [], sel: -1 });
  out.back = shows();
  // without a context, or another tab: nothing
  await field.watch(undefined); await field.watch({ session: "gone@1/x", field: "a", branch: true });
  out.none = shows();
})();
drainMicrotasks();
print(JSON.stringify(out));
"""


@needs_jsc
def test_the_command_flow() -> None:
    got = _run_jsc(FIELD_VIEW)
    path = "meter@5005/s1"
    assert got["opens"] == ["chart", "chart", "watch", "watch", "watch", "watch"]
    assert got["leaf"] == [[path, "chart", "header.sequence", None, None]]
    assert got["leafSelected"] == [[path, "header.sequence"]]
    assert got["branch"] == [[path, "watch", "header.sequence", "header", None]]
    assert got["description"] == "Watch: header"
    assert got["star"] == [[path, "watch", "header.sequence", "samples[*].value", None]]
    assert got["fromList"] == [[path, "chart", "samples[4].value", "samples[*].value", "samples[*].value"]]
    assert got["modeWatch"] == "watch"
    assert got["again"] == [[path, "chart", "samples[4].value", "samples[*].value", "samples[*].value"]]
    assert got["otherWay"] == [[path, "chart", "samples[1].value", "samples[*].value", None]]
    assert got["explicit"] == [[path, "chart", "header.sequence", "samples[*].value", None]]
    assert got["oldBack"] == [[path, "chart", "samples[2].value", "samples", None]]
    assert got["otherTab"] == [["meter@5005/s2", "chart", None, None, None]] and got["otherMode"] == "chart"
    assert got["otherView"] == "chart"
    assert got["back"] == [[path, "chart", "samples[2].value", "samples", None]]
    assert got["none"] == []


# The list (pure) ---------------------------------------------------------------------------------

CHANGES = {"decoded": 100, "group": True, "fields": [
    {"path": "header.sequence", "changes": 99, "members": 1},
    {"path": "header.id", "changes": 0, "members": 1},
    {"path": "station.shelf.id", "changes": 0, "members": 1},
    {"path": "station.shelf.boxes[*].box_status", "changes": 40, "members": 60,
     "items": [{"path": "station.shelf.boxes[37].box_status", "changes": 30},
               {"path": "station.shelf.boxes[2].box_status", "changes": 12}]},
    {"path": "station.shelf.boxes[*].temperature", "changes": 90, "members": 60,
     "items": [{"path": f"station.shelf.boxes[{i}].temperature", "changes": 3} for i in range(60)]},
    {"path": "station.shelf.boxes[*].weight", "changes": 6, "members": 60,
     "items": [{"path": "station.shelf.boxes[5].weight", "changes": 6}]},
    {"path": "station.shelf.boxes[*].label", "changes": 0, "members": 60, "items": []},
    {"path": "station.shelf.boxes[*].slot.x", "changes": 18, "members": 60,
     "items": [{"path": "station.shelf.boxes[1].slot.x", "changes": 18}]},
    {"path": "station.shelf.boxes[*].slot.y", "changes": 18, "members": 60,
     "items": [{"path": "station.shelf.boxes[1].slot.y", "changes": 18}]},
    {"path": "station.shelfmarks", "changes": 5, "members": 1},  # not under station.shelf
    {"path": "crc", "changes": 100, "members": 1},
]}


def _list(watch: str, open_: dict | None = None, items: dict | None = None, changes: dict | None = None) -> Any:
    script = ("const module = { exports: {} };\n(function () {\n" + _page() + "\n})();\nconst F = module.exports;\n"
              f"const list = F.watchList({json.dumps(changes or CHANGES)}, {json.dumps(watch)}, {json.dumps(open_ or {})}, {json.dumps(items or {})});\n"
              "print(JSON.stringify({ fields: list.fields, never: list.never, rows: list.rows.map(r =>"
              " r.kind === 'group' ? ['group', r.path, r.changed, r.fields, r.changes, r.open]"
              " : r.kind === 'never' ? ['never', r.never, r.group]"
              " : [r.kind, r.field.path, r.name, r.field.changes, r.kind === 'field' ? r.toggle : r.group]) }));")
    return _run_jsc(script)


@needs_jsc
class TestTheList:
    def test_a_structure_grouped_by_the_structure_of_each_field(self) -> None:
        got = _list("station.shelf")
        assert got["rows"] == [
            # station.shelf itself: its one field never changed, so no group row
            ["group", "station.shelf.boxes[*]", 3, 4, 136, True],
            ["field", "station.shelf.boxes[*].temperature", "temperature", 90, False],  # the most changed first
            ["field", "station.shelf.boxes[*].box_status", "box_status", 40, False],
            ["field", "station.shelf.boxes[*].weight", "weight", 6, False],
            ["group", "station.shelf.boxes[*].slot", 2, 2, 36, True],
            ["field", "station.shelf.boxes[*].slot.x", "x", 18, False],  # a tie: by path
            ["field", "station.shelf.boxes[*].slot.y", "y", 18, False]]
        # 7 fields under the path; station.shelf.id and boxes[*].label never changed
        assert (got["fields"], got["never"]) == (7, 2)

    def test_a_group_closes_and_a_star_field_opens_on_its_items(self) -> None:
        got = _list("station.shelf", {"station.shelf.boxes[*].slot": False},
                    {"station.shelf.boxes[*].box_status": True})
        assert got["rows"] == [
            ["group", "station.shelf.boxes[*]", 3, 4, 136, True],
            ["field", "station.shelf.boxes[*].temperature", "temperature", 90, False],
            ["field", "station.shelf.boxes[*].box_status", "box_status", 40, True],
            # the items that changed as /api/changes lists them, named from the structure in
            ["item", "station.shelf.boxes[37].box_status", "boxes[37].box_status", 30, "station.shelf.boxes[*].box_status"],
            ["item", "station.shelf.boxes[2].box_status", "boxes[2].box_status", 12, "station.shelf.boxes[*].box_status"],
            ["never", 58, "station.shelf.boxes[*].box_status"],
            ["field", "station.shelf.boxes[*].weight", "weight", 6, False],
            ["group", "station.shelf.boxes[*].slot", 2, 2, 36, False]]  # closed: its fields not listed
        assert got["never"] == 2  # the count does not follow what is open

    def test_a_star_path_means_all_its_items_open_at_first(self) -> None:
        got = _list("station.shelf.boxes[*].box_status")
        assert got["rows"] == [
            ["group", "station.shelf.boxes[*]", 1, 1, 40, True],
            ["field", "station.shelf.boxes[*].box_status", "box_status", 40, True],
            ["item", "station.shelf.boxes[37].box_status", "boxes[37].box_status", 30, "station.shelf.boxes[*].box_status"],
            ["item", "station.shelf.boxes[2].box_status", "boxes[2].box_status", 12, "station.shelf.boxes[*].box_status"],
            ["never", 58, "station.shelf.boxes[*].box_status"]]
        assert (got["fields"], got["never"]) == (1, 0)
        closed = _list("station.shelf.boxes[*].box_status", None, {"station.shelf.boxes[*].box_status": False})
        assert closed["rows"][1] == ["field", "station.shelf.boxes[*].box_status", "box_status", 40, False]
        assert len(closed["rows"]) == 2
        # every item changed: no "never" row
        every = _list("station.shelf.boxes[*].temperature")
        assert every["rows"][-1][0] == "item" and len(every["rows"]) == 62

    def test_a_path_with_an_index_keeps_that_item(self) -> None:
        got = _list("station.shelf.boxes[37]")
        # the item 37 of each field (exact counts: one member each); slot.x and .y of 37 never changed
        assert got["rows"] == [
            ["group", "station.shelf.boxes[37]", 2, 4, 33, True],
            ["field", "station.shelf.boxes[37].box_status", "box_status", 30, None],
            ["field", "station.shelf.boxes[37].temperature", "temperature", 3, None]]
        assert (got["fields"], got["never"]) == (6, 4)
        one = _list("station.shelf.boxes[1]")
        assert [r[1] for r in one["rows"] if r[0] == "group"] == ["station.shelf.boxes[1]", "station.shelf.boxes[1].slot"]

    def test_names_and_the_top_level(self) -> None:
        got = _list("header")
        assert got["rows"] == [["group", "header", 1, 2, 99, True], ["field", "header.sequence", "sequence", 99, None]]
        assert got["never"] == 1
        # a name that only starts like the path is not under it
        assert all("shelfmarks" not in str(r) for r in _list("station.shelf")["rows"])
        scalar = {"decoded": 4, "fields": [{"path": "tags[*]", "changes": 3, "members": 4,
                                            "items": [{"path": "tags[1]", "changes": 3}]}]}
        got = _list("tags[*]", changes=scalar)
        assert got["rows"] == [["group", "", 1, 1, 3, True], ["field", "tags[*]", "tags[*]", 3, True],
                               ["item", "tags[1]", "tags[1]", 3, "tags[*]"], ["never", 3, "tags[*]"]]

    def test_nothing_changed_and_nothing_there(self) -> None:
        got = _list("station.shelf", changes={"decoded": 5, "fields": [{"path": "station.shelf.id", "changes": 0, "members": 1}]})
        assert got == {"fields": 1, "never": 1, "rows": []}
        assert _list("nowhere") == {"fields": 0, "never": 0, "rows": []}
        assert _list("station.shelf", changes={"decoded": 0, "fields": []}) == {"fields": 0, "never": 0, "rows": []}


@needs_jsc
def test_path_parts() -> None:
    script = ("const module = { exports: {} };\n(function () {\n" + _page() + "\n})();\nconst F = module.exports;\n"
              "print(JSON.stringify([F.pathTokens('a.b[3].c[*]'), F.joinTokens(F.pathTokens('a.b[3].c[*]')),"
              " F.joinTokens(F.pathTokens('t[*]')), F.parentPath('a.b[*].c'), F.parentPath('t[*]'),"
              " ['a.b', 'a.b.c', 'a.bc', 'a', 'a.b[2].c'].map(p => F.watchUnder('a.b', p)),"
              " ['m[3].s', 'm[*].s', 'm[4].s', 'm.s'].map(p => F.watchUnder('m[3]', p)),"
              " ['m[3].s', 'm[*].s', 'm'].map(p => F.watchUnder('m[*]', p))]));")
    assert _run_jsc(script) == [["a", "b", "[3]", "c", "[*]"], "a.b[3].c[*]", "t[*]", "a.b[*]", "",
                                [True, True, False, False, True], [True, True, False, False], [True, True, False]]
