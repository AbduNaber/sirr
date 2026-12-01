"""D-41 point 4: the terminal's s and r for a run that listens anywhere:
``sirr session save|reset --port N``, their request files and the control API actions."""

from __future__ import annotations

import json
import os
import struct
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest

import udp_test_sender
from conftest import PLAIN_PROTOCOL, free_udp_port, make_run, subprocess_env, wait_until
from demo_messages import build_message
from sirr.cli import EXIT_CONFIG_ERROR, EXIT_OK, OVERVIEW, main
from sirr.cli.run import StopWatcher
from sirr.protocols.library import DataFolder
from sirr.recording import SessionReader
from sirr.recording.session import is_session_directory
from sirr.report.server import ReportServer
from sirr.run.app import MonitorApp, MonitorGroup, create_apps
from sirr.run.running import (
    SessionRequestError,
    answer_session,
    ask_session,
    register,
    request_session,
    running_folder,
    running_path,
    session_answer_lines,
    session_requests,
    take_request,
    unregister,
    wait_for_answer,
)

OTHER_TYPE = b"XY" + build_message(sequence=1)[2:]  # another message type: the port's unmatched session


def _sessions(data: DataFolder, run: str) -> list[Path]:
    folder = data.recordings / run
    return sorted(p for p in folder.iterdir() if is_session_directory(p)) if folder.is_dir() else []


def _trashed(data: DataFolder, run: str) -> list[Path]:
    """The sessions of ``run`` in the data folder's trash (D-39)."""
    trash = data.root / ".trash"
    return sorted(trash.glob(f"*/recordings/{run}/*")) if trash.is_dir() else []


