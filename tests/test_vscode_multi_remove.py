"""Several rows in Protocols, Monitor, Send and Recordings (Shift and Ctrl+click)
and Delete (⌘⌫ on macOS).

The four trees have canSelectMany. A remove item of a row's menu takes the selection (VS Code
calls it with the clicked row and the selected rows): its rows of the same kind go together.
Delete removes the selected rows, each with its own remove action. Several rows get one modal
question (D-38: removing asks) that names them, grouped; one row gets the question of today.
helpers.js ``removalPlan`` and ``removalQuestion`` are pure and run in jsc; commands.js runs in
jsc with a fake control API."""
from __future__ import annotations

import json
import subprocess

import pytest

from test_send_tree import FAR, FAR2, _file, _tree
from test_vscode_extension import FORMS, JSC, PLACES, VSCODE, _jsc, _manifest, _place

HELPERS = (VSCODE / "src" / "helpers.js").read_text(encoding="utf-8")
COMMANDS = (VSCODE / "src" / "commands.js").read_text(encoding="utf-8")
TREES = ("protocols", "monitor", "send", "recordings")
REMOVES = {"sirr.deleteProtocol", "sirr.deleteSession", "sirr.removeLine", "sirr.removeSaved", "sirr.removePort",
           "sirr.removeFromPort", "sirr.removeTarget", "sirr.removeFromTarget"}

needs_jsc = pytest.mark.skipif(not JSC.exists(), reason="needs JavaScriptCore's jsc (macOS)")


# The manifest and extension.js -----------------------------------------------------------

def test_every_tree_selects_many_and_keeps_its_drag() -> None:
    extension = (VSCODE / "extension.js").read_text(encoding="utf-8")
    assert "const options = { treeDataProvider: view, canSelectMany: true };" in extension
    assert "view.tree = vscode.window.createTreeView(`sirr.${id}`, options);" in extension
    assert 'canSelectMany: id === "protocols"' not in extension
    views = extension[extension.index("const views = {"):extension.index("const refresh =")]
    assert all(f"{tree}: new " in views for tree in TREES)
    assert "protocols: new ProtocolsDragController()," in extension  # the drag of several protocols stays
    # a plain click still runs the row's command (TreeItem.command), untouched
    assert "if (options.command) this.command = options.command;" in (VSCODE / "src" / "views" / "base.js").read_text(encoding="utf-8")


def test_delete_and_cmd_backspace_in_each_tree() -> None:
    manifest = _manifest()["contributes"]
    keys = [k for k in manifest["keybindings"] if k["command"] == "sirr.removeSelected"]
    assert sorted(k["args"] for k in keys) == sorted(TREES)
    for k in keys:
        assert k["key"] == "delete" and k["mac"] == "cmd+backspace", k  # as VS Code's Explorer
        assert k["when"] == f"focusedView == sirr.{k['args']} && !inputFocus", k  # not while typing in a box
    titles = {row["command"]: row for row in manifest["commands"]}
    assert titles["sirr.removeSelected"]["title"] == "SIRR: Remove the selected rows…"
    hidden = {p["command"] for p in manifest["menus"]["commandPalette"] if p["when"] == "false"}
    assert {"sirr.removeSelected"} | REMOVES <= hidden  # they need a selection or a row
    # D-38: no new inline button, no new menu item; menus stay at 8 items or fewer
    assert not any(m["command"] == "sirr.removeSelected" for menu in manifest["menus"].values() for m in menu
                   if menu is not manifest["menus"]["commandPalette"])
    for context, (view, inline, _) in PLACES.items():
        got_inline, items = _place(view, context)
        assert got_inline == inline and len(items) <= 8, context


