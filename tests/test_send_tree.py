"""D-40 and D-43 point 3: the Send tree as a tree of targets.

helpers.js ``sendTree`` (pure) makes the rows: one row for each saved send file, the target
"→ 203.0.113.7:5005" when all its lines go to one host and port (else its name), its lines under
it (○, or ● when a send of the line runs); the targets that have no protocol yet; then the
sends that are not saved as one group: an open send form (a form that sends and its process
are one row) or a process of /api/sends. One inline button per row; the rest in the menu (the
manifest)."""
from __future__ import annotations

import json
import subprocess
from pathlib import Path

import pytest

from sirr.report.control import send_arguments
from sirr.run.runspec import command_line
from test_vscode_extension import JSC, VSCODE, _jsc, _manifest, _place

HELPERS = (VSCODE / "src" / "helpers.js").read_text(encoding="utf-8")

needs_jsc = pytest.mark.skipif(not JSC.exists(), reason="needs JavaScriptCore's jsc (macOS)")


def _icon_name(icon):
    """D-44: a command's icon as the codicon it replaces ("$(play)"), from its files under media/icons/ui/."""
    if isinstance(icon, dict):
        return "$(" + Path(icon["dark"]).stem + ")"
    return icon


def _tree(saved: list[dict], sends: list[dict], forms: list[dict], pending: list[dict] | None = None) -> list[dict]:
    return _jsc(HELPERS, f"module.exports.sendTree({json.dumps(saved)}, {json.dumps(sends)}, {json.dumps(forms)}, "  # type: ignore[return-value]
                         f"{json.dumps(pending or [])})")


def _file(name: str, *lines: list[str], problem: str = "") -> dict:
    return {"name": name, "kind": "send", "problem": problem,
            "lines": [{"line": i + 1, "args": args, "command": "sirr send " + " ".join(args)} for i, args in enumerate(lines)]}


def _form(key: str, protocol: str = "demo_with_rule", port: str = "5099", host: str = "127.0.0.1",
          sending: dict | None = None, origin: object = "ad hoc") -> dict:
    return {"key": key, "protocol": protocol, "host": host, "port": port, "sending": sending, "origin": origin}


def _shape(row: dict) -> object:
    """label, description, context, icon and the children, for a short comparison."""
    out = [row["label"], row["description"], row["context"], row["icon"]]
    return [*out, [_shape(child) for child in row["children"]]] if row["children"] else out


LINE = ["demo", "--port", "5099", "--rate", "10"]
OTHER = ["meter", "--port", "6000", "--count", "5"]
FAR = ["meter", "--port", "5005", "--host", "203.0.113.7"]
FAR2 = ["status", "--port", "5005", "--host", "203.0.113.7", "--rate", "2.5"]


