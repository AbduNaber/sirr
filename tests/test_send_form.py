"""The Send form in VS Code (D-40).

The top line holds what every send needs (protocol → host : port at RATE /s, the state, Start);
every other setting is always in view, in three panels (Rules and amount, Testing, Values): no
More, no chips (they only said again what the panels show). The labels have no CLI flags: the
"runs: sirr send …" line is the one place for the CLI. The command built is the one of before."""
from __future__ import annotations

import json
import re

import pytest

from test_vscode_extension import FORMS, JSC, VSCODE, _jsc

pytestmark = pytest.mark.skipif(not JSC.exists(), reason="needs JavaScriptCore's jsc (macOS)")

DEFAULTS = {"protocol": "demo", "protocolNames": ["demo", "meter"], "sourceFile": "demo.hexpat",
            "rulesFiles": ["demo", "demo_with_rule"], "rules": "demo", "host": "127.0.0.1", "port": "5001", "rate": "10",
            "count": "", "invalid": "0", "truncate": "0", "seed": "", "wild": False, "keep": False, "sets": [],
            "fields": ["counter", "mode"], "origin": "ad hoc", "sending": None,
            "preview": {"rows": [{"number": 1, "kind": "valid", "note": None, "values": {"counter": 1}}]}}
ALL_SET = {**DEFAULTS, "rules": "demo_with_rule", "count": "5000", "invalid": "10", "truncate": "7", "wild": True,
           "seed": "42", "keep": True}


def run(expression: str) -> object:
    return _jsc(FORMS.read_text(encoding="utf-8"), f"(F => {expression})(module.exports)")


def page(state: dict) -> str:
    return str(run(f'F.sendForm({json.dumps(state)}, "n0nce")'))


# The page ---------------------------------------------------------------------------------

def test_the_top_line_holds_what_every_send_needs() -> None:
    html = page(DEFAULTS)
    top = html.split('class="topline"')[1].split("</div>")[0]
    for text in ('data-k="protocol"', 'data-k="host"', 'data-k="port"', 'data-k="rate"', "→", "at", "/s"):
        assert text in top, text
    assert top.index('data-k="protocol"') < top.index('data-k="host"') < top.index('data-k="port"') < top.index('data-k="rate"')
    assert "▷ Start sending" in html and ">Save</button>" in html and "not saved" in html
    assert 'title="demo.hexpat"' in html  # the source file: the protocol's tooltip


def test_start_is_disabled_until_a_port_is_set() -> None:
    without = page({**DEFAULTS, "port": ""})
    head = str(run(f'F.sendHead({json.dumps({**DEFAULTS, "port": ""})})'))
    assert re.search(r'<button class="btn primary" data-act="start" disabled[^>]*title="Give the port first', head)
    assert 'aria-invalid="true"' in without and "autofocus" in without and 'aria-required="true"' in without
    assert 'placeholder="port"' in without
    with_port = str(run(f'F.sendHead({json.dumps(DEFAULTS)})'))
    assert 'data-act="start">▷ Start sending' in with_port and "disabled" not in with_port
    assert 'aria-invalid="false"' in page(DEFAULTS)
    # a bad port is marked too; a running send shows Stop
    assert "disabled" in str(run(f'F.sendHead({json.dumps({**DEFAULTS, "port": "70000"})})'))
    assert "■ Stop sending" in str(run(f'F.sendHead({json.dumps({**DEFAULTS, "sending": {"pid": 7}})})'))


def test_every_setting_is_always_in_view() -> None:
    """No More section: its three groups are panels of the form, every control in them."""
    html = page(DEFAULTS)
    assert "<details" not in html and "<summary" not in html and "moreNote" not in html and 'class="chip' not in html
    settings = html.split('<div class="fgrid" id="settings">')[1].split('<fieldset class="panel"><legend>Fixed fields')[0]
    assert settings.count('<fieldset class="panel"><legend>') == 3
    for key in ("rules", "count", "invalid", "truncate", "wild", "seed", "keep"):
        assert f'data-k="{key}"' in settings, key
    for key in ("protocol", "host", "port", "rate"):
        assert f'data-k="{key}"' not in settings, key
    for text in ("<legend>Rules and amount</legend>", "Rules file", "Stop after", "<legend>Testing</legend>", "Every Nth message breaks one rule",
                 "Every Nth message is cut short", "<legend>Values</legend>", "Steady, as a device sends", "Wild: a new random value",
                 "Seed", "Also keep every sent message"):
        assert text in settings, text
    # the values are in their inputs (what the chips said before)
    full = page(ALL_SET)
    for text in ('data-k="count" value="5000"', 'data-k="invalid" value="10"', 'data-k="truncate" value="7"', 'data-k="seed" value="42"',
                 'data-k="wild" value="1" checked', 'data-k="keep" value="1" checked', '<option value="demo_with_rule" selected>'):
        assert text in full, text
    parts = run(f"F.sendParts({json.dumps(ALL_SET)})")
    assert "chips" not in parts and "moreNote" not in parts  # type: ignore[operator]
    script = FORMS.read_text(encoding="utf-8")
    assert "details[data-keep]" not in script and "data-reset" not in script