def test_each_remove_command_takes_the_selection() -> None:
    # every remove command of a menu is wrapped: (the clicked row, the selected rows)
    wrap = COMMANDS[COMMANDS.index("const singleRemove = {};"):]
    wrap = wrap[:wrap.index("\n  }\n")]
    assert "for (const kind of Object.keys(REMOVE_KINDS)) {" in wrap
    assert "commands[id] = async (item, selected) => {" in wrap
    assert "const many = Array.isArray(selected) && selected.length > 1 && selected.includes(item);" in wrap
    assert "if (!many) return singleRemove[kind](item);" in wrap and "await removeRows(selected, [kind]);" in wrap
    assert COMMANDS.index("const singleRemove = {};") < COMMANDS.index("for (const [id, handler] of Object.entries(commands)) {")
    # Delete reads the tree's selection
    delete = COMMANDS[COMMANDS.index('"sirr.removeSelected": async id => {'):]
    delete = delete[:delete.index("\n    },\n")]
    assert "views[id].tree" in delete and "[...tree.selection]" in delete and "await removeRows(rows, null);" in delete
    # one question, then each with its own action
    rows = COMMANDS[COMMANDS.index("async function removeRows(rows, kinds) {"):]
    rows = rows[:rows.index("\n  }\n")]
    assert "removalQuestion(plan, { openTabs })" in rows and "{ modal: true, detail: ask.detail }, ask.button" in rows
    assert "await singleRemove[plan.items[0].kind](plan.items[0].row);" in rows
    assert "await removeDo[item.kind](item.data, collect(item.name));" in rows
    assert "refusedText(failures, plan.items.length - done, plan.items.length)" in rows


@needs_jsc
def test_the_kinds_agree_with_the_menus() -> None:
    kinds = _jsc(HELPERS, "module.exports.REMOVE_KINDS")
    assert {k["command"] for k in kinds.values()} == REMOVES
    of = _jsc(HELPERS, f"{json.dumps(sorted(PLACES))}.map(module.exports.removeKindOf)")
    for context, kind in zip(sorted(PLACES), of):
        view, _, items = PLACES[context]
        removes = [c for c in items if c in REMOVES]
        if context == "session-live":  # a session recorded now: no Move to trash…, refused in a selection
            assert kind == "session" and removes == []
        elif removes:
            assert kind is not None and removes == [kinds[kind]["command"]], context
        else:
            assert kind is None, context  # groups, "+" rows, a run folder, a protocol of a line that is idle…


# The pure helpers ------------------------------------------------------------------------

def _plan(rows: list[dict], kinds: list[str] | None = None) -> dict:
    return _jsc(HELPERS, f"(H => {{ const p = H.removalPlan({json.dumps(rows)}, {{ kinds: {json.dumps(kinds)}, "  # type: ignore[return-value]
                         f"now: new Date(2026, 10, 30, 12) }}); return {{ plan: p, ask: H.removalQuestion(p, {{ openTabs: 0 }}), "
                         f"none: H.nothingToRemove(p) }}; }})(module.exports)")


def _session(stamp: str, running: bool = False) -> dict:
    return {"contextValue": "session-live" if running else "session", "label": stamp,
            "data": {"path": f"meter@5005/{stamp}", "start": None, "running": running}}


@needs_jsc
def test_sessions_are_named_in_one_question_with_the_skipped_rows() -> None:
    rows = [_session(f"202611{24 + i // 6:02d}-1{i % 6}2900") for i in range(12)]
    rows += [_session("20261130-110000", running=True), {"contextValue": "recording", "label": "meter@5005", "data": {"name": "meter@5005"}},
             {"label": "no recordings yet"}]
    out = _plan(rows)
    assert [i["kind"] for i in out["plan"]["items"]] == ["session"] * 12
    ask = out["ask"]
    assert ask["message"] == "Move 12 sessions to the trash?" and ask["button"] == "Move to trash"
    names, skipped = ask["detail"].split("\n\n")
    assert names.split("\n")[0] == "meter@5005 · Nov 24 10:29" and names.split("\n")[-1] == "+2 more" and len(names.split("\n")) == 11
    assert skipped == "Skipped: meter@5005 · Nov 30 11:00 (records now); meter@5005, no recordings yet (no remove action)."
    # nothing that can go: a short message, no question
    assert _plan(rows[-3:])["none"] == "SIRR: nothing to remove: meter@5005 · Nov 30 11:00 (records now); meter@5005, no recordings yet (no remove action)."