@needs_jsc
class TestSendTree:
    def test_nothing_saved_and_nothing_open(self) -> None:
        assert _tree([], [], []) == []

    def test_a_saved_send_to_one_port_is_a_target(self) -> None:
        [target] = _tree([_file("203-0-113-7-5005", FAR, FAR2)], [], [])
        assert _shape(target) == ["→ 203.0.113.7:5005", "", "send-target", "sirr-saved-send", [
            ["meter", "10/s", "send-line", "sirr-send-idle"],
            ["status", "2.5/s", "send-line", "sirr-send-idle"]]]
        assert target["click"] is None
        assert target["data"] == {"name": "203-0-113-7-5005", "kind": "send", "target": {"host": "203.0.113.7", "port": 5005},
                                  "stop": [], "idle": [{"line": 1, "args": FAR}, {"line": 2, "args": FAR2}], "count": 2}
        line = target["children"][0]
        assert line["click"] == "sirr.openSendLine"
        assert line["data"] == {"file": "203-0-113-7-5005", "line": 1, "args": FAR, "form": None, "stop": [],
                                "target": {"host": "203.0.113.7", "port": 5005}, "inTarget": True, "last": False,
                                "lines": 2}  # the lines of its file (a remove of several)
        assert line["tooltip"] == "sirr send meter --port 5005 --host 203.0.113.7\nClick: open it in a send form"

    def test_a_saved_send_of_another_name_says_its_name(self) -> None:
        # a file of an older version (or of sirr send --save bench): its lines all go to 127.0.0.1:5099
        [target] = _tree([_file("bench", LINE, ["meter", "--port", "5099"])], [], [])
        assert [target["label"], target["description"], target["context"]] == ["→ 127.0.0.1:5099", "bench", "send-target"]
        assert [row["label"] for row in target["children"]] == ["demo", "meter"]

    def test_a_saved_send_to_several_ports_shows_its_name(self) -> None:
        [row] = _tree([_file("bench", LINE, OTHER)], [], [])
        assert _shape(row) == ["bench", "2 lines", "send-target", "sirr-saved-send", [
            ["demo → 127.0.0.1:5099", "10/s", "send-line", "sirr-send-idle"],
            ["meter → 127.0.0.1:6000", "10/s", "send-line", "sirr-send-idle"]]]
        assert row["data"]["target"] is None and row["children"][0]["data"]["inTarget"] is False

    def test_a_problem_of_a_file_is_in_the_description(self) -> None:
        [row] = _tree([_file("bench", problem="line 2: no port")], [], [])
        assert [row["label"], row["description"], row["data"]["count"]] == ["bench", "line 2: no port", 0]

    def test_targets_follow_the_files(self) -> None:
        tree = _tree([_file("203-0-113-7-5005", FAR), _file("lab", OTHER)], [], [])
        assert [row["label"] for row in tree] == ["→ 203.0.113.7:5005", "→ 127.0.0.1:6000"]
        assert tree[0]["children"][0]["data"]["last"] is True  # its only protocol

    def test_a_target_with_no_protocol_yet(self) -> None:
        tree = _tree([_file("203-0-113-7-5005", FAR)], [], [], [{"host": "203.0.113.7", "port": 5005}, {"host": "203.0.113.8", "port": 6000},
                                                             {"host": "203.0.113.8", "port": 6000}])
        assert [_shape(row) for row in tree][1:] == [["→ 203.0.113.8:6000", "drop protocols here", "send-target-empty", "sirr-send-idle"]]
        assert tree[1]["data"] == {"name": None, "kind": "send", "target": {"host": "203.0.113.8", "port": 6000}, "stop": [],
                                   "idle": [], "count": 0, "pending": True}

    def test_a_line_that_sends(self) -> None:
        # the control API's command from the line's body: its flags in its own order, the defaults left out
        sends = [{"command": "sirr send demo --port 5099", "pid": 41, "log": "x.log"}]
        [target] = _tree([_file("bench", ["demo", "--rate", "10", "--port", "5099"], ["meter", "--port", "5099"])], sends, [])
        line, other = target["children"]
        assert [line["description"], line["context"], line["icon"]] == ["sending", "send-line-sending", "sirr-sending"]
        assert line["data"]["stop"] == [{"pid": 41}]
        assert other["context"] == "send-line"
        assert target["context"] == "send-target-sending" and target["data"]["stop"] == [{"pid": 41}]
        assert target["description"] == "bench · 1 of 2 sending"
        assert target["data"]["idle"] == [{"line": 2, "args": ["meter", "--port", "5099"]}]  # what its ▷ (in the menu) starts

    def test_sirr_send_saved_makes_every_line_of_its_file_send(self) -> None:
        bench, lab = _tree([_file("bench", LINE, OTHER), _file("lab", OTHER)], [{"command": "sirr send --saved bench", "pid": 9}], [])
        assert [row["context"] for row in bench["children"]] == ["send-line-sending", "send-line-sending"]
        assert bench["context"] == "send-target-sending" and bench["data"]["stop"] == [{"pid": 9}] and bench["data"]["idle"] == []
        assert lab["children"][0]["context"] == "send-line" and lab["context"] == "send-target"

    def test_a_form_that_does_not_send(self) -> None:
        tree = _tree([_file("bench", LINE)], [], [_form("send-1")])
        assert _shape(tree[1]) == ["not saved", "", "group", "sirr-not-saved", [
            ["demo_with_rule → 5099", "", "send-form", "sirr-send-idle"]]]
        row = tree[1]["children"][0]
        assert row["click"] == "sirr.openSendForm" and row["data"] == {"key": "send-1", "stop": []}
        far = _tree([], [], [_form("send-2", host="203.0.113.7", port="")])[0]["children"][0]
        assert far["label"] == "demo_with_rule → 203.0.113.7:PORT"

    def test_a_form_that_sends_and_its_process_are_one_row(self) -> None:
        sending = {"pid": 77, "command": "sirr send demo_with_rule --port 5099"}
        [group] = _tree([], [{**sending, "log": "x.log"}], [_form("send-1", sending=sending)])
        assert _shape(group) == ["not saved", "", "group", "sirr-not-saved", [
            ["demo_with_rule → 5099", "sending", "send-form-sending", "sirr-sending"]]]
        assert group["children"][0]["data"] == {"key": "send-1", "stop": [{"pid": 77, "key": "send-1"}]}

    def test_a_form_of_a_saved_line_is_that_line(self) -> None:
        sending = {"pid": 5, "command": "sirr send demo --port 5099 --rate 10"}
        idle = _tree([_file("bench", LINE)], [], [_form("send-3", origin={"file": "bench", "line": 1})])
        assert len(idle) == 1 and idle[0]["children"][0]["data"]["form"] == "send-3"
        assert idle[0]["children"][0]["context"] == "send-line"
        [busy] = _tree([_file("bench", LINE)], [{**sending}], [_form("send-3", sending=sending, origin={"file": "bench", "line": 1})])
        [line] = busy["children"]
        assert line["context"] == "send-line-sending" and line["data"]["stop"] == [{"pid": 5, "key": "send-3"}]
        # its line was removed: the form is not saved now
        gone = _tree([_file("bench", OTHER)], [], [_form("send-3", origin={"file": "bench", "line": 2})])
        assert gone[1]["children"][0]["context"] == "send-form"

    def test_a_process_from_elsewhere(self) -> None:
        [_, group] = _tree([_file("bench", LINE)], [{"command": "sirr send meter --port 7000", "pid": 12}], [])
        assert _shape(group) == ["not saved", "", "group", "sirr-not-saved", [
            ["sirr send meter --port 7000", "sending", "sending", "sirr-sending"]]]
        row = group["children"][0]
        assert row["click"] is None and row["data"]["stop"] == [{"pid": 12}] and row["tooltip"] == "sirr send meter --port 7000\nprocess 12"

    def test_forms_come_before_processes_in_not_saved(self) -> None:
        [group] = _tree([], [{"command": "sirr send meter --port 7000", "pid": 12}], [_form("send-1")])
        assert [row["context"] for row in group["children"]] == ["send-form", "sending"]