def test_the_state_is_a_pill() -> None:
    idle = str(run(f"F.sendHead({json.dumps(DEFAULTS)})"))
    assert '<span class="pill"><span class="dot"></span>not sending</span>' in idle
    assert '<button class="btn primary" data-act="start">▷ Start sending</button>' in idle
    sending = {"pid": 7, "command": "sirr send demo --port 5001", "text": "● 3,412 sent · 10.0/s · 5 min 41 s"}
    busy = str(run(f"F.sendHead({json.dumps({**DEFAULTS, 'sending': sending})})"))
    assert ('<span class="pill on" title="sirr send demo --port 5001\nprocess 7"><span class="dot"></span>'
            '<span class="st"><b>sending</b> · 3,412 sent · 10.0/s · 5 min 41 s</span></span>') in busy
    assert '<button class="btn primary" data-act="stop">■ Stop sending</button>' in busy and "not sending" not in busy
    first = str(run(f"F.sendHead({json.dumps({**DEFAULTS, 'sending': {'pid': 7}})})"))
    assert "<b>sending</b> · waiting for the first datagram</span>" in first
    # the look: the theme's colours (no fixed colour of a theme), SENDING in capitals by CSS
    style = FORMS.read_text(encoding="utf-8")
    assert ".pill.on { background: color-mix(in srgb, var(--ok) 22%, var(--bg));" in style and "text-transform: uppercase" in style
    assert "--panel: color-mix(in srgb, var(--fg) 6%, var(--bg));" in style and "var(--vscode-contrastBorder" in style


def test_nothing_listens_is_an_amber_row_with_listen() -> None:
    state = {**DEFAULTS, "port": "5005", "dest": run('F.destNote({protocol: "demo", host: "127.0.0.1", port: "5005"}, [])')}
    row = str(run(f"F.destHtml({json.dumps(state)})"))
    assert row == ('<div class="warnrow" role="status"><span class="dot"></span><span>Nothing on this computer listens on udp/5005.</span>'
                   '<button class="btn" data-act="listen" data-arg="5005" title="sirr run demo --port 5005">Listen on udp/5005</button></div>')
    assert "To watch it here" not in row
    assert 'id="dest"><div class="warnrow"' in page(state)
    # the other notes stay muted lines; no port: no note
    other = {**DEFAULTS, "dest": run('F.destNote({protocol: "demo", host: "203.0.113.7", port: "5005"}, [])')}
    assert str(run(f"F.destHtml({json.dumps(other)})")).startswith('<p class="note">To another computer')
    assert run(f"F.destHtml({json.dumps({**DEFAULTS, 'dest': ''})})") == ""
    # its button: sirr run with the form's protocol on that port (the start of the extension)
    panel = (VSCODE / "src" / "sendPanel.js").read_text(encoding="utf-8")
    listen = panel[panel.index('if (act === "listen") {'):]
    listen = listen[:listen.index("return;\n        }")]
    assert "this.ui.listen({ protocols: [state.protocol], ports: [port] })" in listen and 'this.api.get("running")' in listen
    commands = (VSCODE / "src" / "commands.js").read_text(encoding="utf-8")
    assert "new SendPanels(api, { call, saveSend, listen: body => start(body)," in commands


def test_the_fixed_fields_box_and_the_preview_stay() -> None:
    html = page({**DEFAULTS, "sets": [{"f": "counter", "v": "1"}]})
    assert '<fieldset class="panel"><legend>Fixed fields</legend>' in html and "+ Fix a field" in html and 'id="setsBox"' in html
    assert '<div class="panel pv"><div class="chhead"><span class="ptitle">The next messages (preview)</span>' in html
    assert "The next messages (preview)" in html and '<div id="preview">' in html
    assert 'runs: <code id="cmd">sirr send demo --port 5001 --set counter=1</code>' in html


def test_no_cli_flag_on_a_label() -> None:
    html = page(ALL_SET)
    body = html.split("<body")[1].split("<script")[0]
    shown = body.replace(body[body.index('<div class="cmdline">'):body.index("</code>")], "")  # the command line is the one place
    assert not re.findall(r"--[a-z]", shown), re.findall(r".{30}--[a-z].{10}", shown)
    assert "--" in body[body.index('<div class="cmdline">'):]