class TestRequestFiles:
    def test_a_request_is_taken_once_and_answered(self, prepared: DataFolder) -> None:
        register(prepared, make_run(prepared, "demo", 5005))
        request_id = request_session(prepared, "demo@5005", "save")
        ((name, found_id, action, path),) = session_requests(prepared, ["demo@5005", "other@5006"])
        assert (name, found_id, action) == ("demo@5005", request_id, "save")
        assert path == running_folder(prepared) / f"demo@5005.{request_id}.session"
        assert session_requests(prepared, ["other@5006"]) == []
        assert take_request(path) and not take_request(path)  # acted on once
        answer_session(prepared, "demo@5005", request_id, {"runs": [], "ok": True})
        assert wait_for_answer(prepared, "demo@5005", request_id, os.getpid(), 1.0) == {"runs": [], "ok": True}
        assert list(running_folder(prepared).glob("*.answer")) == []  # the command removed it
        with pytest.raises(ValueError, match="save or reset"):
            request_session(prepared, "demo@5005", "delete")

    def test_a_request_not_taken_in_time_is_withdrawn(self, prepared: DataFolder) -> None:
        register(prepared, make_run(prepared, "demo", 5005))
        request_id = request_session(prepared, "demo@5005", "reset")
        ticks = iter([0.0, 0.1, 9.0])
        with pytest.raises(SessionRequestError, match="did not take the request within 1 s; nothing was changed"):
            wait_for_answer(prepared, "demo@5005", request_id, os.getpid(), 1.0, clock=lambda: next(ticks),
                            sleep=lambda s: None)
        assert session_requests(prepared, ["demo@5005"]) == []  # it never acts later
        request_id = request_session(prepared, "demo@5005", "save")
        with pytest.raises(SessionRequestError, match="ended before it answered"):
            wait_for_answer(prepared, "demo@5005", request_id, 2**22 + 4321, 1.0)

    def test_stale_requests_go_when_a_run_starts_and_ends(self, prepared: DataFolder) -> None:
        run = make_run(prepared, "demo", 5005)
        register(prepared, run)
        request_session(prepared, "demo@5005", "reset")
        answer_session(prepared, "demo@5005", "abc", {"ok": True})
        register(prepared, run)  # a new process: the old one's requests and answers are not its own
        assert session_requests(prepared, ["demo@5005"]) == [] and not list(running_folder(prepared).glob("*.answer"))
        request_session(prepared, "demo@5005", "save")
        answer_session(prepared, "demo@5005", "def", {"ok": True})
        unregister(prepared, "demo@5005")
        assert session_requests(prepared, ["demo@5005"]) == []
        assert [p.name for p in running_folder(prepared).glob("*.answer")] == ["demo@5005.def.answer"]

    def test_nothing_listens(self, prepared: DataFolder, capsys: pytest.CaptureFixture[str]) -> None:
        register(prepared, make_run(prepared, "demo", 5006))
        with pytest.raises(SessionRequestError, match=r"nothing listens on port 5005 \(ports that do: 5006\)"):
            ask_session(prepared, 5005, "save")
        assert main(["session", "save", "--port", "5005"]) == EXIT_CONFIG_ERROR
        assert "nothing listens on port 5005" in capsys.readouterr().err
        assert main(["session", "reset", "--port", "5005"]) == EXIT_CONFIG_ERROR  # no question first
        assert "nothing listens on port 5005" in capsys.readouterr().err

    def test_reset_asks_and_refuses_without_a_terminal(self, prepared: DataFolder,
                                                       capsys: pytest.CaptureFixture[str],
                                                       monkeypatch: pytest.MonkeyPatch) -> None:
        register(prepared, make_run(prepared, "demo", 5005))
        monkeypatch.setattr(sys.stdin, "isatty", lambda: False)
        assert main(["session", "reset", "--port", "5005"]) == EXIT_CONFIG_ERROR
        assert "nothing was discarded; to reset without a question add --yes" in capsys.readouterr().err
        assert session_requests(prepared, ["demo@5005"]) == []
        monkeypatch.setattr(sys.stdin, "isatty", lambda: True)
        questions: list[str] = []
        monkeypatch.setattr("builtins.input", lambda question: questions.append(question) or "n")
        assert main(["session", "reset", "--port", "5005"]) == EXIT_OK
        assert questions == ["Discard the sessions of udp/5005 (demo@5005)? They go to the trash and the next ones "
                             "start. y/N "]
        assert "Nothing was discarded." in capsys.readouterr().out
        assert session_requests(prepared, ["demo@5005"]) == []

    def test_the_lines_of_an_answer(self) -> None:
        runs = [{"run": "demo@5005", "ended": "demo@5005/20261129-101500", "messages": 1234, "removed": False,
                 "trash": "/d/.trash/x", "problem": None, "next": "demo@5005/20261129-101730"},
                {"run": "port-5005-unmatched", "ended": "port-5005-unmatched/20261129-101500", "messages": 0,
                 "removed": True, "trash": None, "problem": None, "next": "port-5005-unmatched/20261129-101730"}]
        assert session_answer_lines({"action": "save", "runs": runs}) == [
            "New session: demo@5005/20261129-101500 kept (1,234 messages); the next session: demo@5005/20261129-101730",
            "port-5005-unmatched: the session had no messages; it was removed; the next session: "
            "port-5005-unmatched/20261129-101730"]
        assert session_answer_lines({"action": "reset", "runs": runs[:1]}) == [
            "Discarded demo@5005/20261129-101500 (1,234 messages): moved to the trash, /d/.trash/x (removed first "
            "when the disk limit is reached); the next session: demo@5005/20261129-101730"]

    def test_the_overview_names_the_commands(self) -> None:
        assert "session save --port N" in OVERVIEW and "session reset --port N" in OVERVIEW


class _Sender:
    """Sends demo messages (and every 5th one of another type) at a steady rate on a thread."""

    def __init__(self, port: int) -> None:
        import socket

        self.port = port
        self.sent = self.other = 0
        self._stop = threading.Event()
        self._socket = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        self._thread = threading.Thread(target=self._run, daemon=True)

    def _run(self) -> None:
        number = 0
        while not self._stop.is_set():
            number += 1
            other = number % 5 == 0
            self._socket.sendto(OTHER_TYPE if other else build_message(sequence=number), ("127.0.0.1", self.port))
            if other:
                self.other += 1
            else:
                self.sent += 1
            time.sleep(0.002)

    def __enter__(self) -> _Sender:
        self._thread.start()
        return self

    def __exit__(self, *exc: object) -> None:
        self._stop.set()
        self._thread.join()
        self._socket.close()