@needs_jsc
def test_the_target_of_a_line_and_the_name_of_its_file() -> None:
    got = _jsc(HELPERS, """(H => [
      H.sendLineParts(["meter", "--wild", "--port", "5005", "--host", "203.0.113.7", "--rate", "2.5", "--set", "a=1"]),
      H.sendLineParts(["meter", "--port", "5005"]),
      H.fileTarget({ lines: [{ args: ["meter", "--port", "5005"] }, { args: ["status", "--host", "127.0.0.1", "--port", "5005"] }] }),
      H.fileTarget({ lines: [{ args: ["meter", "--port", "5005"] }, { args: ["status", "--port", "5006"] }] }),
      H.fileTarget({ lines: [] }),
      H.targetFileOf([{ name: "a", lines: [{ args: ["meter", "--port", "1"] }] }, { name: "b", lines: [{ args: ["meter", "--port", "5005"] }] }],
                     { host: "127.0.0.1", port: 5005 }),
      H.targetFileName({ host: "203.0.113.7", port: 5005 }, []),
      H.targetFileName({ host: "203.0.113.7", port: 5005 }, ["203-0-113-7-5005", "203-0-113-7-5005-2"]),
      H.targetFileName({ host: "bench.local", port: 6000 }, []),
      H.targetText({ host: "203.0.113.7", port: 5005 }),
    ])(module.exports)""")
    assert got == [{"protocol": "meter", "host": "203.0.113.7", "port": 5005, "rate": 2.5},
                   {"protocol": "meter", "host": "127.0.0.1", "port": 5005, "rate": 10},
                   {"host": "127.0.0.1", "port": 5005}, None, None, "b",
                   "203-0-113-7-5005", "203-0-113-7-5005-3", "bench-local-6000", "203.0.113.7:5005"]


@needs_jsc
def test_a_saved_line_and_the_command_the_control_api_runs_have_one_key() -> None:
    line = ["meter", "--set", "items[*].value=3", "--port", "6000", "--wild", "--set", "a=b c", "--host", "203.0.113.7", "--save", "x"]
    body: dict = {"protocol": "meter", "port": 6000, "host": "203.0.113.7", "set": ["items[*].value=3", "a=b c"], "wild": True}
    command = command_line(["send", *send_arguments(body)])  # what /api/sends shows (shlex.join)
    assert "'items[*].value=3'" in command and "'a=b c'" in command
    key = f"module.exports.sendWordsKey({json.dumps(line)})"
    other = f"module.exports.sendWordsKey(module.exports.sendCommandWords({json.dumps(command)}))"
    assert _jsc(HELPERS, f"[{key}, {other}]") == [_jsc(HELPERS, key)] * 2
    assert _jsc(HELPERS, """module.exports.shellWords("sirr send 'a b' \\"c\\\\\\"d\\" e\\\\ f 'it'\\"'\\"'s'")""") == \
        ["sirr", "send", "a b", 'c"d', "e f", "it's"]
    assert _jsc(HELPERS, 'module.exports.sendWordsKey(["meter", "--port", "6000"]) === module.exports.sendWordsKey(["meter", "--port", "6001"])') is False
    # The defaults of sirr send do not make another send ("--rate 10" from a drop, none from the form)
    same = _jsc(HELPERS, """(K => [K(["meter", "--port", "6000", "--rate", "10", "--host", "127.0.0.1", "--rules", "meter", "--count", "0"]),
                                    K(["meter", "--port", "6000", "--rate", "10.0"]), K(["meter", "--port", "6000"]),
                                    K(["meter", "--port", "6000", "--rate", "2.5"]), K(["meter", "--port", "6000", "--rules", "bench"])])(module.exports.sendWordsKey)""")
    assert same[0] == same[1] == same[2] and len({same[2], same[3], same[4]}) == 3


SEND_PLACES = {  # context value of the Send view: (inline button, menu items in order)
    "send-line": (["sirr.sendSaved"], ["sirr.openSendLine", "sirr.sendSaved", "sirr.removeFromTarget"]),
    "send-line-sending": (["sirr.stopSend"], ["sirr.openSendLine", "sirr.stopSend", "sirr.removeFromTarget"]),
    "send-target": (["sirr.sendSaved"], ["sirr.sendSaved", "sirr.removeTarget"]),
    "send-target-sending": (["sirr.stopSend"], ["sirr.stopSend", "sirr.sendSaved", "sirr.removeTarget"]),
    "send-target-empty": ([], ["sirr.removeTarget"]),
    "send-form": (["sirr.sendSaved"], ["sirr.openSendForm", "sirr.saveSendForm"]),
    "send-form-sending": (["sirr.stopSend"], ["sirr.openSendForm", "sirr.saveSendForm", "sirr.stopSend"]),
    "sending": (["sirr.stopSend"], ["sirr.stopSend"]),
    "group": ([], []),
    "add-send": ([], []),
}


