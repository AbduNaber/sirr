"""A port without a protocol (D-23): ``sirr run --port N``."""

from __future__ import annotations

import json
import socket
import subprocess
import sys
import time

import pytest

from conftest import PLAIN_PROTOCOL, free_udp_port, subprocess_env, wait_until
from sirr.run.app import MonitorApp
from sirr.cli import EXIT_CONFIG_ERROR, EXIT_OK, EXIT_USAGE, main
from sirr.cli.run import StopWatcher, bare_label, format_config_summary, parse_run_line
from sirr.protocols.library import DataFolder
from sirr.recording import SessionReader
from sirr.recording.index import Status
from sirr.run.running import read_running, register, request_stop
from sirr.run.runspec import build_port_runs


def test_the_run_description_of_a_port_without_a_protocol(prepared: DataFolder) -> None:
    (run,) = build_port_runs(prepared, [5005], "sirr run --port 5005")
    assert run.bare and run.is_unmatched and run.protocol is None and run.parser_module is None
    assert run.name == "port-5005-unmatched" and run.port == 5005 and run.bind_ip == "127.0.0.1"
    assert run.sessions_directory == prepared.recordings / "port-5005-unmatched"
    assert run.rules_file is None and run.schema is None and run.saved is None
    assert run.command == "sirr run --port 5005"
    two = build_port_runs(prepared, [5005, 5006], "", saved=("lab.run", 1))
    assert [r.name for r in two] == ["port-5005-unmatched", "port-5006-unmatched"] and two[1].saved == ("lab.run", 1)
    assert bare_label(run) == "udp/5005 · no protocol · datagrams are recorded as bytes"
    assert format_config_summary(run).startswith("Run: udp/5005 · no protocol · datagrams are recorded as bytes\n")
    # A saved line may be just the port (D-21).
    (saved,) = parse_run_line(prepared, ["--port", "5007"], ("lab.run", 3))
    assert saved.bare and saved.saved == ("lab.run", 3) and saved.command == "sirr run --port 5007"
    with pytest.raises(ValueError, match="--rules needs a protocol"):
        parse_run_line(prepared, ["--port", "5007", "--rules", "x"], ("lab.run", 1))


def test_every_datagram_is_recorded_as_bytes(prepared: DataFolder) -> None:
    (run,) = build_port_runs(prepared, [free_udp_port()], "sirr run --port N")
    app = MonitorApp.create_bare(run)
    app.start()
    try:
        assert app.unmatched_port == run.port and app.state.snapshot().raw_view
        payloads = [b"\x01\x02\x03", b"hello device", bytes(range(64))]
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sender:
            for payload in payloads:
                sender.sendto(payload, ("127.0.0.1", run.port))
        assert wait_until(lambda: app.state.snapshot().recording is not None
                          and app.state.snapshot().recording.written_count == 3)  # type: ignore[union-attr]
        snapshot = app.state.snapshot()
        assert snapshot.latest_payload == payloads[-1] and snapshot.previous_payload == payloads[1]
        assert snapshot.received_count == 3 and snapshot.decoded_count == 0
    finally:
        assert app.stop()
    session = app.writer.session_directory
    assert session is not None and session.parent.name == f"port-{run.port}-unmatched"
    reader = SessionReader(session)
    assert [reader.frame(n)[1] for n in range(3)] == payloads
    assert all(entry.status == Status.ERROR for _, entry in reader.entries())
    record = reader.record(0)
    assert record["decode_status"] == "error" and record["error"]["kind"] == "Unmatched"
    assert record["error"]["message"] == "no protocol on this port: recorded as bytes"
    info = json.loads((session / "session.json").read_text(encoding="utf-8"))
    assert info["protocol"] is None and info["port"] == run.port and info["unmatched_port"] == run.port
    assert info["command"] == "sirr run --port N" and info["saved"] is None and info["parser_module"] is None
    assert info["counters"]["recorded"] == 3
    # review opens it, as it opens any unmatched session.
    assert main(["review", f"port-{run.port}-unmatched"]) == EXIT_OK


def test_the_registry_lists_it_and_stop_ends_it(prepared: DataFolder, capsys: pytest.CaptureFixture[str]) -> None:
    (run,) = build_port_runs(prepared, [free_udp_port()], "")
    app = MonitorApp.create_bare(run)
    app.start()
    watcher = StopWatcher(prepared, [app], app)
    try:
        (found,) = read_running(prepared)
        assert found.name == run.name and found.protocol is None
        assert main(["status"]) == EXIT_OK
        out = capsys.readouterr().out
        assert out.splitlines()[1].split()[:3] == [str(run.port), "-", "-"]
        request_stop(prepared, run.name)
        assert watcher.check() == [run.port]
        assert app.stopped and app._stop_requested.is_set() and read_running(prepared) == []
    finally:
        watcher.close()
        app.stop()
    with pytest.raises(ValueError, match="unmatched session"):
        register(prepared, run.unmatched(run.port))  # a port's companion still has no file