@needs_jsc
def test_a_mixed_selection_of_monitor() -> None:
    line1 = {"file": "lab", "line": 1, "args": ["meter", "--port", "5005,5006"], "names": []}
    line2 = {"file": "lab", "line": 2, "args": ["status", "--port", "5007"], "names": []}
    other = {"file": "night", "line": 3, "args": ["meter", "--port", "6000"], "names": []}
    rows = [
        {"contextValue": "group", "label": "Ports", "data": None},
        {"contextValue": "run-line", "label": "udp/5005", "data": {**line1, "port": 5005}},
        {"contextValue": "run-line", "label": "udp/5006", "data": {**line1, "port": 5006}},  # the same line: once
        {"contextValue": "run-line", "label": "udp/5007", "data": {**line2, "port": 5007}},
        {"contextValue": "run-line-live", "label": "udp/6000", "data": {**other, "port": 6000}},
        {"contextValue": "saved-run", "label": "night", "data": {"name": "night", "kind": "run"}},  # takes its line 3
        {"contextValue": "port-pending", "label": "udp/5010", "data": {"pending": True, "port": 5010, "protocols": ["meter"]}},
        {"contextValue": "port-protocol-pending", "label": "meter", "data": {"port": 5010, "protocol": "meter", "pending": True}},
        {"contextValue": "port-protocol-live", "label": "meter", "data": {"port": 5005, "protocol": "meter", "listens": True}},
        {"contextValue": "port-protocol-live", "label": "status", "data": {"port": 5005, "protocol": "status", "listens": True}},
        {"contextValue": "port-other", "label": "≠ other", "data": {"port": 5005}},
    ]
    out = _plan(rows)
    items = [(i["kind"], i["name"]) for i in out["plan"]["items"]]
    assert items == [("fromPort", "meter from udp/5005"), ("fromPort", "status from udp/5005"), ("port", "udp/5010"),
                     ("line", "lab: status --port 5007"), ("line", "lab: meter --port 5005,5006"), ("saved", "night")]
    ask = out["ask"]
    assert ask["message"] == "Remove 2 protocols from their ports, 1 port, 2 lines and 1 saved run?" and ask["button"] == "Remove"
    assert ask["detail"].split("\n\n")[1] == ("udp/5005 restarts without meter and status: its sessions split, "
                                              "and datagrams in the short gap are not recorded.")
    assert ask["detail"].split("\n\n")[2] == "Skipped: Ports, ≠ other (no remove action)."
    # a menu item takes only its own kind: Remove this line… with the same selection
    lines = _plan(rows, ["line"])
    assert [i["kind"] for i in lines["plan"]["items"]] == ["line", "line", "line"]
    assert lines["ask"]["message"] == "Remove 3 lines?"
    assert lines["ask"]["detail"].split("\n\n")[-1] == ("Skipped: Ports, ≠ other (no remove action); night, udp/5010, meter from udp/5010, "
                                                     "meter from udp/5005, status from udp/5005 (another kind of row).")


@needs_jsc
def test_the_protocols_of_a_target_go_from_the_last_line_and_the_last_keeps_the_target() -> None:
    [row] = _tree([_file("203-0-113-7-5005", FAR, FAR2)], [{"command": "sirr send meter --port 5005 --host 203.0.113.7", "pid": 4}], [])
    rows = [{"contextValue": c["context"], "label": c["label"], "data": c["data"]} for c in row["children"]]
    out = _plan(rows)
    items = out["plan"]["items"]
    assert [(i["data"]["line"], i["data"]["last"]) for i in items] == [(2, False), (1, True)]
    assert out["ask"]["message"] == "Remove 2 protocols from their targets?"
    assert out["ask"]["detail"] == "status from → 203.0.113.7:5005\nmeter from → 203.0.113.7:5005\n\nWhat sends stops first."
    # the target selected too: it takes its protocols
    target = {"contextValue": row["context"], "label": row["label"], "data": row["data"]}
    both = _plan([*rows, target])
    assert [i["kind"] for i in both["plan"]["items"]] == ["target"]


@needs_jsc
def test_protocols_go_to_the_trash_with_one_question() -> None:
    rows = [{"contextValue": "protocol", "label": n, "data": {"name": n}} for n in ("meter", "status")]
    rows.append({"contextValue": "rules", "label": "meter.rules.ini", "data": {"path": "/x/meter.rules.ini"}})
    ask = _plan(rows)["ask"]
    assert ask == {"message": "Move 2 protocols to the trash?", "button": "Move to trash",
                   "detail": "meter\nstatus\n\nEach protocol folder goes to the data folder's .trash; recordings stay.\n\n"
                             "Skipped: meter.rules.ini (no remove action)."}


# The commands, in jsc with a fake control API --------------------------------------------