@pytest.fixture
def listening(prepared: DataFolder, monkeypatch: pytest.MonkeyPatch) -> Iterator[tuple[list[MonitorApp], StopWatcher]]:
    """``sirr run demo --port A`` (demo has an ID check: its port gets an unmatched session) and
    ``demo_parser`` on port B, in this process, with the watcher's thread polling."""
    monkeypatch.setattr(StopWatcher, "POLL_SECONDS", 0.05)
    demo, plain = make_run(prepared, "demo", free_udp_port()), make_run(prepared, PLAIN_PROTOCOL, free_udp_port())
    apps, _ = create_apps([demo])
    apps.append(MonitorApp.create(plain))
    group = MonitorGroup(apps)
    group.start()
    watcher = StopWatcher(prepared, apps, group)
    watcher.start()
    try:
        yield apps, watcher
    finally:
        watcher.close()
        group.stop()


def _recorded(session: Path) -> int:
    return len(SessionReader(session))


class TestAgainstARun:
    def test_save_ends_every_session_of_the_port_and_loses_no_datagram(
            self, prepared: DataFolder, listening: tuple[list[MonitorApp], StopWatcher],
            capsys: pytest.CaptureFixture[str]) -> None:
        apps, _ = listening
        demo, unmatched, plain = apps
        port = demo.config.port
        udp_test_sender.send("127.0.0.1", plain.config.port, iter([build_message(sequence=1)]), rate=1000, count=0)
        assert wait_until(lambda: plain.state.snapshot().received_count == 1, 30)
        first_plain = plain.writer.session_directory
        with _Sender(port) as sender:
            assert wait_until(lambda: demo.state.snapshot().received_count > 50, 30)
            assert main(["session", "save", "--port", str(port)]) == EXIT_OK
            assert wait_until(lambda: demo.state.snapshot().received_count > 50, 30)  # the next session receives
        # the last datagrams reach the socket: wait until each one sent is counted (the ended
        # session, then the next one's count), not for a fixed time
        ended_demo, ended_unmatched = _sessions(prepared, demo.config.name)[0], _sessions(prepared, unmatched.config.name)[0]
        assert wait_until(lambda: _recorded(ended_demo) + demo.state.snapshot().received_count == sender.sent
                          and _recorded(ended_unmatched) + unmatched.state.snapshot().received_count == sender.other, 30)
        assert MonitorGroup(apps).stop()  # every queued datagram is decoded and recorded
        out = capsys.readouterr().out.splitlines()
        (old_demo, new_demo), (old_unmatched, new_unmatched) = (_sessions(prepared, demo.config.name),
                                                                _sessions(prepared, unmatched.config.name))
        assert out == [
            f"New session: {demo.config.name}/{old_demo.name} kept ({_recorded(old_demo):,} messages); "
            f"the next session: {demo.config.name}/{new_demo.name}",
            f"New session: {unmatched.config.name}/{old_unmatched.name} kept ({_recorded(old_unmatched):,} messages); "
            f"the next session: {unmatched.config.name}/{new_unmatched.name}"]
        # the protocol's session and the port's unmatched session ended at the same moment
        assert SessionReader(old_demo).ended and SessionReader(old_unmatched).ended
        assert demo.writer.session_directory == new_demo
        # the other port of the process went on in its session
        assert plain.writer.session_directory == first_plain and len(_sessions(prepared, plain.config.name)) == 1
        # no datagram lost across the switch: each is in the ended session or in the next one
        assert _recorded(old_demo) > 0 and _recorded(new_demo) > 0
        assert _recorded(old_demo) + _recorded(new_demo) == sender.sent
        assert _recorded(old_unmatched) + _recorded(new_unmatched) == sender.other
        numbers = [struct.unpack(">I", reader.frame(n)[1][4:8])[0]
                   for reader in (SessionReader(old_demo), SessionReader(new_demo)) for n in range(len(reader))]
        assert numbers == [n for n in range(1, len(numbers) * 5 // 4 + 2) if n % 5][:len(numbers)]

    def test_reset_moves_the_sessions_into_the_one_trash(
            self, prepared: DataFolder, listening: tuple[list[MonitorApp], StopWatcher]) -> None:
        apps, _ = listening
        demo, unmatched, _plain = apps
        port = demo.config.port
        udp_test_sender.send("127.0.0.1", port, iter([build_message(sequence=n) for n in range(1, 4)] + [OTHER_TYPE]),
                             rate=1000, count=0)
        assert wait_until(lambda: demo.state.snapshot().received_count == 3
                          and unmatched.state.snapshot().received_count == 1, 30)
        ended = [demo.writer.session_directory, unmatched.writer.session_directory]
        answer = ask_session(prepared, port, "reset")
        assert answer["ok"] and answer["action"] == "reset" and answer["port"] == port
        assert [(row["run"], row["messages"]) for row in answer["runs"]] == [(demo.config.name, 3),
                                                                           (unmatched.config.name, 1)]
        for row, session in zip(answer["runs"], ended, strict=True):
            assert row["ended"] == f"{session.parent.name}/{session.name}" and not session.exists()
            assert Path(row["trash"]).is_dir() and Path(row["trash"]).parent == prepared.root / ".trash"
        assert [p.name for p in _trashed(prepared, demo.config.name)] == [ended[0].name]
        assert [p.name for p in _trashed(prepared, unmatched.config.name)] == [ended[1].name]
        assert _sessions(prepared, demo.config.name) == [demo.writer.session_directory]
        assert answer["runs"][0]["next"] == f"{demo.config.name}/{demo.writer.session_directory.name}"
        # the run goes on: the next session records
        udp_test_sender.send("127.0.0.1", port, iter([build_message(sequence=9)]), rate=1000, count=0)
        assert wait_until(lambda: demo.state.snapshot().received_count == 1, 30)

    def test_an_empty_session_is_removed_and_a_stopped_port_answers(
            self, prepared: DataFolder, listening: tuple[list[MonitorApp], StopWatcher]) -> None:
        apps, watcher = listening
        plain = apps[2]
        answer = ask_session(prepared, plain.config.port, "reset")
        ((row,),) = [answer["runs"]]
        assert row["removed"] and row["trash"] is None and answer["ok"]
        assert session_answer_lines(answer) == [f"{plain.config.name}: the session had no messages; it was removed; "
                                                f"the next session: {row['next']}"]
        assert watcher.switch_port(1, reset=False) == {"error": "nothing listens on port 1 in this process (it stopped)"}

    def test_the_control_api(self, prepared: DataFolder, listening: tuple[list[MonitorApp], StopWatcher]) -> None:
        apps, _ = listening
        demo = apps[0]
        port = demo.config.port
        udp_test_sender.send("127.0.0.1", port, iter([build_message(sequence=1)]), rate=1000, count=0)
        assert wait_until(lambda: demo.state.snapshot().received_count == 1, 30)
        report = ReportServer(prepared.recordings)
        report.start()
        try:
            first = demo.writer.session_directory
            answer = _post(report, "session-save", {"run": f"{demo.config.name}/{first.name}"})
            assert answer["command"] == f"sirr session save --port {port}" and answer["ok"]
            assert answer["runs"][0]["ended"] == f"{demo.config.name}/{first.name}" and first.exists()
            assert answer["message"] == "; ".join(answer["lines"]) and answer["lines"][0].startswith("New session: ")
            udp_test_sender.send("127.0.0.1", port, iter([build_message(sequence=2)]), rate=1000, count=0)
            assert wait_until(lambda: demo.state.snapshot().received_count == 1, 30)
            second = demo.writer.session_directory
            answer = _post(report, "session-reset", {"port": port})
            assert answer["command"] == f"sirr session reset --port {port} --yes"
            assert answer["runs"][0]["ended"] == f"{demo.config.name}/{second.name}" and not second.exists()
            assert answer["lines"][0].startswith(f"Discarded {demo.config.name}/{second.name} (1 message)")
            code, text = _refused(report, "session-save", {"port": 1})
            assert code == 400 and "nothing listens on port 1" in text
            code, text = _refused(report, "session-reset", {})
            assert code == 400 and "session reset needs port or run" in text
        finally:
            report.stop()


def _post(report: ReportServer, name: str, body: dict[str, Any]) -> Any:
    request = urllib.request.Request(f"http://127.0.0.1:{report.port}/api/{name}?token={report.token}",
                                     data=json.dumps(body).encode("utf-8"), method="POST",
                                     headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(request, timeout=30) as response:
        return json.loads(response.read())


def _refused(report: ReportServer, name: str, body: dict[str, Any]) -> tuple[int, str]:
    with pytest.raises(urllib.error.HTTPError) as error:
        _post(report, name, body)
    return error.value.code, error.value.read().decode("utf-8")


@pytest.mark.skipif(sys.platform == "win32", reason="the test reads the process's output as it runs")
def test_save_and_reset_a_run_in_the_background(prepared: DataFolder) -> None:
    """A ``sirr run`` started as a background process, as /api/start and VS Code start it."""
    port = free_udp_port()
    name = f"{PLAIN_PROTOCOL}@{port}"
    process = subprocess.Popen([sys.executable, "-m", "sirr", "run", PLAIN_PROTOCOL, "--port", str(port)],
                               stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
                               env=subprocess_env())

    def sirr(*words: str) -> subprocess.CompletedProcess[str]:
        return subprocess.run([sys.executable, "-m", "sirr", *words], capture_output=True, text=True,
                              env=subprocess_env(), timeout=60, stdin=subprocess.DEVNULL)

    try:
        assert wait_until(lambda: running_path(prepared, name).exists(), timeout=60)
        udp_test_sender.send("127.0.0.1", port, iter([build_message(sequence=n) for n in range(1, 4)]),
                             rate=1000, count=0)
        time.sleep(0.3)
        saved = sirr("session", "save", "--port", str(port))
        assert saved.returncode == EXIT_OK, saved.stderr
        (first, second) = _sessions(prepared, name)
        lines = saved.stdout.strip().splitlines()
        assert lines[0] == f"New session: {name}/{first.name} kept (3 messages); the next session: {name}/{second.name}"
        # D-42: the port's unmatched session (empty here) ends with it; its next session is the
        # only one left. (Not always named as the run's: "-2" is added when its first session
        # began in the same second, as on a busy computer, pytest -n auto.)
        (unmatched,) = _sessions(prepared, f"port-{port}-unmatched")
        assert lines[1:] == [f"port-{port}-unmatched: the session had no messages; it was removed; "
                             f"the next session: port-{port}-unmatched/{unmatched.name}"]
        udp_test_sender.send("127.0.0.1", port, iter([build_message(sequence=n) for n in range(4, 6)]),
                             rate=1000, count=0)
        time.sleep(0.3)
        refused = sirr("session", "reset", "--port", str(port))  # not a terminal, no --yes
        assert refused.returncode == EXIT_CONFIG_ERROR and "add --yes" in refused.stderr
        reset = sirr("session", "reset", "--port", str(port), "--yes")
        assert reset.returncode == EXIT_OK, reset.stderr
        assert reset.stdout.startswith(f"Discarded {name}/{second.name} (2 messages): moved to the trash, ")
        assert [p.name for p in _trashed(prepared, name)] == [second.name]
        (kept, third) = _sessions(prepared, name)
        assert kept == first and len(SessionReader(first)) == 3 and SessionReader(first).ended
        stop = sirr("stop", "--port", str(port))
        assert stop.returncode == EXIT_OK, stop.stderr
        stdout, stderr = process.communicate(timeout=60)
    finally:
        if process.poll() is None:
            process.kill()
            process.wait()
    assert process.returncode == EXIT_OK and "Traceback" not in stderr, stderr
    assert not third.exists()  # it had no messages: removed at the stop
    assert not list(running_folder(prepared).glob(f"{name}.*"))
