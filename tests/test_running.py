"""``sirr status`` and ``sirr stop``: the running registry and stop requests (D-22)."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import time

import pytest

import udp_test_sender
from conftest import PLAIN_PROTOCOL, free_udp_port, install_protocol, make_run, subprocess_env, wait_until
from demo_messages import DEMO_PARSER_PATH, build_message
from sirr.run.app import MonitorApp, MonitorGroup
from sirr.cli import EXIT_CONFIG_ERROR, EXIT_OK, main
from sirr.cli.run import StopWatcher
from sirr.protocols.library import DataFolder
from sirr.recording import SessionReader
from sirr.run.running import (
    RunningRun,
    line_run,
    matching,
    process_alive,
    prune,
    read_running,
    register,
    request_stop,
    running_path,
    saved_owners,
    stop_path,
    stop_requested,
    unregister,
    wait_until_gone,
)


class TestRegistry:
    def test_a_running_file_per_run(self, prepared: DataFolder) -> None:
        run = make_run(prepared, "demo", 5005)
        path = register(prepared, run)
        assert path == prepared.root / ".running" / "demo@5005.json"
        record = json.loads(path.read_text(encoding="utf-8"))
        assert record["pid"] == os.getpid() and record["protocol"] == "demo" and record["port"] == 5005
        assert record["rules_file"] == "demo.rules.ini" and record["saved"] is None
        assert record["command"] == "sirr run demo --port 5005" and record["start"].endswith("+00:00")
        # The run's NO DATA timeout, for the bar of a live tab.
        assert record["no_data_timeout"] == run.settings.no_data_timeout_seconds
        # Its parent: a launcher (a Windows virtual environment's python.exe) knows its run by it.
        assert record["parent"] == os.getppid()
        (found,) = read_running(prepared)
        assert found.name == "demo@5005" and found.origin == "ad hoc"
        assert found.no_data_timeout == run.settings.no_data_timeout_seconds
        # A running file of 0.25 or before has no timeout: it is read, without one.
        del record["no_data_timeout"]
        path.write_text(json.dumps(record), encoding="utf-8")
        (old,) = read_running(prepared)
        assert old.name == "demo@5005" and old.no_data_timeout is None
        register(prepared, run)
        from dataclasses import replace

        register(prepared, replace(make_run(prepared, PLAIN_PROTOCOL, 5006), saved=("lab.run", 2)))
        assert [run.origin for run in read_running(prepared)] == ["ad hoc", "lab.run line 2"]
        with pytest.raises(ValueError, match="unmatched session"):
            register(prepared, run.unmatched(5005))
        unregister(prepared, "demo@5005")
        assert [run.name for run in read_running(prepared)] == [f"{PLAIN_PROTOCOL}@5006"]

    def test_a_stale_stop_request_goes_when_the_run_starts(self, prepared: DataFolder) -> None:
        run = make_run(prepared, "demo", 5005)
        prepared.root.joinpath(".running").mkdir()
        request_stop(prepared, "demo@5005")
        register(prepared, run)
        assert not stop_requested(prepared, "demo@5005")
        request_stop(prepared, "demo@5005")
        assert stop_requested(prepared, "demo@5005") and stop_path(prepared, "demo@5005").is_file()
        unregister(prepared, "demo@5005")
        assert not stop_path(prepared, "demo@5005").exists()

    def test_prune_removes_the_files_of_dead_processes(self, prepared: DataFolder) -> None:
        register(prepared, make_run(prepared, "demo", 5005))
        dead = running_path(prepared, "x@1")
        dead.write_text(json.dumps({"name": "x@1", "pid": 2**22 + 12345, "protocol": "x", "port": 1,
                                    "rules_file": None, "saved": None, "start": "2026-11-23T10:00:00+00:00",
                                    "command": "sirr run x --port 1"}), encoding="utf-8")
        (prepared.root / ".running" / "broken.json").write_text("{", encoding="utf-8")
        alive, gone = prune(prepared)
        assert [run.name for run in alive] == ["demo@5005"] and [run.name for run in gone] == ["x@1"]
        assert not dead.exists()
        assert process_alive(os.getpid()) and not process_alive(0) and not process_alive(-1)

    def test_the_windows_check_asks_the_kernel(self, monkeypatch: pytest.MonkeyPatch) -> None:
        import ctypes
        from types import SimpleNamespace

        calls: list[tuple[str, tuple]] = []  # type: ignore[type-arg]
        exit_codes = {7: 259, 8: 0}  # 7 runs (STILL_ACTIVE), 8 ended, 9 does not exist

        def open_process(access: int, inherit: bool, pid: int) -> int:
            calls.append(("OpenProcess", (access, inherit, pid)))
            return pid if pid in exit_codes else 0

        def exit_code(handle: int, code: object) -> int:
            ctypes.cast(code, ctypes.POINTER(ctypes.c_ulong))[0] = exit_codes[handle]  # type: ignore[arg-type]
            return 1

        kernel32 = SimpleNamespace(OpenProcess=open_process, GetExitCodeProcess=exit_code,
                                   CloseHandle=lambda handle: calls.append(("CloseHandle", (handle,))))
        monkeypatch.setattr(sys, "platform", "win32")
        monkeypatch.setattr(ctypes, "windll", SimpleNamespace(kernel32=kernel32), raising=False)
        assert process_alive(7) is True and process_alive(8) is False and process_alive(9) is False
        assert calls[0] == ("OpenProcess", (0x1000, False, 7)) and ("CloseHandle", (7,)) in calls
        assert ("CloseHandle", (8,)) in calls and not any(call == ("CloseHandle", (9,)) for call in calls)

    def test_matching(self) -> None:
        def run(name: str, port: int, saved: dict | None) -> RunningRun:  # type: ignore[type-arg]
            return RunningRun(name, 1, name.split("@")[0], port, None, saved, "2026-11-23T10:00:00+00:00", "")

        runs = [run("meter@5005", 5005, {"file": "lab.run", "line": 1}), run("status@5005", 5005, None),
                run("meter@5006", 5006, {"file": "lab.run", "line": 2})]
        assert [r.name for r in matching(runs, port=5005)] == ["meter@5005", "status@5005"]
        assert [r.name for r in matching(runs, saved="lab")] == ["meter@5005", "meter@5006"]
        assert matching(runs, everything=True) == runs and matching(runs) == [] and matching(runs, port=1) == []

    def test_a_saved_line_read_as_the_monitor_tree_reads_it(self) -> None:
        assert line_run(["meter", "status", "--port", "5005,5006", "--rules", "bench"]) == \
            (frozenset({"meter", "status"}), (5005, 5006))
        assert line_run(["--port=5005"]) == (frozenset(), (5005,))  # a port without a protocol
        assert line_run(["meter"]) is None and line_run(["meter", "--port", "x"]) is None

    def test_a_run_started_before_it_was_saved_belongs_to_its_saved_run(
            self, prepared: DataFolder, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
        """``sirr run demo --port 5005`` started, then saved into ``lab``. It belongs
        to lab as the Monitor tree shows it: /api/running says so (``saved_how: matched``), and
        ``sirr stop --saved lab`` and /api/stop with ``saved`` stop it. Same port and the same
        protocols; a shared port is one run; the first saved line (by name, then line) wins."""
        from dataclasses import replace

        from sirr.report import control, queries
        from sirr.run.saved import add_line

        plain = PLAIN_PROTOCOL
        register(prepared, make_run(prepared, "demo", 5005))  # saved later, by lab line 2
        register(prepared, make_run(prepared, plain, 5006))  # a line with other protocols: not saved
        register(prepared, replace(make_run(prepared, plain, 5008), saved=("lab.run", 3)))  # started from lab
        register(prepared, make_run(prepared, "demo", 5010))  # a shared port: one run of two protocols
        register(prepared, make_run(prepared, plain, 5010))
        add_line(prepared, "bench", "run", ["demo", "--port", "5005"])  # saved twice: the first by name wins
        add_line(prepared, "lab", "run", [plain, "demo", "--port", "5006"])
        add_line(prepared, "lab", "run", ["demo", "--port", "5005"])
        add_line(prepared, "lab", "run", [plain, "--port", "5008"])
        add_line(prepared, "lab", "run", ["demo", "--port", "5010"])  # not the same protocols
        add_line(prepared, "lab", "run", [plain, "demo", "--port", "5010,5011", "--rules", "x"])

        alive, _ = prune(prepared)
        owners = saved_owners(prepared, alive)
        assert owners == {"demo@5005": ({"file": "bench.run", "line": 1}, "matched"),
                          f"{plain}@5008": ({"file": "lab.run", "line": 3}, "started"),
                          "demo@5010": ({"file": "lab.run", "line": 5}, "matched"),
                          f"{plain}@5010": ({"file": "lab.run", "line": 5}, "matched")}
        status = queries.running_status(prepared.recordings)
        by_name = {run["name"]: run for run in status["runs"]}
        assert by_name["demo@5005"]["saved"] == {"file": "bench.run", "line": 1}
        assert by_name["demo@5005"]["saved_how"] == "matched"
        assert by_name["demo@5005"]["origin"] == "bench.run line 1 (matched)"
        assert by_name[f"{plain}@5008"]["saved_how"] == "started" and by_name[f"{plain}@5008"]["origin"] == "lab.run line 3"
        assert by_name[f"{plain}@5006"]["saved"] is None and "saved_how" not in by_name[f"{plain}@5006"]
        assert status["text"] == "bench: 5005 · lab: 5008, 5010 · ad hoc: 5006"
        # What session.json and the running file record stays what the run was started with.
        assert [run.saved for run in read_running(prepared) if run.name == "demo@5005"] == [None]

        assert sorted(run.name for run in matching(alive, saved="lab", owners=owners)) == \
            sorted([f"{plain}@5008", "demo@5010", f"{plain}@5010"])
        assert [run.name for run in matching(alive, saved="lab")] == [f"{plain}@5008"]  # without owners: started only
        monkeypatch.setattr(control, "STOP_WAIT_SECONDS", 0.05)  # nobody removes the files here
        stopped = control.stop_runs(prepared, {"saved": "bench"})
        assert stopped["asked"] == ["demo@5005"] and stopped["command"] == "sirr stop --saved bench"
        assert stop_requested(prepared, "demo@5005") and not stop_requested(prepared, f"{plain}@5006")
        assert main(["stop", "--saved", "lab", "--no-wait"]) == EXIT_OK
        out = capsys.readouterr().out
        assert f"Asked demo@5010 (process {os.getpid()}, lab.run line 5 (matched)) to stop" in out
        assert f"Asked {plain}@5008 (process {os.getpid()}, lab.run line 3) to stop" in out and "5006" not in out
        assert main(["status"]) == EXIT_OK
        lines = capsys.readouterr().out.splitlines()
        assert any(line.startswith("5005") and "bench.run line 1 (matched)" in line for line in lines)
        assert any(line.startswith("5006") and " ad hoc " in line for line in lines)

    def test_wait_until_gone(self, prepared: DataFolder) -> None:
        register(prepared, make_run(prepared, "demo", 5005))
        ticks = iter([0.0, 0.1, 0.2, 9.0])
        assert wait_until_gone(prepared, ["demo@5005"], 1.0, clock=lambda: next(ticks), sleep=lambda s: None) == ["demo@5005"]
        unregister(prepared, "demo@5005")
        assert wait_until_gone(prepared, ["demo@5005"], 1.0) == []


class TestStopWatcher:
    def test_a_request_ends_one_port_and_the_last_one_ends_the_process(self, prepared: DataFolder) -> None:
        install_protocol(prepared.root, "meter", DEMO_PARSER_PATH)
        runs = [make_run(prepared, "meter", free_udp_port()), make_run(prepared, "meter", free_udp_port())]
        apps = [MonitorApp.create(run) for run in runs]
        group = MonitorGroup(apps)
        group.start()
        watcher = StopWatcher(prepared, apps, group)
        try:
            assert sorted(run.name for run in read_running(prepared)) == sorted(run.name for run in runs)
            assert watcher.check() == []
            host, port = apps[0].receiver.address
            udp_test_sender.send(host, port, iter([build_message(sequence=1)]), rate=1000, count=0)
            assert wait_until(lambda: apps[0].state.snapshot().received_count == 1, 30)
            request_stop(prepared, runs[0].name)
            assert watcher.check() == [runs[0].port]
            assert apps[0].stopped and not apps[1].stopped
            assert [run.name for run in read_running(prepared)] == [runs[1].name]
            assert not group._stop_requested.is_set()
            session = apps[0].writer.session_directory
            assert session is not None and len(SessionReader(session)) == 1 and SessionReader(session).ended
            # The second request ends the last run: the process is asked to end.
            request_stop(prepared, runs[1].name)
            assert watcher.check() == [runs[1].port]
            assert group._stop_requested.is_set() and read_running(prepared) == []
            assert group.stop()  # as the main thread does at the end: nothing to do twice
        finally:
            watcher.close()
            group.stop()

    def test_the_thread_polls_and_the_unmatched_session_follows_its_port(self, prepared: DataFolder,
                                                                        monkeypatch: pytest.MonkeyPatch) -> None:
        from sirr.run.app import create_apps

        monkeypatch.setattr(StopWatcher, "POLL_SECONDS", 0.05)
        run = make_run(prepared, "demo", free_udp_port())
        apps, _ = create_apps([run])
        demo, unmatched = apps
        group = MonitorGroup(apps)
        group.start()
        watcher = StopWatcher(prepared, apps, group)
        watcher.start()
        try:
            assert [r.name for r in read_running(prepared)] == [run.name]  # no file for the unmatched session
            request_stop(prepared, run.name)
            assert wait_until(lambda: demo.stopped and unmatched.stopped and group._stop_requested.is_set(), 30)
            assert read_running(prepared) == []
        finally:
            watcher.close()
            group.stop()


class TestCommands:
    def test_status_and_stop_without_runs(self, prepared: DataFolder, capsys: pytest.CaptureFixture[str]) -> None:
        assert main(["status"]) == EXIT_OK
        assert "Nothing listens now" in capsys.readouterr().out
        assert main(["stop", "--all"]) == EXIT_OK
        assert "nothing to stop" in capsys.readouterr().out
        assert main(["stop", "--port", "5005"]) == EXIT_OK
        assert "Nothing listens on port 5005" in capsys.readouterr().out
        assert main(["stop", "--saved", "lab"]) == EXIT_OK
        assert "No run of the saved run lab" in capsys.readouterr().out
        with pytest.raises(SystemExit):
            main(["stop"])

    def test_status_lists_the_live_runs_and_drops_the_dead(self, prepared: DataFolder,
                                                           capsys: pytest.CaptureFixture[str]) -> None:
        from dataclasses import replace

        register(prepared, replace(make_run(prepared, "demo", 5005), saved=("lab.run", 1)))
        dead = make_run(prepared, PLAIN_PROTOCOL, 5006)
        register(prepared, dead, pid=2**22 + 777)
        assert main(["status"]) == EXIT_OK
        out, err = capsys.readouterr()
        assert f"Removed the running file of {dead.name}: process {2**22 + 777} does not exist" in err
        lines = out.splitlines()
        assert lines[0].split() == ["PORT", "PROTOCOL", "RULES", "ORIGIN", "SINCE", "PID"]
        assert lines[1].split()[:4] == ["5005", "demo", "demo.rules.ini", "lab.run"] and str(os.getpid()) in lines[1]
        assert len([line for line in lines if line and line[0].isdigit()]) == 1

    def test_stop_asks_and_waits(self, prepared: DataFolder, monkeypatch: pytest.MonkeyPatch,
                                 capsys: pytest.CaptureFixture[str]) -> None:
        import sirr.cli.running as running_cli

        register(prepared, make_run(prepared, "demo", 5005))
        register(prepared, make_run(prepared, PLAIN_PROTOCOL, 5005))
        register(prepared, make_run(prepared, "demo", 5006))
        monkeypatch.setattr(running_cli, "STOP_WAIT_SECONDS", 0.3)
        assert main(["stop", "--port", "5005"]) == EXIT_CONFIG_ERROR  # nobody removes the files here
        out, err = capsys.readouterr()
        assert "Asked demo@5005 (process" in out and f"Asked {PLAIN_PROTOCOL}@5005" in out and "demo@5006" not in out
        assert stop_requested(prepared, "demo@5005") and not stop_requested(prepared, "demo@5006")
        assert "still stopping after 0.3 s" in err
        assert main(["stop", "--all", "--no-wait"]) == EXIT_OK
        assert "Asked demo@5006" in capsys.readouterr().out and stop_requested(prepared, "demo@5006")


@pytest.mark.skipif(sys.platform == "win32", reason="the test reads the process's output as it runs")
def test_stop_ends_a_run_another_terminal_started(prepared: DataFolder) -> None:
    port = free_udp_port()
    process = subprocess.Popen(
        [sys.executable, "-m", "sirr", "run", PLAIN_PROTOCOL, "--port", str(port)],
        stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, env=subprocess_env(),
    )
    try:
        assert process.stdout is not None
        for line in process.stdout:
            if line.startswith("Listening"):
                break
        assert wait_until(lambda: running_path(prepared, f"{PLAIN_PROTOCOL}@{port}").exists(), 30)
        status = subprocess.run([sys.executable, "-m", "sirr", "status"], capture_output=True, text=True,
                                env=subprocess_env(), timeout=30)
        assert str(port) in status.stdout and str(process.pid) in status.stdout
        udp_test_sender.send("127.0.0.1", port, iter([build_message(sequence=n) for n in range(3)]), rate=1000, count=0)
        time.sleep(0.3)
        stop = subprocess.run([sys.executable, "-m", "sirr", "stop", "--port", str(port)], capture_output=True,
                              text=True, env=subprocess_env(), timeout=30)
        assert stop.returncode == EXIT_OK, stop.stderr
        assert f"Stopped: {PLAIN_PROTOCOL}@{port}" in stop.stdout
        stdout, stderr = process.communicate(timeout=60)
    finally:
        if process.poll() is None:
            process.kill()
            process.wait()
    assert process.returncode == EXIT_OK, stderr
    assert "Traceback" not in stderr
    assert "received=3 decoded=3" in stdout and "Stopped." in stdout and "Session: " in stdout
    assert not running_path(prepared, f"{PLAIN_PROTOCOL}@{port}").exists()
    (session,) = [p for p in (prepared.recordings / f"{PLAIN_PROTOCOL}@{port}").iterdir() if p.is_dir()]
    reader = SessionReader(session)
    assert len(reader) == 3 and reader.ended
    # The port is free again at once: a new run on it starts.
    again = subprocess.Popen([sys.executable, "-m", "sirr", "run", PLAIN_PROTOCOL, "--port", str(port)],
                             stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
                             env=subprocess_env())
    try:
        assert again.stdout is not None
        assert any(line.startswith("Listening") for line in again.stdout)
    finally:
        again.kill()
        again.wait()
