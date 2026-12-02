"""The viewer in a real browser: a headless Chromium opens the page that ``sirr report``
serves and the test reads what the page shows (end to end, through the DOM).

``test_viewer.py`` checks the page's pure functions; this module checks that the screens
open: a recorded session (with and without a chart, at three window sizes), the recordings
list, the Monitor screen and a running session. It also checks the layout: the page does
not scroll, the status bar is at the bottom and nothing is under it or off the right edge.

The browser is Chrome, Edge, Brave or Chromium, found where ``sirr report`` looks for one
(``SIRR_TEST_BROWSER`` names another); without one the tests are skipped. The page is
driven over the Chrome DevTools Protocol with the standard library only: a small
websocket client below. Deselect with ``-m "not browser"``.
"""

from __future__ import annotations

import base64
import json
import os
import re
import shutil
import socket
import struct
import subprocess
import sys
import time
import urllib.request
from collections.abc import Iterator
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import pytest

import udp_test_sender
from conftest import PLAIN_PROTOCOL, free_udp_port, make_run, read_text_now, wait_for, wait_until
from demo_messages import DEMO_PARSER_PATH, DemoSample, build_message
from sirr.core import RuleEvaluator, describe_rule, load_rules, process_packet
from sirr.decoding import KaitaiDecoder
from sirr.network import RawPacket
from sirr.protocols.library import DataFolder
from sirr.recording import SessionReader, SessionWriter
from sirr.recording.index import data_files
from sirr.report import ReportServer
from sirr.cli.run import StopWatcher
from sirr.run.app import MonitorApp, MonitorGroup
from sirr.viewer import browser_command

pytestmark = pytest.mark.browser

SIZES = [(1000, 650), (1090, 760), (1400, 900)]
START = datetime(2026, 11, 9, 16, 0, tzinfo=timezone.utc)
MESSAGES = 40


def find_browser() -> str | None:
    """A Chromium-based browser's executable: where ``sirr report`` looks, plus Brave and
    Chromium (``sirr report`` starts macOS browsers with ``open -a``, which cannot run headless)."""
    if os.environ.get("SIRR_TEST_BROWSER"):
        return os.environ["SIRR_TEST_BROWSER"]
    if sys.platform == "darwin":
        for application in ("Google Chrome", "Microsoft Edge", "Brave Browser", "Chromium"):
            program = Path("/Applications", f"{application}.app", "Contents", "MacOS", application)
            if program.is_file():
                return str(program)
        return None
    command = browser_command()
    if command is not None:
        return command[0]
    return shutil.which("brave-browser") if sys.platform != "win32" else None


# The DevTools Protocol over a websocket (RFC 6455, text frames only) -------------------


class DevTools:
    """One page of the browser: ``call`` sends a command and returns its result."""

    def __init__(self, url: str) -> None:
        host, _, path = url.removeprefix("ws://").partition("/")
        address, _, port = host.partition(":")
        self._socket = socket.create_connection((address, int(port)), timeout=30)
        key = base64.b64encode(os.urandom(16)).decode()
        self._socket.sendall((f"GET /{path} HTTP/1.1\r\nHost: {host}\r\nUpgrade: websocket\r\n"
                              f"Connection: Upgrade\r\nSec-WebSocket-Key: {key}\r\n"
                              "Sec-WebSocket-Version: 13\r\n\r\n").encode())
        answer = b""
        while b"\r\n\r\n" not in answer:
            answer += self._socket.recv(4096)
        head, _, self._buffer = answer.partition(b"\r\n\r\n")
        assert head.startswith(b"HTTP/1.1 101"), head
        self._id = 0

    def _read(self, count: int) -> bytes:
        while len(self._buffer) < count:
            chunk = self._socket.recv(65536)
            if not chunk:
                raise ConnectionError("the browser closed the DevTools connection")
            self._buffer += chunk
        data, self._buffer = self._buffer[:count], self._buffer[count:]
        return data

    def _send(self, text: str) -> None:
        data = text.encode()
        mask = os.urandom(4)
        length = len(data)
        head = bytes([0x81]) + (bytes([0x80 | length]) if length < 126 else
                                struct.pack(">BH", 0x80 | 126, length) if length < 65536 else
                                struct.pack(">BQ", 0x80 | 127, length))
        self._socket.sendall(head + mask + bytes(b ^ mask[i % 4] for i, b in enumerate(data)))

    def _receive(self) -> dict[str, Any]:
        message = b""
        while True:
            first, second = self._read(2)
            length = second & 0x7F
            if length == 126:
                (length,) = struct.unpack(">H", self._read(2))
            elif length == 127:
                (length,) = struct.unpack(">Q", self._read(8))
            payload = self._read(length)
            if first & 0x0F in (0x1, 0x0):  # text, or its continuation
                message += payload
                if first & 0x80:
                    return json.loads(message)
            elif first & 0x0F == 0x8:
                raise ConnectionError("the browser closed the DevTools connection")

    def call(self, method: str, **params: Any) -> dict[str, Any]:
        self._id += 1
        self._send(json.dumps({"id": self._id, "method": method, "params": params}))
        while True:
            answer = self._receive()
            if answer.get("id") == self._id:  # events (no id) are not needed
                if "error" in answer:
                    raise RuntimeError(f"{method}: {answer['error']}")
                return answer["result"]

    def evaluate(self, expression: str) -> Any:
        result = self.call("Runtime.evaluate", expression=expression, returnByValue=True, awaitPromise=True)
        if "exceptionDetails" in result:
            raise RuntimeError(f"{expression[:80]}: {result['exceptionDetails']}")
        return result["result"].get("value")

    def wait_for(self, expression: str, timeout: float = 60.0) -> Any:
        """Evaluate ``expression`` until it is truthy; its value. The time limit only counts
        when the page never gets there: a shared 2-core CI machine can be slow for seconds."""
        deadline = time.monotonic() + timeout
        while True:
            value = self.evaluate(expression)
            if value or time.monotonic() > deadline:
                return value
            time.sleep(0.05)

    def open(self, url: str, width: int, height: int) -> None:
        self.call("Emulation.setDeviceMetricsOverride", width=width, height=height, deviceScaleFactor=1, mobile=False)
        self.call("Page.navigate", url=url)
        # The new page: main() sets data-ready when the first screen is shown (or failed).
        assert self.wait_for("document.readyState === 'complete' && document.body.dataset.ready === '1'"), \
            f"the page did not become ready: {self.page_state()}"

    def page_state(self) -> dict[str, Any]:
        return self.evaluate(PAGE_STATE)

    def close(self) -> None:
        self._socket.close()


# What the page shows, and its layout, read in the page.
PAGE_STATE = """(() => {
  const $ = id => document.getElementById(id);
  const screen = ["start", "listing", "session", "monitor"].find(id => !$(id).hidden) || null;
  const bar = $("statusbar").getBoundingClientRect();
  const problems = [];
  const root = screen ? $(screen) : document.body;
  for (const element of [root, ...root.querySelectorAll("*")]) {
    if (!element.getClientRects().length) continue;  // not shown
    // What is visible of it: its box cut by every ancestor that clips its content.
    let { left, top, right, bottom } = element.getBoundingClientRect();
    for (let a = element.parentElement; a && a !== document.body; a = a.parentElement) {
      const style = getComputedStyle(a);
      if (style.overflowX === "visible" && style.overflowY === "visible") continue;
      const box = a.getBoundingClientRect();
      left = Math.max(left, box.left); right = Math.min(right, box.right);
      top = Math.max(top, box.top); bottom = Math.min(bottom, box.bottom);
    }
    if (right - left <= 0 || bottom - top <= 0) continue;  // scrolled out of sight
    const name = element.id ? `#${element.id}` : `${element.tagName.toLowerCase()}.${element.className}`;
    if (bottom > bar.top + 0.5) problems.push(`${name} under the status bar (${bottom} > ${bar.top})`);
    if (right > innerWidth + 0.5) problems.push(`${name} off the right edge (${right} > ${innerWidth})`);
    const parent = element.parentElement;
    if (parent && element !== root && getComputedStyle(parent).overflowX === "visible" &&
        element.getBoundingClientRect().width > parent.getBoundingClientRect().width + 0.5)
      problems.push(`${name} wider than its parent`);
  }
  return {
    screen, message: $("message").hidden ? "" : $("message").textContent,
    info: $("info").textContent, rows: $("list-inner").children.length,
    listing: $("listing").querySelectorAll("tr.row").length, monitor: $("monitor-body").textContent.length,
    follow: $("follow").hidden ? null : $("follow").textContent,
    chart: typeof state !== "undefined" && state.chart ? { path: state.chart.path, ready: !!state.chart.result } : null,
    chartStatus: $("chart-status").textContent, changesShown: !$("changes").hidden,
    scroll: [document.documentElement.scrollWidth, document.documentElement.scrollHeight, innerWidth, innerHeight],
    barBottom: bar.bottom, problems: problems.slice(0, 10),
  };
})()"""