@pytest.mark.parametrize("context", sorted(SEND_PLACES))
def test_each_row_of_send_has_one_inline_button_and_its_menu(context: str) -> None:
    assert _place("sirr.send", context) == SEND_PLACES[context]
    icons = {row["command"]: _icon_name(row.get("icon")) for row in _manifest()["contributes"]["commands"]}
    inline, items = SEND_PLACES[context]
    assert len(inline) <= 1 and len(items) <= 8
    assert all(icons[c] == ("$(play)" if "sending" not in context else "$(debug-stop)") for c in inline)
    # D-38: the menu starts with the click action; a row without one starts with its button
    if context.startswith("send-line"):
        assert items[0] == "sirr.openSendLine"
    elif context.startswith("send-form"):
        assert items[0] == "sirr.openSendForm"
    elif inline:
        assert items[0] == inline[0]


def test_the_send_menus_name_only_known_rows_and_words() -> None:
    manifest = _manifest()["contributes"]
    for m in manifest["menus"]["view/item/context"]:
        if m["when"].startswith("view == sirr.send "):
            assert m["when"].split("viewItem == ")[1] in SEND_PLACES, m
    commands = {row["command"]: row for row in manifest["commands"]}
    assert {c: (commands[c]["title"], commands[c].get("category")) for c in (
        "sirr.send", "sirr.sendSaved", "sirr.stopSend", "sirr.openSendLine", "sirr.openSendForm", "sirr.saveSendForm",
        "sirr.removeFromTarget", "sirr.removeTarget")} == {
        "sirr.send": ("SIRR: Send to a port…", None),
        "sirr.sendSaved": ("Send", "SIRR"), "sirr.stopSend": ("Stop sending", "SIRR"),
        "sirr.openSendLine": ("Open in a send form", "SIRR"), "sirr.openSendForm": ("Open the form", "SIRR"),
        "sirr.saveSendForm": ("Save", "SIRR"), "sirr.removeFromTarget": ("Remove from this target…", "SIRR"),
        "sirr.removeTarget": ("Remove this target…", "SIRR")}
    assert _icon_name(commands["sirr.removeFromTarget"]["icon"]) == "$(close)" and _icon_name(commands["sirr.removeTarget"]["icon"]) == "$(trash)"
    hidden = {p["command"] for p in manifest["menus"]["commandPalette"] if p["when"] == "false"}
    assert {"sirr.sendSaved", "sirr.stopSend", "sirr.openSendLine", "sirr.openSendForm", "sirr.saveSendForm",
            "sirr.removeFromTarget", "sirr.removeTarget"} <= hidden


def test_the_send_view_is_thin_and_the_commands_exist() -> None:
    send = (VSCODE / "src" / "views" / "send.js").read_text(encoding="utf-8")
    assert "sendTree(" in send and '"Open"' not in send and "Sending now" not in send and "Saved sends" not in send
    assert '"Send to a port…"' in send and "send to a host and port" not in send
    assert "this.pending = this.pending.filter(t => !targetFileOf(files, t));" in send
    commands = (VSCODE / "src" / "commands.js").read_text(encoding="utf-8")
    for name in ("sirr.send", "sirr.sendSaved", "sirr.stopSend", "sirr.saveSendForm", "sirr.openSendLine", "sirr.openSendForm",
                 "sirr.removeFromTarget", "sirr.removeTarget"):
        assert f'"{name}": ' in commands, name
    assert "if (data.key) { await startSendForm(data.key); return; }" in commands
    assert "if (data.form && sendPanels.forms.has(data.form)) { sendPanels.reveal(data.form); return; }" in commands
    # a drop of several protocols adds them all (before: only the first)
    drop = commands[commands.index("async function dropOnSend("):commands.index("/** D-34 rule 5")]
    assert "names[0]" not in drop and drop.count("await addToTarget(") == 3
    # ▶ of a target: one sirr send for each line that does not send, all at once; never a second copy
    send_saved = commands[commands.index('"sirr.sendSaved": async item => {'):]
    send_saved = send_saved[:send_saved.index("\n    },\n")]
    assert "await Promise.all(lines.map(l => act(\"send\", sendBodyOf(l.args))));" in send_saved
    assert "!busy.has(sendWordsKey(l.args))" in send_saved
    # each Remove asks in a modal question, and what sends stops first
    for command in ("sirr.removeFromTarget", "sirr.removeTarget"):
        body = commands[commands.index(f'"{command}": async item => {{'):]
        body = body[:body.index("\n    },\n")]
        # The remove itself is shared with a remove of several rows (removeDo)
        assert "modal: true" in body and 'if (yes === "Remove") await removeDo.' in body and ", act);" in body, command
    for kind in ("fromTarget: async (line, run) => {", "target: async (data, run) => {"):
        body = commands[commands.index(kind):]
        body = body[:body.index("\n    },\n")]
        assert body.index("await stopSendOf(stop, run);") < body.index('run("saved-remove"'), kind
    # Save of a form of a saved line: add, then remove the old line (D-21 point 9)
    save = commands[commands.index("async function saveSend(state) {"):]
    save = save[:save.index("\n  }\n")]
    assert save.index('call("saved-add"') < save.index('call("saved-remove"')