def test_the_command_line(prepared: DataFolder, monkeypatch: pytest.MonkeyPatch,
                          capsys: pytest.CaptureFixture[str]) -> None:
    created: list = []  # type: ignore[type-arg]

    class FakeApp:
        unmatched_port = None

        def __init__(self, config) -> None:  # type: ignore[no-untyped-def]
            from types import SimpleNamespace

            self.config = config
            self.unmatched_port = config.port
            self.writer = SimpleNamespace(session_directory=config.sessions_directory / "S",
                                          recovered_sessions=[], session_removed=False)

        @classmethod
        def create_bare(cls, config):  # type: ignore[no-untyped-def]
            created.append(cls(config))
            return created[-1]

        def start(self) -> None:
            pass

        def run_until_stopped(self, presenter) -> bool:  # type: ignore[no-untyped-def]
            return True

    monkeypatch.setattr("sirr.cli.run.MonitorApp", FakeApp)
    assert main(["run", "--port", "5005"]) == EXIT_OK
    out = capsys.readouterr().out
    assert "Run: udp/5005 · no protocol · datagrams are recorded as bytes" in out
    assert f"recording: {prepared.recordings / 'port-5005-unmatched'}" in out
    assert created[0].config.bare and created[0].config.command == "sirr run --port 5005"
    with pytest.raises(SystemExit) as exc_info:
        main(["run", "--port", "5005", "--rules", "x"])
    assert exc_info.value.code == EXIT_USAGE and "--rules needs a protocol" in capsys.readouterr().err
    assert main(["run"]) == EXIT_USAGE
    err = capsys.readouterr().err
    assert "or a port alone to see what arrives" in err and "Your protocols" in err
    assert main(["saved", "add", "lab", "--port", "5009"]) == EXIT_OK
    assert (prepared.saved / "lab.run").read_text() == "--port 5009\n"
    assert main(["run"]) == EXIT_USAGE
    assert "Saved runs: lab (sirr run --saved NAME)" in capsys.readouterr().err
    assert main(["run", "--saved", "lab"]) == EXIT_OK
    assert created[-1].config.name == "port-5009-unmatched" and created[-1].config.saved == ("lab.run", 1)
    assert main(["run", "--port", "5005", "--save", "lab2"]) == EXIT_OK
    assert (prepared.saved / "lab2.run").read_text() == "--port 5005\n"
    assert main(["run", "gone", "--port", "5005"]) == EXIT_CONFIG_ERROR  # a protocol is still checked


@pytest.mark.skipif(sys.platform == "win32", reason="the test reads the process's output as it runs")
def test_raw_datagrams_sent_to_a_bare_port_end_up_in_its_unmatched_session(prepared: DataFolder) -> None:
    port = free_udp_port()
    process = subprocess.Popen(
        [sys.executable, "-m", "sirr", "run", "--port", str(port)],
        stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, env=subprocess_env(),
    )
    seen = []
    try:
        assert process.stdout is not None
        for line in process.stdout:
            seen.append(line)
            if line.startswith("Listening"):
                break
        payloads = [b"\x00\x01", b"anything at all", bytes(200)]
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sender:
            for payload in payloads:
                sender.sendto(payload, ("127.0.0.1", port))
                time.sleep(0.05)
        time.sleep(0.5)
        stop = subprocess.run([sys.executable, "-m", "sirr", "stop", "--port", str(port)], capture_output=True,
                              text=True, env=subprocess_env(), timeout=30)
        assert stop.returncode == EXIT_OK, stop.stderr
        stdout, stderr = process.communicate(timeout=15)
    finally:
        if process.poll() is None:
            process.kill()
            process.wait()
    assert process.returncode == EXIT_OK, stderr
    assert "Traceback" not in stderr
    assert f"Run: udp/{port} · no protocol · datagrams are recorded as bytes\n" in seen
    assert "received=3 decoded=0 errors=3" in stdout and "Stopped." in stdout
    (session,) = [p for p in (prepared.recordings / f"port-{port}-unmatched").iterdir() if p.is_dir()]
    reader = SessionReader(session)
    assert [reader.frame(n)[1] for n in range(3)] == payloads and reader.ended
    assert PLAIN_PROTOCOL not in json.dumps(json.loads((session / "session.json").read_text(encoding="utf-8")))  # no guess