def test_the_panel_refreshes_the_parts_of_the_form() -> None:
    panel = (VSCODE / "src" / "sendPanel.js").read_text(encoding="utf-8")
    assert "form.replace({ head: parts.head, cmd: parts.cmd, dest: parts.dest, ...extra });" in panel


# The command built is the one of before (forms.js at v0.26.0) ------------------------------

COMMANDS = [
    ({**DEFAULTS, "port": ""}, "sirr send demo --port PORT", {"protocol": "demo", "port": 0}),
    (ALL_SET | {"rules": "demo_with_rule"},
     "sirr send demo --port 5001 --rules demo_with_rule --count 5000 --invalid 10 --truncate 7 --seed 42 --wild --keep",
     {"protocol": "demo", "port": 5001, "rules": "demo_with_rule", "count": "5000", "invalid": "10", "truncate": "7",
      "seed": "42", "wild": True, "keep": True}),
    ({**DEFAULTS, "host": "localhost", "rate": "2.5", "count": "0", "invalid": "", "truncate": "00", "keep": True,
      "sets": [{"f": "a.b", "v": "it's 1"}]},
     "sirr send demo --port 5001 --host localhost --rate 2.5 --set 'a.b=it'\"'\"'s 1' --keep",
     {"protocol": "demo", "port": 5001, "host": "localhost", "rate": "2.5", "set": ["a.b=it's 1"], "keep": True}),
    ({**DEFAULTS, "protocol": "meter", "port": "6000", "host": " 203.0.113.7 ", "rules": "", "rate": "", "count": "x",
      "invalid": "1", "seed": "0", "sets": [{"f": "", "v": "1"}, {"f": "m", "v": " "}]},
     "sirr send meter --port 6000 --host 203.0.113.7 --count x --invalid 1 --seed 0",
     {"protocol": "meter", "port": 6000, "host": "203.0.113.7", "count": "x", "invalid": "1", "seed": "0"}),
]


@pytest.mark.parametrize(("state", "command", "body"), COMMANDS)
def test_the_command_built_is_unchanged(state: dict, command: str, body: dict) -> None:
    assert run(f"[F.sendCommand({json.dumps(state)}), F.sendBody({json.dumps(state)})]") == [command, body]
    if state["port"]:
        from sirr.report.control import send_arguments
        from sirr.run.runspec import command_line

        assert command == command_line(["send", *send_arguments(body)])


# D-40 point 2: the sending status in the form -------------------------------------------

HELPERS = (VSCODE / "src" / "helpers.js").read_text(encoding="utf-8")
NOW = "Date.parse('2026-11-28T10:05:41+00:00')"
RECORD = {"pid": 7, "command": "sirr send demo --port 5001 --count 5000", "started": "2026-11-28T10:00:00+00:00",
          "sent": 3412, "rate": 10.04, "count": 5000, "left": 1588, "last": "2026-11-28T10:05:40.900+00:00",
          "ended": False, "exit": None}


def helper(expression: str) -> object:
    return _jsc(HELPERS, f"(H => {expression})(module.exports)")


def test_the_status_line_while_it_sends() -> None:
    assert helper(f"H.sendStatusText({json.dumps(RECORD)}, {NOW})") == "● 3,412 sent · 10.0/s · 5 min 41 s · 1,588 left"
    no_count = {**RECORD, "count": None, "left": None}
    assert helper(f"H.sendStatusText({json.dumps(no_count)}, {NOW})") == "● 3,412 sent · 10.0/s · 5 min 41 s"
    an_hour = {**no_count, "started": "2026-11-28T09:03:00+00:00"}
    assert helper(f"H.sendStatusText({json.dumps(an_hour)}, {NOW})") == "● 3,412 sent · 10.0/s · 1 h 02 min"


def test_the_status_line_before_the_first_datagram() -> None:
    waiting = "● sending · waiting for the first datagram"
    assert helper(f"H.sendStatusText({json.dumps({**RECORD, 'sent': 0, 'rate': 0})}, {NOW})") == waiting
    assert helper("H.sendStatusText(null)") == waiting
    assert helper('H.sendStatusText({pid: 7, command: "sirr send demo --port 5001"})') == waiting  # no status file yet


def test_the_time_since_the_start() -> None:
    assert helper("[0, 41, 59.6, 60, 341, 500, 3599, 3720, 90000].map(H.elapsedText)") == [
        "0 s", "41 s", "1 min 00 s", "1 min 00 s", "5 min 41 s", "8 min 20 s", "59 min 59 s", "1 h 02 min", "1 d 1 h"]