# D-40 point 2: the rate on the rows, one shared look at /api/sends ---------------------

PROGRESS = {"started": "2026-11-28T10:00:00+00:00", "sent": 3412, "rate": 9.96, "count": None, "left": None,
            "last": "2026-11-28T10:05:40.900+00:00", "ended": False, "exit": None}


@needs_jsc
class TestTheRate:
    def test_the_description_of_a_row_that_sends(self) -> None:
        text = lambda send: _jsc(HELPERS, f"module.exports.sendingText({json.dumps(send)})")  # noqa: E731
        assert text({"pid": 1, **PROGRESS}) == "10.0/s"
        assert text({"pid": 1, **PROGRESS, "count": 5000, "left": 1588}) == "10.0/s · 1,588 left"
        assert text({"pid": 1, **PROGRESS, "sent": 0, "rate": 0}) == "waiting for the first datagram"
        assert text({"pid": 1, "command": "sirr send meter --port 7000"}) == "sending"  # its status file is not read yet

    def test_a_form_a_line_and_a_process_show_the_rate(self) -> None:
        sending = {"pid": 77, "command": "sirr send demo_with_rule --port 5099 --rate 10"}
        form = _tree([], [{**sending, **PROGRESS, "count": 5000, "left": 1588}], [_form("send-1", sending=sending)])
        assert form[0]["children"][0]["description"] == "10.0/s · 1,588 left"
        line = _tree([_file("bench", LINE)], [{"command": "sirr send demo --port 5099 --rate 10", "pid": 41, **PROGRESS}], [])
        assert line[0]["children"][0]["description"] == "10.0/s"
        far = _tree([], [{"command": "sirr send meter --port 7000", "pid": 12, **PROGRESS, "sent": 0}], [])
        assert far[0]["children"][0]["description"] == "waiting for the first datagram"

    def test_a_saved_send_file_shows_its_lines_at_once(self) -> None:
        # Every line of a saved send sends at the same time
        third = ["demo", "--port", "5100"]
        saved = {"name": "bench", "lines": [
            {"line": 1, "command": "x", "count": 1000, "sent": 1000, "rate": 0, "left": 0, "state": "ended"},
            {"line": 2, "command": "y", "count": 5, "sent": 3, "rate": 10.0, "left": 2, "state": "sending"},
            {"line": 3, "command": "z", "count": None, "sent": 0, "rate": 0, "left": None, "state": "failed", "error": "cannot send"}]}
        send = {"command": "sirr send --saved bench", "pid": 9, **PROGRESS, "sent": 1003, "count": None, "left": None, "saved": saved}
        tree = _tree([_file("bench", LINE, OTHER, third), _file("lab", OTHER)], [send], [])
        bench, lab = tree  # bench: lines to three ports (its name); lab: the target → 127.0.0.1:6000
        assert bench["description"] == "3 lines · 10.0/s" and [lab["label"], lab["description"]] == ["→ 127.0.0.1:6000", "lab"]
        assert [row["description"] for row in bench["children"]] == ["1,000 sent", "10.0/s · 2 left", "failed: cannot send"]
        assert [row["context"] for row in bench["children"]] == ["send-line-sending"] * 3  # ■ of any line stops the one process
        # before its status file: as before
        [early] = _tree([_file("bench", LINE, OTHER, third)], [{"command": "sirr send --saved bench", "pid": 9}], [])
        assert early["description"] == "3 lines · sending" and early["children"][0]["description"] == "sending"

    def test_a_target_says_how_many_of_its_protocols_send(self) -> None:
        sends = [{"command": "sirr send meter --port 5005 --host 203.0.113.7", "pid": 1, **PROGRESS},
                 {"command": "sirr send status --port 5005 --host 203.0.113.7 --rate 2.5", "pid": 2, **PROGRESS, "rate": 2.5}]
        [both] = _tree([_file("203-0-113-7-5005", FAR, FAR2)], sends, [])
        assert both["description"] == "sending · 12.5/s" and both["data"]["stop"] == [{"pid": 1}, {"pid": 2}]
        assert [row["description"] for row in both["children"]] == ["10.0/s", "2.5/s"]
        [one] = _tree([_file("203-0-113-7-5005", FAR, FAR2)], sends[:1], [])
        assert one["description"] == "1 of 2 sending · 10.0/s" and one["context"] == "send-target-sending"
        [early] = _tree([_file("203-0-113-7-5005", FAR, FAR2)], [{"command": sends[0]["command"], "pid": 1}], [])
        assert early["description"] == "1 of 2 sending"