def _run(script: str, answers: dict | None = None) -> dict:
    """commands.js registerCommands with stubs: the four views with a `tree.selection`
    (answers.selection: {view: rows}), Monitor's opened ports, the session tabs, and an API
    that refuses what answers.refuse names. `log` holds the posts, the questions, the messages."""
    forms = FORMS.read_text(encoding="utf-8")
    script = f"""
const load = source => {{ const module = {{ exports: {{}} }}; new Function("module", "require", source)(module, () => ({{}})); return module.exports; }};
const H = load({json.dumps(HELPERS)}), F = load({json.dumps(forms)});
const log = [], answers = {json.dumps(answers or {})};
const handlers = {{}};
if (typeof clearTimeout === "undefined") globalThis.clearTimeout = () => {{}};  // jsc has setTimeout only
const vscode = {{
  commands: {{ registerCommand: (id, f) => {{ handlers[id] = f; return {{}}; }} }},
  window: {{
    showInputBox: async () => null,
    showWarningMessage: async (m, o, ...b) => {{ log.push(["question", m, o && o.detail, b]); return answers.no ? undefined : b[0]; }},
    showInformationMessage: async m => {{ log.push(["info", m]); }},
    showErrorMessage: async m => {{ log.push(["error", m]); }},
    setStatusBarMessage: m => {{ log.push(["status", m]); }},
    withProgress: (options, task) => task(),  // a start that takes more than 1 s
  }},
  ProgressLocation: {{ Notification: 15 }},
  Uri: {{ file: p => p }}, ThemeIcon: class {{}}, languages: {{ createDiagnosticCollection: () => ({{}}) }},
}};
const require = name => name === "vscode" ? vscode : name === "./forms" ? F : name === "./helpers" ? H
  : name === "./sendPanel" ? {{ SendPanels: class {{ constructor() {{ this.forms = new Map(); }} stopped() {{}} }} }}
  : name === "./live" ? {{ createLive: () => ({{ openStarted: async a => log.push(["live", a.command]) }}) }}
  : name === "./session" ? {{ isLive: () => false }} : {{}};
const C = (() => {{ const module = {{ exports: {{}} }}; new Function("module", "require", {json.dumps(COMMANDS)})(module, require); return module.exports; }})();
const api = {{
  get: async name => name === "running" ? {{ runs: answers.running || [] }} : name === "saved" ? {{ saved: [] }} : {{}},
  post: async (name, body) => {{
    log.push([name, body]);
    if ((answers.refuse || []).includes(JSON.stringify(body))) throw new Error("refused");
    return {{ command: name, message: "done" }};
  }},
}};
let opened = answers.opened || [];
const tree = id => ({{ selection: (answers.selection || {{}})[id] || [] }});
const views = {{
  send: {{ tree: tree("send"), addPending(t) {{ log.push(["pending+", H.targetText(t)]); }}, forgetPending(t) {{ log.push(["pending-", H.targetText(t)]); }} }},
  monitor: {{ tree: tree("monitor"), pending: {{ list: () => opened, set: async l => {{ opened = l; log.push(["opened", l]); }} }}, refresh() {{}} }},
  // a change of the ports kept in Monitor refreshes Protocols too (a protocol's row names their ports)
  recordings: {{ tree: tree("recordings") }}, protocols: {{ tree: tree("protocols"), refresh() {{}} }},
}};
const sessions = {{ isOpen: p => (answers.open || []).includes(p), closeSession: p => log.push(["close", p]) }};
C.registerCommands({{ subscriptions: [] }}, api, views, {{ appendLine() {{}} }}, () => {{}}, {{}}, {{}}, sessions);
(async () => {{ {script} }})().then(() => print(JSON.stringify({{ log }})), e => print(JSON.stringify({{ error: String(e && e.stack || e) }})));
"""
    result = subprocess.run([str(JSC), "-e", script], capture_output=True, text=True, timeout=30)
    assert result.returncode == 0, result.stderr or result.stdout
    out = json.loads(result.stdout.strip().splitlines()[-1])
    assert "error" not in out, out["error"]
    return out["log"]


@needs_jsc
def test_delete_moves_the_selected_sessions_and_lists_the_refused_one() -> None:
    rows = [_session("20261124-142900"), _session("20261124-152900"), _session("20261124-162900", running=True),
            {"contextValue": "recording", "label": "meter@5005", "data": {"name": "meter@5005"}}]
    log = _run("await handlers['sirr.removeSelected']('recordings');",
               {"selection": {"recordings": rows}, "open": ["meter@5005/20261124-142900"],
                "refuse": [json.dumps({"path": "meter@5005/20261124-152900"}, separators=(",", ":"))]})
    question = log[0]
    assert question[0] == "question" and question[1] == "Move 2 sessions to the trash?" and question[3] == ["Move to trash"]
    assert "1 open tab closes." in question[2] and "(records now)" in question[2] and "meter@5005 (no remove action)" in question[2]
    assert log[1:] == [["session-delete", {"path": "meter@5005/20261124-142900"}], ["close", "meter@5005/20261124-142900"],
                       ["session-delete", {"path": "meter@5005/20261124-152900"}],
                       ["error", "SIRR: 1 of 2 not removed: meter@5005 · Nov 24 15:29: refused"],
                       ["status", "SIRR: 1 moved to the trash."]]
    # "no" does nothing
    assert _run("await handlers['sirr.removeSelected']('recordings');", {"selection": {"recordings": rows}, "no": True})[1:] == []


