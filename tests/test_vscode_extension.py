"""The VS Code extension (docs/DECISIONS.md, D-31): plain JavaScript in ``vscode/``.

Without Node or a bundler in the repository, these tests check what can be checked
statically: the manifest is valid JSON and consistent, every contributed command is
registered in ``extension.js`` or the modules it requires, and every ``.js`` file parses
(with macOS's JavaScriptCore shell when it exists; skipped otherwise)."""
from __future__ import annotations

import json
import re
import subprocess
from datetime import datetime
from pathlib import Path
from typing import Any
from xml.etree import ElementTree

import pytest

from sirr import __version__

VSCODE = Path(__file__).resolve().parent.parent / "vscode"
JSC = Path("/System/Library/Frameworks/JavaScriptCore.framework/Versions/A/Helpers/jsc")
JS_FILES = sorted(VSCODE.rglob("*.js"))


# src/helpers.js (it requires nothing) as `HELPERS`, for the stubs of `require`
# in jsc: the modules read a section header of a rules file with its `sectionHeader`.
HELPERS_JS = ("const HELPERS = (() => { const module = { exports: {} };\n"
              + (VSCODE / "src" / "helpers.js").read_text(encoding="utf-8") + "\nreturn module.exports; })();\n")


def _icon_name(icon):
    """D-44: a command's icon as the codicon it replaces ("$(play)"), from its files under media/icons/ui/."""
    if isinstance(icon, dict):
        return "$(" + Path(icon["dark"]).stem + ")"
    return icon


def _manifest() -> dict:
    return json.loads((VSCODE / "package.json").read_text(encoding="utf-8"))


class TestManifest:
    def test_is_valid_json_with_the_required_fields(self) -> None:
        manifest = _manifest()
        assert manifest["name"] == "sirr"
        assert manifest["publisher"] == "sirr"
        assert manifest["main"] == "./extension.js"
        assert (VSCODE / "extension.js").is_file()
        assert (VSCODE / manifest["contributes"]["viewsContainers"]["activitybar"][0]["icon"]).is_file()
        # the logo: the extension's own icon is its PNG; every view container keeps the monochrome sirr.svg
        assert manifest["icon"] == "media/logo.png" and (VSCODE / "media" / "logo.png").is_file()
        assert (VSCODE / "media" / "logo.png").read_bytes()[:8] == b"\x89PNG\r\n\x1a\n" and (VSCODE / "media" / "logo.svg").is_file()
        containers = manifest["contributes"]["viewsContainers"]
        assert {c["icon"] for rows in containers.values() for c in rows} == {"media/sirr.svg"}
        assert '<img src="media/logo.png" width="128"' in (VSCODE / "README.md").read_text(encoding="utf-8").splitlines()[0]
        assert '<img src="vscode/media/logo.png" width="160"' in (VSCODE.parent / "README.md").read_text(encoding="utf-8").splitlines()[0]

    def test_version_agrees_with_sirr_in_the_first_two_numbers(self) -> None:
        # D-31 rule 4: the extension of 0.20.x goes with SIRR 0.20.x.
        assert _manifest()["version"].split(".")[:2] == __version__.split(".")[:2]

    def test_every_contributed_command_is_registered(self) -> None:
        manifest = _manifest()
        source = "\n".join(path.read_text(encoding="utf-8") for path in JS_FILES)
        commands = [row["command"] for row in manifest["contributes"]["commands"]]
        assert commands and len(set(commands)) == len(commands)
        for command in commands:
            assert re.search(rf'"{re.escape(command)}":|registerCommand\("{re.escape(command)}"', source), f"{command} has no handler"
        # ... and every command a menu or a tree item uses is contributed.
        for row in manifest["contributes"]["menus"]["view/title"] + manifest["contributes"]["menus"]["view/item/context"]:
            assert row["command"] in commands, row
        for used in set(re.findall(r'command: "(sirr\.[a-zA-Z]+)"', source)):
            assert used in commands, used

    def test_views_belong_to_the_sirr_container(self) -> None:
        manifest = _manifest()
        views = manifest["contributes"]["views"]["sirr"]
        assert {view["id"] for view in views} == {"sirr.monitor", "sirr.send", "sirr.recordings", "sirr.protocols"}
        source = (VSCODE / "extension.js").read_text(encoding="utf-8")
        assert "createTreeView(`sirr.${id}`" in source
        for name in ("monitor", "send", "recordings", "protocols"):
            assert f"{name}:" in source

    def test_the_commands_are_contributed(self) -> None:
        commands = {row["command"] for row in _manifest()["contributes"]["commands"]}
        assert {"sirr.openRecording", "sirr.openRecordingExternal", "sirr.openRules", "sirr.openSchema",
                "sirr.openReport"} <= commands

    def test_drag_and_drop_uses_one_mime_type_for_the_protocols_tree(self) -> None:
        # 0.23.1: our own type. Under the tree's type (application/vnd.code.tree.sirr.protocols)
        # VS Code gives its own data first, and a drop on Monitor or Send did nothing.
        dnd = (VSCODE / "src" / "dnd.js").read_text(encoding="utf-8")
        assert 'const MIME = "application/vnd.sirr.protocol-names";' in dnd
        assert "vnd.code.tree" not in dnd.split("const MIME")[1]
        extension = (VSCODE / "extension.js").read_text(encoding="utf-8")
        assert "ProtocolsDragController()" in extension and extension.count("ProtocolsDropController(") == 2

    def test_details_views_live_in_the_secondary_side_bar_with_a_fallback(self) -> None:
        # 0.21.2: one container in the secondary side bar, the same views in an activity bar
        # container for a VS Code without that location; a context key chooses (D-31).
        containers = _manifest()["contributes"]["viewsContainers"]
        secondary = containers["secondarySidebar"]
        assert [c["id"] for c in secondary] == ["sirr-details"] and secondary[0]["when"] == "sirr.secondarySidebar"
        fallback = next(c for c in containers["activitybar"] if c["id"] == "sirr-details-side")
        assert fallback["when"] == "!sirr.secondarySidebar"
        views = _manifest()["contributes"]["views"]
        # D-34: the message is in the session tab; SIRR Details holds extra information.
        # Bytes, then Session (only in the secondary side bar: test_the_bytes_view_in_sirr_details);
        # Rule hits between them (the tab keeps one line of it), in both containers
        assert [v["id"] for v in views["sirr-details"]] == ["sirr.bytes", "sirr.ruleHits", "sirr.sessionInfo"]  # VS Code's Outline only
        assert [v["id"] for v in views["sirr-details-side"]] == ["sirr.ruleHitsSide", "sirr.sessionInfoSide"]
        assert all(v["when"] == "sirr.secondarySidebar" for v in views["sirr-details"])
        assert all(v["when"] == "!sirr.secondarySidebar" for v in views["sirr-details-side"])
        source = (VSCODE / "extension.js").read_text(encoding="utf-8")
        assert '"setContext", "sirr.secondarySidebar"' in source and "SECONDARY_SIDEBAR_SINCE = [1, 106]" in source

    def test_the_session_tab_asks_the_server_through_the_extension(self) -> None:
        # D-34 rule 8: no frame, no address and no token in the page.
        session = (VSCODE / "src" / "session.js").read_text(encoding="utf-8")
        assert "default-src 'none'" in session and "frame-src" not in session and "connect-src" not in session
        assert "retainContextWhenHidden: true" in session and "enableFindWidget: true" in session
        page = (VSCODE / "media" / "session.js").read_text(encoding="utf-8")
        assert "fetch(" not in page and "token" not in page
        assert not (VSCODE / "src" / "webview.js").exists()
        # the menus of the tabs (test_the_menus_in_the_tabs)
        menus = _manifest()["contributes"]["menus"]["webview/context"]
        assert all(m["when"].startswith(("webviewId == 'sirr.session'", "webviewId == 'sirr.field'", "webviewId == 'sirr.together'",
                                         "webviewId == 'sirr.bytes'"))  # Copy as in the Bytes view
                   for m in menus)


class TestSources:
    def test_the_documented_files_exist(self) -> None:
        for name in ("README.md", "CHANGELOG.md", "TESTING.md", "src/server.js", "src/api.js", "src/commands.js"):
            assert (VSCODE / name).is_file(), name

    def test_every_module_is_plain_javascript_with_ts_check(self) -> None:
        for path in JS_FILES:
            text = path.read_text(encoding="utf-8")
            assert text.startswith("// @ts-check"), path
            assert "import " not in text.split("\n", 3)[2] or "require(" in text  # CommonJS, no ESM imports

    @pytest.mark.skipif(not JSC.exists(), reason="needs JavaScriptCore's jsc (macOS)")
    def test_outlines_of_a_rules_file_and_a_schema(self) -> None:
        # details.js runs in jsc with stubs for `vscode`, `path` and `./base`: only the pure
        # outline parsers are called.
        rules = "[header.seq #sequence]\nmin = 0\n; note\nmax = 10\n\n[status.fault]\nexpected = false\n"
        ksy = ("meta:\n  id: demo\nseq:\n  - id: header\n    type: header_t\n  - id: value\n    type: u2\n"
               "types:\n  header_t:\n    seq:\n      - id: seq\n        type: u1\n  other_t:\n    seq:\n      - id: x\n        type: u1\n")
        script = (HELPERS_JS + "const module = { exports: {} }; const require = name => name === 'path' ? { basename: p => p.split('/').pop() } "
                  ": name === 'vscode' ? { EventEmitter: class { get event() { return null; } } } : name.endsWith('helpers') ? HELPERS : { Item: class {} };\n"
                  + (VSCODE / "src" / "views" / "details.js").read_text(encoding="utf-8")
                  + f"\nprint(JSON.stringify([module.exports.rulesOutline({json.dumps(rules)}), module.exports.ksyOutline({json.dumps(ksy)})]));")
        result = subprocess.run([str(JSC), "-e", script], capture_output=True, text=True, timeout=30)
        assert result.returncode == 0, result.stderr or result.stdout
        rules_outline, ksy_outline = json.loads(result.stdout.strip().splitlines()[-1])
        assert [(s["label"], s["detail"], s["line"], [k["label"] for k in s["children"]]) for s in rules_outline] == \
            [("header.seq", "sequence", 0, ["min", "max"]), ("status.fault", "", 5, ["expected"])]
        assert [(t["label"], [(f["label"], f["detail"]) for f in t["children"]]) for t in ksy_outline] == \
            [("seq", [("header", "header_t"), ("value", "u2")]), ("header_t", [("seq", "u1")]), ("other_t", [("x", "u1")])]

    @pytest.mark.skipif(not JSC.exists(), reason="needs JavaScriptCore's jsc (macOS)")
    @pytest.mark.parametrize("path", JS_FILES, ids=lambda p: str(p.relative_to(VSCODE)))
    def test_parses(self, path: Path) -> None:
        # Parse only: `require` and `vscode` are unknown to jsc, so the source is wrapped as a
        # function body and never run.
        script = f"new Function({json.dumps(path.read_text(encoding='utf-8'))}); print('parsed');"
        result = subprocess.run([str(JSC), "-e", script], capture_output=True, text=True, timeout=30)
        assert result.returncode == 0 and "parsed" in result.stdout, result.stderr or result.stdout


@pytest.mark.skipif(not JSC.exists(), reason="needs JavaScriptCore's jsc (macOS)")
def test_the_python_of_the_windows_package_is_found_without_a_setting() -> None:
    # server.js runs in jsc with stubs for `child_process`, `fs`, `path`, `readline` and a
    # fake `process`: only pythonCommand and notFoundHint are called.
    def run(platform: str, env: dict[str, str], setting: str, existing: list[str]) -> list[str]:
        script = (
            "const module = { exports: {} };\n"
            f"const process = {{ platform: {json.dumps(platform)}, env: {json.dumps(env)} }};\n"
            "const require = name => name === 'path' ? { join: (...parts) => parts.join('\\\\') } "
            ": name === 'fs' ? { existsSync: () => false } : {};\n"
            + (VSCODE / "src" / "server.js").read_text(encoding="utf-8")
            + f"\nconst existing = {json.dumps(existing)};"
            f"\nconst python = module.exports.pythonCommand({json.dumps(setting)}, process.env, p => existing.includes(p));"
            "\nprint(JSON.stringify([python, module.exports.notFoundHint(python, process.env)]));"
        )
        result = subprocess.run([str(JSC), "-e", script], capture_output=True, text=True, timeout=30)
        assert result.returncode == 0, result.stderr or result.stdout
        return json.loads(result.stdout.strip().splitlines()[-1])

    local = r"C:\Users\u\AppData\Local"
    packaged = local + r"\Programs\SIRR\python\python.exe"
    # The setting always wins.
    assert run("win32", {"LOCALAPPDATA": local}, r"D:\venv\python.exe", [packaged])[0] == r"D:\venv\python.exe"
    # No setting on Windows: the Windows package's Python when it is installed, not the PATH's.
    assert run("win32", {"LOCALAPPDATA": local}, "", [packaged])[0] == packaged
    # Not installed there: python from PATH, and the message names where to point the setting.
    python, hint = run("win32", {"LOCALAPPDATA": local}, "", [])
    assert python == "python" and packaged in hint and "sirr.python" in hint
    # Elsewhere: python3 from PATH.
    assert run("darwin", {}, "", [])[0] == "python3"


# the forms (src/forms.js) and the helpers, run in jsc -----------------------

def _jsc(source: str, expression: str) -> object:
    """Run a module that needs no `require` in jsc and return `expression` as JSON."""
    script = "const module = { exports: {} };\n" + source + f"\nprint(JSON.stringify({expression}));"
    result = subprocess.run([str(JSC), "-e", script], capture_output=True, text=True, timeout=30)
    assert result.returncode == 0, result.stderr or result.stdout
    return json.loads(result.stdout.strip().splitlines()[-1])


FORMS = VSCODE / "src" / "forms.js"


@pytest.mark.skipif(not JSC.exists(), reason="needs JavaScriptCore's jsc (macOS)")
class TestForms:
    def run(self, expression: str) -> object:
        return _jsc(FORMS.read_text(encoding="utf-8"), f"(F => {expression})(module.exports)")

    def test_the_send_command_line_is_the_one_the_control_api_runs(self) -> None:
        from sirr.report.control import send_arguments
        from sirr.run.runspec import command_line

        states = [
            {"protocol": "meter", "port": "6000", "host": "127.0.0.1", "rules": "meter", "rate": "10", "count": "", "invalid": "0",
             "truncate": "0", "seed": "", "wild": False, "keep": False, "sets": []},
            {"protocol": "meter", "port": " 6000 ", "host": "203.0.113.7", "rules": "bench", "rate": "2.5", "count": "100",
             "invalid": "10", "truncate": "25", "seed": "7", "wild": True, "keep": True,
             "sets": [{"f": "pump.mode", "v": "ON"}, {"f": "counter", "v": ""}, {"f": "items[*].value", "v": " 3 "}]},
        ]
        for state in states:
            body, command = self.run(f"[F.sendBody({json.dumps(state)}), F.sendCommand({json.dumps(state)})]")  # type: ignore[misc]
            assert command == command_line(["send", *send_arguments(body)])
        assert command == ("sirr send meter --port 6000 --host 203.0.113.7 --rules bench --rate 2.5 --count 100 --invalid 10 "
                           "--truncate 25 --seed 7 --set pump.mode=ON --set 'items[*].value=3' --wild --keep")

    def test_a_saved_send_line_fills_the_form_and_gives_the_same_line_back(self) -> None:
        words = ["meter", "--port", "6000", "--host", "203.0.113.7", "--rules", "bench", "--count", "5", "--set", "a.b=x=1", "--wild"]
        state, back = self.run(f"[F.sendStateOfArgs({json.dumps(words)}), F.sendWords(F.sendStateOfArgs({json.dumps(words)}))]")  # type: ignore[misc]
        assert state["protocol"] == "meter" and state["host"] == "203.0.113.7" and state["sets"] == [{"f": "a.b", "v": "x=1"}]
        assert back == words

    def test_listen_form_command_and_request(self) -> None:
        d = {"protocol": "meter", "port": "5007", "rules": "bench", "save": " lab "}
        assert self.run(f"[F.listenCommand({json.dumps(d)}), F.listenBody({json.dumps(d)})]") == [
            "sirr run meter --port 5007 --rules bench --save lab",
            {"protocols": ["meter"], "ports": [5007], "rules": "bench", "save": "lab"}]
        # no protocol: the datagrams as bytes; a line of a saved run: --save of that run
        assert self.run('F.listenCommand({protocol: "", port: "", rules: "x", into: "lab"})') == "sirr run --port PORT --save lab"
        assert self.run('F.listenBody({protocol: "meter", port: "5005", rules: "meter"})') == {"protocols": ["meter"], "ports": [5005]}

    def test_listen_form_with_several_protocols(self) -> None:
        # D-43 point 1: sirr run meter status --port 5005, as the control API builds it
        from sirr.report.control import run_arguments
        from sirr.run.runspec import command_line

        d = {"chosen": ["meter", "status"], "port": "5005", "rules": ""}
        command, body = self.run(f"[F.listenCommand({json.dumps(d)}), F.listenBody({json.dumps(d)})]")  # type: ignore[misc]
        assert command == "sirr run meter status --port 5005" == command_line(["run", *run_arguments(body)])
        assert body == {"protocols": ["meter", "status"], "ports": [5005]}
        assert self.run('F.listenBody({chosen: ["meter", "status"], port: "5005", rules: "bench", save: "lab"})') == \
            {"protocols": ["meter", "status"], "ports": [5005], "rules": "bench", "save": "lab"}
        assert self.run('F.listenCommand({chosen: [], port: "5005", rules: "x"})') == "sirr run --port 5005"  # D-23
        protocols = [{"name": "meter", "rules": ["bench", "meter"]}, {"name": "status", "rules": ["bench", "night", "status"]},
                     {"name": "weather", "rules": ["weather"]}]
        # the rules files: one protocol its own; several "each protocol's own" and the names every one has
        assert self.run(f'F.listenRulesChoices({{protocols: {json.dumps(protocols)}, chosen: ["meter"]}})') == \
            [["bench", "bench.rules.ini"], ["meter", "meter.rules.ini"]]
        assert self.run(f'F.listenRulesChoices({{protocols: {json.dumps(protocols)}, chosen: ["meter", "status"]}})') == \
            [["", "each protocol's own"], ["bench", "bench.rules.ini"]]
        assert self.run(f'F.listenRulesChoices({{protocols: {json.dumps(protocols)}, chosen: ["meter", "weather"]}})') == []
        # "+ add a protocol…" adds one (the rules file back to the default); ✕ removes one
        merged = self.run('F.mergeListenValues({chosen: ["meter"], rules: "bench", port: "1"}, {add: "status", rules: "bench", port: "5005", save: ""})')
        assert merged == {"chosen": ["meter", "status"], "rules": "", "port": "5005", "save": ""}
        assert self.run('F.mergeListenValues({chosen: ["meter", "status"], rules: ""}, {add: "", rules: "bench", port: "5005"})')["rules"] == "bench"
        assert self.run('F.mergeListenValues({protocol: "meter"}, {add: "meter", port: "5005"})')["chosen"] == ["meter"]  # no protocol twice
        assert self.run('F.removeListenProtocol({chosen: ["meter", "status"], rules: "bench"}, "meter")') == {"chosen": ["status"], "rules": ""}
        page = self.run(f'F.listenForm({{protocols: {json.dumps(protocols)}, chosen: ["meter", "status"], port: "5005", rules: ""}}, "n")')
        for text in ('<span class="chip">meter<button data-act="remove" data-arg="meter"', 'data-arg="status"', 'aria-label="Remove status"',
                     '<select data-k="add" aria-label="Add a protocol"><option value="" selected>+ add a protocol…</option><option value="weather">weather</option></select>',
                     "each protocol&#39;s own", "runs: sirr run meter status --port 5005"):
            assert text in page, text
        assert '<option value="meter">' not in page  # a chosen protocol is not offered again
        assert "(none: show the datagrams as bytes)" not in page

    def test_problems_ports_and_names(self) -> None:
        assert self.run('["5005", "0", "65536", "x", " 7 "].map(F.isPort)') == [True, False, False, False, True]
        assert self.run('F.sendProblem({port: "70000"})').startswith("Port:")
        assert self.run('F.sendProblem({port: "6000", rate: "0"})').startswith("Messages per second")
        assert self.run('F.sendProblem({port: "6000", rate: "10", count: "x"})').startswith("Stop after")
        assert self.run('F.sendProblem({port: "6000", rate: "10", count: "", invalid: "0"})') == ""
        assert self.run('["lab", "lab-b_2", "-x", "a b", ""].map(n => F.NAME.test(n))') == [True, True, False, False, False]

    def test_preview_columns_put_fixed_fields_and_rule_fields_first(self) -> None:
        rows = [{"values": {"a": 1, "counter": 2, "items[0].value": 3, "items[1].value": 4, "mode": 5, "z": 6, "y": 7}}]
        assert self.run(f'F.previewColumns({json.dumps(rows)}, ["items[*].value#temp", "counter"], [{{f: "mode", v: "1"}}], 4)') == \
            ["mode", "items[0].value", "items[1].value", "counter"]

    def test_where_the_messages_go(self) -> None:
        runs = [{"port": 5005, "protocol": "meter"}]
        assert "listens on this computer (meter)" in self.run(f'F.destNote({{protocol: "meter", host: "127.0.0.1", port: "5005"}}, {json.dumps(runs)})')
        assert "Nothing on this computer listens on udp/6000" in self.run(f'F.destNote({{protocol: "meter", host: "localhost", port: "6000"}}, {json.dumps(runs)})')
        assert "To another computer" in self.run(f'F.destNote({{protocol: "meter", host: "203.0.113.7", port: "5005"}}, {json.dumps(runs)})')

    def test_the_send_page_has_every_field(self) -> None:
        state = {"protocol": "meter", "sourceFile": "meter.hexpat", "rulesFiles": ["bench", "meter"], "rules": "meter", "host": "127.0.0.1",
                 "port": "6000", "rate": "10", "count": "", "invalid": "0", "truncate": "0", "seed": "", "wild": False, "keep": False,
                 "sets": [{"f": "counter", "v": "1"}], "fields": ["counter", "mode"], "origin": "ad hoc", "sending": None,
                 "preview": {"rows": [{"number": 1, "kind": "truncated", "note": "cut after 3 of 9 bytes", "values": {}}]}}
        page = self.run(f'F.sendForm({json.dumps(state)}, "n0nce")')
        for text in ("Host", "Port", "Messages per second", "Rules and amount", "Stop after",
                     "Testing", "Every Nth message breaks one rule", "Every Nth message is cut short", "Values", "Steady, as a device sends",
                     "Wild: a new random value", "Seed", "Also keep every sent message", "Fixed fields", "+ Fix a field",
                     "runs: <code id=\"cmd\">sirr send meter --port 6000 --set counter=1</code>", "The next messages (preview)",
                     "▷ Start sending", 'data-act="saveto"', ">Save</button>", "meter.rules.ini", "bench.rules.ini", "✗ cut short",
                     "script-src 'nonce-n0nce'"):
            assert text in page, text
        assert page.count("<script") == 1 and "<details" not in page  # every setting always in view
        # a saved send's line has no Save while it is the line; a running send has Stop
        line = "meter --port 6000 --set counter=1"
        sending = self.run(f'F.sendForm({json.dumps({**state, "origin": {"file": "bench", "line": 2}, "savedLine": line, "sending": {"pid": 77}})}, "n")')
        assert 'data-act="saveto"' not in sending and "saved send bench, line 2" in sending and "■ Stop sending" in sending and "process 77" in sending
        # another rate (or any setting of More) and Save writes it back to its line
        changed = self.run(f'F.sendHead({json.dumps({**state, "origin": {"file": "bench", "line": 2}, "savedLine": line, "rate": "20"})})')
        assert 'data-act="saveto" title="Save these settings to its line, under → 127.0.0.1:6000">Save</button>' in changed

    def test_the_dialogs_have_every_field(self) -> None:
        protocols = [{"name": "meter", "rules": ["bench", "meter"]}, {"name": "status", "rules": ["status"]}]
        listen = self.run(f'F.listenForm({{protocols: {json.dumps(protocols)}, protocol: "meter", port: "5007", savedNames: ["lab"]}}, "n")')
        for text in ("Listen on a port", "Protocols", "+ add a protocol…", "Port", "Rules file", "bench.rules.ini",
                     "Also save to a saved run", "runs: sirr run meter --port 5007", ">Start<", ">Cancel<"):
            assert text in listen, text
        line = self.run(f'F.listenForm({{protocols: {json.dumps(protocols)}, protocol: "", port: "5008", into: "lab"}}, "n")')
        assert "Add a line to lab" in line and "Save and start" in line and "Rules file" not in line and "Also save" not in line
        assert "(none: show the datagrams as bytes)" in line
        send_to = self.run(f'F.sendToForm({{protocols: {json.dumps(protocols)}, protocol: "status", host: "127.0.0.1", port: ""}}, "n")')
        for text in ("Send to a host and port", "Protocol", "Host", "Port", ">Open<", "sirr send status --port PORT"):
            assert text in send_to, text
        for kind, texts in {
            "copyProtocol": ("Copy protocol meter", "Name of the new protocol", "runs: sirr protocol copy meter lab", ">Create<"),
            "newRules": ("New rules file of meter", "Copy of", "bench.rules.ini", "runs: sirr rules copy meter lab --from bench"),
            "addProtocol": ("Add a protocol", "File (.hexpat or .ksy)", "Browse…", "runs: sirr protocol add C:\\inbox\\g.hexpat --name lab", ">Add<",
                            "SIRR makes the parser and a rules file for lab. Nothing listens yet."),
        }.items():
            d = {"kind": kind, "protocol": "meter", "rules": ["bench", "meter"], "from": "bench", "name": "lab", "names": ["lab"],
                 "what": "meter --port 5007", "file": "C:\\inbox\\g.hexpat"}
            page = self.run(f"F.nameForm({json.dumps(d)}, 'n')")
            for text in texts:
                assert text.replace("&", "&amp;") in page or text in page, (kind, text)

    def test_text_is_escaped(self) -> None:
        page = self.run('F.nameForm({kind: "copyProtocol", protocol: "<b>", name: "\\"x"}, "n")')
        assert "<b>" not in page.split("<body")[1] and "&lt;b&gt;" in page and "&quot;x" in page


@pytest.mark.skipif(not JSC.exists(), reason="needs JavaScriptCore's jsc (macOS)")
def test_run_names_ports_and_the_next_port() -> None:
    helpers = (VSCODE / "src" / "helpers.js").read_text(encoding="utf-8")
    assert _jsc(helpers, '["meter@5005", "port-6000-unmatched", "meter", "a@b@7"].map(module.exports.portOfRun)') == [5005, 6000, None, 7]
    assert _jsc(helpers, 'module.exports.firstRunPerPort(["meter@5005", "status@5005", "meter@5006", "port-5007-unmatched"])') == \
        ["meter@5005", "meter@5006", "port-5007-unmatched"]
    assert _jsc(helpers, "module.exports.nextPort([], [])") == 5005
    assert _jsc(helpers, 'module.exports.nextPort([{port: 5005}], [{lines: [{args: ["meter", "--port", "5006,5009"]}]}])') == 5010


def test_the_form_commands_menus_and_setting() -> None:
    manifest = _manifest()
    commands = {row["command"] for row in manifest["contributes"]["commands"]}
    assert {"sirr.openLive", "sirr.openSendLine", "sirr.openSendForm", "sirr.addProtocol", "sirr.copyProtocol",
            "sirr.newRulesFile", "sirr.updateProtocol", "sirr.deleteProtocol"} <= commands
    items = manifest["contributes"]["menus"]["view/item/context"]
    # Copy is in the protocol's menu only; the live view is the first item of a run's menu
    assert any(r["command"] == "sirr.copyProtocol" for r in items)
    assert not any(r["command"] == "sirr.copyProtocol" and r["group"].startswith("inline") for r in items)
    assert any(r["command"] == "sirr.openLive" and r["when"].endswith("viewItem == running-adhoc") for r in items)
    assert any(r["command"] == "sirr.addProtocol" and r["when"] == "view == sirr.protocols"
               for r in manifest["contributes"]["menus"]["view/title"])
    setting = manifest["contributes"]["configuration"]["properties"]["sirr.openLiveOnStart"]
    assert setting["type"] == "boolean" and setting["default"] is True
    # the status bar item opens the live view; the delete asks in a modal message
    assert 'status.command = "sirr.openLive"' in (VSCODE / "extension.js").read_text(encoding="utf-8")
    commands_js = (VSCODE / "src" / "commands.js").read_text(encoding="utf-8")
    assert '"protocol-delete"' in commands_js and "{ modal: true, detail: `runs: sirr protocol delete" in commands_js
    # every webview of the forms allows only its own nonce'd script
    assert "script-src 'nonce-${esc(nonce)}'" in FORMS.read_text(encoding="utf-8")


@pytest.mark.skipif(not JSC.exists(), reason="needs JavaScriptCore's jsc (macOS)")
def test_words_are_quoted_as_shlex_join_quotes_them() -> None:
    import shlex

    words = ["meter", "a b", "items[*].value=3", "it's", "", "x@y:1,2/3%+=-", "é"]
    assert _jsc(FORMS.read_text(encoding="utf-8"), f"module.exports.shellJoin({json.dumps(words)})") == shlex.join(words)



@pytest.mark.skipif(not JSC.exists(), reason="needs JavaScriptCore's jsc (macOS)")
def test_words_are_quoted_and_read_as_python_writes_them_on_each_platform() -> None:
    # sirr.run.runspec.command_line: shlex.join elsewhere, PowerShell's doubled quote on Windows;
    # shellWords/runWords read each back, and on Windows also a line of an older SIRR ('"'"').
    from sirr.run.runspec import command_line

    words = ["run", "meter", r"C:\Users\O'Brien\alpha.ksy", r"C:\my data\a.ksy", "#3", "5005,5006",
             "items[*].value=3", "", "it\u2019s", "x@y:1,2/3%+=-"]
    forms = FORMS.read_text(encoding="utf-8")
    for windows in (True, False):
        flag = json.dumps(windows)
        line = _jsc(forms, f"module.exports.shellJoin({json.dumps(['sirr', *words])}, {flag})")
        assert line == command_line(words, windows=windows)
        read = _run_jsc(_STUBS + f"print(JSON.stringify([HELPERS.shellWords({json.dumps(line)}, {flag}), "
                                 f"HELPERS.runWords({json.dumps(line)}, {flag})]));")
        assert read == [["sirr", *words], words[1:]]
    # what SIRR wrote on Windows before PowerShell quotes (a typographic quote ends a word in PowerShell)
    words_older = [w for w in words if "\u2019" not in w]
    older = command_line(words_older, windows=False)
    assert _run_jsc(_STUBS + f"print(JSON.stringify(HELPERS.shellWords({json.dumps(older)}, true)));") == ["sirr", *words_older]
    # the default is the platform the extension runs on (not Windows here)
    assert _jsc(forms, "module.exports.shellJoin([\"O'B\"])") == """'O'"'"'B'"""


def _run_jsc(script: str) -> Any:
    result = subprocess.run([str(JSC), "-e", script], capture_output=True, text=True, timeout=30)
    assert result.returncode == 0, result.stderr or result.stdout
    return json.loads(result.stdout.strip().splitlines()[-1])


_STUBS = ("const module = { exports: {} };\n" + HELPERS_JS +
          "const require = name => name === 'path' ? { basename: p => p.split('/').pop() } "
          ": name === 'vscode' ? { EventEmitter: class { get event() { return null; } } } : name.endsWith('helpers') ? HELPERS : {};\n")


class TestRulesPreviewAndOutlines:
    """The rules preview and the outlines: manifest, and the pure functions in jsc."""

    def test_the_preview_command_is_on_the_editor_title_of_a_rules_file(self) -> None:
        manifest = _manifest()
        command = next(c for c in manifest["contributes"]["commands"] if c["command"] == "sirr.openRulesPreview")
        assert command["title"] == "SIRR: Open Rules Preview to the Side" and _icon_name(command["icon"]) == "$(open-preview)"
        (title,) = [m for m in manifest["contributes"]["menus"]["editor/title"] if m["command"] == "sirr.openRulesPreview"]
        assert title["command"] == "sirr.openRulesPreview" and title["group"] == "navigation"
        assert "resourceFilename =~ /\\.rules\\.ini$/" in title["when"]
        extension = (VSCODE / "extension.js").read_text(encoding="utf-8")
        assert "registerSymbols(context, outlines)" in extension and "outlines.attach(api)" in extension

    @pytest.mark.skipif(not JSC.exists(), reason="needs JavaScriptCore's jsc (macOS)")
    def test_the_preview_renders_tables_gaps_and_lines(self) -> None:
        answer = {"ok": True, "rules": 2, "problems": [{"line": 1, "severity": "info", "section": "a", "message": "x"}],
                  "tables": [{"field": "status.active", "columns": ["status.mode"], "rows": [
                      {"rule": "status.active#run", "cells": {"status.mode": "== running"}, "expected": ["true"], "min": None,
                       "max": None, "never_decreases": False, "when": None, "line": 1}],
                      "gaps": [{"status.mode": "== <idle>"}], "gaps_more": 2},
                      {"field": "num_samples", "columns": [], "rows": [
                          {"rule": "num_samples", "cells": {}, "expected": [], "min": None, "max": 8,
                           "never_decreases": False, "when": None, "line": 5}], "gaps": [], "gaps_more": 0}]}
        model = {"answer": answer, "title": "demo.rules.ini", "command": "sirr rules check demo --table --json",
                 "unsaved": True, "current": "num_samples"}
        script = (_STUBS + (VSCODE / "src" / "preview.js").read_text(encoding="utf-8") +
                  f"\nconst m = module.exports; const html = m.renderPreview({json.dumps(model)});"
                  "\nprint(JSON.stringify([html, m.fieldAtLine('; x\\n[a.b #l]\\nmin = 1\\n\\n[c]\\n', 3), m.fieldAtLine('; x\\n[a]', 0),"
                  " m.commandOf({protocol: 'p', name: 'q'}), m.commandOf({protocol: 'p', name: 'p'}),"
                  " m.previewHtml('N', 'S').includes(\"script-src 'nonce-N'\"), m.DEBOUNCE_MS]));")
        html, field, none, other, own, csp, debounce = _run_jsc(script)
        assert "Decision table · <span class=\"mono\">status.active</span>" in html
        assert '<tr class="rule" data-line="1"' in html and "#run" in html and "== running" in html
        assert '<tr class="gap" data-line="1"' in html and "== &lt;idle&gt;" in html and "not checked" in html
        assert "… and 2 more gaps" in html and "⚠ 3 gaps" in html and 'class="badge">3<' in html
        assert 'class="dt current" id="t1" data-field="num_samples"' in html and "unsaved text" in html
        assert '<span class="state ok">OK</span> 2 rules active' in html and "OK:" not in html and "1 note" in html
        assert '<div class="wrap frame"><table>' in html
        assert (field, none) == ("a.b", None)
        assert other == ["rules", "check", "p", "--rules", "q", "--table", "--json"] and "--rules" not in own
        assert csp and debounce == 500

    @pytest.mark.skipif(not JSC.exists(), reason="needs JavaScriptCore's jsc (macOS)")
    def test_the_state_is_a_pill_at_the_start_of_the_line(self) -> None:
        """D-54: green "OK" before "N rules active", red with the problems
        or the error; the warnings stay pale after it. The page's colours come from the theme."""
        base = {"title": "demo.rules.ini", "command": "sirr rules check demo --table --json", "unsaved": False, "current": None}
        answers = [{"ok": True, "rules": 1, "problems": [{"line": 2, "severity": "warning", "section": "a", "message": "w"}], "tables": []},
                   {"ok": False, "rules": 0, "problems": [{"line": 3, "severity": "error", "section": "a", "message": "x"},
                                                          {"line": 4, "severity": "error", "section": "b", "message": "y"}], "tables": None},
                   {"error": "sirr: no protocol <p>", "tables": None}]
        models = [dict(base, answer=answer) for answer in answers]
        script = (_STUBS + (VSCODE / "src" / "preview.js").read_text(encoding="utf-8") +
                  f"\nconst m = module.exports; print(JSON.stringify([...{json.dumps(models)}.map(m.renderPreview), m.previewHtml('N', 'S')]));")
        ok, problems, error, page = _run_jsc(script)
        assert '<div class="sub"><span class="state ok">OK</span> 1 rule active <span class="muted">(1 warning: see Problems after a save)</span>' in ok
        assert '<span class="state bad">2 problems found</span>' in problems and 'data-line="3"' in problems and "state ok" not in problems
        assert '<span class="state bad">sirr: no protocol &lt;p&gt;</span>' in error
        style = page[page.index("<style>"):page.index("</style>")]
        assert ".state.ok {" in style and ".state.bad {" in style and "--vscode-contrastBorder" in style
        # a fixed colour only as the fallback of a theme variable
        assert all("var(--vscode-" in line for line in style.splitlines() if re.search(r"#[0-9a-fA-F]{3,8}\b", line))

    @pytest.mark.skipif(not JSC.exists(), reason="needs JavaScriptCore's jsc (macOS)")
    def test_tables_answers_and_outline_symbols(self) -> None:
        script = ("const module = { exports: {} }; const require = name => name === 'vscode' ? { EventEmitter: class { get event() { return null; } } } "
                  ": name === 'child_process' ? {} : {};\n"
                  + "const rules = (() => {" + (VSCODE / "src" / "rules.js").read_text(encoding="utf-8")
                  + "\nreturn module.exports; })(); module.exports = {};\n"
                  + "const o = (() => {" + (VSCODE / "src" / "outline.js").read_text(encoding="utf-8")
                  + "\nreturn module.exports; })();"
                  "\nprint(JSON.stringify([rules.parseTables('{\"ok\": true, \"rules\": 1, \"problems\": [], \"tables\": []}', '', ''),"
                  " rules.parseTables('', 'sirr: no protocol', 'failed'),"
                  " o.normalize([{name: 'S', kind: 'struct', line: 2, end: 3, children: [{name: 'f', kind: 'field', line: 9}]}], 5),"
                  " o.iconOf('field', 'unsupported'), o.iconOf('gap', 'gap'), o.iconOf('enum', null), o.symbolKindName('enum-member'),"
                  " ['a.hexpat', 'b.KSY', 'p/x.rules.ini', 'x.ini'].map(o.outlined)]));")
        ok, failed, symbols, unsupported, gap, enum, kind, outlined = _run_jsc(script)
        assert ok == {"ok": True, "rules": 1, "problems": [], "tables": [], "error": None}
        assert failed["error"] == "sirr: no protocol" and failed["tables"] is None
        # 0-based lines, kept inside the document, the parent grown to hold its child.
        assert symbols == [{"name": "S", "detail": "", "kind": "struct", "state": None, "line": 1, "end": 4, "children": [
            {"name": "f", "detail": "", "kind": "field", "state": None, "line": 4, "end": 4, "children": []}]}]
        assert unsupported == {"id": "error", "color": "errorForeground"}
        assert gap == {"id": "warning", "color": "editorWarning.foreground"} and enum["id"] == "symbol-enum"
        assert kind == "EnumMember" and outlined == [True, True, True, False]


@pytest.mark.skipif(not JSC.exists(), reason="needs JavaScriptCore's jsc (macOS)")
def test_the_session_tab_pure_functions() -> None:
    # media/session.js runs in jsc without acquireVsCodeApi: only its pure functions load.
    script = ("const module = { exports: {} };\n" + (VSCODE / "media" / "session.js").read_text(encoding="utf-8") + """
const m = module.exports;
const buffer = new ArrayBuffer(13 * 3), dv = new DataView(buffer);
[10, 20, 30].forEach((t, i) => dv.setFloat64(8 * i, t, true));
[5, 6, 7].forEach((n, i) => dv.setUint32(24 + 4 * i, n, true));
[0, 1, 2].forEach((s, i) => dv.setUint8(36 + i, s));
const cols = m.indexColumns(buffer, 3);
const status = Uint8Array.from([0, 1, 0, 2, 3, 0]);
print(JSON.stringify({
  cols: [Array.from(cols.ts), Array.from(cols.length), Array.from(cols.status), cols.count],
  big: m.parseExactJson('{"a":12345678901234567890,"b":1.5,"c":"x 99999999999999999999"}'),
  all: m.visibleOf(status, 6, "all", {1: true, 2: true, 3: true}, null),
  anom: Array.from(m.visibleOf(status, 6, "anom", {1: true, 2: false, 3: true}, null)),
  rule: Array.from(m.visibleOf(status, 6, "all", {}, [4, 1, 9])),
  ruleTyped: Array.from(m.visibleOf(status, 6, "all", {}, Uint32Array.from([1, 4, 9]))),
  pages: (() => {  // a rule's messages in pages, added in order and each once
    const store = m.ruleStore("k");
    m.addPage(store, {messages: [1, 4], from: 0, to: 5, count: 3, total: 9});
    const first = [Array.from(store.list.subarray(0, store.n)), store.to, store.done];
    m.addPage(store, {messages: [4, 7, 8], from: 5, to: 9, count: 5, total: 9});
    for (let k = 0; k < 600; k++) m.addPage(store, {messages: [10 + k], from: 9 + k, to: 10 + k, count: 5, total: 700});
    return [first, Array.from(store.list.subarray(0, 6)), store.n, store.to, store.count, store.done, store.list.length >= store.n];
  })(),
  queries: [m.ruleQuery({rule: "v · 9: above maximum 5"}), m.ruleQuery({field: "samples[*].value", when: null}),
            m.ruleQuery({field: "status.mode", when: "a == 1"})],
  // Review: at most `limit` messages, the latest: pages from the end, then new ones.
  latest: (() => {
    const store = m.ruleStore("k", 5), seen = [];
    const state = () => [Array.from(store.list.subarray(0, store.n)), store.from, store.to, m.ruleNote(store)];
    m.addLatest(store, {messages: [30, 31, 35], from: 29, to: 40, count: 12, messageCount: 9, total: 40}); seen.push(state());
    m.addLatest(store, {messages: [10, 20, 25], from: 0, to: 29, count: 12, messageCount: 9, total: 40}); seen.push(state());
    m.addPage(store, {messages: [41, 44], from: 40, to: 45, count: 14, messageCount: 11, total: 45}); seen.push(state());
    const all = m.ruleStore("a", 10);
    m.addLatest(all, {messages: [3, 4], from: 0, to: 9, count: 2, messageCount: 2, total: 9});
    return [seen, m.ruleNote(all), store.list.length <= 5 + 2 || store.list.length <= 256, m.RULE_LIMIT];
  })(),
  delta: (() => { const d = m.deltaOf({field: "f", changed: [1, 2, 3, 4], total: 9}, 3); return [Array.from(d.set), d.total, m.deltaOf(null)]; })(),
  rows: [m.rowSummary(1, {w: "v: max 10", wn: 3}), m.rowSummary(2, {e: "eof: 3 bytes"}), m.rowSummary(3, null),
         m.rowSummary(0, {c: ["a", "b"], cn: 5}), m.rowSummary(0, {first: true}), m.rowSummary(0, {c: [], cn: 0})],
  leaves: m.leaves({a: {b: 1, e: {name: "ON", value: 1}}, l: [{x: 2}, {x: 3}], z: [], _raw: "00"}),
  next: [m.nextAnomaly(status, 6, 0, 1, {1: true, 2: true, 3: true}, null), m.nextAnomaly(status, 6, 1, 1, {1: true, 2: false, 3: true}, null),
         m.nextAnomaly(status, 6, 4, -1, {1: true, 2: true, 3: true}, null), m.nextAnomaly(status, 6, 4, 1, {1: true}, null),
         m.nextAnomaly(status, 6, 2, 1, {}, Uint32Array.from([1, 4]))],
  near: [m.nearestTs(Float64Array.from([10, 20, 30]), 3, 24), m.nearestTs(Float64Array.from([10, 20, 30]), 3, 26)],
}));
""")
    result = subprocess.run([str(JSC), "-e", script], capture_output=True, text=True, timeout=30)
    assert result.returncode == 0, result.stderr or result.stdout
    got = json.loads(result.stdout.strip().splitlines()[-1])
    assert got["cols"] == [[10, 20, 30], [5, 6, 7], [0, 1, 2], 3]
    assert got["big"] == {"a": "12345678901234567890", "b": 1.5, "c": "x 99999999999999999999"}
    assert got["all"] is None and got["anom"] == [1, 4] and got["rule"] == [1, 4] and got["ruleTyped"] == [1, 4]
    first, start, n, to, count, done, room = got["pages"]
    assert first == [[1, 4], 5, False] and start == [1, 4, 7, 8, 10, 11] and n == 604 and to == 609
    assert count == 5 and done is False and room
    assert got["queries"] == [{"rule": "v · 9: above maximum 5"}, {"field": "samples[*].value", "when": ""},
                              {"field": "status.mode", "when": "a == 1"}]
    seen, all_note, small, limit = got["latest"]
    assert seen[0] == [[30, 31, 35], 29, 40, "the latest 3 of 9 messages of this rule"]
    assert seen[1] == [[20, 25, 30, 31, 35], 20, 40, "the latest 5 of 9 messages of this rule"]  # the limit: 10 left out
    assert seen[2] == [[30, 31, 35, 41, 44], 30, 45, "the latest 5 of 11 messages of this rule"]  # the oldest went
    assert all_note == "" and small and limit == 1_000_000
    assert got["delta"] == [[2, 3, 4], 9, None]
    assert got["rows"] == [["w", "⚠", "v: max 10  (+2)"], ["e", "✗", "eof: 3 bytes"], ["u", "≠", "another message type (unmatched)"],
                           ["", "", "a, b  +3"], ["", "", "the first message"], ["", "", ""]]
    assert got["leaves"] == {"a.b": 1, "a.e": {"name": "ON", "value": 1}, "l[0].x": 2, "l[1].x": 3, "z": "[]"}
    assert got["next"] == [1, 4, 3, -1, 4]
    assert got["near"] == [1, 2]


@pytest.mark.skipif(not JSC.exists(), reason="needs JavaScriptCore's jsc (macOS)")
def test_the_field_view_and_as_anomalies() -> None:
    # media/field.js's pure functions; media/session.js counts a field's changes
    # as anomalies (the Anomalies filter and n/N).
    field = (VSCODE / "media" / "field.js").read_text(encoding="utf-8")
    session = (VSCODE / "media" / "session.js").read_text(encoding="utf-8")
    script = ("const module = { exports: {} };\n(function () {\n" + field + "\n})();\nconst F = module.exports; module.exports = {};\n(function () {\n"
              + session + "\n})();\n" + """
const S = module.exports;
const lanes = Array.from({length: 14}, (_, i) => ({key: "v" + i, number: i, counts: [i, 0], total: i + 1, warned: 0}));
const status = Uint8Array.from([0, 1, 0, 0, 0]);
print(JSON.stringify({
  lanes: F.chartLanes({lanes, other: [0, 0], totals: {other: 0}}).map(l => [l.key, l.total]),
  struct: F.changeLanes({counts: [0, 0], fields: [{path: "s.a", relative: "a", changes: 3, counts: [1, 2]}, {path: "s.b", relative: "b", changes: 0, counts: [0, 0]}]}).map(l => l.key),
  limits: [F.chartLimits(null), F.chartLimits({min: 1, max: 5}), F.chartLimits({min: 1, conditional: [{when: "x"}]})],
  short: F.shortChange("inner", "inner.flags 0 → 1, inner.mode 3 → 4"),
  summary: F.chartSummary({kind: "band", low: 1, high: 2.5, lanes: [], rules: {min: 0, max: 5, expected: [], conditional: [{min: 1, when: "m == A"}]},
                           totals: {withValue: 3, messages: 4, values: 3, other: 0, warned: 1, structs: 0}}),
  anom: Array.from(S.visibleOf(status, 5, "anom", {1: true}, null, new Set([3]))),
  next: [S.nextAnomaly(status, 5, 1, 1, {1: true}, null, new Set([3])), S.nextAnomaly(status, 5, 3, 1, {1: true}, null, new Set([3]))],
  // the changes listed, older pages before them, and the message numbers in pages.
  list: (() => {
    const chart = (list, listFrom, messages) => ({changes: {list, listFrom}, totals: {messages}});
    const a = F.mergeList(null, chart([[5, 50, "a"], [8, 80, "b"]], 5, 10));
    const b = F.mergeList(a, chart([[8, 80, "b"], [12, 120, "c"]], 8, 14));  // the new list reaches the old: kept
    const c = F.mergeList(b, chart([[30, 300, "d"]], 30, 31));  // a gap: only the new list
    const d = F.mergeList(b, chart([[2, 20, "z"]], 2, 3));  // fewer messages (numbered again): the new list
    const e = F.olderPage(b, {list: [[1, 10, "y"], [3, 30, "x"]], from: 1, to: 5});
    return [b, c, d.entries.length, e.entries.map(([n]) => n), e.from];
  })(),
  changed: (() => {
    const store = F.changedStore("k", 3), seen = [];
    F.addLatestChanged(store, {changed: [7, 8], from: 6, to: 9, count: 9, changes: 6}); seen.push([store.numbers.slice(), store.from, F.changedNote(store)]);
    F.addLatestChanged(store, {changed: [1, 2, 5], from: 0, to: 6, count: 9, changes: 6}); seen.push([store.numbers.slice(), store.from, F.changedNote(store)]);
    F.addChanged(store, {changed: [9, 11], from: 9, to: 12, count: 12, changes: 8}); seen.push([store.numbers.slice(), store.from, store.to, store.done]);
    return seen;
  })(),
  // the list of changes: at most `limit` entries, the latest; then no more older ones
  capped: (() => {
    const list = {entries: [[8, 80, "b"], [9, 90, "c"]], from: 8, to: 10};
    const older = F.olderPage(list, {list: [[2, 20, "x"], [5, 50, "y"], [6, 60, "z"]], from: 0, to: 8}, 3);
    const merged = F.mergeList(older, {changes: {list: [[9, 90, "c"], [12, 120, "d"]], listFrom: 9}, totals: {messages: 13}}, 3);
    return [older.entries.map(([n]) => n), older.from, F.canLoadOlder(older, 3), merged.entries.map(([n]) => n), merged.from,
            F.canLoadOlder({entries: [], from: 4}, 3), F.LIST_LIMIT, F.CHANGED_LIMIT];
  })(),
}));
""")
    result = subprocess.run([str(JSC), "-e", script], capture_output=True, text=True, timeout=30)
    assert result.returncode == 0, result.stderr or result.stdout
    got = json.loads(result.stdout.strip().splitlines()[-1])
    assert [k for k, _ in got["lanes"]] == ["v13", "v12", "v11", "v10", "v9", "v8", "v7", "v6", "v5", "v4", "v3", "other values"]
    assert got["lanes"][-1][1] == 1 + 2 + 3  # v0, v1, v2 share the last lane
    assert got["struct"] == ["a"]
    assert got["limits"] == [{}, {"min": 1, "max": 5}, {}]
    assert got["short"] == "flags 0 → 1, mode 3 → 4"
    assert got["summary"] == ("3 messages of 4 have it · range 1 … 2.5 · rule: min 0, max 5 · rule: min 1 when m == A"
                              " · 1 value warned about (red)")
    assert got["anom"] == [1, 3] and got["next"] == [3, -1]
    merged, gap, renumbered, older, older_from = got["list"]
    assert merged == {"entries": [[5, 50, "a"], [8, 80, "b"], [12, 120, "c"]], "from": 5, "to": 14}
    assert gap == {"entries": [[30, 300, "d"]], "from": 30, "to": 31} and renumbered == 1
    assert older == [1, 3, 5, 8, 12] and older_from == 1
    assert got["changed"] == [[[7, 8], 6, "the latest 2 of 6 messages in which it changed"],
                              [[5, 7, 8], 5, "the latest 3 of 6 messages in which it changed"],
                              [[8, 9, 11], 8, 12, True]]
    assert got["capped"] == [[6, 8, 9], 6, False, [8, 9, 12], 8, True, 50_000, 1_000_000]


@pytest.mark.skipif(not JSC.exists(), reason="needs JavaScriptCore's jsc (macOS)")
def test_together_merges_by_time() -> None:
    # media/together.js's pure functions.
    script = ("const module = { exports: {} };\n" + (VSCODE / "media" / "together.js").read_text(encoding="utf-8") + """
const T = module.exports;
const m = T.mergeByTime([{count: 3, ts: [10, 20, 30]}, {count: 2, ts: [15, 20]}]);
print(JSON.stringify({session: Array.from(m.session), number: Array.from(m.number), ts: Array.from(m.ts),
                      at: [T.latestAt([10, 20, 30], 3, 5), T.latestAt([10, 20, 30], 3, 20), T.latestAt([10, 20, 30], 3, 99)]}));
""")
    result = subprocess.run([str(JSC), "-e", script], capture_output=True, text=True, timeout=30)
    assert result.returncode == 0, result.stderr or result.stdout
    got = json.loads(result.stdout.strip().splitlines()[-1])
    assert got == {"session": [0, 1, 0, 1, 0], "number": [0, 0, 1, 1, 2], "ts": [10, 15, 20, 20, 30], "at": [-1, 1, 2]}


@pytest.mark.skipif(not JSC.exists(), reason="needs JavaScriptCore's jsc (macOS)")
def test_rules_language_support() -> None:
    # src/language.js's pure functions, with messages as `sirr rules check --json` writes them.
    text = ("[status.mod]\nexpected = idle\n\n[status.active #x]\n"
            "when = status.mode == runing and header.versio == 1 ; a note\nexpected = true\n")
    script = ("const module = { exports: {} };\n" + HELPERS_JS + "const require = name => name.endsWith('helpers') ? HELPERS : {};\n"
              + (VSCODE / "src" / "language.js").read_text(encoding="utf-8")
              + f"\nconst L = module.exports, lines = {json.dumps(text)}.split('\\n');\n" + """
print(JSON.stringify({
  mod: L.locateProblem(lines, 0, "no such field in the schema (did you mean status.mode?)"),
  versio: L.locateProblem(lines, 3, "when: header.versio: no such field in the schema (did you mean header.version?)"),
  runing: L.locateProblem(lines, 3, "when: status.mode: 'runing' is not a value of enum operating_mode (idle, standby, running, fault)"),
  other: L.locateProblem(lines, 3, "min/max need a number"),
  ctx: [L.completionContext(lines, 0, 5), L.completionContext(["[a]", "when = status.mode == ru"], 1, 24),
        L.completionContext(["[a]", "when = status.mode in (idle, st"], 1, 31), L.completionContext(["[a]", "when = status.mode == idle and hea"], 1, 34),
        L.completionContext(["[a]", "ma"], 1, 2), L.completionContext(["; x"], 0, 3)],
  // the "fields" of /api/rule-hits: the hits of each section (field with [*], condition or null).
  hits: [L.ruleCount([{field: "samples[*].value", when: null, count: 2}, {field: "samples[*].value", when: "samples[*].kind == voltage", count: 1},
                      {field: "status.active", when: null, count: 5}], "samples[0].value", null),
         L.ruleCount([{field: "samples[*].value", when: "samples[*].kind == voltage", count: 1}], "samples[*].value", "samples[*].kind == voltage"),
         L.ruleCount(undefined, "x", null)],
}));
""")
    result = subprocess.run([str(JSC), "-e", script], capture_output=True, text=True, timeout=30)
    assert result.returncode == 0, result.stderr or result.stdout
    got = json.loads(result.stdout.strip().splitlines()[-1])
    assert got["mod"] == {"line": 0, "start": 1, "end": 11, "replacement": "status.mode"}
    assert got["versio"] == {"line": 4, "start": 33, "end": 46, "replacement": "header.version"}
    assert got["runing"] == {"line": 4, "start": 22, "end": 28, "replacement": None}
    assert got["other"]["line"] == 3 and got["other"]["replacement"] is None
    assert got["ctx"] == [{"kind": "path"}, {"kind": "value", "path": "status.mode"}, {"kind": "value", "path": "status.mode"},
                          {"kind": "path"}, {"kind": "key"}, {"kind": None}]
    assert got["hits"] == [2, 1, 0]


def test_monitor_send_recordings_and_onboarding() -> None:
    # D-34: the walkthrough's pages exist, a welcome text asks for the first
    # protocol, the recording's menu has Together, Replay and Export, the browser only there.
    manifest = _manifest()["contributes"]
    steps = manifest["walkthroughs"][0]["steps"]
    assert [s["id"] for s in steps] == ["protocol", "listen", "send", "session", "rules"]
    for step in steps:
        assert (VSCODE / step["media"]["markdown"]).is_file(), step
    assert manifest["viewsWelcome"][0]["view"] == "sirr.protocols" and "sirr.addProtocol" in manifest["viewsWelcome"][0]["contents"]
    menu = manifest["menus"]["view/item/context"]
    session = {m["command"]: m["group"] for m in menu if m["when"].startswith("view == sirr.recordings && viewItem")}
    assert {"sirr.recordingTogether", "sirr.replay", "sirr.export"} <= set(session)
    assert not session["sirr.openRecordingExternal"].startswith("inline")
    commands = (VSCODE / "src" / "commands.js").read_text(encoding="utf-8")
    # "Send to a port…" asks host:port and makes a target; protocols are dropped on it
    assert '"sirr.send": async () => {\n      const target = await askTarget("Send to a port");' in commands
    assert "async function askRestart" in commands and "modal: true" in commands
    assert "sendToDialog" not in commands


# 0.23.1: bugs seen on Windows ------------------------------------------------------------

def test_no_class_has_a_field_with_the_name_of_one_of_its_methods() -> None:
    # 0.23.0: SendPanels kept its open forms in `this.open`, which hid its method open():
    # "sendPanels.open is not a function" for "+ send…" and a drop on Send.
    method = re.compile(r"^  (?:async )?(?!if\b|for\b|while\b|switch\b|catch\b)(\w+)\([^)]*\)\s*\{", re.M)
    field = re.compile(r"\bthis\.(\w+)\s*=(?!=)")
    for path in sorted((VSCODE / "src").rglob("*.js")) + [VSCODE / "extension.js"]:
        source = path.read_text(encoding="utf-8")
        for body in re.split(r"^class ", source, flags=re.M)[1:]:
            body = body.split("\n}\n", 1)[0]
            shadowed = set(method.findall(body)) & set(field.findall(body))
            assert not shadowed, f"{path.name}: class {body.split()[0]}: {sorted(shadowed)}"


@pytest.mark.skipif(not JSC.exists(), reason="needs JavaScriptCore's jsc (macOS)")
def test_a_rules_file_is_found_whatever_the_case_of_its_drive_letter_on_windows() -> None:
    # 0.23.0: VS Code gives c:\Users\…, SIRR gives C:\Users\…; the rules preview said the file
    # "is not a rules file of a protocol in the data folder", and Problems, hover and CodeLens
    # did nothing. `path` is a stub here: resolve() only turns / into \ on Windows.
    script = ("const module = { exports: {} };\n"
              "const require = name => name === 'path' ? { resolve: p => p, win32: { resolve: p => p.replace(/\\//g, '\\\\') } } "
              ": name === 'vscode' ? { EventEmitter: class { get event() { return null; } } } : {};\n"
              + (VSCODE / "src" / "rules.js").read_text(encoding="utf-8")
              + "\nconst R = module.exports;"
              "\nconst win = [{ name: 'demo', rules_files: [{ name: 'demo', path: 'C:\\\\Users\\\\u\\\\SIRR-Data\\\\protocols\\\\demo\\\\demo.rules.ini' },"
              " { name: 'night', path: 'C:\\\\Users\\\\u\\\\SIRR-Data\\\\protocols\\\\demo\\\\night.rules.ini' }] }];"
              "\nconst posix = [{ name: 'demo', rules_files: [{ name: 'demo', path: '/home/u/SIRR-Data/protocols/demo/demo.rules.ini' }] }];"
              "\nprint(JSON.stringify(["
              " R.findRulesFile(win, 'c:\\\\Users\\\\u\\\\SIRR-Data\\\\protocols\\\\demo\\\\night.rules.ini', 'win32'),"
              " R.findRulesFile(win, 'c:/users/u/sirr-data/protocols/demo/demo.rules.ini', 'win32'),"
              " R.findRulesFile(win, 'c:\\\\Users\\\\u\\\\other.rules.ini', 'win32'),"
              " R.findRulesFile(posix, '/home/u/SIRR-Data/protocols/demo/demo.rules.ini', 'linux'),"
              " R.findRulesFile(posix, '/home/u/sirr-data/protocols/demo/demo.rules.ini', 'linux')]));")
    night, demo, other, same, case = _run_jsc(script)
    assert night == {"protocol": "demo", "name": "night"} and demo == {"protocol": "demo", "name": "demo"}
    assert other is None
    assert same == {"protocol": "demo", "name": "demo"} and case is None  # elsewhere the case counts


def test_the_live_list_keeps_its_rows_while_new_ones_load() -> None:
    # 0.23.1: every second the live tab deleted the rows of its last block and drew them empty
    # until they came again: the list flickered with each new message.
    source = (VSCODE / "media" / "session.js").read_text(encoding="utf-8")
    assert "S.rows.delete(" not in source
    assert "known && known.has(n)" in source  # a block is asked for again for its new rows only
    # Following live, the new rows come before the list is drawn (no empty row that fills later):
    # they come in the answer of the look itself.
    assert "spec.rows = { tail:" in source and "for (const r of a.rows.rows)" in source


@pytest.mark.skipif(not JSC.exists(), reason="needs JavaScriptCore's jsc (macOS)")
def test_a_protocol_dropped_on_monitor_or_send_reaches_the_drop_handler() -> None:
    # The drop as VS Code 1.106 builds it (workbench: `u.append` of the page's drag data, then of
    # the extension's): under the source tree's type its {"id", "itemHandles"} comes first, and
    # under each of our dragMimeTypes the empty placeholder ("") of the drag's start comes first.
    # Checked in a real VS Code (0.23.1): the placeholder alone made the drop warn and do nothing.
    script = ("const module = { exports: {} }; const warned = [];\n"
              "const require = name => ({ DataTransferItem: class { constructor(v) { this.v = v; } asString() { return Promise.resolve(this.v); } },"
              " window: { showWarningMessage: m => warned.push(m) } });\n"
              + (VSCODE / "src" / "dnd.js").read_text(encoding="utf-8")
              + "\nconst D = module.exports;"
              "\nclass Transfer { constructor() { this.items = []; } set(m, i) { this.items.push([m, i]); } append(m, i) { this.items.push([m, i]); }"
              " get(m) { const f = this.items.find(e => e[0] === m); return f && f[1]; }"
              " forEach(f) { for (const [m, i] of this.items) f(i, m, this); } }"
              "\nconst dragged = new Transfer();"
              "\nnew D.ProtocolsDragController().handleDrag([{ contextValue: 'protocol', data: { name: 'demo' } }, { contextValue: 'rules', data: {} }], dragged);"
              "\nconst dropped = new Transfer(); const it = { asString: () => Promise.resolve('{\"id\":\"sirr.protocols\",\"itemHandles\":[\"0/0:demo\"]}') };"
              "\ndropped.append('application/vnd.code.tree.sirr.protocols', it);"
              "\ndropped.append('application/vnd.sirr.protocol-names', { asString: () => Promise.resolve('') });"
              "\nfor (const [m, i] of dragged.items) dropped.append(m, i);"
              "\nconst got = []; const drop = new D.ProtocolsDropController(async (t, names) => { got.push(names); });"
              "\nlet out = null;"
              "\ndrop.handleDrop(undefined, dropped).then(() => drop.handleDrop(undefined, new Transfer()))"
              ".then(() => { out = JSON.stringify([got, warned.length, drop.dropMimeTypes, new D.ProtocolsDragController().dragMimeTypes]); });"
              "\ndrainMicrotasks(); print(out);")
    got, warned, drop_types, drag_types = _run_jsc(script)
    assert got == [["demo"]]
    assert warned == 0  # a transfer without our type is not ours: no message
    assert drop_types == drag_types == ["application/vnd.sirr.protocol-names"]


def test_a_live_tab_whose_session_is_gone_ends() -> None:
    # 0.23.2, seen in a real VS Code: a run stopped before any message leaves no session (SIRR
    # keeps no empty one). The tab kept "● LIVE" and its title "· live", and asked every second.
    session = (VSCODE / "media" / "session.js").read_text(encoding="utf-8")
    assert "S.running && !(await stillListens())" in session
    assert '$("list").innerHTML' not in session  # an error goes into the spacer: the list keeps working
    assert "if (S.error) renderError();" in session
    together = (VSCODE / "media" / "together.js").read_text(encoding="utf-8")
    gone = together.split("if (gone.length === sessions.length) {", 1)[1].split("return;", 1)[0]
    assert 'vscode.postMessage({ type: "ended" })' in gone


@pytest.mark.skipif(not JSC.exists(), reason="needs JavaScriptCore's jsc (macOS)")
def test_a_note_of_rules_check_is_information_not_an_error() -> None:
    # 0.23.2: `sirr rules check --json` gives notes as "info" (a gap, a duplicate); they were
    # red errors in Problems.
    script = ("const module = { exports: {} };\n"
              "const require = name => name === 'vscode' ? { DiagnosticSeverity: { Error: 0, Warning: 1, Information: 2 },"
              " EventEmitter: class { get event() { return null; } } } : {};\n"
              + (VSCODE / "src" / "rules.js").read_text(encoding="utf-8")
              + "\nprint(JSON.stringify(['error', 'warning', 'info'].map(module.exports.severityOf)));")
    assert _run_jsc(script) == [0, 1, 2]


@pytest.mark.skipif(not JSC.exists(), reason="needs JavaScriptCore's jsc (macOS)")
def test_the_live_tab_adds_only_the_new_part_of_the_index() -> None:
    # 0.23.3: the live tab looks 4 times a second and reads /api/index?from=N; the columns grow.
    source = (VSCODE / "media" / "session.js").read_text(encoding="utf-8")
    # in one request for each look, /api/live, from the messages the tab has.
    assert "LIVE_MS = 80" in source and "LIVE_MS - (performance.now() - lookStart)" in source
    assert 'call("live", { looks: JSON.stringify([spec]) }, "bytes")' in source
    # with the drop events and data file ranges it has (only newer ones come).
    assert "{ path: S.path, from: S.count, first: S.first, drops: S.dropCount, parts: S.parts }" in source
    script = ("const module = { exports: {} };\n" + source + """
function columns(first, count) {  // the bytes /api/index answers: times, lengths, statuses
  const buffer = new ArrayBuffer(13 * count), ts = new Float64Array(buffer, 0, count),
        length = new Uint32Array(buffer, 8 * count, count), status = new Uint8Array(buffer, 12 * count, count);
  for (let i = 0; i < count; i++) { ts[i] = 1000 + first + i; length[i] = 40 + first + i; status[i] = (first + i) % 3; }
  return buffer;
}
const S = Object.assign({}, indexColumns(columns(0, 3), 3));
appendColumns(S, columns(3, 4), 4);       // 4 new
appendColumns(S, columns(7, 2000), 1500); // more than it asked for: only 1500 count
const ok = [];
for (let n = 0; n < S.count; n++) ok.push(S.ts[n] === 1000 + n && S.length[n] === 40 + n && S.status[n] === n % 3);
print(JSON.stringify([S.count, ok.every(Boolean), S.ts.length >= S.count]));
""")
    assert _run_jsc(script) == [1507, True, True]


@pytest.mark.skipif(not JSC.exists(), reason="needs JavaScriptCore's jsc (macOS)")
def test_together_live_reads_only_new_messages_ten_times_a_second() -> None:
    # 0.23.4: at least 10 Hz in a live view; Together reads from=N too.
    source = (VSCODE / "media" / "together.js").read_text(encoding="utf-8")
    assert "LIVE_MS = 80" in source and "LIVE_MS - (performance.now() - lookStart)" in source
    # all sessions in one request for each look, each from what the tab has.
    assert 'call("live", { looks: JSON.stringify(looks) }, "bytes")' in source and "{ path: s.path, from: s.count, first: s.first" in source
    script = ("const module = { exports: {} };\n" + source + """
function bytes(first, count) {
  const b = new ArrayBuffer(13 * count), ts = new Float64Array(b, 0, count), st = new Uint8Array(b, 12 * count, count);
  for (let i = 0; i < count; i++) { ts[i] = first + i; st[i] = (first + i) % 4; }
  return b;
}
const s = { count: 0, ts: new Float64Array(0), status: new Uint8Array(0) };
module.exports.appendIndex(s, bytes(0, 5), 5);
module.exports.appendIndex(s, bytes(5, 3000), 2000);
let ok = true; for (let n = 0; n < s.count; n++) ok = ok && s.ts[n] === n && s.status[n] === n % 4;
print(JSON.stringify([s.count, ok]));
""")
    assert _run_jsc(script) == [2005, True]


@pytest.mark.skipif(not JSC.exists(), reason="needs JavaScriptCore's jsc (macOS)")
def test_a_field_with_gaps_gets_a_line_in_the_rules_editor() -> None:
    # 0.23.4, "⚠ gap": the CodeLens text of a decision table's gaps.
    script = ("const module = { exports: {} };\n" + HELPERS_JS + "const require = name => name.endsWith('helpers') ? HELPERS : {};\n"
              + (VSCODE / "src" / "language.js").read_text(encoding="utf-8")
              + "\nconst G = module.exports.gapText;"
              "\nprint(JSON.stringify([G({ gaps: [] }), G({ gaps: [{'status.mode': '== idle'}], gaps_more: 0 }),"
              " G({ gaps: [{a: '== 1', b: '== x'}, {a: '== 2'}, {a: '== 3'}, {a: '== 4'}], gaps_more: 5 })]));")
    none, one, many = _run_jsc(script)
    assert none is None
    assert one == "⚠ 1 gap, not checked: status.mode == idle"
    assert many == "⚠ 9 gaps, not checked: a == 1, b == x; a == 2; a == 3; and 6 more"
    language = (VSCODE / "src" / "language.js").read_text(encoding="utf-8")
    assert "gapLenses(await this.tablesOf(document, found), document)" in language


@pytest.mark.skipif(not JSC.exists(), reason="needs JavaScriptCore's jsc (macOS)")
def test_together_merges_only_new_messages_in_the_same_order() -> None:
    # 0.23.5: mergeMore(merged, sessions, before) == mergeByTime(sessions), appended or interleaved.
    script = ("const module = { exports: {} };\n" + (VSCODE / "media" / "together.js").read_text(encoding="utf-8") + """
const M = module.exports;
const same = (a, b) => a.count === b.count && [...Array(a.count).keys()].every(k => a.ts[k] === b.ts[k] && a.session[k] === b.session[k] && a.number[k] === b.number[k]);
const make = list => ({ count: list.length, ts: Float64Array.from(list) });
const results = [];
// appended: new messages after the merged ones; interleaved: a late message of one session
for (const [a1, b1, a2, b2] of [[[1, 3, 5], [2, 4], [1, 3, 5, 7, 9], [2, 4, 6, 8]],
                                [[1, 3, 5], [2, 6], [1, 3, 5, 5.5], [2, 6, 7]],
                                [[1, 1, 2], [1, 2], [1, 1, 2, 2, 2], [1, 2, 2]]]) {
  let merged = M.mergeByTime([make(a1), make(b1)]);
  merged = M.mergeMore(merged, [make(a2), make(b2)], [a1.length, b1.length]);
  results.push(same(merged, M.mergeByTime([make(a2), make(b2)])));
}
print(JSON.stringify(results));
""")
    assert _run_jsc(script) == [True, True, True]


@pytest.mark.skipif(not JSC.exists(), reason="needs JavaScriptCore's jsc (macOS)")
def test_build_protocol_finds_the_protocol_of_the_file() -> None:
    # D-36: the button on a .hexpat/.ksy updates the protocol built from it, else the one of
    # its name, else adds a new one (and asks when other protocols exist).
    manifest = _manifest()["contributes"]
    assert {"command": "sirr.buildProtocol", "title": "SIRR: Build protocol",
            "icon": {"light": "media/icons/ui/tools-light.svg", "dark": "media/icons/ui/tools.svg"}} in manifest["commands"]
    title = [m for m in manifest["menus"]["editor/title"] if m["command"] == "sirr.buildProtocol"]
    assert title and ".hexpat" in title[0]["when"] and ".ksy" in title[0]["when"]
    assert not any(k.get("command") == "sirr.buildProtocol" for k in manifest.get("keybindings", []))  # a button only
    script = ("const module = { exports: {} };\n" + (VSCODE / "src" / "helpers.js").read_text(encoding="utf-8") + """
const H = module.exports;
const win = (a, b) => H.samePathText(a, b, "win32", p => p);
const protocols = [{ name: "meter", parser: "ok", built_from: "C:\\\\specs\\\\meter_v2.hexpat" }, { name: "status", parser: "ok", built_from: null }];
print(JSON.stringify([
  H.buildTarget(protocols, "c:/specs/METER_v2.hexpat", "METER_v2", win),
  H.buildTarget(protocols, "c:\\\\other\\\\status.ksy", "status", win),
  H.buildTarget(protocols, "c:\\\\other\\\\gamma.ksy", "gamma", win),
  H.buildTarget([], "/x/gamma.ksy", "gamma", (a, b) => a === b),
  H.samePathText("/a/B.ksy", "/a/b.ksy", "linux", p => p)]));
""")
    by_source, by_name, new, first, posix = _run_jsc(script)
    assert by_source == {"name": "meter", "update": True, "ask": False}
    assert by_name == {"name": "status", "update": True, "ask": False}
    assert new == {"name": "gamma", "update": False, "ask": True}
    assert first == {"name": "gamma", "update": False, "ask": False}
    assert posix is False


# one request for each look, tabs that wait --------------------------------

LOOK_SIMULATION = r"""
const M = module.exports;
// A seeded random generator, so that a failure can be run again.
function random(seed) { let x = seed >>> 0 || 1; return () => { x ^= x << 13; x >>>= 0; x ^= x >>> 17; x ^= x << 5; x >>>= 0; return x / 4294967296; }; }

/* The server: data files of messages (each message a unique time); the oldest file may be
   removed (the messages are numbered again). Its answer is the one of src/sirr/report/looks.py
   (plan): a JSON line, then the index columns of each look. */
function Server() { this.files = [{ number: 1, ts: [] }]; this.next = 1000; }
Server.prototype.grow = function (k) {
  for (let i = 0; i < k; i++) {
    let last = this.files[this.files.length - 1];
    if (last.ts.length >= 23) { last = { number: last.number + 1, ts: [] }; this.files.push(last); }
    last.ts.push(this.next++);
  }
};
Server.prototype.removeOldest = function () { if (this.files.length > 1) this.files.shift(); };
Server.prototype.all = function () { return [].concat(...this.files.map(f => f.ts)); };
Server.prototype.answer = function (looks, budget) {
  const all = this.all(), count = all.length, first = this.files[0].number;
  const heads = [], blobs = [];
  for (const look of looks) {
    const reset = (look.first !== null && look.first !== undefined && look.first !== first) || look.from > count;
    const have = reset ? 0 : look.from, end = Math.min(count, have + budget);
    budget -= end - have;
    const n = end - have, blob = new ArrayBuffer(13 * n), ts = new Float64Array(blob, 0, n), len = new Uint32Array(blob, 8 * n, n), st = new Uint8Array(blob, 12 * n, n);
    for (let i = 0; i < n; i++) { ts[i] = all[have + i]; len[i] = all[have + i] % 1000; st[i] = all[have + i] % 4; }
    heads.push({ path: look.path, first, reset, count, from: have, to: end, more: end < count, index: 13 * n, session: { running: true } });
    blobs.push(new Uint8Array(blob));
  }
  const text = JSON.stringify({ looks: heads }), size = text.length + 1 + blobs.reduce((a, b) => a + b.length, 0);
  const out = new Uint8Array(size);
  for (let i = 0; i < text.length; i++) out[i] = text.charCodeAt(i);
  out[text.length] = 10;
  let offset = text.length + 1;
  for (const b of blobs) { out.set(b, offset); offset += b.length; }
  return out.buffer;
};
const ascii = bytes => { let t = ""; for (const b of bytes) t += String.fromCharCode(b); return t; };

/* One tab, as media/session.js looks (want, load, schedule): one look at a time, none while it
   is hidden, at once when shown again; the answers come late, some after the look was given
   up (out of order). Events in simulated milliseconds. */
function run(seed, tabs) {
  const rnd = random(seed), server = new Server(), BUDGET = 40;
  let now = 0, events = [], failures = [];
  const at = (time, what) => events.push({ time, what, order: events.length });
  const views = Array.from({ length: tabs }, (_, k) => ({ k, L: M.liveLooker(), S: { path: "p" + k, count: 0, first: null, ts: new Float64Array(0), length: new Uint32Array(0), status: new Uint8Array(0) },
                                                    timer: null, watchdog: null, start: 0, sentHidden: 0, used: 0, stale: 0 }));
  function want(v) {
    if (v.timer) { v.timer.cancelled = true; v.timer = null; }
    if (!M.liveMay(v.L, now)) return;
    if (v.watchdog) v.watchdog.cancelled = true;
    v.watchdog = { cancelled: false }; const w = v.watchdog;
    at(now + M.LOOK_TIMEOUT_MS + 50, () => { if (!w.cancelled) want(v); });
    load(v, v.L.no);
  }
  function load(v, no) {
    v.start = now;
    if (!v.L.visible) v.sentHidden++;
    const sent = { no, path: v.S.path, from: v.S.count, first: v.S.first };
    const buffer = server.answer([{ path: v.S.path, from: v.S.count, first: v.S.first }], BUDGET);  // the snapshot when it is asked
    const late = rnd() < 0.01 ? M.LOOK_TIMEOUT_MS + 500 + rnd() * 3000 : rnd() * 300;
    at(now + late, () => {
      const [{ look: a, index }] = M.liveParts(buffer, JSON.parse, ascii);
      let atOnce = false;
      if (M.liveFresh(v.L, sent, v.S.path, v.S.count, v.S.first)) {
        M.takeIndex(v.S, a, index); v.used++; atOnce = a.more;
        check(v, "after an answer");
      } else v.stale++;
      if (no === v.L.no) { v.watchdog.cancelled = true; schedule(v, M.liveDone(v.L, no) || atOnce); }
    });
  }
  function schedule(v, atOnce) {
    if (v.timer) v.timer.cancelled = true;
    if (atOnce) { want(v); return; }
    v.timer = { cancelled: false }; const t = v.timer;
    at(Math.max(now + 10, v.start + 80), () => { if (!t.cancelled) want(v); });
  }
  // What a tab has is the start of what the server had when it was asked: the same numbers
  // for the same messages, none twice.
  let snapshots = [];
  function check(v, when) {
    const ts = Array.from(v.S.ts.subarray(0, v.S.count));
    if (new Set(ts).size !== ts.length) failures.push(`${seed}/${v.k} ${when}: a message twice`);
    for (let n = 1; n < ts.length; n++) if (ts[n] <= ts[n - 1]) { failures.push(`${seed}/${v.k} ${when}: out of order at ${n}`); break; }
    for (let n = 0; n < v.S.count; n++) if (v.S.length[n] !== v.S.ts[n] % 1000 || v.S.status[n] !== v.S.ts[n] % 4) { failures.push(`${seed}/${v.k} ${when}: columns`); break; }
  }
  views.forEach(v => want(v));
  // The recording grows; now and then the oldest data file is removed; the tabs are hidden and
  // shown quickly, as when the user goes from tab to tab.
  for (let time = 0; time < 20000; time += 7) {
    at(time, () => server.grow(rnd() < 0.1 ? Math.floor(rnd() * 9) : 0));  // about 60 messages a second
    if (rnd() < 0.004) at(time, () => { server.removeOldest(); server.grow(30 + Math.floor(rnd() * 40)); });  // grows by more than it lost
    if (rnd() < 0.02) { const v = views[Math.floor(rnd() * tabs)]; at(time, () => { if (M.liveShown(v.L, !v.L.visible)) want(v); }); }
  }
  at(20000, () => views.forEach(v => { if (M.liveShown(v.L, true)) want(v); }));  // all shown again at the end
  while (events.length) {
    events.sort((a, b) => a.time - b.time || a.order - b.order);
    const e = events.shift();
    if (e.time > 80000) break;  // the growth stops at 20000: time enough to get the rest
    now = e.time; e.what();
  }
  const all = server.all();
  for (const v of views) {
    check(v, "at the end");
    const ts = Array.from(v.S.ts.subarray(0, v.S.count));
    if (ts.length !== all.length || ts.some((t, n) => t !== all[n])) failures.push(`${seed}/${v.k}: has ${ts.length} of ${all.length} messages`);
    if (v.S.first !== server.files[0].number) failures.push(`${seed}/${v.k}: first ${v.S.first}`);
    if (v.sentHidden) failures.push(`${seed}/${v.k}: ${v.sentHidden} looks while hidden`);
  }
  return { failures, used: views.reduce((a, v) => a + v.used, 0), stale: views.reduce((a, v) => a + v.stale, 0),
           removed: server.files[0].number - 1, messages: all.length };
}
const results = [];
for (let seed = 1; seed <= 40; seed++) results.push(run(seed, 3));
print(JSON.stringify({ failures: [].concat(...results.map(r => r.failures)).slice(0, 10),
                       used: results.reduce((a, r) => a + r.used, 0), stale: results.reduce((a, r) => a + r.stale, 0),
                       removed: results.reduce((a, r) => a + r.removed, 0) }));
"""


@pytest.mark.skipif(not JSC.exists(), reason="needs JavaScriptCore's jsc (macOS)")
def test_tabs_that_are_hidden_and_shown_quickly_lose_no_message_and_get_none_twice() -> None:
    """The page script media/look.js and the index part of media/session.js against a simulated
    server, with tabs hidden and shown quickly, answers that come late or after their look was
    given up, an index in parts, and the oldest data file removed while the session grows by
    more than it lost."""
    script = ("const module = { exports: {} };\n" + (VSCODE / "media" / "look.js").read_text(encoding="utf-8")
              + "\nconst LOOK = module.exports;\n" + (VSCODE / "media" / "session.js").read_text(encoding="utf-8")
              + "\nObject.assign(module.exports, LOOK);\n" + LOOK_SIMULATION)
    result = _run_jsc(script)
    assert result["failures"] == []
    assert result["used"] > 1000 and result["stale"] > 10 and result["removed"] > 10, result


@pytest.mark.skipif(not JSC.exists(), reason="needs JavaScriptCore's jsc (macOS)")
def test_the_rules_of_a_look() -> None:
    script = ("const module = { exports: {} };\n" + (VSCODE / "media" / "look.js").read_text(encoding="utf-8") + """
const M = module.exports, out = [];
const L = M.liveLooker();
out.push(M.liveMay(L, 0), L.no);                     // a look starts: number 1
out.push(M.liveMay(L, 50), L.again);                 // one at a time: wanted again
out.push(M.liveDone(L, 1), L.busy);                  // it ends: the next at once
out.push(M.liveMay(L, 100), M.liveShown(L, false), M.liveDone(L, 2), L.missed);  // hidden while it runs: no next
out.push(M.liveMay(L, 200), L.missed);               // hidden: no look
out.push(M.liveShown(L, true), M.liveMay(L, 210), L.no);   // shown: at once
out.push(M.liveShown(L, false), M.liveShown(L, true), L.again);  // hidden and shown while it runs: when it ends
out.push(M.liveMay(L, 210 + M.LOOK_TIMEOUT_MS), L.no, M.liveDone(L, 3));  // given up: a new one; the old one's end changes nothing
out.push(M.liveFresh(L, { no: 4, path: "a", from: 5, first: 1 }, "a", 5, 1), M.liveFresh(L, { no: 3, path: "a", from: 5, first: 1 }, "a", 5, 1),
         M.liveFresh(L, { no: 4, path: "a", from: 5, first: 1 }, "a", 6, 1), M.liveFresh(L, { no: 4, path: "a", from: 5, first: 1 }, "a", 5, 2));
// liveParts: the JSON line, then each look's bytes in a buffer of its own.
const text = '{"looks":[{"index":13,"x":"é"},{"index":0},{"index":26}]}', bytes = new Uint8Array(text.length + 1 + 39);
for (let i = 0; i < text.length; i++) bytes[i] = text.charCodeAt(i) & 255;
bytes[text.length] = 10; for (let i = 0; i < 39; i++) bytes[text.length + 1 + i] = i;
const parts = M.liveParts(bytes.buffer, JSON.parse, b => { let t = ""; for (const c of b) t += String.fromCharCode(c); return t; });
out.push(parts.map(p => [p.index.byteLength, Array.from(new Uint8Array(p.index)).slice(0, 2)]));
print(JSON.stringify(out));
""")
    assert _run_jsc(script) == [
        True, 1, False, True, True, False,  # one at a time; the one wanted meanwhile starts when it ends
        True, False, False, False,          # hidden while it runs: no next (the timer finds it hidden)
        False, True,                        # hidden: no look, it is missed
        True, True, 3,                      # shown again: at once
        False, False, True,                 # hidden and shown while one runs: the next when it ends
        True, 4, False,                     # given up after LOOK_TIMEOUT_MS: the old one's end changes nothing
        True, False, False, False,          # an answer is used only for the latest look and the same state
        [[13, [0, 1]], [0, []], [26, [13, 14]]]]


# drawing in the webview ------------------------------------------------------

COUNT_ON_SIMULATION = r"""
const M = module.exports;
function random(seed) { let x = seed >>> 0 || 1; return () => { x ^= x << 13; x >>>= 0; x ^= x >>> 17; x ^= x << 5; x >>>= 0; return x / 4294967296; }; }
const same = (a, b) => a.length === b.length && a.every((x, i) => x === b[i]);
const failures = [];
let steps = 0, resets = 0, filters = 0, merges = 0;
for (let seed = 1; seed <= 30; seed++) {
  const rnd = random(seed);
  // The tab's columns, as takeIndex keeps them: times in µs (in order, gaps of all sizes), statuses.
  const S = { count: 0, ts: new Float64Array(0), length: new Uint32Array(0), status: new Uint8Array(0), epoch: 0 };
  let next = 1.7e15 + rnd() * 1e9, kinds = { 1: true, 2: true, 3: true }, mode = "all";
  let rule = null, ruleId = 0, marks = null;  // rule: { id, list }; marks: a delta of deltaOf
  const t = M.tally(), V = M.visibleState(), B = M.timelineBins();
  function grow(k) {
    const buffer = new ArrayBuffer(13 * k), ts = new Float64Array(buffer, 0, k), st = new Uint8Array(buffer, 12 * k, k);
    for (let i = 0; i < k; i++) { next += rnd() < 0.05 ? rnd() * 5e8 : rnd() * 3000; ts[i] = next; st[i] = rnd() < 0.7 ? 0 : 1 + Math.floor(rnd() * 3); }
    M.takeIndex(S, { reset: false, from: S.count, to: S.count + k, first: 1 }, buffer);
  }
  for (let step = 0; step < 120; step++) {
    const r = rnd();
    if (r < 0.06) { const k = 1 + Math.floor(rnd() * 200); const keep = S.count;  // a reset: numbered again, from 0
      const old = { ts: S.ts.slice(0, keep), st: S.status.slice(0, keep) };
      const buffer = new ArrayBuffer(13 * (keep + k)), ts = new Float64Array(buffer, 0, keep + k), st = new Uint8Array(buffer, 12 * (keep + k), keep + k);
      const drop = Math.floor(keep / 3);
      for (let i = drop; i < keep; i++) { ts[i - drop] = old.ts[i]; st[i - drop] = old.st[i]; }
      for (let i = keep - drop; i < keep + k; i++) { next += rnd() * 3000; ts[i] = next; st[i] = rnd() < 0.7 ? 0 : 1 + Math.floor(rnd() * 3); }
      M.takeIndex(S, { reset: true, from: 0, to: keep - drop + k, first: 2 }, buffer.slice(0));
      if (rule) rule = { id: ++ruleId, list: Uint32Array.from(rule.list.filter(n => n >= drop).map(n => n - drop)) };
      marks = marks ? M.deltaOf({ field: "f", changed: [] }) : null;
      resets++;
    } else if (r < 0.12) { kinds = { 1: rnd() < 0.7, 2: rnd() < 0.7, 3: rnd() < 0.7 }; mode = rnd() < 0.5 ? "all" : "anom"; filters++; }
    else if (r < 0.17) {  // a rule chosen, or none
      if (rnd() < 0.3) rule = null;
      else { const list = []; for (let n = 0; n < S.count + 50; n++) if (rnd() < 0.2) list.push(n); rule = { id: ++ruleId, list: Uint32Array.from(list) }; }
      filters++;
    } else if (r < 0.21 && rule) {  // the rule's messages grow at the end (same store), or older ones come first (addLatest)
      const list = Array.from(rule.list), last = list.length ? list[list.length - 1] : -1;
      if (rnd() < 0.7) { for (let n = last + 1; n < S.count + 80; n++) if (rnd() < 0.2) list.push(n); rule = { id: rule.id, list: Uint32Array.from(list) }; }
      else if (list.length > 2) rule = { id: rule.id, list: Uint32Array.from(list.slice(1 + Math.floor(rnd() * 2))) };  // over the limit: the oldest go
    } else if (r < 0.25) {  // As anomalies: new marks from the Field panel, or none
      if (rnd() < 0.3) marks = null;
      else { const changed = []; for (let n = 0; n < S.count + 30; n++) if (rnd() < 0.1) changed.push(n); marks = M.deltaOf({ field: "f", changed, total: changed.length }); }
      filters++;
    } else grow(rnd() < 0.1 ? 2000 + Math.floor(rnd() * 20000) : Math.floor(rnd() * 40));  // hidden and shown again: many at once
    steps++;
    // Counted on, against a count of everything again.
    const n = S.count, status = S.status.subarray(0, n), all = { 1: 0, 2: 0, 3: 0 };
    for (let i = 0; i < n; i++) if (status[i]) all[status[i]]++;
    M.tallyOn(t, S.status, n, S.epoch);
    if (t[1] !== all[1] || t[2] !== all[2] || t[3] !== all[3]) failures.push(`${seed}/${step}: counts`);
    const delta = marks ? marks.set : null;
    const on = M.visibleOn(V, S.status, n, S.epoch, mode, kinds, rule ? rule.list : null, delta), full = M.visibleOf(S.status, n, mode, kinds, rule ? rule.list : null, delta);
    if ((on === null) !== (full === null) || (on && !same(Array.from(on), Array.from(full)))) failures.push(`${seed}/${step}: visible`);
    const markList = marks ? { id: marks, list: marks.list } : null;
    const before = B.width;
    M.timelineOn(B, S.ts, S.status, n, S.epoch, rule, markList);
    if (B.width > before && B.count) merges++;
    const fresh = M.timelineOf(S.ts, S.status, n, rule, markList);
    if (n && (B.start !== fresh.start || B.width !== fresh.width || !same(Array.from(B.kinds), Array.from(fresh.kinds)) || !same(Array.from(B.marks), Array.from(fresh.marks))))
      failures.push(`${seed}/${step}: timeline (width ${B.width} / ${fresh.width})`);
    // Every message of a kind (of the rule) is in its bin: the bins hold them all.
    if (n) { let sum = 0; for (let s = 1; s < 4; s++) for (let b = 0; b < M.TL_BINS; b++) sum += B.kinds[s * M.TL_BINS + b];
      const want = rule ? Array.from(rule.list).filter(m => m < n && S.status[m]).length : all[1] + all[2] + all[3];
      if (sum !== want) failures.push(`${seed}/${step}: ${sum} of ${want} in the bins`); }
  }
}
print(JSON.stringify({ failures: failures.slice(0, 10), steps, resets, filters, merges }));
"""


def _session_and_look() -> str:
    return ("const module = { exports: {} };\n" + (VSCODE / "media" / "look.js").read_text(encoding="utf-8")
            + "\nconst LOOK = module.exports;\n" + (VSCODE / "media" / "session.js").read_text(encoding="utf-8")
            + "\nObject.assign(module.exports, LOOK);\n")


@pytest.mark.skipif(not JSC.exists(), reason="needs JavaScriptCore's jsc (macOS)")
def test_what_counts_on_equals_a_count_of_everything_again() -> None:
    """The chips' counts (tallyOn), the Anomalies filter (visibleOn) and the
    timeline's bins (timelineOn) count only what is new at each look; after random sequences
    of new messages (a few, or many at once as after a hidden tab), resets (numbered again),
    filter changes, rules chosen and growing, and As anomalies marks, they equal a count of
    everything again."""
    result = _run_jsc(_session_and_look() + COUNT_ON_SIMULATION)
    assert result["failures"] == []
    assert result["steps"] == 3600 and result["resets"] > 100 and result["filters"] > 300 and result["merges"] > 30, result


@pytest.mark.skipif(not JSC.exists(), reason="needs JavaScriptCore's jsc (macOS)")
def test_a_list_of_any_length_and_the_look_times_line() -> None:
    script = _session_and_look() + """
const M = module.exports, out = [];
const small = M.listGeometry(100, 20, 400), big = M.listGeometry(1000000, 20, 400);
out.push([small.spacer, small.scaled, small.at(250), small.scroll(250)]);
// A million rows of 20 px: the spacer stays below the browser's limit; the end of the scroll
// shows the last rows, its start the first ones, and scroll() is the inverse of at().
out.push([big.spacer, big.scaled, big.at(0), big.at(big.spacer - 400), Math.round(big.at(big.scroll(12345678)))]);
const T = M.lookTimes();
out.push(M.timesLine("x", T, 5000));  // nothing measured while off
T.on = true; T.since = 0;
for (let k = 0; k < 10; k++) { M.timesBegin(T); M.timesAdd(T, "request", 5 + k); M.timed(T, "take", () => 0); M.timesAdd(T, "rows", 1, true); M.timesSet(T, "age", 30 + k); M.timesEnd(T); }
M.timesFrame(T, 61);
out.push(M.timesLine("demo@5005", T, 2000, ["rows", "message"]));
out.push([T.looks.length, M.timesLine("demo@5005", T, 7000)]);
print(JSON.stringify(out));
"""
    small, big, off, line, again = _run_jsc(script)
    assert small == [2000, False, 250, 250]
    assert big == [8_000_000, True, 0, 20_000_000 - 400, 12_345_678]
    assert off is None
    assert line == ("look times demo@5005: 5.0 looks/s · request 9.5 ms (worst 14) · page 1.0 ms (worst 1.0) · rows 1.0"
                    " · newest row 35 ms old (worst 39) · 1 long frame (longest 61 ms)")
    assert again == [0, None]  # a line starts the next five seconds


@pytest.mark.skipif(not JSC.exists(), reason="needs JavaScriptCore's jsc (macOS)")
def test_as_anomalies_marks_grow_by_the_new_numbers_only() -> None:
    """The Field panel sends the numbers after the last it sent (`after`); the
    session tab adds them, keeps at most its limit (the latest) and the same Set, so that the
    timeline counts its marks on."""
    script = _session_and_look() + """
const M = module.exports;
const a = M.deltaOf({ field: "f", changed: [1, 3, 5], total: 3 }, 5);
const b = M.deltaMore(a, { field: "f", changed: [7, 8, 9], after: 5, total: 6 }, 5);
const c = M.deltaMore(b, { field: "f", changed: [], after: 9, total: 6 }, 5);
const d = M.deltaMore(c, { field: "g", changed: [2], after: 9, total: 1 }, 5);  // another field: all again
print(JSON.stringify([Array.from(b.list), Array.from(b.set).sort((x, y) => x - y), b.last, b.total, b.set === a.set, b.id === a.id, b.version,
                      c.version, Array.from(d.list), d.id === a.id, M.deltaMore(a, null)]));
"""
    assert _run_jsc(script) == [[3, 5, 7, 8, 9], [3, 5, 7, 8, 9], 9, 6, True, True, 1, 1, [2], False, None]
    source = (VSCODE / "media" / "session.js").read_text(encoding="utf-8")
    assert 'post({ type: "deltaAgain" })' in source  # numbers that do not follow: all again


# a removal for the disk limit ------------------------------------------------

SHIFT_SIMULATION = r"""
const M = module.exports;
function random(seed) { let x = seed >>> 0 || 1; return () => { x ^= x << 13; x >>>= 0; x ^= x >>> 17; x ^= x << 5; x >>>= 0; return x / 4294967296; }; }
const same = (a, b) => a.length === b.length && a.every((x, i) => x === b[i]);
const failures = [];
let steps = 0, removals = 0, resets = 0, filters = 0, marks = 0;
for (let seed = 1; seed <= 30; seed++) {
  const rnd = random(seed);
  // The model: the messages left, each with an id that never changes; what the tab keeps by
  // number must be the same messages as a fresh build from what is left.
  let messages = [], nextId = 0, next = 1.7e15 + rnd() * 1e9;
  const S = { count: 0, ts: new Float64Array(0), length: new Uint32Array(0), status: new Uint8Array(0), epoch: 0, drops: [], dropCount: 0, dropped: 0 };
  let kinds = { 1: true, 2: true, 3: true }, mode = "anom";
  const t = M.tally(), V = M.visibleState(), B = M.timelineBins();
  let ruleIds = null, store = null, markIds = null, delta = null, rows = new Map(), drops = [];
  function grow(k) {
    const buffer = new ArrayBuffer(13 * k), ts = new Float64Array(buffer, 0, k), len = new Uint32Array(buffer, 8 * k, k), st = new Uint8Array(buffer, 12 * k, k);
    for (let i = 0; i < k; i++) {
      next += rnd() < 0.05 ? rnd() * 5e8 : rnd() * 3000;
      const m = { id: nextId++, ts: next, st: rnd() < 0.7 ? 0 : 1 + Math.floor(rnd() * 3) };
      messages.push(m); ts[i] = m.ts; len[i] = m.id % 997; st[i] = m.st;
    }
    M.takeIndex(S, { reset: false, from: S.count, to: S.count + k, first: 1 }, buffer);
    if (ruleIds) {  // the rule's new messages come in pages, in order
      const page = [];
      for (let n = store.to; n < messages.length; n++) if (ruleIds.has(messages[n].id)) page.push(n);
      M.addPage(store, { messages: page, from: store.to, to: messages.length, count: 0, messageCount: store.messageCount + page.length, total: messages.length });
    }
    // rows read: some of the new ones
    for (let n = messages.length - k; n < messages.length; n++) if (rnd() < 0.3) {
      const b = Math.floor(n / M.BLOCK), block = rows.get(b) || new Map(); block.set(n, { n, id: messages[n].id }); rows.set(b, block);
    }
  }
  for (let step = 0; step < 120; step++) {
    const r = rnd();
    if (r < 0.15 && messages.length) {  // the oldest data file removed: the answer says how many
      const removed = 1 + Math.floor(rnd() * Math.min(messages.length, 400));
      M.tallyShift(t, S.status, removed);
      M.shiftColumns(S, removed);
      M.visibleShift(V, removed);
      B.epoch = null;
      if (store) M.storeShift(store, removed);
      if (delta) delta = M.deltaShift(delta, removed);
      rows = M.rowsShift(rows, removed);
      messages = messages.slice(removed);
      removals++;
    } else if (r < 0.2) {  // a reset (not known how many were removed): from 0
      const drop = Math.floor(messages.length / 3);
      messages = messages.slice(drop);
      const k = messages.length, buffer = new ArrayBuffer(13 * k), ts = new Float64Array(buffer, 0, k), len = new Uint32Array(buffer, 8 * k, k), st = new Uint8Array(buffer, 12 * k, k);
      messages.forEach((m, i) => { ts[i] = m.ts; len[i] = m.id % 997; st[i] = m.st; });
      M.takeIndex(S, { reset: true, from: 0, to: k, first: 2 }, buffer.slice(0));
      if (store) { store = M.ruleStore("r"); M.addPage(store, { messages: messages.map((m, n) => ruleIds.has(m.id) ? n : -1).filter(n => n >= 0), from: 0, to: k, count: 0, messageCount: 0, total: k }); }
      if (delta) delta = M.deltaOf({ field: "f", changed: messages.map((m, n) => markIds.has(m.id) ? n : -1).filter(n => n >= 0) });
      rows = new Map();
      resets++;
    } else if (r < 0.26) { kinds = { 1: rnd() < 0.7, 2: rnd() < 0.7, 3: rnd() < 0.7 }; mode = rnd() < 0.5 ? "all" : "anom"; filters++; }
    else if (r < 0.3) {  // a rule chosen (its store filled from the messages it has), or none
      if (rnd() < 0.3) { ruleIds = null; store = null; }
      else {
        ruleIds = new Set(messages.filter(() => rnd() < 0.2).map(m => m.id));
        store = M.ruleStore("r");
        M.addPage(store, { messages: messages.map((m, n) => ruleIds.has(m.id) ? n : -1).filter(n => n >= 0), from: 0, to: messages.length, count: 0, messageCount: ruleIds.size, total: messages.length });
      }
      filters++;
    } else if (r < 0.34) {  // As anomalies marks
      if (rnd() < 0.3) { markIds = null; delta = null; }
      else { markIds = new Set(messages.filter(() => rnd() < 0.1).map(m => m.id)); delta = M.deltaOf({ field: "f", changed: messages.map((m, n) => markIds.has(m.id) ? n : -1).filter(n => n >= 0) }); }
      marks++;
    } else if (r < 0.4) {  // drop events: only the new ones come (dropsFrom), at most DROPS_LIMIT
      const k = Math.floor(rnd() * 3);
      for (let i = 0; i < k; i++) drops.push({ timestamp: new Date(1.7e12 + drops.length * 1000).toISOString(), count: 1 + (drops.length % 4) });
      const from = rnd() < 0.1 ? 0 : S.dropCount, start = Math.max(from, drops.length - M.DROPS_LIMIT);
      M.takeDrops(S, { drops: drops.slice(start), dropsFrom: start, dropCount: drops.length, dropped: drops.reduce((a, d) => a + d.count, 0) });
    } else grow(rnd() < 0.1 ? 2000 + Math.floor(rnd() * 5000) : Math.floor(rnd() * 60));
    steps++;
    // Against a fresh build from the messages left.
    const n = S.count;
    if (n !== messages.length) { failures.push(`${seed}/${step}: count ${n} of ${messages.length}`); continue; }
    if (!messages.every((m, i) => S.ts[i] === m.ts && S.status[i] === m.st && S.length[i] === m.id % 997)) failures.push(`${seed}/${step}: columns`);
    const all = { 1: 0, 2: 0, 3: 0 };
    for (const m of messages) if (m.st) all[m.st]++;
    M.tallyOn(t, S.status, n, S.epoch);
    if (t[1] !== all[1] || t[2] !== all[2] || t[3] !== all[3] || t.n !== n) failures.push(`${seed}/${step}: counts`);
    const ruleList = store ? store.list.subarray(0, store.n) : null;
    const wantRule = ruleIds ? messages.map((m, i) => ruleIds.has(m.id) ? i : -1).filter(i => i >= 0) : null;
    if (store && !same(Array.from(ruleList), wantRule)) failures.push(`${seed}/${step}: rule store`);
    if (store && (store.from !== 0 || store.to !== n)) failures.push(`${seed}/${step}: rule store from ${store.from} to ${store.to}`);
    const set = delta ? delta.set : null;
    if (delta) {
      const want = messages.map((m, i) => markIds.has(m.id) ? i : -1).filter(i => i >= 0);
      if (!same(Array.from(delta.list), want) || delta.set.size !== want.length || !want.every(i => delta.set.has(i)) || delta.last !== (want.length ? want[want.length - 1] : null))
        failures.push(`${seed}/${step}: marks`);
    }
    const on = M.visibleOn(V, S.status, n, S.epoch, mode, kinds, null, set, delta ? delta.version : 0), full = M.visibleOf(S.status, n, mode, kinds, null, set);
    if ((on === null) !== (full === null) || (on && !same(Array.from(on), Array.from(full)))) failures.push(`${seed}/${step}: visible`);
    const markList = delta ? { id: delta, list: delta.list } : null, rule = store ? { id: store, list: ruleList } : null;
    M.timelineOn(B, S.ts, S.status, n, S.epoch, rule, markList);
    const fresh = M.timelineOf(S.ts, S.status, n, rule, markList);
    if (n && (B.start !== fresh.start || B.width !== fresh.width || !same(Array.from(B.kinds), Array.from(fresh.kinds)) || !same(Array.from(B.marks), Array.from(fresh.marks))))
      failures.push(`${seed}/${step}: timeline`);
    for (const [b, block] of rows) for (const [k, row] of block) {
      if (Math.floor(k / M.BLOCK) !== b || row.n !== k || !messages[k] || messages[k].id !== row.id) { failures.push(`${seed}/${step}: row ${k}`); break; }
    }
    const wantDrops = drops.slice(Math.max(0, drops.length - M.DROPS_LIMIT));
    if (S.dropCount !== drops.length || S.drops.length !== wantDrops.length || S.dropped !== drops.reduce((a, d) => a + d.count, 0)
        || !S.drops.every((d, i) => d.ts === Date.parse(wantDrops[i].timestamp) * 1000))
      failures.push(`${seed}/${step}: drops`);
  }
}
print(JSON.stringify({ failures: failures.slice(0, 10), steps, removals, resets, filters, marks }));
"""


@pytest.mark.skipif(not JSC.exists(), reason="needs JavaScriptCore's jsc (macOS)")
def test_a_removal_moves_what_the_tab_keeps_as_a_fresh_build_from_what_is_left() -> None:
    """After random sequences of new messages (a few, or thousands at once),
    removals of the oldest messages (the tab takes them away: columns, chips, the Anomalies
    filter, the timeline counted again, a rule's store, As anomalies marks, the rows read),
    resets, filters, rules, marks and drop events that come only when new, everything the tab
    keeps equals a fresh build from the messages left."""
    result = _run_jsc(_session_and_look() + SHIFT_SIMULATION)
    assert result["failures"] == []
    assert result["steps"] == 3600 and result["removals"] > 400 and result["resets"] > 100, result


@pytest.mark.skipif(not JSC.exists(), reason="needs JavaScriptCore's jsc (macOS)")
def test_together_and_the_field_panel_move_their_numbers() -> None:
    """Together takes the removed messages of a session away from its merged list
    (the order stays); the Field panel moves its changes listed and their numbers."""
    together = (VSCODE / "media" / "together.js").read_text(encoding="utf-8")
    field = (VSCODE / "media" / "field.js").read_text(encoding="utf-8")
    script = ("const module = { exports: {} };\n(function () {\n" + together + "\n})();\nconst T = module.exports; module.exports = {};\n(function () {\n"
              + field + "\n})();\nconst F = module.exports;\n" + r"""
function random(seed) { let x = seed >>> 0 || 1; return () => { x ^= x << 13; x >>>= 0; x ^= x >>> 17; x ^= x << 5; x >>>= 0; return x / 4294967296; }; }
const failures = [];
for (let seed = 1; seed <= 200; seed++) {
  const rnd = random(seed), sessions = [0, 1, 2].map(() => {
    const count = Math.floor(rnd() * 300), ts = Float64Array.from({ length: count }, (_, i) => i * 10 + Math.floor(rnd() * 9));
    return { count, ts };
  });
  const merged = T.mergeByTime(sessions), k = Math.floor(rnd() * 3), removed = Math.floor(rnd() * (sessions[k].count + 1));
  T.shiftMerged(merged, k, removed);
  const s = sessions[k];
  sessions[k] = { count: s.count - removed, ts: s.ts.slice(removed) };
  const fresh = T.mergeByTime(sessions);
  const part = (m, name) => Array.from(m[name].subarray(0, m.count));
  if (merged.count !== fresh.count || ["session", "number", "ts"].some(name => part(merged, name).join() !== part(fresh, name).join()))
    failures.push(`together ${seed}`);
}
// The Field panel: the changes listed and the numbers of the changes, moved down by 5.
const list = F.shiftList({ entries: [[3, 30, "a"], [5, 50, "b"], [9, 90, "c"]], from: 3, to: 12 }, 5);
const store = F.shiftChanged({ key: "k", limit: 10, numbers: [1, 4, 5, 9], from: 1, to: 12, total: 6, done: true }, 5);
print(JSON.stringify({ failures, list, store: [store.numbers, store.from, store.to, store.total, store.key] }));
""")
    result = _run_jsc(script)
    assert result["failures"] == []
    assert result["list"] == {"entries": [[0, 50, "b"], [4, 90, "c"]], "from": 0, "to": 7}
    assert result["store"] == [[0, 4], 0, 7, 4, "k"]


@pytest.mark.skipif(not JSC.exists(), reason="needs JavaScriptCore's jsc (macOS)")
def test_what_changes_has_the_group_switch_of_the_browser_viewer() -> None:
    """0.25.1: What changes in VS Code asked always with group=1 (samples[*].value); the browser
    viewer has a "Group [*]" switch. The switch is on unless the user turns it off; off, What
    changes lists each element of an array (group=0)."""
    field = (VSCODE / "media" / "field.js").read_text(encoding="utf-8")
    got = _jsc(field, """(F => ({
      on: F.whatChangesQuery("lab/demo@5001", true), off: F.whatChangesQuery("lab/demo@5001", false),
      checked: F.groupSwitch(true), unchecked: F.groupSwitch(false) }))(module.exports)""")
    assert got["on"] == {"path": "lab/demo@5001", "group": "1"}
    assert got["off"] == {"path": "lab/demo@5001", "group": "0"}
    # D-54: an On/Off segment instead of a checkbox, the same state
    assert 'id="wcGroup"' in got["checked"] and 'data-v="1" aria-pressed="true"' in got["checked"] and "Group [*]" in got["checked"]
    assert 'id="wcGroup"' in got["unchecked"] and 'data-v="0" aria-pressed="true"' in got["unchecked"] and 'data-v="1" aria-pressed="false"' in got["unchecked"]
    # The page uses them: the default is on, the choice is kept, and an older answer is not shown.
    assert "whatChangesQuery(F.path, F.wcGroup)" in field and 'group: "1"' not in field
    assert "(vscode.getState() || {}).wcGroup !== false" in field
    assert "if (my === loadNo) F.wc = wc;" in field


def test_remove_this_line_asks_first() -> None:
    # ✕ sits next to ■ on a line that listens: it asks in a modal message, as the remove of a saved file does (0.25.2)
    commands = (VSCODE / "src" / "commands.js").read_text(encoding="utf-8")
    body = commands[commands.index('"sirr.removeLine"'):commands.index('"sirr.removeSaved"')]
    assert "showWarningMessage(" in body and "modal: true" in body
    # the remove itself is removeDo.line, shared with a remove of several rows
    assert 'if (yes === "Remove") await removeDo.line(line, act);' in body
    assert 'line: (line, run) => run("saved-remove", { name: line.file, line: line.line }),' in commands


# D-38 point 14: one word for one thing -------------------------------------

@pytest.mark.skipif(not JSC.exists(), reason="needs JavaScriptCore's jsc (macOS)")
def test_one_date_form_and_the_titles_of_a_run() -> None:
    """A date is "Nov 24 14:29" ("Nov 24 2025 14:29" in another year); a run is protocol@port:
    the live view "demo@5001 · live", ended "demo@5001 · Nov 24 14:29"; two protocols on a
    shared port get two titles. The status bar says "not saved", not the server's "ad hoc"."""
    helpers = (VSCODE / "src" / "helpers.js").read_text(encoding="utf-8")
    got = _jsc(helpers, """(H => {
      const now = new Date(2026, 10, 28, 9, 0), later = new Date(2027, 0, 2, 9, 0);
      return {
        dates: [H.dateText(new Date(2026, 10, 24, 14, 29, 59), now), H.dateText(new Date(2025, 10, 24, 4, 5), now),
                H.dateText(new Date(2026, 0, 3, 0, 0), now)],
        sessions: [H.sessionDate("20261124-142905", now), H.sessionDate("20261124-142905-2", now), H.sessionDate("20261124-142905", later),
                   H.sessionDate("2026-11-24T14:29:05.123456", now), H.sessionDate("not-a-date", now), H.sessionDate("", now)],
        titles: [H.sessionTitle("demo@5001/20261124-142900", { live: true }), H.sessionTitle("status@5001/20261124-142900", { live: true }),
                 H.sessionTitle("demo@5001/20261124-142900", { now }), H.sessionTitle("demo@5001/20261124-142900", { start: "2026-11-24T14:31:02.5", now }),
                 H.sessionTitle("demo@5001/20251124-142900", { now }), H.sessionTitle("demo@5001/20261124-142900", { start: null, now })],
        origin: [H.originText({ saved: null }), H.originText({ saved: { file: "lab.run", line: 2 } })],
        status: [H.listeningText([{ port: 5009, saved: null }, { port: 5006, saved: { file: "lab.run", line: 2 } },
                                  { port: 5005, saved: { file: "lab.run", line: 1 } }, { port: 5005, saved: { file: "lab.run", line: 1 } },
                                  { port: 5010, saved: { file: "bench.run", line: 1 } }]), H.listeningText([])],
      }; })(module.exports)""")
    assert got["dates"] == ["Nov 24 14:29", "Nov 24 2025 04:05", "Jan 3 00:00"]
    assert got["sessions"] == ["Nov 24 14:29", "Nov 24 14:29", "Nov 24 2026 14:29", "Nov 24 14:29", "not-a-date", ""]
    assert got["titles"] == ["demo@5001 · live", "status@5001 · live", "demo@5001 · Nov 24 14:29", "demo@5001 · Nov 24 14:31",
                             "demo@5001 · Nov 24 2025 14:29", "demo@5001 · Nov 24 14:29"]
    assert got["origin"] == ["not saved", "lab, line 2"]
    assert got["status"] == ["bench: 5010 · lab: 5005, 5006 · not saved: 5009", "nothing listens"]


def test_one_word_for_one_thing() -> None:
    # The places that name one run use the helper; udp/PORT stays for the whole port.
    live = (VSCODE / "src" / "live.js").read_text(encoding="utf-8")
    assert "const title = sessionTitle(session, { live: true });" in live and "sessions.open(session, title, { live: true });" in live
    assert "· live`" not in live and '{ label: `${run.name}`, iconPath: uiIcon("broadcast"),' in live and '{ label: `Stop udp/${run.port}`, iconPath: uiIcon("debug-stop"),' in live
    session = (VSCODE / "src" / "session.js").read_text(encoding="utf-8")
    assert 'require("./helpers")' in session and "function sessionTitle" not in session
    assert "tab.panel.title = sessionTitle(tab.path, { start: message.info && message.info.start });" in session
    assert 'type: "open", path: tab.path, date: sessionDate(' in session
    page = (VSCODE / "media" / "session.js").read_text(encoding="utf-8")
    assert 'S.date = m.date || ""' in page and "S.date || S.path.split(\"/\")[1]" in page
    extension = (VSCODE / "extension.js").read_text(encoding="utf-8")
    assert "listeningText(running.runs)" in extension and "running.text" not in extension and "r.origin" not in extension
    # D-43 point 2: a port row is the whole port, udp/PORT; its protocols are rows under it
    for name, needle in (("helpers.js", "return { label: `udp/${port}`, description: `${all.length ? all.join(\", \") : empty}"),
                         ("helpers.js", "${first.saved ? `${originText(first)}, ` : \"\"}process ${first.pid}"),
                         ("views/recordings.js", "const row = sessionRow(config.name, session);"),
                         ("together.js", "`Together · ${sessionDate(name)}`"),
                         ("language.js", "title: sessionTitle(session),")):
        assert needle in (VSCODE / "src" / name).read_text(encoding="utf-8"), (name, needle)
    # The words of the labels.
    titles = {row["command"]: row["title"] for row in _manifest()["contributes"]["commands"]}
    # the commands of the tree menus have the category SIRR and the menu's words
    assert titles["sirr.openRecording"] == "Open"
    assert titles["sirr.openRecordingExternal"] == "Open in the browser"
    assert titles["sirr.deleteProtocol"] == "Move to trash…"
    assert titles["sirr.removeLine"] == "Remove this line…" and titles["sirr.removeSaved"] == "Remove…"
    assert titles["sirr.session.changesAsAnomalies"] == "Changes as anomalies (d)"  # a menu item, category SIRR
    settings = _manifest()["contributes"]["configuration"]["properties"]
    assert "sirr.liveTabs" in settings  # the key stays, so that settings are kept
    manifest_text = (VSCODE / "package.json").read_text(encoding="utf-8")
    for old in ("live tab", "ad hoc", "in the viewer", "Delete this protocol", "Changes of the field as anomalies"):
        assert old not in manifest_text, old
    field = (VSCODE / "media" / "field.js").read_text(encoding="utf-8")
    assert ">Changes as anomalies</button>" in field and ">As anomalies<" not in field
    commands = (VSCODE / "src" / "commands.js").read_text(encoding="utf-8")
    assert "from the ${kind} “${line.file}”?" in commands and "Remove the saved ${file.kind === \"send\" ? \"send\" : \"run\"} “${file.name}” with all its lines?" in commands
    assert 'if (yes === "Move to trash") await removeDo.protocol(item.data, act);' in commands  # shared
    assert 'protocol: (data, run) => run("protocol-delete", { name: data.name }),' in commands
    assert "saved/${" not in commands and "viewer's server" not in commands
    assert "Restart udp/${port} with" in (VSCODE / "src" / "helpers.js").read_text(encoding="utf-8")  # an action on the whole port
    assert "restartQuestion(port, before, after)" in commands
    # "ad hoc" stays only as the send form's internal value, never as a shown word.
    for path in [VSCODE / "extension.js", *sorted((VSCODE / "src").rglob("*.js")), *sorted((VSCODE / "media").glob("*.js"))]:
        for line in path.read_text(encoding="utf-8").splitlines():
            if "ad hoc" in line and not line.lstrip().startswith(("//", "/*", "*")) and not line.rstrip().endswith("*/"):
                assert '=== "ad hoc"' in line or 'origin: "ad hoc"' in line, (path.name, line)
    readme = (VSCODE / "README.md").read_text(encoding="utf-8")
    assert "ad hoc" not in readme and "live tab" not in readme and "demo@5001 · live" in readme and "Nov 24 14:29" in readme


# D-38 point 6: one selected field and the jump keys --------------------------

@pytest.mark.skipif(not JSC.exists(), reason="needs JavaScriptCore's jsc (macOS)")
def test_the_jump_keys_pure_functions() -> None:
    """← → (a second), Shift+← Shift+→ (a minute) from the receive times of the index; the places
    Backspace goes back to; ] [ from a kept page of /api/chart-changes; what g takes."""
    page = (VSCODE / "media" / "session.js").read_text(encoding="utf-8")
    got = _jsc(page, """(M => {
      const s = 1e6, ts = Float64Array.from([0, 0.5 * s, 1 * s, 1 * s, 2.5 * s, 61 * s, 62 * s]), count = ts.length;
      const vis = Uint32Array.from([1, 4, 6]);
      const places = [];
      for (let n = 0; n < 25; n++) M.placesPush(places, n);
      const kept = places.slice();
      M.placesPush(places, 24);  // the same place twice: once
      const back = [M.placesBack(places, 24, 100), M.placesBack(places, 23, 100), M.placesBack([3, 7], 5, 6), M.placesBack([], 0, 9),
                    M.placesBack([4, 4], 4, 9)];
      const page = { field: "v", first: 7, from: 10, to: 50, count: 50, list: [12, 20, 30] };
      return {
        forward: [M.timeTarget(ts, count, 0, s), M.timeTarget(ts, count, 1, s), M.timeTarget(ts, count, 4, s),
                  M.timeTarget(ts, count, 0, 60 * s), M.timeTarget(ts, count, 6, s), M.timeTarget(ts, count, 2, s, vis)],
        backward: [M.timeTarget(ts, count, 4, -s), M.timeTarget(ts, count, 2, -s), M.timeTarget(ts, count, 0, -s),
                   M.timeTarget(ts, count, 6, -60 * s), M.timeTarget(ts, count, 5, -s, vis), M.timeTarget(ts, count, -1, s)],
        places: [kept.length, kept[0], kept[19], back, M.placesShift([2, 5, 9], 4), M.PLACES],
        next: [M.changeNear(page, "v", 7, 10, 1, 50), M.changeNear(page, "v", 7, 12, 1, 50), M.changeNear(page, "v", 7, 30, 1, 50),
               M.changeNear(page, "v", 7, 30, 1, 60), M.changeNear(page, "v", 7, 5, 1, 50), M.changeNear(page, "w", 7, 10, 1, 50),
               M.changeNear(page, "v", 8, 10, 1, 50), M.changeNear(null, "v", 7, 10, 1, 50)],
        previous: [M.changeNear(page, "v", 7, 25, -1, 50), M.changeNear(page, "v", 7, 20, -1, 50), M.changeNear(page, "v", 7, 12, -1, 50),
                   M.changeNear(page, "v", 7, 60, -1, 60), M.changeNear({ ...page, from: 0 }, "v", 7, 12, -1, 50),
                   M.changeNear({ field: "v", first: null, from: 0, to: 0, count: 9, list: [] }, "v", null, 0, -1, 9)],
        goTo: ["#1,200", "1200", "1 200", "09:12:14", "+5", "-1,000", "+10s", "-1.5 s", "+2S", "#0", "#", "", "5s", "+", "abc"].map(M.parseGoTo),
      }; })(module.exports)""")
    # forward: the first message at or after the time; back: the last one at or before it
    assert got["forward"] == [2, 4, 5, 5, -1, 4]
    assert got["backward"] == [3, 0, -1, 3, 4, -1]
    length, oldest, newest, back, shifted, limit = got["places"]
    assert (length, oldest, newest, limit) == (20, 5, 24, 20)
    assert back == [23, 22, 3, -1, -1]  # the current place and places past the count are skipped
    assert shifted == [1, 5]
    assert got["next"] == [12, 20, -1, None, None, None, None, None]  # None: undefined, ask the server
    assert got["previous"] == [20, 12, None, None, -1, -1]
    assert got["goTo"] == [{"kind": "number", "n": 1199}, {"kind": "number", "n": 1199}, {"kind": "number", "n": 1199},
                           {"kind": "time", "text": "09:12:14"}, {"kind": "messages", "by": 5}, {"kind": "messages", "by": -1000},
                           {"kind": "seconds", "by": 10}, {"kind": "seconds", "by": -1.5}, {"kind": "seconds", "by": 2},
                           None, None, None, None, None, None]
    # The input box of g takes what the page reads.
    session = (VSCODE / "src" / "session.js").read_text(encoding="utf-8")
    valid = _jsc(_STUBS.replace("const module = { exports: {} };\n", "") + session,
                 '["#1,200", "1200", "1 200", "09:12:14", "+5", "-1,000", "+10s", "-1.5 s", "+2S", "#0", "#", "", "5s", "+", "abc"]'
                 ".map(module.exports.goToValid)")
    assert valid == [True] * 9 + [False] * 6


def test_the_jump_keys_and_the_selected_field_in_the_sources() -> None:
    page = (VSCODE / "media" / "session.js").read_text(encoding="utf-8")
    keys = page[page.index('document.addEventListener("keydown"'):page.index('post({ type: "ready" });')]
    # Not while the focus is in an input; ] [ also when typed with AltGr or Option
    # (many European layouts), not with Ctrl or Cmd.
    assert keys.index('el.tagName === "INPUT"') < keys.index("changeJump(")
    assert '!event.metaKey && !(event.ctrlKey && !event.altKey)' in keys
    assert keys.index("changeJump(") < keys.index("if (event.ctrlKey || event.metaKey || event.altKey) return;")
    for needle in ('k === "ArrowRight") { handled(); timeJump(back ? 60 : 1); }', 'k === "ArrowLeft") { handled(); timeJump(back ? -60 : -1); }',
                   'k === "Backspace") { handled(); goBack(); }', 'jump(at(0), "near")', "placesPush(S.places, S.sel); follow();"):
        assert needle in keys, needle
    # One meaning for each key of the tab.
    for key in ('"ArrowDown"', '"ArrowUp"', '"ArrowRight"', '"ArrowLeft"', '"Backspace"', '"PageDown"', '"PageUp"', '"Home"', '"End"',
                '"n"', '"a"', '"Escape"', '"e"', '"c"'):
        assert keys.count(f"k === {key}") == 1, key
    assert '["g", "f", "d", "w", "t", "p", "s", "r"].includes(k)' in keys  # D-41: s and r of a live view
    # Every jump keeps the place it left: n/F8, g, the timeline, ] [ and ← →.
    for name in ("function next(dir)", "function goTo(text)", "function timeJump(seconds)", "async function changeJump(dir)"):
        body = page[page.index(name):]
        body = body[:body.index("\n  }\n")]
        assert "jump(n" in body and "select(n" not in body, name
    timeline = page[page.index('$("tl").addEventListener("click"'):]
    assert "if (n >= 0) jump(n);" in timeline[:timeline.index("});")]
    change = page[page.index("async function changeJump(dir)"):]
    assert 'call("chart-changes", { path: S.path, field, numbers: "1", first: S.first,' in change
    assert '{ from: from + 1 } : { last: "1", to: from }' in change
    assert "Select a field first (click it in the message panel)." in change
    assert "No later change of ${field}." in change and "No earlier change of ${field}." in change
    assert 'if (name === "selectField") { selectField(arg); return; }' in page
    assert 'name === "nextChange") changeJump(1); else if (name === "prevChange") changeJump(-1);' in page
    assert "S.places = placesShift(S.places, removed); S.changes = null;" in page and "S.places = []; S.changes = null;" in page
    assert '<div class="toast" id="note" role="status" hidden></div>' in (VSCODE / "src" / "session.js").read_text(encoding="utf-8")
    # The extension keeps the tab's selected field; d, f and SIRR Field use it.
    tabs = (VSCODE / "src" / "session.js").read_text(encoding="utf-8")
    assert "field: null };" in tabs and "this.selectField(tab.path, String(message.path), false);" in tabs
    assert 'if (changed && tellPage) this.tell(path, "selectField", field);' in tabs
    assert '"sirr.session.nextChange": onField("nextChange")' in tabs and '"sirr.session.previousChange": onField("prevChange")' in tabs
    field = (VSCODE / "src" / "field.js").read_text(encoding="utf-8")
    delta = field[field.index("async toggleDelta(ctx)"):]
    assert "const field = this.sessions.selectedField(tab.path);" in delta
    assert "if (!c || c.field !== field) { this.mode = \"chart\"; await this.choose(tab.path, field, true); }" in delta
    assert "choose a field first (click it in the message panel, or f)" in delta
    choose = field[field.index("async choose(path, field, reveal"):]  # and `back`
    assert "this.sessions.selectField(path, field);" in choose[:choose.index("\n  }\n")]
    assert "if (this.follows(path, field)) this.choose(path, field, false);" in field
    assert "this.path === path && this.mode === \"chart\" && c && c.field && c.field !== field && !c.delta" in field
    assert "pickOne(items, {" in field and "quick.activeItems = [active];" in field
    # ] and [ are commands with their keys in the title; the arrows and Backspace are not.
    titles = {row["command"]: row["title"] for row in _manifest()["contributes"]["commands"]}
    # menu items of a field too (category SIRR: "SIRR: Next change (])" in the palette)
    assert titles["sirr.session.nextChange"] == "Next change (])"
    assert titles["sirr.session.previousChange"] == "Previous change ([)"
    palette = {m["command"]: m["when"] for m in _manifest()["contributes"]["menus"]["commandPalette"]}
    assert palette["sirr.session.nextChange"] == palette["sirr.session.previousChange"] == "sirr.sessionActive"
    assert not any("Backspace" in t or "←" in t for t in titles.values())


# D-38 point 7, docs/KEYS.md: the keys Together gets ---------------------------

@pytest.mark.skipif(not JSC.exists(), reason="needs JavaScriptCore's jsc (macOS)")
def test_together_keys_pure_functions() -> None:
    """n and N: the next and the previous anomaly of the merged list; g: a time of day, +N / -N
    rows, +Ns / -Ns seconds (no message number: a row is a message of one of the sessions)."""
    page = (VSCODE / "media" / "together.js").read_text(encoding="utf-8")
    got = _jsc(page, """(T => {
      const s = 1e6, day = new Date(2026, 10, 24, 9, 12, 0, 0).getTime() * 1000;
      // two sessions: a (statuses 0 1 0 2) and b (0 3); merged by time
      const a = { count: 4, ts: Float64Array.from([0, 2, 4, 6].map(x => day + x * s)), status: Uint8Array.from([0, 1, 0, 2]) };
      const b = { count: 2, ts: Float64Array.from([1, 5].map(x => day + x * s)), status: Uint8Array.from([0, 3]) };
      const M = T.mergeByTime([a, b]), sessions = [a, b];  // rows: a0 b0 a1(warn) a2 b1(unm) a3(err)
      const go = (sel, text) => T.goToRow(M, sel, T.parseTogetherGoTo(text));
      return {
        next: [T.anomalyRow(M, sessions, 0, 1), T.anomalyRow(M, sessions, 2, 1), T.anomalyRow(M, sessions, 4, 1), T.anomalyRow(M, sessions, 5, 1)],
        previous: [T.anomalyRow(M, sessions, 5, -1), T.anomalyRow(M, sessions, 2, -1), T.anomalyRow(null, sessions, 0, 1)],
        parse: ["09:12", "09:12:14.25", "+5", "-1,000", "+10s", "-1.5 s", "#12", "1200", "25:00", "", "abc"].map(T.parseTogetherGoTo),
        go: [go(0, "09:12:03"), go(0, "09:12:00"), go(0, "09:13"), go(0, "08:00"), go(1, "+2"), go(1, "-9"), go(1, "+99"),
             go(0, "+3s"), go(5, "-1.5s"), go(0, "-1s"), go(5, "+1s"), go(0, "#3"), T.goToRow({ count: 0 }, 0, { kind: "rows", by: 1 })],
      }; })(module.exports)""")
    assert got["next"] == [2, 4, 5, -1] and got["previous"] == [4, -1, -1]
    assert got["parse"] == [{"kind": "time", "h": 9, "min": 12, "s": 0, "ms": 0}, {"kind": "time", "h": 9, "min": 12, "s": 14, "ms": 250},
                            {"kind": "rows", "by": 5}, {"kind": "rows", "by": -1000}, {"kind": "seconds", "by": 10},
                            {"kind": "seconds", "by": -1.5}, None, None, None, None, None]
    # a time: the first row at or after it; seconds back: the last row at or before; rows: clamped
    assert got["go"] == [3, 0, -1, 0, 3, 0, 5, 3, 3, -1, -1, -1, -1]
    # The input box of g in the extension takes what the page reads.
    src = (VSCODE / "src" / "together.js").read_text(encoding="utf-8")
    valid = _jsc(_STUBS.replace("const module = { exports: {} };\n", "") + src,
                 '["09:12", "09:12:14.25", "+5", "-1,000", "+10s", "-1.5 s", "#12", "1200", "", "abc", "09:12x"]'
                 ".map(module.exports.togetherGoToValid)")
    assert valid == [True] * 6 + [False] * 5


def test_together_keys_in_the_sources() -> None:
    page = (VSCODE / "media" / "together.js").read_text(encoding="utf-8")
    keys = page[page.index('document.addEventListener("keydown"'):page.index('vscode.postMessage({ type: "ready" });')]
    for key in ('"PageUp"', '"End"', '"Home"', '"n"', '"g"'):
        assert keys.count(f'k === {key}') == 1, key
    assert "anomalyRow(M, T.sessions, Math.max(0, T.sel), back ? -1 : 1)" in keys
    assert 'vscode.postMessage({ type: "goTo" })' in keys
    assert 'if (m.type === "goto") { goTo(String(m.text || "")); return; }' in page
    src = (VSCODE / "src" / "together.js").read_text(encoding="utf-8")
    assert 'if (m.type === "goTo") {' in src and 'web.postMessage({ type: "goto", text });' in src
    assert 'if (m.type === "info") { vscode.window.setStatusBarMessage(`SIRR: ${m.text}`, 3000); return; }' in src


@pytest.mark.skipif(not JSC.exists(), reason="needs JavaScriptCore's jsc (macOS)")
def test_go_to_a_time_compares_numbers() -> None:
    """Typing g 09:12:14 in the session tab finds 09:12:14.250 (a string compare went on to
    09:12:15), and a one-digit hour works (9:12)."""
    page = (VSCODE / "media" / "session.js").read_text(encoding="utf-8")
    got = _jsc(page, """(M => {
      const at = (h, m, s, ms) => new Date(2026, 10, 24, h, m, s, ms).getTime() * 1000;
      const ts = Float64Array.from([at(9, 11, 59, 900), at(9, 12, 14, 250), at(9, 12, 15, 0), at(10, 0, 0, 0)]), n = ts.length;
      return ["09:12:14", "9:12", "09:12:14.250", "09:12:14.251", "9:12:15", "10:00", "10:00:01", "08:00", "abc", "#3"]
        .map(t => M.timeOfDayAt(ts, n, t)).concat([M.timeOfDayAt(ts, 0, "09:12")]);
    })(module.exports)""")
    assert got == [1, 1, 1, 2, 2, 3, -1, 0, -1, -1, -1]
    assert "n = timeOfDayAt(S.ts, S.count, t);" in page and "t.padEnd(12" not in page


# the live tab (D-38 points 2 and 4) ------------------------------------------

@pytest.mark.skipif(not JSC.exists(), reason="needs JavaScriptCore's jsc (macOS)")
def test_the_bar_of_a_live_tab_pure_functions() -> None:
    """The rate over the last 2 s as the terminal computes it (src/sirr/core/state.py), the time
    since the last datagram (since the session's start before the first one), NO DATA after the
    run's timeout, and the texts of the bar."""
    from sirr.core.state import RATE_WINDOW_SECONDS
    from sirr.run.runspec import DEFAULT_NO_DATA_TIMEOUT_SECONDS

    page = (VSCODE / "media" / "session.js").read_text(encoding="utf-8")
    got = _jsc(page, """(M => {
      const s = 1e6, t0 = 1e15;
      // 50 messages a second for 10 s from t0 + 1 s
      const ts = Float64Array.from({ length: 500 }, (_, i) => t0 + s + i * 20000), n = ts.length, last = ts[n - 1];
      const r = x => Math.round(x * 10) / 10;
      return {
        window: M.RATE_WINDOW_US, timeout: M.NO_DATA_DEFAULT_S,
        rate: [r(M.liveRate(ts, n, last, t0)), r(M.liveRate(ts, n, last + 1 * s, t0)), r(M.liveRate(ts, n, last + 3 * s, t0)),
               r(M.liveRate(ts, 50, ts[49], t0)), r(M.liveRate(ts, 0, last, t0)), r(M.liveRate(ts, 10, ts[9], 0))],
        now: [M.liveNow(ts, n, last + 0.5 * s, t0, 5), M.liveNow(ts, n, last + 5 * s, t0, 5), M.liveNow(ts, n, last + 12.7 * s, t0, 5),
              M.liveNow(ts, n, last + 60 * s, t0, null), M.liveNow(ts, 0, t0 + 6 * s, t0, 5), M.liveNow(ts, 0, t0 + 6 * s, 0, 5)]
             .map(x => ({ ...x, rate: r(x.rate), since: x.since === null ? null : r(x.since) })),
        since: [0, 0.99, 1, 12.7, 59.9, 60, 184, 3600, 7505].map(M.sinceText),
        bar: [M.liveBar(M.liveNow(ts, n, last + 0.2 * s, t0, 5), { ip: "203.0.113.5", port: 40001 }),
              M.liveBar(M.liveNow(ts, n, last + 12.3 * s, t0, 5), { ip: "203.0.113.5", port: 40001 }),
              M.liveBar(M.liveNow(ts, 0, t0 + 2 * s, t0, 5), null)],
      }; })(module.exports)""")
    assert got["window"] == RATE_WINDOW_SECONDS * 1e6 and got["timeout"] == DEFAULT_NO_DATA_TIMEOUT_SECONDS
    # 50 a second; 1 s later half of the window is empty; 3 s later nothing; a session younger
    # than the window: over its age (50 messages in its first 1.98 s); without its start: from the first
    assert got["rate"] == [50.0, 25.0, 0.0, 25.3, 0.0, 55.6]
    assert got["now"] == [
        {"rate": 37.5, "since": 0.5, "noData": False, "any": True}, {"rate": 0.0, "since": 5.0, "noData": True, "any": True},
        {"rate": 0.0, "since": 12.7, "noData": True, "any": True}, {"rate": 0.0, "since": 60.0, "noData": False, "any": True},
        {"rate": 0.0, "since": 6.0, "noData": True, "any": False}, {"rate": 0.0, "since": None, "noData": False, "any": False}]
    assert got["since"] == ["< 1 s", "< 1 s", "1 s", "12 s", "59 s", "1 min 0 s", "3 min 4 s", "1 h 0 min", "2 h 5 min"]
    assert got["bar"] == [
        {"badge": "● LIVE", "warn": False, "rate": "45.0 msg/s", "last": "last < 1 s ago", "from": "from 203.0.113.5:40001"},
        {"badge": "NO DATA 12 s", "warn": True, "rate": "0.0 msg/s", "last": "last 12 s ago", "from": "from 203.0.113.5:40001"},
        {"badge": "● LIVE", "warn": False, "rate": "0.0 msg/s", "last": "no datagram yet", "from": ""}]


@pytest.mark.skipif(not JSC.exists(), reason="needs JavaScriptCore's jsc (macOS)")
def test_a_changed_field_stays_lit_for_four_draws() -> None:
    """The terminal's rule (HighlightTracker): lit in the draw of its change and three more; a
    new change lights it again; the rows of the messages between two draws count."""
    from sirr.core.changes import HIGHLIGHT_STABLE_REFRESHES, HighlightTracker

    page = (VSCODE / "media" / "session.js").read_text(encoding="utf-8")
    draws = [["a"], [], ["b"], [], [], ["a"], [], [], [], [], []]
    got = _jsc(page, f"""(M => {{
      const lit = new Map(), out = [];
      for (const changed of {json.dumps(draws)}) out.push([...M.litStep(lit, changed).keys()].sort());
      const rows = {{ 3: {{ c: ["x", "y"] }}, 4: {{ s: 1 }}, 6: {{ c: ["z"] }} }};
      return {{ draws: M.LIT_DRAWS, out,
        rows: [...M.rowsChanged(n => rows[n], 3, 5)].sort(),
        leaves: [M.changedLeaves(null, {{ a: 1 }}), M.changedLeaves({{ a: 1, b: {{ name: "x", value: 1 }} }}, {{ a: 1, b: {{ name: "y", value: 2 }}, c: 3 }})] }};
    }})(module.exports)""")
    tracker = HighlightTracker()
    expected = [sorted(tracker.refresh({(p,) for p in changed})) for changed in draws]
    assert got["draws"] == HIGHLIGHT_STABLE_REFRESHES == 4
    assert got["out"] == [[p[0] for p in paths] for paths in expected]
    assert got["out"][:5] == [["a"], ["a"], ["a", "b"], ["a", "b"], ["b"]]
    assert got["rows"] == ["x", "y"] and got["leaves"] == [[], ["b", "c"]]


def test_the_live_tab_in_the_sources() -> None:
    page = (VSCODE / "media" / "session.js").read_text(encoding="utf-8")
    # the bar: its live part, the source asked while the run records, the timeout asked once
    assert '<span class="live" data-live>● LIVE</span>' in page and "data-rate" in page and "data-from" in page
    assert "if (first || S.running) spec.source = true;" in page
    assert "if (first && S.live && S.noDataAfter === undefined) runTimeout();" in page
    assert 'need({ live: true, hits: Boolean(a.hits) })' in page and "if (all || d.bar || d.live) drawLive();" in page
    assert ".live.nodata { color: var(--warn); }" in (VSCODE / "media" / "session.css").read_text(encoding="utf-8")
    # lit for four draws only while following live; ended or paused: what changed in the message shown
    assert "if (!(S.live && S.follow)) { S.lit.clear(); S.litN = -1; clearTimeout(litTimer); return null; }" in page
    assert "const changed = drawLit ? drawLit.has(p) : changedNow;" in page


@pytest.mark.skipif(not JSC.exists(), reason="needs JavaScriptCore's jsc (macOS)")
def test_closing_a_live_tab_asks_only_when_it_should() -> None:
    helpers = (VSCODE / "src" / "helpers.js").read_text(encoding="utf-8")
    got = _jsc(helpers, """(H => {
      const base = { enabled: true, closing: false, live: true, run: "demo@5001", running: ["demo@5001", "status@5001"], open: [] };
      const ask = change => H.askOnClose({ ...base, ...change });
      return {
        ask: [ask({}), ask({ enabled: false }), ask({ closing: true }), ask({ live: false }), ask({ running: ["status@5001"] }),
              ask({ open: ["demo@5001"] }), ask({ open: ["status@5001"] }), ask({ run: "" })],
        question: [H.closeQuestion("demo@5001", 1779, ["demo@5001"]), H.closeQuestion("demo@5001", 1, ["demo@5001", "status@5001"]),
                   H.closeQuestion("demo@5001", undefined, [])],
        all: [H.stopAllQuestion(["demo@5001", "status@5001", "demo@5014"]), H.stopAllQuestion(null)],
      }; })(module.exports)""")
    # asked; the setting off; the window closes; ended; the run no longer records; another view of it; another run's view
    assert got["ask"] == [True, False, False, False, False, False, True, False]
    assert got["question"] == [
        {"message": "demo@5001 still records (1,779 messages). Stop recording?",
         "detail": "Stop recording stops udp/5001; the session is kept."},
        {"message": "demo@5001 still records (1 message). Stop recording?",
         "detail": "Stop recording stops udp/5001: demo@5001, status@5001. The sessions are kept."},
        {"message": "demo@5001 still records. Stop recording?", "detail": "Stop recording stops udp/5001; the session is kept."}]
    assert got["all"] == ["Stop every run? demo@5001, status@5001, demo@5014", "Stop every run?"]


def test_the_close_question_and_stop_every_run_in_the_sources() -> None:
    setting = _manifest()["contributes"]["configuration"]["properties"]["sirr.askOnCloseLive"]
    assert setting["type"] == "boolean" and setting["default"] is True
    src = (VSCODE / "src" / "session.js").read_text(encoding="utf-8")
    # after the tab is closed (VS Code tells only then); a modal; Keep recording is the close button
    assert "this.closedLive(tab).then(undefined, () => {});" in src
    assert 'get("askOnCloseLive", true)' in src
    assert 'const stop = { title: "Stop recording" }, keep = { title: "Keep recording", isCloseAffordance: true };' in src
    assert "showWarningMessage(ask.message, { modal: true, detail: ask.detail }, stop, keep)" in src
    assert 'if (choice === stop) await vscode.commands.executeCommand("sirr.stop", { data: { port } });' in src
    assert "open: this.liveRuns()" in src and "this.togetherTabs.liveRuns()" in src
    together = (VSCODE / "src" / "together.js").read_text(encoding="utf-8")
    assert "if (live) this.live.set(key, paths);" in together and 'if (m.type === "ended") { this.live.delete(key);' in together
    assert "sessionTabs.closing = true" in (VSCODE / "extension.js").read_text(encoding="utf-8")
    commands = (VSCODE / "src" / "commands.js").read_text(encoding="utf-8")
    body = commands[commands.index('"sirr.stopAll": async () => {'):commands.index('"sirr.saveRun"')]
    assert "showWarningMessage(stopAllQuestion(names), { modal: true," in body and 'const stop = "Stop every run";' in body
    # a single ■ does not ask
    single = commands[commands.index('"sirr.stop": async item => {'):commands.index('"sirr.stopAll"')]
    assert "showWarningMessage" not in single


# Recordings and the trash ------------------------------------------------------

@pytest.mark.skipif(not JSC.exists(), reason="needs JavaScriptCore's jsc (macOS)")
def test_the_rows_of_recordings_and_the_trash_question() -> None:
    helpers = (VSCODE / "src" / "helpers.js").read_text(encoding="utf-8")
    got = _jsc(helpers, """(H => {
      const now = new Date(2026, 10, 28, 9, 0);
      const local = (h, m, s) => new Date(2026, 10, 24, h, m, s).toISOString();
      const ended = { name: "20261124-145800", size: 12.3 * 1024 * 1024, modified: 0, running: false,
                      info: { start: local(14, 58, 0).replace("Z", "123+00:00"), end: local(15, 10, 30),
                              counters: { recorded: 100000, warned: 3, errors: 0 } } };
      const recording = { name: "20261124-151200", size: 2048, running: true,
                          info: { start: local(15, 12, 0), end: null, counters: { recorded: 10, warned: 1, errors: 1 } } };
      const broken = { name: "20261124-160000-2", size: 0, running: false, modified: new Date(2026, 10, 24, 18, 5, 0).getTime(),
                       info: { start: local(16, 0, 0), end: null, counters: { recorded: 5, warned: 0, errors: 2 } } };
      const old = { name: "20251124-080000", size: 500, running: false, info: null };
      return {
        rows: [ended, recording, broken, old].map(s => H.sessionRow("demo@5001", s, now)),
        durations: [0, 59.4, 60, 754, 3600, 7500, 90000].map(H.durationText),
        question: H.trashSessionQuestion("demo@5001/20261124-145800", local(14, 58, 0), now),
      }; })(module.exports)""")
    assert got["rows"] == [
        {"label": "Nov 24 14:58", "description": "12 min · 100,000 msg · 3 ⚠ 0 ✗", "tooltip": "demo@5001/20261124-145800 · 12.3 MB",
         "context": "session", "path": "demo@5001/20261124-145800"},
        {"label": "Nov 24 15:12", "description": "recording", "tooltip": "demo@5001/20261124-151200 · 2 KB",
         "context": "session-live", "path": "demo@5001/20261124-151200"},
        {"label": "Nov 24 16:00", "description": "≥ 2 h 05 min · 5 msg · 0 ⚠ 2 ✗",
         "tooltip": "demo@5001/20261124-160000-2 · empty\nnot shut down properly: the duration is up to the last update of session.json",
         "context": "session", "path": "demo@5001/20261124-160000-2"},
        {"label": "Nov 24 2025 08:00", "description": "", "tooltip": "demo@5001/20251124-080000 · 500 B\nnot shut down properly: the duration is up to the last update of session.json",
         "context": "session", "path": "demo@5001/20251124-080000"}]
    assert got["durations"] == ["0 s", "59 s", "1 min", "12 min", "1 h 00 min", "2 h 05 min", "1 d 1 h"]
    assert got["question"] == {"message": "Move the session “demo@5001 · Nov 24 14:58” to the trash?",
                               "detail": "runs: sirr session delete demo@5001/20261124-145800 --yes", "button": "Move to trash"}


def test_move_to_trash_of_a_session_in_the_sources() -> None:
    manifest = _manifest()["contributes"]
    titles = {row["command"]: row["title"] for row in manifest["commands"]}
    assert titles["sirr.deleteSession"] == "Move to trash…"
    menu = manifest["menus"]["view/item/context"]
    # only on a session that ended: a session recorded now has the context session-live
    (entry,) = [m for m in menu if m["command"] == "sirr.deleteSession"]
    assert entry["when"] == "view == sirr.recordings && viewItem == session" and not entry["group"].startswith("inline")
    assert {"command": "sirr.deleteSession", "when": "false"} in manifest["menus"]["commandPalette"]
    # the other session items stay on both
    both = {m["command"] for m in menu if m["when"] == "view == sirr.recordings && viewItem =~ /^session(-live)?$/"}
    assert {"sirr.openRecording", "sirr.openRecordingExternal", "sirr.recordingTogether", "sirr.replay", "sirr.export"} == both
    assert not any(m["when"].endswith("viewItem == session-live") for m in menu)
    recordings = (VSCODE / "src" / "views" / "recordings.js").read_text(encoding="utf-8")
    assert "context: row.context" in recordings and "sizeText" not in recordings
    helpers = (VSCODE / "src" / "helpers.js").read_text(encoding="utf-8")
    assert 'context: session.running ? "session-live" : "session"' in helpers
    commands = (VSCODE / "src" / "commands.js").read_text(encoding="utf-8")
    body = commands[commands.index('"sirr.deleteSession": async item => {'):]
    body = body[:body.index("\n    },\n") + 7]
    assert "if (!data || !data.path || data.running) return;" in body
    assert "{ modal: true, detail: question.detail" in body and "question.button" in body
    # the move itself is removeDo.session, shared with a remove of several rows
    assert "const answer = await removeDo.session(data, act);" in body
    shared = commands[commands.index("    session: async (data, run) => {"):]
    shared = shared[:shared.index("\n    },\n")]
    assert 'await run("session-delete", { path: data.path });' in shared and "if (answer) sessions.closeSession(data.path);" in shared
    session = (VSCODE / "src" / "session.js").read_text(encoding="utf-8")
    assert "closeSession(path) {" in session and "this.togetherTabs.withSession(path)" in session
    together = (VSCODE / "src" / "together.js").read_text(encoding="utf-8")
    assert 'key.startsWith("rec:") && key.slice(4).split("|").includes(path)' in together
    monitor = (VSCODE / "src" / "views" / "monitor.js").read_text(encoding="utf-8")
    assert "`last ${" not in monitor


# D-38 points 1, 3, 11, 15: Monitor and the menus of the trees ----------------

def _when_holds(when: str, facts: dict[str, str]) -> bool:
    """The when clauses of the tree menus: terms joined by &&, each `key == value` or
    `key =~ /regex/` (the only forms the manifest uses there)."""
    for term in (t.strip() for t in when.split("&&")):
        if "=~" in term:
            key, pattern = (x.strip() for x in term.split("=~"))
            if not re.search(pattern.strip("/"), facts.get(key, "")):
                return False
        else:
            key, value = (x.strip() for x in term.split("=="))
            if facts.get(key) != value:
                return False
    return True


def _place(view: str, item: str) -> tuple[list[str], list[str]]:
    """The inline buttons and the context menu (in VS Code's order) of a tree row."""
    menu = [m for m in _manifest()["contributes"]["menus"]["view/item/context"]
            if _when_holds(m["when"], {"view": view, "viewItem": item})]
    def order(m: dict) -> tuple[str, int]:
        group, _, at = m.get("group", "").partition("@")
        return group, int(at or 0)
    inline = [m["command"] for m in sorted(menu, key=order) if m.get("group", "").startswith("inline")]
    items = [m["command"] for m in sorted(menu, key=order) if not m.get("group", "").startswith("inline")]
    return inline, items


PLACES = {  # context value: (view, inline buttons, menu items in order)
    "run-line-live": ("sirr.monitor", ["sirr.stop"], ["sirr.openLive", "sirr.stop", "sirr.openInTerminal", "sirr.removeLine"]),
    "run-line": ("sirr.monitor", ["sirr.startLine"], ["sirr.startLine", "sirr.removeLine"]),
    "saved-run-live": ("sirr.monitor", ["sirr.stopSaved"], ["sirr.stopSaved", "sirr.togetherLive", "sirr.addLine", "sirr.removeSaved"]),
    "saved-run": ("sirr.monitor", ["sirr.startSaved"], ["sirr.startSaved", "sirr.addLine", "sirr.removeSaved"]),
    "running-adhoc": ("sirr.monitor", ["sirr.stop"], ["sirr.openLive", "sirr.saveRun", "sirr.openInTerminal", "sirr.stop"]),
    "group": ("sirr.monitor", [], []),
    # D-43 points 2, 4 and 5: a port opened here (▷ starts it), the protocols of a
    # port and its ≠ other; no ▷ or ■ on a protocol row
    "add-port": ("sirr.monitor", [], []),
    # + (Add a protocol…) beside ▷ on a port row that does not listen, and in its menu
    "port-pending": ("sirr.monitor", ["sirr.addToPort", "sirr.startLine"], ["sirr.startLine", "sirr.addToPort", "sirr.removePort"]),
    "port-protocol-live": ("sirr.monitor", [], ["sirr.openLive", "sirr.removeFromPort"]),
    "port-protocol-pending": ("sirr.monitor", [], ["sirr.removeFromPort"]),
    "port-protocol": ("sirr.monitor", [], []),
    "port-other": ("sirr.monitor", [], ["sirr.openLive"]),
    "session": ("sirr.recordings", [], ["sirr.openRecording", "sirr.recordingTogether", "sirr.replay", "sirr.export",
                                         "sirr.openRecordingExternal", "sirr.deleteSession"]),
    "session-live": ("sirr.recordings", [], ["sirr.openRecording", "sirr.recordingTogether", "sirr.replay", "sirr.export",
                                              "sirr.openRecordingExternal"]),
    "add-line": ("sirr.monitor", [], []),
    "recording": ("sirr.recordings", [], []),
    "protocol": ("sirr.protocols", [], ["sirr.listenWith", "sirr.sendWith", "sirr.newRulesFile", "sirr.copyProtocol",
                                        "sirr.updateProtocol", "sirr.deleteProtocol"]),
    "rules": ("sirr.protocols", [], []),
    "schema": ("sirr.protocols", [], []),
    # D-43 point 3: a target and its protocols
    "send-line": ("sirr.send", ["sirr.sendSaved"], ["sirr.openSendLine", "sirr.sendSaved", "sirr.removeFromTarget"]),
    "send-target": ("sirr.send", ["sirr.sendSaved"], ["sirr.sendSaved", "sirr.removeTarget"]),
    "send-line-sending": ("sirr.send", ["sirr.stopSend"], ["sirr.openSendLine", "sirr.stopSend", "sirr.removeFromTarget"]),
    "send-target-sending": ("sirr.send", ["sirr.stopSend"], ["sirr.stopSend", "sirr.sendSaved", "sirr.removeTarget"]),
    "send-target-empty": ("sirr.send", [], ["sirr.removeTarget"]),
    "sending": ("sirr.send", ["sirr.stopSend"], ["sirr.stopSend"]),
    "send-form": ("sirr.send", ["sirr.sendSaved"], ["sirr.openSendForm", "sirr.saveSendForm"]),
    "send-form-sending": ("sirr.send", ["sirr.stopSend"], ["sirr.openSendForm", "sirr.saveSendForm", "sirr.stopSend"]),
    # a rule of the Rule hits view in SIRR Details (a click filters the tab; its menu: the rule)
    "rule-hit": ("sirr.ruleHits", [], ["sirr.session.openRule"]),
}


@pytest.mark.parametrize("context", sorted(PLACES))
def test_each_place_has_one_inline_button_and_its_menu(context: str) -> None:
    view, inline, items = PLACES[context]
    assert _place(view, context) == (inline, items)
    icons = {row["command"]: _icon_name(row.get("icon")) for row in _manifest()["contributes"]["commands"]}
    if context == "port-pending":  # + to add protocols without a drag, then ▷
        assert [icons[c] for c in inline] == ["$(add)", "$(play)"]
        return
    assert len(inline) <= 1
    assert all(icons[c] in ("$(play)", "$(debug-stop)") for c in inline)  # ▶ or ■ only
    # a row with a click action starts its menu with it
    if context in ("run-line-live", "running-adhoc", "port-protocol-live", "port-other"):
        assert items[0] == "sirr.openLive"
    if context.startswith("port-protocol"):
        assert inline == []  # D-43 point 5
    if context.startswith("session"):
        assert items[0] == "sirr.openRecording"


def test_the_menus_of_the_trees_in_the_manifest() -> None:
    manifest = _manifest()["contributes"]
    menu = manifest["menus"]["view/item/context"]
    commands = {row["command"]: row for row in manifest["commands"]}
    # every item names a view and a context value of the places above
    for m in menu:
        assert m["when"].startswith("view == sirr.") and "viewItem" in m["when"], m
        # (a view of SIRR Details has a twin "…Side" in the activity bar container of an older VS Code)
        assert any(_when_holds(m["when"], {"view": v, "viewItem": context})
                   for context, (view, _, _) in PLACES.items() for v in (view, f"{view}Side")), m
    assert _place("sirr.ruleHitsSide", "rule-hit") == _place("sirr.ruleHits", "rule-hit")
    # "Open in the browser" only on a recording (D-34 rule 8): not on a run
    for context, (view, _, _) in PLACES.items():
        if not context.startswith("session"):
            assert "sirr.openRecordingExternal" not in _place(view, context)[1], context
    # every Remove and trash item ends in "…" (it asks first)
    for command in ("sirr.removeLine", "sirr.removeSaved", "sirr.removeFromTarget", "sirr.removeTarget", "sirr.deleteProtocol",
                    "sirr.deleteSession", "sirr.removePort", "sirr.removeFromPort"):
        assert commands[command]["title"].endswith("…"), command
    for row in manifest["commands"]:
        if re.match(r"(Remove|Move to trash)", row["title"].replace("SIRR: ", "")):
            assert row["title"].endswith("…"), row
    # the menu's words, with the category SIRR in the Command Palette
    assert {c: commands[c]["title"] for c in ("sirr.openLive", "sirr.openInTerminal", "sirr.saveRun", "sirr.togetherLive",
                                              "sirr.listenWith", "sirr.sendWith", "sirr.newRulesFile", "sirr.copyProtocol",
                                              "sirr.updateProtocol", "sirr.openSendLine")} == {
        "sirr.openLive": "Open the live view", "sirr.openInTerminal": "Open in a terminal…", "sirr.saveRun": "Save as a saved run…",
        "sirr.togetherLive": "Together (live)", "sirr.listenWith": "Listen on a port with this protocol…",
        "sirr.sendWith": "Send with this protocol…", "sirr.newRulesFile": "New rules file (a copy)…",
        "sirr.copyProtocol": "Copy this protocol…", "sirr.updateProtocol": "Update from a file…",
        "sirr.openSendLine": "Open in a send form"}
    in_menus = {m["command"] for m in menu} | {m["command"] for m in manifest["menus"]["webview/context"]}
    # and the "…" menu of a session tab (editor/title, not an icon)
    in_menus |= {m["command"] for m in manifest["menus"]["editor/title"]
                 if m["when"].startswith("activeWebviewPanelId") and not m["group"].startswith("navigation")}
    for row in manifest["commands"]:
        if row["command"] in in_menus:
            assert row.get("category") == "SIRR" and not row["title"].startswith("SIRR"), row
        else:
            assert "category" not in row, row
    # no two commands of the Command Palette with the same words; a command that needs a tree row is not in it
    hidden = {p["command"] for p in manifest["menus"]["commandPalette"] if p["when"] == "false"}
    shown = [row.get("category", "") + row["title"].replace("SIRR: ", "") for row in manifest["commands"] if row["command"] not in hidden]
    assert len(shown) == len(set(shown)), sorted(shown)
    assert {"sirr.stopSaved", "sirr.startSaved", "sirr.startLine", "sirr.listenWith",
            "sirr.sendWith", "sirr.openRecording", "sirr.removeLine", "sirr.removeSaved", "sirr.removePort", "sirr.removeFromPort"} <= hidden
    # Stop has a palette form now, the run of the active live tab (test_the_session_actions_in_the_manifest)
    assert "sirr.stop" not in hidden
    assert "sirr.openLive" not in hidden  # without a row: the pick list of what listens
    # Build protocol on a right-click in Explorer, and the editor title button stays
    when = "resourceExtname == .hexpat || resourceExtname == .ksy"
    assert {"command": "sirr.buildProtocol", "when": when, "group": "navigation"} in manifest["menus"]["explorer/context"]
    assert any(m["command"] == "sirr.buildProtocol" and m["when"] == when for m in manifest["menus"]["editor/title"])
    assert commands["sirr.buildProtocol"]["title"] == "SIRR: Build protocol"


def test_the_trees_and_their_commands_in_the_sources() -> None:
    monitor = (VSCODE / "src" / "views" / "monitor.js").read_text(encoding="utf-8")
    for gone in ('"Running"', "open live view", "nothing listens", "open-live", "Saved runs"):
        assert gone not in monitor, gone
    assert ": row.click ? { command: row.click" in monitor  # "+ add a line" opens the listen form of its saved run
    assert "portsTree(runs, savedRuns, left)" in monitor and '"Listen on a port…' not in monitor  # D-47: Open a port… only
    assert 'command: row.open ? { command: "sirr.openLive"' in monitor  # a click on what listens; none on an idle line
    protocols = (VSCODE / "src" / "views" / "protocols.js").read_text(encoding="utf-8")
    assert '"+ new rules file (a copy)"' not in protocols and "add-rules" not in protocols
    commands = (VSCODE / "src" / "commands.js").read_text(encoding="utf-8")
    # Update from a file and Build protocol share one flow (Problems, the restart offered)
    assert commands.count("await buildFrom(") == 2
    update = commands[commands.index('"sirr.updateProtocol": async item => {'):]
    update = update[:update.index("\n    },\n")]
    assert "await buildFrom(vscode.Uri.file(file), { name: protocol, update: true });" in update and "afterAdd" not in update
    build = commands[commands.index("async function buildFrom("):commands.index("function showBuildProblems(")]
    assert "showBuildProblems(answer.problems || [], target);" in build and "`Restart udp/${ports.join(\", \")}`" in build
    assert "document.isDirty && !(await document.save())" in build
    # the protocol's menu does what a drop does
    assert '"sirr.listenWith": async item => { if (item && item.data && item.data.name) await portInput(item.data.name, null); },' in commands
    assert '"sirr.sendWith": async item => { if (item && item.data && item.data.name) await dropOnSend(undefined, [item.data.name]); },' in commands
    assert '"sirr.startAgain"' not in commands  # Recent is gone (D-46)
    # a port row opens one live view of its port; Open in a terminal… takes a line too
    assert "if (data && data.portRow) await live.openPort(Number(data.port));" in commands
    assert 'words = ["run", ...data.args.map(String)];' in commands
    # each Remove and trash asks in a modal question that names the thing
    for command, needle in (("sirr.removeLine", "Remove the line “"), ("sirr.removeSaved", "Remove the saved "),
                            ("sirr.deleteProtocol", "Move the protocol “"), ("sirr.deleteSession", "trashSessionQuestion(")):
        body = commands[commands.index(f'"{command}": async item => {{'):]
        body = body[:body.index("\n    },\n")]
        assert "modal: true" in body and needle in body, command
    assert 'kind.startsWith("saved-run") || kind === "add-line" ? data.name' in commands  # a drop on "+ add a line"


@pytest.mark.skipif(not JSC.exists(), reason="needs JavaScriptCore's jsc (macOS)")
def test_one_list_of_ports() -> None:
    """helpers.js portsTree: always "Ports"; one saved run directly (D-25 rule 5), several as
    groups by name, each with its "+ add a line" row; the ports no saved line holds in a "not
    saved" group. D-43 point 2: one row for each port, udp/PORT, "meter, status ·
    listening", with a row for each protocol and, while it listens, ≠ other (its unmatched
    session); a line is a port row for each port it names. ● "listening" and ○ idle (the
    own icons sirr-port-live, sirr-port-idle and sirr-saved-run; a pure group keeps its codicon)."""
    helpers = (VSCODE / "src" / "helpers.js").read_text(encoding="utf-8")
    got = _jsc(helpers, """(H => {
      const run = (name, port, extra) => Object.assign({ name, protocol: name.startsWith("port-") ? null : name.split("@")[0], port, pid: 7, command: `sirr run ${name.split("@")[0]} --port ${port}`, saved: null, rules_file: null, start: "t" }, extra || {});
      const lab = { name: "lab", kind: "run", lines: [{ line: 1, args: ["demo", "--port", "5001"], command: "sirr run demo --port 5001" },
                                                      { line: 2, args: ["meter", "--port", "5005,5006"], command: "sirr run meter --port 5005,5006" }] };
      const bench = { name: "bench", kind: "run", lines: [{ line: 1, args: ["--port", "5009"], command: "sirr run --port 5009" }] };
      const empty = { name: "x", kind: "run", lines: [], problem: "bad line 3" };
      const shape = row => [row.label, row.description, row.context, row.icon, Boolean(row.open), row.children.map(shape)];
      const runs = [run("demo@5001", 5001, { saved: { file: "lab.run", line: 1 } }), run("meter@5006", 5006), run("demo@5014", 5014),
                    run("status@5014", 5014, { rules_file: "night.rules.ini" }), run("port-5020-unmatched", 5020)];
      const one = H.portsTree(runs, [lab]);
      const shared = one.children[4].children[0];
      return {
        none: shape(H.portsTree([], [])),
        noneSaved: shape(H.portsTree([run("demo@5001", 5001)], [])),
        one: shape(one),
        two: shape(H.portsTree(runs, [lab, bench])),
        problem: shape(H.portsTree([], [empty])),
        open: [one.children[0].open, shared.open, shared.children[1].open, shared.children[2].open],
        data: [one.data, one.children[0].data, shared.data.portRow, shared.data.name, shared.children[1].data, shared.children[2].data,
               one.children[1].children[0].data],
        add: [one.children[3].click, one.children[3].data],
        // a saved line with two protocols where one listens, and a protocol of the port the line does not name
        // (the server places meter@5005 under the line that started it; the port's other run goes with it)
        partial: shape(H.portsTree([run("meter@5005", 5005, { saved: { file: "lab.run", line: 1 }, saved_how: "started" }), run("weather@5005", 5005)],
                                   [{ name: "lab", kind: "run", lines: [{ line: 1, args: ["meter", "status", "--port", "5005", "--rules", "bench"], command: "c" }] }]).children[0]),
      }; })(module.exports)""")
    assert got["none"] == ["Ports", "", "group", "list-unordered", False, []]
    other = ["≠ other", "", "port-other", "sirr-recording", True, []]
    assert got["noneSaved"] == ["Ports", "", "group", "list-unordered", False, [
        ["not saved", "", "group", "sirr-not-saved", False, [["udp/5001", "demo · listening", "running-adhoc", "sirr-port-live", True, [
            ["demo", "", "port-protocol-live", "sirr-protocol", True, []], other]]]]]]
    not_saved = ["not saved", "", "group", "sirr-not-saved", False, [
        ["udp/5014", "demo, status · listening", "running-adhoc", "sirr-port-live", True, [  # a shared port: one row, its protocols under it
            ["demo", "", "port-protocol-live", "sirr-protocol", True, []],
            ["status", "night.rules.ini", "port-protocol-live", "sirr-protocol", True, []], other]],
        ["udp/5020", "no protocol · listening", "running-adhoc", "sirr-port-live", True, [other]]]]  # D-23: bytes only
    add = ["Add a line…", "", "add-line", "add", False, []]
    lab_lines = [["udp/5001", "demo · listening", "run-line-live", "sirr-port-live", True, [["demo", "", "port-protocol-live", "sirr-protocol", True, []], other]],
                 ["udp/5005", "meter", "run-line", "sirr-port-idle", False, [["meter", "", "port-protocol", "sirr-protocol", False, []]]],
                 ["udp/5006", "meter · listening", "run-line-live", "sirr-port-live", True, [["meter", "", "port-protocol-live", "sirr-protocol", True, []], other]],
                 add]
    assert got["one"] == ["Ports", "lab", "saved-run-live", "sirr-saved-run", False, [*lab_lines, not_saved]]
    assert got["two"] == ["Ports", "", "group", "list-unordered", False, [
        ["lab", "2 lines", "saved-run-live", "sirr-saved-run", False, lab_lines],
        ["bench", "1 line", "saved-run", "sirr-saved-run", False, [["udp/5009", "no protocol", "run-line", "sirr-port-idle", False, []], add]],
        not_saved]]
    assert got["problem"] == ["Ports", "x · bad line 3", "saved-run", "sirr-saved-run", False, [add]]
    # a click on a port opens its live view (one for the port: commands.js openLive with data.portRow), on a protocol its run's
    assert got["open"] == [["demo@5001"], ["demo@5014", "status@5014"], ["status@5014"], ["port-5014-unmatched"]]
    assert got["add"] == ["sirr.addLine", {"name": "lab"}]
    assert got["data"] == [
        {"name": "lab", "kind": "run"},
        {"file": "lab", "line": 1, "args": ["demo", "--port", "5001"], "names": ["demo@5001"], "port": 5001, "portRow": True, "runs": ["demo@5001"]},
        True, "demo@5014",  # a port that is not saved keeps its first run's record (Save…, Open in a terminal…)
        {"port": 5014, "protocol": "status", "run": "status@5014", "listens": True},
        {"port": 5014, "run": "port-5014-unmatched"},
        {"file": "lab", "port": 5005, "protocol": "meter"}]
    assert got["partial"] == ["udp/5005", "meter, status, weather · listening", "run-line-live", "sirr-port-live", True, [
        ["meter", "", "port-protocol-live", "sirr-protocol", True, []],  # what listens: its run has no other rules file
        ["status", "bench.rules.ini · not listening", "port-protocol", "sirr-protocol", False, []],
        ["weather", "not in the line", "port-protocol-live", "sirr-protocol", True, []],
        ["≠ other", "", "port-other", "sirr-recording", True, []]]]


@pytest.mark.skipif(not JSC.exists(), reason="needs JavaScriptCore's jsc (macOS)")
def test_the_ports_opened_here() -> None:
    """D-43 point 4: "Open a port…" makes a port row that does not listen
    ("no protocol yet"), in the "not saved" group, kept in the workspace state; dropped
    protocols are its protocols (no ≠ other: nothing listens); ▷ is sirr.startLine of its words;
    once its port listens the row goes (an ordinary port row)."""
    helpers = (VSCODE / "src" / "helpers.js").read_text(encoding="utf-8")
    got = _jsc(helpers, """(H => {
      const shape = row => [row.label, row.description, row.context, row.icon, Boolean(row.open), row.children.map(shape)];
      const kept = H.pendingWith(H.pendingWith(H.pendingWith([], 6000), 6001, ["meter", "status", "meter"]), 6000, ["weather"]);
      const tree = H.portsTree([{ name: "meter@6001", protocol: "meter", port: 6001, pid: 1, command: "c", saved: null }], [], [...kept, { port: 6002, protocols: [] }]);
      return {
        kept, list: H.pendingList([{ port: "6003", protocols: ["a", "a", ""] }, { port: 6003 }, { port: 0 }, { port: 70000 }, null, { port: 6004, protocols: "x" }]),
        without: H.pendingWithout(kept, 6001, "meter"), removed: H.pendingRemove(kept, 6000),
        left: H.pendingLeft(kept, [{ port: 6001 }]),
        tree: shape(tree),
        pending: tree.children[0].children.slice(1).map(row => row.data),
        child: tree.children[0].children[1].children[0].data,
      }; })(module.exports)""")
    assert got["kept"] == [{"port": 6000, "protocols": ["weather"]}, {"port": 6001, "protocols": ["meter", "status"]}]
    assert got["list"] == [{"port": 6003, "protocols": ["a"]}, {"port": 6004, "protocols": []}]
    assert got["without"] == [{"port": 6000, "protocols": ["weather"]}, {"port": 6001, "protocols": ["status"]}]
    assert got["removed"] == [{"port": 6001, "protocols": ["meter", "status"]}]
    assert got["left"] == [{"port": 6000, "protocols": ["weather"]}]
    assert got["tree"] == ["Ports", "", "group", "list-unordered", False, [["not saved", "", "group", "sirr-not-saved", False, [
        ["udp/6001", "meter · listening", "running-adhoc", "sirr-port-live", True, [  # it listens: the opened row is gone
            ["meter", "", "port-protocol-live", "sirr-protocol", True, []], ["≠ other", "", "port-other", "sirr-recording", True, []]]],
        ["udp/6000", "weather", "port-pending", "sirr-port-idle", False, [["weather", "", "port-protocol-pending", "sirr-protocol", False, []]]],
        ["udp/6002", "no protocol yet", "port-pending", "sirr-port-idle", False, []]]]]]  # no child: no chevron
    assert got["pending"] == [
        {"pending": True, "protocols": ["weather"], "args": ["weather", "--port", "6000"], "port": 6000, "portRow": True, "runs": []},
        {"pending": True, "protocols": [], "args": ["--port", "6002"], "port": 6002, "portRow": True, "runs": []}]  # ▷: sirr run --port 6002 (D-23)
    assert got["child"] == {"port": 6000, "protocol": "weather", "pending": True}
    monitor = (VSCODE / "src" / "views" / "monitor.js").read_text(encoding="utf-8")
    assert 'PendingPorts.KEY = "sirr.openedPorts";' in monitor and "this.state.update(PendingPorts.KEY, pendingList(list))" in monitor
    assert "const left = pendingLeft(kept, runs);" in monitor and '"Open a port…", { context: "add-port"' in monitor
    assert "const kept = this.pending ? pendingKeep(opened, runs, savedRuns) : [];" in monitor
    extension = (VSCODE / "extension.js").read_text(encoding="utf-8")
    assert "const pending = new PendingPorts(context.workspaceState);" in extension and "new MonitorView(api, pending)" in extension


@pytest.mark.skipif(not JSC.exists(), reason="needs JavaScriptCore's jsc (macOS)")
def test_the_restart_question_and_the_live_views_of_a_port() -> None:
    helpers = (VSCODE / "src" / "helpers.js").read_text(encoding="utf-8")
    got = _jsc(helpers, """(H => ({
      add: H.restartQuestion(5005, ["meter"], ["meter", "status", "weather"]),
      remove: H.restartQuestion(5005, ["meter", "status"], ["status"]),
      last: H.restartQuestion(5005, ["meter"], []),
      and: [H.andList([]), H.andList(["a"]), H.andList(["a", "b"]), H.andList(["a", "b", "c"])],
      plan: [H.liveTabsPlan(["status@5005", "meter@5005", "demo@5006", "port-5007-unmatched"]),
             H.liveTabsPlan(["status@5005", "meter@5005", "demo@5006"], true), H.liveTabsPlan(["demo@5006"], true)],
    }))(module.exports)""")
    assert got["add"]["message"] == "Restart udp/5005 with meter, status and weather?" and got["add"]["button"] == "Restart"
    assert got["add"]["detail"] == ("The sessions split: a new session starts for each protocol of udp/5005; the current sessions are kept. "
                                    "Datagrams that arrive in the short gap are not recorded.\n\n"
                                    "sirr stop --port 5005\nsirr run meter status weather --port 5005")
    assert got["remove"]["message"] == "Restart udp/5005 without meter?" and got["remove"]["detail"].endswith("sirr run status --port 5005")
    assert got["last"]["message"] == "Restart udp/5005 without meter?"
    assert "With no protocol, the datagrams are shown as bytes." in got["last"]["detail"] and got["last"]["detail"].endswith("sirr run --port 5005")
    assert got["and"] == ["", "a", "a and b", "a, b and c"]
    # one live view for each port: several protocols together (sorted: the same tab), one its own, none its unmatched session
    assert got["plan"] == [[{"runs": ["meter@5005", "status@5005"], "title": "udp/5005"}, {"run": "demo@5006"}, {"run": "port-5007-unmatched"}],
                           [{"runs": ["status@5005", "meter@5005", "demo@5006"], "title": None}], [{"run": "demo@5006"}]]
    live = (VSCODE / "src" / "live.js").read_text(encoding="utf-8")
    assert "await openPlan(liveTabsPlan(answer.runs, together)," in live and "await openPlan(liveTabsPlan(names), `udp/${port}`);" in live
    assert "sessions.togetherTabs.ofRuns(tab.runs, tab.title || title, run => runningOf(run))" in live


@pytest.mark.skipif(not JSC.exists(), reason="needs JavaScriptCore's jsc (macOS)")
def test_a_port_that_starts_again_shows_its_new_session_in_its_live_tab() -> None:
    # One live tab for each port. live.js's liveViewToReuse picks the open view
    # that shows the new live sessions instead of a new tab: a live view (not from Recordings) of
    # the same runs that shows each run's last session before the new one; never an older one.
    live = (VSCODE / "src" / "live.js").read_text(encoding="utf-8")
    got = _run_jsc(_STUBS + live + """
const L = module.exports;
const view = (id, paths, liveView = true) => ({ id, liveView, paths });
const demo = { "demo@5005": [{ name: "C" }, { name: "B" }, { name: "A" }] };
let calls = 0;
const api = { get: async (name, q) => { calls++; if (q.path === "gone@1") throw new Error("no"); return { sessions: [{ name: "C" }, { name: "B" }] }; } };
(async () => {
  const result = {
    last: L.liveViewToReuse([view("t1", ["demo@5005/B"])], ["demo@5005/C"], demo),
    older: L.liveViewToReuse([view("t1", ["demo@5005/A"])], ["demo@5005/C"], demo),
    recordings: L.liveViewToReuse([view("t1", ["demo@5005/B"], false)], ["demo@5005/C"], demo),
    picked: L.liveViewToReuse([view("r", ["demo@5005/A"], false), view("o", ["demo@5005/A"]), view("t", ["demo@5005/B"])], ["demo@5005/C"], demo),
    otherRun: L.liveViewToReuse([view("t1", ["meter@5005/B"])], ["demo@5005/C"], { ...demo, "meter@5005": [{ name: "B" }] }),
    itself: L.liveViewToReuse([view("t1", ["demo@5005/C"])], ["demo@5005/C"], demo),
    // a session that ended without a message is gone (SIRR keeps no empty session): its live tab is
    // reused when it is newer than every kept session of the run, not when a kept one came after it
    empty: L.liveViewToReuse([view("e", ["demo@5010/20261201-082100"])], ["demo@5010/20261201-082300"],
                             { "demo@5010": [{ name: "20261201-082300" }, { name: "20261201-081500" }] }),
    emptyOnly: L.liveViewToReuse([view("e", ["demo@5010/20261201-082100"])], ["demo@5010/20261201-082300"],
                                 { "demo@5010": [{ name: "20261201-082300" }] }),
    emptyOlder: L.liveViewToReuse([view("e", ["demo@5010/20261201-082100"])], ["demo@5010/20261201-082300"],
                                  { "demo@5010": [{ name: "20261201-082300" }, { name: "20261201-082200" }] }),
    togetherEmpty: L.liveViewToReuse([view("k", ["meter@5005/20261201-0800", "status@5005/20261201-0800"])], ["meter@5005/20261201-0900", "status@5005/20261201-0900"],
                                     { "meter@5005": [{ name: "20261201-0900" }, { name: "20261201-0800" }], "status@5005": [{ name: "20261201-0900" }] }),
    unmatched: L.liveViewToReuse([view("u", ["port-5007-unmatched/X1"])], ["port-5007-unmatched/X2"], { "port-5007-unmatched": [{ name: "X2" }, { name: "X1" }] }),
    together: L.liveViewToReuse([view("live:meter@5005|status@5005", ["meter@5005/N1", "status@5005/S1"])], ["meter@5005/N2", "status@5005/S2"],
                                { "meter@5005": [{ name: "N2" }, { name: "N1" }], "status@5005": [{ name: "S2" }, { name: "S1" }] }),
    togetherOlder: L.liveViewToReuse([view("k", ["meter@5005/N1", "status@5005/S1"])], ["meter@5005/N2", "status@5005/S2"],
                                     { "meter@5005": [{ name: "N2" }, { name: "N1" }], "status@5005": [{ name: "S2" }, { name: "S9" }, { name: "S1" }] }),
    togetherFewer: L.liveViewToReuse([view("k", ["meter@5005/N1"])], ["meter@5005/N2", "status@5005/S2"],
                                     { "meter@5005": [{ name: "N2" }, { name: "N1" }], "status@5005": [{ name: "S2" }] }),
  };
  result.noAsk = await L.reusableView(api, [view("r", ["demo@5005/B"], false), view("n", ["meter@5005/B"])], ["demo@5005/C"]);
  result.callsBefore = calls;
  result.asked = await L.reusableView(api, [view("t", ["demo@5005/B"])], ["demo@5005/C"]);
  result.gone = await L.reusableView(api, [view("t", ["gone@1/B"])], ["gone@1/C"]);
  result.calls = calls;
  print(JSON.stringify(result));
})();
""")
    assert got["last"] == "t1" and got["picked"] == "t" and got["unmatched"] == "u" and got["together"] == "live:meter@5005|status@5005"
    assert got["empty"] == "e" and got["emptyOnly"] == "e" and got["togetherEmpty"] == "k"
    for name in ("older", "recordings", "otherRun", "itself", "emptyOlder", "togetherOlder", "togetherFewer", "noAsk", "gone"):
        assert got[name] is None, name
    # the server is asked only when a live view of the same runs is open; it not answering: a new tab
    assert got["callsBefore"] == 0 and got["asked"] == "t" and got["calls"] == 2
    # the callers: a session tab (live.js openRun, SessionTabs.showIn) and a live Together tab (TogetherTabs.reusable, showIn)
    assert "const reuse = await reusableView(api, sessions.liveViews(), [session]);" in live
    assert "if (reuse && sessions.showIn(reuse, session, title)) return;" in live
    session = (VSCODE / "src" / "session.js").read_text(encoding="utf-8")
    assert "liveView: live, select:" in session and "showIn(from, to, title) {" in session
    assert "if (!live && !isLive(open)) open.liveView = false;" in session  # an ended session asked for from Recordings stays
    assert "if (this.tabs.get(tab.path) === tab) this.tabs.delete(tab.path);" in session and "this.activate(tab.path)" in session
    assert 'if (tab.loading && ["state", "ended", "hits", "message", "field", "fieldFocus"].includes(message.type)) return;' in session
    together = (VSCODE / "src" / "together.js").read_text(encoding="utf-8")
    assert "if (old && live && reuse && this.shown.has(old)) { this.showIn(key, old, paths, title); return; }" in together
    assert together.count("reuse: await this.reusable(key, paths)") == 2
    assert 'web.postMessage({ type: "open", paths: shown.paths, title: shown.title, live: shown.live, moment: shown.moment });' in together


def test_the_drops_and_the_port_commands_in_the_sources() -> None:
    # D-43 points 1, 2, 4, 5: every dropped protocol counts (before: names[0]).
    commands = (VSCODE / "src" / "commands.js").read_text(encoding="utf-8")
    drop = commands[commands.index("async function dropOnMonitor(target, names) {"):]
    drop = drop[:drop.index("\n  }\n")]
    assert "names[0]" not in drop.replace("else await portInput(names[0], file);", "")
    assert 'if (kind === "add-port") { await openPortRow(names); return; }' in drop
    assert "if (data && data.pending && port !== null) { await setPending(pendingWith(pendingNow(), port, names)); return; }" in drop
    assert "{ await askRestart(port, names); return; }" in drop
    assert "if (names.length > 1) await listenDialog({ protocols: names, into: file });" in drop
    assert 'const LISTENING_ROWS = new Set(["running-adhoc", "run-line-live", "port-protocol-live", "port-other"]);' in commands
    # one restart of a port, with its question: a drop and Remove from this port…
    restart = commands[commands.index("async function restartPort(port, before, after) {"):]
    restart = restart[:restart.index("\n  }\n")]
    assert "restartQuestion(port, before, after)" in restart and "{ modal: true, detail: ask.detail }" in restart
    assert "await restartNow(port, after, act);" in restart  # shared with a remove of several rows
    now = commands[commands.index("async function restartNow(port, after, run) {"):]
    now = now[:now.index("\n  }\n")]
    assert now.index('run("stop", { port })') < now.index('run("start", { protocols: after, ports: [port] })') < now.index("live.openStarted(answer)")
    remove = commands[commands.index('"sirr.removeFromPort": async item => {'):]
    remove = remove[:remove.index("\n    },\n")]
    assert "modal: true" in remove and "await restartPort(port, onPort, onPort.filter(p => p !== data.protocol));" in remove
    port = commands[commands.index('"sirr.removePort": async item => {'):]
    assert "modal: true" in port[:port.index("\n    },\n")]
    # ▷ of a line's port row starts that port only; ▷ of a kept port leaves it in the list (hidden while it listens)
    start = commands[commands.index("async function startLine(item) {"):]
    start = start[:start.index("\n  }\n")]
    assert "if (data.args && data.port !== undefined) body.ports = [Number(data.port)];" in start
    assert "pendingRemove" not in start and "await start(body);" in start
    # the Listen form: several protocols, ✕ removes one; a drag takes several (canSelectMany on Protocols)
    assert "acts: { remove: (name, values) =>" in commands and "F.mergeListenValues(d, values)" in commands
    assert "canSelectMany: true" in (VSCODE / "extension.js").read_text(encoding="utf-8")  # every tree
    panel = (VSCODE / "src" / "formPanel.js").read_text(encoding="utf-8")
    assert "form.replace(await acts[act](arg, values)); return;" in panel
    titles = {row["command"]: row["title"] for row in _manifest()["contributes"]["commands"]}
    assert titles["sirr.openPort"] == "SIRR: Open a port…" and titles["sirr.removeFromPort"] == "Remove from this port…"
    assert titles["sirr.removePort"] == "Remove…"


@pytest.mark.skipif(not JSC.exists(), reason="needs JavaScriptCore's jsc (macOS)")
def test_a_drop_of_several_protocols_reaches_the_drop_handler_with_all_of_them() -> None:
    script = ("const module = { exports: {} }; const warned = [];\n"
              "const require = name => ({ DataTransferItem: class { constructor(v) { this.v = v; } asString() { return Promise.resolve(this.v); } },"
              " window: { showWarningMessage: m => warned.push(m) } });\n"
              + (VSCODE / "src" / "dnd.js").read_text(encoding="utf-8")
              + "\nconst D = module.exports;"
              "\nclass Transfer { constructor() { this.items = []; } set(m, i) { this.items.push([m, i]); } append(m, i) { this.items.push([m, i]); }"
              " forEach(f) { for (const [m, i] of this.items) f(i, m, this); } }"
              "\nconst dragged = new Transfer();"
              "\nnew D.ProtocolsDragController().handleDrag([{ contextValue: 'protocol', data: { name: 'meter' } }, { contextValue: 'protocol', data: { name: 'status' } }], dragged);"
              "\nconst got = []; const drop = new D.ProtocolsDropController(async (t, names) => { got.push(names); });"
              "\nlet out = null; drop.handleDrop(undefined, dragged).then(() => { out = JSON.stringify(got); });"
              "\ndrainMicrotasks(); print(out);")
    assert _run_jsc(script) == [["meter", "status"]]


@pytest.mark.skipif(not JSC.exists(), reason="needs JavaScriptCore's jsc (macOS)")
def test_only_a_row_with_children_is_collapsible() -> None:
    # Seen in VS Code: the lines of a saved run and "+ add a line" had a chevron,
    # since portsTree gives every row `children: []` and Item took an empty list as children.
    script = ("const module = { exports: {} };\n"
              "const require = name => ({ TreeItemCollapsibleState: { None: 0, Collapsed: 1, Expanded: 2 },"
              " TreeItem: class { constructor(label, state) { this.label = label; this.collapsibleState = state; } },"
              " ThemeIcon: class { constructor(id) { this.id = id; } }, EventEmitter: class { get event() { return null; } } });\n"
              + (VSCODE / "src" / "views" / "base.js").read_text(encoding="utf-8")
              + "\nconst I = module.exports.Item;"
              + "\nprint(JSON.stringify([new I('a', { children: [] }).collapsibleState, new I('b', {}).collapsibleState,"
              " new I('c', { children: [new I('d')] }).collapsibleState]));")
    assert _run_jsc(script) == [0, 0, 2]
    monitor = (VSCODE / "src" / "views" / "monitor.js").read_text(encoding="utf-8")
    assert "children: row.children.map(itemOf)" in monitor  # every row of portsTree goes through Item


# D-38 point 11: the menus in the tabs ----------------------------------

def _webview_when(when: str, facts: dict[str, Any]) -> bool:
    """The when clauses of webview/context: terms joined by &&, each `key == 'value'`, a bare
    key (true when the context has it true) or `!key` (D-53: true when it has not)."""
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


def _webview_menu(facts: dict[str, Any]) -> list[str]:
    """The items of the webview menu for a context, in VS Code's order (group, then @order)."""
    menu = [m for m in _manifest()["contributes"]["menus"]["webview/context"] if _webview_when(m["when"], facts)]
    def order(m: dict) -> tuple[str, int]:
        group, _, at = m.get("group", "").partition("@")
        return group, int(at or 0)
    return [m["command"] for m in sorted(menu, key=order)]


TAB_MENUS = {  # (webviewId, webviewSection, more context): the items in order
    ("sirr.session", "row", True): ["sirr.session.showBytes", "sirr.session.together", "sirr.session.compare",
                                    "sirr.session.replayFrom", "sirr.copyRow", "sirr.session.copyJson"],
    ("sirr.session", "row", False): ["sirr.session.showBytes", "sirr.session.together", "sirr.session.compare",
                                     "sirr.copyRow", "sirr.session.copyJson"],
    # the value filter; D-53: What changes here after the chart, 9 items (no limit of 8 now);
    # Watch first (10 items); a branch and the structure with no message:
    # tests/test_vscode_what_changes_here.py, tests/test_vscode_watch.py
    ("sirr.session", "field", False): ["sirr.session.watch", "sirr.session.chartThisField", "sirr.session.whatChangesHere", "sirr.session.changesAsAnomalies",
                                       "sirr.session.showOnlyValue", "sirr.session.nextChange",
                                       "sirr.session.previousChange", "sirr.session.addRule", "sirr.session.copyValue",
                                       "sirr.session.copyPath"],
    ("sirr.field", "point", False): ["sirr.field.copyPoint"],
    ("sirr.field", "change", False): ["sirr.session.changesAsAnomalies", "sirr.session.copyPath"],
    # a row and a column's header; a field of a column (the session tab's words)
    ("sirr.together", "row", False): ["sirr.openInSessionTab", "sirr.session.showBytes", "sirr.copyRow", "sirr.session.copyJson"],
    ("sirr.together", "field", False): ["sirr.openInSessionTab", "sirr.session.showBytes", "sirr.session.copyValue",
                                        "sirr.session.copyPath"],
    # the dump of the Bytes view (a view of SIRR Details, not a tab), the formats of the browser viewer
    ("sirr.bytes", "dump", False): ["sirr.bytes.copyStream", "sirr.bytes.copyHexAscii", "sirr.bytes.copyHex",
                                    "sirr.bytes.copyC", "sirr.bytes.copyEscaped"],
    ("sirr.session", None, False): [],  # the timeline and the chips: no section, no menu
    ("sirr.together", None, False): [],
    ("sirr.field", None, False): [],
    ("sirr.bytes", None, False): [],  # its caption
}


@pytest.mark.parametrize("place", sorted(TAB_MENUS, key=str))
def test_the_menu_of_each_place_in_a_tab(place: tuple[str, str | None, bool]) -> None:
    webview, section, ended = place
    items = _webview_menu({"webviewId": webview, "webviewSection": section, "sirrEnded": ended})
    assert items == TAB_MENUS[place]
    assert len(set(items)) == len(items)  # D-53: no limit of 8 items (D-38 point 11 changed)


def test_the_menus_in_the_tabs_in_the_manifest() -> None:
    manifest = _manifest()["contributes"]
    titles = {row["command"]: row["title"] for row in manifest["commands"]}
    menu = manifest["menus"]["webview/context"]
    # every item belongs to one of the places above
    for m in menu:
        assert any(_webview_when(m["when"], {"webviewId": w, "webviewSection": s, "sirrEnded": e}) for w, s, e in TAB_MENUS), m
    # the menu's words, with the key in parentheses as the palette titles ("Show bytes (p)")
    assert {c: titles[c] for c in {m["command"] for m in menu}} == {
        "sirr.session.showBytes": "Show bytes (p)", "sirr.session.together": "Open in Together (t)",
        "sirr.session.replayFrom": "Replay from this message…", "sirr.copyRow": "Copy row",
        "sirr.session.copyJson": "Copy message as JSON", "sirr.session.compare": "Select for compare",
        "sirr.session.chartThisField": "Chart this field (f)",
        "sirr.session.whatChangesHere": "What changes here", "sirr.session.watch": "Watch",
        "sirr.session.changesAsAnomalies": "Changes as anomalies (d)", "sirr.session.nextChange": "Next change (])",
        "sirr.session.previousChange": "Previous change ([)", "sirr.session.addRule": "Add a rule for this field…",
        "sirr.session.copyValue": "Copy value", "sirr.session.copyPath": "Copy path",
        "sirr.field.copyPoint": "Copy #N = value",
        "sirr.openInSessionTab": "Open in its session tab", "sirr.session.showOnlyValue": "Show only messages with this value",
        "sirr.bytes.copyStream": "Copy as Hex stream", "sirr.bytes.copyHexAscii": "Copy as Hex + ASCII",
        "sirr.bytes.copyHex": "Copy as Hex dump", "sirr.bytes.copyC": "Copy as C array", "sirr.bytes.copyEscaped": "Copy as Escaped string"}
    keys = {"sirr.session.showBytes": "p", "sirr.session.together": "t", "sirr.session.chartThisField": "f",
            "sirr.session.changesAsAnomalies": "d", "sirr.session.nextChange": "]", "sirr.session.previousChange": "["}
    for command, key in keys.items():
        assert titles[command].endswith(f"({key})"), command
    # a tab's menu never repeats its click: a click on a row selects it, on a point goes to its
    # message, on a row of What changes charts it, on a rule hit filters
    assert "sirr.session.chartThisField" not in _webview_menu({"webviewId": "sirr.field", "webviewSection": "change"})
    # the commands that need a menu's context are not in the Command Palette; the ones with a
    # palette form stay in it (on an active session tab)
    palette = {m["command"]: m["when"] for m in manifest["menus"]["commandPalette"]}
    for command in ("sirr.session.replayFrom", "sirr.copyRow", "sirr.session.copyJson", "sirr.session.compare", "sirr.session.chartThisField",
                    "sirr.session.whatChangesHere", "sirr.session.watch", "sirr.session.addRule", "sirr.session.showOnlyValue", "sirr.session.copyValue", "sirr.session.copyPath", "sirr.session.openRule",
                    "sirr.field.copyPoint", "sirr.openInSessionTab"):
        assert palette[command] == "false", command
    for command in ("sirr.session.showBytes", "sirr.session.together", "sirr.session.changesAsAnomalies",
                    "sirr.session.nextChange", "sirr.session.previousChange", "sirr.session.chartField"):
        assert palette[command] == "sirr.sessionActive", command
    # Replay from #N… only on a session that has ended
    assert [m["when"] for m in menu if m["command"] == "sirr.session.replayFrom"] == [
        "webviewId == 'sirr.session' && webviewSection == 'row' && sirrEnded"]


def test_the_menus_in_the_tabs_in_the_sources() -> None:
    page = (VSCODE / "media" / "session.js").read_text(encoding="utf-8")
    # each element of a menu carries its whole context
    assert 'menuContext("row", { session: S.path, n, ts: S.ts[n], row: rowCopyText(n, S.ts[n], mark, text), sirrEnded: ended })' in page
    assert 'data-n="${n}" data-vscode-context="${esc(ctx)}"' in page and "old.ended === ended" in page
    assert 'menuContext("field", { session: S.path, field: p, value: valueText(v), n: S.messageFor })' in page
    # the ⧉ (copy) button goes; ∿ (chart) stays
    assert "⧉" not in page and 'act === "copy"' not in page and 'data-a="chart"' in page
    # a right-click selects the row or the field first, as a click; nothing on the timeline and the chips
    menu = page[page.index('document.addEventListener("contextmenu"'):]
    menu = menu[:menu.index("\n  });\n")]
    assert 'if (t.closest("#tl, #bar")) { event.preventDefault(); return; }' in menu
    assert 'select(Number(row.getAttribute("data-n")))' in menu and 'post({ type: "fieldFocus", path: p })' in menu
    tab = (VSCODE / "src" / "session.js").read_text(encoding="utf-8")
    assert '<div class="bar" id="bar" ${NO_MENU}>' in tab and '<canvas class="tl" id="tl" ${NO_MENU}' in tab
    assert """const NO_MENU = `data-vscode-context='{"preventDefaultContextMenuItems":true}'`;""" in tab
    field = (VSCODE / "media" / "field.js").read_text(encoding="utf-8")
    assert 'menuContext("point", { session: F.path, field: F.field, ts: pointTs(res, b) })' in field
    assert '$("cv").addEventListener("contextmenu", chartMenu);' in field
    assert 'data-vscode-context="${esc(menuContext("change", { session: F.path, field: f.path }))}"' in field
    assert """id="bar" data-vscode-context='{"preventDefaultContextMenuItems":true}'""" in (VSCODE / "src" / "field.js").read_text(encoding="utf-8")
    together = (VSCODE / "media" / "together.js").read_text(encoding="utf-8")
    assert 'data-i="${i}" data-vscode-context="${esc(ctx)}"' in together
    assert "togetherRowContext(s.path, n, togetherRowText(clock(M.ts[i]), s.name, n, st))" in together
    assert """id="tl" data-vscode-context='{"preventDefaultContextMenuItems":true}'""" in (VSCODE / "src" / "together.js").read_text(encoding="utf-8")
    # a column's header has the menu of its message (as its row), each field of its tree its own
    assert "const head = togetherRowContext(s.path, n, togetherRowText(clock(s.ts[n]), s.name, n, s.status[n]));" in together
    assert '<div class="chead" data-vscode-context="${esc(head)}">${dot}<b>' in together  # a dot, no coloured edge
    assert 'data-vscode-context="${esc(togetherFieldContext(s.path, f.path, f.value, n))}"' in together
    # the rest of a column (alerts, "no message yet") has no context: the browser's Copy stays
    (empty,) = [line for line in together.splitlines() if '<div class="note">no message yet at this moment</div>' in line]
    assert "data-vscode-context" not in empty
    assert '<div class="alert e">' in together and not any("data-vscode-context" in line for line in together.splitlines() if '<div class="alert ' in line)
    # the commands: Replay from #N… is Replay… with the range from N; the rules file of the session
    commands = (VSCODE / "src" / "commands.js").read_text(encoding="utf-8")
    assert "value: replayRange(from, summary.count)," in commands and "await replay(String(ctx.session), Number(ctx.n))" in commands
    assert '"sirr.replay": async item => { const found = sessionFor(item); if (found) await replay(found); },' in commands
    rules_of = commands[commands.index("async function rulesFileOfSession("):commands.index("async function openRulesFile(")]
    # the protocol's file in the data folder, by the name session.json gives (not a copy)
    assert '(await api.get("protocols")).protocols' in rules_of and "found.rules_files" in rules_of
    assert "info.rules_file" in rules_of and "file.path" in rules_of
    assert "await openRulesFile(data);" in commands  # a click on a rules file in Protocols: the same function
    add = commands[commands.index('"sirr.session.addRule": async ctx => {'):]
    add = add[:add.index("\n    },\n")]
    assert "newRuleSection(document.getText().split(/\\r?\\n/), String(ctx.field))" in add and "edit.insert(end, add.text)" in add
    assert "min" not in add and "max" not in add  # the user writes the rule
    hit = commands[commands.index('"sirr.session.openRule": async ctx => {'):]
    assert "findRuleSection(document.getText().split(/\\r?\\n/), String(ctx.field), whenOfHit(String(ctx.message || \"\")))" in hit
    tabs = (VSCODE / "src" / "session.js").read_text(encoding="utf-8")
    assert '"sirr.openInSessionTab": ctx => {' in tabs and "tabs.open(String(ctx.session), undefined, { select: ctx.n });" in tabs  # and the field
    assert 'jsonMemberText(text, ["record", "fields"]) ?? jsonMemberText(text, ["record", "partial_fields"])' in tabs
    assert 'const at = await this.ask(ctx.session, "pointAt", { ts: ctx.ts });' in tabs
    assert 'else if (name === "pointAt") {' in page and 'post({ type: "answer", id: arg && arg.id,' in page


@pytest.mark.skipif(not JSC.exists(), reason="needs JavaScriptCore's jsc (macOS)")
def test_the_copy_texts_and_the_replay_range() -> None:
    helpers = (VSCODE / "src" / "helpers.js").read_text(encoding="utf-8")
    message = ('{"record": {"n": 4, "fields": {"header": {"seq": 18446744073709551615, "kind": {"name": "STATUS", "value": 2}},'
               ' "samples": [{"value": 1.5, "name": "a\\"b"}, {"value": -2, "name": "c"}], "empty": [], "none": {}, "_raw": "00ff"},'
               ' "warnings": []}, "previous": null}')
    got = _jsc(helpers, f"""(H => {{
      const text = {json.dumps(message)};
      const fields = H.jsonMemberText(text, ["record", "fields"]);
      return {{
        fields, pretty: H.prettyJson(fields), missing: [H.jsonMemberText(text, ["record", "partial_fields"]), H.jsonMemberText("", ["a"])],
        keys: [H.fieldKeys("samples[2].value"), H.fieldKeys("a.b[*].c")],
        values: ["header.seq", "header.kind", "samples[1].value", "samples[0].name", "samples[*].value", "samples", "nothing.here", "empty"]
          .map(p => H.fieldValueText(fields, p)),
        point: H.pointText(41, "09:12:14.250", "header.kind", "STATUS (2)"),
        range: [H.replayRange(0, 1200), H.replayRange(41, 1200), H.replayRange(-1, 3)],
        args: [H.replayArgs("/d/meter@5005/s", "#42-#1200"), H.replayArgs("/d/x", " 5 - 9 ")],
      }}; }})(module.exports)""")
    assert got["fields"].startswith('{"header": {"seq": 18446744073709551615,')  # cut, not parsed: 64 bits exact
    assert "18446744073709551615" in got["pretty"]
    plain = json.loads(got["fields"])
    assert got["pretty"] == json.dumps(plain, indent=2, ensure_ascii=False)  # as JSON.stringify(value, null, 2)
    assert got["missing"] == [None, None]
    assert got["keys"] == [["samples", 2, "value"], ["a", "b", "*", "c"]]
    assert got["values"] == ["18446744073709551615", "STATUS (2)", "-2", 'a"b', "[1.5, -2]",
                             '[{"value": 1.5, "name": "a\\"b"}, {"value": -2, "name": "c"}]', "(not in this message)", "[]"]
    assert got["point"] == "#42\t09:12:14.250\theader.kind = STATUS (2)"
    assert got["range"] == ["#1-#1200", "#42-#1200", "#1-#3"]
    assert got["args"] == [["replay", "/d/meter@5005/s", "--from", "#42", "--until", "#1200"], ["replay", "/d/x", "--from", "#5", "--until", "#9"]]


@pytest.mark.skipif(not JSC.exists(), reason="needs JavaScriptCore's jsc (macOS)")
def test_a_new_rule_section_and_the_section_of_a_rule_hit() -> None:
    text = ("[status.mode]\nexpected = idle, running\n\n[samples[*].value]\nmin = 0\n\n"
            "[samples[*].value #hot]\nwhen = samples[*].kind == heat ; a note\nmax = 90\n")
    script = ("const module = { exports: {} };\n" + HELPERS_JS + "const require = name => name.endsWith('helpers') ? HELPERS : {};\n"
              + (VSCODE / "src" / "language.js").read_text(encoding="utf-8")
              + f"\nconst L = module.exports, lines = {json.dumps(text)}.split('\\n');\n" + """
const add = (lines, path) => { const a = L.newRuleSection(lines, path); return [a.text, a.header, a.line, (lines.join("\\n") + a.text).split("\\n")[a.line]]; };
print(JSON.stringify({
  ends: add(lines, "header.flags"),            // the file ends with a newline
  noNewline: add(["[a]", "max = 1"], "b"),     // the last line does not end
  blank: add(["[a]", "max = 1", "", ""], "b"), // a blank line is there already
  empty: add([""], "status.mode"),
  generic: add(lines, "samples[3].limits[0].low"),
  again: add(lines, "status.mode"),            // the section is there: a label
  againTwice: add(["[a]", "max = 1", "[a #2]", "max = 2"], "a"),
  sections: [L.findRuleSection(lines, "status.mode", null), L.findRuleSection(lines, "samples[2].value", null),
             L.findRuleSection(lines, "samples[2].value", "samples[*].kind == heat"), L.findRuleSection(lines, "samples[2].value", "x == 1"),
             L.findRuleSection(lines, "header.flags", null), L.findRuleSection(["[samples[*].value]", "min = 0", "[samples[2].value]", "min = 1"], "samples[2].value", null)],
  when: [L.whenOfHit("91: above maximum 90 (when samples[*].kind == heat)"), L.whenOfHit("idle2: not expected"), L.whenOfHit(undefined)],
}));
""")
    got = _run_jsc(script)
    assert got["ends"] == ["\n[header.flags]\n", "[header.flags]", 11, ""]
    assert got["noNewline"] == ["\n\n[b]\n", "[b]", 4, ""]
    assert got["blank"] == ["[b]\n", "[b]", 4, ""]
    assert got["empty"] == ["[status.mode]\n", "[status.mode]", 1, ""]
    assert got["generic"][1] == "[samples[*].limits[*].low]"  # [*] for each index
    assert got["again"][1] == "[status.mode #2]" and got["againTwice"][1] == "[a #3]"
    assert got["sections"] == [0, 3, 6, 3, -1, 2]
    assert got["when"] == ["samples[*].kind == heat", None, None]


@pytest.mark.skipif(not JSC.exists(), reason="needs JavaScriptCore's jsc (macOS)")
def test_the_contexts_of_the_menus_in_the_pages() -> None:
    session = (VSCODE / "media" / "session.js").read_text(encoding="utf-8")
    field = (VSCODE / "media" / "field.js").read_text(encoding="utf-8")
    together = (VSCODE / "media" / "together.js").read_text(encoding="utf-8")
    ts = "new Date(2026, 10, 24, 9, 12, 14, 250).getTime() * 1000"
    script = ("const module = { exports: {} };\n(function () {\n" + session + "\n})();\nconst S = module.exports; module.exports = {};\n(function () {\n"
              + field + "\n})();\nconst F = module.exports; module.exports = {};\n(function () {\n" + together + "\n})();\nconst T = module.exports;\n"
              + f"const ts = {ts};\n" + """
print(JSON.stringify({
  row: [S.rowCopyText(41, ts, "⚠", "v: max 10  (+2)"), S.rowCopyText(0, ts, "", ""), S.rowCopyText(4, ts, "", "a, b  +3")],
  ctx: JSON.parse(S.menuContext("row", { session: "meter@5005/x", n: 3, sirrEnded: true })),
  point: [F.pointTs({ start: 1000, span: 100, buckets: 10 }, 0), F.pointTs({ start: 1000, span: 100, buckets: 10 }, 9)],
  fieldCtx: JSON.parse(F.menuContext("change", { session: "s", field: "a.b" })),
  together: [T.togetherRowText("09:12:14.250", "meter@5005", 11, 1), T.togetherRowText("09:12:14.250", "status@5006", 0, 0)],
  togetherCtx: JSON.parse(T.togetherRowContext("meter@5005/x", 11, "r")),
}));
""")
    got = _run_jsc(script)
    assert got["row"] == ["#42\t09:12:14.250\t⚠ v: max 10  (+2)", "#1\t09:12:14.250", "#5\t09:12:14.250\ta, b  +3"]
    assert got["ctx"] == {"webviewSection": "row", "session": "meter@5005/x", "n": 3, "sirrEnded": True, "preventDefaultContextMenuItems": True}
    assert got["point"] == [1005, 1095]
    assert got["fieldCtx"] == {"webviewSection": "change", "session": "s", "field": "a.b", "preventDefaultContextMenuItems": True}
    assert got["together"] == ["09:12:14.250\tmeter@5005\t#12\t⚠", "09:12:14.250\tstatus@5006\t#1"]
    assert got["togetherCtx"] == {"webviewSection": "row", "session": "meter@5005/x", "n": 11, "row": "r", "preventDefaultContextMenuItems": True}


@pytest.mark.skipif(not JSC.exists(), reason="needs JavaScriptCore's jsc (macOS)")
def test_a_section_header_is_read_in_one_place() -> None:
    """A header was read up to its first "]", so "[samples[*].value]" was the path
    "samples[*": its CodeLens counted no warning, sectionAt gave hover, completion of keys and
    Problems the wrong field, the outline and the preview another one. Now one function
    (helpers.js sectionHeader / ruleSection) reads it as configparser does."""
    text = ("; rules\n[samples[*].value]\nmax = 10\n\n[samples[*].value #temperature]\nwhen = samples[*].kind == heat\nmax = 90\n\n"
            "[samples[1].value] ; the second\nmin = 0\n\n[ status.mode # run ]\nexpected = idle\n")
    language = (VSCODE / "src" / "language.js").read_text(encoding="utf-8")
    preview = (VSCODE / "src" / "preview.js").read_text(encoding="utf-8")
    details = (VSCODE / "src" / "views" / "details.js").read_text(encoding="utf-8")
    script = (HELPERS_JS + "const require = name => name.endsWith('helpers') ? HELPERS : name === 'path' ? { basename: p => p } "
              ": name === 'vscode' ? { EventEmitter: class { get event() { return null; } } } : {};\n"
              + "const load = source => { const module = { exports: {} }; eval(source); return module.exports; };\n"
              + f"const L = load({json.dumps(language)}), P = load({json.dumps(preview)}), D = load({json.dumps(details)});\n"
              + f"const text = {json.dumps(text)}, lines = text.split('\\n'), H = HELPERS;\n" + """
const hits = [{field: "samples[*].value", when: null, count: 5}, {field: "samples[*].value", when: "samples[*].kind == heat", count: 2},
              {field: "samples[*].value", when: null, count: 0}];
const lens = i => { const h = H.ruleSection(lines[i]); return h ? [h.path, h.label, L.ruleCount(hits, h.path, L.sectionWhen(lines, i))] : null; };
print(JSON.stringify({
  headers: ["[samples[*].value]", "[samples[*].value #temperature]", "[samples[1].value] ; c", "[ status.mode # run ]", "[a.b",
            "[samples[*", "max = 1", "[]"].map(l => { const h = H.sectionHeader(l); return h && [h.path, h.label, h.start, h.closed, h.rest]; }),
  sections: ["[samples[*].value]", "[]", "[a.b", "x"].map(l => Boolean(H.ruleSection(l))),
  at: [2, 6, 9, 12].map(i => L.sectionAt(lines, i)),
  lenses: [1, 4, 8, 11].map(lens),
  complete: [L.completionContext(["[samples[*].va"], 0, 14), L.completionContext(["[samples[1"], 0, 10), L.completionContext(["[a #lab"], 0, 7),
             L.completionContext(["[a]", "ma"], 1, 2), L.completionContext(["[samples[*].value]", "ma"], 1, 2)],
  problem: L.locateProblem(["[samples[*].valu]", "max = 10"], 0, "no such field in the schema (did you mean samples[*].value?)"),
  preview: [P.fieldAtLine(text, 2), P.fieldAtLine(text, 5), P.fieldAtLine(text, 9), P.fieldAtLine(text, 0)],
  outline: D.rulesOutline(text).map(s => [s.label, s.detail, s.line, s.children.map(c => c.label)]),
}));
""")
    got = _run_jsc(script)
    assert got["headers"] == [["samples[*].value", None, 1, True, ""], ["samples[*].value", "temperature", 1, True, ""],
                              ["samples[1].value", None, 1, True, " ; c"], ["status.mode", "run", 2, True, ""],
                              ["a.b", None, 1, False, ""], ["samples", None, 1, False, "[*"], None, ["", None, 1, True, ""]]
    assert got["sections"] == [True, False, False, False]
    assert got["at"] == [{"line": 1, "path": "samples[*].value", "label": ""}, {"line": 4, "path": "samples[*].value", "label": "temperature"},
                         {"line": 8, "path": "samples[1].value", "label": ""}, {"line": 11, "path": "status.mode", "label": "run"}]
    # the CodeLens: an array rule gets the hits of its section (field with [*], and condition)
    assert got["lenses"] == [["samples[*].value", None, 5], ["samples[*].value", "temperature", 2],
                             ["samples[1].value", None, 5], ["status.mode", "run", 0]]
    assert got["complete"] == [{"kind": "path"}, {"kind": "path"}, {"kind": None}, {"kind": "key"}, {"kind": "key"}]
    assert got["problem"] == {"line": 0, "start": 1, "end": 16, "replacement": "samples[*].value"}  # the whole path, not "samples"
    assert got["preview"] == ["samples[*].value", "samples[*].value", "samples[1].value", None]
    assert got["outline"] == [["samples[*].value", "", 1, ["max"]], ["samples[*].value", "temperature", 4, ["when", "max"]],
                              ["samples[1].value", "", 8, ["min"]], ["status.mode", "run", 11, ["expected"]]]
    # no other reading of a header is left in the extension
    for path in [*sorted((VSCODE / "src").rglob("*.js")), VSCODE / "extension.js"]:
        source = path.read_text(encoding="utf-8")
        for old in (r"[^\]#]+?", r"[^\]#]*", r"/^\s*\[(.+)\]\s*$/", r"/^\[(.+)\]$/"):
            assert old not in source, (path.name, old)


# D-38 points 9, 12, 15: session actions and the bytes ------------

SESSION_TAB = "activeWebviewPanelId == 'sirr.session'"
TITLE_ICONS = {  # a live tab: (the editor title icons in order)
    False: ["sirr.session.together", "sirr.replay", "sirr.export", "sirr.session.showBytes"],
    True: ["sirr.session.together", "sirr.replay", "sirr.export", "sirr.session.showBytes", "sirr.stop", "sirr.openInTerminal"],
}


def _title_icons(facts: dict[str, Any], more: bool = False) -> list[str]:
    """The editor title icons of the manifest whose when holds for `facts`, in VS Code's order;
    with `more`, the items of the tab's "…" menu instead (not navigation)."""
    menu = [m for m in _manifest()["contributes"]["menus"]["editor/title"]
            if m["when"].startswith("activeWebviewPanelId") and _webview_when(m["when"], facts)
            and m["group"].startswith("navigation") != more]
    return [m["command"] for m in sorted(menu, key=lambda m: (m["group"].partition("@")[0],
                                                              int(m["group"].partition("@")[2] or 0)))]


@pytest.mark.parametrize("live", [False, True])
def test_the_title_icons_of_a_session_tab(live: bool) -> None:
    assert _title_icons({"activeWebviewPanelId": "sirr.session", "sirr.sessionLive": live}) == TITLE_ICONS[live]
    # not on another tab (Together, the Field panel, a text editor)
    assert _title_icons({"activeWebviewPanelId": "sirr.together", "sirr.sessionLive": live}) == []


def test_the_session_actions_in_the_manifest() -> None:
    manifest = _manifest()["contributes"]
    commands = {row["command"]: row for row in manifest["commands"]}
    title = [m for m in manifest["menus"]["editor/title"]
             if m["when"].startswith("activeWebviewPanelId") and m["group"].startswith("navigation")]
    assert all(m["group"].startswith("navigation@") for m in title)
    assert {m["command"]: m["when"] for m in title} == {
        "sirr.session.together": SESSION_TAB, "sirr.replay": SESSION_TAB, "sirr.export": SESSION_TAB,
        "sirr.session.showBytes": SESSION_TAB, "sirr.stop": SESSION_TAB + " && sirr.sessionLive",
        "sirr.openInTerminal": SESSION_TAB + " && sirr.sessionLive"}
    # buttons stay codicons (D-38 point 13)
    for m in title:
        assert re.fullmatch(r"\$\([a-z-]+\)", _icon_name(commands[m["command"]]["icon"])), m
    # the same commands in the Command Palette ("SIRR: …"), on the tab they act on
    palette = {m["command"]: m["when"] for m in manifest["menus"]["commandPalette"]}
    assert {c: palette[c] for c in TITLE_ICONS[True]} == {
        "sirr.session.together": "sirr.sessionActive", "sirr.replay": "sirr.sessionActive", "sirr.export": "sirr.sessionActive",
        "sirr.session.showBytes": "sirr.sessionActive", "sirr.stop": "sirr.sessionLive", "sirr.openInTerminal": "sirr.sessionLive"}
    assert all(commands[c].get("category") == "SIRR" for c in TITLE_ICONS[True])
    # the tree's Together is the same function, the palette has one Together
    assert palette["sirr.recordingTogether"] == "false"


def test_the_bytes_view_in_sirr_details() -> None:
    manifest = _manifest()["contributes"]
    views = manifest["views"]
    # Bytes first, Session under it, only in the secondary side bar (1.106 and later)
    assert views["sirr-details"] == [{"type": "webview", "id": "sirr.bytes", "name": "Bytes", "when": "sirr.secondarySidebar"},
                                     {"id": "sirr.ruleHits", "name": "Rule hits", "when": "sirr.secondarySidebar"},
                                     {"id": "sirr.sessionInfo", "name": "Session", "when": "sirr.secondarySidebar",
                                      "visibility": "collapsed"}]  # looked at only when needed: collapsed at first
    # not in the activity bar container of an older VS Code: the bytes document there
    assert [v["id"] for v in views["sirr-details-side"]] == ["sirr.ruleHitsSide", "sirr.sessionInfoSide"]
    assert [v.get("visibility") for v in views["sirr-details-side"]] == [None, "collapsed"]  # Rule hits is beside it there too
    assert not any(v["id"] == "sirr.bytes" for key, rows in views.items() if key != "sirr-details" for v in rows)
    extension = (VSCODE / "extension.js").read_text(encoding="utf-8")
    assert "const bytesView = secondary ? new BytesView() : null;" in extension
    assert "if (bytesView) context.subscriptions.push(vscode.window.registerWebviewViewProvider(BYTES_VIEW, bytesView));" in extension
    assert "new SessionTabs(context, api, output, sessionInfo, bytesView, ruleHits)" in extension


def test_the_session_actions_and_the_bytes_in_the_sources() -> None:
    tab = (VSCODE / "src" / "session.js").read_text(encoding="utf-8")
    page = (VSCODE / "media" / "session.js").read_text(encoding="utf-8")
    commands = (VSCODE / "src" / "commands.js").read_text(encoding="utf-8")
    bytes_js = (VSCODE / "src" / "bytes.js").read_text(encoding="utf-8")
    # the ⌗ button goes (the title icon replaces it), and the page's own bytes message with it
    for source in (tab, page):
        assert "⌗" not in source and 'data-a="bytes"' not in source and 'act === "bytes"' not in source
    assert 'type: "bytes"' not in page and 'message.type === "bytes"' not in tab
    # the fallback before 1.106: the document beside, the tab keeps the focus (and the keys)
    document = tab[tab.index("async bytesDocument(tab, n) {"):]
    document = document[:document.index("\n  }\n")]
    assert "viewColumn: vscode.ViewColumn.Beside, preview: true, preserveFocus: true" in document
    assert "preserveFocus: false" not in tab
    show = tab[tab.index("async showBytes(tab, n) {"):tab.index("async bytesDocument(tab, n) {")]
    assert "await this.bytesView.reveal(() => {" in show and "tab.panel.reveal(tab.panel.viewColumn, false); this.tell(tab.path, \"focus\");" in show
    assert "await this.bytesDocument(tab, n >= 0 ? n : sel);" in show
    assert "return tabs.showBytes(tabs.tabOf(ctx), ctx && ctx.n >= 0 ? Number(ctx.n) : -1);" in tab  # Together's menus first
    # the reveal keeps the keys with the tab: shown without the focus when it is visible; else the
    # focus goes back at once and again when the view's page has loaded (VS Code gives a view that
    # loads after .focus the focus late), and the page itself takes no focus (no tabindex, no focus())
    reveal = bytes_js[bytes_js.index("async reveal(back) {"):bytes_js.index("\n  }\n", bytes_js.index("async reveal(back) {"))]
    assert "if (this.view && this.view.visible) { this.view.show(true); return; }" in reveal
    assert "this.giveBack = { back, until: Date.now() + GIVE_BACK_UNTIL_MS };" in reveal
    assert reveal.index("await vscode.commands.executeCommand(`${VIEW_ID}.focus`);") < reveal.index("back();")
    assert 'if (m && m.type === "ready") { this.draw(); this.focusBack(); }' in bytes_js
    back = bytes_js[bytes_js.index("focusBack() {"):]
    back = back[:back.index("\n  }\n")]
    assert "const give = this.giveBack; this.giveBack = null;" in back and "if (!give || Date.now() > give.until) return;" in back
    assert "give.back();" in back and "setTimeout(give.back, GIVE_BACK_MS);" in back
    page_of_view = bytes_js[bytes_js.index("function bytesHtml("):bytes_js.index("function nonce()")]
    assert "tabindex" not in page_of_view and ".focus(" not in page_of_view
    # Bytes follows the selection without a request of its own: the page sends the message it has
    # (its /api/message answer or the one of a look), only while the view is shown, each once
    # (its one request is where the fields are, /api/field-ranges, given by SessionTabs)
    view_class = bytes_js.split("class BytesView")[1]
    assert "call(" not in bytes_js and "this.api" not in view_class and "require(\"./api\")" not in bytes_js
    assert view_class.count("this.askRanges(") == 1
    assert 'bytesView.askRanges = (path, n) => this.api.get("field-ranges", { path, n });' in tab
    send = page[page.index("function sendBytes() {"):page.index("async function showMessage(n) {")]
    assert "if (!S.bytesWanted) return;" in send and "if (S.bytesSent === S.message && S.bytesSentFor === n) return;" in send
    assert page.count("sendBytes();") == 5
    assert 'if (name === "bytesWanted") {' in page
    assert 'if (message.type === "message") { if (this.bytesView && this.activeNow && tab.path === this.active) this.bytesView.set(' in tab
    assert "const on = wanted && this.activeNow && tab.path === this.active;" in tab and "if (tab.bytesTold === on) continue;" in tab
    assert "this.timer = setTimeout(() => { this.timer = null; this.draw(); }, BYTES_MS);" in bytes_js
    # one function for each action, from a tree row, a title icon, the palette or a menu (D-38 point 15)
    assert commands.count("await replay(") == 2 and "async function replay(sessionPath, from = 0)" in commands
    assert commands.count("await exportSession(") == 1
    assert '"sirr.export": async item => { const found = sessionFor(item); if (found) await exportSession(found); },' in commands
    assert '"sirr.recordingTogether": async item => { await sessions.together(item); },' in commands
    assert '"sirr.session.together": ctx => tabs.together(ctx),' in tab
    assert "const path = sessionPathOf(arg, this.active);" in tab and "this.togetherTabs.forSession(path, { live, moment })" in tab
    together = (VSCODE / "src" / "together.js").read_text(encoding="utf-8")
    assert "if (saved) { await this.ofSavedRun(saved, run => runningSession(this.api, run)); return; }" in together
    assert "ofSession(" not in commands  # every Together of a session goes through SessionTabs.together
    assert "const data = item && item.data ? item.data : await runOfActiveTab();" in commands
    assert 'const data = item && item.data ? item.data : await runOfActiveTab(); if (data) await openInTerminal(data);' in commands
    # the context key of the live icons follows the tab (it ends: they go)
    assert '"setContext", "sirr.sessionLive", live' in tab
    # the Session view: a click on the rules file opens it as Add a rule finds it; the command copies
    assert 'arguments: [{ session: s.path }]' in tab and "sessionInfoRows(s.info)" in tab
    assert "item && item.session ? await sessionRules(String(item.session))" in commands
    # one set of signs (no ↯ anywhere), the status bar from selectedText
    assert "this.status.text = selectedText(s," in tab
    for path in [*sorted((VSCODE / "src").rglob("*.js")), *sorted((VSCODE / "media").glob("*.js")), VSCODE / "extension.js"]:
        assert "↯" not in path.read_text(encoding="utf-8"), path.name


@pytest.mark.skipif(not JSC.exists(), reason="needs JavaScriptCore's jsc (macOS)")
def test_the_session_rows_the_signs_and_the_session_of_an_action() -> None:
    helpers = (VSCODE / "src" / "helpers.js").read_text(encoding="utf-8")
    got = _jsc(helpers, """(H => {
      const now = new Date(2026, 10, 28, 9, 0);
      const start = new Date(2026, 10, 24, 14, 29, 5).toISOString(), end = new Date(2026, 10, 24, 15, 2, 0).toISOString();
      const full = { start, end, rules_file: "lab.rules.ini", parser_copy: { file: "demo_protocol.py" }, parser_class: "DemoProtocol",
                     command: "sirr run demo --port 5001", protocol: "demo", port: 5001, saved: { file: "lab.run", line: 1 } };
      return {
        full: H.sessionInfoRows(full, now),
        recording: H.sessionInfoRows({ start, parser_class: "DemoProtocol" }, now),
        none: H.sessionInfoRows(null, now).map(r => r.label),
        signs: H.SIGNS,
        counts: [H.anomalyText({ warnings: 3, errors: 0 }), H.anomalyText({ warnings: 1200, errors: 2, unmatched: 5, dropped: 7 }), H.anomalyText()],
        status: [H.selectedText({ sel: 1200, warnings: 3, errors: 1, dropped: 2 }, "09:12:14.250"), H.selectedText({ sel: -1, unmatched: 4 }, "")],
        paths: [H.sessionPathOf({ data: { path: "meter@5005/a" } }, "x/y"), H.sessionPathOf({ session: "meter@5005/b", n: 3 }, "x/y"),
                H.sessionPathOf(undefined, "x/y"), H.sessionPathOf({ groupId: 1 }, "x/y"), H.sessionPathOf(undefined, null)],
        saved: [H.savedNameOf({ saved: { file: "lab.run", line: 2 } }), H.savedNameOf({ saved: null }), H.savedNameOf(undefined)],
      }; })(module.exports)""")
    assert got["full"] == [
        {"label": "started", "value": "Nov 24 14:29", "tooltip": f"started: {got['full'][0]['tooltip'][9:]}"},
        {"label": "ended", "value": "Nov 24 15:02", "tooltip": got["full"][1]["tooltip"]},
        {"label": "rules file", "value": "lab.rules.ini", "tooltip": "lab.rules.ini\nClick: open it", "open": True},
        {"label": "parser", "value": "demo_protocol.py", "tooltip": "parser: demo_protocol.py"},
        {"label": "command", "value": "sirr run demo --port 5001", "tooltip": "sirr run demo --port 5001\nClick: copy it", "copy": True}]
    assert got["full"][0]["tooltip"].startswith("started: 2026-11-24T") and got["full"][1]["tooltip"].startswith("ended: 2026-11-24T")
    # no name, state, counts or start: the tab bar and the status bar item show them
    assert [r["label"] for r in got["recording"]] == ["started", "rules file", "parser"]
    assert got["recording"][1] == {"label": "rules file", "value": "(none)", "tooltip": "rules file: none"}
    assert got["none"] == ["started", "rules file"]
    assert got["signs"] == {"warning": "⚠", "error": "✗", "unmatched": "≠", "dropped": "dropped"}
    assert got["counts"] == ["3 ⚠ 0 ✗", "1,200 ⚠ 2 ✗ 5 ≠ · 7 dropped", "0 ⚠ 0 ✗"]
    assert got["status"] == ["#1,201 · 09:12:14.250 · 3 ⚠ 1 ✗ · 2 dropped", "no message · 0 ⚠ 0 ✗ 4 ≠"]
    assert got["paths"] == ["meter@5005/a", "meter@5005/b", "x/y", "x/y", None]
    assert got["saved"] == ["lab", None, None]


def test_one_set_of_signs_in_the_pages() -> None:
    # the rows of the session tab and of Together use the signs of helpers.js SIGNS
    session = (VSCODE / "media" / "session.js").read_text(encoding="utf-8")
    assert 'return ["w", "⚠",' in session and 'return ["e", "✗",' in session and 'return ["u", "≠",' in session
    together = (VSCODE / "media" / "together.js").read_text(encoding="utf-8")
    assert 'const mark = status === 1 ? "⚠" : status === 2 ? "✗" : status === 3 ? "≠" : "";' in together
    helpers = (VSCODE / "src" / "helpers.js").read_text(encoding="utf-8")
    assert 'const SIGNS = { warning: "⚠", error: "✗", unmatched: "≠", dropped: "dropped" };' in helpers
    assert "parts.push(anomalyText({ warnings: counters.warned, errors: counters.errors, unmatched: counters.unmatched, dropped: counters.dropped }));" in helpers
    # the chip of the drops says "Dropped", the status bar and Recordings "dropped"
    assert '</i>Dropped <span data-num="drop">' in session


def _bytes_script(expression: str) -> str:
    """src/bytes.js as `B` and the session page's module part as `P` in jsc; prints `expression`."""
    page = (VSCODE / "media" / "session.js").read_text(encoding="utf-8")
    return ("const module = { exports: {} };\n" + HELPERS_JS + "const require = name => name.endsWith('helpers') ? HELPERS : {};\n(function () {\n"
            + (VSCODE / "src" / "bytes.js").read_text(encoding="utf-8") + "\n})();\nconst B = module.exports; module.exports = {};\n(function () {\n"
            + page + "\n})();\nconst P = module.exports;\n" + f"print(JSON.stringify({expression}));")


@pytest.mark.skipif(not JSC.exists(), reason="needs JavaScriptCore's jsc (macOS)")
def test_the_hex_dump_of_the_bytes_view() -> None:
    got = _run_jsc(_bytes_script("""(() => {
const hex = Array.from({ length: 20 }, (_, i) => "0x" + (0x41 + i).toString(16)).join(" ");
const broken = { payload_hex: hex, timestamp: "2026-11-24T09:12:14.250000+00:00", source_ip: "127.0.0.1", source_port: 40000,
                 decode_status: "error", error: { kind: "decoding error", message: "end of stream", offset: 17, field_path: "a.b" },
                 fields: { big: 1 }, partial_fields: { a: 1 } };
const part = P.bytesPart(broken);
const local = { payload_hex: "", timestamp: new Date(2026, 10, 24, 11, 12, 5, 185).toISOString().replace("Z", "390+00:00") };
return {
  part,
  view: B.bytesContent({ path: "meter@5005/x", n: 41, record: part }),
  lines: B.bytesLines(41, part),
  local: B.bytesCaption(6, local, new Date(2026, 10, 28)),
  big: B.bytesCaption(1200, { payload_hex: "0x00", timestamp: "", source_ip: "203.0.113.1", source_port: 5 }, new Date(2026, 10, 28)),
  otherYear: B.bytesLines(0, { payload_hex: "", timestamp: new Date(2025, 0, 2, 3, 4, 5, 6).toISOString() }, new Date(2026, 10, 28))[0],
  same: B.bytesLines(41, part).join("\\n") === B.bytesLines(41, broken).join("\\n"),
  ok: B.bytesLines(0, P.bytesPart({ payload_hex: "0x00 0x7f", decode_status: "decoded" })),
  unmatched: B.bytesLines(0, P.bytesPart({ payload_hex: "", decode_status: "unmatched" })),
  after: B.decodeLine({ payload_hex: "0x01", error: { kind: "decoding error", message: "end of stream", offset: 1 } }),
  noOffset: B.decodeLine({ payload_hex: "0x01", error: { kind: "decoding error", message: "bad", offset: null } }),
  notes: [B.bytesContent(null), B.bytesContent({ path: "s", n: -1 })],
  copied: [B.copiedText(44, "stream"), B.copiedText(1, "c"), B.copiedText(1200, "hexascii")],
  ms: B.BYTES_MS, id: B.VIEW_ID,
  html: B.bytesHtml("N0NCE", "vscode-resource:"),
}; })()"""))
    # only what the hex dump needs goes from the page to the view (no fields)
    assert got["part"] == {"payload_hex": got["part"]["payload_hex"], "timestamp": "2026-11-24T09:12:14.250000+00:00", "source_ip": "127.0.0.1",
                           "source_port": 40000, "decode_status": "error", "error": {"kind": "decoding error", "message": "end of stream", "offset": 17}}
    assert got["same"] is True
    # the caption in the one date form with the local time to the millisecond (D-38 point 14), as the tab
    local = datetime.fromisoformat("2026-11-24T09:12:14.250000+00:00").astimezone()
    year = "" if local.year == datetime.now().year else f" {local.year}"
    moment = f"{local:%b} {local.day}{year} {local:%H:%M:%S}.{local.microsecond // 1000:03d}"
    assert got["local"] == "#7 · Nov 24 11:12:05.185 · 0 bytes · from ?:"
    assert got["big"] == "#1,201 ·  · 1 byte · from 203.0.113.1:5"
    assert got["otherYear"] == "#1 · Jan 2 2025 03:04:05.006 · 0 bytes · from ?:"
    # the view gets the caption, the decode line and the bytes; no ";" lines
    assert got["view"] == {"caption": f"#42 · {moment} · 20 bytes · from 127.0.0.1:40000",
                           "decode": "decoding error: end of stream · stopped at offset 0x11", "error": True,
                           "hex": got["part"]["payload_hex"], "stop": 17,
                           "key": "meter@5005/x#41",  # which message the field ranges are for
                           "field": None}  # the field the session tab selected (none here)
    assert got["after"] == {"text": "decoding error: end of stream · stopped at offset 0x1 (after the last byte)", "error": True}
    assert got["noOffset"] == {"text": "decoding error: bad", "error": True}
    # the bytes document (before 1.106) is plain text with the same words; "[" where decoding stopped
    assert got["lines"] == [
        f"#42 · {moment} · 20 bytes · from 127.0.0.1:40000",
        "decoding error: end of stream · stopped at offset 0x11 (marked with [)", "",
        "00000000  " + "41 42 43 44 45 46 47 48 49 4a 4b 4c 4d 4e 4f 50".ljust(49) + "  ABCDEFGHIJKLMNOP",
        "00000010  " + "51 [52 53 54".ljust(49) + "  QRST"]
    assert not any(line.startswith(";") for line in got["lines"] + got["ok"] + got["unmatched"])
    assert got["ok"][1:] == ["decoded to the last byte", "", "00000000  " + "00 7f".ljust(49) + "  .."]
    assert got["unmatched"][1:] == ["unmatched: not a message of this protocol", "", "(no bytes)"]
    assert got["notes"] == [{"note": "Open a session tab: the bytes of its selected message are shown here (p)."}, {"note": "No message selected."}]
    assert got["copied"] == ["Copied 44 bytes as Hex stream", "Copied 1 byte as C array", "Copied 1,200 bytes as Hex + ASCII"]
    assert got["ms"] == 120 and got["id"] == "sirr.bytes"
    html = got["html"]
    assert "default-src 'none'" in html and "script-src 'nonce-N0NCE'" in html and "connect-src" not in html
    assert 'line.startsWith(";")' not in html and "; " not in html.split("<body")[1].split("<script")[0]


@pytest.mark.skipif(not JSC.exists(), reason="needs JavaScriptCore's jsc (macOS)")
def test_the_field_under_the_mouse_in_the_bytes_view() -> None:
    # which field holds byte N (innermost wins), the label, and one request a message
    got = _run_jsc(_bytes_script("""(() => {
      const R = [{ path: "header", start: 0, end: 16 }, { path: "header.sequence", start: 4, end: 8 },
                 { path: "status", start: 16, end: 17 }, { path: "status.mode", start: 16, end: 17 }, { path: "status.active", start: 16, end: 17 },
                 { path: "wrap", start: 20, end: 22 }, { path: "wrap.only", start: 20, end: 22 },
                 { path: "samples", start: 22, end: 30 }, { path: "samples[0]", start: 22, end: 26 }, { path: "samples[0].value", start: 22, end: 26 },
                 { path: "a", start: 30, end: 31 }, { path: "b", start: 30, end: 31 }, { path: "c", start: 30, end: 31 },
                 { path: "d", start: 30, end: 31 }, { path: "e", start: 30, end: 31 }, { path: "empty", start: 31, end: 31 }];
      const at = i => B.fieldsAt(R, i).map(r => r.path);
      const posted = [], asked = [];
      let answer = { available: true, ranges: R.slice(0, 2), more: false };
      const view = new B.BytesView();
      view.view = { visible: true, webview: { postMessage: m => posted.push(m) } };
      view.askRanges = (path, n) => { asked.push([path, n]); return Promise.resolve(answer); };
      const record = { payload_hex: "0x01 0x02", timestamp: "", source_ip: "127.0.0.1", source_port: 1 };
      view.content = { path: "demo@5005/x", n: 3, record };
      view.draw(); drainMicrotasks();
      view.draw(); drainMicrotasks();  // the same message again (a page that loaded again): not asked again
      const first = { asked: asked.slice(), posted: posted.map(m => [m.type, m.key, m.ranges ? m.ranges.length : null]) };
      posted.length = 0;
      answer = { available: false, ranges: [], more: false };  // a protocol without a position parser
      view.content = { path: "demo@5005/x", n: 4, record };
      view.draw(); drainMicrotasks();
      const none = posted.map(m => m.type);
      posted.length = 0;
      view.askRanges = () => Promise.reject(new Error("unknown request field-ranges"));  // an older server
      view.content = { path: "demo@5005/x", n: 5, record };
      view.draw(); drainMicrotasks();
      const failed = posted.map(m => m.type);
      // an answer that comes after the next message was drawn is not sent
      posted.length = 0;
      let late;
      view.askRanges = () => new Promise(resolve => { late = resolve; });
      view.content = { path: "demo@5005/x", n: 6, record };
      view.draw();
      view.askRanges = () => new Promise(() => {});
      view.content = { path: "demo@5005/x", n: 7, record };
      view.draw();
      late({ available: true, ranges: R }); drainMicrotasks();
      const stale = posted.map(m => m.type);
      const title = i => B.cardOf(B.fieldsAt(R, i), i, { fields: null, types: null });
      return {
        bytes: [5, 0, 15, 16, 20, 23, 29, 30, 31, 40].map(at),
        depth: ["a", "a.b", "a[2].c", "x[1][2]"].map(B.pathDepth),
        texts: [title(5), title(16), title(30), B.cardOf([], 40, undefined), title(24), B.cardOf(null, 3, undefined)],
        keys: [B.rangesKey({ path: "p", n: 0 }), B.rangesKey({ path: "p", n: -1 }), B.rangesKey(null)],
        page: ["pathDepth", "fieldsAt", "cardOf", "fieldBlocks", "lineRuns"].map(name => B.bytesHtml("N0NCE", "src").includes("function " + name + "(")),
        first, none, failed, stale,
      }; })()"""))
    # innermost: the fewest bytes, then the deepest path; fields that share a byte (bit fields) all
    assert got["bytes"] == [["header.sequence"], ["header"], ["header"], ["status.mode", "status.active"], ["wrap.only"],
                            ["samples[0].value"], ["samples"], ["a", "b", "c", "d", "e"], [], []]
    assert got["depth"] == [0, 1, 2, 2]
    assert got["texts"] == [
        {"title": "header.sequence", "top": "header", "rows": [["bytes", "4–7 · 4 bytes"]]},
        {"title": "status.mode, status.active", "top": "status", "rows": [["bytes", "16 · 1 byte"]]},
        {"title": "a, b, c, d and 1 more", "top": "a", "rows": [["bytes", "30 · 1 byte"]]},
        {"title": "no field", "top": "", "rows": [["bytes", "40 · 1 byte"]]},
        {"title": "samples[0].value", "top": "samples", "rows": [["bytes", "22–25 · 4 bytes"]]},
        {"title": "fields not known for this message", "top": "", "rows": [["bytes", "3 · 1 byte"]]}]
    assert got["keys"] == ["p#0", "", ""]
    assert got["page"] == [True, True, True, True, True]  # the page of the view has them
    # one request a message; the bytes first, then the ranges for that message (again for a new page)
    assert got["first"] == {"asked": [["demo@5005/x", 3]],
                            "posted": [["bytes", "demo@5005/x#3", None], ["ranges", "demo@5005/x#3", 2],
                                       ["bytes", "demo@5005/x#3", None], ["ranges", "demo@5005/x#3", 2]]}
    assert got["none"] == ["bytes"] and got["failed"] == ["bytes"]  # nothing new: no label
    assert got["stale"] == ["bytes", "bytes"]


@pytest.mark.skipif(not JSC.exists(), reason="needs JavaScriptCore's jsc (macOS)")
def test_the_field_blocks_and_the_card_of_the_bytes_view() -> None:
    # The blocks of the top-level fields (two tones), the runs of a line, the accent,
    # the card's rows, and its value and type asked once a message, only when the mouse is on a field
    got = _run_jsc(_bytes_script("""(() => {
      const R = [{ path: "header", start: 0, end: 4 }, { path: "header.a", start: 0, end: 2 }, { path: "status", start: 4, end: 5 },
                 { path: "status.mode", start: 4, end: 5 }, { path: "name", start: 5, end: 9 }, { path: "x", start: 9, end: 10 },
                 { path: "y", start: 10, end: 11 }, { path: "z", start: 11, end: 12 }, { path: "w", start: 12, end: 13 },
                 { path: "v", start: 13, end: 14 }, { path: "u", start: 14, end: 15 }, { path: "late", start: 2, end: 3 },
                 { path: "samples[1].value", start: 16, end: 18 }, { path: "samples", start: 15, end: 18 }];
      const tones = B.fieldBlocks(R, 20, 2);
      const bytes = Array.from({ length: 20 }, (_, i) => 0x41 + i);
      const plain = o => B.lineHtml(bytes, o, 8, true, 4, 3), coloured = o => B.lineHtml(bytes, o, 8, true, 4, 3, tones);
      const text = h => h.replace(/<[^>]+>/g, "");
      const fields = { header: { a: 1073742799, b: "9007199254740993" }, status: { mode: { name: "running", value: 2 }, active: true },
                       name: "SENSOR01", magic: "444d", samples: [{ value: -1 }, { value: 2 }], empty: [], one: { _raw: "55", f: 1 } };
      const types = B.schemaTypes([{ path: "header.a", kind: "integer", type: "u4", describe: "u4: 0 .. 4294967295" },
        { path: "status.mode", kind: "enum", type: "b3", describe: "enum operating_mode: idle (0), running (2)" },
        { path: "status.active", kind: "boolean", type: "b1", describe: "boolean: true or false" },
        { path: "name", kind: "string", type: "", describe: "text" }, { path: "magic", kind: "bytes", type: "", describe: "bytes (hex)" },
        { path: "samples[*]", kind: "structure", type: "sample", describe: "sample" },
        { path: "samples[*].value", kind: "integer", type: "s4", describe: "s4: …" }, { path: "c", kind: "computed", type: "", describe: "" }]);
      const card = (paths, at, details) => B.cardOf(paths.map(p => R.find(r => r.path === p) || { path: p, start: 0, end: 2 }), at, details);
      // the extension: asked once a message, the types once a protocol; a failed request leaves its row out
      const posted = [], asked = [];
      const view = new B.BytesView();
      view.view = { visible: true, webview: { postMessage: m => posted.push(m) } };
      view.askMessage = (path, n) => { asked.push(["message", path, n]); return Promise.resolve('{"record": {"fields": {"big": 18446744073709551615, "f": 1.5}}}'); };
      view.askSchema = protocol => { asked.push(["schema", protocol]); return Promise.resolve({ fields: [{ path: "big", kind: "integer", type: "u8" }] }); };
      view.content = { path: "demo@5005/x", n: 3, record: { payload_hex: "0x01" } };
      view.shows = true;
      view.sendDetails("demo@5005/x#3"); drainMicrotasks();
      view.sendDetails("demo@5005/x#3"); drainMicrotasks();  // again (a new page): the same answer, not asked again
      view.sendDetails("demo@5005/x#9"); drainMicrotasks();  // not the message shown: nothing
      view.content = { path: "demo@5005/x", n: 4, record: { payload_hex: "0x01" } };
      view.askMessage = () => Promise.reject(new Error("gone"));
      view.sendDetails("demo@5005/x#4"); drainMicrotasks();  // the types are kept: only the message is asked
      view.selectField("demo@5005/x", "header.a");
      view.selectField("other@1/y", "z");  // another session: nothing
      return {
        tones: tones.tops.map(t => [t.path, t.start, t.end, t.k]), owner: Array.from(tones.owner),
        runs: [B.lineRuns(tones.owner, 0, 8), B.lineRuns(tones.owner, 16, 20), B.lineRuns(null, 0, 8), B.lineRuns(tones.owner, 3, 3)],
        line: coloured(0), sameText: [0, 8, 16].every(o => text(plain(o)) === text(coloured(o))), plain: plain(0) === B.lineHtml(bytes, 0, 8, true, 4, 3),
        same: [B.sameBlocks(tones, B.fieldBlocks(R, 20, 2)), B.sameBlocks(tones, B.fieldBlocks(R.slice(1), 20, 2)), B.sameBlocks(tones, B.fieldBlocks(R, 21, 2)),
               B.sameBlocks(null, tones)],
        tops: ["a", "a.b", "s[2].v", "x[1]"].map(B.topOf),
        values: [B.valueAt(fields, "header.a"), B.valueAt(fields, "samples[1].value"), B.valueAt(fields, "samples[5].value"), B.valueAt(fields, "nope.x"),
                 B.valueAt(fields, "status.mode")],
        texts: [B.fieldValueText({ name: "telemetry", value: 1 }), B.fieldValueText(true), B.fieldValueText(1073742799), B.fieldValueText("SENSOR01", "string"),
                B.fieldValueText("SENSOR01"), B.fieldValueText("9007199254740993"), B.fieldValueText("444d", "bytes"), B.fieldValueText([1, 2]),
                B.fieldValueText([7]), B.fieldValueText({ _raw: "55", f: 1, g: 2, h: 3 }), B.fieldValueText({ f: 1 }), B.fieldValueText(undefined),
                B.fieldValueText(null), B.fieldValueText(-2.25)],
        types, typeOf: [B.typeOf(types, "samples[3].value"), B.typeOf(types, "samples"), B.typeOf(types, "samples[0]"), B.typeOf(types, "nope"), B.typeOf(null, "a")],
        cards: [card(["header.a"], 1, { fields, types }), card(["status.mode", "status.active"], 4, { fields, types }), card(["name"], 6, { fields, types }),
                card(["samples"], 15, { fields, types }), card(["header.a"], 1, undefined), card(["header.a"], 1, { fields: null, types: null }),
                card(["nope"], 0, { fields, types })],
        bytes: [B.bytesText(4, 8), B.bytesText(16, 17), B.bytesText(0, 1200)],
        protocols: ["demo@5005/20261124-145800", "demo_with_rule@5001/x", "port-5007-unmatched/x", "", undefined].map(B.protocolOfPath),
        exact: B.exactJson('{"a": 18446744073709551615, "b": 1.5, "c": "x 99999999999999999999", "d": -3}'),
        css: B.bandsCss(), page: B.bytesHtml("N", "s"),
        asked, posted: posted.map(m => m.type === "details" ? [m.type, m.key, m.fields, m.types] : [m.type, m.key, m.path]),
        field: view.content.field,
      }; })()"""))
    # a block a top-level field, from its first to its last byte, in payload order, in one of two
    # tones that alternate; neighbours never share one: "status" touches "header" (not "late", a field
    # inside it), so it takes the other tone; nested fields share their parent's
    assert got["tones"] == [["header", 0, 4, 0], ["late", 2, 3, 1], ["status", 4, 5, 1], ["name", 5, 9, 0], ["x", 9, 10, 1], ["y", 10, 11, 0],
                            ["z", 11, 12, 1], ["w", 12, 13, 0], ["v", 13, 14, 1], ["u", 14, 15, 0], ["samples", 15, 18, 1]]
    assert got["owner"] == [0, 0, 0, 0, 2, 3, 3, 3, 3, 4, 5, 6, 7, 8, 9, 10, 10, 10, -1, -1]  # the first field that holds a byte
    assert got["runs"] == [[[0, 4, 0], [4, 5, 2], [5, 8, 3]], [[16, 18, 10], [18, 20, -1]], [[0, 8, -1]], []]
    # a band for each run of a line in both columns, the gaps inside it; the text and the stop mark unchanged
    assert got["line"] == ('<div class="l" data-o="0"><span class="o">0000</span>  <b class="r k0"><i>41</i> <i>42</i> <i>43</i> '
                           '<i class="s" title="decoding stopped here">44</i></b> <b class="r k1"><i>45</i></b> <b class="r k0"><i>46</i> <i>47</i> <i>48</i></b>'
                           '  <b class="ra k0"><u>A</u><u>B</u><u>C</u><u class="s">D</u></b><b class="ra k1"><u>E</u></b><b class="ra k0"><u>F</u><u>G</u><u>H</u></b></div>')
    assert got["sameText"] is True and got["plain"] is True
    assert got["same"] == [True, False, False, False]
    assert got["tops"] == ["a", "a", "s", "x"]
    assert got["values"] == [1073742799, 2, None, None, {"name": "running", "value": 2}]  # undefined prints as null
    # the value as the session tab shows it; a text in quotes; a 64-bit integer (digits) without
    assert got["texts"] == ["telemetry (1)", "true", "1073742799", '"SENSOR01"', '"SENSOR01"', "9007199254740993", "444d", "array, 2 items",
                            "array, 1 item", "structure, 3 fields", "structure, 1 field", None, "null", "-2.25"]
    assert got["types"] == {"header.a": ["u4", "integer"], "status.mode": ["enum operating_mode · b3", "enum"], "status.active": ["b1", "boolean"],
                            "name": ["string", "string"], "magic": ["bytes", "bytes"], "samples[*]": ["sample", "structure"],
                            "samples[*].value": ["s4", "integer"], "c": ["computed", "computed"]}
    assert got["typeOf"] == [["s4", "integer"], ["array of sample", "array"], ["sample", "structure"], None, None]
    assert got["cards"] == [
        {"title": "header.a", "top": "header", "rows": [["value", "1073742799"], ["type", "u4"], ["bytes", "0–1 · 2 bytes"]]},
        {"title": "status.mode, status.active", "top": "status",  # the bit fields of one byte: each by its name
         "rows": [["value", "mode running (2) · active true"], ["type", "mode enum operating_mode · b3 · active b1"], ["bytes", "4 · 1 byte"]]},
        {"title": "name", "top": "name", "rows": [["value", '"SENSOR01"'], ["type", "string"], ["bytes", "5–8 · 4 bytes"]]},
        {"title": "samples", "top": "samples", "rows": [["value", "array, 2 items"], ["type", "array of sample"], ["bytes", "15–17 · 3 bytes"]]},
        {"title": "header.a", "top": "header", "rows": [["value", "…"], ["bytes", "0–1 · 2 bytes"]]},  # asked, not here yet
        {"title": "header.a", "top": "header", "rows": [["bytes", "0–1 · 2 bytes"]]},  # no value, no type: rows left out
        {"title": "nope", "top": "nope", "rows": [["bytes", "0–1 · 2 bytes"]]}]
    assert got["bytes"] == ["4–7 · 4 bytes", "16 · 1 byte", "0–1199 · 1,200 bytes"]
    assert got["protocols"] == ["demo", "demo_with_rule", "", "", ""]
    assert got["exact"] == {"a": "18446744073709551615", "b": 1.5, "c": "x 99999999999999999999", "d": -3}
    # no hue at rest: two strengths of the editor's text colour; one accent, darker in light themes, near-black text
    css = got["css"]
    assert "body { --c: #FFC107; --t: #1B1B1B; }" in css and "body.vscode-light, body.vscode-high-contrast-light { --c: #FFA000; }" in css
    assert ".dump .k0 { --m: color-mix(in srgb, var(--vscode-editor-foreground, var(--vscode-foreground)) 10%, transparent);" in css
    assert ".dump .k1 { --m: color-mix(in srgb, var(--vscode-editor-foreground, var(--vscode-foreground)) 26%, transparent);" in css
    assert not re.search(r"#(?!FFC107|FFA000|1B1B1B)[0-9A-Fa-f]{6}", css)
    assert css in got["page"] and "const TONES = 2;" in got["page"]
    # the value and the type: asked once a message, the types once a protocol; the selected field follows
    assert got["asked"] == [["message", "demo@5005/x", 3], ["schema", "demo"]]
    assert got["posted"] == [
        ["details", "demo@5005/x#3", {"big": "18446744073709551615", "f": 1.5}, {"big": ["u8", "integer"]}],
        ["details", "demo@5005/x#3", {"big": "18446744073709551615", "f": 1.5}, {"big": ["u8", "integer"]}],
        ["details", "demo@5005/x#4", None, {"big": ["u8", "integer"]}],
        ["field", "demo@5005/x#4", "header.a"]]
    assert got["field"] == "header.a"


def _browser_copy_bytes_as() -> str:
    """The browser viewer's copyBytesAs and COPY_FORMATS (src/sirr/viewer/source/field.js)."""
    field = (Path(__file__).resolve().parent.parent / "src" / "sirr" / "viewer" / "source" / "field.js").read_text(encoding="utf-8")
    start = field.index("function copyBytesAs(")
    depth, end = 0, field.index("{", start)
    for end in range(end, len(field)):
        depth += {"{": 1, "}": -1}.get(field[end], 0)
        if depth == 0:
            break
    formats = field[field.index("const COPY_FORMATS = "):field.index(";", field.index("const COPY_FORMATS = ")) + 1]
    return "const V = (() => { " + formats + "\n" + field[start:end + 1] + "\nreturn { copyBytesAs, COPY_FORMATS }; })();\n"


@pytest.mark.skipif(not JSC.exists(), reason="needs JavaScriptCore's jsc (macOS)")
def test_the_bytes_view_copies_as_the_browser_viewer() -> None:
    # the same five formats and the same text as the browser viewer's Copy as, for the same bytes
    got = _run_jsc(_browser_copy_bytes_as() + _bytes_script("""(() => {
let seed = 7; const random = () => (seed = (seed * 1103515245 + 12345) % 2147483648) / 2147483648;
const cases = [[], [0], [0x3c, 0x26, 0x3e, 0x20, 0x7f, 0x80, 0xff]];
for (const length of [1, 11, 12, 13, 15, 16, 17, 31, 32, 33, 100, 1000]) cases.push(Array.from({ length }, () => Math.floor(random() * 256)));
const differ = [];
for (const bytes of cases) for (const start of [0, 3, 16, 0x12345]) for (const [format] of V.COPY_FORMATS) {
  if (B.copyBytesAs(bytes, start, format) !== V.copyBytesAs(bytes, start, format)) differ.push([bytes.length, start, format]);
}
return { differ, count: cases.length * 4 * V.COPY_FORMATS.length, formats: [B.COPY_FORMATS, V.COPY_FORMATS],
         commands: B.COPY_COMMANDS, sample: B.copyBytesAs([0x44, 0x4d, 0x02], 0, "escaped"),
         parsed: [B.parseHex("0x41 0x0a  0xff"), B.parseHex("41 0a"), B.parseHex(""), B.parseHex(undefined)] }; })()"""))
    assert got["differ"] == [] and got["count"] == 15 * 4 * 5
    assert got["formats"][0] == got["formats"][1] == [["stream", "Hex stream"], ["hexascii", "Hex + ASCII"], ["hex", "Hex dump"],
                                                       ["c", "C array"], ["escaped", "Escaped string"]]
    assert got["commands"] == {"sirr.bytes.copyStream": "stream", "sirr.bytes.copyHexAscii": "hexascii", "sirr.bytes.copyHex": "hex",
                               "sirr.bytes.copyC": "c", "sirr.bytes.copyEscaped": "escaped"}
    assert got["sample"] == "\\x44\\x4d\\x02"
    assert got["parsed"] == [[0x41, 0x0a, 0xff], [0x41, 0x0a], [], []]


@pytest.mark.skipif(not JSC.exists(), reason="needs JavaScriptCore's jsc (macOS)")
def test_the_bytes_view_follows_its_width() -> None:
    got = _run_jsc(_bytes_script("""(() => {
const ch = 7.2, digits = 4, widths = [100, 120, 150, 165, 180, 260, 280, 300, 420, 500, 520, 560, 800];
return {
  chars: [16, 8, 4].map(n => [B.lineChars(n, true, digits), B.lineChars(n, false, digits)]),
  digits: [0, 1, 16, 65536, 65537, 1048577].map(B.offsetDigits),
  per: widths.map(w => B.bytesPerLine(w, ch, digits)),
  exact: [B.bytesPerLine(71 * 8, 8, 4), B.bytesPerLine(71 * 8 - 1, 8, 4), B.bytesPerLine(39 * 8, 8, 4), B.bytesPerLine(23 * 8 - 1, 8, 4)],
  wide: [B.bytesPerLine(515, 7.2, 4), B.bytesPerLine(515, 7.2, 5)],
  ranges: [B.selectedRange(3, 21), B.selectedRange(21, 3), B.selectedRange(5, 5), B.selectedRange(null, 4), B.selectedRange(2, undefined)],
  line: B.lineHtml([0x41, 0x00, 0x3c, 0x26, 0x0a], 0, 4, true, 4, 2),
  last: B.lineHtml([0x41, 0x00, 0x3c, 0x26, 0x0a], 4, 4, true, 4, -1),
  noAscii: B.lineHtml([0x41, 0x00, 0x3c, 0x26, 0x0a], 4, 4, false, 4, 4),
  text: [[16, true], [8, true], [4, true], [4, false]].map(([n, ascii]) => {
    const bytes = Array.from({ length: 37 }, (_, i) => (i * 7) & 255);
    const lines = []; for (let o = 0; o < bytes.length; o += n) lines.push(B.lineHtml(bytes, o, n, ascii, 4, -1).replace(/<[^>]+>/g, "").replace(/&lt;/g, "<").replace(/&gt;/g, ">").replace(/&amp;/g, "&"));
    return lines;
  }),
}; })()"""))
    # offset 4 + 2 + hex (n*3-1) + 2 + ASCII n
    assert got["chars"] == [[71, 53], [39, 29], [23, 17]]
    assert got["digits"] == [4, 4, 4, 4, 5, 6]
    per = [(p["n"], p["ascii"]) for p in got["per"]]
    # at 7.2 px a character: 4 a line without ASCII below 23 characters, 4 with it, 8 from 39, 16 from 71
    assert per == [(4, False), (4, False), (4, False), (4, False), (4, True), (4, True), (4, True), (8, True),
                   (8, True), (8, True), (16, True), (16, True), (16, True)]
    assert [(p["n"], p["ascii"]) for p in got["exact"]] == [(16, True), (8, True), (8, True), (4, False)]
    assert [(p["n"], p["ascii"]) for p in got["wide"]] == [(16, True), (8, True)]  # 5 offset digits: 72 characters
    assert got["ranges"] == [[3, 22], [3, 22], [5, 6], None, None]
    # cells as elements: <i> the hex, <u> the character; the stop byte marked in both; 00 muted; escaped
    assert got["line"] == ('<div class="l" data-o="0"><span class="o">0000</span>  <i>41</i> <i class="z">00</i> '
                           '<i class="s" title="decoding stopped here">3c</i> <i>26</i>  <u>A</u><u>.</u><u class="s">&lt;</u><u>&amp;</u></div>')
    assert got["last"] == '<div class="l" data-o="4"><span class="o">0004</span>  <i>0a</i>           <u>.</u></div>'
    assert got["noAscii"] == '<div class="l" data-o="4"><span class="o">0004</span>  <i class="s" title="decoding stopped here">0a</i></div>'
    # as text a full line has the characters lineChars counts; the last one is padded to the ASCII column
    for (n, ascii), lines in zip([(16, True), (8, True), (4, True), (4, False)], got["text"]):
        for o, line in zip(range(0, 37, n), lines):
            count = min(n, 37 - o)
            assert len(line) == (4 + 2 + n * 3 - 1 + 2 + count if ascii else 4 + 2 + count * 3 - 1), (n, ascii, line)
        assert [int(line[:4], 16) for line in lines] == list(range(0, 37, n))  # the offsets stay right


def test_the_bytes_view_in_the_manifest_and_the_sources() -> None:
    manifest = _manifest()["contributes"]
    commands = {row["command"]: row for row in manifest["commands"]}
    copies = ["sirr.bytes.copyStream", "sirr.bytes.copyHexAscii", "sirr.bytes.copyHex", "sirr.bytes.copyC", "sirr.bytes.copyEscaped"]
    assert [commands[c]["title"] for c in copies] == ["Copy as Hex stream", "Copy as Hex + ASCII", "Copy as Hex dump",
                                                      "Copy as C array", "Copy as Escaped string"]
    # the right-click menu of the dump: the five, at most 8 (D-38 point 11)
    menu = [m for m in manifest["menus"]["webview/context"] if "'sirr.bytes'" in m["when"]]
    assert [m["command"] for m in menu] == copies and len(menu) <= 8
    assert all(m["when"] == "webviewId == 'sirr.bytes' && webviewSection == 'dump'" for m in menu)
    assert [m["group"] for m in menu] == [f"1_copy@{i}" for i in range(1, 6)]
    # one copy icon in the view's title: Copy as Hex stream (a codicon)
    title = [m for m in manifest["menus"]["view/title"] if m["when"] == "view == sirr.bytes"]
    assert title == [{"command": "sirr.bytes.copyStream", "when": "view == sirr.bytes", "group": "navigation@1"}]
    assert _icon_name(commands["sirr.bytes.copyStream"]["icon"]) == "$(copy)" and all("icon" not in commands[c] for c in copies[1:])
    palette = {m["command"]: m["when"] for m in manifest["menus"]["commandPalette"]}
    assert all(palette[c] == "false" for c in copies)
    extension = (VSCODE / "extension.js").read_text(encoding="utf-8")
    assert "if (bytesView) registerBytesCommands(context, bytesView);" in extension
    source = (VSCODE / "src" / "bytes.js").read_text(encoding="utf-8")
    page = source[source.index("function bytesHtml("):source.index("function nonce()")]
    # the page reflows on resize by itself (no message to the extension), the lines a piece at a time
    assert "new ResizeObserver(" in page and "}).observe(box);" in page
    flow = page[page.index("function flow(force) {"):page.index("function draw() {")]
    assert "if (!force && layout && layout.n === next.n && layout.ascii === next.ascii) return;" in flow
    assert "postMessage" not in flow and "if (o < bytes.length) setTimeout(piece, 0);" in page and "content-visibility: auto" in page
    # the right-click keeps the range selected then in data-vscode-context, and the bytes of then
    menu_js = page[page.index('box.addEventListener("contextmenu"'):page.index('window.addEventListener("message"')]
    assert "menu = { bytes, start, end };" in menu_js
    assert 'box.dataset.vscodeContext = JSON.stringify({ webviewSection: "dump", start, end, preventDefaultContextMenuItems: true });' in menu_js
    assert "preventDefault()" not in menu_js  # VS Code's own handler must still see the event
    assert "<body data-vscode-context='{\"preventDefaultContextMenuItems\":true}'>" in page
    # the page makes the text with the same functions (their source), the extension copies it
    assert "${PAGE_FUNCTIONS}" in page and 'vscode.postMessage({ type: "copied", format: m.format, count: end - start, text: copyBytesAs(' in page
    assert "await vscode.env.clipboard.writeText(String(m.text));" in source
    assert "vscode.window.setStatusBarMessage(`$(check) ${copiedText(" in source
    assert 'this.view.webview.postMessage({ type: "copy", format, menu,' in source
    # the look of a Markdown code block, VS Code's colour variables only
    for variable in ("--vscode-textCodeBlock-background", "--vscode-editor-background", "--vscode-widget-border",
                     "--vscode-panel-border", "--vscode-editor-font-family", "--vscode-editor-font-size",
                     "--vscode-descriptionForeground", "--vscode-editor-hoverHighlightBackground", "--vscode-errorForeground",
                     "--vscode-font-family"):
        assert f"var({variable}" in page, variable
    style = page[page.index("<style"):page.index("</style>")]
    assert not re.search(r"#[0-9a-fA-F]{3,8}\b|rgba?\(", style)  # no colour of its own
    assert "border-radius: 4px" in style and "white-space: pre" in style
    # no ";" header lines in the view: a caption and a decode line in the UI font
    assert 'id="caption"' in page and 'id="decode"' in page and '";"' not in page
    # D-37: still no request of its own, drawn at most every BYTES_MS
    assert "this.timer = setTimeout(() => { this.timer = null; this.draw(); }, BYTES_MS);" in source
    assert "call(" not in source and "fetch(" not in source


# D-38 points 8 and 13: languages and icons ------------------

SYNTAXES = VSCODE / "syntaxes"
ICONS_DIR = VSCODE / "media" / "icons"
LANGUAGES = {  # id: (name, file patterns, extensions, scopeName)
    "sirr-rules": ("SIRR Rules", ["*.rules.ini"], [], "source.sirr-rules"),
    "imhex-pattern": ("ImHex Pattern", [], [".hexpat"], "source.hexpat"),
    "kaitai-struct": ("Kaitai Struct", ["*.ksy"], [".ksy"], "source.ksy"),
}


def _own_icons() -> dict[str, bool]:
    """src/icons.js ICONS: name → whether it has a "-light" variant."""
    text = (VSCODE / "src" / "icons.js").read_text(encoding="utf-8")
    body = text[text.index("const ICONS = Object.freeze({"):text.index("});")]
    return {name: has == "true" for name, has in re.findall(r'"?([a-z-]+)"?: (true|false),', body)}


def test_the_three_languages_in_the_manifest() -> None:
    contributes = _manifest()["contributes"]
    languages = {row["id"]: row for row in contributes["languages"]}
    assert set(languages) == set(LANGUAGES)
    grammars = {row["language"]: row for row in contributes["grammars"]}
    assert set(grammars) == set(LANGUAGES)
    for language, (name, patterns, extensions, scope) in LANGUAGES.items():
        row = languages[language]
        assert row["aliases"][0] == name
        assert row.get("filenamePatterns", []) == patterns and row.get("extensions", []) == extensions
        configuration = json.loads((VSCODE / row["configuration"]).read_text(encoding="utf-8"))
        assert configuration["comments"] and configuration["brackets"] and configuration["autoClosingPairs"]
        # the file icon: light and dark, SIRR's own (VS Code shows it when the icon theme has none)
        assert set(row["icon"]) == {"light", "dark"}
        for path in row["icon"].values():
            assert path.startswith("./media/icons/") and (VSCODE / path).is_file()
        grammar_row = grammars[language]
        assert grammar_row["scopeName"] == scope
        grammar = json.loads((VSCODE / grammar_row["path"]).read_text(encoding="utf-8"))
        assert grammar["scopeName"] == scope and grammar["name"] == name and grammar["patterns"]
    assert json.loads((SYNTAXES / "sirr-rules.language-configuration.json").read_text(encoding="utf-8"))["comments"]["lineComment"] == ";"
    hexpat = json.loads((SYNTAXES / "imhex-pattern.language-configuration.json").read_text(encoding="utf-8"))
    assert hexpat["comments"] == {"lineComment": "//", "blockComment": ["/*", "*/"]}
    # a .ksy keeps the colours of YAML: its grammar only includes VS Code's YAML grammar ...
    ksy = json.loads((SYNTAXES / "kaitai-struct.tmLanguage.json").read_text(encoding="utf-8"))
    assert ksy["patterns"] == [{"include": "source.yaml"}] and "repository" not in ksy
    # ... and what VS Code sets for YAML: spaces, not tabs; folding by indentation; # comments
    assert contributes["configurationDefaults"]["[kaitai-struct]"]["editor.insertSpaces"] is True
    assert contributes["configurationDefaults"]["[kaitai-struct]"]["editor.tabSize"] == 2
    ksy_configuration = json.loads((SYNTAXES / "kaitai-struct.language-configuration.json").read_text(encoding="utf-8"))
    assert ksy_configuration["folding"]["offSide"] is True and ksy_configuration["comments"]["lineComment"] == "#"
    # the rules icon has a darker variant for light themes; the language uses both
    assert languages["sirr-rules"]["icon"] == {"light": "./media/icons/rules-light.svg", "dark": "./media/icons/rules.svg"}


def test_the_rules_conditions_follow_the_language_and_the_file_name() -> None:
    contributes = _manifest()["contributes"]
    rows = [r for m in ("editor/title", "explorer/context", "commandPalette") for r in contributes["menus"][m]
            if r["command"] == "sirr.openRulesPreview"] + [k for k in contributes["keybindings"] if k["command"] == "sirr.openRulesPreview"]
    assert len(rows) == 4
    for row in rows:
        assert "(resourceLangId == sirr-rules || resourceFilename =~ /\\.rules\\.ini$/)" in row["when"], row
    # Build protocol works on the file's extension: a .ksy set back to YAML still builds
    for menu in ("editor/title", "explorer/context", "commandPalette"):
        build = [r for r in contributes["menus"][menu] if r["command"] == "sirr.buildProtocol"]
        assert build and build[0]["when"] == "resourceExtname == .hexpat || resourceExtname == .ksy"


def test_the_rules_features_follow_the_language() -> None:
    source = {name: (VSCODE / "src" / f"{name}.js").read_text(encoding="utf-8") for name in ("language", "rules", "preview", "helpers")}
    extension = (VSCODE / "extension.js").read_text(encoding="utf-8")
    assert "const selector = RULES_SELECTOR;" in source["language"]
    assert 'pattern: "**/*.rules.ini" }' not in source["language"]
    assert "if (!isRulesDocument(document)) return;" in source["rules"]
    assert "if (!isRulesDocument(document)) {" in source["preview"]
    assert "if (isRulesDocument(document)) language.refresh();" in extension
    for text in (source["rules"], source["preview"], extension):
        assert 'endsWith(".rules.ini")' not in text
    if JSC.exists():
        got = _jsc(source["helpers"], """(H => ({ selector: H.RULES_SELECTOR, language: H.RULES_LANGUAGE,
          is: [H.isRulesDocument({ languageId: "sirr-rules", fileName: "/x/notes.txt" }),
               H.isRulesDocument({ languageId: "ini", fileName: "/d/protocols/meter/meter.rules.ini" }),
               H.isRulesDocument({ languageId: "ini", fileName: "/d/settings.ini" }), H.isRulesDocument(null)] }))(module.exports)""")
        assert got["language"] == "sirr-rules"
        assert got["selector"] == [{"language": "sirr-rules", "scheme": "file"}, {"scheme": "file", "pattern": "**/*.rules.ini"}]
        assert got["is"] == [True, True, False, False]


def test_each_own_icon_is_a_small_16_by_16_svg() -> None:
    icons = _own_icons()
    assert set(icons) == {"protocol", "ksy", "hexpat", "rules", "saved-run", "port-idle", "port-live", "recording", "session", "sending",
                          "saved-send", "send-idle", "run-folder", "not-saved"}
    expected = {f"{name}.svg" for name in icons} | {f"{name}-light.svg" for name, light in icons.items() if light}
    assert {path.name for path in ICONS_DIR.iterdir() if path.is_file()} == expected  # no file without a use
    for name in sorted(expected):
        text = (ICONS_DIR / name).read_text(encoding="utf-8")
        assert len(text.encode()) < 600, name  # small
        root = ElementTree.fromstring(text)
        assert root.tag == "{http://www.w3.org/2000/svg}svg" and root.get("viewBox") == "0 0 16 16", name
        # flat colours of its own: no currentColor, no gradients, scripts, images or links
        assert re.search(r'#[0-9A-Fa-f]{6}', text), name
        assert not re.search(r"currentColor|<script|<image|href|Gradient|<style", text), name
    # a "-light" variant has another colour than the dark one, and the same shape
    for name, light in icons.items():
        if light:
            dark_text, light_text = ((ICONS_DIR / f"{n}.svg").read_text(encoding="utf-8") for n in (name, f"{name}-light"))
            assert dark_text != light_text and re.sub(r"#[0-9A-Fa-f]{6}", "#", dark_text) == re.sub(r"#[0-9A-Fa-f]{6}", "#", light_text)
    # the old tab icons are gone (the tabs use the own icons)
    assert not (VSCODE / "media" / "live.svg").exists() and not (VSCODE / "media" / "session.svg").exists()


def test_live_together_stops_following_when_scrolled_up_and_a_new_run_gets_a_new_tab() -> None:
    # A scroll up from the end of a live Together stops following, as in the session tab, so the
    # messages can be read; a new message does not take the list back to its end. And a port
    # that starts again gets a new live tab, not the ended one.
    page = (VSCODE / "media" / "together.js").read_text(encoding="utf-8")
    assert "if (T.live && T.follow && list.scrollTop + list.clientHeight < list.scrollHeight - 2 * ROW) { T.follow = false; drawBar(); }" in page
    session = (VSCODE / "media" / "session.js").read_text(encoding="utf-8")
    assert "if (S.live && S.follow && list.scrollTop + list.clientHeight < list.scrollHeight - 2 * ROW) { S.follow = false;" in session
    host = (VSCODE / "src" / "together.js").read_text(encoding="utf-8")
    assert "if (old && (!live || this.live.has(key))) { old.reveal(); return; }" in host


def test_the_field_under_the_mouse_stands_out_in_bytes() -> None:
    # The fields are blocks, separated by contrast rather than by many colours; the field under
    # the mouse is filled with the accent and bold, the rest dimmed; the bands in two tones, the fill in one accent; the find-match hover and the label are gone
    page = (VSCODE / "src" / "bytes.js").read_text(encoding="utf-8")
    assert "SCHEME" not in page and "PALETTE" not in page and "inkOn" not in page and "hues" not in page
    assert "findMatch" not in page and 'id="tip"' not in page and ".tip {" not in page
    assert ".dump .fs, .dump .fh { --f: var(--c); background: var(--f); color: var(--t); font-weight: 700;" in page
    assert ".dump.dim i:not(.fh), .dump.dim u:not(.fh) { opacity: 0.45; }" in page
    assert ".dump .r, .dump .ra { background: var(--m); border-radius: 3px; }" in page
    assert "body.vscode-high-contrast .dump .fh" in page and "var(--vscode-contrastActiveBorder)" in page
    assert ".dump .fh.s, .dump .fs.s { color: var(--t); outline: 2px solid var(--vscode-errorForeground)" in page
    # the card in a fixed place under the dump, in the hover widget's colours, its height kept
    assert 'id="card" class="card"' in page and "height: calc(4 * 1.45em + 14px)" in page
    assert "var(--vscode-editorHoverWidget-background" in page and "Put the mouse on a byte to see its field." in page
    # no per-byte listeners: one mouseover on the dump
    assert page.count("addEventListener(") == 4  # mouseover, mouseleave, contextmenu, message: none per byte
    assert page.count('dump.addEventListener("mouseover"') == 1


def test_every_tree_has_its_own_collapse_all() -> None:
    # D-48: Protocols, Monitor, Send and Recordings have one collapse all button, with SIRR's icon
    # (not VS Code's showCollapseAll, which draws a codicon); hidden in the Command Palette.
    manifest = _manifest()["contributes"]
    commands = {c["command"]: c for c in manifest["commands"]}
    title = manifest["menus"]["view/title"]
    palette = {m["command"]: m.get("when") for m in manifest["menus"]["commandPalette"]}
    for view in ("protocols", "monitor", "send", "recordings"):
        # D-49: Expand All beside it, then Collapse All, the last two buttons of the title
        for name, title_text, group in (("expandAll", "Expand All", "navigation@10"), ("collapseAll", "Collapse All", "navigation@11")):
            command = f"sirr.{view}.{name}"
            icon = "expand-all" if name == "expandAll" else "collapse-all"
            assert commands[command]["title"] == title_text
            assert commands[command]["icon"] == {"light": f"media/icons/ui/{icon}-light.svg", "dark": f"media/icons/ui/{icon}.svg"}
            assert [m for m in title if m["command"] == command] == [{"command": command, "when": f"view == sirr.{view}", "group": group}]
            assert palette[command] == "false"
    extension = (VSCODE / "extension.js").read_text(encoding="utf-8")
    assert "showCollapseAll" not in extension
    assert 'await vscode.commands.executeCommand("list.collapseAll");' in extension


@pytest.mark.skipif(not JSC.exists(), reason="needs JavaScriptCore's jsc (macOS)")
def test_expand_all_gives_every_row_a_new_id() -> None:
    # D-49: VS Code keeps a row collapsed by its id; Expand All changes every id (the generation).
    base = (VSCODE / "src" / "views" / "base.js").read_text(encoding="utf-8")
    source = base[base.index("function withIds"):base.index("\nclass ApiView")]
    got = _jsc(source + """
const tree = () => [{ label: "lab", children: [{ label: "udp/5005", children: [{ label: "meter", children: [] }, { label: "meter", children: [] }] }] },
                    { label: { label: "Open a port…" }, children: [] }];
const a = tree(), b = tree();
withIds(a, "0"); withIds(b, "1");
const ids = rows => rows.flatMap(r => [r.id, ...ids(r.children)]);""", "{ a: ids(a), b: ids(b) }")
    assert got["a"] == ["0/0:lab", "0/0:lab/0:udp/5005", "0/0:lab/0:udp/5005/0:meter", "0/0:lab/0:udp/5005/1:meter", "0/1:Open a port…"]
    assert all(x.startswith("1/") for x in got["b"]) and not set(got["a"]) & set(got["b"])
    assert "expandAll() { this.generation += 1; this.refresh(); }" in base
    assert "() => views[id].expandAll()" in (VSCODE / "extension.js").read_text(encoding="utf-8")


def test_the_ui_icons_replace_every_codicon() -> None:
    # D-44: SIRR's own icons everywhere VS Code takes an icon file; only a status bar message keeps a codicon.
    ui_dir = ICONS_DIR / "ui"
    table = re.search(r"const UI_ICONS = Object.freeze\(\{(.*?)\}\);", (VSCODE / "src" / "icons.js").read_text(encoding="utf-8"), re.S)
    assert table is not None
    ui = {name: value == "true" for name, value in re.findall(r'"([a-z-]+)": (true|false)', table.group(1))}
    expected = {f"{name}.svg" for name in ui} | {f"{name}-light.svg" for name, light in ui.items() if light}
    assert {path.name for path in ui_dir.iterdir()} == expected
    for name in sorted(expected):
        text = (ui_dir / name).read_text(encoding="utf-8")
        assert len(text.encode()) < 600, name
        root = ElementTree.fromstring(text)
        assert root.tag == "{http://www.w3.org/2000/svg}svg" and root.get("viewBox") == "0 0 16 16", name
        assert re.search(r"#[0-9A-Fa-f]{6}", text), name
        assert not re.search(r"currentColor|<script|<image|href|Gradient|<style", text), name
    manifest = json.loads((VSCODE / "package.json").read_text(encoding="utf-8"))
    for command in manifest["contributes"]["commands"]:
        icon = command.get("icon")
        if icon is None:
            continue
        assert isinstance(icon, dict), command["command"]  # never a "$(codicon)"
        for theme in ("light", "dark"):
            assert (VSCODE / icon[theme]).is_file(), (command["command"], icon[theme])
    sources = "".join(path.read_text(encoding="utf-8") for path in (VSCODE / "src").rglob("*.js"))
    assert re.findall(r"\$\(([a-z-]+)\)", sources) == ["check"]  # the status bar message of Copy
    assert "new vscode.ThemeIcon(\"" not in sources
    rows = {name for name in re.findall(r'icon: "([a-z][a-z-]*)"', sources) if not name.startswith("sirr-")} - {"sending", "rules", "recording", "session"}
    assert rows <= set(ui), rows - set(ui)  # every codicon a tree row names has its UI icon


@pytest.mark.skipif(not JSC.exists(), reason="needs JavaScriptCore's jsc (macOS)")
def test_the_icon_helpers() -> None:
    got = _jsc((VSCODE / "src" / "icons.js").read_text(encoding="utf-8"), """(I => ({
      own: [I.ownIcon("sirr-port-live"), I.ownIcon("port-live"), I.ownIcon("sirr-nothing"), I.ownIcon("add"), I.ownIcon(undefined)],
      files: [I.iconFiles("rules"), I.iconFiles("protocol")],
      uris: I.iconUris({ Uri: { joinPath: (root, ...parts) => [root, ...parts].join("/") } }, "EXT", "sending"),
    }))(module.exports)""")
    assert got["own"] == ["port-live", None, None, None, None]
    assert got["files"] == [{"light": "media/icons/rules-light.svg", "dark": "media/icons/rules.svg"},
                            {"light": "media/icons/protocol.svg", "dark": "media/icons/protocol.svg"}]
    assert got["uris"] == {"light": "EXT/media/icons/sending-light.svg", "dark": "EXT/media/icons/sending.svg"}


def test_the_trees_and_tabs_use_the_own_icons() -> None:
    src = VSCODE / "src"
    read = lambda name: (src / name).read_text(encoding="utf-8")  # noqa: E731
    base = read("views/base.js")
    assert "this.iconPath = iconOf(options.icon)" in base and "icons.ownIcon(icon)" in base and "new vscode.ThemeIcon(icon)" in base
    protocols = read("views/protocols.js")
    for icon in ('"sirr-protocol"', '"sirr-hexpat"', '"sirr-ksy"', '"sirr-rules"'):
        assert icon in protocols
    helpers = read("helpers.js")
    assert 'icon: listening ? "sirr-port-live" : "sirr-port-idle"' in helpers  # every port row (portRow)
    assert 'context: "running-adhoc", idleContext: "running-adhoc"' in helpers and 'icon: "sirr-saved-run"' in helpers
    assert 'icon: "sirr-protocol"' in helpers and 'context: "port-other", icon: count ? "warning" : "sirr-recording"' in helpers
    assert 'icon: session.running ? "sirr-recording" : "sirr-session"' in read("views/recordings.js")
    assert '"recent"' not in read("views/monitor.js")  # Recent is gone (D-46)
    assert 'context: "sending", icon: "sirr-sending"' in helpers
    assert 'context: "send-line-sending", icon: "sirr-sending"' in helpers and 'icon: f.sending ? "sirr-sending" : "sirr-send-idle"' in helpers
    # every "sirr-NAME" a tree names is an own icon
    names = set(_own_icons())
    for path in [*src.glob("*.js"), *src.glob("views/*.js")]:
        for line in path.read_text(encoding="utf-8").splitlines():
            if "icon: " in line:
                for used in re.findall(r'"sirr-([a-z-]+)"', line):
                    assert used in names, (path.name, used)
    # the broadcast codicon means listening only (the live view's pick), never sending
    for path in [*src.glob("*.js"), *src.glob("views/*.js"), VSCODE / "extension.js"]:
        if "broadcast" in path.read_text(encoding="utf-8"):
            assert path.name in ("live.js", "icons.js"), path  # icons.js: the table of UI icons (D-44)
    assert "broadcast" not in json.dumps(_manifest())
    # the tabs: a session recorded now (live tab, live Together) and an ended one; the send form; the rules preview
    session, together = read("session.js"), read("together.js")
    for text in (session, together):
        assert 'iconUris(vscode, this.context.extensionUri, live ? "recording" : "session")' in text
        assert 'iconUris(vscode, this.context.extensionUri, "session")' in text
        assert "live.svg" not in text and "session.svg" not in text
    assert '{ retain: true, icon: "sending" }' in read("sendPanel.js")
    assert "if (options.icon) this.panel.iconPath = iconUris(" in read("formPanel.js")
    assert 'iconUris(vscode, this.context.extensionUri, "rules")' in read("preview.js")


def test_the_three_new_buttons_use_add() -> None:
    manifest = _manifest()["contributes"]
    icons = {row["command"]: _icon_name(row.get("icon")) for row in manifest["commands"]}
    titles = {(row["when"], row["command"]) for row in manifest["menus"]["view/title"] if row.get("group") == "navigation@1"}
    for view, command in (("sirr.monitor", "sirr.start"), ("sirr.send", "sirr.send"), ("sirr.protocols", "sirr.addProtocol")):
        assert (f"view == {view}", command) in titles
        assert icons[command] == "$(add)", command
    # ▶ only starts something that exists
    assert {c for c, icon in icons.items() if icon == "$(play)"} == {
        "sirr.startSaved", "sirr.startLine", "sirr.sendSaved", "sirr.listenWith"}


# A small TextMate tokenizer for the tests: enough of vscode-textmate (match, begin/end,
# captures, include, end before an inner pattern at the same place) to check sample lines.
# Python's `re` is not Oniguruma; the grammars use only what both read the same way.

def _grammar(name: str) -> dict:
    return json.loads((SYNTAXES / name).read_text(encoding="utf-8"))


def _patterns(grammar: dict, rows: list[dict]) -> list[dict]:
    out: list[dict] = []
    for row in rows:
        if "include" in row:
            target = row["include"]
            if target == "$self":
                out += _patterns(grammar, grammar["patterns"])
            elif target.startswith("#"):
                found = grammar["repository"][target[1:]]
                out += _patterns(grammar, found["patterns"]) if "patterns" in found and "match" not in found and "begin" not in found else [found]
            # another grammar (source.yaml): not here
        else:
            out.append(row)
    return out


def _scoped(match: re.Match, base: list[str], name: str | None, captures: dict) -> list[tuple[str, list[str]]]:
    start, end = match.span()
    chars = []
    for at in range(start, end):
        scopes = base + ([name] if name else [])
        for group in sorted(captures, key=int):
            span = match.span(int(group))
            if span[0] <= at < span[1] and "name" in captures[group]:
                scopes = scopes + [captures[group]["name"]]
        chars.append((match.string[at], scopes))
    tokens: list[tuple[str, list[str]]] = []
    for char, scopes in chars:
        if tokens and tokens[-1][1] == scopes:
            tokens[-1] = (tokens[-1][0] + char, scopes)
        else:
            tokens.append((char, scopes))
    return tokens


def _tokenize(grammar: dict, text: str) -> list[tuple[str, list[str]]]:
    """(text, scopes) of each token of `text`, line by line, the grammar's stack kept between lines."""
    stack: list[tuple[dict, list[str]]] = []  # (begin/end rule, scopes inside it)
    tokens: list[tuple[str, list[str]]] = []
    for line in text.split("\n"):
        at, guard = 0, 0
        while at <= len(line) and guard < 1000:
            guard += 1
            rule, inside = stack[-1] if stack else (None, [grammar["scopeName"]])
            best = None
            if rule is not None:
                end = re.compile(rule["end"]).search(line, at)
                if end:
                    best = (end.start(), "end", end, rule)
            for row in _patterns(grammar, rule["patterns"] if rule is not None and "patterns" in rule else [] if rule is not None else grammar["patterns"]):
                found = re.compile(row.get("match") or row["begin"]).search(line, at)
                if found and (best is None or found.start() < best[0]):
                    best = (found.start(), "begin" if "begin" in row else "match", found, row)
            if best is None:
                if at < len(line):
                    tokens.append((line[at:], inside))
                break
            start, kind, found, row = best
            if start > at:
                tokens.append((line[at:start], inside))
            if kind == "end":
                tokens += _scoped(found, inside[:len(inside) - (1 if row.get("contentName") else 0)], None, row.get("endCaptures", row.get("captures", {})))
                stack.pop()
            elif kind == "begin":
                outer = inside + ([row["name"]] if row.get("name") else [])
                tokens += _scoped(found, outer, None, row.get("beginCaptures", row.get("captures", {})))
                stack.append((row, outer + ([row["contentName"]] if row.get("contentName") else [])))
            else:
                tokens += _scoped(found, inside, row.get("name"), row.get("captures", {}))
            if found.end() == at and kind == "match":  # an empty match: go on one character
                if at < len(line):
                    tokens.append((line[at], inside))
                at += 1
            else:
                at = found.end()  # at the end of the line, an end such as `$` may still close a rule
    return [(t, s) for t, s in tokens if t]


def _scopes_of(tokens: list[tuple[str, list[str]]], text: str, nth: int = 0) -> str:
    found = [scopes for token, scopes in tokens if token == text]
    assert len(found) > nth, f"no token {text!r} in {[t for t, _ in tokens]}"
    return " ".join(found[nth])


def _all_regexes(node: object) -> list[str]:
    if isinstance(node, dict):
        own = [node[k] for k in ("match", "begin", "end") if isinstance(node.get(k), str)]
        return own + [r for v in node.values() for r in _all_regexes(v)]
    if isinstance(node, list):
        return [r for v in node for r in _all_regexes(v)]
    return []


@pytest.mark.parametrize("name", ["sirr-rules.tmLanguage.json", "imhex-pattern.tmLanguage.json"])
def test_every_regex_of_the_grammars_compiles_and_every_include_resolves(name: str) -> None:
    grammar = _grammar(name)
    regexes = _all_regexes(grammar)
    assert len(regexes) > 20
    for regex in regexes:
        assert not re.search(r"\\[hHAzZGK]|\(\?<[^=!]|\(\?>|\\p\{", regex), regex  # nothing only one of the two engines reads
        re.compile(regex)
    text = json.dumps(grammar)
    for include in re.findall(r'"include": "#([a-z-]+)"', text):
        assert include in grammar["repository"], include


RULES_SAMPLE = """; a comment
# also a comment
[header.items[*].value #valid]
expected = SERVICE, 0x05, true, "x"
min = -5
max = 1.5e3
never_decreases = yes
when = mode == RUNNING and not (flag in (A, B) or count >= 3) and status.ok == true
  or kind not in (X)
nonsense = 3
[list[2]]
MAX = 7"""


def test_the_rules_grammar_colours_a_sample() -> None:
    tokens = _tokenize(_grammar("sirr-rules.tmLanguage.json"), RULES_SAMPLE)
    s = lambda text, nth=0: _scopes_of(tokens, text, nth)  # noqa: E731
    assert "punctuation.definition.comment.sirr-rules" in s(";") and "comment.line.sirr-rules" in s(" a comment")
    assert "comment.line.sirr-rules" in s(" also a comment")
    assert "entity.name.section.field.sirr-rules" in s("header") and "meta.section" in s("header")
    assert "keyword.operator.wildcard.sirr-rules" in s("*")
    assert "punctuation.definition.label.sirr-rules" in s("#", 1) and "entity.name.tag.label.sirr-rules" in s("valid")
    assert "constant.numeric.index.sirr-rules" in s("2")
    assert "keyword.other.key.sirr-rules" in s("expected") and "punctuation.separator.key-value.sirr-rules" in s("=")
    assert "constant.other.enum.sirr-rules" in s("SERVICE")
    assert "constant.numeric.sirr-rules" in s("0x05") and "constant.language.boolean.sirr-rules" in s("true")
    assert "string.quoted.sirr-rules" in s('"x"')
    assert "keyword.other.key.sirr-rules" in s("min") and "constant.numeric.sirr-rules" in s("-5")
    assert "constant.numeric.sirr-rules" in s("1.5e3") and "constant.language.boolean.sirr-rules" in s("yes")
    assert "keyword.other.key.sirr-rules" in s("never_decreases") and "keyword.other.key.sirr-rules" in s("when")
    # when: fields, comparisons, enum names, and/or/not, in (...)
    assert "variable.other.field.sirr-rules" in s("mode") and "keyword.operator.comparison.sirr-rules" in s("==")
    assert "constant.other.enum.sirr-rules" in s("RUNNING")
    assert "keyword.operator.logical.sirr-rules" in s("and") and "keyword.operator.logical.sirr-rules" in s("not")
    assert "keyword.operator.word.sirr-rules" in s("in") and "constant.other.enum.sirr-rules" in s("A")
    assert "keyword.operator.comparison.sirr-rules" in s(">=") and "constant.numeric.sirr-rules" in s("3")
    assert "variable.other.field.sirr-rules" in s("status") and "constant.language.boolean.sirr-rules" in s("true", 1)
    # an indented line goes on with the value of when (configparser's continuation line)
    assert "keyword.operator.logical.sirr-rules" in s("or", 1) and "constant.other.enum.sirr-rules" in s("X")
    assert "meta.key-value.when.sirr-rules" in s("X")
    assert "invalid.illegal.unknown-key.sirr-rules" in s("nonsense")
    assert "keyword.other.key.sirr-rules" in s("MAX")  # keys are case-insensitive (configparser)


HEXPAT_SAMPLE = """#include <std/io.pat>
#pragma endian little
// line comment
/* block
   comment */
enum Mode : u8 { Idle = 0x00, Run = 0b01 };
struct Header {
    u16 magic [[color("FF0000"), name("Magic")]];
    Mode mode;
    char tag = 'a';
    str name = "hi\\n";
    padding[2];
    if (magic == 1234) s32 value; else float f;
};
fn check(auto x) { return std::print("x"); };
Header header @ 0x00;"""


def test_the_hexpat_grammar_colours_a_sample() -> None:
    tokens = _tokenize(_grammar("imhex-pattern.tmLanguage.json"), HEXPAT_SAMPLE)
    s = lambda text, nth=0: _scopes_of(tokens, text, nth)  # noqa: E731
    assert "keyword.control.directive.include.hexpat" in s("include")
    assert "string.quoted.other.lt-gt.include.hexpat" in s("<std/io.pat>")
    assert "keyword.control.directive.pragma.hexpat" in s("pragma") and "entity.other.attribute-name.pragma.hexpat" in s("endian")
    assert "comment.line.double-slash.hexpat" in s(" line comment")
    assert "comment.block.hexpat" in s(" block") and "comment.block.hexpat" in s("   comment ")
    assert "storage.type.declaration.hexpat" in s("enum") and "entity.name.type.hexpat" in s("Mode")
    assert "support.type.primitive.hexpat" in s("u8") and "constant.numeric.hex.hexpat" in s("0x00")
    assert "constant.numeric.binary.hexpat" in s("0b01")
    assert "storage.type.declaration.hexpat" in s("struct") and "entity.name.type.hexpat" in s("Header")
    assert "punctuation.definition.attribute.begin.hexpat" in s("[[") and "entity.other.attribute-name.hexpat" in s("color")
    assert "string.quoted.double.hexpat" in s("FF0000") and "meta.attribute.hexpat" in s("FF0000")
    assert "string.quoted.single.hexpat" in s("'a'") and "constant.character.escape.hexpat" in s("\\n")
    assert "support.type.primitive.hexpat" in s("padding") and "keyword.control.hexpat" in s("if")
    assert "keyword.operator.hexpat" in s("==") and "constant.numeric.decimal.hexpat" in s("1234")
    assert "support.type.primitive.hexpat" in s("s32") and "support.type.primitive.hexpat" in s("float")
    assert "storage.type.function.hexpat" in s("fn") and "entity.name.function.hexpat" in s("check")
    assert "storage.modifier.hexpat" in s("auto") and "keyword.control.hexpat" in s("return")
    assert "entity.name.namespace.hexpat" in s("std") and "entity.name.function.call.hexpat" in s("print")
    assert "keyword.operator.placement.hexpat" in s("@") and "constant.numeric.hex.hexpat" in s("0x00", 1)


# D-38 point 11: the value filter ------------------------------------------


def test_the_value_filter_in_the_manifest_and_the_sources() -> None:
    manifest = _manifest()["contributes"]
    field = [m for m in manifest["menus"]["webview/context"] if m["command"] == "sirr.session.showOnlyValue"]
    # D-53: not on the structure with no message, nor on a branch (no value)
    assert field == [{"command": "sirr.session.showOnlyValue", "group": "1_field@5",
                      "when": "webviewId == 'sirr.session' && webviewSection == 'field' && !noMessage && !branch"}]
    assert "sirr.session.showOnlyValue" in _webview_menu({"webviewId": "sirr.session", "webviewSection": "field"})
    tabs = (VSCODE / "src" / "session.js").read_text(encoding="utf-8")
    assert '"sirr.session.showOnlyValue": ctx => tabs.valueFilter(ctx),' in tabs
    host = tabs[tabs.index("  async valueFilter(ctx) {"):tabs.index("  async goTo() {")]
    # the value is the JSON text of /api/message, cut and not parsed (64-bit numbers exact)
    assert 'this.api.getText("message", { path: tab.path, n: ctx.n })' in host
    assert "jsonMemberText(fields, fieldKeys(field))" in host and "JSON.parse(text)" not in host
    assert 'this.tell(tab.path, "valueFilter", { field, value: raw, label: valueFilterLabel(field, raw) });' in host
    page = (VSCODE / "media" / "session.js").read_text(encoding="utf-8")
    # one filter: the value filter takes the rule's place (S.rule, S.ruleSel, its store, the chip, Esc)
    command = page[page.index('else if (name === "valueFilter") {'):]
    command = command[:command.index("\n    }\n")]
    assert 'S.rule = arg ? String(arg.label) : null; S.ruleSel = arg ? { field: String(arg.field), value: String(arg.value) } : null;' in command
    assert 'S.mode = "all"; setFilter();' in command
    assert 'const page = await call(filterRequest(S.ruleSel), { path: S.path, ...ruleQuery(S.ruleSel),' in page
    assert "spec[filterLook(S.ruleSel)] = { ...ruleQuery(S.ruleSel), from: store.to };" in page
    assert "const asked = spec.rule || spec.value, page = spec.rule ? a.rule : spec.value ? a.value : undefined;" in page
    assert '${esc(filterChip(S.rule, S.ruleSel))}</button>${filterNote(S.ruleMsgs, S.ruleSel)' in page
    assert 'aria-pressed="${S.mode === "anom" || (!!S.rule && !isValueFilter(S.ruleSel))}"' in page
    assert 'else if (S.rule) { handled(); S.rule = null; S.mode = "all"; setFilter(); } }' in page  # after a comparison (Esc ends it first)
    # a rule chosen (a hit of the Rule hits view, a CodeLens) sets S.ruleSel too: it ends a value filter, and the value filter ends it
    assert 'S.rule = S.rule === id || !id ? null : id; S.ruleSel = S.rule ? { rule: id } : null;' in page
    assert "S.ruleSel = arg ? { field: arg.field, when: arg.when || \"\" } : null;" in page


@pytest.mark.skipif(not JSC.exists(), reason="needs JavaScriptCore's jsc (macOS)")
def test_the_value_filter_pure_functions() -> None:
    script = ("const module = { exports: {} };\n" + (VSCODE / "media" / "session.js").read_text(encoding="utf-8") + """
const m = module.exports;
const rule = {rule: "v · 9: above maximum 5"}, value = {field: "samples[1].kind", value: '{"name":"voltage","value":3}'};
const store = m.ruleStore("k", 3);
m.addLatest(store, {messages: [7, 8, 9], from: 5, to: 10, count: 5, messageCount: 5, total: 10});
const all = m.ruleStore("a");
m.addLatest(all, {messages: [1], from: 0, to: 10, count: 1, messageCount: 1, total: 10});
const many = m.ruleStore("b");
m.addLatest(many, {messages: [1, 2], from: 0, to: 10, count: 2, messageCount: 2, total: 10});
print(JSON.stringify({
  queries: [m.ruleQuery(value), m.ruleQuery(rule), m.ruleQuery({field: "status.mode", when: null})],
  requests: [m.filterRequest(value), m.filterRequest(rule), m.filterLook(value), m.filterLook(rule), m.isValueFilter(null)],
  chips: [m.filterChip("status.mode = fault", {field: "status.mode", value: '{"name":"fault","value":3}'}),
          m.filterChip("samples[0].value · 9: above maximum 5", rule)],
  notes: [m.valueNote(store), m.valueNote(all), m.valueNote(many), m.valueNote(m.ruleStore("c")), m.valueNote(null),
          m.filterNote(store, rule), m.filterNote(store, value)],
  visible: Array.from(m.visibleOf(Uint8Array.from([0, 1, 0, 0]), 4, "all", {1: false}, Uint32Array.from([0, 2, 7]))),
}));
""")
    got = _run_jsc(script)
    assert got["queries"] == [{"field": "samples[1].kind", "value": '{"name":"voltage","value":3}'},
                              {"rule": "v · 9: above maximum 5"}, {"field": "status.mode", "when": ""}]
    assert got["requests"] == ["value-matches", "rule-hits", "value", "rule", False]
    assert got["chips"] == ["status.mode = fault ✕", "rule: samples[0].value · 9: above maximum 5 ✕"]
    # the count of the messages; cut (D-37): the latest the tab keeps of more
    assert got["notes"] == ["the latest 3 of 5 messages with this value", "1 message", "2 messages", "", "",
                            "the latest 3 of 5 messages of this rule", "the latest 3 of 5 messages with this value"]
    # the kinds chosen do not cut the filter's list (as with a rule)
    assert got["visible"] == [0, 2]


@pytest.mark.skipif(not JSC.exists(), reason="needs JavaScriptCore's jsc (macOS)")
def test_the_value_filter_chip_text() -> None:
    helpers = (VSCODE / "src" / "helpers.js").read_text(encoding="utf-8")
    message = ('{"record":{"fields":{"header":{"timestamp_ms":9223372036854775813,"version":2},'
               '"status":{"mode":{"name":"fault","value":3},"odd":{"name":null,"value":7},"active":true},'
               '"device_name":"SENSOR01","samples":[{"position":{"x":1.25}},{"kind":{"name":"voltage","value":3}}],'
               '"tags":[],"note":"' + "x" * 50 + '"}}}')
    got = _jsc(helpers, f"""(H => {{
      const fields = H.jsonMemberText({json.dumps(message)}, ["record", "fields"]);
      return ["status.mode", "status.odd", "status.active", "header.timestamp_ms", "device_name", "samples[0].position.x",
              "samples[1].kind", "tags", "note"].map(p => [H.jsonMemberText(fields, H.fieldKeys(p)), H.valueFilterLabel(p, H.jsonMemberText(fields, H.fieldKeys(p)))]);
    }})(module.exports)""")
    assert got == [
        ['{"name":"fault","value":3}', "status.mode = fault"],
        ['{"name":null,"value":7}', "status.odd = 7"],
        ["true", "status.active = true"],
        ["9223372036854775813", "header.timestamp_ms = 9223372036854775813"],  # exact: the server compares this text
        ['"SENSOR01"', "device_name = SENSOR01"],
        ["1.25", "samples[0].position.x = 1.25"],
        ['{"name":"voltage","value":3}', "samples[1].kind = voltage"],
        ["[]", "tags = []"],
        ['"' + "x" * 50 + '"', "note = " + "x" * 40 + "…"],
    ]


# D-41 point 4: the terminal's s and r in a live tab -------------------------

def test_save_and_reset_in_the_menu_of_a_live_tab_and_the_palette() -> None:
    manifest = _manifest()["contributes"]
    commands = {row["command"]: row for row in manifest["commands"]}
    assert commands["sirr.session.save"] == {"command": "sirr.session.save", "category": "SIRR",
                                             "title": "New session: keep this one, start the next (s)"}
    assert commands["sirr.session.reset"] == {"command": "sirr.session.reset", "category": "SIRR",
                                              "title": "Reset: move this session to the trash, start the next (r)…"}
    # the tab's "…" menu (no new icon), only on a live session tab; D-38 point 11: at most 8 items
    live = {"activeWebviewPanelId": "sirr.session", "sirr.sessionLive": True}
    assert _title_icons(live, more=True) == ["sirr.session.save", "sirr.session.reset"]
    assert _title_icons({**live, "sirr.sessionLive": False}, more=True) == []
    assert _title_icons({**live, "activeWebviewPanelId": "sirr.together"}, more=True) == []
    assert _title_icons(live) == TITLE_ICONS[True] and len(_title_icons(live, more=True)) <= 8
    # the Command Palette while a live tab is active; no keybinding (the page forwards s and r)
    palette = {m["command"]: m["when"] for m in manifest["menus"]["commandPalette"]}
    assert palette["sirr.session.save"] == palette["sirr.session.reset"] == "sirr.sessionLive"
    assert not [k for k in manifest["keybindings"] if k["command"] in ("sirr.session.save", "sirr.session.reset")]


def test_save_and_reset_in_the_sources() -> None:
    commands = (VSCODE / "src" / "commands.js").read_text(encoding="utf-8")
    assert '"sirr.session.save": async ctx => { await switchSessions("save", ctx); },' in commands
    assert '"sirr.session.reset": async ctx => { await switchSessions("reset", ctx); },' in commands
    body = commands.split("async function switchSessions(action, ctx) {")[1].split("\n  }\n")[0]
    # a menu's context (ctx.session) or the active tab; an ended session is refused
    assert "const tab = sessions.tabOf(ctx);" in body and "!isLive(tab)" in body
    # reset: the modal question first, then the views of the port rest, then the request
    ask = body.index("showWarningMessage(ask.message, { modal: true, detail: ask.detail }, ask.button)")
    request = body.index('act(action === "reset" ? "session-reset" : "session-save", { port })')
    assert ask < body.index("live.quiet(port, true)") < request
    assert "if (yes !== ask.button) return null;" in body
    # the live views move to the next sessions
    assert "await live.follow(answer);" in body
    live = (VSCODE / "src" / "live.js").read_text(encoding="utf-8")
    assert "return { openRun, openStarted, openPort, pick, follow, quiet, runningSession: runningOf };" in live
    together = (VSCODE / "src" / "together.js").read_text(encoding="utf-8")
    assert "follow(moves) {" in together and "quiet(port, on) {" in together


@pytest.mark.skipif(not JSC.exists(), reason="needs JavaScriptCore's jsc (macOS)")
def test_the_reset_question_and_the_answer_texts() -> None:
    helpers = (VSCODE / "src" / "helpers.js").read_text(encoding="utf-8")
    runs = [{"run": "demo@5001", "ended": "demo@5001/20261129-101500", "messages": 1779, "next": "demo@5001/20261129-101730"},
            {"run": "status@5001", "ended": "status@5001/20261129-101500", "messages": 1, "next": "status@5001/20261129-101730"},
            {"run": "port-5001-unmatched", "ended": "port-5001-unmatched/20261129-101500", "removed": True,
             "next": "port-5001-unmatched/20261129-101730"},
            {"run": "x@5001", "ended": None, "next": None, "problem": "the session could not be switched; it goes on"}]
    got = _jsc(helpers, f"""(H => [H.resetQuestion("demo@5001", 1779, ["demo@5001"]),
      H.resetQuestion("demo@5001", undefined, ["demo@5001", "status@5001"]),
      H.sessionMoves({{runs: {json.dumps(runs)}}}), H.sessionMoves(null),
      H.sessionSwitchText({{runs: {json.dumps(runs[:3])}}}, "save"), H.sessionSwitchText({{runs: {json.dumps(runs[:1])}}}, "reset"),
      H.sessionSwitchText({{runs: {json.dumps(runs[2:3])}}}, "save"), H.sessionSwitchText({{runs: {json.dumps(runs)}}}, "save")])(module.exports)""")
    one, shared, moves, none, saved, reset, empty, problem = got  # type: ignore[misc]
    assert one == {"message": "Discard this session of demo@5001 (1,779 messages)?", "button": "Move to trash",
                   "detail": "It goes to the trash (the data folder's .trash) and the next session starts. Reception goes on."
                             "\n\nruns: sirr session reset --port 5001 --yes"}
    assert shared["message"] == "Discard this session of demo@5001?"
    assert shared["detail"].startswith("The sessions of udp/5001 end together: demo@5001, status@5001, and its unmatched session. ")
    assert moves == [[r["ended"], r["next"]] for r in runs[:3]] and none == []
    assert saved == "Kept demo@5001, status@5001 (1,780 messages). The next session started"
    assert reset == "Discarded demo@5001 (1,779 messages): moved to the trash. The next session started"
    assert empty == "The session had no messages; it was removed. The next session started"
    assert problem == "the session could not be switched; it goes on"


@pytest.mark.skipif(not JSC.exists(), reason="needs JavaScriptCore's jsc (macOS)")
def test_the_live_tabs_follow_the_next_sessions() -> None:
    # live.js runs in jsc with stubs for `vscode` and the SessionTabs it is given
    script = HELPERS_JS + """
const module = { exports: {} };
const require = name => name === "vscode" ? { window: {}, workspace: {}, commands: {} } : HELPERS;
""" + (VSCODE / "src" / "live.js").read_text(encoding="utf-8") + """
const log = [];
const panel = (name, active, column) => ({ active, viewColumn: column, visible: true,
  dispose() { log.push(["dispose", name]); tabs.delete(name); },
  webview: { postMessage(m) { log.push(["post", name, m.visible]); } } });
const tabs = new Map([["demo@5001/A", { path: "demo@5001/A", panel: panel("demo@5001/A", true, 1), field: "header.seq" }],
                      ["status@5001/A", { path: "status@5001/A", panel: panel("status@5001/A", false, 2), field: null }],
                      ["demo@5002/A", { path: "demo@5002/A", panel: panel("demo@5002/A", false, 1), field: null }]]);
const sessions = { tabs,
  open(path, title, options) { log.push(["open", path, title, options.live, options.column.viewColumn, options.column.preserveFocus]); },
  selectField(path, field) { log.push(["field", path, field]); },
  togetherTabs: { follow(moves) { log.push(["together", [...moves.entries()]]); }, quiet(port, on) { log.push(["quietTogether", port, on]); } } };
const live = module.exports.createLive({}, {}, sessions);
live.quiet(5001, true);
live.follow({ runs: [{ ended: "demo@5001/A", next: "demo@5001/B" }, { ended: "status@5001/A", next: "status@5001/B" },
                     { ended: "port-5001-unmatched/A", next: "port-5001-unmatched/B" }] });
print(JSON.stringify(log));
"""
    assert _run_jsc(script) == [
        ["post", "demo@5001/A", False], ["post", "status@5001/A", False], ["quietTogether", 5001, True],
        # the tab that is not active first (it keeps no focus), the active one last; the selected field goes along
        ["open", "status@5001/B", "status@5001 · live", True, 2, True], ["dispose", "status@5001/A"],
        ["open", "demo@5001/B", "demo@5001 · live", True, 1, False], ["field", "demo@5001/B", "header.seq"],
        ["dispose", "demo@5001/A"],
        ["together", [["demo@5001/A", "demo@5001/B"], ["status@5001/A", "status@5001/B"],
                      ["port-5001-unmatched/A", "port-5001-unmatched/B"]]]]


@pytest.mark.skipif(not JSC.exists(), reason="needs JavaScriptCore's jsc (macOS)")
def test_the_wait_for_the_session_of_a_run() -> None:
    """Up to 30 s (the control API's longest wait for a start), after 3 s only while
    the run's port listens; after 1 s the status bar shows the wait (it ends with the wait)."""
    script = HELPERS_JS + """
const module = { exports: {} };
const progress = [];
const VSCODE_STUB = { window: { withProgress(options, task) { const entry = { title: options.title, location: options.location, ended: false };
  progress.push(entry); task().then(() => { entry.ended = true; }); } }, workspace: {}, commands: {}, ProgressLocation: { Window: 10 } };
const require = name => name === "vscode" ? VSCODE_STUB : HELPERS;
const setTimeout = f => f();  // no real time: each step at once
""" + (VSCODE / "src" / "live.js").read_text(encoding="utf-8") + """
const api = (found, listens) => { const asked = { list: 0, running: 0 };
  return { asked, async get(name) { asked[name] += 1;
    if (name === "running") return { runs: listens ? [{ name: "meter@5005", port: 5005 }] : [] };
    return { sessions: asked.list >= found ? [{ name: "S", running: true }] : [{ name: "R", running: false }] }; } }; };
const out = {};
(async () => {
  const soon = api(8, true); out.soon = [await runningSession(soon, "meter@5005"), soon.asked];
  const ended = api(Infinity, false); out.ended = [await runningSession(ended, "meter@5005"), ended.asked];
  const slow = api(Infinity, true); out.slow = [await runningSession(slow, "port-5005-unmatched"), slow.asked];
  const once = api(Infinity, true); out.once = [await runningSession(once, "meter@5005", 0), once.asked];
  out.progress = progress;
})();
drainMicrotasks();
print(JSON.stringify(out));
"""
    got = _run_jsc(script)
    # found at the 8th look, after the progress began (step 6: 1 s); no look at what listens before 3 s
    assert got["soon"] == ["meter@5005/S", {"list": 8, "running": 0}]
    # not found, the port does not listen: given up at 3 s (16 looks), as before
    assert got["ended"] == [None, {"list": 16, "running": 1}]
    # not found, the port listens: up to 30 s (151 looks), what listens asked after 3 s at each step
    assert got["slow"] == [None, {"list": 151, "running": 135}]
    assert got["once"] == [None, {"list": 1, "running": 0}]
    assert got["progress"] == [{"title": f"SIRR: waiting for the session of {run}\u2026", "location": 10, "ended": True}
                               for run in ("meter@5005", "meter@5005", "port-5005-unmatched")]


@pytest.mark.skipif(not JSC.exists(), reason="needs JavaScriptCore's jsc (macOS)")
def test_the_progress_of_a_start() -> None:
    """A start shows "SIRR: starting udp/N\u2026" as a notification from 1 s on, until the
    answer of /api/start comes (an answer or a refusal); a quick answer shows nothing."""
    script = HELPERS_JS + """
const H = HELPERS, shown = [], timers = { due: [], cleared: [],
  setTimeout(f, ms) { this.due.push([f, ms]); return this.due.length; }, clearTimeout(id) { this.cleared.push(id); } };
const window = { withProgress(options, task) { const entry = { ...options, ended: false };
  shown.push(entry); task().then(() => { entry.ended = true; }); } };
const later = () => { let settle; const promise = new Promise((resolve, reject) => { settle = { resolve, reject }; }); return [promise, settle]; };
const out = { titles: [{ protocols: ["meter", "status"], ports: [5005] }, { ports: [5005, 5006] }, { protocols: ["meter"], port: 5007 },
                       { port: 5008 }, { saved: "lab" }, {}].map(H.startingTitle) };
(async () => {
  // quick: answered before the 1 s timer fires; the timer is cleared, nothing shown
  const [quick, q] = later(); const a = H.progressAfter(window, 15, "SIRR: starting udp/5005\u2026", quick, 1000, timers);
  q.resolve({ runs: ["meter@5005"] }); out.quick = await a; await null; await null; out.afterQuick = [shown.length, timers.due[0][1], [...timers.cleared]];
  // slow: the timer fires first; the progress ends with the answer
  const [slow, s] = later(); const b = H.progressAfter(window, 15, "SIRR: starting udp/5005\u2026", slow, 1000, timers);
  timers.due[1][0](); out.during = shown.map(e => ({ ...e }));
  s.resolve({ runs: ["meter@5005", "status@5005"] }); out.slow = await b;
  // refused after the timer: the refusal goes to the caller, the progress ends
  const [refused, r] = later(); const c = H.progressAfter(window, 15, "SIRR: starting udp/5006\u2026", refused, 1000, timers);
  timers.due[2][0](); r.reject(new Error("cannot tell them apart"));
  try { await c; } catch (error) { out.refused = String(error.message); }
  await null; await null;
  out.shown = shown;
})();
drainMicrotasks();
print(JSON.stringify(out));
"""
    got = _run_jsc(script)
    assert got["titles"] == ["SIRR: starting udp/5005\u2026", "SIRR: starting udp/5005, udp/5006\u2026",
                             "SIRR: starting udp/5007\u2026", "SIRR: starting udp/5008\u2026",
                             "SIRR: starting lab\u2026", "SIRR: starting sirr run\u2026"]
    assert got["quick"] == {"runs": ["meter@5005"]} and got["afterQuick"] == [0, 1000, [1]]
    assert got["during"] == [{"location": 15, "title": "SIRR: starting udp/5005\u2026", "ended": False}]
    assert got["slow"] == {"runs": ["meter@5005", "status@5005"]}
    assert got["refused"] == "cannot tell them apart"
    assert got["shown"] == [{"location": 15, "title": f"SIRR: starting udp/{port}\u2026", "ended": True}
                            for port in (5005, 5006)]


def test_every_start_goes_through_the_one_progress_helper() -> None:
    """The file commands.js posts /api/start in one place only, `starting`, which shows the
    progress notification; \u25b7 Start, the listen dialog, a restart and every other start call it
    through `call` (directly, by `act`, or by the `collect` of a remove)."""
    commands = (VSCODE / "src" / "commands.js").read_text(encoding="utf-8")
    assert commands.count('api.post("start"') == 1
    assert ('return progressAfter(vscode.window, vscode.ProgressLocation.Notification, startingTitle(body), '
            'api.post("start", body));') in commands
    assert 'const answer = await (name === "start" ? starting(body) : api.post(name, body));' in commands
    assert "api.post(name, body)" in commands and commands.count("api.post(") == 2
    # the starts there are: start(), the listen dialog, the port box, the restart
    assert 'await act("start", body)' in commands
    assert commands.count('await call("start", F.listenBody(') == 2
    assert 'await run("start", { protocols: after, ports: [port] })' in commands
    for other in [*(VSCODE / "src").glob("*.js"), VSCODE / "extension.js"]:
        if other.name != "commands.js":
            assert not re.search(r"""(post|call|act)\(\s*["']start["']""", other.read_text(encoding="utf-8")), other.name


# D-41 point 4, D-45 point 1: the events in Go to (g) ------------

_EVENTS = [
    {"n": 1203, "ts": 1, "kind": "change", "field": "status.mode", "from": {"name": "idle", "value": 0}, "to": {"name": "fault", "value": 3}},
    {"n": 1250, "ts": 2, "kind": "change", "field": "status.active", "from": False, "to": True},
    {"n": 1260, "ts": 3, "kind": "change", "field": "status.odd", "from": {"name": None, "value": 7}, "to": 9},
    {"n": 1300, "ts": 4, "kind": "warning", "field": "samples[2].value", "message": "12: above maximum 10", "more": 0},
    {"n": 1301, "ts": 4, "kind": "warning", "field": "samples[0].value", "message": "11: above maximum 10", "more": 2},
    {"n": 1305, "ts": 5, "kind": "gap", "seconds": 14.84},
    {"n": 1400, "ts": 6, "kind": "gap", "seconds": 185.2},
    {"n": 1500, "ts": 7, "kind": "drop", "count": 12, "what": "datagrams"},
    {"n": 1501, "ts": 8, "kind": "drop", "count": 1, "what": "records"}]


@pytest.mark.skipif(not JSC.exists(), reason="needs JavaScriptCore's jsc (macOS)")
def test_the_events_of_go_to() -> None:
    helpers = (VSCODE / "src" / "helpers.js").read_text(encoding="utf-8")
    answer = {"events": _EVENTS, "from": 1000, "to": 1600, "earlier": True, "later": True, "live": False, "first": 3}
    got = _jsc(helpers, f"""(H => {{
      const answer = {json.dumps(answer)}, time = ts => `11:12:0${{ts}}.185`, list = H.eventList(answer, time);
      const rows = sel => H.goToRows(list, sel);
      return {{ labels: rows(1300).rows.map(i => [i.label, i.n, i.more || "", Boolean(i.alwaysShow)]),
               active: [1300, 0, 1203, 1202, Infinity].map(sel => rows(sel).active),
               none: H.goToRows(H.eventList({{ events: [], from: 0, to: 5 }}, time), 5),
               ended: H.goToRows(H.eventList({{ events: [answer.events[0]], from: 0, to: 5 }}, time), 5).rows.map(i => i.label),
               live: H.goToRows(H.eventList({{ events: [], from: 0, to: 5, live: true }}, time), 5).rows.map(i => i.label),
               gaps: [0, 5.04, 59.96, 60, 184.9, 7322].map(H.gapText) }};
    }})(module.exports)""")
    assert got["labels"] == [
        ["Show earlier events…", -1, "earlier", True],
        ["#1,204 · 11:12:01.185 · status.mode idle → fault", 1203, "", False],
        ["#1,251 · 11:12:02.185 · status.active false → true", 1250, "", False],
        ["#1,261 · 11:12:03.185 · status.odd 7 → 9", 1260, "", False],
        ["#1,301 · 11:12:04.185 · ⚠ samples[2].value: 12: above maximum 10", 1300, "", False],
        ["#1,302 · 11:12:04.185 · ⚠ samples[0].value: 11: above maximum 10 +2", 1301, "", False],
        ["#1,306 · 11:12:05.185 · no datagram for 14.8 s", 1305, "", False],
        ["#1,401 · 11:12:06.185 · no datagram for 3 min 5 s", 1400, "", False],
        ["#1,501 · 11:12:07.185 · 12 datagrams dropped", 1500, "", False],
        ["#1,502 · 11:12:08.185 · 1 record dropped (not recorded)", 1501, "", False],
        ["Show later events…", -1, "later", True],
    ]
    # the event at or before the selected message is active; before the first: the first (row 0 is "Show earlier")
    assert got["active"] == [4, 1, 1, 1, 9]
    assert got["none"] == {"rows": [{"label": "No events in this session", "n": -1, "alwaysShow": True,
                                     "description": "no change of an enum or boolean field, no warning, gap or drop"}], "active": -1}
    assert got["ended"] == ["#1,204 · 11:12:01.185 · status.mode idle → fault"]
    assert got["live"] == ["Show later events…"]  # a live session at its end: it grows
    assert got["gaps"] == ["0.0 s", "5.0 s", "60.0 s", "1 min 0 s", "3 min 4 s", "2 h 2 min"]


@pytest.mark.skipif(not JSC.exists(), reason="needs JavaScriptCore's jsc (macOS)")
def test_the_list_of_go_to_grows_at_both_ends() -> None:
    helpers = (VSCODE / "src" / "helpers.js").read_text(encoding="utf-8")
    events = [{"n": n, "ts": n, "kind": "gap", "seconds": 6} for n in range(100, 200)]
    got = _jsc(helpers, f"""(H => {{
      const time = ts => String(ts), all = {json.dumps(events)};
      const window = (from, to, earlier, later) => ({{ events: all.filter(e => e.n >= from && e.n < to), from, to, earlier, later, first: 2 }});
      let list = H.eventList(window(120, 170, true, true), time);
      const kept = [0, 25, 49].map(i => list.items[i]), query = side => H.eventsQuery("d@5005/A", side, list, 150);
      const queries = [H.eventsQuery("d@5005/A", "around", null, 150), H.eventsQuery("d@5005/A", "around", null, Infinity), query("earlier"), query("later")];
      const more = [...[0, 14, 15, 25, 34, 35, 49].map(i => list.items[i]), list.earlierRow, list.laterRow, {{ label: "x" }}].map(i => H.goToMore(list, i));
      list = H.joinEvents(list, window(100, 120, false, true), "earlier", time);
      list = H.joinEvents(list, window(170, 200, false, false), "later", time);
      const view = H.goToRows(list, 155);
      const small = H.eventList(window(120, 124, true, true), time);
      return {{ queries, more, ns: view.rows.map(i => i.n), active: view.active, same: [list.items[20] === kept[0], list.items[45] === kept[1], list.items[69] === kept[2]],
               ends: [list.from, list.to, list.earlier, list.later], edge: [H.goToMore(list, list.items[0]), H.goToMore(list, list.items[99])],
               small: [H.goToMore(small, small.items[0]), H.goToMore(small, small.items[3])] }};
    }})(module.exports)""")
    assert got["queries"] == [
        {"path": "d@5005/A", "before": 100, "after": 100, "at": 150},
        {"path": "d@5005/A", "before": 100, "after": 100},  # no selected message: the end
        {"path": "d@5005/A", "at": 120, "before": 100, "after": 0, "first": 2},
        {"path": "d@5005/A", "at": 170, "before": 0, "after": 100, "first": 2}]
    # within 15 of an end: that end; the rows themselves too; an item that is not in the list: none
    assert got["more"] == ["earlier", "earlier", None, None, None, "later", "later", "earlier", "later", None]
    # the new items before and after, the old ones the same objects; no "Show" rows: no more
    assert got["ns"] == list(range(100, 200)) and got["active"] == 55 and got["same"] == [True, True, True]
    assert got["ends"] == [100, 200, False, False] and got["edge"] == [None, None]
    assert got["small"] == ["earlier", "later"]  # both ends near: the nearer one


def test_go_to_is_one_quick_pick_with_a_list_that_grows() -> None:
    tabs = (VSCODE / "src" / "session.js").read_text(encoding="utf-8")
    go = tabs[tabs.index("  async goTo() {"):tabs.index("  /** p, Show bytes")]
    assert "showInputBox" not in go and "vscode.window.createQuickPick()" in go
    assert 'this.api.get("events", eventsQuery(tab.path, side, list, sel))' in go and "timeOfDay" in go
    # the first window around the selected message; then the next one where the active item is near an end
    assert 'await load("around");' in go and "list = eventList(answer, timeOfDay);" in go
    assert "pick.onDidChangeActive(check);" in go and "goToMore(list, pick.activeItems[0])" in go
    assert "list = joinEvents(list, answer, side, timeOfDay);" in go
    # the active item stays: set again after the items changed
    assert go.index("pick.items = view.rows;") < go.index("if (keep) pick.activeItems = [keep];")
    assert "view.rows.includes(before) ? before : view.rows[view.active]" in go
    # the rows "Show earlier / later events…" load and keep the list open; automatic loads stop after empty ones
    assert "if (item && item.more) { empty = 0; load(item.more); return; }" in go and "empty >= GO_TO_EMPTY" in go
    assert "if (loading || !open" in go  # one request at a time
    # the oldest data files removed meanwhile: the list starts again with the new numbers
    assert "answer.removed > 0 || answer.reset" in go and 'if (again) { load("around"); return; }' in go
    # typed text as before (the page reads it); an event goes to its message, as its number typed
    assert "goToValid(value)" in go and 'this.tell(tab.path, "goto", text)' in go and "`#${item.n + 1}`" in go
    assert "if (text === null) return;" in go  # the note items keep the list open
    assert "pick.onDidHide(() => { open = false; clearTimeout(timer); pick.dispose(); });" in go
    # The status bar item opens the same Go to.
    assert 'this.status.command = "sirr.session.goTo";' in tabs and '"sirr.session.goTo": () => tabs.goTo(),' in tabs


def test_s_and_r_go_to_the_host_only_for_a_live_view() -> None:
    """The shared contract of D-41 point 4: the page posts s and r as keys; the host runs
    sirr.session.save and sirr.session.reset (registered elsewhere) with the tab's
    session, only while the tab is live."""
    tabs = (VSCODE / "src" / "session.js").read_text(encoding="utf-8")
    assert 'const LIVE_KEY_COMMANDS = { s: "sirr.session.save", r: "sirr.session.reset" };' in tabs
    assert "if (LIVE_KEY_COMMANDS[message.key]) { this.liveKey(tab, message.key); return; }" in tabs
    live = tabs[tabs.index("  liveKey(tab, key) {"):]
    live = live[:live.index("\n  }\n")]
    assert live.index("if (!isLive(tab))") < live.index("executeCommand(LIVE_KEY_COMMANDS[key], { session: tab.path })")
    assert "SIRR: s and r work in a live view." in live
    assert '"s"' not in tabs[tabs.index("const KEY_COMMANDS"):tabs.index("};", tabs.index("const KEY_COMMANDS"))]


# the menus of Together, the fields of its columns as one tree, Show bytes ----------

def _together_and_session(expression: str) -> str:
    """media/together.js as `T` and media/session.js's module part as `P` in jsc; prints `expression`."""
    return ("const module = { exports: {} };\n(function () {\n" + (VSCODE / "media" / "together.js").read_text(encoding="utf-8")
            + "\n})();\nconst T = module.exports; module.exports = {};\n(function () {\n"
            + (VSCODE / "media" / "session.js").read_text(encoding="utf-8")
            + "\n})();\nconst P = module.exports;\n" + f"print(JSON.stringify({expression}));")


@pytest.mark.skipif(not JSC.exists(), reason="needs JavaScriptCore's jsc (macOS)")
def test_together_field_context_and_the_tree() -> None:
    got = _run_jsc(_together_and_session("""(() => {
const message = { id: 7, mode: { name: "run", value: 2 }, status: { ok: true, temp: { c: 21.5 } },
                  samples: [{ v: 1 }, { v: 2 }], empty: [], _raw: { x: 1 } };
const other = { id: 8, status: { ok: false }, extra: "x" };
const rows = (f, fold) => T.fieldRows(f, fold).map(r => `${"  ".repeat(r.depth)}${r.branch ? (r.open ? "v " : "> ") : ""}${r.path}=${r.value}`);
const fold = T.togetherFold();
const first = rows(message, fold), firstOther = rows(other, fold);
T.foldToggle(fold, "status", 0); T.foldToggle(fold, "samples[1]", 1);
const toggled = rows(message, fold), toggledOther = rows(other, fold);
T.foldAll(fold, true); const expanded = rows(message, fold), size = fold.toggled.size;
T.foldAll(fold, false); const collapsed = rows(message, fold);
T.foldToggle(fold, "samples", 0); const oneOpen = rows(message, fold);
const M = T.mergeByTime([{ count: 2, ts: [10, 30] }, { count: 2, ts: [10, 20] }]);
return {
  context: T.togetherFieldContext("meter@5005/x", "status.temp.c", "21.5", 4),
  same: T.togetherFieldContext("meter@5005/x", "a.b", "1", 4) === P.menuContext("field", { session: "meter@5005/x", field: "a.b", value: "1", n: 4 }),
  text: [T.fieldText({ name: "run", value: 2 }), T.fieldText("abc"), T.fieldText(1.5), T.fieldText(true), T.fieldText("123456789012345678901")]
    .every((t, i) => t === P.valueText([{ name: "run", value: 2 }, "abc", 1.5, true, "123456789012345678901"][i])),
  first, firstOther, toggled, toggledOther, expanded, size, collapsed, oneOpen,
  rowOf: [T.rowOf(M, 0, 0, 10), T.rowOf(M, 1, 0, 10), T.rowOf(M, 1, 1, 20), T.rowOf(M, 0, 1, 30), T.rowOf(M, 0, 1, 20), T.rowOf(null, 0, 0, 10)],
  part: T.withoutFields({ payload_hex: "0x01", fields: { a: 1 }, partial_fields: null, decode_status: "decoded" }),
};
})()"""))
    assert got["context"] == ('{"webviewSection":"field","session":"meter@5005/x","field":"status.temp.c","value":"21.5","n":4,'
                              '"preventDefaultContextMenuItems":true}')
    assert got["same"] is True and got["text"] is True  # the session tab's shape and its values
    # the first level open (as the session tab), deeper ones folded; an enum is a value, [] a leaf, _raw not shown
    assert got["first"] == ["id=7", "mode=run (2)", "v status=", "  status.ok=true", "  > status.temp=", "v samples=2 items",
                            "  > samples[0]=", "  > samples[1]=", "empty=[]"]
    assert got["firstOther"] == ["id=8", "v status=", "  status.ok=false", "extra=x"]
    # one fold state for all columns: status folds in both; samples[1] opens; a path a column lacks is not in it
    assert got["toggled"] == ["id=7", "mode=run (2)", "> status=", "v samples=2 items", "  > samples[0]=",
                              "  v samples[1]=", "    samples[1].v=2", "empty=[]"]
    assert got["toggledOther"] == ["id=8", "> status=", "extra=x"]
    # Expand all: every node, the clicks forgotten (bounded); Collapse all: every node; then a click opens one
    assert got["expanded"] == ["id=7", "mode=run (2)", "v status=", "  status.ok=true", "  v status.temp=", "    status.temp.c=21.5",
                               "v samples=2 items", "  v samples[0]=", "    samples[0].v=1", "  v samples[1]=", "    samples[1].v=2", "empty=[]"]
    assert got["size"] == 0
    assert got["collapsed"] == ["id=7", "mode=run (2)", "> status=", "> samples=2 items", "empty=[]"]
    assert got["oneOpen"] == ["id=7", "mode=run (2)", "> status=", "v samples=2 items", "  > samples[0]=", "  > samples[1]=", "empty=[]"]
    assert got["rowOf"] == [0, 1, 2, 3, -1, -1]
    assert got["part"] == {"payload_hex": "0x01", "decode_status": "decoded"}


@pytest.mark.skipif(not JSC.exists(), reason="needs JavaScriptCore's jsc (macOS)")
def test_together_cards_look() -> None:
    """D-54: the list a framed panel as the session tab's list, a dot of
    the session's colour before its name; each session a card (panel, 5px corners, 7px apart, no
    lines); the colour only as the dot; the time in a pill, how long before pale."""
    page = (VSCODE / "media" / "together.js").read_text(encoding="utf-8")
    css = (VSCODE / "media" / "together.css").read_text(encoding="utf-8")
    rule = lambda selector: css[css.index(f"\n{selector} {{"):][:css[css.index(f"\n{selector} {{"):].index("}")]  # noqa: E731
    # the list: a thin frame with round corners (session.css .left); no line at its right
    assert "border: 1px solid var(--bd); border-radius: 5px;" in rule(".tleft") and "border-right" not in rule(".tleft")
    # the cards: the message panel's surface, 7px apart, no lines between them, no coloured edge
    assert "gap: 7px;" in rule(".cols") and "gap: 7px;" in rule(".tbody")
    assert "background: var(--panel); border: 1px solid var(--edge); border-radius: 5px;" in rule(".col")
    assert "border-right" not in rule(".col") and "border-left" not in rule(".chead") and "border-bottom" not in rule(".chead")
    # an error or a warning: a tint of the theme's colour inside the card
    assert "color-mix(in srgb, var(--err) 16%, var(--panel))" in css and "color-mix(in srgb, var(--warn) 16%, var(--panel))" in css
    assert "#" not in "".join(line.split("/*")[0] for line in css.splitlines() if "color" in line or "background" in line)  # theme colours only
    # the session's colour: only a dot (list row and card head), never the name's text
    assert 'style="color:${color(COLORS' not in page and "border-color:${color(COLORS" not in page
    assert '<span class="sn"><i class="dot" style="background:${color(COLORS[s.k % COLORS.length])}"></i>${esc(s.name)}</span>' in page
    assert 'const dot = `<i class="dot" style="background:${color(COLORS[s.k % COLORS.length])}"></i>`;' in page
    assert '<div class="chead">${dot}<b>${esc(s.name)}</b></div><div class="note">no message yet at this moment</div>' in page
    assert '<span class="tp">${clock(s.ts[n])}</span>' in page and '<span class="ago" title=' in page
    got = _jsc(page, "[0, -5, 400, 130000, 999999, 1000000, 2400000, 12000000].map(module.exports.beforeText)")
    assert got == ["", "", "0.4 ms before", "130 ms before", "1.0 s before", "1.0 s before", "2.4 s before", "12 s before"]


def test_together_tree_keys_buttons_and_bytes_in_the_sources() -> None:
    page = (VSCODE / "media" / "together.js").read_text(encoding="utf-8")
    src = (VSCODE / "src" / "together.js").read_text(encoding="utf-8")
    tabs = (VSCODE / "src" / "session.js").read_text(encoding="utf-8")
    # the columns draw their tree from the one fold state (kept by path; a click, e, c, the buttons)
    assert page.count("fieldRows(fields, T.fold)") == 1 and "fold: togetherFold()," in page
    assert 'const br = t.closest("[data-branch]");' in page
    assert 'foldToggle(T.fold, br.getAttribute("data-branch") || "", Number(br.getAttribute("data-depth")))' in page
    assert ('else if (act === "expand") { foldAll(T.fold, true); columnsNow(); } '
            'else if (act === "collapse") { foldAll(T.fold, false); columnsNow(); }') in page
    keys = page[page.index('document.addEventListener("keydown"'):page.index('vscode.postMessage({ type: "ready" });')]
    assert 'else if (k === "e") { event.preventDefault(); foldAll(T.fold, true); columnsNow(); }' in keys
    assert 'else if (k === "c") { event.preventDefault(); foldAll(T.fold, false); columnsNow(); }' in keys
    assert 'else if (k === "p") {' in keys and '{ type: "showBytes", session: T.sessions[M.session[i]].path, n: M.number[i] }' in keys
    # the buttons of the session tab's MESSAGE header, its icons (one helper), where the columns start
    assert 'const { logLookTimes, uiIconInline } = require("./session");' in src
    assert ('<button class="ib" data-a="expand" title="Expand all (e)" aria-label="Expand all (e)">${uiIconInline("expand-all")}</button>'
            '<button class="ib" data-a="collapse" title="Collapse all (c)" aria-label="Collapse all (c)">${uiIconInline("collapse-all")}</button>') in src
    assert src.index('data-a="expand"') < src.index('<div class="cols" id="cols">')
    assert "uiIconInline };" in tabs
    # Show bytes: the same host functions as the session tab (the Bytes view's set and reveal, the
    # bytes document before 1.106), only while the view is shown and the tab is the active one
    assert "view.set({ path: String(m.path), n: Number(m.n), record: m.record })" in src and "this.bytesTold.get(panel)" in src
    assert "await view.reveal(() => {" in src and "await this.sessions.bytesDocument({ path: String(ctx.session) }, Number(ctx.n));" in src
    assert "const on = wanted && panel.active;" in src and 'panel.webview.postMessage({ type: "bytesWanted", on });' in src
    assert "if (this.togetherTabs) this.togetherTabs.tellBytes();" in tabs
    assert "if (together) return tabs.togetherTabs.showBytes(together, ctx);" in tabs
    assert 'if (m.type === "bytesWanted") { T.bytesWanted = Boolean(m.on); T.bytesSent = ""; sendBytes(); return; }' in page
    assert 'vscode.postMessage({ type: "message", path: s.path, n, record: withoutFields(answer.record) });' in page
    # Copy message as JSON from Together: the menu's session, its tab need not be open
    copy = tabs[tabs.index("  async copyJson(ctx) {"):tabs.index("  async copyPoint(ctx) {")]
    assert "tabOf" not in copy and "const path = ctx && ctx.session ? String(ctx.session) : current && current.path;" in copy
    assert 'this.api.getText("message", { path, n: ctx.n })' in copy
    # Open in its session tab from a field: that field is selected there too
    opened = tabs[tabs.index('"sirr.openInSessionTab": ctx => {'):]
    opened = opened[:opened.index("\n    },")]
    assert opened.index("tabs.open(String(ctx.session), undefined, { select: ctx.n });") < opened.index(
        "if (ctx.field) tabs.selectField(String(ctx.session), String(ctx.field));")


# Stop, replay, a changed rules file, words, the keys guide -------

def _without_comments(source: str) -> str:
    """JavaScript without its comments (strings, template literals and regex literals kept); the
    comments of the CSS and scripts inside a page's template literal go too."""
    out, i, n, stack, last = [], 0, len(source), [], ""
    while i < n:
        c = source[i]
        if source.startswith("//", i):
            j = source.find("\n", i)
            i = n if j < 0 else j
            continue
        if source.startswith("/*", i):
            j = source.find("*/", i + 2)
            i = n if j < 0 else j + 2
            continue
        if c in "\"'":
            j = i + 1
            while j < n and source[j] != c:
                j += 2 if source[j] == "\\" else 1
            out.append(source[i:j + 1]); i = j + 1; last = c
            continue
        if c == "`" or (c == "}" and stack and stack[-1] == 0):
            if c == "}":
                stack.pop()
            j = i + 1
            while j < n and source[j] != "`" and not source.startswith("${", j):
                j += 2 if source[j] == "\\" else 1
            expression = source.startswith("${", j)
            out.append(source[i:j + (2 if expression else 1)])
            if expression:
                stack.append(0)
            i = j + (2 if expression else 1); last = "`"
            continue
        if c == "/" and (last == "" or last in "(,=:[!&|?{};+-*%<>~^"):
            j, klass = i + 1, False
            while j < n and source[j] != "\n":
                if source[j] == "\\":
                    j += 2
                    continue
                if source[j] == "[":
                    klass = True
                elif source[j] == "]":
                    klass = False
                elif source[j] == "/" and not klass:
                    break
                j += 1
            out.append(source[i:j + 1]); i = j + 1; last = "/"
            continue
        if stack and c in "{}":
            stack[-1] += 1 if c == "{" else -1
        out.append(c)
        if not c.isspace():
            last = c
        i += 1
    text = "".join(out)
    text = re.sub(r"/\*.*?\*/", "", text, flags=re.S)  # the comments of a page's CSS and script
    return re.sub(r"(?<![:\"'\\])//[^\n]*", "", text)


def test_no_decision_or_milestone_number_in_what_the_user_reads() -> None:
    """The words of the UI carry no "(D-20)", "Milestone 76" and the like: the manifest's titles
    and descriptions, every string of the extension's code (its comments keep them)."""
    number = re.compile(r"\bD-\d+|\bMilestone \d+")

    def strings(node: object) -> list[str]:
        if isinstance(node, str):
            return [node]
        if isinstance(node, dict):
            return [s for value in node.values() for s in strings(value)]
        if isinstance(node, list):
            return [s for value in node for s in strings(value)]
        return []
    assert [s for s in strings(_manifest()["contributes"]) if number.search(s)] == []
    for path in [VSCODE / "extension.js", *sorted((VSCODE / "src").rglob("*.js")), *sorted((VSCODE / "media").glob("*.js"))]:
        code = _without_comments(path.read_text(encoding="utf-8"))
        assert number.findall(code) == [], path.name
    # the guard of the guard: a number in a string is found, one in a comment is not
    assert number.findall(_without_comments('const a = "x (D-20)"; // D-21\n/* Milestone 9 */ const b = `y ${"Milestone 4"}`;')) == ["D-20", "Milestone 4"]


@pytest.mark.skipif(not JSC.exists(), reason="needs JavaScriptCore's jsc (macOS)")
def test_the_dialog_notes_in_plain_words() -> None:
    got = _jsc(FORMS.read_text(encoding="utf-8"), """(F => {
      const d = kind => ({ kind, name: "lab", names: ["lab"], what: "meter --port 5007", file: "/in/telemetry.hexpat", protocol: "meter", rules: ["meter"], from: "meter" });
      return { pages: ["addProtocol", "copyProtocol", "newRules"].map(k => F.nameForm(d(k), "n")),
               notes: ["addProtocol", "copyProtocol"].map(k => F.nameNote(d(k))),
               add: F.nameCommand(d("addProtocol")), rules: F.nameCommand(d("newRules")) }; })(module.exports)""")
    for page in got["pages"]:
        page = re.sub(r"/\*.*?\*/", "", page, flags=re.S)  # the page's CSS comments are no text of the UI
        assert "(D-" not in page and "saved/NAME" not in page and "protocols/" not in page
    assert got["notes"] == ["SIRR makes the parser and a rules file for lab. Nothing listens yet.", ""]
    assert got["add"] == "runs: sirr protocol add /in/telemetry.hexpat --name lab"
    assert got["rules"] == "runs: sirr rules copy meter lab → lab.rules.ini; --rules lab selects it"
    commands = (VSCODE / "src" / "commands.js").read_text(encoding="utf-8")
    assert "return { cmd: F.esc(F.nameCommand(d)), note: F.esc(F.nameNote(d)) };" in commands  # the note follows the name


@pytest.mark.skipif(not JSC.exists(), reason="needs JavaScriptCore's jsc (macOS)")
def test_stop_replay_and_add_texts() -> None:
    helpers = (VSCODE / "src" / "helpers.js").read_text(encoding="utf-8")
    got = _jsc(helpers, """(H => {
      const nothing = { asked: [], stopped: [], message: "nothing to stop" };
      const now = new Date(2026, 11, 1, 12, 0);
      const replay = { kind: "replay", pid: 41, command: "sirr replay …", session: "demo_with_rule@5005/20261201-065600", first: 1, until: 1139,
                       host: "127.0.0.1", port: 5005 };
      return {
        stop: [H.stopNothingText(nothing, { saved: "lab" }), H.stopNothingText(nothing, { port: 5005 }), H.stopNothingText(nothing, { all: true }),
               H.stopNothingText({ asked: ["meter@5005"], stopped: ["meter@5005"] }, { saved: "lab" }), H.stopNothingText(null, { saved: "lab" }),
               H.stopNothingText({ stopped: [] }, { saved: "lab" })],
        added: H.addedText("telemetry_message"),
        labels: [H.replayLabel(replay, now), H.replayLabel({ ...replay, host: "203.0.113.7", session: "/data/recordings/meter@5006/20261201-065600" }, now),
                 H.replayLabel({ kind: "replay", pid: 2 }, now)],
      }; })(module.exports)""")
    assert got["stop"] == ["SIRR: no port of the saved run lab listens now: nothing was stopped.",
                           "SIRR: udp/5005 does not listen now: nothing was stopped.",
                           "SIRR: nothing listens on this computer: nothing was stopped.", None, None, None]
    assert got["added"] == "SIRR: telemetry_message is ready."
    assert got["labels"] == ["replay demo_with_rule@5005 · Dec 1 06:56 · #1–#1139 → udp/5005",
                             "replay meter@5006 · Dec 1 06:56 · #1–#1139 → 203.0.113.7:5005", "replay a session"]
    commands = (VSCODE / "src" / "commands.js").read_text(encoding="utf-8")
    # every stop that can find nothing says so (a single ■ of a port, Stop of a saved run, Stop every run)
    for needle in ("stopNothingText(await act(\"stop\", { saved: item.data.name }), { saved: item.data.name })",
                   "stopNothingText(await act(\"stop\", { all: true }), { all: true })",
                   "answers.map((answer, i) => stopNothingText(answer, { port: ports[i] }))"):
        assert needle in commands, needle
    # Add a protocol: an ordinary message, not awaited, with the next step as its one button
    added = commands[commands.index("  async function afterAdd(answer) {"):commands.index("  // D-36, Build protocol")]
    assert "vscode.window.showInformationMessage(addedText(answer.name), listen).then(" in added
    assert "await vscode.window.showInformationMessage(addedText" not in added and "if (choice === listen) portInput(answer.name, null)" in added
    assert "withProgress" not in added and "modal" not in added
    # the replay: /api/replay (through call, as every action), its end from the look Send shares;
    # a server without the action: the CLI as before
    replay = commands[commands.index("  async function replay(sessionPath, from = 0) {"):commands.index("  /** The rules file a session uses")]
    assert 'await call("replay", { path: sessionPath, first: Number(first.slice(1)), until: Number(until.slice(1)) })' in replay
    assert "if (!/unknown action/i.test(errorText(error)))" in replay
    assert replay.index('await call("replay"') < replay.index("runCli(replayArgs(await folderOf(sessionPath), range))")
    assert "`SIRR: replayed ${sessionPath} ${first}–${until}.`" in replay and "whenSendEnds(started.pid," in replay
    assert "Listen with ${protocol}, then replay`, \"Replay anyway\"" in replay  # the question stays
    assert "if (ending.has(stop.pid)) ending.get(stop.pid).stopped = true;" in commands
    watch = (VSCODE / "src" / "sendsWatch.js").read_text(encoding="utf-8")
    assert "return () => { this.listeners = this.listeners.filter(other => other !== listener); };" in watch


@pytest.mark.skipif(not JSC.exists(), reason="needs JavaScriptCore's jsc (macOS)")
def test_a_replay_is_a_row_of_send_as_a_send_in_a_process() -> None:
    helpers = (VSCODE / "src" / "helpers.js").read_text(encoding="utf-8")
    got = _jsc(helpers, """(H => {
      const now = new Date(2026, 11, 1, 12, 0);
      const files = [{ name: "127-0-0-1-5005", kind: "send", lines: [{ line: 1, args: ["demo", "--port", "5005"], command: "sirr send demo --port 5005" }] }];
      const sends = [{ kind: "send", pid: 7, command: "sirr send meter --port 6000" },
                     { kind: "replay", pid: 9, command: "sirr replay /d/demo@5005/20261201-065600 --from '#1' --until '#40'",
                       session: "demo@5005/20261201-065600", first: 1, until: 40, host: "127.0.0.1", port: 5005, sent: 12, rate: 10 }];
      const rows = H.sendTree(files, sends, [], [], now);
      const group = rows.find(r => r.label === "not saved");
      const shape = r => [r.label, r.description, r.context, r.icon, r.data.stop];
      return { target: rows[0].context, lines: rows[0].children.map(r => r.context), group: group.children.map(shape), tip: group.tooltip,
               alone: H.sendTree([], [sends[1]], [], [], now).map(r => r.children.map(shape)) };
    })(module.exports)""")
    assert got["target"] == "send-target" and got["lines"] == ["send-line"]  # a replay to its port is no line of the target
    assert got["group"] == [["sirr send meter --port 6000", "sending", "sending", "sirr-sending", [{"pid": 7}]],
                            ["replay demo@5005 · Dec 1 06:56 · #1–#40 → udp/5005", "10.0/s", "sending", "sirr-sending", [{"pid": 9}]]]
    assert got["tip"].endswith("a send in a process or a replay")
    assert got["alone"] == [[["replay demo@5005 · Dec 1 06:56 · #1–#40 → udp/5005", "10.0/s", "sending", "sirr-sending", [{"pid": 9}]]]]


@pytest.mark.skipif(not JSC.exists(), reason="needs JavaScriptCore's jsc (macOS)")
def test_monitor_and_the_status_bar_name_the_same_saved_run() -> None:
    """The server places every run (run.saved with saved_how; the status bar and Stop use it too):
    Monitor shows a listening run under that line only, and a run with saved null under no line.
    An older server (a run with saved but no saved_how): run.saved when it has one, else every
    line that names the run, as before."""
    helpers = (VSCODE / "src" / "helpers.js").read_text(encoding="utf-8")
    got = _jsc(helpers, """(H => {
      const file = (name, args) => ({ name, kind: "run", lines: [{ line: 1, args, command: `sirr run ${args.join(" ")}` }] });
      const saved = [file("lab", ["meter", "--port", "5005"]), file("bench", ["meter", "status", "--port", "5005"]), file("far", ["meter", "--port", "5007"])];
      const run = (name, port, extra) => ({ name, protocol: "meter", port, pid: 3, command: `sirr run meter --port ${port}`,
                                            start: "2026-12-01T03:56:53+00:00", saved: null, ...extra });
      const state = tree => tree.children.filter(r => r.data && r.data.kind === "run").map(r => [r.label, r.children[0].description]);
      const groups = tree => tree.children.map(r => r.label);
      const matched = [run("meter@5005", 5005, { saved: { file: "bench.run", line: 1 }, saved_how: "matched" })];
      const none = [run("meter@5005", 5005), run("meter@5007", 5007)];
      const older = [run("meter@5005", 5005, { saved: { file: "lab.run", line: 1 } }), run("meter@5007", 5007)];
      const notSaved = H.portsTree([run("meter@5009", 5009)], []);
      return { matched: [state(H.portsTree(matched, saved)), H.listeningText(matched)],
               none: [state(H.portsTree(none, saved)), groups(H.portsTree(none, saved)), H.listeningText(none)],
               older: state(H.portsTree(older, saved)),
               elsewhere: groups(H.portsTree([run("meter@5005", 5005, { saved: { file: "gone.run", line: 4 }, saved_how: "started" })], saved)),
               tip: notSaved.children[0].children[0].tooltip, local: H.sessionDate("2026-12-01T03:56:53+00:00") };
    })(module.exports)""")
    assert got["matched"] == [[["lab", "meter"], ["bench", "meter, status · listening"], ["far", "meter"]], "bench: 5005"]
    assert got["none"] == [[["lab", "meter"], ["bench", "meter, status"], ["far", "meter"]], ["lab", "bench", "far", "not saved"],
                           "not saved: 5005, 5007"]
    assert got["older"] == [["lab", "meter · listening"], ["bench", "meter, status"], ["far", "meter · listening"]]
    assert got["elsewhere"] == ["lab", "bench", "far", "not saved"]
    assert f"since {got['local']}\n" in got["tip"] and "2026-12-01T" not in got["tip"]  # the UI's own date form, local time


@pytest.mark.skipif(not JSC.exists(), reason="needs JavaScriptCore's jsc (macOS)")
def test_a_rule_newer_than_the_session_is_not_checked() -> None:
    script = ("const module = { exports: {} };\n" + HELPERS_JS + "const require = name => name.endsWith('helpers') ? HELPERS : {};\n"
              + (VSCODE / "src" / "language.js").read_text(encoding="utf-8") + """
const L = module.exports, fields = [{ field: "status.mode", when: null, count: 3 }, { field: "samples[*].value", when: null, count: 0 }];
const unchecked = [{ field: "samples[*].value", when: "samples[*].kind == voltage" }, { field: "power.volts", when: null }];
const t = "demo@5005 · Dec 1 06:56";
print(JSON.stringify([L.sectionLens(fields, unchecked, "status.mode", null, t), L.sectionLens(fields, unchecked, "samples[0].value", null, t),
  L.sectionLens(fields, unchecked, "samples[*].value", "samples[*].kind == voltage", t), L.sectionLens(fields, unchecked, "power.volts", null, t),
  L.sectionLens(fields, undefined, "power.volts", null, t)]));
""")
    assert _run_jsc(script) == [
        {"title": "3 warnings in demo@5005 · Dec 1 06:56", "count": 3}, {"title": "no warnings in demo@5005 · Dec 1 06:56", "count": 0},
        {"title": "not checked in demo@5005 · Dec 1 06:56: the rule is newer than this session", "count": 0},
        {"title": "not checked in demo@5005 · Dec 1 06:56: the rule is newer than this session", "count": 0},
        {"title": "no warnings in demo@5005 · Dec 1 06:56", "count": 0}]  # an older server: as before
    language = (VSCODE / "src" / "language.js").read_text(encoding="utf-8")
    assert "unchecked: hits.unchecked || []" in language
    assert "sectionLens(latest.fields, latest.unchecked, head.path, when, latest.title)" in language


@pytest.mark.skipif(not JSC.exists(), reason="needs JavaScriptCore's jsc (macOS)")
def test_the_bar_of_a_session_without_not_saved_and_with_the_rules_chip() -> None:
    """A session still recorded whose rules file changed: one short chip among the chips, in the
    warning colour, "rules changed · restart the port"; its tooltip says it whole (rules_problem
    first). The long notice of the header line is gone."""
    script = ("const module = { exports: {} };\n" + (VSCODE / "media" / "session.js").read_text(encoding="utf-8") + """
const m = module.exports;
print(JSON.stringify([m.rulesNotice(true, true, ""), m.rulesNotice(true, true, "bad <line> 3"), m.rulesNotice(false, true, ""),
                      m.rulesNotice(true, false, ""), m.rulesNotice(true, undefined, "")]));
""")
    live, problem, ended, same, unknown = _run_jsc(script)
    sentence = "The rules file changed. This session keeps the rules it started with. Stop and start the port to use the new rules."
    assert live == f'<span class="chip warnchip" title="{sentence}">rules changed · restart the port</span>'
    assert problem == f'<span class="chip warnchip" title="bad &lt;line&gt; 3\n{sentence}">rules changed · restart the port</span>'
    assert ended == same == unknown == ""  # an ended session, an unchanged file, a server that does not say
    page = (VSCODE / "media" / "session.js").read_text(encoding="utf-8")
    bar = page[page.index("  function drawBar() {"):page.index("  function drawLive() {")]
    assert '"not saved"' not in bar and "not saved" not in bar and "this session keeps" not in bar
    assert '${origin ? `<span class="mut">${esc(origin)}</span>` : ""}' in bar
    # with the other chips, before Warnings
    assert '${rulesNotice(S.running, S.rulesChanged, S.rulesProblem)}<button class="chip" data-a="kind" data-v="1"' in bar
    assert 'if ("rules_changed" in summary) rulesTake(summary);' in page and 'call("session", { path: S.path })' in page
    css = (VSCODE / "media" / "session.css").read_text(encoding="utf-8")
    assert ".chip.warnchip { border-color: var(--warn); color: var(--warn); cursor: default; }" in css and "warnnote" not in css


@pytest.mark.skipif(not JSC.exists(), reason="needs JavaScriptCore's jsc (macOS)")
def test_the_rule_hits_line_in_the_tab_and_the_rule_hits_view() -> None:
    """The tab keeps one line of the rule hits (the rule broken most, +N more, the warnings of
    all; a link to the Rule hits view); the view of SIRR Details lists them as the tab did."""
    hits = [{"id": "samples[1].value · 11: above maximum 10", "field": "samples[1].value", "message": "11: above maximum 10", "count": 800},
            {"id": "status.mode · unexpected", "field": "status.mode", "message": "unexpected", "count": 40},
            {"id": "v · low", "field": "v", "message": "low", "count": 8}]
    script = ("const module = { exports: {} };\n" + (VSCODE / "media" / "session.js").read_text(encoding="utf-8")
              + f"\nconst m = module.exports, hits = {json.dumps(hits)};\n" + """
print(JSON.stringify([m.hitsLine(hits, {rules: 3, more: 0, other: 0}, false), m.hitsLine(hits.slice(0, 1), {rules: 1}, false),
                      m.hitsLine(hits.slice(0, 1), {rules: 5, more: 12}, false), m.hitsLine([], {rules: 0}, false),
                      m.hitsLine([], {rules: 0}, true), m.hitsLine(undefined, undefined, false)]));
""")
    several, one, unlisted, none, no_rules, nothing = _run_jsc(script)
    assert several == {"link": True, "text": "⚠ samples[1].value · +2 more ›", "total": 848,
                       "tip": "3 rules broken, 848 warnings. Click: the list in SIRR Details (Rule hits)."}
    assert one == {"link": True, "text": "⚠ samples[1].value ›", "total": 800,
                   "tip": "1 rule broken, 800 warnings. Click: the list in SIRR Details (Rule hits)."}
    assert unlisted["text"] == "⚠ samples[1].value · +4 more ›" and unlisted["total"] == 812
    assert none == {"link": False, "text": "No rule was broken.", "total": 0, "tip": ""}
    assert no_rules["text"] == "No rules were active." and nothing["text"] == "No rule was broken."
    helpers = (VSCODE / "src" / "helpers.js").read_text(encoding="utf-8")
    state = {"path": "demo@5005/20261201-065600", "hits": hits, "info": {"rules": 5, "more": 12, "other": 0},
             "rule": "status.mode · unexpected", "noRules": False}
    got = _jsc(helpers, f"""(H => {{
      const shape = rows => rows.map(r => [r.label, r.description, r.icon, r.hit, r.context]);
      const s = {json.dumps(state)};
      return [shape(H.ruleHitsRows(s)), H.ruleHitsRows(s)[0].tooltip, H.ruleHitsRows(s)[1].tooltip, shape(H.ruleHitsRows(null)),
              shape(H.ruleHitsRows({{ ...s, hits: [], info: {{ rules: 0 }} }})), shape(H.ruleHitsRows({{ ...s, hits: [], info: {{ rules: 0 }}, noRules: true }}))];
    }})(module.exports)""")
    rows, tip, marked_tip, no_tab, none_rows, no_rules_rows = got
    assert rows == [
        # the count first: the view is narrow and cuts the end of a long label off
        ["800 · samples[1].value · 11: above maximum 10", "", "warning", "samples[1].value · 11: above maximum 10", "rule-hit"],
        ["40 · status.mode · unexpected", "only these in the tab", "eye", "status.mode · unexpected", "rule-hit"],  # the rule that filters
        ["8 · v · low", "", "warning", "v · low", "rule-hit"],
        ["2 more rules with 12 hits are not listed. The Anomalies filter shows their messages.", "", None, None, ""]]
    assert tip == "samples[1].value · 11: above maximum 10: 800 hits\nClick: only these messages in the session tab"
    assert marked_tip.endswith("Click: all messages again in the session tab")
    assert no_tab == [["No session tab is active", "", None, None, ""]]
    assert none_rows == [["No rule was broken.", "", None, None, ""]] and no_rules_rows == [["No rules were active.", "", None, None, ""]]
    # the page: the line (a link: a button, so Enter works when it has the focus), the list to the extension, a rule from the view
    page = (VSCODE / "media" / "session.js").read_text(encoding="utf-8")
    assert '<button class="hitline" data-a="ruleHits" title="${esc(line.tip)}">' in page and 'data-hit=' not in page
    assert 'post({ type: "hits", path: S.path, hits: S.hits, info: { rules: info.rules, more: info.more, other: info.other }, rule, noRules });' in page
    assert 'else if (act === "ruleHits") post({ type: "ruleHits" });' in page
    assert 'else if (name === "hit") { const id = String(arg || "");' in page
    tab = (VSCODE / "src" / "session.js").read_text(encoding="utf-8")
    assert 'id="hitsTitle"' not in tab and '<div class="hits" id="hits"></div>' in tab
    assert 'if (message.type === "hits") { tab.hits = message;' in tab
    assert "await this.ruleHits.reveal(() => tab.panel.reveal(tab.panel.viewColumn, false));" in tab
    assert "this.ruleHits.show(tab && tab.hits ? tab.hits : null);" in tab  # the view follows the active tab
    filter = tab[tab.index('"sirr.ruleHits.filter": (path, id) => {'):]
    filter = filter[:filter.index("\n    },")]
    assert 'tabs.tell(path, "hit", id);' in filter
    assert filter.index('tabs.tell(path, "hit", id);') < filter.index("tab.panel.reveal(tab.panel.viewColumn, false);")  # the focus back to the tab
    assert 'item.command = { command: "sirr.ruleHits.filter", title: "Show only its messages", arguments: [path, row.hit] };' in tab
    assert "Object.assign(item, { session: path, field: row.field, message: row.message });" in tab  # its menu: Open the rule
    extension = (VSCODE / "extension.js").read_text(encoding="utf-8")
    assert "ruleHits.viewId = `sirr.ruleHits${suffix}`;" in extension
    css = (VSCODE / "media" / "session.css").read_text(encoding="utf-8")
    assert "color: var(--vscode-textLink-foreground);" in css and ".hit {" not in css
    assert ".right { background: transparent; display: grid; grid-template-rows: auto auto minmax(0, 1fr);" in css  # the message gets the height
    manifest = _manifest()["contributes"]
    palette = {m["command"]: m["when"] for m in manifest["menus"]["commandPalette"]}
    assert palette["sirr.ruleHits.filter"] == "false"
    assert not any(m.get("webviewSection") == "hit" or "'hit'" in m["when"] for m in manifest["menus"]["webview/context"])


def _keys_md() -> dict[str, set[str]]:
    """The keys docs/KEYS.md marks for each tool, by base (without Shift+, a letter in lower case)."""
    base = lambda key: (lambda k: k.lower() if len(k) == 1 else k)(key.removeprefix("Shift+"))  # noqa: E731
    lines = [line for line in (VSCODE.parent / "docs" / "KEYS.md").read_text(encoding="utf-8").splitlines() if line.startswith("|")]
    header = [cell.strip() for cell in lines[0].strip("|").split("|")]
    marked: dict[str, set[str]] = {tool: set() for tool in header[2:]}
    for line in lines[2:]:
        cells = [cell.strip() for cell in line.strip().strip("|").split("|")]
        first = re.sub(r"`(\d)`–`(\d)`", lambda m: " ".join(f"`{n}`" for n in range(int(m[1]), int(m[2]) + 1)), cells[0])
        for tool, cell in zip(header[2:], cells[2:], strict=True):
            if cell.startswith("✓"):
                marked[tool] |= {base(name) for name in re.findall(r"`([^`]+)`", first)}
    return marked


@pytest.mark.skipif(not JSC.exists(), reason="needs JavaScriptCore's jsc (macOS)")
def test_the_keys_guide_has_the_keys_of_docs_keys_md() -> None:
    """The one table of the keys guide (media/look.js TAB_KEYS) has exactly the keys docs/KEYS.md
    marks for the session tab and for Together; one row for each key, in a group of what the user
    wants to do."""
    got = _jsc((VSCODE / "media" / "look.js").read_text(encoding="utf-8"), """(K => ({
      rows: K.TAB_KEYS.map(r => [r.key, r.group, Boolean(r.session), Boolean(r.together)]),
      session: K.tabKeys("session"), together: K.tabKeys("together"), groups: K.KEY_GROUPS,
      html: K.keysGuideHtml("together") }))(module.exports)""")
    base = lambda key: (lambda k: k.lower() if len(k) == 1 else k)(key.removeprefix("Shift+"))  # noqa: E731
    marked = _keys_md()
    assert {base(k["key"]) for g in got["session"] for k in g["keys"]} == marked["VS Code session tab"]
    assert {base(k["key"]) for g in got["together"] for k in g["keys"]} == marked["VS Code Together"]
    keys = [row[0] for row in got["rows"]]
    assert len(keys) == len(set(keys)) and all(" " not in key for key in keys)  # one row for each key
    assert got["groups"] == ["Move in the list", "Find anomalies", "Look at a field", "The session", "Other views"]
    assert [g["group"] for g in got["together"]] == ["Move in the list", "Find anomalies", "Look at a field", "Other views"]
    session = {k["key"]: k["what"] for g in got["session"] for k in g["keys"]}
    assert session["s"].startswith("New session: keep this one, start the next") and session["t"].startswith("Together")
    assert session["?"] == "this guide (? or Esc closes it)"
    assert "<kbd>?</kbd>" in got["html"] and "Keys of Together" in got["html"] and "<h3>Find anomalies</h3>" in got["html"]
    # ? in both pages (the guide closes first: ? and Esc), and from the Command Palette
    for name, tab in (("session.js", "session"), ("together.js", "together")):
        page = (VSCODE / "media" / name).read_text(encoding="utf-8")
        keydown = page[page.index('document.addEventListener("keydown"'):]
        assert keydown.index("if (keysKey(event)) return;") < keydown.index('=== "ArrowDown"')
        assert f'else if (k === "?") {{' in keydown and f'keysToggle("{tab}"); }}' in keydown
    assert 'if (name === "keys") { keysToggle("session"); return; }' in (VSCODE / "media" / "session.js").read_text(encoding="utf-8")
    assert 'if (m.type === "keys") { keysToggle("together"); return; }' in (VSCODE / "media" / "together.js").read_text(encoding="utf-8")
    commands = (VSCODE / "src" / "commands.js").read_text(encoding="utf-8")
    assert 'if (tab) { sessions.tell(tab.path, "keys"); return; }' in commands
    assert 'if (together) { together.webview.postMessage({ type: "keys" }); return; }' in commands
    assert 'const { tabKeys } = require("../media/look.js");' in commands
    titles = {row["command"]: row for row in _manifest()["contributes"]["commands"]}
    assert titles["sirr.showKeys"] == {"command": "sirr.showKeys", "title": "SIRR: Show the keys"}
    readme = (VSCODE / "README.md").read_text(encoding="utf-8")
    assert "`?` shows the list of the keys of the tab" in readme and "**SIRR: Show the keys**" in readme


@pytest.mark.skipif(not JSC.exists(), reason="needs JavaScriptCore's jsc (macOS)")
def test_save_as_a_saved_run_asks_in_a_quick_pick() -> None:
    """Save as a saved run…: one question in VS Code's box at the top (no form in a tab): the
    saved runs with their ports, a typed new name as "NAME · new saved run", a bad name said;
    each item's detail is the command Enter runs."""
    got = _jsc(FORMS.read_text(encoding="utf-8"), """(F => {
      const files = [{ name: "lab", lines: [{ args: ["meter", "--port", "5005,5006"] }, { args: ["demo", "--port", "5001"] }] },
                     { name: "bench", lines: [{ args: ["--port", "5009"] }] }, { name: "x", lines: [], problem: "bad line 3" }];
      const shape = items => items.map(i => [i.label, i.description, i.detail || null, i.name, Boolean(i.alwaysShow)]);
      return { empty: shape(F.savePickItems(files, "", "demo --port 5007")), known: shape(F.savePickItems(files, " lab ", "demo --port 5007")).length,
               fresh: shape(F.savePickItems(files, "night shift", "demo --port 5007"))[0], bad: shape(F.savePickItems(files, "-x", "w"))[0],
               kinds: ["saveRun", "saveSend"].map(k => F.nameTitle({ kind: k })) }; })(module.exports)""")
    assert got["empty"] == [["lab", "3 ports", "Enter runs: sirr saved add lab run demo --port 5007", "lab", False],
                            ["bench", "1 port", "Enter runs: sirr saved add bench run demo --port 5007", "bench", False],
                            ["x", "bad line 3", "Enter runs: sirr saved add x run demo --port 5007", "x", False]]
    assert got["known"] == 3  # an existing name: no new item
    assert got["fresh"] == ["night-shift · new saved run", "", "Enter runs: sirr saved add night-shift run demo --port 5007", "night-shift", True]
    assert got["bad"] == ["-x", "not a name: letters, digits, - and _ only, starting with a letter or digit", None, None, True]
    assert got["kinds"] == ["Name", "Name"]  # the forms of the saves are gone
    commands = (VSCODE / "src" / "commands.js").read_text(encoding="utf-8")
    save = commands[commands.index('"sirr.saveRun": async item => {'):commands.index('"sirr.addLine": async item => {')]
    assert "vscode.window.createQuickPick()" in save and "nameDialog" not in save
    assert "pick.title = `Save udp/${ports.join(\", \")} as a saved run`;" in save
    assert 'await act("saved-add", { name: chosen.name, kind: "run", args: words });' in save
    assert "if (!chosen || !chosen.name || pick.busy) return;" in save  # a bad name: Enter does nothing
    harness = (VSCODE / "test-harness" / "harness.js").read_text(encoding="utf-8")
    assert "saveRun" not in harness and "saveSend" not in harness
    forms = FORMS.read_text(encoding="utf-8")
    assert '"saveRun"' not in forms and '"saveSend"' not in forms


def test_the_keys_guide_is_a_narrow_list_on_the_right() -> None:
    css = (VSCODE / "media" / "session.css").read_text(encoding="utf-8")
    rule = css[css.index(".keys {"):css.index("}", css.index(".keys {"))]
    for needle in ("position: fixed; top: 0; right: 0; bottom: 0; width: 300px;", "overflow-y: auto;", "border-left: 1px solid",
                   "var(--vscode-sideBar-background"):
        assert needle in rule, needle
    assert "@media (max-width: 600px) { .keys { width: 100%; border-left: 0; } }" in css
    look = (VSCODE / "media" / "look.js").read_text(encoding="utf-8")
    toggle = look[look.index("function keysToggle(tab) {"):look.index("function keysKey(event) {")]
    assert ".focus(" not in toggle and "addEventListener" not in toggle  # it takes no focus; the page's keys keep working


# Monitor: a "not saved" port keeps its row after it stops; + adds protocols ------

@pytest.mark.skipif(not JSC.exists(), reason="needs JavaScriptCore's jsc (macOS)")
def test_a_port_that_is_not_saved_keeps_its_row_after_it_stops() -> None:
    """pendingKeep: a port that listens and no saved line holds is kept with the protocols that
    listen on it; after it stops (■, Stop every run, a terminal, by itself) its row stays under
    "not saved" as a port that does not listen, with ▷ and its protocols; a saved line that names
    the port takes it (the saved run holds it); Remove… takes it away."""
    helpers = (VSCODE / "src" / "helpers.js").read_text(encoding="utf-8")
    got = _jsc(helpers, """(H => {
      const run = (protocol, port) => ({ name: protocol ? `${protocol}@${port}` : `port-${port}-unmatched`, protocol, port, pid: 1, command: "c", saved: null });
      const lab = { name: "lab", kind: "run", lines: [{ line: 1, args: ["meter", "--port", "5005"] }] };
      const shape = row => [row.label, row.description, row.context, row.children.map(r => r.label)];
      const listening = [run("status", 5007), run("meter", 5007), run(null, 5007), run("meter", 5005), run(null, 5009)];
      const kept = H.pendingKeep([{ port: 6000, protocols: [] }, { port: 5007, protocols: ["weather"] }], listening, [lab]);
      const stopped = H.portsTree([], [lab], H.pendingLeft(kept, []));
      return { kept, again: H.pendingKeep(kept, listening, [lab]), whileListening: H.pendingLeft(kept, listening),
               stopped: stopped.children.map(shape).concat(stopped.children[stopped.children.length - 1].children.map(shape)),
               saved: H.pendingKeep(kept, [], [lab, { name: "bench", kind: "run", lines: [{ line: 1, args: ["status", "--port", "5007"] }] }]),
               removed: H.pendingRemove(kept, 5007) };
    })(module.exports)""")
    # 5005 is a saved line's port (lab holds it); 5007 takes the protocols that listen; 5009 listens with none
    assert got["kept"] == [{"port": 6000, "protocols": []}, {"port": 5007, "protocols": ["meter", "status"]}, {"port": 5009, "protocols": []}]
    assert got["again"] == got["kept"]  # nothing changes while nothing changes
    assert got["whileListening"] == [{"port": 6000, "protocols": []}]  # a kept port that listens is an ordinary row
    assert got["stopped"][-3:] == [["udp/6000", "no protocol yet", "port-pending", []],
                                    ["udp/5007", "meter, status", "port-pending", ["meter", "status"]],
                                    ["udp/5009", "no protocol yet", "port-pending", []]]
    assert got["saved"] == [{"port": 6000, "protocols": []}, {"port": 5009, "protocols": []}]  # saved into bench: bench holds 5007
    assert got["removed"] == [{"port": 6000, "protocols": []}, {"port": 5009, "protocols": []}]
    commands = (VSCODE / "src" / "commands.js").read_text(encoding="utf-8")
    assert "views.protocols.refresh();  // a protocol's row names the ports held by a row" in commands


@pytest.mark.skipif(not JSC.exists(), reason="needs JavaScriptCore's jsc (macOS)")
def test_a_protocol_row_names_only_ports_with_a_row_and_plus_adds_protocols() -> None:
    helpers = (VSCODE / "src" / "helpers.js").read_text(encoding="utf-8")
    got = _jsc(helpers, """(H => {
      const runs = [{ name: "meter@5005", protocol: "meter", port: 5005 }, { name: "status@5007", protocol: "status", port: 5007 }];
      const saved = [{ name: "lab", kind: "run", lines: [{ line: 1, args: ["meter", "status", "--port", "5010,5011"] }] }];
      const pending = [{ port: 6000, protocols: ["meter"] }, { port: 6001, protocols: [] }];
      const protocols = [{ name: "meter", source: "hexpat", parser: "ok" }, { name: "status", source: "ksy", parser: "ok" },
                         { name: "weather", source: "ksy", parser: "draft" }];
      return { meter: H.protocolPorts("meter", runs, saved, pending), status: H.protocolPorts("status", runs, saved, pending),
               weather: H.protocolPorts("weather", runs, saved, pending),
               items: H.addToPortItems(protocols, ["meter"]), all: H.addToPortItems(protocols, ["meter", "status", "weather"]) };
    })(module.exports)""")
    assert got["meter"] == [5005, 5010, 5011, 6000] and got["status"] == [5007, 5010, 5011] and got["weather"] == []
    assert got["items"] == [{"label": "status", "description": "ksy · ok"}, {"label": "weather", "description": "ksy · draft"}]
    assert got["all"] == []
    protocols = (VSCODE / "src" / "views" / "protocols.js").read_text(encoding="utf-8")
    assert "const ports = protocolPorts(p.name, runs, savedRuns, kept);" in protocols and "p.ports" not in protocols
    assert "protocols: new ProtocolsView(api, pending)," in (VSCODE / "extension.js").read_text(encoding="utf-8")
    # + takes the protocols not on the port, several at once, and does what a drop of them does
    commands = (VSCODE / "src" / "commands.js").read_text(encoding="utf-8")
    add = commands[commands.index('"sirr.addToPort": async item => {'):]
    add = add[:add.index("\n    },\n")]
    assert "addToPortItems(await protocolsNow(), data.protocols || [])" in add and "canPickMany: true" in add
    assert "await dropOnMonitor(item, picked.map(p => p.label));" in add
    manifest = _manifest()["contributes"]
    command = next(row for row in manifest["commands"] if row["command"] == "sirr.addToPort")
    assert command["title"] == "Add a protocol…" and command["category"] == "SIRR" and _icon_name(command["icon"]) == "$(add)"
    assert {m["when"] for m in manifest["menus"]["view/item/context"] if m["command"] == "sirr.addToPort"} == {
        "view == sirr.monitor && viewItem == port-pending"}  # never on a port that listens
    assert {m["command"]: m["when"] for m in manifest["menus"]["commandPalette"]}["sirr.addToPort"] == "false"


@pytest.mark.skipif(not JSC.exists(), reason="needs JavaScriptCore's jsc (macOS)")
def test_other_shows_only_from_the_first_datagram_no_protocol_reads() -> None:
    """A port that listens with protocols: ≠ other (and its recording in Recordings) only once a
    datagram reached its unmatched session (/api/running's "unmatched"), then with the count in
    the warning colour. A port without a protocol, and an older server, as before."""
    helpers = (VSCODE / "src" / "helpers.js").read_text(encoding="utf-8")
    got = _jsc(helpers, """(H => {
      const run = (protocol, port, extra) => ({ name: protocol ? `${protocol}@${port}` : `port-${port}-unmatched`, protocol, port, pid: 1, command: "c", saved: null, ...extra });
      const other = runs => H.portsTree(runs, []).children[0].children[0].children.filter(r => r.label === "≠ other")
        .map(r => [r.description, r.icon, r.context, r.open]);
      return {
        none: other([run("meter", 5005, { unmatched: 0 })]), twelve: other([run("meter", 5005, { unmatched: 12 }), run("status", 5005, { unmatched: 12 })]),
        one: other([run("meter", 5005, { unmatched: 1 })]), older: other([run("meter", 5005)]), bare: other([run(null, 5009)]),
        texts: [H.datagramsText(1), H.datagramsText(1234)], of: [H.unmatchedOf([]), H.unmatchedOf([{ unmatched: 0 }, { unmatched: 3 }])],
        hidden: [...H.hiddenUnmatched([run("meter", 5005, { unmatched: 0 }), run("meter", 5006, { unmatched: 4 }), run(null, 5009), run("meter", 5010)])],
      }; })(module.exports)""")
    assert got["none"] == []  # one protocol on one port: one row
    assert got["twelve"] == [["12 datagrams", "warning", "port-other", ["port-5005-unmatched"]]]
    assert got["one"] == [["1 datagram", "warning", "port-other", ["port-5005-unmatched"]]]
    assert got["older"] == [["", "sirr-recording", "port-other", ["port-5005-unmatched"]]]  # a server that does not say: as before
    assert got["bare"] == [["", "sirr-recording", "port-other", ["port-5009-unmatched"]]]  # no protocol: as before
    assert got["texts"] == ["1 datagram", "1,234 datagrams"] and got["of"] == [None, 3]
    assert got["hidden"] == ["port-5005-unmatched"]  # only a port with protocols and 0 datagrams so far
    recordings = (VSCODE / "src" / "views" / "recordings.js").read_text(encoding="utf-8")
    assert "const hidden = hiddenUnmatched(running.runs || []);" in recordings
    assert "const shown = hidden.has(config.name) ? all.filter(session => !session.running) : all;" in recordings  # ended ones stay
    assert "if (!shown.length) continue;" in recordings


@pytest.mark.skipif(not JSC.exists(), reason="needs JavaScriptCore's jsc (macOS)")
def test_a_new_filter_keeps_the_place_in_time() -> None:
    """Anomalies (or a rule, its ✕, Changes as anomalies) must not throw a live tab to the top
    with the first anomaly selected. filterSelection: following, the latest message of the new
    list; else the selected one, or the nearest at or before it, or the first after it."""
    script = ("const module = { exports: {} };\n" + (VSCODE / "media" / "session.js").read_text(encoding="utf-8") + """
const f = module.exports.filterSelection, v = Uint32Array.from([3, 8, 15, 40]);
print(JSON.stringify([f(v, 99, true, 100), f(v, 8, true, 100), f(null, 50, true, 100), f(v, 8, false, 100), f(v, 20, false, 100),
                      f(v, 2, false, 100), f(v, 99, false, 100), f(v, -1, false, 100), f(new Uint32Array(0), 7, false, 100),
                      f(new Uint32Array(0), 7, true, 100), f(null, 50, false, 100), f([5], 5, false, 10)]));
""")
    assert _run_jsc(script) == [40, 40, 99, 8, 15, 3, 40, 3, 7, 7, 50, 5]
    page = (VSCODE / "media" / "session.js").read_text(encoding="utf-8")
    assert "select(S.visible[0]" not in page  # no "first of the list" anywhere
    set_filter = page[page.index("  function setFilter() {"):page.index("  function follow() {")]
    assert "placeInList();" in set_filter and "const n = filterSelection(S.visible, S.sel, following, S.count);" in set_filter
    assert 'scroll: following ? "end" : "center"' in set_filter
    load = page[page.index("  async function loadRule() {"):page.index("  function stateOf() {")]
    assert "if (first && S.visible.length) { first = false; render(false); placeInList(); }" in load
    assert 'const anchor = !first && !(S.live && S.follow) ? topAnchor() : null;' in load  # a later page moves nothing
    assert "S.sel = filterSelection(S.visible, S.count - 1, true, S.count);" in page  # following with a filter: its latest


# ▷ of a saved line in the Send tree starts its send and the row says "sending · 10.0/s"; its
# open send form must not still say "▷ Start sending". One matching
# (helpers.js sendMatches) decides for the tree's rows and for the forms which send is whose.

_SEND_LINE = ["demo_with_rule", "--port", "5005", "--rate", "10"]
_SEND_FILES = [{"name": "127-0-0-1-5005", "kind": "send", "lines": [
    {"line": 1, "args": _SEND_LINE, "command": "sirr send demo_with_rule --port 5005 --rate 10"},
    {"line": 2, "args": ["meter", "--port", "5005"], "command": "sirr send meter --port 5005"}]}]


def _send_matches(sends: list[dict], forms: list[dict]) -> dict:
    """The pids of each form (sendMatches) and of each line row's ■ (sendTree), for the same input."""
    return _jsc((VSCODE / "src" / "helpers.js").read_text(encoding="utf-8"), f"""(H => {{
      const files = {json.dumps(_SEND_FILES)}, sends = {json.dumps(sends)}, forms = {json.dumps(forms)};
      const match = H.sendMatches(files, sends, forms);
      const rows = H.sendTree(files, sends, forms, []);
      return {{ forms: Object.fromEntries([...match.forms]),
               rows: Object.fromEntries(rows[0].children.map(r => [r.data.line, r.data.stop.map(s => s.pid)])),
               contexts: rows[0].children.map(r => r.context),
               notSaved: rows.filter(r => r.label === "not saved").flatMap(r => r.children.map(c => c.context)) }};
    }})(module.exports)""")  # type: ignore[return-value]


def _send_form(key: str, line: int | None = None, own: int | None = None) -> dict:
    return {"key": key, "protocol": "demo_with_rule", "host": "127.0.0.1", "port": "5005",
            "origin": {"file": "127-0-0-1-5005", "line": line} if line else "ad hoc",
            "sending": {"pid": own, "command": "sirr send demo_with_rule --port 5005"} if own else None}


@pytest.mark.skipif(not JSC.exists(), reason="needs JavaScriptCore's jsc (macOS)")
def test_a_send_form_and_its_row_say_sending_from_one_matching() -> None:
    row = {"pid": 41, "command": "sirr send demo_with_rule --port 5005 --rate 10", "started_here": True, "kind": "send"}
    form = _send_form("send-1", line=1)
    # ▷ of the line's row: the form of the line has its send (it did not start it)
    got = _send_matches([row], [form])
    assert got["forms"] == {"send-1": [41]} and got["rows"] == {"1": [41], "2": []}
    # ▷ of the target: one sirr send for each line; each form has its own line's send only
    meter = {"pid": 42, "command": "sirr send meter --port 5005", "started_here": True, "kind": "send"}
    meter_form = {**_send_form("send-2", line=2), "protocol": "meter"}
    got = _send_matches([row, meter], [form, meter_form])
    assert got["forms"] == {"send-1": [41], "send-2": [42]} and got["rows"] == {"1": [41], "2": [42]}
    # a terminal, the same words in another order and with the default rate left out
    terminal = {"pid": 43, "command": "sirr send --port 5005 demo_with_rule", "started_here": False, "kind": "send"}
    got = _send_matches([terminal], [form])
    assert got["forms"] == {"send-1": [43]} and got["rows"]["1"] == [43]
    # already running when the form opened (it has no send of its own): the same answer
    assert _send_matches([terminal], [])["rows"]["1"] == [43]
    # sirr send --saved of the whole target: every line's form has it
    whole = {"pid": 44, "command": "sirr send --saved 127-0-0-1-5005", "kind": "send",
             "saved": {"name": "127-0-0-1-5005", "lines": [{"line": 1, "sent": 30, "rate": 10.0, "left": None, "count": None, "state": "sending"},
                                                           {"line": 2, "sent": 7, "rate": 2.5, "left": 3, "count": 10, "state": "sending"}]}}
    got = _send_matches([whole], [form, meter_form])
    assert got["forms"] == {"send-1": [44], "send-2": [44]} and got["rows"] == {"1": [44], "2": [44]}
    record = _jsc((VSCODE / "src" / "helpers.js").read_text(encoding="utf-8"),
                  f"(H => [H.lineRecord({json.dumps(whole)}, 2), H.lineRecord({json.dumps(row)}, 1)])(module.exports)")
    assert [record[0]["sent"], record[0]["rate"], record[0]["left"], record[0]["pid"]] == [7, 2.5, 3, 44] and record[1] == row  # type: ignore[index]
    # stopped from the row: /api/sends (as the form sees it) has it no more: no form has a send
    assert _send_matches([], [form])["forms"] == {"send-1": []}
    # its own Start sending: its own send first, before /api/sends lists it
    assert _send_matches([], [_send_form("send-1", line=1, own=45)])["forms"] == {"send-1": [45]}
    # the same protocol to another port is not this line's send, and not its form's
    other = {"pid": 46, "command": "sirr send demo_with_rule --port 5006 --rate 10", "kind": "send"}
    got = _send_matches([other], [form])
    assert got["forms"] == {"send-1": []} and got["rows"] == {"1": [], "2": []} and got["notSaved"] == ["sending"]
    # a form that is not saved and a saved line with the same words do not light each other
    loose = _send_form("send-3", own=47)
    mine = {"pid": 47, "command": "sirr send demo_with_rule --port 5005 --rate 10", "kind": "send"}
    got = _send_matches([mine], [loose])
    assert got["forms"] == {"send-3": [47]} and got["rows"]["1"] == [] and got["notSaved"] == ["send-form-sending"]
    got = _send_matches([row], [_send_form("send-3")])
    assert got["forms"] == {"send-3": []} and got["rows"]["1"] == [41] and got["notSaved"] == ["send-form"]


@pytest.mark.skipif(not JSC.exists(), reason="needs JavaScriptCore's jsc (macOS)")
def test_a_send_form_follows_the_sends_it_did_not_start() -> None:
    """SendPanels: the form of a saved line shows Stop sending when its line's send runs, whoever
    started it, goes back to Start sending when it is stopped elsewhere, and its Stop sending
    stops a send it did not start."""
    script = (HELPERS_JS + "const module = { exports: {} };\n"
              "const FORMS = (() => { const module = { exports: {} };\n" + (VSCODE / "src" / "forms.js").read_text(encoding="utf-8")
              + "\nreturn module.exports; })();\n"
              "const head = {}, made = {};\n"
              "class StubPanel { constructor(id, title, page, handlers) { made.handlers = handlers; this.disposed = false; }\n"
              "  replace(parts) { if (parts.head) head.text = parts.head; } error(text) { head.error = text; } reveal() {} }\n"
              "globalThis.setTimeout = () => 0; globalThis.clearTimeout = () => {};\n"
              "const require = name => name === './forms' ? FORMS : name === './helpers' ? HELPERS"
              " : name === './formPanel' ? { FormPanel: StubPanel, nonce: () => 'n' } : name === 'path' ? { basename: p => p } : {};\n"
              + (VSCODE / "src" / "sendPanel.js").read_text(encoding="utf-8") + f"""
const calls = [];
let changed = 0;
const api = {{ get: async () => ({{}}), post: async () => ({{}}) }};
const panels = new module.exports.SendPanels(api, {{ call: async (name, body) => {{ calls.push([name, body]); return {{ pid: body.pid }}; }},
                                                  changed: () => {{ changed += 1; }} }});
const files = {json.dumps(_SEND_FILES)};
const row = {{ pid: 41, command: "sirr send demo_with_rule --port 5005 --rate 10", sent: 20, rate: 10, kind: "send" }};
const terminal = {{ ...row, pid: 50, command: "sirr send demo_with_rule --port 5005", started_here: false }};
const other = {{ ...row, pid: 60, command: "sirr send demo_with_rule --port 5006" }};
const look = state => [state.sending ? state.sending.pids : null, /Stop sending/.test(head.text || ""), /Start sending/.test(head.text || "")];
(async () => {{
  const out = [];
  panels.sync(files, [terminal]);                    // the tree's last look: a terminal sends the line
  const key = await panels.open({{ protocol: "demo_with_rule", port: "5005", rate: "10", origin: {{ file: "127-0-0-1-5005", line: 1 }} }});
  const {{ state }} = panels.forms.get(key);
  out.push(look(state));                              // it ran already when the form opened
  await made.handlers.onAct("stop", null, {{}});      // its Stop sending: the terminal's send
  out.push(calls, look(state), panels.onSends([terminal]).length);
  panels.onSends([]);
  changed = 0;
  out.push(look(state), panels.sync(files, [row, other]).map(s => s.pid), changed);  // ▷ of its row (and a send to 5006)
  out.push(look(state), state.sending.text);
  panels.stopped(41);                                 // ■ of its row
  out.push(look(state), changed, panels.anySending());
  return out;
}})().then(out => print(JSON.stringify(out)), error => print(JSON.stringify(String(error))));
""")
    got = _run_jsc(script)
    assert got == [[[50], True, False],
                   [["send-stop", {"pid": 50}]], [None, False, True], 0,
                   [None, False, True], [41, 60], 0,
                   [[41], True, False], "● 20 sent · 10.0/s",
                   [None, False, True], 1, True]
    panel = (VSCODE / "src" / "sendPanel.js").read_text(encoding="utf-8")
    assert "const owners = H.sendMatches(this.saved, shown, this.list()).forms;" in panel
    view = (VSCODE / "src" / "views" / "send.js").read_text(encoding="utf-8")
    assert "const shown = this.forms ? this.forms.sync(files, sends.sends || []) : sends.sends || [];" in view
    assert "sendTree(files, shown," in view
    helpers = (VSCODE / "src" / "helpers.js").read_text(encoding="utf-8")
    assert "const match = sendMatches(savedSends, sends, open);" in helpers  # the tree's rows: the same matching