def test_one_shared_look_at_the_sends() -> None:
    src = VSCODE / "src"
    watch = (src / "sendsWatch.js").read_text(encoding="utf-8")
    assert "const SENDS_POLL_MS = 1000;" in watch
    assert 'this.api.get("sends")' in watch and "setTimeout(() => this.look(), this.interval)" in watch
    assert "if (this.sending()) this.kick();" in watch  # it looks again only while something sends
    assert "this.sends.length > 0 || this.wanted.some(wanted => wanted())" in watch
    assert "setInterval" not in watch
    # nobody else looks at /api/sends on a timer: the tree and the forms listen to the watch
    view = (src / "views" / "send.js").read_text(encoding="utf-8")
    assert "setTimeout" not in view and "SENDING_POLL_MS" not in view
    assert "this.watch.onSends((sends, changed) => { if (changed) { this.known = sends; this.refresh(); } });" in view
    extension = (VSCODE / "extension.js").read_text(encoding="utf-8")
    assert extension.count("new SendsWatch(api)") == 1 and 'get("sends")' not in extension
    assert "new SendView(api, sendsWatch, context.workspaceState)" in extension
    assert "sendsWatch.onSends(sends => drops.sendPanels.onSends(sends));" in extension
    assert "sendsWatch.want(() => drops.sendPanels.anySending());" in extension
    timers = [path.name for path in [*src.glob("*.js"), *(src / "views").glob("*.js")]
              if 'get("sends")' in path.read_text(encoding="utf-8")]
    assert sorted(timers) == ["send.js", "sendsWatch.js"]  # send.js: a load of the tree, no timer


@needs_jsc
def test_the_shared_look_stops_when_nothing_sends() -> None:
    """A fake /api/sends: a send for two looks, then none; the watch stops after the empty look.
    A form that still waits for its send's end (want) keeps it looking."""
    source = (VSCODE / "src" / "sendsWatch.js").read_text(encoding="utf-8")
    script = """(() => {
      const answers = [[{pid: 1, sent: 1}], [{pid: 1, sent: 2}], [], [], []];
      let gets = 0, wants = 2; const seen = [];
      const api = { get: async () => { gets++; return { sends: answers.shift() || [] }; } };
      const watch = new module.exports.SendsWatch(api, 5);
      watch.onSends((sends, changed) => seen.push([sends.length, changed]));
      watch.kick();
      const later = new module.exports.SendsWatch({ get: async () => { gets += 100; return { sends: [] }; } }, 5);
      later.want(() => wants-- > 0);
      later.kick();
      setTimeout(() => print(JSON.stringify([gets, seen, watch.timer === null, later.timer === null])), 300);
    })()"""
    result = subprocess.run([str(JSC), "-e", "const module = { exports: {} };\n" + source + "\n" + script],
                            capture_output=True, text=True, timeout=30)
    assert result.returncode == 0, result.stderr
    gets, seen, idle, later_idle = json.loads(result.stdout.strip().splitlines()[-1])
    assert gets == 3 + 300 and seen == [[1, True], [1, True], [0, True]] and idle and later_idle


# D-43 point 3: the commands of the target tree, in jsc with a fake control API ---------

FORMS_JS = (VSCODE / "src" / "forms.js").read_text(encoding="utf-8")
COMMANDS_JS = (VSCODE / "src" / "commands.js").read_text(encoding="utf-8")


def _commands(script: str, answers: dict | None = None) -> dict:
    """Run commands.js registerCommands with stubs (vscode, the views, the API), then `script`
    (the body of an async function; `handlers` are the commands, `drops` what registerCommands
    gives). `log` holds the posts and the messages; the answer is {value, log, saved}."""
    prelude = f"""
const load = source => {{ const module = {{ exports: {{}} }}; new Function("module", "require", source)(module, () => ({{}})); return module.exports; }};
const H = load({json.dumps(HELPERS)}), F = load({json.dumps(FORMS_JS)});
const log = [], answers = {json.dumps(answers or {})};
const handlers = {{}};
const vscode = {{
  commands: {{ registerCommand: (id, f) => {{ handlers[id] = f; return {{}}; }} }},
  window: {{
    showInputBox: async o => {{ log.push(["ask", o.title]); return answers.input === undefined ? null : answers.input; }},
    showWarningMessage: async (m, o, ...b) => {{ log.push(["question", m, o && o.detail]); return answers.yes ? b[0] : undefined; }},
    showInformationMessage: async m => {{ log.push(["info", m]); }},
    showErrorMessage: async m => {{ log.push(["error", m]); }},
    setStatusBarMessage: () => {{}},
  }},
  Uri: {{ file: p => p }}, ThemeIcon: class {{}}, languages: {{ createDiagnosticCollection: () => ({{}}) }},
}};
const require = name => name === "vscode" ? vscode : name === "./forms" ? F : name === "./helpers" ? H
  : name === "./sendPanel" ? {{ SendPanels: class {{ constructor() {{ this.forms = new Map(); }} stopped() {{}} }} }}
  : name === "./live" ? {{ createLive: () => ({{}}) }} : name === "./session" ? {{ isLive: () => false }} : {{}};
const C = (() => {{ const module = {{ exports: {{}} }}; new Function("module", "require", {json.dumps(COMMANDS_JS)})(module, require); return module.exports; }})();
"""
    tail = f"""
let saved = JSON.parse(JSON.stringify(answers.saved || []));
const api = {{
  get: async name => name === "saved" ? {{ saved }} : {{}},
  post: async (name, body) => {{
    log.push([name, body]);
    if (name === "saved-add") {{
      let file = saved.find(f => f.name === body.name);
      if (!file) {{ file = {{ name: body.name, kind: "send", lines: [] }}; saved = [...saved, file]; }}
      const line = file.lines.length + 1;
      file.lines.push({{ line, args: body.args, command: "sirr send " + body.args.join(" ") }});
      return {{ command: "sirr saved add", name: body.name, line }};
    }}
    if (name === "saved-remove") {{
      const file = saved.find(f => f.name === body.name);
      if (body.line === undefined) saved = saved.filter(f => f !== file);
      else file.lines = file.lines.filter(l => l.line !== body.line).map((l, i) => ({{ ...l, line: i + 1 }}));
      return {{ command: "sirr saved remove" }};
    }}
    return {{ command: name, pid: 100 + log.length }};
  }},
}};
const send = {{ pending: [], watch: {{ sends: answers.watched || [] }}, refresh() {{}},
  addPending(t) {{ log.push(["pending+", H.targetText(t)]); }}, forgetPending(t) {{ log.push(["pending-", H.targetText(t)]); }} }};
const drops = C.registerCommands({{ subscriptions: [] }}, api, {{ send, monitor: {{}}, recordings: {{}}, protocols: {{}} }},
  {{ appendLine() {{}} }}, () => {{}}, {{}}, {{}}, {{}});
(async () => {{ {script} }})().then(value => print(JSON.stringify({{ value: value === undefined ? null : value, log, saved }})),
                                   e => print(JSON.stringify({{ error: String(e && e.stack || e) }})));
"""
    result = subprocess.run([str(JSC), "-e", prelude + tail], capture_output=True, text=True, timeout=30)
    assert result.returncode == 0, result.stderr or result.stdout
    out = json.loads(result.stdout.strip().splitlines()[-1])
    assert "error" not in out, out["error"]
    return out