@needs_jsc
def test_one_selected_row_asks_the_question_of_today() -> None:
    one = [_session("20261124-142900")]
    log = _run("await handlers['sirr.removeSelected']('recordings');", {"selection": {"recordings": one}})
    assert log[0][1].startswith("Move the session “meter@5005 · ") and log[0][2] == "runs: sirr session delete meter@5005/20261124-142900 --yes"
    assert [e[0] for e in log] == ["question", "session-delete", "close", "status"]
    # a row with no remove action, alone: no question, a short message
    folder = [{"contextValue": "recording", "label": "meter@5005", "data": {"name": "meter@5005"}}]
    assert _run("await handlers['sirr.removeSelected']('recordings');", {"selection": {"recordings": folder}}) == [
        ["status", "SIRR: nothing to remove: meter@5005 (no remove action)."]]
    # nothing selected: nothing
    assert _run("await handlers['sirr.removeSelected']('protocols');") == []
    # the menu of a row that is not in the selection: that row only, today's question
    protocol = {"contextValue": "protocol", "label": "meter", "data": {"name": "meter"}}
    other = {"contextValue": "protocol", "label": "status", "data": {"name": "status"}}
    log = _run(f"const a = {json.dumps(protocol)}, b = {json.dumps(other)}; await handlers['sirr.deleteProtocol'](a, [b]);")
    assert log[0][1].startswith("Move the protocol “meter” to the trash?") and log[1] == ["protocol-delete", {"name": "meter"}]


@needs_jsc
def test_the_menu_item_removes_its_kind_of_the_selection() -> None:
    [row] = _tree([_file("203-0-113-7-5005", FAR, FAR2)], [{"command": "sirr send meter --port 5005 --host 203.0.113.7", "pid": 4}], [])
    lines = [{"contextValue": c["context"], "label": c["label"], "data": c["data"]} for c in row["children"]]
    target = {"contextValue": row["context"], "label": row["label"], "data": row["data"]}
    script = (f"const rows = {json.dumps([*lines, target])};"
              "await handlers['sirr.removeFromTarget'](rows[0], rows);")
    log = _run(script)
    assert log[0][1] == "Remove 2 protocols from their targets?" and "→ 203.0.113.7:5005 (another kind of row)" in log[0][2]
    # what sends stops first; the lines from the last; the last one keeps the target, empty
    assert log[1:] == [["saved-remove", {"name": "203-0-113-7-5005", "line": 2}],
                       ["send-stop", {"pid": 4}], ["saved-remove", {"name": "203-0-113-7-5005", "line": 1}],
                       ["pending+", "203.0.113.7:5005"], ["status", "SIRR: 2 removed."]]


@needs_jsc
def test_protocols_of_a_port_that_listens_go_in_one_restart() -> None:
    running = [{"name": f"{p}@5005", "port": 5005, "protocol": p} for p in ("meter", "status", "weather")]
    rows = [{"contextValue": "port-protocol-live", "label": p, "data": {"port": 5005, "protocol": p, "listens": True}}
            for p in ("meter", "status")]
    rows.append({"contextValue": "port-protocol-pending", "label": "meter", "data": {"port": 5010, "protocol": "meter", "pending": True}})
    log = _run("await handlers['sirr.removeSelected']('monitor');",
               {"selection": {"monitor": rows}, "running": running, "opened": [{"port": 5010, "protocols": ["meter", "alpha"]}]})
    assert log[0][1] == "Remove 3 protocols from their ports?"
    assert "udp/5005 restarts without meter and status" in log[0][2]
    assert log[1:] == [["stop", {"port": 5005}], ["start", {"protocols": ["weather"], "ports": [5005]}], ["live", "start"],
                       ["opened", [{"port": 5010, "protocols": ["alpha"]}]], ["status", "SIRR: 3 removed."]]
