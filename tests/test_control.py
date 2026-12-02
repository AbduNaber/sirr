"""The control API of ``sirr report`` (D-30 rules 1 and 3): real server, real processes."""

from __future__ import annotations

import json
import re
import shlex
import socket
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

import pytest

from conftest import PLAIN_PROTOCOL, free_udp_port, subprocess_env, wait_until
from sirr.cli import EXIT_OK
from sirr.protocols.library import DataFolder
from sirr.recording import SessionReader
from sirr.report import control
from sirr.report.server import ReportServer
from sirr.run.running import process_alive, read_running, running_path


def _get(report: ReportServer, name: str, token: str | None = None, **query: Any) -> Any:
    url = f"http://127.0.0.1:{report.port}/api/{name}?token={report.token if token is None else token}"
    url += "".join(f"&{key}={urllib.request.quote(str(value))}" for key, value in query.items())
    with urllib.request.urlopen(url, timeout=30) as response:
        return json.loads(response.read())


def _post(report: ReportServer, name: str, body: dict[str, Any], token: str | None = None,
          token_in_body: bool = False) -> Any:
    url = f"http://127.0.0.1:{report.port}/api/{name}"
    if token_in_body:
        body = {**body, "token": report.token if token is None else token}
    else:
        url += f"?token={report.token if token is None else token}"
    request = urllib.request.Request(url, data=json.dumps(body).encode("utf-8"), method="POST",
                                     headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(request, timeout=40) as response:
        return json.loads(response.read())


def _ended(session: Path) -> bool:
    """Whether a session another process records has ended; False while its files cannot be
    read whole (on Windows a file being replaced refuses to open for a moment)."""
    try:
        return SessionReader(session).ended
    except (OSError, ValueError):
        return False


def _error(call: Any, *args: Any, **kwargs: Any) -> tuple[int, str]:
    with pytest.raises(urllib.error.HTTPError) as error:
        call(*args, **kwargs)
    return error.value.code, error.value.read().decode("utf-8")


@pytest.fixture
def server(prepared: DataFolder) -> Any:
    prepared.recordings.mkdir(exist_ok=True)
    report = ReportServer(prepared.recordings)
    report.start()
    yield report
    try:
        _post(report, "stop", {"all": True})
    except Exception:  # noqa: BLE001 - the test's own processes are gone already
        pass
    report.stop()


def test_listings(server: ReportServer, prepared: DataFolder) -> None:
    protocols = _get(server, "protocols")["protocols"]
    assert [p["name"] for p in protocols] == ["demo", PLAIN_PROTOCOL, "demo_with_rule"]
    demo = next(p for p in protocols if p["name"] == "demo")
    assert demo["rules"] == ["demo"] and demo["source"] == ".ksy" and demo["ports"] == [] and demo["parser"] == "ok"
    # Paths for an editor on this computer (D-30): the folder, the schema file, the rules files.
    assert demo["folder"] == str(prepared.protocol_folder("demo"))
    assert demo["source_file"] == str(prepared.protocol_folder("demo") / "demo.ksy") and demo["report"] is None
    assert demo["rules_files"] == [{"name": "demo", "path": str(prepared.rules_path("demo"))}]
    assert _get(server, "saved") == {"saved": []}
    added = _post(server, "saved-add", {"name": "lab", "args": ["demo", "--port", "5005"]}, token_in_body=True)
    assert added["command"] == "sirr saved add lab run demo --port 5005" and added["line"] == 1
    assert added["start"] == "sirr run --saved lab"
    _post(server, "saved-add", {"name": "bench", "kind": "send", "args": ["demo", "--port", "5005", "--count", "2"]})
    saved = _get(server, "saved")["saved"]
    assert [(s["name"], s["kind"]) for s in saved] == [("bench", "send"), ("lab", "run")]
    assert saved[1]["lines"] == [{"line": 1, "args": ["demo", "--port", "5005"], "command": "sirr run demo --port 5005"}]
    assert saved[0]["lines"][0]["command"] == "sirr send demo --port 5005 --count 2"
    removed = _post(server, "saved-remove", {"name": "lab", "line": 1})
    assert removed["command"] == "sirr saved remove lab 1" and "the file is gone" in removed["message"]
    assert _post(server, "saved-remove", {"name": "bench"})["command"] == "sirr saved remove bench"
    assert _get(server, "saved") == {"saved": []}


def test_errors_are_the_commands_messages(server: ReportServer) -> None:
    assert _error(_post, server, "start", {"protocol": "gone", "port": 5005}) == (400, "no protocol 'gone' in "
        f"{server.root.parent / 'protocols'} (there are: demo, {PLAIN_PROTOCOL}, demo_with_rule)")
    code, text = _error(_post, server, "start", {"protocol": "demo", "port": 5005, "rules": "none"})
    assert code == 400 and text.startswith("demo has no rules file 'none'")
    assert _error(_post, server, "start", {"protocol": "demo"})[1] == "a port is needed: sirr run NAME --port N"
    assert _error(_post, server, "start", {"saved": "nothing"})[1].startswith("there is no saved run 'nothing'")
    assert _error(_post, server, "stop", {})[1] == "stop needs port, saved or all"
    assert _error(_post, server, "saved-add", {"name": "x", "args": ["gone", "--port", "1"]})[1].startswith("no protocol 'gone'")
    assert _error(_post, server, "send", {"protocol": "demo"})[1] == "a port is needed: sirr send NAME --port N"
    assert _error(_post, server, "send-stop", {"pid": "x"})[1] == "pid must be a number"
    assert _error(_post, server, "nothing", {})[0] == 404
    assert _error(_post, server, "start", {"protocol": "demo", "port": 5005}, token="wrong")[0] == 403
    assert _error(_post, server, "start", {"protocol": "demo", "port": 5005}, token="wrong", token_in_body=True)[0] == 403
    assert _error(_get, server, "protocols", token="wrong")[0] == 403
    request = urllib.request.Request(f"http://127.0.0.1:{server.port}/api/start?token={server.token}",
                                     data=b"not json", method="POST")
    with pytest.raises(urllib.error.HTTPError) as error:
        urllib.request.urlopen(request, timeout=30)
    assert error.value.code == 400 and "bad request body" in error.value.read().decode()
    assert _post(server, "stop", {"all": True}) == {"command": "sirr stop --all", "asked": [], "stopped": [],
                                                   "message": "nothing to stop"}


def test_a_run_started_sent_to_and_stopped_through_the_api(server: ReportServer, prepared: DataFolder) -> None:
    port = free_udp_port()
    started = _post(server, "start", {"protocol": PLAIN_PROTOCOL, "port": port, "save": "lab"})
    name = f"{PLAIN_PROTOCOL}@{port}"
    assert started["command"] == f"sirr run {PLAIN_PROTOCOL} --port {port} --save lab" and started["runs"] == [name]
    assert running_path(prepared, name).exists() and process_alive(started["pid"])
    assert (prepared.saved / "lab.run").read_text() == f"{PLAIN_PROTOCOL} --port {port}\n"
    running = _get(server, "running")
    # Started with --save, not from the saved run: its line starts exactly this run, so it is lab's
    # (the running file keeps "saved": null, what it was started with).
    assert [run["name"] for run in running["runs"]] == [name] and running["text"] == f"lab: {port}"
    assert running["runs"][0]["saved"] == {"file": "lab.run", "line": 1} and running["runs"][0]["saved_how"] == "matched"
    assert wait_until(lambda: (prepared.recordings / name).is_dir(), timeout=60)
    (session,) = [p for p in (prepared.recordings / name).iterdir() if p.is_dir()]
    relative = session.relative_to(prepared.recordings).as_posix()
    assert _get(server, "session", path=relative)["running"] is True
    # demo's messages are the plain protocol's format; a parser-only protocol cannot be sent from.
    assert _error(_post, server, "send", {"protocol": PLAIN_PROTOCOL, "port": port})[1].startswith(
        f"{PLAIN_PROTOCOL} has no schema (.ksy)")
    sent = _post(server, "send", {"protocol": "demo", "port": port, "count": 5, "rate": 1000, "seed": 1})
    assert sent["command"] == f"sirr send demo --port {port} --rate 1000 --count 5 --seed 1"
    assert wait_until(lambda: _get(server, "session", path=relative)["count"] == 5, timeout=60)
    # The same run again is refused before anything is spawned; another protocol on the port
    # is spawned and dies at bind: the message of sirr run, never a success from the first
    # run's file.
    code, text = _error(_post, server, "start", {"protocol": PLAIN_PROTOCOL, "port": port})
    assert code == 400 and text == f"udp/{port} listens already ({name}, process {started['pid']}): stop it first"
    code, text = _error(_post, server, "start", {"protocol": "demo", "port": port})
    assert code == 400 and f"cannot listen on 127.0.0.1:{port}" in text
    assert [run["name"] for run in _get(server, "running")["runs"]] == [name]
    stopped = _post(server, "stop", {"port": port})
    assert stopped == {"command": f"sirr stop --port {port}", "asked": [name], "stopped": [name]}
    assert not running_path(prepared, name).exists() and read_running(prepared) == []
    assert wait_until(lambda: _ended(session), timeout=60)
    assert len(SessionReader(session)) == 5 and _get(server, "session", path=relative)["running"] is False
    assert (prepared.root / ".running" / f"{name}.log").read_text(encoding="utf-8", errors="replace").startswith(f"$ sirr run {PLAIN_PROTOCOL} --port {port}")
    # A saved run through the API, and a saved send.
    started = _post(server, "start", {"saved": "lab"})
    assert started["command"] == "sirr run --saved lab" and started["runs"] == [name]
    assert _post(server, "saved-add", {"name": "bench", "kind": "send",
                                       "args": ["demo", "--port", str(port), "--count", "3", "--rate", "1000"]})["line"] == 1
    assert _post(server, "send", {"saved": "bench"})["command"] == "sirr send --saved bench"
    assert wait_until(lambda: len([p for p in (prepared.recordings / name).iterdir() if p.is_dir()]) == 2, timeout=60)
    assert _post(server, "stop", {"saved": "lab"})["stopped"] == [name]


def test_a_stale_or_foreign_running_file_never_counts(prepared: DataFolder, monkeypatch: pytest.MonkeyPatch) -> None:
    """The wait after a spawn checks the running file's pid is the spawned process's."""
    from conftest import make_run
    from sirr.run.running import register

    port = free_udp_port()
    name = f"{PLAIN_PROTOCOL}@{port}"
    # A foreign live file: refused before spawning (process: this test).
    register(prepared, make_run(prepared, PLAIN_PROTOCOL, port))
    with pytest.raises(control.ControlError, match=f"udp/{port} listens already \\({name}, process"):
        control.start_run(prepared, {"protocol": PLAIN_PROTOCOL, "port": port})
    # A stale file of a dead process is pruned and does not count; the spawned process's own
    # file does. Spawning is replaced by a process that ends at once with a message.
    register(prepared, make_run(prepared, PLAIN_PROTOCOL, port), pid=2**22 + 5)
    monkeypatch.setattr(control, "START_WAIT_SECONDS", 60.0)  # ends when the process ends; Python may start slowly

    def dying(data: DataFolder, arguments: list[str], log: Path) -> subprocess.Popen[bytes]:
        log.parent.mkdir(exist_ok=True)
        log.write_text("$ sirr run ...\nsirr: startup error: pretend\n", encoding="utf-8")
        return subprocess.Popen([sys.executable, "-c", "pass"])

    monkeypatch.setattr(control, "spawn", dying)
    with pytest.raises(control.ControlError, match="startup error: pretend"):
        control.start_run(prepared, {"protocol": PLAIN_PROTOCOL, "port": port})
    assert not running_path(prepared, name).exists()  # the stale file was pruned


def test_a_run_started_through_a_launcher_is_its_child(prepared: DataFolder,
                                                      monkeypatch: pytest.MonkeyPatch) -> None:
    """On Windows a virtual environment's python.exe is a launcher that starts the interpreter
    as its child: the spawned pid is the launcher's, the running file's is the child's, and the
    file names the launcher as its parent. The start sees its run, and answers the run's pid."""
    import os

    from conftest import make_run
    from sirr.run.running import register

    port = free_udp_port()
    name = f"{PLAIN_PROTOCOL}@{port}"
    launcher = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"])

    def through_a_launcher(data: DataFolder, arguments: list[str], log: Path) -> subprocess.Popen[bytes]:
        path = register(data, make_run(data, PLAIN_PROTOCOL, port), pid=os.getpid())  # the "child"
        record = json.loads(path.read_text(encoding="utf-8"))
        path.write_text(json.dumps({**record, "parent": launcher.pid}), encoding="utf-8")
        return launcher

    monkeypatch.setattr(control, "spawn", through_a_launcher)
    try:
        answer = control.start_run(prepared, {"protocol": PLAIN_PROTOCOL, "port": port})
    finally:
        launcher.kill()
        launcher.wait()
    assert answer["runs"] == [name] and answer["pid"] == os.getpid()


def test_a_send_without_an_end_is_ended_by_its_pid(server: ReportServer) -> None:
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as receiver:
        receiver.bind(("127.0.0.1", 0))
        port = receiver.getsockname()[1]
        sent = _post(server, "send", {"protocol": "demo", "port": port, "rate": 2})  # count 0: until stopped
        assert process_alive(sent["pid"])
        sends = _get(server, "sends")["sends"]  # the server lists the sends it spawned while they live
        assert [(s["pid"], s["command"]) for s in sends] == [(sent["pid"], sent["command"])]
        receiver.settimeout(60)  # the send process starts first
        assert receiver.recv(4096)
        answer = _post(server, "send-stop", {"pid": sent["pid"]})
        assert answer["message"] == "asked the send to end"
        assert wait_until(lambda: not process_alive(sent["pid"]), timeout=60)
        assert wait_until(lambda: _get(server, "sends")["sends"] == [], timeout=60)


def test_a_replay_is_listed_and_stopped_as_a_send(server: ReportServer, prepared: DataFolder,
                                                  demo_decoder: Any) -> None:
    """/api/replay spawns sirr replay of a range of a session; /api/sends lists it
    (kind replay, its session, range and target; sent from its status file) and send-stop ends it."""
    from datetime import datetime, timedelta, timezone

    from demo_messages import DEMO_PARSER_PATH, build_message
    from sirr.core import RuleEvaluator, process_packet
    from sirr.network import RawPacket
    from sirr.recording import SessionWriter

    start = datetime(2026, 12, 1, 9, 0, tzinfo=timezone.utc)
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as receiver:
        receiver.bind(("127.0.0.1", 0))
        receiver.settimeout(60)  # the replay process starts first
        port = receiver.getsockname()[1]
        writer = SessionWriter(prepared.recordings / f"demo@{port}", 10**6, 100, clock=lambda: start,
                               parser_module=Path(DEMO_PARSER_PATH))
        writer.start()
        payloads = [build_message(sequence=number) for number in range(40)]
        for number, payload in enumerate(payloads):  # one a second: the replay runs until stopped here
            packet = RawPacket(payload, start + timedelta(seconds=number), "192.0.2.7", 4000)
            writer.submit(process_packet(packet, demo_decoder, RuleEvaluator([])))
        assert writer.stop(timeout=60) and writer.session_directory is not None
        path = f"demo@{port}/{writer.session_directory.name}"

        assert _error(_post, server, "replay", {"path": "x/../y"})[1].startswith("not a session of the recordings")
        assert _error(_post, server, "replay", {"path": "demo@1/20261201-090000"})[1].startswith("no session demo@1/")
        assert _error(_post, server, "replay", {"path": path, "first": 41})[1] == \
            f"no message in that range: {path} has 40 messages"
        assert _error(_post, server, "replay", {"path": path, "first": 5, "until": 4})[0] == 400
        answer = _post(server, "replay", {"path": path, "first": 3, "until": 30})
        try:
            assert answer["command"] == f"sirr replay {shlex.quote(str(writer.session_directory))} --from '#3' --until '#30'"
            assert (answer["kind"], answer["session"], answer["first"], answer["until"], answer["host"], answer["port"]) \
                == ("replay", path, 3, 30, "127.0.0.1", port)
            assert receiver.recv(4096) == payloads[2]
            assert wait_until(lambda: (_get(server, "sends")["sends"] or [{}])[0].get("sent"), timeout=60)
            (listed,) = _get(server, "sends")["sends"]
            assert listed["pid"] == answer["pid"] and listed["started_here"] is True
            assert (listed["kind"], listed["session"], listed["first"], listed["until"], listed["port"], listed["count"]) \
                == ("replay", path, 3, 30, port, 28)
        finally:
            stopped = _post(server, "send-stop", {"pid": answer["pid"]})
        assert stopped["message"] == "asked the send to end"
        assert wait_until(lambda: not process_alive(answer["pid"]), timeout=60)
        assert wait_until(lambda: _get(server, "sends")["sends"] == [], timeout=60)
    assert not list((prepared.root / ".sending").glob("*.json"))  # ended as Ctrl+C: its file removed


def test_sends_started_together_have_a_log_each(server: ReportServer, tmp_path: Path) -> None:
    """D-43 point 3: ▷ of a target starts one sirr send for each of its lines at
    the same time; each send keeps its own log (before: one log for the sends of one second)."""
    import threading

    first = control._new_log(tmp_path / ".running", "send-20261129-101010")
    assert (first.name, control._new_log(tmp_path / ".running", "send-20261129-101010").name) == \
        ("send-20261129-101010.log", "send-20261129-101010-2.log")
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as receiver:
        receiver.bind(("127.0.0.1", 0))
        port = receiver.getsockname()[1]
        answers: list[dict[str, Any]] = []
        threads = [threading.Thread(target=lambda rate=rate: answers.append(_post(server, "send", {"protocol": "demo", "port": port, "rate": rate})))
                   for rate in (2, 3)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(30)
        try:
            assert len(answers) == 2 and len({answer["log"] for answer in answers}) == 2
            assert sorted(answer["command"] for answer in answers) == [f"sirr send demo --port {port} --rate {rate}" for rate in (2, 3)]
            for answer in answers:
                assert Path(answer["log"]).read_text(encoding="utf-8").startswith(f"$ {answer['command']}\n")
        finally:
            for answer in answers:
                _post(server, "send-stop", {"pid": answer["pid"]})
        assert wait_until(lambda: _get(server, "sends")["sends"] == [], timeout=60)


def test_start_refuses_a_folder_that_is_not_a_data_folder(tmp_path: Path) -> None:
    (tmp_path / "elsewhere").mkdir()
    report = ReportServer(tmp_path / "elsewhere")
    report.start()
    try:
        code, text = _error(_post, report, "start", {"protocol": "demo", "port": 5005})
        assert code == 400 and "is not the recordings folder of a data folder" in text
        assert _error(_get, report, "protocols")[0] == 400
    finally:
        report.stop()


@pytest.mark.skipif(sys.platform == "win32", reason="reads the process's output as it runs")
def test_serve_prints_one_line_and_ends_when_stdin_closes(prepared: DataFolder) -> None:
    process = subprocess.Popen([sys.executable, "-m", "sirr", "report", "--serve"], stdin=subprocess.PIPE,
                               stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, env=subprocess_env())
    try:
        assert process.stdout is not None and process.stdin is not None
        line = json.loads(process.stdout.readline())
        assert set(line) == {"url", "port", "token"} and line["url"].startswith(f"http://127.0.0.1:{line['port']}/?token=")
        with urllib.request.urlopen(f"http://127.0.0.1:{line['port']}/api/running?token={line['token']}", timeout=10) as response:
            assert json.loads(response.read())["text"] == "nothing listens"
        # communicate() closes the process's stdin (end of input: the server stops) and reads the rest;
        # closing stdin first makes communicate() fail on Python 3.12 (a flush of a closed file).
        stdout, stderr = process.communicate(timeout=10)
    finally:
        if process.poll() is None:
            process.kill()
            process.wait()
    assert process.returncode == EXIT_OK and stdout == "" and "Traceback" not in stderr


def test_the_arguments_a_request_stands_for() -> None:
    assert control.run_arguments({"protocols": ["meter", "status"], "ports": [5005, 5006], "rules": "bench"}) == \
        ["meter", "status", "--port", "5005,5006", "--rules", "bench"]
    assert control.run_arguments({"port": 5005}) == ["--port", "5005"]  # a port without a protocol (D-23)
    assert control.run_arguments({"saved": "lab"}) == ["--saved", "lab"]
    assert control.send_arguments({"protocol": "meter", "port": 6000, "host": "203.0.113.7", "invalid": 10, "set": ["a=1"],
                                   "wild": True, "keep": True, "save": "bench"}) == \
        ["meter", "--port", "6000", "--host", "203.0.113.7", "--invalid", "10", "--save", "bench", "--set", "a=1", "--wild", "--keep"]
    with pytest.raises(control.ControlError, match="protocols must be a list"):
        control.run_arguments({"protocols": "meter", "port": 1})


# D-32: protocols and rules files through the API, and the send preview -------------------

PROJECT = Path(__file__).resolve().parent.parent
requires_compiler = pytest.mark.skipif(
    __import__("shutil").which("kaitai-struct-compiler") is None, reason="Kaitai Struct compiler is not installed")


def test_rules_copy_through_the_api(server: ReportServer, prepared: DataFolder) -> None:
    prepared.rules_path("demo").write_text("[num_tags]\nmax = 3\n", encoding="utf-8")
    answer = _post(server, "rules-copy", {"protocol": "demo", "new": "bench"})
    assert answer["command"] == "sirr rules copy demo bench"
    assert answer["path"] == str(prepared.rules_path("demo", "bench"))
    assert prepared.rules_path("demo", "bench").read_text() == "[num_tags]\nmax = 3\n"
    # "from" the protocol's own file is the default and not written on the command line
    assert _post(server, "rules-copy", {"protocol": "demo", "new": "b2", "from": "demo"})["command"] == \
        "sirr rules copy demo b2"
    assert _post(server, "rules-copy", {"protocol": "demo", "new": "b3", "from": "bench"})["command"] == \
        "sirr rules copy demo b3 --from bench"
    code, text = _error(_post, server, "rules-copy", {"protocol": "demo", "new": "bench"})
    assert code == 400 and "demo has a rules file bench.rules.ini already" in text
    names = [r["name"] for p in _get(server, "protocols")["protocols"] if p["name"] == "demo" for r in p["rules_files"]]
    assert names == ["b2", "b3", "bench", "demo"]


@requires_compiler
def test_protocol_add_copy_and_delete_through_the_api(server: ReportServer, prepared: DataFolder, tmp_path: Path) -> None:
    source = tmp_path / "alpha.ksy"
    source.write_text((PROJECT / "schemas" / "demo" / "demo_protocol.ksy").read_text(), encoding="utf-8")
    added = _post(server, "protocol-add", {"file": str(source)})
    assert added["ok"] and added["name"] == "alpha" and added["command"] == f"sirr protocol add {shlex.quote(str(source))}"
    assert added["message"] == "Ready: sirr run alpha --port PORT" and added["report"] is None
    code, text = _error(_post, server, "protocol-add", {"file": str(source)})
    assert code == 400 and "protocol alpha exists already" in text
    updated = _post(server, "protocol-add", {"file": str(source), "update": True})
    assert updated["ok"] and updated["command"] == f"sirr protocol update {shlex.quote(str(source))}"
    # a .hexpat that converts only to a draft: no error, ok false, the report to show
    draft = _post(server, "protocol-add", {"file": str(PROJECT / "tests" / "fixtures" / "imhex" / "unsupported_constructs.hexpat"),
                                           "name": "gamma"})
    assert draft["ok"] is False and draft["report"].endswith("gamma.report.md") and Path(draft["report"]).is_file()
    assert "could not be converted completely" in "\n".join(draft["lines"])

    copied = _post(server, "protocol-copy", {"protocol": "alpha", "new": "alpha-b"})
    assert copied["command"] == "sirr protocol copy alpha alpha-b" and copied["message"].startswith("Copied protocol alpha")
    rows = {p["name"]: p for p in _get(server, "protocols")["protocols"]}
    assert rows["alpha-b"]["parser"] == "ok" and [r["name"] for r in rows["alpha-b"]["rules_files"]] == ["alpha-b"]
    code, text = _error(_post, server, "protocol-copy", {"protocol": "alpha", "new": "alpha-b"})
    assert code == 400 and "protocol alpha-b exists already" in text

    deleted = _post(server, "protocol-delete", {"name": "alpha-b"})
    assert deleted["command"] == "sirr protocol delete alpha-b --yes" and Path(deleted["trash"]).is_dir()
    assert "alpha-b" not in {p["name"] for p in _get(server, "protocols")["protocols"]}
    code, text = _error(_post, server, "protocol-delete", {"name": "alpha-b"})
    assert code == 400 and "there is no protocol alpha-b" in text
    code, text = _error(_post, server, "protocol-add", {"file": str(tmp_path / "missing.ksy")})
    assert code == 400 and "file not found" in text


def test_the_send_preview_is_what_sirr_send_makes(server: ReportServer, prepared: DataFolder) -> None:
    from sirr.cli.traffic import check_send_line, message_source

    body = {"protocol": "demo_with_rule", "port": 5005, "invalid": 3, "truncate": 5, "seed": 7,
            "set": ["header.version=2"], "keep": True, "save": "bench"}
    answer = _post(server, "send-preview", body)
    # nothing is kept, nothing is saved: the preview's command has neither
    assert answer["command"] == "sirr send demo_with_rule --port 5005 --invalid 3 --truncate 5 --seed 7 --set header.version=2"
    assert "header.version" in answer["fields"] and "samples[*].value" in answer["fields"]
    assert answer["rules_file"] == "demo_with_rule.rules.ini" and answer["rules"]
    messages = answer["messages"]
    assert [m["number"] for m in messages] == list(range(1, 9))
    assert [m["kind"] for m in messages][:5] == ["valid", "valid", "invalid", "valid", "truncated"]
    assert messages[4]["values"] == {} and messages[4]["note"].startswith("cut after")
    assert all(m["values"]["header.version"] == 2 for m in messages if m["kind"] != "truncated")
    assert isinstance(messages[0]["values"]["header.message_type"], str)  # an enum by its name, as the monitor shows it
    # the same seed, the same messages as the command's own generator
    expected = message_source(prepared, check_send_line(prepared, answer["command"].split()[2:]))
    first = next(expected.messages)
    assert first.number == 1 and len(first.payload) == messages[0]["size"]
    assert _post(server, "send-preview", body)["messages"] == messages
    assert len(_post(server, "send-preview", {**body, "preview": 3})["messages"]) == 3
    assert not (prepared.root / "sent").exists() and _get(server, "saved") == {"saved": []}
    # a send that cannot be made: the fields still come, with the reason
    refused = _post(server, "send-preview", {"protocol": "demo", "port": 5005, "invalid": 2})
    assert refused["messages"] == [] and "demo has no active rules" in refused["error"] and refused["fields"]
    unknown = _post(server, "send-preview", {"protocol": "nothing", "port": 5005})
    assert unknown["fields"] == [] and "no protocol 'nothing'" in unknown["error"]
    code, _ = _error(_post, server, "send-preview", {"protocol": "demo"})
    assert code == 400  # no port: the request itself is wrong


def test_the_schema_of_a_protocol_for_hover_and_completion(server: ReportServer, prepared: DataFolder) -> None:
    # /api/schema gives the fields of a protocol's schema, as `rules check` knows them.
    from sirr.protocols.schema import schema_fields

    answer = _get(server, "schema", protocol="demo")
    expected = schema_fields(prepared.protocol_folder("demo") / "demo.ksy")
    assert [f["path"] for f in answer["fields"]] == [f.path for f in expected]
    mode = next(f for f in answer["fields"] if f["kind"] == "enum")
    assert mode["enum"] and mode["describe"].startswith("enum ")
    assert _error(_get, server, "schema", protocol="gone")[0] == 400
    assert _error(_get, server, "schema", protocol="../demo")[0] == 400


# D-43 point 1: several protocols on one port through /api/start ------------------------

def test_a_start_with_two_protocols_it_cannot_tell_apart_is_refused_with_the_reason(
        server: ReportServer, prepared: DataFolder) -> None:
    # demo and demo_with_rule have the same format and no ID check: the check before start (D-08)
    # refuses, and the answer is its reason only (not the echoed command or an older start's lines).
    port = free_udp_port()
    log = prepared.root / ".running" / "run.log"
    log.parent.mkdir(parents=True, exist_ok=True)
    log.write_text("$ sirr run a b --port 1\nsirr: an older start\n", encoding="utf-8")
    code, text = _error(_post, server, "start", {"protocols": ["demo", "demo_with_rule"], "port": port})
    assert code == 400 and text.startswith(
        f"startup error: demo and demo_with_rule share port {port}, and SIRR cannot tell them apart: ")
    assert "Add an ID check to demo" in text and "\n" not in text and "older start" not in text and "$" not in text
    assert read_running(prepared) == []


def test_the_reason_of_a_run_that_ended_before_it_listened(tmp_path: Path) -> None:
    log = tmp_path / "run.log"
    log.write_text("$ sirr run a --port 1\nsirr: old\n$ sirr run b --port 2\nwarning: x\nsirr: startup error: new\n", encoding="utf-8")
    assert control._run_problem(log) == "startup error: new"
    log.write_text("$ sirr run b --port 2\nusage: sirr run\nsirr run: error: bad\n", encoding="utf-8")
    assert control._run_problem(log) == "usage: sirr run\nsirr run: error: bad"  # no "sirr: " line: the end of this start's output
    assert control._run_problem(tmp_path / "none.log") == ""


@requires_compiler
def test_a_start_with_several_protocols_on_one_port(server: ReportServer, prepared: DataFolder, tmp_path: Path,
                                                    monkeypatch: pytest.MonkeyPatch) -> None:
    from conftest import PROJECT_ROOT
    from sirr.protocols.add import add_protocol

    monkeypatch.setenv("PYTHONPATH", str(PROJECT_ROOT / "src"))  # the spawned sirr run: this source

    # Two message types that their ID checks tell apart (D-09): one start, one port, a run for each.
    for name, text in (("meter", 'struct Meter { u8 msg_id; std::assert(msg_id == 0x01, "not METER"); u32 time; };\nMeter meter @ 0x00;\n'),
                       ("status", 'struct Status { u8 msg_id; std::assert(msg_id == 0x02, "not STATUS"); u16 mode; };\nStatus status @ 0x00;\n')):
        source = tmp_path / f"{name}.hexpat"
        source.write_text("#pragma endian big\n" + text, encoding="utf-8")
        assert add_protocol(prepared, source).ok
    port = free_udp_port()
    started = _post(server, "start", {"protocols": ["meter", "status"], "port": port})
    assert started["command"] == f"sirr run meter status --port {port}" and started["runs"] == [f"meter@{port}", f"status@{port}"]
    running = _get(server, "running")["runs"]
    assert sorted(run["name"] for run in running) == [f"meter@{port}", f"status@{port}"]
    assert {run["pid"] for run in running} == {started["pid"]}  # one process listens on the port
    # The time of the check before start, in the log and in the answer; a second
    # start of the same protocols on the port takes the kept result.
    assert re.fullmatch(rf"Check of udp/{port} \(meter, status\): \d+\.\d\d s", started["lines"][0])
    assert len(started["lines"]) == 1 and started["lines"][0] in Path(started["log"]).read_text(encoding="utf-8")
    assert _post(server, "stop", {"port": port})["stopped"] == [f"meter@{port}", f"status@{port}"]
    cache = prepared.root / ".cache" / "checks"
    kept = sorted(path.name for path in cache.iterdir()) if cache.is_dir() else None
    again = _post(server, "start", {"protocols": ["meter", "status"], "port": port})
    # On a failure: the kept results before the second start, and the logs of both starts.
    assert again["lines"] == [f"Check of udp/{port} (meter, status): kept result"], (
        kept, Path(started["log"]).read_text(encoding="utf-8", errors="replace")[-1500:],
        Path(again["log"]).read_text(encoding="utf-8", errors="replace")[-1500:])
    assert _post(server, "stop", {"port": port})["stopped"] == [f"meter@{port}", f"status@{port}"]
    # A protocol alone on its port is not checked: no line.
    alone = _post(server, "start", {"protocol": "meter", "port": port})
    assert "lines" not in alone
    assert _post(server, "stop", {"port": port})["stopped"] == [f"meter@{port}"]


def test_the_last_lines_of_a_stopped_run_go_to_the_end_of_its_log(tmp_path: Path) -> None:
    """The starts of a run name share its log. A stop answers when the running files are gone;
    the stopped process still writes its last lines ("Stopped.") after that, when the next
    start may have begun. Those lines go to the end of the log, never over the lines of the
    next start: then the next start would show the check line of the earlier one."""
    log = tmp_path / "run.log"
    go = tmp_path / "go"
    late = ("import pathlib, sys, time\n"
            "while not pathlib.Path(sys.argv[1]).exists(): time.sleep(0.01)\n"
            "sys.stdout.buffer.write(b'Stopped.\\nThe session had no messages; it was removed.\\n')\n")
    with control.open_log(log) as output:
        output.write(b"$ sirr run meter status --port 9004\nCheck of udp/9004 (meter, status): 0.01 s\n")
        output.flush()
        stopped = subprocess.Popen([sys.executable, "-c", late, str(go)], stdout=output)
    try:
        with control.open_log(log) as output:  # the next start, while the stopped process ends
            output.write(b"$ sirr run meter status --port 9004\n")
            output.flush()
            subprocess.run([sys.executable, "-c",
                            "import sys; sys.stdout.buffer.write(b'Check of udp/9004 (meter, status): kept result\\n')"],
                           stdout=output, check=True, timeout=60)
        go.touch()
        assert stopped.wait(timeout=60) == 0
    finally:
        stopped.kill()
    assert control._check_lines(log) == ["Check of udp/9004 (meter, status): kept result"]
    assert log.read_bytes().splitlines() == [
        b"$ sirr run meter status --port 9004", b"Check of udp/9004 (meter, status): 0.01 s",
        b"$ sirr run meter status --port 9004", b"Check of udp/9004 (meter, status): kept result",
        b"Stopped.", b"The session had no messages; it was removed."]


def test_a_start_that_listens_after_more_than_three_seconds_is_accepted(
        prepared: DataFolder, monkeypatch: pytest.MonkeyPatch) -> None:
    """A first start of large schemas on a shared port checks them first (D-08),
    which can take seconds on Windows; the wait ends when the runs listen, not after 3 s."""
    import threading

    from conftest import make_run
    from sirr.run.running import register

    assert control.START_WAIT_SECONDS >= 30
    port = free_udp_port()
    name = f"{PLAIN_PROTOCOL}@{port}"
    spawned: list[subprocess.Popen[bytes]] = []

    def slow(data: DataFolder, arguments: list[str], log: Path) -> subprocess.Popen[bytes]:
        log.parent.mkdir(exist_ok=True)
        log.write_text(f"$ sirr run ...\nCheck of udp/{port} (a, b): 3.40 s\n", encoding="utf-8")
        process = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"])
        spawned.append(process)

        def listen() -> None:  # what the real run does once its check and its start are done
            time.sleep(3.4)
            register(prepared, make_run(prepared, PLAIN_PROTOCOL, port), pid=process.pid)

        threading.Thread(target=listen, daemon=True).start()
        return process

    monkeypatch.setattr(control, "spawn", slow)
    began = time.monotonic()
    try:
        answer = control.start_run(prepared, {"protocol": PLAIN_PROTOCOL, "port": port})
        waited = time.monotonic() - began
    finally:
        for process in spawned:
            process.kill()
            process.wait()
    assert answer["runs"] == [name] and answer["pid"] == spawned[0].pid
    assert answer["lines"] == [f"Check of udp/{port} (a, b): 3.40 s"]
    assert 3.4 <= waited < 10  # it ended as soon as the run listened


def test_a_start_that_does_not_listen_in_time_is_told_it_may_still_be_starting(
        prepared: DataFolder, monkeypatch: pytest.MonkeyPatch) -> None:
    """The run is not killed after the wait; the answer says that it may still be
    starting and shows in Monitor when it listens."""
    spawned: list[subprocess.Popen[bytes]] = []

    def checking(data: DataFolder, arguments: list[str], log: Path) -> subprocess.Popen[bytes]:
        log.parent.mkdir(exist_ok=True)
        log.write_text("$ sirr run ...\n", encoding="utf-8")
        spawned.append(subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"]))
        return spawned[-1]

    monkeypatch.setattr(control, "spawn", checking)
    monkeypatch.setattr(control, "START_WAIT_SECONDS", 0.3)
    try:
        with pytest.raises(control.ControlError) as refused:
            control.start_run(prepared, {"protocol": PLAIN_PROTOCOL, "port": free_udp_port()})
        assert spawned[0].poll() is None  # still running: not killed
    finally:
        for process in spawned:
            process.kill()
            process.wait()
    text = str(refused.value)
    assert text.startswith("sirr run did not listen within 0.3 s; it may still be starting, "
                           "and shows in Monitor when it listens (see ")
    assert text.endswith(".log)")