TARGET = {"host": "203.0.113.7", "port": 5005}


@needs_jsc
class TestTheTargetCommands:
    def test_a_drop_of_several_protocols_on_a_target_adds_them_all_once(self) -> None:
        saved = [_file("203-0-113-7-5005", FAR)]
        target = {"contextValue": "send-target", "data": {"name": "203-0-113-7-5005", "target": TARGET}}
        out = _commands(f"await drops.dropOnSend({json.dumps(target)}, ['meter', 'status', 'alpha', 'status']);", {"saved": saved})
        posts = [entry for entry in out["log"] if entry[0] == "saved-add"]
        assert posts == [["saved-add", {"name": "203-0-113-7-5005", "kind": "send", "args": ["status", "--port", "5005", "--host", "203.0.113.7"]}],
                         ["saved-add", {"name": "203-0-113-7-5005", "kind": "send", "args": ["alpha", "--port", "5005", "--host", "203.0.113.7"]}]]
        assert ["info", "SIRR: meter is under → 203.0.113.7:5005 already."] in out["log"]
        # a drop on one of its protocols adds to its target too
        line = {"contextValue": "send-line", "data": {"file": "203-0-113-7-5005", "target": TARGET, "inTarget": True}}
        on_line = _commands(f"await drops.dropOnSend({json.dumps(line)}, ['alpha']);", {"saved": saved})
        assert [e[1]["name"] for e in on_line["log"] if e[0] == "saved-add"] == ["203-0-113-7-5005"]

    def test_a_drop_on_a_new_target_makes_its_saved_send(self) -> None:
        empty = {"contextValue": "send-target-empty", "data": {"name": None, "target": TARGET, "pending": True}}
        out = _commands(f"await drops.dropOnSend({json.dumps(empty)}, ['meter']);", {"saved": [{"name": "203-0-113-7-5005", "kind": "run", "lines": []}]})
        assert ["saved-add", {"name": "203-0-113-7-5005-2", "kind": "send", "args": FAR}] in out["log"]
        assert ["pending-", "203.0.113.7:5005"] in out["log"]
        # a drop elsewhere asks host:port first; the default host is left out of the line, as the form leaves it out
        elsewhere = _commands("await drops.dropOnSend(undefined, ['meter', 'status']);", {"input": "127.0.0.1:6000"})
        assert elsewhere["log"][0] == ["ask", "Send meter, status to a port"]
        assert [e[1]["args"] for e in elsewhere["log"] if e[0] == "saved-add"] == [["meter", "--port", "6000"], ["status", "--port", "6000"]]
        assert {e[1]["name"] for e in elsewhere["log"] if e[0] == "saved-add"} == {"127-0-0-1-6000"}
        # the protocol's menu does what a drop does
        menu = _commands("await handlers['sirr.sendWith']({ data: { name: 'meter' } });", {"input": "127.0.0.1:6000"})
        assert [e[0] for e in menu["log"]] == ["ask", "saved-add", "pending-"]

    def test_send_to_a_port_makes_a_target_once(self) -> None:
        out = _commands("await handlers['sirr.send']();", {"input": "203.0.113.7:5005"})
        assert out["log"] == [["ask", "Send to a port"], ["pending+", "203.0.113.7:5005"]]
        there = _commands("await handlers['sirr.send']();", {"input": "203.0.113.7:5005", "saved": [_file("bench", FAR)]})
        assert there["log"][-1] == ["info", "SIRR: → 203.0.113.7:5005 is in the Send tree already."]

    def test_the_play_of_a_target_starts_each_line_that_does_not_send(self) -> None:
        [row] = _tree([_file("203-0-113-7-5005", FAR, FAR2, ["alpha", "--port", "5005", "--host", "203.0.113.7"])],
                      [{"command": "sirr send meter --port 5005 --host 203.0.113.7", "pid": 4}], [])
        # the shared look saw alpha start since the tree was drawn: no second copy of it
        watched = [{"command": "sirr send alpha --port 5005 --host 203.0.113.7 --rate 10", "pid": 5}]
        out = _commands(f"await handlers['sirr.sendSaved']({{ data: {json.dumps(row['data'])} }});", {"watched": watched})
        status = {"set": [], "protocol": "status", "port": 5005, "host": "203.0.113.7", "rate": "2.5"}
        assert out["log"] == [["send", status]]
        one = _commands(f"await handlers['sirr.sendSaved']({{ data: {json.dumps(row['children'][1]['data'])} }});")
        assert one["log"] == [["send", status]]
        done = _commands(f"await handlers['sirr.sendSaved']({{ data: {json.dumps({**row['data'], 'idle': []})} }});")
        assert done["log"] == [["info", "SIRR: every protocol of → 203.0.113.7:5005 sends already."]]

    def test_remove_from_this_target_asks_stops_and_keeps_the_target(self) -> None:
        [row] = _tree([_file("203-0-113-7-5005", FAR)], [{"command": "sirr send meter --port 5005 --host 203.0.113.7", "pid": 4}], [])
        script = f"await handlers['sirr.removeFromTarget']({{ data: {json.dumps(row['children'][0]['data'])} }});"
        no = _commands(script)
        assert no["log"] == [["question", "Remove meter from → 203.0.113.7:5005?",
                              "It sends now: it stops first. runs: sirr saved remove 203-0-113-7-5005 1"]]
        yes = _commands(script, {"yes": True, "saved": [_file("203-0-113-7-5005", FAR)]})
        assert [e[0] for e in yes["log"]] == ["question", "send-stop", "saved-remove", "pending+"]
        assert yes["log"][1][1] == {"pid": 4} and yes["log"][2][1] == {"name": "203-0-113-7-5005", "line": 1}

    def test_remove_this_target_asks_and_stops_its_sends(self) -> None:
        [row] = _tree([_file("203-0-113-7-5005", FAR, FAR2)], [{"command": "sirr send meter --port 5005 --host 203.0.113.7", "pid": 4}], [])
        out = _commands(f"await handlers['sirr.removeTarget']({{ data: {json.dumps(row['data'])} }});", {"yes": True})
        assert out["log"][0] == ["question", "Remove the target → 203.0.113.7:5005 with its 2 protocols?",
                                 "Its sends stop first. runs: sirr saved remove 203-0-113-7-5005"]
        assert [e[0] for e in out["log"]] == ["question", "send-stop", "saved-remove", "pending-"]
        [empty] = _tree([], [], [], [TARGET])
        gone = _commands(f"await handlers['sirr.removeTarget']({{ data: {json.dumps(empty['data'])} }});", {"yes": True})
        assert gone["log"] == [["question", "Remove the target → 203.0.113.7:5005?", "It has no protocol."], ["pending-", "203.0.113.7:5005"]]

    def test_save_of_a_form_of_a_line_writes_its_changes_back(self) -> None:
        state = {"protocol": "meter", "host": "203.0.113.7", "port": "5005", "rate": "20", "rules": "meter", "sets": [],
                 "origin": {"file": "203-0-113-7-5005", "line": 1}}
        saved = [_file("203-0-113-7-5005", FAR, FAR2)]
        script = f"""
          const entry = {{ state: {json.dumps(state)}, form: {{ replace() {{}}, reveal() {{}}, error() {{}} }} }};
          drops.sendPanels.forms.set("send-1", entry);
          await handlers['sirr.saveSendForm']({{ data: {{ key: "send-1" }} }});
          return entry.state.origin;"""
        out = _commands(script, {"saved": saved})
        assert [e[0] for e in out["log"]] == ["saved-add", "saved-remove", "pending-"]
        assert out["log"][0][1]["args"] == ["meter", "--port", "5005", "--host", "203.0.113.7", "--rate", "20"]
        assert out["value"] == {"file": "203-0-113-7-5005", "line": 2}  # the last line of its target now
        # another host: the line goes to that target
        moved = _commands(script.replace('"203.0.113.7"', '"203.0.113.8"'), {"saved": saved})
        assert moved["log"][0][1]["name"] == "203-0-113-8-5005" and moved["log"][1][1] == {"name": "203-0-113-7-5005", "line": 1}
        # a form that is not saved: Save puts it under its target, no name asked
        ad_hoc = _commands(script.replace('{"file": "203-0-113-7-5005", "line": 1}', '"ad hoc"'), {"saved": saved})
        assert [e[0] for e in ad_hoc["log"]] == ["saved-add", "pending-"] and ad_hoc["value"] == {"file": "203-0-113-7-5005", "line": 3}