@pytest.fixture(scope="module")
def page(tmp_path_factory: pytest.TempPathFactory) -> Iterator[DevTools]:
    """One headless browser for the module, its first page."""
    program = find_browser()
    if program is None:
        pytest.skip("no Chromium-based browser (Chrome, Edge, Brave, Chromium) is installed; "
                    "SIRR_TEST_BROWSER can name one")
    profile = tmp_path_factory.mktemp("browser-profile")
    arguments = [program, "--headless=new", "--disable-gpu", "--no-first-run", "--no-default-browser-check",
                 "--disable-extensions", "--disable-background-networking", "--disable-sync",
                 f"--user-data-dir={profile}", "--remote-debugging-port=0", "--window-size=1400,900"]
    if sys.platform.startswith("linux") and hasattr(os, "geteuid") and os.geteuid() == 0:
        arguments.append("--no-sandbox")  # Chromium refuses to run as root with its sandbox
    browser = subprocess.Popen([*arguments, "about:blank"], stdin=subprocess.DEVNULL,
                               stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        port_file = profile / "DevToolsActivePort"  # the browser writes the port it chose here

        # Read once for each poll (Windows refuses to open the file while the browser writes
        # it, and a read may see it half written): the lines checked are the lines used.
        lines = wait_for(lambda: (read_text_now(port_file) or "").splitlines() or None,
                         lambda found: len(found) >= 2 and found[0].strip().isdigit(), timeout=60)
        assert lines is not None, f"{program} did not start its DevTools server"
        port = int(lines[0])

        def first_page() -> dict[str, Any] | None:
            try:
                with urllib.request.urlopen(f"http://127.0.0.1:{port}/json/list", timeout=10) as response:
                    return next((t for t in json.loads(response.read()) if t["type"] == "page"), None)
            except (OSError, ValueError):  # not answering yet
                return None

        # The DevTools server may answer before the first page exists (a busy computer).
        target = wait_for(first_page, lambda found: True, timeout=60)
        assert target is not None, f"{program} opened no page"
        devtools = DevTools(target["webSocketDebuggerUrl"])
        devtools.call("Page.enable")
        try:
            yield devtools
        finally:
            devtools.close()
    finally:
        browser.terminate()
        try:
            browser.wait(timeout=10)
        except subprocess.TimeoutExpired:
            browser.kill()


# The data the page shows ----------------------------------------------------------------


def _record(recordings: Path, decoder: KaitaiDecoder) -> Path:
    """A recorded (ended) session of 40 demo messages: messages 20 to 24 warned about
    (a sample value above 10), message 15 cut off (a decode error)."""
    rules_file = recordings.parent / "browser.rules.ini"
    rules_file.write_text("[samples[*].value]\nmax = 10\n", encoding="utf-8")
    rules = load_rules(rules_file)
    writer = SessionWriter(recordings / f"{PLAIN_PROTOCOL}@6000", 6000, 100, clock=lambda: START,
                           parser_module=Path(DEMO_PARSER_PATH),
                           describe=lambda: {"rules": [describe_rule(rule) for rule in rules]})
    writer.start()
    evaluator = RuleEvaluator(rules)
    for n in range(MESSAGES):
        samples = [DemoSample(value=n // 5, x=0.5)] + ([DemoSample(channel=3, value=11)] if 20 <= n < 25 else [])
        payload = build_message(sequence=n, samples=tuple(samples))
        if n == 15:
            payload = payload[:12]
        writer.submit(process_packet(RawPacket(payload, START + timedelta(seconds=n / 4), "192.0.2.1", 4000),
                                     decoder, evaluator))
    assert writer.stop(60)  # a shared CI machine can be busy for seconds
    assert writer.session_directory is not None
    return writer.session_directory


@pytest.fixture
def served(prepared: DataFolder, demo_decoder: KaitaiDecoder) -> Iterator[tuple[ReportServer, Path]]:
    """``sirr report`` on the data folder's recordings, which hold one recorded session."""
    recordings = prepared.root / "recordings"
    recordings.mkdir(exist_ok=True)
    session = _record(recordings, demo_decoder)
    server = ReportServer(recordings)
    server.start()
    try:
        yield server, session
    finally:
        server.stop()


def _check_layout(shown: dict[str, Any]) -> None:
    width, height, inner_width, inner_height = shown["scroll"]
    assert height <= inner_height and width <= inner_width, f"the page scrolls: {shown['scroll']}"
    assert abs(shown["barBottom"] - inner_height) < 1, f"the status bar is not at the bottom: {shown}"
    assert shown["problems"] == [], shown["problems"]


def _check_session(shown: dict[str, Any], count: int) -> None:
    assert shown["screen"] == "session", shown
    assert shown["message"] == "", f"the page shows an error: {shown['message']}"
    assert shown["rows"] > 0, shown
    assert f"{count} messages" in shown["info"], shown["info"]


# The cases ------------------------------------------------------------------------------


@pytest.mark.parametrize(("width", "height"), SIZES, ids=[f"{w}x{h}" for w, h in SIZES])
def test_a_recorded_session_opens(page: DevTools, served: tuple[ReportServer, Path], width: int, height: int) -> None:
    server, session = served
    page.open(server.url(session), width, height)
    shown = page.wait_for(f"(s => (s.rows > 0 || s.message) && s)({PAGE_STATE})") or page.page_state()
    _check_session(shown, MESSAGES)
    assert "ended properly" in shown["info"]
    # The first anomaly is selected: the cut-off message 16 (an error) comes before the warnings.
    assert page.evaluate("document.querySelector('#list-inner .row.selected').textContent").startswith("#16 ")
    _check_layout(shown)


@pytest.mark.parametrize(("width", "height"), SIZES, ids=[f"{w}x{h}" for w, h in SIZES])
def test_a_recorded_session_opens_with_a_chart(page: DevTools, served: tuple[ReportServer, Path],
                                               width: int, height: int) -> None:
    server, session = served
    page.open(server.url(session) + "&chart=header.sequence", width, height)
    page.wait_for("state.chart && state.chart.result || !document.getElementById('message').hidden")
    shown = page.page_state()
    _check_session(shown, MESSAGES)
    assert shown["changesShown"] and shown["chart"] == {"path": "header.sequence", "ready": True}, shown
    _check_layout(shown)


def test_the_recordings_list(page: DevTools, served: tuple[ReportServer, Path]) -> None:
    server, session = served
    page.open(server.url(), 1090, 760)
    shown = page.page_state()
    assert shown["screen"] == "listing" and shown["message"] == "" and shown["listing"] == 1, shown
    _check_layout(shown)
    page.open(server.url(session.parent), 1090, 760)  # the sessions of the config
    shown = page.page_state()
    assert shown["screen"] == "listing" and shown["message"] == "" and shown["listing"] == 1, shown
    _check_layout(shown)


def test_the_monitor_screen(page: DevTools, served: tuple[ReportServer, Path]) -> None:
    server, _ = served
    page.open(server.url(), 1090, 760)
    page.evaluate("document.getElementById('monitor-button').click()")
    shown = page.wait_for(f"(s => (s.screen === 'monitor' && s.monitor > 0 || s.message) && s)({PAGE_STATE})") or page.page_state()
    assert shown["screen"] == "monitor" and shown["monitor"] > 0 and shown["message"] == "", shown
    _check_layout(shown)


def test_a_running_session_is_shown_live(page: DevTools, prepared: DataFolder) -> None:
    """A run started as ``sirr run`` starts it (in this process): the page follows it."""
    app = MonitorApp.create(make_run(prepared, PLAIN_PROTOCOL, free_udp_port()))
    group = MonitorGroup([app])
    group.start()
    watcher = StopWatcher(prepared, [app], group)  # the running file, as ``sirr run`` writes it
    server = ReportServer(prepared.root / "recordings")
    server.start()
    try:
        host, port = app.receiver.address

        def send(first: int, count: int) -> None:
            udp_test_sender.send(host, port, iter([build_message(sequence=n) for n in range(first, first + count)]),
                                 rate=1000, count=0)

        def recorded() -> int:
            session = app.writer.session_directory
            try:
                return len(SessionReader(session)) if session is not None and (session / "session.json").is_file() else 0
            except OSError:  # a file the writer replaces (Windows refuses it for a moment)
                return 0

        send(0, 5)
        assert wait_until(lambda: recorded() == 5, timeout=60)
        session = app.writer.session_directory
        assert session is not None
        page.open(server.url(session), 1090, 760)
        shown = page.wait_for(f"(s => (s.rows > 0 || s.message) && s)({PAGE_STATE})") or page.page_state()
        _check_session(shown, 5)
        assert "running" in shown["info"] and shown["follow"] == "Follow", shown
        _check_layout(shown)
        send(5, 5)  # the page asks for new messages every second and follows the newest
        shown = page.wait_for(f"(s => (s.info.includes('10 messages') || s.message) && s)({PAGE_STATE})") \
            or page.page_state()
        _check_session(shown, 10)
        assert page.evaluate("document.querySelector('#list-inner .row.selected').textContent").startswith("#10 ")
    finally:
        server.stop()
        watcher.close()
        group.stop()



# answers with a limit, in the browser viewer and in the VS Code pages ---------

VSCODE = Path(__file__).resolve().parent.parent / "vscode"


def _small_pages(monkeypatch: pytest.MonkeyPatch) -> None:
    """Small pages, so that a page loads a rule's messages and a chart's changes in many."""
    from sirr.report import queries

    for name, value in (("HITS_LATEST", 2), ("HITS_PAGE", 3), ("CHART_LIST", 4), ("CHART_PAGE", 3), ("CHANGED_PAGE", 5)):
        monkeypatch.setattr(queries, name, value)


def test_the_viewer_loads_a_rules_messages_and_a_charts_changes_in_pages(
        page: DevTools, served: tuple[ReportServer, Path], monkeypatch: pytest.MonkeyPatch) -> None:
    server, session = served
    _small_pages(monkeypatch)
    page.open(server.url(session) + "&chart=header.sequence", 1400, 900)
    assert page.wait_for("state.chart && state.chart.result && state.ruleHits.length > 0")
    changes = page.evaluate("[state.chart.result.changes.list.length, state.chart.result.changes.listFrom,"
                            " state.chart.result.changes.changed.reduce((a, b) => a + b, 0)]")
    assert changes == [38, 0, 38]  # every change listed and marked (16 is compared with 14), in pages
    page.evaluate("applyRuleFilter(state.ruleHits.find(h => h.field === 'samples[1].value').id)")
    assert page.wait_for("state.ruleFilter && state.ruleFilter.messages.size === 5 && state.rows.length === 5")
    assert page.evaluate("state.rows") == [20, 21, 22, 23, 24]


def _webview(page: DevTools, server: ReportServer, script: str, css: str, body: str, delay_ms: int = 0) -> None:
    """A VS Code webview page in the browser: its script with ``acquireVsCodeApi`` answered as
    the extension answers it (``call`` goes to the report server); what it posts otherwise
    is kept in ``window.posted``, the calls in ``window.calls``. ``delay_ms``: each answer
    comes up to so late (at random), so that answers overtake each other."""
    # A page of the server's origin without the viewer's script policy: an answer of the API.
    page.call("Emulation.setDeviceMetricsOverride", width=1200, height=800, deviceScaleFactor=1, mobile=False)
    page.call("Page.navigate", url=f"http://127.0.0.1:{server.port}/api/running?token={server.token}")
    assert page.wait_for("document.readyState === 'complete' && location.pathname === '/api/running'")
    host = """
window.posted = []; window.calls = [];
window.addEventListener("error", e => window.posted.push({ type: "page error", text: String(e.message) }));
window.addEventListener("unhandledrejection", e => window.posted.push({ type: "page error", text: String(e.reason && e.reason.stack || e.reason) }));
window.acquireVsCodeApi = () => ({ getState: () => ({}), setState(s) { window.vsState = s; }, postMessage: async m => {
  if (m.type !== "call") { window.posted.push(m); return; }
  window.calls.push({ name: m.name, hidden: Boolean(window.hiddenNow) });
  if (DELAY) await new Promise(resolve => setTimeout(resolve, Math.random() * DELAY));
  const url = new URL(`/api/${m.name}`, location.origin);
  for (const [k, v] of Object.entries({ ...(m.query || {}), token: TOKEN })) url.searchParams.set(k, String(v));
  try {
    const r = await fetch(url);
    if (!r.ok) throw new Error(await r.text());
    const data = m.as === "bytes" ? await r.arrayBuffer() : m.as === "text" ? await r.text() : await r.json();
    window.postMessage({ type: "reply", id: m.id, ok: true, data });
  } catch (error) { window.postMessage({ type: "reply", id: m.id, ok: false, error: String(error.message || error) }); }
}});""".replace("TOKEN", json.dumps(server.token)).replace("DELAY", str(delay_ms))
    page.evaluate(f"""(() => {{
      document.head.innerHTML = '<style>' + {json.dumps(css)} + '</style>';
      document.body.innerHTML = {json.dumps(body)};
      for (const code of [{json.dumps(host)}, {json.dumps(script)}]) {{
        const element = document.createElement('script'); element.textContent = code; document.body.append(element);
      }}
    }})()""")
    assert page.wait_for("window.posted.some(m => m.type === 'ready')")


def _session_tab(page: DevTools, server: ReportServer, path: str, rule_limit: int | None = None,
                 delay_ms: int = 0) -> None:
    source = (VSCODE / "src" / "session.js").read_text(encoding="utf-8")
    body = source[source.index("<body>") + len("<body>"):source.index("<script nonce")]
    no_menu = re.search(r"const NO_MENU = `(.*)`;", source)  # the template's one constant
    assert no_menu is not None
    body = body.replace("${NO_MENU}", no_menu.group(1))
    find_box = re.search(r"const FIND_BOX = `(.*?)`;", source, re.S)  # the search box
    assert find_box is not None
    body = body.replace("${FIND_BOX}", find_box.group(1))
    script = (VSCODE / "media" / "session.js").read_text(encoding="utf-8")
    if rule_limit is not None:  # a small limit of the messages kept of a rule
        assert "const RULE_LIMIT = 1000000;" in script
        script = script.replace("const RULE_LIMIT = 1000000;", f"const RULE_LIMIT = {rule_limit};")
    look = (VSCODE / "media" / "look.js").read_text(encoding="utf-8")  # loaded first
    _webview(page, server, look + "\n" + script, (VSCODE / "media" / "session.css").read_text(encoding="utf-8"), body,
             delay_ms)
    page.evaluate(f"window.postMessage({{type: 'open', path: {json.dumps(path)}, title: 't'}})")


SHOWN = "[...document.querySelectorAll('#spacer .row')].map(r => Number(r.dataset.n))"
# The tab keeps one line of the rule hits; their list goes to the extension (the Rule
# hits view of SIRR Details), which asks the tab for a rule's messages with the command "hit".
HITS = "(window.posted.filter(m => m.type === 'hits').pop() || {hits: [], rule: null})"
ONE_HIT = f"{HITS}.hits.length === 1 && !!document.querySelector('#hits .hitline')"
CHOOSE_HIT = f"window.postMessage({{type: 'command', name: 'hit', arg: {HITS}.hits[0].id}})"
LISTED = "Math.round(parseFloat(document.getElementById('spacer').style.height) / 20)"


def test_the_vscode_session_tab_shows_all_messages_of_a_rule(
        page: DevTools, served: tuple[ReportServer, Path], monkeypatch: pytest.MonkeyPatch) -> None:
    """The VS Code session tab (media/session.js) in the browser: a rule of the Rule hits list,
    and a section of a rules file (as its CodeLens asks), shows every message, from pages."""
    server, session = served
    _small_pages(monkeypatch)
    _session_tab(page, server, session.relative_to(server.root).as_posix())
    assert page.wait_for(ONE_HIT)
    page.evaluate(CHOOSE_HIT)
    assert page.wait_for(f"{LISTED} === 5")
    assert page.evaluate(SHOWN) == [20, 21, 22, 23, 24]
    page.evaluate("window.postMessage({type: 'command', name: 'rules', arg: {label: 'samples[*].value', field: 'samples[*].value', when: ''}})")
    assert page.wait_for(f"{LISTED} === 5 && document.querySelector('.chip.rule').textContent.includes('samples[*].value')")
    page.evaluate("window.postMessage({type: 'command', name: 'rule', arg: null})")
    assert page.wait_for(f"{LISTED} === {MESSAGES}")


def test_the_vscode_session_tab_keeps_the_latest_messages_of_a_rule(
        page: DevTools, served: tuple[ReportServer, Path], monkeypatch: pytest.MonkeyPatch) -> None:
    """Review: a rule with more messages than the tab keeps (here 3 of 5): the
    latest ones are shown, the tab says so, and n/N do not go past them."""
    server, session = served
    _small_pages(monkeypatch)
    _session_tab(page, server, session.relative_to(server.root).as_posix(), rule_limit=3)
    assert page.wait_for(ONE_HIT)
    page.evaluate(CHOOSE_HIT)
    assert page.wait_for(f"{LISTED} === 3 && !!document.getElementById('ruleNote')")
    assert page.evaluate(SHOWN) == [22, 23, 24]
    assert page.evaluate("document.getElementById('ruleNote').textContent") == "the latest 3 of 5 messages of this rule"
    page.evaluate("window.postMessage({type: 'command', name: 'select', arg: 22})")
    page.evaluate("window.postMessage({type: 'command', name: 'prev'})")  # nothing before the first kept
    assert page.wait_for("window.posted.some(m => m.type === 'info' && /No anomaly before/.test(m.text))")


def test_the_vscode_session_tab_follows_a_rule_while_live(page: DevTools, prepared: DataFolder,
                                                          demo_decoder: KaitaiDecoder,
                                                          monkeypatch: pytest.MonkeyPatch) -> None:
    """A running session: the messages of the rule chosen grow with it."""
    _small_pages(monkeypatch)
    recordings = prepared.root / "recordings"
    name = f"{PLAIN_PROTOCOL}@6001"
    running = prepared.root / ".running"
    running.mkdir(exist_ok=True)
    (running / f"{name}.json").write_text("{}", encoding="utf-8")
    rules_file = recordings.parent / "live.rules.ini"
    rules_file.write_text("[samples[*].value]\nmax = 10\n", encoding="utf-8")
    rules = load_rules(rules_file)
    written = [0]
    writer = SessionWriter(recordings / name, 100_000, 1000, parser_module=Path(DEMO_PARSER_PATH),
                           describe=lambda: {"rules": [describe_rule(rule) for rule in rules]},
                           on_written=lambda path, count: written.__setitem__(0, written[0] + count))
    writer.start()
    evaluator = RuleEvaluator(rules)

    def send(first: int, count: int) -> None:
        for n in range(first, first + count):
            payload = build_message(sequence=n, samples=(DemoSample(value=11 if n % 4 == 0 else 1),))
            writer.submit(process_packet(RawPacket(payload, datetime.now(timezone.utc), "192.0.2.1", 4000),
                                         demo_decoder, evaluator))
        assert wait_until(lambda: written[0] == first + count, 60)

    server = ReportServer(recordings)
    server.start()
    try:
        send(0, 20)
        assert writer.session_directory is not None
        _session_tab(page, server, writer.session_directory.relative_to(recordings).as_posix())
        assert page.wait_for(ONE_HIT)
        # Anomalies (a) on a live tab that follows must not throw the list to the top with the
        # first anomaly selected and end following. It keeps following: the latest anomaly
        # (16: every fourth message warns), no "↓ new" pill; and All again: the latest message.
        selected = "(() => { const s = window.posted.filter(m => m.type === 'state'); return s.length ? s[s.length - 1].sel : -1; })()"
        assert page.wait_for(f"{selected} === 19")
        page.evaluate("document.dispatchEvent(new KeyboardEvent('keydown', {key: 'a'}))")
        assert page.wait_for(f"{selected} === 16 && {LISTED} === 5")
        assert page.evaluate("document.getElementById('pill').hidden") is True
        page.evaluate("document.dispatchEvent(new KeyboardEvent('keydown', {key: 'a'}))")
        assert page.wait_for(f"{selected} === 19 && {LISTED} === 20")
        assert page.evaluate("document.getElementById('pill').hidden") is True
        page.evaluate(CHOOSE_HIT)
        assert page.wait_for(f"{LISTED} === 5")
        send(20, 20)  # five more hits: the tab asks for them about once a second
        assert page.wait_for(f"{LISTED} === 10"), page.evaluate(SHOWN)
        assert page.evaluate("document.querySelector('#hits .hitline .lb').textContent").startswith("⚠ ")  # one rule: no "+N more"
        assert "more" not in page.evaluate("document.querySelector('#hits .hitline .lb').textContent")
        # a value filter grows with the session too; its new messages come in the looks
        page.evaluate("window.postMessage({type: 'command', name: 'valueFilter',"
                      " arg: {field: 'samples[0].value', value: '1', label: 'samples[0].value = 1'}})")
        assert page.wait_for(f"{LISTED} === 30 && document.getElementById('ruleNote').textContent === '30 messages'")
        asked = page.evaluate("window.calls.filter(c => c.name === 'value-matches').length")
        send(40, 20)
        assert page.wait_for(f"{LISTED} === 45"), page.evaluate(SHOWN)
        assert page.evaluate("window.calls.filter(c => c.name === 'value-matches').length") == asked
    finally:
        server.stop()
        writer.stop(60)


def test_the_vscode_field_panel_lists_and_marks_every_change(
        page: DevTools, served: tuple[ReportServer, Path], monkeypatch: pytest.MonkeyPatch) -> None:
    """The Field panel (media/field.js): the latest changes, older ones on request, and every
    change's message for As anomalies, from pages."""
    server, session = served
    _small_pages(monkeypatch)
    source = (VSCODE / "src" / "field.js").read_text(encoding="utf-8")
    body = source[source.index("<body>") + len("<body>"):source.index("<script nonce")]
    _webview(page, server, (VSCODE / "media" / "field.js").read_text(encoding="utf-8"),
             (VSCODE / "media" / "field.css").read_text(encoding="utf-8"), body)
    path = session.relative_to(server.root).as_posix()
    page.evaluate(f"window.postMessage({{type: 'show', path: {json.dumps(path)}, field: 'header.sequence', view: 'chart', title: 't'}})")
    listed = "[...document.querySelectorAll('#cspace .ci[data-n]')].map(r => Number(r.dataset.n))"
    assert page.wait_for(f"{listed}.length === 4")
    assert page.evaluate(listed) == [36, 37, 38, 39]
    assert "the latest 4 are listed" in page.evaluate("document.getElementById('chh').textContent")
    for count in (7, 10):  # older changes, a page at a time (16 is compared with 14: 15 cut off)
        page.evaluate("document.querySelector('#cspace .ci.older').click()")
        assert page.wait_for(f"{listed}.length === {count}"), page.evaluate(listed)
    assert page.evaluate(listed)[:3] == [30, 31, 32]
    page.evaluate("document.querySelector('[data-a=\"delta\"]').click()")
    assert page.wait_for("window.posted.some(m => m.type === 'delta')")
    delta = page.evaluate("window.posted.find(m => m.type === 'delta')")
    assert delta["on"] is True and delta["changed"] == [n for n in range(1, MESSAGES) if n != 15]


# one request for each look, tabs that wait ---------------------------------


def _live_writer(recordings: Path, name: str, data_root: Path, **limits: int) -> tuple[SessionWriter, list[int]]:
    running = data_root / ".running"
    running.mkdir(exist_ok=True)
    (running / f"{name}.json").write_text("{}", encoding="utf-8")
    written = [0]
    writer = SessionWriter(recordings / name, limits.get("max_file_bytes", 100_000), 1000,
                           max_total_bytes=limits.get("max_total_bytes", 0), parser_module=Path(DEMO_PARSER_PATH),
                           on_written=lambda path, count: written.__setitem__(0, written[0] + count))
    writer.start()
    return writer, written


def _reader(session: Path) -> SessionReader:
    """A reader of a session the writer records now. Read again while one of its files cannot
    be opened: on Windows a file being replaced, or removed for the disk limit while another
    reader (the report server) still has it open, refuses to open for a moment."""
    def read() -> SessionReader | None:
        try:
            return SessionReader(session)
        except OSError:
            return None

    reader = wait_for(read, lambda found: True, timeout=60)
    assert reader is not None, f"{session} could not be read"
    return reader


def _remove(path: Path) -> None:
    """Remove a file the report server may have open for a moment (Windows refuses that)."""
    def removed() -> bool:
        try:
            path.unlink()
        except PermissionError:
            return False
        return True

    assert wait_until(removed, timeout=60), f"{path} could not be removed"


def _send_to(writer: SessionWriter, written: list[int], decoder: KaitaiDecoder, first: int, count: int) -> None:
    evaluator = RuleEvaluator([])
    for n in range(first, first + count):
        payload = build_message(sequence=n, samples=(DemoSample(value=n % 7),))
        writer.submit(process_packet(RawPacket(payload, datetime.now(timezone.utc), "192.0.2.1", 4000), decoder, evaluator))
    assert wait_until(lambda: written[0] == first + count, 60)


# The rows drawn, with the times the page shows, and the times of the same messages in the index.
ROW_TIMES = """(async () => {
  const rows = [...document.querySelectorAll('#spacer .row')].map(r => [Number(r.dataset.n), r.querySelector('.t').textContent]);
  const url = new URL('/api/index', location.origin);
  url.searchParams.set('path', PATH); url.searchParams.set('token', TOKEN);
  const buffer = await (await fetch(url)).arrayBuffer(), count = buffer.byteLength / 13, ts = new Float64Array(buffer, 0, count);
  return { rows, real: rows.map(([n]) => n < count ? timeText(ts[n]) : null), count };
})()"""


def test_the_vscode_session_tab_hidden_and_shown_loses_no_message(page: DevTools, prepared: DataFolder,
                                                                   demo_decoder: KaitaiDecoder) -> None:
    """The session tab with the real server while the session grows and its oldest data files
    are removed for the disk limit (the messages numbered again): hidden, it does not look;
    hidden and shown quickly, with answers that come late and overtake each other, it ends with
    every message once, the times of the index, and the latest message selected."""
    recordings = prepared.root / "recordings"
    name = f"{PLAIN_PROTOCOL}@6002"
    writer, written = _live_writer(recordings, name, prepared.root, max_file_bytes=2500, max_total_bytes=9000)
    server = ReportServer(recordings)
    server.start()
    try:
        _send_to(writer, written, demo_decoder, 0, 30)
        assert writer.session_directory is not None
        session = writer.session_directory
        path = session.relative_to(recordings).as_posix()
        _session_tab(page, server, path, delay_ms=120)
        count = len(_reader(session))
        assert page.wait_for(f"{LISTED} === {count}"), \
            (page.evaluate(LISTED), count, page.evaluate("document.getElementById('spacer').textContent"))
        sent = 30
        for round_ in range(8):
            page.evaluate("window.postMessage({type: 'visible', visible: false})")
            time.sleep(0.25)  # the look in progress ends
            page.evaluate("window.hiddenNow = true")
            _send_to(writer, written, demo_decoder, sent, 15)
            sent += 15
            time.sleep(0.3)
            assert not page.evaluate("window.calls.filter(c => c.hidden && c.name === 'live').length"), round_
            page.evaluate("window.hiddenNow = false; window.postMessage({type: 'visible', visible: true})")
            time.sleep(0.02 * round_)
            page.evaluate("window.postMessage({type: 'visible', visible: false}); window.postMessage({type: 'visible', visible: true})")
        assert data_files(session)[0][0] > 1  # numbered again on the way
        count = len(_reader(session))
        assert page.wait_for(f"{LISTED} === {count} && document.getElementById('msgTitle').textContent === 'Message #{count}'",), (page.evaluate(LISTED), count)
        shown = page.evaluate(ROW_TIMES.replace("PATH", json.dumps(path)).replace("TOKEN", json.dumps(server.token)))
        numbers = [n for n, _ in shown["rows"]]
        assert shown["count"] == count and numbers == list(range(count - len(numbers), count)) and len(numbers) > 5
        assert [text for _, text in shown["rows"]] == shown["real"]
        state = [m for m in page.evaluate("window.posted") if m.get("type") == "state"][-1]
        assert state["count"] == count and state["first"] == data_files(session)[0][0]
    finally:
        server.stop()
        writer.stop(60)


def test_the_vscode_together_tab_looks_at_its_sessions_in_one_request(page: DevTools, prepared: DataFolder,
                                                                      demo_decoder: KaitaiDecoder) -> None:
    """Together (media/together.js): one request /api/live for a session recorded now and one
    that ended; the latest message of each in its column; none while hidden."""
    recordings = prepared.root / "recordings"
    ended = _record(recordings, demo_decoder)
    writer, written = _live_writer(recordings, f"{PLAIN_PROTOCOL}@6003", prepared.root)
    server = ReportServer(recordings)
    server.start()
    try:
        _send_to(writer, written, demo_decoder, 0, 10)
        assert writer.session_directory is not None
        paths = [ended.relative_to(recordings).as_posix(), writer.session_directory.relative_to(recordings).as_posix()]
        source = (VSCODE / "src" / "together.js").read_text(encoding="utf-8")
        body = source[source.index("<body><div") + len("<body>"):source.index("<script nonce")]
        css = "".join((VSCODE / "media" / name).read_text(encoding="utf-8") for name in ("session.css", "together.css"))
        script = (VSCODE / "media" / "look.js").read_text(encoding="utf-8") + "\n" + \
            (VSCODE / "media" / "together.js").read_text(encoding="utf-8")
        _webview(page, server, script, css, body, delay_ms=60)
        page.evaluate(f"window.postMessage({{type: 'open', paths: {json.dumps(paths)}, title: 't · live', live: true}})")
        rows = "document.querySelectorAll('#spacer .trow').length"
        assert page.wait_for(f"{LISTED} === {MESSAGES + 10} && document.querySelectorAll('#cols .col').length === 2")
        _send_to(writer, written, demo_decoder, 10, 5)
        assert page.wait_for(f"{LISTED} === {MESSAGES + 15} && document.getElementById('cols').textContent.includes('#15')")
        assert page.evaluate(rows) > 0
        assert page.wait_for("window.calls.filter(c => c.name === 'live').length > 3")  # 12.5 looks a second
        calls = page.evaluate("window.calls.map(c => c.name)")
        assert calls.count("live") > 3 and "session" not in calls and "index" not in calls, (calls, page.evaluate("window.posted"))
        assert calls.count("message") <= 2  # the column of the ended session; the live one from the look
        page.evaluate("window.postMessage({type: 'visible', visible: false})")
        time.sleep(0.3)
        before = page.evaluate("window.calls.length")
        _send_to(writer, written, demo_decoder, 15, 5)
        time.sleep(0.4)
        assert page.evaluate("window.calls.length") == before  # hidden: no look
        page.evaluate("window.postMessage({type: 'visible', visible: true})")
        assert page.wait_for(f"{LISTED} === {MESSAGES + 20}")
    finally:
        server.stop()
        writer.stop(60)


# drawing in the webview -----------------------------------------------------

# The page-side time of a look (taking the answer and drawing it: "page" of the look-times line,
# median over about 5 s) at 1,000,000 messages is within FACTOR of the time at 20,000. Times
# below FLOOR_MS count as FLOOR_MS: a look that draws a few new rows takes 1 to 3 ms here, and
# a busy computer adds a few ms of noise. Before the drawing was reworked, the look at 1,000,000 messages
# (a warning on every 10th) took 14 ms in VS Code: the counts and the timeline went over every
# message at each look; that is above FACTOR × FLOOR_MS.
PAGE_FACTOR, PAGE_FLOOR_MS = 3.0, 3.0
PAGE_SHORT, PAGE_LONG = 20_000, 1_000_000


def _page_time(page: DevTools, count: int) -> tuple[float, str]:
    """The median page time of the looks of about 5 s, once the tab has `count` messages and follows live."""
    assert page.wait_for(f"(t => t && Number(t.replace(/[^0-9]/g, '')) >= {count})"
                         "(document.getElementById('msgTitle').textContent)", timeout=90), \
        page.evaluate("document.getElementById('msgTitle').textContent")
    page.evaluate("window.postMessage({type: 'lookTimes', on: true})")
    lines = "window.posted.filter(m => m.type === 'lookTimes').map(m => m.line)"
    assert page.wait_for(f"{lines}.length >= 2"), page.evaluate(lines)
    line = page.evaluate(lines)[1]  # the second: five seconds that started with all messages drawn
    match = re.search(r"· page ([0-9.]+) ms", line)
    assert match and "newest row" in line, line
    return float(match.group(1)), line


@pytest.mark.performance
def test_the_page_time_of_a_look_does_not_grow_with_the_session(page: DevTools, tmp_path: Path) -> None:
    """The session tab (media/session.js) in a headless Chromium with the real report server,
    following a live session that grows at 100 messages a second: the time the page needs for a
    look at 1,000,000 messages is within a factor of 3 of the time at 20,000 (floor 3 ms)."""
    from benchmark_live import Recording, message_results

    recording = Recording(tmp_path, "demo@6100")
    plain, warned = message_results(8, False), message_results(8, True)
    recording._results = [warned[i] if i % 10 == 0 else plain[i] for i in range(len(plain))]  # a warning on every 10th
    server = ReportServer(tmp_path / "recordings")
    server.start()
    try:
        times = {}
        for count in (PAGE_SHORT, PAGE_LONG):
            page.call("Page.navigate", url="about:blank")  # no tab looks while the session is filled
            recording.fill(count)
            with recording.feeding(100):
                _session_tab(page, server, recording.path)
                times[count] = _page_time(page, count)
        (short, short_line), (long, long_line) = times[PAGE_SHORT], times[PAGE_LONG]
        assert max(long, PAGE_FLOOR_MS) <= PAGE_FACTOR * max(short, PAGE_FLOOR_MS), (short_line, long_line)
    finally:
        server.stop()
        recording.stop()


# a removal for the disk limit ------------------------------------------------

# The drawn rows: their time text and where they are on the screen; the selected row; the
# selected message's sequence; the count in the bar.
SHOWN_ROWS = """(() => {
  const rows = [...document.querySelectorAll('#spacer .row')].map(r => [r.querySelector('.t').textContent, Math.round(r.getBoundingClientRect().top)]);
  const sel = document.querySelector('#spacer .row.sel'), seq = document.querySelector('#msg [data-path="header.sequence"] .v');
  return { rows, sel: sel ? sel.querySelector('.t').textContent : null, n: sel ? Number(sel.dataset.n) : null,
           seq: seq ? seq.textContent : null, title: document.getElementById('msgTitle').textContent,
           count: document.querySelector('#bar [data-num="count"]').textContent,
           note: (document.getElementById('removedNote') || {}).textContent || null };
})()"""


def test_the_vscode_session_tab_moves_its_numbers_at_a_removal(page: DevTools, prepared: DataFolder,
                                                               demo_decoder: KaitaiDecoder) -> None:
    """The session tab with the real server while the oldest data files are removed for the disk
    limit (34 messages a data file, 4 kept): paused, it keeps its selected message and the rows it
    shows where they were across two removals (their numbers move down); following, it keeps
    following; the count on the screen is the session's."""
    recordings = prepared.root / "recordings"
    name = f"{PLAIN_PROTOCOL}@6004"
    writer, written = _live_writer(recordings, name, prepared.root, max_file_bytes=6000, max_total_bytes=30000)
    server = ReportServer(recordings)
    server.start()
    start = datetime.now(timezone.utc)
    sent = [0]
    evaluator = RuleEvaluator([])

    def send(count: int, chunk: int = 8) -> None:  # in chunks, so that the server sees each data file whole
        for _ in range(0, count, chunk):
            for n in range(sent[0], sent[0] + chunk):
                payload = build_message(sequence=n, samples=(DemoSample(value=n % 7),))
                writer.submit(process_packet(RawPacket(payload, start + timedelta(milliseconds=10 * n), "192.0.2.1", 4000),
                                             demo_decoder, evaluator))
            sent[0] += chunk
            assert wait_until(lambda: written[0] == sent[0], 60)
            time.sleep(0.25)

    try:
        send(120)
        assert writer.session_directory is not None
        session = writer.session_directory
        path = session.relative_to(recordings).as_posix()
        _session_tab(page, server, path)
        count = len(_reader(session))
        assert page.wait_for(f"{LISTED} === {count}"), (page.evaluate(LISTED), count)
        reader = _reader(session)
        last = reader.part_range(reader.parts - 1)[0]
        first_file = data_files(session)[0][0]
        page.evaluate(f"window.postMessage({{type: 'command', name: 'select', arg: {last + 2}}})")  # paused
        assert page.wait_for(f"document.getElementById('msgTitle').textContent === 'Message #{last + 3}'"
                             " && !!document.querySelector('#msg [data-path=\"header.sequence\"]')")
        before = page.evaluate(SHOWN_ROWS)
        assert before["seq"] == str(last + 2) and before["n"] == last + 2  # (nothing removed yet)
        gone = reader.part_range(1)[1]  # the messages of the two oldest data files
        while data_files(session)[0][0] < first_file + 2:  # two removals
            send(8)
        count = len(_reader(session))
        assert page.wait_for(f"{LISTED} === {count}"), (page.evaluate(LISTED), count)
        assert page.wait_for(f"document.querySelector('#bar [data-num=\"count\"]').textContent === '{count:,}'")
        after = page.evaluate(SHOWN_ROWS)
        assert after["sel"] == before["sel"] and after["seq"] == before["seq"], (before, after)  # the same message
        assert before["n"] - after["n"] == gone and after["title"] == f"Message #{after['n'] + 1}", (gone, after)
        top_before = dict(before["rows"])
        moved = [(text, top) for text, top in after["rows"] if text in top_before]
        assert len(moved) >= 20 and all(top == top_before[text] for text, top in moved), (before["rows"], after["rows"])
        assert after["note"] is None
        # Following live: it keeps following across a removal.
        page.evaluate("window.postMessage({type: 'command', name: 'follow'})")
        first_file = data_files(session)[0][0]
        while data_files(session)[0][0] < first_file + 1:
            send(8)
        count = len(_reader(session))
        assert page.wait_for(f"{LISTED} === {count} && document.getElementById('msgTitle').textContent === 'Message #{count}'",), (page.evaluate(LISTED), count, page.evaluate(SHOWN_ROWS))
        shown = page.evaluate(SHOWN_ROWS)
        assert shown["count"] == f"{count:,}" and shown["seq"] == str(sent[0] - 1)
        # Paused on a message of the oldest data file: it is removed; the tab says so in plain
        # words and selects the first message left.
        page.evaluate("window.postMessage({type: 'command', name: 'select', arg: 1})")
        assert page.wait_for("document.getElementById('msgTitle').textContent === 'Message #2'")
        first_file = data_files(session)[0][0]
        while data_files(session)[0][0] < first_file + 1:
            send(8)
        assert page.wait_for("document.getElementById('msgTitle').textContent === 'Message #1' && !!document.getElementById('removedNote')",), page.evaluate(SHOWN_ROWS)
        note = page.evaluate(SHOWN_ROWS)["note"]
        assert note == "Message #2 was removed for the disk limit (with the oldest data file of the session); the first message left is selected."
        assert any(m.get("type") == "info" and note in m.get("text", "") for m in page.evaluate("window.posted"))
        errors = [m for m in page.evaluate("window.posted") if m.get("type") == "page error"]
        assert not errors, errors
    finally:
        server.stop()
        writer.stop(60)


def test_the_vscode_session_tab_jumps_to_the_changes_of_the_selected_field(
        page: DevTools, served: tuple[ReportServer, Path], monkeypatch: pytest.MonkeyPatch) -> None:
    """D-38 point 6: ] and [ go to the next and the previous change of the tab's
    selected field (/api/chart-changes in pages of 5 here), → and ← one second, Shift+→ a
    minute, Backspace back to where the last jump started, g +N and -Ns."""
    server, session = served
    _small_pages(monkeypatch)
    _session_tab(page, server, session.relative_to(server.root).as_posix())
    assert page.wait_for(f"{LISTED} === {MESSAGES}")
    selected = "(() => { const s = window.posted.filter(m => m.type === 'state'); return s.length ? s[s.length - 1].sel : -1; })()"
    note = "(() => { const n = document.getElementById('note'); return n.hidden ? '' : n.textContent; })()"

    def key(name: str, shift: bool = False, **more: bool) -> None:
        page.evaluate(f"document.dispatchEvent(new KeyboardEvent('keydown', {json.dumps({'key': name, 'shiftKey': shift, **more})}))")

    def command(name: str, arg: Any = None) -> None:
        page.evaluate(f"window.postMessage({{type: 'command', name: {json.dumps(name)}, arg: {json.dumps(arg)}}})")

    def at(n: int) -> None:
        assert page.wait_for(f"{selected} === {n}"), page.evaluate(selected)

    command("select", 13)
    at(13)
    key("]")
    assert page.wait_for(f"{note} === 'Select a field first (click it in the message panel).'")
    command("selectField", "header.sequence")  # every decoded message changes it; 15 is cut off
    key("]"); at(14)
    key("]"); at(16)
    for n in range(17, 24):  # over the pages of 5
        key("]"); at(n)
    key("["); at(22)
    command("select", 39)
    at(39)
    key("]")
    assert page.wait_for(f"{note} === 'No later change of header.sequence.'")
    command("select", 1)
    at(1)
    key("[")
    assert page.wait_for(f"{note} === 'No earlier change of header.sequence.'")
    key("]", ctrlKey=True)  # Ctrl+] is VS Code's
    time.sleep(0.3)
    at(1)
    key("]", ctrlKey=True, altKey=True)  # AltGr+9 on some European layouts (Windows)
    at(2)
    # A message every 0.25 s: one second is four messages.
    key("ArrowRight"); at(6)
    key("ArrowLeft"); at(2)
    key("ArrowRight", shift=True)
    assert page.wait_for(f"{note} === 'No message 1 min later.'")
    # Backspace: back along the places the jumps left (1 → 2 → 6 → 2: the places 1, 2, 6; before
    # them 23, where [ started; a select from the extension is not a jump).
    key("Backspace"); at(6)
    key("Backspace"); at(2)
    key("Backspace"); at(1)
    key("Backspace"); at(23)
    command("goto", "-10"); at(13)
    command("goto", "+1s"); at(17)
    command("goto", "#30"); at(29)
    key("Backspace"); at(17)


def test_the_menus_of_the_vscode_session_tab(page: DevTools, served: tuple[ReportServer, Path]) -> None:
    """D-38 point 11: each element of a menu carries its context as JSON (VS Code
    gives it to the command); a right-click on a row selects it and on a field selects the field,
    as a click; the timeline and the chips have no menu (not even Cut, Copy, Paste)."""
    server, session = served
    path = session.relative_to(server.root).as_posix()
    _session_tab(page, server, path)
    assert page.wait_for(f"{LISTED} === {MESSAGES} && {ONE_HIT}")
    context = "(el => JSON.parse(el.getAttribute('data-vscode-context')))"
    assert page.wait_for("(() => { const r = document.querySelector('#spacer .row[data-n=\"21\"]');"
                         " return r && JSON.parse(r.getAttribute('data-vscode-context')).row.includes('⚠'); })()")
    row = page.evaluate(f"{context}(document.querySelector('#spacer .row[data-n=\"21\"]'))")
    assert {k: v for k, v in row.items() if k not in ("ts", "row")} == {
        "webviewSection": "row", "session": path, "n": 21, "sirrEnded": True, "preventDefaultContextMenuItems": True}
    assert row["row"].startswith("#22\t") and row["row"].split("\t")[2].startswith("⚠ ")
    assert isinstance(row["ts"], (int, float))
    # a right-click on a row selects it, as a click
    selected = "(() => { const s = window.posted.filter(m => m.type === 'state'); return s.length ? s[s.length - 1].sel : -1; })()"
    page.evaluate("document.querySelector('#spacer .row[data-n=\"21\"] .t').dispatchEvent("
                  "new MouseEvent('contextmenu', {bubbles: true, cancelable: true}))")
    assert page.wait_for(f"{selected} === 21")
    assert page.wait_for("document.getElementById('msgTitle').textContent === 'Message #22'")
    # a field: its context, and a right-click makes it the selected field
    assert page.wait_for("!!document.querySelector('#msg [data-path=\"header.sequence\"]')")
    field = page.evaluate(f"{context}(document.querySelector('#msg [data-path=\"header.sequence\"]'))")
    assert field == {"webviewSection": "field", "session": path, "field": "header.sequence", "value": "21", "n": 21,
                     "preventDefaultContextMenuItems": True}  # n, the message shown (the value filter)
    assert page.evaluate("document.querySelectorAll('#msg .acts button').length") == \
        page.evaluate("document.querySelectorAll('#msg [data-path]').length")  # ∿ only; no ⧉
    page.evaluate("document.querySelector('#msg [data-path=\"header.sequence\"] .k').dispatchEvent("
                  "new MouseEvent('contextmenu', {bubbles: true, cancelable: true}))")
    assert page.wait_for("window.posted.some(m => m.type === 'fieldFocus' && m.path === 'header.sequence')")
    assert page.wait_for("document.querySelector('#msg [data-path=\"header.sequence\"]').classList.contains('on')")
    # a rule hit: its menu is in the Rule hits view now; the tab sends what that menu needs
    hit = page.evaluate(f"{HITS}")
    assert hit["path"] == path and hit["hits"][0]["field"] == "samples[1].value" and "maximum" in hit["hits"][0]["message"]
    assert page.evaluate("document.querySelector('#hits .hitline').hasAttribute('data-vscode-context')") is False
    page.evaluate("document.querySelector('#hits .hitline').click()")  # the line: the Rule hits view comes forward
    assert page.wait_for("window.posted.some(m => m.type === 'ruleHits')")
    # no menu on the timeline and the chips: the page keeps VS Code from showing one
    for target in ("#tl", "#bar .chip"):
        prevented = page.evaluate(f"(() => {{ const e = new MouseEvent('contextmenu', {{bubbles: true, cancelable: true}});"
                                  f" document.querySelector({json.dumps(target)}).dispatchEvent(e); return e.defaultPrevented; }})()")
        assert prevented is True, target
    assert page.evaluate(f"{context}(document.getElementById('tl'))") == {"preventDefaultContextMenuItems": True}
    assert page.evaluate(f"{context}(document.getElementById('bar'))") == {"preventDefaultContextMenuItems": True}
    # the extension asks for the message of a point of a chart in SIRR Field (Copy #N = value)
    ts = page.evaluate("JSON.parse(document.querySelector('#spacer .row[data-n=\"30\"]').getAttribute('data-vscode-context')).ts")
    page.evaluate(f"window.postMessage({{type: 'command', name: 'pointAt', arg: {{id: 7, ts: {ts} + 10}}}})")
    assert page.wait_for("window.posted.some(m => m.type === 'answer' && m.id === 7)")
    answer = page.evaluate("window.posted.find(m => m.type === 'answer' && m.id === 7).data")
    assert answer == {"n": 30, "ts": ts}


def test_the_vscode_session_tab_shows_only_the_messages_with_a_value(
        page: DevTools, served: tuple[ReportServer, Path], monkeypatch: pytest.MonkeyPatch) -> None:
    """D-38 point 11: Show only messages with this value. The extension sends the
    field, the value's JSON text and the chip's text (src/session.js, valueFilter); the list shows
    only those messages, from pages of /api/value-matches (here of 3), the chip and the count are
    in the place of the rule's, n moves inside the list, Esc clears it, and a rule chosen
    replaces it (one filter at a time)."""
    from sirr.report import queries

    server, session = served
    _small_pages(monkeypatch)
    monkeypatch.setattr(queries, "VALUE_PAGE", 3)
    _session_tab(page, server, session.relative_to(server.root).as_posix())
    assert page.wait_for(f"{LISTED} === {MESSAGES} && {ONE_HIT}")
    selected = "(() => { const s = window.posted.filter(m => m.type === 'state'); return s.length ? s[s.length - 1].sel : -1; })()"
    chip = "(() => { const c = document.querySelector('#bar .chip.rule'); return c ? c.textContent : null; })()"
    note = "(() => { const n = document.getElementById('ruleNote'); return n ? n.textContent : null; })()"
    pressed = "[...document.querySelectorAll('#bar .seg button')].map(b => b.getAttribute('aria-pressed'))"

    def key(name: str, shift: bool = False) -> None:
        page.evaluate(f"document.dispatchEvent(new KeyboardEvent('keydown', {json.dumps({'key': name, 'shiftKey': shift})}))")

    def command(name: str, arg: Any = None) -> None:
        page.evaluate(f"window.postMessage({{type: 'command', name: {json.dumps(name)}, arg: {json.dumps(arg)}}})")

    command("select", 17)
    assert page.wait_for(f"{selected} === 17")
    # Not following (a recorded session): Anomalies keeps the place in time, the nearest anomaly at
    # or before #17 (never the first of the list); All again keeps it
    key("a")
    assert page.wait_for(f"{selected} !== 17 && {LISTED} < {MESSAGES}")
    near, shown = page.evaluate(selected), page.evaluate(SHOWN)
    assert near <= 17 and near in shown and not any(near < n <= 17 for n in shown)
    key("a")
    assert page.wait_for(f"{LISTED} === {MESSAGES}") and page.evaluate(selected) == near
    command("select", 17)
    assert page.wait_for(f"{selected} === 17")
    # samples[0].value is n // 5: 3 in messages 15 to 19, and 15 is a decoding error (no fields)
    command("valueFilter", {"field": "samples[0].value", "value": "3", "label": "samples[0].value = 3"})
    assert page.wait_for(f"{LISTED} === 4 && {note} === '4 messages'")
    assert page.evaluate(SHOWN) == [16, 17, 18, 19]
    assert page.evaluate(chip) == "samples[0].value = 3 ✕" and page.evaluate(pressed) == ["false", "false"]
    assert page.evaluate(selected) == 17  # the message the value came from stays selected
    key("n"); assert page.wait_for(f"{selected} === 18")
    key("n", shift=True); assert page.wait_for(f"{selected} === 17")
    page.evaluate("document.querySelector('#bar .chip[data-a=\"kind\"][data-v=\"1\"]').click()")  # Warnings off: the list stays
    assert page.wait_for(f"{LISTED} === 4")
    key("Escape")
    assert page.wait_for(f"{LISTED} === {MESSAGES} && {chip} === null")
    assert page.evaluate(pressed) == ["true", "false"]
    # an array element: samples[1] is there only in messages 20 to 24
    command("valueFilter", {"field": "samples[1].value", "value": "11", "label": "samples[1].value = 11"})
    assert page.wait_for(f"{LISTED} === 5 && {note} === '5 messages'")
    # the message selected (17) is not in it: a message of the first page that came is (the latest, as for a rule)
    assert page.evaluate(SHOWN) == [20, 21, 22, 23, 24] and page.evaluate(selected) in (20, 21, 22, 23, 24)
    # a rule chosen replaces the value filter, and the value filter the rule
    page.evaluate(CHOOSE_HIT)
    assert page.wait_for(f"{chip} !== null && {chip}.startsWith('rule: ') && {LISTED} === 5")
    command("valueFilter", {"field": "samples[0].value", "value": "7", "label": "samples[0].value = 7"})
    assert page.wait_for(f"{chip} === 'samples[0].value = 7 ✕' && {LISTED} === 5")
    assert page.evaluate(SHOWN) == [35, 36, 37, 38, 39]
    assert page.evaluate(f"{HITS}.rule") is None  # the Rule hits view marks no rule now
    command("valueFilter", {"field": "samples[0].value", "value": "70", "label": "samples[0].value = 70"})  # never
    assert page.wait_for(f"{note} === '0 messages' && document.querySelector('#spacer .empty') !== null")
    page.evaluate("document.querySelector('#bar .chip.rule').click()")  # ✕
    assert page.wait_for(f"{LISTED} === {MESSAGES} && {chip} === null")
    calls = page.evaluate("window.calls.map(c => c.name)")
    assert "value-matches" in calls
    assert not any(m["type"] == "page error" for m in page.evaluate("window.posted"))


def test_the_vscode_session_tab_sends_its_bytes_only_while_they_are_wanted(page: DevTools, served: tuple[ReportServer, Path]) -> None:
    """D-38 point 12: while the Bytes view of SIRR Details is shown, the page
    sends the bytes of the message it shows, each message once, from its own /api/message answer
    (no request more: D-37); not the fields. Otherwise it sends nothing. The ⌗ button is gone."""
    server, session = served
    path = session.relative_to(server.root).as_posix()
    _session_tab(page, server, path)
    assert page.wait_for(f"{LISTED} === {MESSAGES} && document.getElementById('msgTitle').textContent === 'Message #1'")
    assert page.evaluate("!document.querySelector('[data-a=\"bytes\"]') && !document.body.textContent.includes('⌗')")
    sent = "window.posted.filter(m => m.type === 'message')"
    asked = "window.calls.filter(c => c.name === 'message').length"

    def command(name: str, arg: Any = None) -> None:
        page.evaluate(f"window.postMessage({{type: 'command', name: {json.dumps(name)}, arg: {json.dumps(arg)}}})")

    assert page.evaluate(f"{sent}.length") == 0
    before = page.evaluate(asked)
    command("bytesWanted", True)  # the view is shown: at once the message the tab has
    assert page.wait_for(f"{sent}.length === 1")
    first = page.evaluate(f"{sent}[0]")
    assert first["n"] == 0 and set(first["record"]) == {"payload_hex", "timestamp", "source_ip", "source_port", "decode_status", "error"}
    assert first["record"]["payload_hex"].startswith("0x")
    assert page.evaluate(asked) == before  # no request for it
    command("select", 21)
    assert page.wait_for(f"{sent}.length === 2 && {sent}[1].n === 21")
    assert page.evaluate(asked) == before + 1  # the page's own request, one for the change
    command("selectField", "header.sequence")  # drawn again, the same message: not sent again
    time.sleep(0.3)
    assert page.evaluate(f"{sent}.length") == 2
    command("bytesWanted", False)  # the view is hidden: nothing more
    command("select", 5)
    assert page.wait_for("document.getElementById('msgTitle').textContent === 'Message #6'")
    time.sleep(0.2)
    assert page.evaluate(f"{sent}.length") == 2


JSC = Path("/System/Library/Frameworks/JavaScriptCore.framework/Versions/A/Helpers/jsc")


@pytest.mark.skipif(not JSC.exists(), reason="needs JavaScriptCore's jsc (macOS)")
def test_the_rules_codelens_counts_the_hits_of_an_array_rule(served: tuple[ReportServer, Path]) -> None:
    """The CodeLens of a rules file counts a section's warnings from the "fields" of
    /api/rule-hits. The session's rules file has [samples[*].value] (max 10, five messages
    warned): the lens reads the header with helpers.js and counts what the server counts."""
    from sirr.report import queries
    _, session = served
    fields = queries.rule_hits(SessionReader(session))["fields"]
    assert fields == [{"field": "samples[*].value", "when": None, "count": 5}]
    rules = (session.parents[2] / "browser.rules.ini").read_text(encoding="utf-8")
    helpers = (VSCODE / "src" / "helpers.js").read_text(encoding="utf-8")
    language = (VSCODE / "src" / "language.js").read_text(encoding="utf-8")
    script = ("const HELPERS = (() => { const module = { exports: {} };\n" + helpers + "\nreturn module.exports; })();\n"
              "const module = { exports: {} }; const require = name => name.endsWith('helpers') ? HELPERS : {};\n" + language
              + f"\nconst L = module.exports, lines = {json.dumps(rules)}.split('\\n'), fields = {json.dumps(fields)};\n"
              "print(JSON.stringify(lines.map((l, i) => HELPERS.ruleSection(l) ? [HELPERS.ruleSection(l).path,"
              " L.ruleCount(fields, HELPERS.ruleSection(l).path, L.sectionWhen(lines, i))] : null).filter(Boolean)));")
    result = subprocess.run([str(JSC), "-e", script], capture_output=True, text=True, timeout=30)
    assert result.returncode == 0, result.stderr or result.stdout
    assert json.loads(result.stdout.strip().splitlines()[-1]) == [["samples[*].value", 5]]


def test_the_vscode_session_tab_jumps_while_live(page: DevTools, prepared: DataFolder, demo_decoder: KaitaiDecoder) -> None:
    """In a live view that follows, [ goes to the previous change of the selected
    field and stops following; ] finds the changes that came since."""
    recordings = prepared.root / "recordings"
    name = f"{PLAIN_PROTOCOL}@6004"
    writer, written = _live_writer(recordings, name, prepared.root)
    server = ReportServer(recordings)
    server.start()
    try:
        _send_to(writer, written, demo_decoder, 0, 20)
        assert writer.session_directory is not None
        _session_tab(page, server, writer.session_directory.relative_to(recordings).as_posix())
        assert page.wait_for(f"{LISTED} === 20")
        selected = "(() => { const s = window.posted.filter(m => m.type === 'state'); return s.length ? s[s.length - 1].sel : -1; })()"
        assert page.wait_for(f"{selected} === 19")
        page.evaluate("window.postMessage({type: 'command', name: 'selectField', arg: 'samples[0].value'})")  # n % 7
        page.evaluate("document.dispatchEvent(new KeyboardEvent('keydown', {key: '['}))")
        assert page.wait_for(f"{selected} === 18 && !document.getElementById('pill').hidden")  # paused
        _send_to(writer, written, demo_decoder, 20, 10)
        assert page.wait_for(f"{LISTED} === 30")
        for n in (19, 20, 21):
            page.evaluate("document.dispatchEvent(new KeyboardEvent('keydown', {key: ']'}))")
            assert page.wait_for(f"{selected} === {n}"), page.evaluate(selected)
    finally:
        server.stop()
        writer.stop(60)


def test_the_bar_of_a_vscode_live_tab(page: DevTools, prepared: DataFolder, demo_decoder: KaitaiDecoder) -> None:
    """D-38 point 4: a live tab's bar shows the rate, the time since the last
    datagram and its source; after the run's timeout (its running file, /api/running) "● LIVE"
    becomes "NO DATA 1 s" in the warning colour and goes back with the next datagram. A changed
    field stays lit for four draws of the message panel: with no new message the light goes. When
    the run has ended, the bar shows no rate."""
    recordings = prepared.root / "recordings"
    name = f"{PLAIN_PROTOCOL}@6005"
    writer, written = _live_writer(recordings, name, prepared.root)
    (prepared.root / ".running" / f"{name}.json").write_text(json.dumps({
        "name": name, "pid": os.getpid(), "protocol": PLAIN_PROTOCOL, "port": 6005, "rules_file": None, "saved": None,
        "start": datetime.now(timezone.utc).isoformat(timespec="seconds"), "command": f"sirr run {PLAIN_PROTOCOL} --port 6005",
        "no_data_timeout": 1.0}), encoding="utf-8")
    server = ReportServer(recordings)
    server.start()
    bar = "(s => document.querySelector(s) && document.querySelector(s).textContent)"
    try:
        _send_to(writer, written, demo_decoder, 0, 20)
        assert writer.session_directory is not None
        _session_tab(page, server, writer.session_directory.relative_to(recordings).as_posix())
        assert page.wait_for(f"{LISTED} === 20")
        assert page.wait_for(f"{bar}('[data-from]') === 'from 192.0.2.1:4000'"), page.evaluate("document.getElementById('bar').textContent")
        assert re.fullmatch(r"\d+\.\d msg/s", page.evaluate(f"{bar}('[data-rate]')"))
        assert page.evaluate(f"{bar}('[data-last]')").startswith("last ")
        # NO DATA after the run's timeout (1 s), in the warning colour
        assert page.wait_for(f"/^NO DATA \\d+ s$/.test({bar}('[data-live]')) && document.querySelector('[data-live]').classList.contains('nodata')",
), page.evaluate(f"{bar}('[data-live]')")
        assert page.wait_for(f"{bar}('[data-rate]') === '0.0 msg/s'")  # the window of 2 s is empty
        # the next datagram: live again; a field that changed is lit, then the light goes
        _send_to(writer, written, demo_decoder, 20, 3)
        assert page.wait_for(f"{bar}('[data-live]') === '● LIVE' && !document.querySelector('[data-live]').classList.contains('nodata')")
        assert page.wait_for(f"{LISTED} === 23 && document.getElementById('msgTitle').textContent === 'Message #23'")
        assert page.wait_for("document.querySelectorAll('#msg .f.chg').length > 0")
        assert page.wait_for("document.querySelectorAll('#msg .f.chg').length === 0", timeout=3)  # four draws, about 800 ms
        assert page.evaluate("document.getElementById('msgTitle').textContent") == "Message #23"
        # the run ends: no rate any more
        assert writer.stop(60)
        _remove(prepared.root / ".running" / f"{name}.json")
        assert page.wait_for("!document.querySelector('[data-live]') && !document.querySelector('[data-rate]')")
        assert not [m for m in page.evaluate("window.posted") if m.get("type") == "page error"]
    finally:
        server.stop()
        writer.stop(60)


def test_the_message_panel_of_a_vscode_live_tab_is_updated_in_place(page: DevTools, prepared: DataFolder,
                                                                     demo_decoder: KaitaiDecoder) -> None:
    """D-55: following a live session, the message panel keeps its rows: the row
    of a value that changes is the same element with its new text, a branch stays the same
    element, nothing is drawn again whole; a press on a branch that spans a draw (button down,
    a new message drawn, button up) opens or closes it."""
    recordings = prepared.root / "recordings"
    name = f"{PLAIN_PROTOCOL}@6006"
    writer, written = _live_writer(recordings, name, prepared.root)
    server = ReportServer(recordings)
    server.start()
    title = "document.getElementById('msgTitle').textContent"
    try:
        _send_to(writer, written, demo_decoder, 0, 20)
        assert writer.session_directory is not None
        _session_tab(page, server, writer.session_directory.relative_to(recordings).as_posix())
        assert page.wait_for(f"{title} === 'Message #20' && !!document.querySelector('#msg [data-branch=\"samples\"]')")
        page.evaluate("""(() => {
          const msg = document.getElementById('msg');
          window.R = { seq: msg.querySelector('[data-path="header.sequence"]'), samples: msg.querySelector('[data-branch="samples"]'),
                       info: msg.querySelector('.minfo'), whole: 0 };
          R.value = R.seq.querySelector('.v');
          // a draw of the whole panel removes all its rows at once
          new MutationObserver(list => { for (const m of list) if (m.removedNodes.length > 5) R.whole++; }).observe(msg, { childList: true });
        })()""")
        same = ("R.seq === document.querySelector('#msg [data-path=\"header.sequence\"]') && R.value === R.seq.querySelector('.v')"
                " && R.samples === document.querySelector('#msg [data-branch=\"samples\"]') && R.info === document.querySelector('#msg .minfo')"
                " && R.seq.isConnected && R.samples.isConnected")
        for n in range(20, 23):  # each new message: the same rows, the value changed in place
            _send_to(writer, written, demo_decoder, n, 1)
            assert page.wait_for(f"{title} === 'Message #{n + 1}' && R.value.textContent === '{n}'"), page.evaluate(title)
            assert page.evaluate(same)
        twisty = "R.samples.querySelector('.tw').textContent"
        assert page.evaluate(twisty) == "⌄" and page.evaluate("!!document.querySelector('#msg [data-path=\"samples[0].value\"]')")
        box = page.evaluate("(() => { const r = R.samples.querySelector('.k').getBoundingClientRect(); return [r.left + r.width / 2, r.top + r.height / 2]; })()")
        page.call("Input.dispatchMouseEvent", type="mousePressed", x=box[0], y=box[1], button="left", clickCount=1)
        _send_to(writer, written, demo_decoder, 23, 1)  # drawn while the button is down
        assert page.wait_for(f"{title} === 'Message #24' && R.value.textContent === '23'")
        page.call("Input.dispatchMouseEvent", type="mouseReleased", x=box[0], y=box[1], button="left", clickCount=1)
        assert page.wait_for(f"{twisty} === '›' && !document.querySelector('#msg [data-path=\"samples[0].value\"]')"), page.evaluate(twisty)
        _send_to(writer, written, demo_decoder, 24, 1)  # it stays closed, and the same element
        assert page.wait_for(f"{title} === 'Message #25' && R.value.textContent === '24'")
        assert page.evaluate(twisty) == "›" and page.evaluate(same)
        assert page.evaluate("R.whole") == 0
        assert not [m for m in page.evaluate("window.posted") if m.get("type") == "page error"]
    finally:
        server.stop()
        writer.stop(60)


def test_the_warnings_of_a_vscode_live_tab_are_one_line(page: DevTools, prepared: DataFolder,
                                                       demo_decoder: KaitaiDecoder) -> None:
    """D-55, the warning lines: the warnings of the message are one line, always there and as high
    with none as with two, so the first row of the tree does not move between messages with 0 and
    2 warnings; a click (or Enter on it) opens their list below it and closes it again, and it
    stays open or closed for the next messages."""
    recordings = prepared.root / "recordings"
    name = f"{PLAIN_PROTOCOL}@6007"
    writer, written = _live_writer(recordings, name, prepared.root)
    rules_file = recordings.parent / "lines.rules.ini"
    rules_file.write_text("[samples[*].value]\nmax = 10\n", encoding="utf-8")
    evaluator = RuleEvaluator(load_rules(rules_file))

    def send(first: int, count: int) -> None:  # odd messages: two values above 10 (2 warnings); even: none
        for n in range(first, first + count):
            high = 10 if n % 2 else 0
            payload = build_message(sequence=n, samples=(DemoSample(value=high + 1), DemoSample(channel=2, value=high + 2)))
            writer.submit(process_packet(RawPacket(payload, datetime.now(timezone.utc), "192.0.2.1", 4000), demo_decoder, evaluator))
        assert wait_until(lambda: written[0] == first + count, 60)

    server = ReportServer(recordings)
    server.start()
    title = "document.getElementById('msgTitle').textContent"
    line = "document.querySelector('#msg .wline')"
    shown = f"""(() => {{ const msg = document.getElementById('msg'), l = {line}, first = msg.querySelector('[data-branch], [data-path]');
      return {{ text: l.textContent, cls: l.className, expanded: l.getAttribute('aria-expanded'), h: l.getBoundingClientRect().height,
               lb: !!l.querySelector('.lb'), first: first.getBoundingClientRect().top - msg.getBoundingClientRect().top, top: msg.scrollTop,
               alerts: [...msg.querySelectorAll('.alert.w')].map(a => a.textContent), same: l === window.L,
               menu: l.getAttribute('data-vscode-context') }}; }})()"""
    try:
        send(0, 10)
        assert writer.session_directory is not None
        _session_tab(page, server, writer.session_directory.relative_to(recordings).as_posix())
        assert page.wait_for(f"{title} === 'Message #10' && !!{line}")
        page.evaluate(f"window.L = {line}")
        seen = {}
        for n in range(10, 14):  # 1 and 3 have warnings: closed, the line only
            send(n, 1)
            assert page.wait_for(f"{title} === 'Message #{n + 1}'")
            seen[n] = page.evaluate(shown)
        warned, plain = seen[11], seen[12]
        assert warned["text"].startswith("⚠ 2 warnings ▸samples[0].value: ") and warned["lb"] is True  # the first warning's text
        assert warned["cls"] == "wline w" and warned["expanded"] == "false" and warned["alerts"] == []
        assert plain["text"] == "No warnings" and plain["cls"] == "wline none" and plain["expanded"] is None
        assert plain["menu"] == warned["menu"] == '{"preventDefaultContextMenuItems":true}'
        assert {s["h"] for s in seen.values()} == {22} and all(s["same"] for s in seen.values())  # one element, one height
        assert {s["top"] for s in seen.values()} == {0} and len({s["first"] for s in seen.values()}) == 1, seen  # the tree does not move
        # a click opens the list below the line; it stays open for the next messages
        page.evaluate(f"{line}.click()")
        assert page.wait_for(f"{line}.getAttribute('aria-expanded') === 'true'")
        opened = page.evaluate(shown)
        assert opened["text"] == "⚠ 2 warnings ⌄" and opened["lb"] is False and len(opened["alerts"]) == 2
        assert all(a.startswith("⚠ samples[") for a in opened["alerts"]) and page.evaluate("window.vsState") == {"warnOpen": True}
        send(14, 1)  # none: the line says so, no list; still open for the next
        assert page.wait_for(f"{title} === 'Message #15'")
        assert page.evaluate(shown)["text"] == "No warnings" and page.evaluate(shown)["alerts"] == []
        send(15, 1)
        assert page.wait_for(f"{title} === 'Message #16'")
        again = page.evaluate(shown)
        assert again["expanded"] == "true" and len(again["alerts"]) == 2 and again["same"] is True
        # Enter on the focused line closes it (a button: Enter and Space)
        page.evaluate(f"{line}.focus()")
        page.call("Input.dispatchKeyEvent", type="keyDown", key="Enter", code="Enter", windowsVirtualKeyCode=13, text="\r")
        page.call("Input.dispatchKeyEvent", type="keyUp", key="Enter", code="Enter", windowsVirtualKeyCode=13)
        assert page.wait_for(f"{line}.getAttribute('aria-expanded') === 'false' && !document.querySelector('#msg .alert.w')")
        assert page.evaluate(f"document.activeElement === {line}") and page.evaluate("window.vsState") == {"warnOpen": False}
        page.call("Input.dispatchKeyEvent", type="keyDown", key=" ", code="Space", windowsVirtualKeyCode=32, text=" ")
        page.call("Input.dispatchKeyEvent", type="keyUp", key=" ", code="Space", windowsVirtualKeyCode=32)
        assert page.wait_for(f"{line}.getAttribute('aria-expanded') === 'true'")
        page.evaluate(f"{line}.click()")
        send(16, 2)
        assert page.wait_for(f"{title} === 'Message #18'")
        assert page.evaluate(shown)["alerts"] == [] and page.evaluate(shown)["expanded"] == "false"
        # with no warnings a click does nothing
        page.evaluate("window.vsState = null")
        send(18, 1)
        assert page.wait_for(f"{title} === 'Message #19'")
        page.evaluate(f"{line}.click()")
        assert page.evaluate("window.vsState") is None and page.evaluate(shown)["text"] == "No warnings"
        assert not [m for m in page.evaluate("window.posted") if m.get("type") == "page error"]
    finally:
        server.stop()
        writer.stop(60)


# the Bytes view of SIRR Details (vscode/src/bytes.js) at side bar widths ----------

BYTES_THEME = ("--vscode-foreground: #3b3b3b; --vscode-descriptionForeground: #717171; --vscode-errorForeground: #f85149;"
               " --vscode-font-family: sans-serif; --vscode-font-size: 13px; --vscode-editor-font-family: monospace;"
               " --vscode-editor-font-size: 12px; --vscode-textCodeBlock-background: #f2f2f2; --vscode-widget-border: #e5e5e5;"
               " --vscode-editor-hoverHighlightBackground: rgba(173, 214, 255, 0.3);")

# What the view shows: its bytes a line, whether the ASCII column is there, and whether anything is
# wider than the box (a line cut, a horizontal scroll) or than the page.
BYTES_STATE = """(() => {
  const box = document.getElementById("box"), lines = [...document.querySelectorAll("#dump .l")];
  const s = getComputedStyle(box), inner = box.clientWidth - parseFloat(s.paddingLeft) - parseFloat(s.paddingRight);
  const left = box.getBoundingClientRect().left + parseFloat(s.paddingLeft) + box.clientLeft;
  const over = lines.slice(0, 300).filter(l => [...l.children].some(c => c.getBoundingClientRect().right > left + inner + 0.5)).length;
  return { n: lines.length ? lines[0].getElementsByTagName("i").length : 0, ascii: lines.length ? lines[0].getElementsByTagName("u").length > 0 : null,
           lines: lines.length, over, scroll: box.scrollWidth > box.clientWidth, page: document.documentElement.scrollWidth > innerWidth,
           ch: document.getElementById("probe").getBoundingClientRect().width / 64, inner,
           offsets: lines.slice(0, 3).map(l => l.firstChild.textContent), caption: document.getElementById("caption").textContent,
           decode: document.getElementById("decode").textContent, stop: [...document.querySelectorAll("#dump .s")].map(c => c.tagName + c.textContent) };
})()"""


def _bytes_view(page: DevTools, width: int) -> None:
    """The page of the Bytes view, as bytesHtml makes it, `width` pixels wide; acquireVsCodeApi
    keeps what the page posts in window.posted."""
    page.call("Emulation.setDeviceMetricsOverride", width=width, height=700, deviceScaleFactor=1, mobile=False)
    page.call("Page.navigate", url="about:blank")
    assert page.wait_for("document.readyState === 'complete' && location.href === 'about:blank'")
    module = ("(() => { const module = { exports: {} }; const require = () => ({ momentText: t => String(t) });\n"
              + (VSCODE / "src" / "bytes.js").read_text(encoding="utf-8") + "\nreturn module.exports; })()")
    host = ("<style nonce=\"N0NCE\">:root { " + BYTES_THEME + " }</style><script nonce=\"N0NCE\">window.posted = [];"
            " window.addEventListener('error', e => window.posted.push({ type: 'page error', text: String(e.message) }));"
            " window.acquireVsCodeApi = () => ({ postMessage: m => window.posted.push(m), getState: () => ({}), setState() {} });</script>")
    page.evaluate(f"""(() => {{
      window.B = {module};
      const html = B.bytesHtml("N0NCE", "'self'").replace("<script nonce", {json.dumps(host)} + "<script nonce");
      document.open(); document.write(html); document.close();
    }})()""")
    assert page.wait_for("window.posted && window.posted.some(m => m.type === 'ready')"), page.evaluate("document.documentElement.outerHTML.slice(0, 300)")


def _show_bytes(page: DevTools, payload: bytes, stop: int = -1) -> None:
    hex_text = " ".join(f"0x{b:02x}" for b in payload)
    record = {"payload_hex": hex_text, "timestamp": "Nov 24 11:12:05.185", "source_ip": "127.0.0.1", "source_port": 54789,
              "decode_status": "error" if stop >= 0 else "decoded",
              "error": {"kind": "decoding error", "message": "end of stream", "offset": stop} if stop >= 0 else None}
    page.evaluate(f"window.postMessage({{ type: 'bytes', ...B.bytesContent({{ path: 's', n: 6, record: {json.dumps(record)} }}) }}, '*')")


def _expected_layout(width_px: float, ch: float) -> tuple[int, bool]:
    """bytesPerLine of src/bytes.js: offset 4 + 2 + hex + 2 + ASCII."""
    for n in (16, 8, 4):
        if (4 + 2 + n * 3 - 1 + 2 + n) * ch <= width_px + 0.5:
            return n, True
    return 4, False


def test_the_vscode_bytes_view_follows_its_width(page: DevTools) -> None:
    """The dump at side bar widths: the bytes a line follow the width (16, 8 or 4; the ASCII
    column goes only when 4 with it does not fit); no line is cut, nothing scrolls sideways; a
    resize flows the lines again without a message to the extension."""
    payload = bytes(range(0x30, 0x30 + 44))  # 44 bytes: "#7 · … · 44 bytes"
    seen = {}
    for width in (180, 260, 420, 600):
        _bytes_view(page, width)
        _show_bytes(page, payload, stop=0x12)
        assert page.wait_for("document.querySelectorAll('#dump .l').length > 0")
        shown = page.evaluate(BYTES_STATE)
        seen[width] = (shown["n"], shown["ascii"])
        assert (shown["n"], shown["ascii"]) == _expected_layout(shown["inner"], shown["ch"]), (width, shown)
        assert shown["over"] == 0 and not shown["scroll"] and not shown["page"], (width, shown)
        assert shown["lines"] == -(-44 // shown["n"])
        assert shown["offsets"][:2] == ["0000", f"{shown['n']:04x}"]  # the offsets stay right
        assert shown["caption"] == "#7 · Nov 24 11:12:05.185 · 44 bytes · from 127.0.0.1:54789"
        assert shown["decode"] == "decoding error: end of stream · stopped at offset 0x12"
        assert shown["stop"] == (["I42", "UB"] if shown["ascii"] else ["I42"])  # the stop byte red in both columns
    # a normal side bar: 4 a line at 180 px; wider, more; 16 when the box has room for 71 characters
    assert seen[180][0] == 4 and seen[600] == (16, True)
    assert [seen[w][0] for w in (180, 260, 420, 600)] == sorted(seen[w][0] for w in (180, 260, 420, 600))
    # a resize: the lines flow again by themselves (the page posts nothing but ready)
    page.call("Emulation.setDeviceMetricsOverride", width=180, height=700, deviceScaleFactor=1, mobile=False)
    assert page.wait_for("document.querySelector('#dump .l').getElementsByTagName('i').length === 4")
    shown = page.evaluate(BYTES_STATE)
    assert shown["over"] == 0 and not shown["scroll"] and shown["offsets"][:2] == ["0000", "0004"]
    assert [m["type"] for m in page.evaluate("window.posted")] == ["ready"]


def test_the_vscode_bytes_view_copies_marks_and_draws_64_kb(page: DevTools) -> None:
    """A selection copies its bytes (as the browser viewer's Copy as); a right-click keeps its
    range in data-vscode-context; the mouse over a byte marks its character; 64 KB draw a piece
    at a time without a long freeze."""
    _bytes_view(page, 600)
    payload = bytes(range(0x41, 0x41 + 40))
    _show_bytes(page, payload)
    assert page.wait_for("document.querySelectorAll('#dump .l').length === 3")
    # a selection from the 4th byte of the first line to the 6th of the second (in the hex column)
    page.evaluate("""(() => { const lines = document.querySelectorAll('#dump .l'), range = document.createRange();
      range.setStart(lines[0].getElementsByTagName('i')[3].firstChild, 1); range.setEnd(lines[1].getElementsByTagName('i')[5].firstChild, 1);
      getSelection().removeAllRanges(); getSelection().addRange(range); })()""")
    page.evaluate("window.postMessage({ type: 'copy', format: 'hex', menu: false }, '*')")
    assert page.wait_for("window.posted.some(m => m.type === 'copied')")
    copied = next(m for m in page.evaluate("window.posted") if m["type"] == "copied")
    assert copied["count"] == 19 and copied["text"] == page.evaluate("B.copyBytesAs(" + json.dumps(list(payload[3:22])) + ", 3, 'hex')")
    # a selection in the ASCII column copies those bytes too
    page.evaluate("""(() => { const line = document.querySelectorAll('#dump .l')[2], range = document.createRange();
      range.setStart(line.getElementsByTagName('u')[1].firstChild, 0); range.setEnd(line.getElementsByTagName('u')[4].firstChild, 1);
      getSelection().removeAllRanges(); getSelection().addRange(range); })()""")
    # a right-click: the range of that moment in data-vscode-context, kept for the menu item
    page.evaluate("document.querySelector('#dump .l').dispatchEvent(new MouseEvent('contextmenu', { bubbles: true }))")
    context = json.loads(page.evaluate("document.getElementById('box').dataset.vscodeContext"))
    assert context == {"webviewSection": "dump", "start": 33, "end": 37, "preventDefaultContextMenuItems": True}
    getSelection_clear = "getSelection().removeAllRanges()"
    page.evaluate(getSelection_clear)
    page.evaluate("window.posted = []; window.postMessage({ type: 'copy', format: 'stream', menu: true, start: 33, end: 37 }, '*')")
    assert page.wait_for("window.posted.some(m => m.type === 'copied')")
    assert page.evaluate("window.posted")[0] == {"type": "copied", "format": "stream", "count": 4, "text": payload[33:37].hex()}
    # nothing selected: all of them
    page.evaluate("window.posted = []; window.postMessage({ type: 'copy', format: 'c', menu: false }, '*')")
    assert page.wait_for("window.posted.some(m => m.type === 'copied')")
    assert page.evaluate("window.posted")[0]["count"] == 40
    # the mouse over a byte marks it and its character (and only those)
    page.evaluate("document.querySelector('#dump .l').getElementsByTagName('i')[2].dispatchEvent(new MouseEvent('mouseover', { bubbles: true }))")
    assert page.evaluate("[...document.querySelectorAll('#dump .hl')].map(c => c.tagName + c.textContent)") == ["I43", "UC"]
    # 64 KB: the first piece at once, the rest in later tasks; all lines, the offsets right
    big = bytes((i * 31) & 255 for i in range(65536))
    started = time.monotonic()
    page.evaluate("window.firstPiece = null; new MutationObserver((_, o) => { window.firstPiece = performance.now(); o.disconnect(); })"
                  ".observe(document.getElementById('dump'), { childList: true }); window.sentAt = performance.now()")
    _show_bytes(page, big)
    assert page.wait_for("document.querySelectorAll('#dump .l').length === 4096", timeout=20)
    elapsed = time.monotonic() - started
    shown = page.evaluate(BYTES_STATE)
    assert shown["n"] == 16 and shown["over"] == 0 and not shown["scroll"]
    assert page.evaluate("document.querySelectorAll('#dump .c').length") == 16  # 256 lines a piece
    assert page.evaluate("document.querySelectorAll('#dump .l')[4095].firstChild.textContent") == "fff0"
    assert page.evaluate("window.firstPiece - window.sentAt") < 1000 and elapsed < 15
    # The blocks of 10,000 fields (the server's limit), a field of 64 KB among them: drawn
    # again a piece at a time, and the hover lights at most 4096 bytes of the long field
    page.evaluate("""(() => { const ranges = [{ path: 'long', start: 0, end: 16384 }];
      for (let i = 0; i < 9999; i++) ranges.push({ path: 'f' + i, start: 16384 + i * 4, end: 16384 + i * 4 + 4 });
      window.sentAt = performance.now(); window.postMessage({ type: 'ranges', key: 's#6', ranges }, '*'); })()""")
    assert page.wait_for("document.querySelectorAll('#dump .r').length > 4000 && document.querySelectorAll('#dump .l').length === 4096", timeout=20)
    assert page.evaluate("performance.now() - window.sentAt") < 5000
    page.evaluate("document.querySelectorAll('#dump .l')[3].getElementsByTagName('i')[0].dispatchEvent(new MouseEvent('mouseover', { bubbles: true }))")
    assert page.evaluate("[document.querySelectorAll('#dump .fh').length, document.getElementById('title').textContent]") == [8192, "long"]
    assert not [m for m in page.evaluate("window.posted") if m.get("type") == "page error"]


def test_the_vscode_bytes_view_names_the_field_under_the_mouse(page: DevTools) -> None:
    """With the ranges of its message (/api/field-ranges) the dump
    shows each top-level field as a band; the mouse over a byte lights the innermost field that
    holds it (its bytes filled, the rest dimmed) and the card under the dump names it, with its
    value and type once the extension answers; it goes when the mouse leaves; without ranges the
    dump stays plain."""
    from sirr.decoding import load_parser_class
    from sirr.decoding.positions import field_ranges

    positions = load_parser_class(Path(__file__).resolve().parent.parent / "src" / "sirr" / "demo" / "demo_protocol_pos.py")
    payload = build_message(sequence=1) + b"\x00\x00"  # two bytes no field holds
    found = [{"path": r.path, "start": r.start, "end": r.end} for r in field_ranges(positions, payload).ranges]
    ascii_of = lambda data: "".join(chr(b) if 32 <= b < 127 else "." for b in data)  # noqa: E731
    _bytes_view(page, 600)
    _show_bytes(page, payload)
    assert page.wait_for("document.querySelectorAll('#dump .l').length === 4")

    def over(tag: str, byte: int) -> dict[str, Any]:
        page.evaluate(f"""document.querySelectorAll('#dump .l')[{byte // 16}].getElementsByTagName('{tag}')[{byte % 16}]
          .dispatchEvent(new MouseEvent('mouseover', {{ bubbles: true }}))""")
        return page.evaluate("""(() => { const card = document.getElementById('card'), box = document.getElementById('box');
          const index = c => { const line = c.closest('.l'); return Number(line.dataset.o) + [...line.getElementsByTagName(c.tagName)].indexOf(c); };
          return { hint: !document.getElementById('hint').hidden, title: document.getElementById('title').textContent,
                   rows: [...document.querySelectorAll('#rows .cr')].map(r => [...r.children].map(c => c.textContent)),
                   below: card.getBoundingClientRect().top >= box.getBoundingClientRect().bottom,
                   lit: [...document.querySelectorAll('#dump .fh')].map(c => c.tagName + index(c)),
                   ends: [...document.querySelectorAll('#dump .fh.ha, #dump .fh.hz')].map(c => c.tagName + index(c)),
                   dim: document.getElementById('dump').classList.contains('dim'),
                   hl: document.querySelectorAll('#dump .hl').length }; })()""")

    # no ranges yet (or none for this protocol): no bands; the byte is marked as before; the card says so
    assert page.evaluate("document.querySelectorAll('#dump .r, #dump .ra').length") == 0
    assert page.evaluate("[!document.getElementById('card').hidden, !document.getElementById('hint').hidden]") == [True, True]
    shown = over("i", 5)
    assert shown["title"] == "fields not known for this message" and shown["lit"] == [] and not shown["dim"] and shown["hl"] == 2
    page.evaluate(f"window.postMessage({{ type: 'ranges', key: 'other#1', ranges: {json.dumps(found)} }}, '*')")
    assert over("i", 5)["title"] == "fields not known for this message"  # the ranges of another message
    page.evaluate(f"window.postMessage({{ type: 'ranges', key: 's#6', ranges: {json.dumps(found)} }}, '*')")
    assert page.wait_for("document.querySelectorAll('#dump .r').length > 0")
    # a band for each top-level field on each line, in both columns; the text of the lines unchanged
    bands = page.evaluate("[...document.querySelectorAll('#dump .l')].map(l => [...l.querySelectorAll('.r, .ra')].map(b => b.className + ':' + b.textContent))")
    assert bands[0] == ["r k0:" + payload[:16].hex(" "), "ra k0:" + ascii_of(payload[:16])]  # the header: one band in each column
    assert [b.split(":")[0] for b in bands[1][:4]] == ["r k1", "r k0", "r k1", "r k0"]  # status, device_name, …: neighbours differ
    assert page.evaluate("document.querySelectorAll('#dump .l')[0].textContent") == "0000  " + payload[:16].hex(" ") + "  " + ascii_of(payload[:16])
    shown = over("i", 5)
    assert shown["title"] == "header.sequence" and shown["below"] and shown["dim"] and shown["hl"] == 2
    assert shown["lit"] == ["I4", "I5", "I6", "I7", "U4", "U5", "U6", "U7"]
    assert shown["ends"] == ["I4", "I7", "U4", "U7"]  # rounded at its ends
    assert shown["rows"] == [["value", "…"], ["bytes", "4–7 · 4 bytes"]]  # asked once a message
    asked = [m for m in page.evaluate("window.posted") if m["type"] == "details"]
    assert asked == [{"type": "details", "key": "s#6"}]
    page.evaluate("""window.postMessage({ type: 'details', key: 's#6', fields: { header: { sequence: 1 }, status: { mode: { name: 'running', value: 2 },
      active: true, fault: false, reserved: 5 }, device_name: 'SENSOR01' }, types: { 'header.sequence': ['u4', 'integer'], 'device_name': ['string', 'string'] } }, '*')""")
    assert page.wait_for("document.getElementById('rows').textContent.includes('u4')")
    assert over("i", 5)["rows"] == [["value", "1"], ["type", "u4"], ["bytes", "4–7 · 4 bytes"]]
    # the bit fields of one byte: all named; a character of the ASCII column works as its byte
    shown = over("i", 16)
    assert shown["title"] == "status.mode, status.active, status.fault, status.reserved"
    assert shown["rows"][0] == ["value", "mode running (2) · active true · fault false · reserved 5"]
    shown = over("u", 18)
    assert shown["title"] == "device_name" and len(shown["lit"]) == 16 and shown["rows"][0] == ["value", '"SENSOR01"']
    assert shown["ends"] == ["I17", "I24", "U17", "U24"]  # its ends (one line here)
    shown = over("i", 12)  # header.timestamp_ms, 8–15: rounded at the end of the line too
    assert shown["ends"] == ["I8", "I15", "U8", "U15"]
    assert over("i", 31)["title"] == "samples[0].value"
    assert len([m for m in page.evaluate("window.posted") if m["type"] == "details"]) == 1  # still once
    # a byte no field holds: no light, nothing dimmed
    shown = over("i", 62)
    assert shown["title"] == "no field" and shown["lit"] == [] and not shown["dim"] and shown["rows"] == [["bytes", "62 · 1 byte"]]
    # the mouse leaves: the light, the dimming and the byte's mark go; the card shows its hint again
    page.evaluate("document.getElementById('dump').dispatchEvent(new MouseEvent('mouseleave'))")
    assert page.evaluate("[document.querySelectorAll('#dump .fh, #dump .hl').length, document.getElementById('dump').classList.contains('dim'), !document.getElementById('hint').hidden]") == [0, False, True]
    # the field the session tab selected: lit the same way, nothing dimmed
    page.evaluate("window.postMessage({ type: 'field', key: 's#6', path: 'header.sequence' }, '*')")
    assert page.wait_for("document.querySelectorAll('#dump .fs').length === 8")
    assert not page.evaluate("document.getElementById('dump').classList.contains('dim')")
    page.evaluate("window.postMessage({ type: 'field', key: 's#6', path: 'device_name' }, '*')")
    assert page.wait_for("document.querySelectorAll('#dump .fs').length === 16")
    # a selection still copies its bytes with the ranges there
    page.evaluate("""(() => { const line = document.querySelectorAll('#dump .l')[0], range = document.createRange();
      range.setStart(line.getElementsByTagName('i')[4].firstChild, 0); range.setEnd(line.getElementsByTagName('i')[7].firstChild, 2);
      getSelection().removeAllRanges(); getSelection().addRange(range); })()""")
    over("i", 5)
    page.evaluate("window.posted = []; window.postMessage({ type: 'copy', format: 'stream', menu: false }, '*')")
    assert page.wait_for("window.posted.some(m => m.type === 'copied')")
    assert page.evaluate("window.posted")[0]["text"] == payload[4:8].hex()
    # another message: its own ranges are needed (until then the card says it does not know)
    page.evaluate("getSelection().removeAllRanges()")
    page.evaluate("window.postMessage({ type: 'bytes', ...B.bytesContent({ path: 's', n: 7, record: { payload_hex: '0x44 0x4d' } }) }, '*')")
    assert page.wait_for("document.querySelectorAll('#dump .l').length === 1")
    assert over("i", 0)["title"] == "fields not known for this message"
    assert not [m for m in page.evaluate("window.posted") if m.get("type") == "page error"]


def test_the_vscode_session_tab_compares_two_messages(page: DevTools, served: tuple[ReportServer, Path]) -> None:
    """Ctrl+click a row: that message is compared with the selected one, which stays selected;
    the fields that differ are marked with its value, the ones only it has listed; again, ⇄ or
    Esc end it, and the keys keep comparing each message selected with it."""
    server, session = served
    path = session.relative_to(server.root).as_posix()
    _session_tab(page, server, path)
    title = "document.getElementById('msgTitle').textContent"
    line = "(document.querySelector('#msg .cmpline') || {textContent: null}).textContent"
    assert page.wait_for(f"{LISTED} === {MESSAGES} && {title} === 'Message #1'")
    page.evaluate("window.postMessage({type: 'command', name: 'select', arg: 2})")
    assert page.wait_for(f"{title} === 'Message #3'")

    def ctrl_click(n: int) -> None:
        page.evaluate(f"document.querySelector('#spacer .row[data-n=\"{n}\"]').dispatchEvent("
                      "new MouseEvent('click', {bubbles: true, ctrlKey: true}))")

    ctrl_click(22)  # #23 has a second sample (a warning): #3 has not
    assert page.wait_for(f"{title} === 'Message #3 ⇄ #23' && /fields? differs?/.test({line})"), page.evaluate(line)
    text = page.evaluate(line)
    assert "Compared with #23 (-5.000 s" in text and "only in #23" in text, text
    assert page.evaluate("document.querySelector('#spacer .row.sel').dataset.n") == "2"  # the selection stays
    assert page.evaluate("document.querySelector('#spacer .row.cmp').dataset.n") == "22"
    assert page.evaluate("document.getElementById('cmpBtn').classList.contains('on')")
    # a field that differs shows the compared message's value after ←
    old = page.evaluate("[...document.querySelectorAll('#msg .f.chg')].map(f => f.textContent)")
    assert any("sequence" in f and "← 22" in f for f in old), old
    assert any(f.startswith("samples[1]") for f in old), old  # only in #23
    # ↓ keeps comparing the next message with #23
    page.evaluate("document.getElementById('list').focus(); document.dispatchEvent(new KeyboardEvent('keydown', {key: 'ArrowDown', bubbles: true}))")
    assert page.wait_for(f"{title} === 'Message #4 ⇄ #23'")
    ctrl_click(22)  # again: ended
    assert page.wait_for(f"{title} === 'Message #4' && {line} === null && !document.querySelector('#spacer .row.cmp')")
    # ⇄ marks the selected message; another selected is compared with it; Esc ends it
    page.evaluate("document.getElementById('cmpBtn').click()")
    assert page.wait_for(f"/is marked for compare/.test({line})"), page.evaluate(line)
    page.evaluate("window.postMessage({type: 'command', name: 'select', arg: 9})")
    assert page.wait_for(f"{title} === 'Message #10 ⇄ #4' && /Compared with #4 \\(\\+1\\.500 s/.test({line})"), page.evaluate(line)
    page.evaluate("document.dispatchEvent(new KeyboardEvent('keydown', {key: 'Escape', bubbles: true}))")
    assert page.wait_for(f"{title} === 'Message #10' && {line} === null")
    # Select for compare, from a row's menu (the extension sends the command)
    page.evaluate("window.postMessage({type: 'command', name: 'compare', arg: 0})")
    assert page.wait_for(f"{title} === 'Message #10 ⇄ #1'")
    assert not any(m["type"] == "page error" for m in page.evaluate("window.posted"))