def test_the_note_when_the_send_ends() -> None:
    done = {**RECORD, "sent": 4996, "left": 4, "last": "2026-11-28T10:08:19.900+00:00"}
    log = "$ sirr send demo --port 5001 --count 5000\\nSending steady messages to 127.0.0.1:5001.\\nSent 5000 datagrams."
    # the totals of the log are exact; the last status is up to half a second old
    assert helper(f'H.sendEndText({json.dumps(done)}, "{log}")') == {"text": "Sent 5,000 in 8 min 20 s", "bad": False}
    assert helper(f"H.sendEndText({json.dumps(RECORD)}, '')") == {"text": "Sent 3,412 of 5,000 in 5 min 41 s", "bad": False}
    assert helper(f"H.sendEndText({json.dumps({**RECORD, 'count': None, 'left': None})})") == \
        {"text": "Sent 3,412 in 5 min 41 s", "bad": False}
    # the exit problem: sirr send's error line, or its exit code
    assert helper('H.sendEndText(null, "$ sirr send x --port 5001\\nsirr: no protocol x in the data folder")') == \
        {"text": "The send ended: no protocol x in the data folder", "bad": True}
    assert helper(f'H.sendEndText({json.dumps(RECORD)}, "sirr: the network is unreachable")') == \
        {"text": "The send ended after 3,412 sent: the network is unreachable", "bad": True}
    assert helper(f"H.sendEndText({json.dumps({**RECORD, 'ended': True, 'exit': 2})})") == \
        {"text": "The send ended with code 2 after 3,412 sent in 5 min 41 s", "bad": True}
    assert helper("H.sendEndText(null, '')") == {"text": "Nothing was sent", "bad": False}


def test_the_top_line_shows_the_status_in_place_of_the_process() -> None:
    sending = {"pid": 7, "command": RECORD["command"], "record": RECORD, "text": "● 3,412 sent · 10.0/s · 5 min 41 s · 1,588 left"}
    head = str(run(f"F.sendHead({json.dumps({**DEFAULTS, 'sending': sending})})"))
    assert ('<span class="pill on" title="sirr send demo --port 5001 --count 5000\nprocess 7"><span class="dot"></span>'
            '<span class="st"><b>sending</b> · 3,412 sent · 10.0/s · 5 min 41 s · 1,588 left</span></span>') in head
    assert "■ Stop sending" in head and "sending · process" not in head
    idle = str(run(f"F.sendHead({json.dumps(DEFAULTS)})"))
    assert "▷ Start sending" in idle and "●" not in idle and "not sending" in idle


def test_the_line_above_the_preview_says_which_message_went_out_last() -> None:
    sending = {"pid": 7, "command": RECORD["command"], "record": RECORD}
    assert run(f"F.lastSentLine({json.dumps({**DEFAULTS, 'sending': sending})})") == \
        "last sent: #3,412 · the messages are random: the preview shows examples"
    seeded = {**sending, "command": "sirr send demo --port 5001 --seed 42"}
    assert run(f"F.lastSentLine({json.dumps({**DEFAULTS, 'sending': seeded})})") == \
        "last sent: #3,412 · seed 42: the preview shows the first messages of this send"
    assert run(f"F.lastSentLine({json.dumps({**DEFAULTS, 'sending': {**sending, 'record': {**RECORD, 'sent': 0}}})})") == ""
    assert run(f"F.lastSentLine({json.dumps(DEFAULTS)})") == ""
    html = page({**DEFAULTS, "sending": sending})
    assert '<p class="note" id="lastSent">last sent: #3,412' in html and html.index('id="lastSent"') < html.index('<div id="preview">')
    assert '<p class="note" id="ended"></p>' in page(DEFAULTS)  # the note of how a send ended; hidden while empty


def test_the_panel_follows_the_shared_look_at_the_sends() -> None:
    panel = (VSCODE / "src" / "sendPanel.js").read_text(encoding="utf-8")
    assert 'api.get("sends")' not in panel and "setInterval" not in panel  # no poll of its own
    assert "state.sending.text = H.sendStatusText(record);" in panel
    assert "form.replace({ head: F.sendHead(state), lastSent: F.lastSentLine(state) });" in panel
    assert "H.sendEndText(ending.record, ending.log ? await logTail(ending.log) : \"\")" in panel
    assert "entry.state.sending || entry.state.ending" in panel  # the look goes on until the process is gone
    commands = (VSCODE / "src" / "commands.js").read_text(encoding="utf-8")
    assert "sendPanels.started(key, answer);" in commands and "if (answer) sendPanels.stopped(stop.pid);" in commands
    assert "entry.state.sending = " not in commands  # the panel alone keeps a form's send
