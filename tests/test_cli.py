from __future__ import annotations

import shutil
import signal
import socket
import subprocess
import sys
import time
from collections.abc import Callable
from pathlib import Path
from types import SimpleNamespace

import pytest

import udp_test_sender
from conftest import PLAIN_PROTOCOL, free_udp_port, install_protocol, subprocess_env
from demo_messages import DEMO_PARSER_PATH, build_message
from sirr import __version__
from sirr.cli import (
    EXIT_CONFIG_ERROR,
    EXIT_OK,
    EXIT_SHUTDOWN_INCOMPLETE,
    EXIT_STARTUP_ERROR,
    EXIT_USAGE,
    main,
)
from sirr.protocols.library import DataFolder
from sirr.run.runspec import RunSpec

WriteSettings = Callable[..., Path]


def test_version_option(capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["--version"]) == EXIT_OK
    assert capsys.readouterr().out.strip() == f"sirr {__version__}"


@pytest.mark.parametrize("arguments", [[], ["--help"], ["help"]])
def test_overview_lists_the_commands(arguments: list[str], capsys: pytest.CaptureFixture[str]) -> None:
    assert main(arguments) == EXIT_OK
    out = capsys.readouterr().out
    assert out.startswith("usage: sirr COMMAND")
    for command in ("run", "protocol add", "protocol list", "rules check", "rules edit", "send",
                    "report", "review", "export", "open", "SIRR_DATA"):
        assert command in out


def test_unknown_command_is_usage_error(capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["--config", "x.ini"]) == EXIT_USAGE
    assert "unknown command '--config'" in capsys.readouterr().err


def test_run_unknown_argument_is_usage_error(capsys: pytest.CaptureFixture[str]) -> None:
    with pytest.raises(SystemExit) as exc_info:
        main(["run", "--bogus"])
    assert exc_info.value.code == 2
    assert "unrecognized arguments" in capsys.readouterr().err


class FakeApp:
    """Stands in for MonitorApp so CLI tests do not open sockets."""

    created: list[FakeApp] = []
    drained = True
    unmatched_port = None

    def __init__(self, config: RunSpec) -> None:
        self.config = config
        self.started = False
        self.writer = SimpleNamespace(
            session_directory=config.sessions_directory / "SESSION", recovered_sessions=[],
            session_removed=False,
        )

    @classmethod
    def create(cls, config: RunSpec) -> FakeApp:
        app = cls(config)
        cls.created.append(app)
        return app

    def start(self) -> None:
        self.started = True

    def run_until_stopped(self, presenter: object) -> bool:
        self.presenter = presenter
        return self.drained


@pytest.fixture
def fake_app(monkeypatch: pytest.MonkeyPatch) -> type[FakeApp]:
    FakeApp.created = []
    FakeApp.drained = True
    monkeypatch.setattr("sirr.cli.run.MonitorApp", FakeApp)
    # Each config on its own monitor, without the selection of a port (tested elsewhere).
    monkeypatch.setattr("sirr.cli.run.create_apps", lambda configs, report=None: ([FakeApp.create(c) for c in configs], []))
    return FakeApp


def test_a_protocol_on_a_port_starts_the_monitor(
    write_settings: WriteSettings, fake_app: type[FakeApp], capsys: pytest.CaptureFixture[str]
) -> None:
    write_settings(processing={"queue_capacity": 64}, monitor={"refresh_rate_hz": 10, "no_data_timeout_seconds": 2.5},
                   recording={"max_file_size_mb": 50})
    assert main(["run", PLAIN_PROTOCOL, "--port", "6000"]) == EXIT_OK

    (app,) = fake_app.created
    assert app.started
    assert app.config.port == 6000 and app.config.name == f"{PLAIN_PROTOCOL}@6000"
    assert app.config.command == f"sirr run {PLAIN_PROTOCOL} --port 6000"
    out = capsys.readouterr().out
    assert f"Run: {PLAIN_PROTOCOL}@6000" in out and "127.0.0.1:6000" in out and "rules:     none" in out
    assert f"recording: {app.config.sessions_directory} (50 MB per file, 10240 MB in all)" in out
    assert "Listening" in out
    session = app.config.sessions_directory / "SESSION"
    assert out.rstrip().endswith(
        f'Stopped.\nSession: {session}\nView it: sirr report "{session}"')


def test_run_the_demo(data_folder: Path, fake_app: type[FakeApp]) -> None:
    assert main(["run", "demo", "--port", "5000"]) == EXIT_OK  # the demo is installed on first use
    config = fake_app.created[0].config
    assert config.protocol == "demo" and config.name == "demo@5000"
    assert config.port == 5000 and config.bind_ip == "0.0.0.0"
    assert config.sessions_directory.resolve() == (data_folder / "recordings" / "demo@5000").resolve()
    assert config.parser_module is not None and config.parser_module.is_file()
    assert config.rules_file is not None and config.rules_file.name == "demo.rules.ini"
    assert config.schema is not None and config.schema.name == "demo.ksy"


def test_two_ports_and_another_rules_file(prepared: DataFolder, fake_app: type[FakeApp],
                                          monkeypatch: pytest.MonkeyPatch,
                                          capsys: pytest.CaptureFixture[str]) -> None:
    from sirr.run.app import MonitorGroup

    monkeypatch.setattr(MonitorGroup, "run_until_stopped", lambda self, presenter: True)
    prepared.rules_path("demo", "bench").write_text("[num_tags]\nmax = 3\n", encoding="utf-8")
    assert main(["run", "demo", "--port", "5005,5006", "--rules", "bench"]) == EXIT_OK
    assert [app.config.name for app in fake_app.created] == ["demo@5005", "demo@5006"]
    assert all(app.config.rules_file.name == "bench.rules.ini" for app in fake_app.created)  # type: ignore[union-attr]
    assert "rules:     " + str(prepared.rules_path("demo", "bench")) in capsys.readouterr().out
    assert main(["run", "demo", "--port", "5005", "--rules", "other"]) == EXIT_CONFIG_ERROR
    assert "demo has no rules file 'other'" in capsys.readouterr().err


def test_run_needs_a_protocol_and_a_port(prepared: DataFolder, fake_app: type[FakeApp],
                                         capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["run"]) == EXIT_USAGE
    err = capsys.readouterr().err
    assert "sirr run needs a protocol and a port" in err
    assert "demo" in err and "demo_with_rule" in err and "Example: sirr run demo --port 5005" in err
    # Without --port nothing starts: the command and the recorded ports are printed (D-20, rule 3).
    assert main(["run", "demo"]) == EXIT_USAGE
    err = capsys.readouterr().err
    assert "sirr run demo needs a port: sirr run demo --port PORT" in err and "demo has no recordings yet" in err
    (prepared.recordings / "demo@5005").mkdir()
    (prepared.recordings / "demo@5010").mkdir()
    (prepared.recordings / "demo").mkdir()  # a recording of 0.18: no port known
    assert main(["run", "demo"]) == EXIT_USAGE
    assert "demo was recorded on port 5005, 5010: sirr run demo --port 5010" in capsys.readouterr().err
    assert not fake_app.created
    with pytest.raises(SystemExit):
        main(["run", "demo", "--port", "x"])
    assert "not a port: 'x'" in capsys.readouterr().err


def test_run_a_file_is_refused(data_folder: Path, fake_app: type[FakeApp],
                               capsys: pytest.CaptureFixture[str]) -> None:
    """D-19, D-20: a protocol is given by its name; a path is refused."""
    main(["protocol", "list"])
    assert main(["run", str(data_folder / "protocols" / "demo" / "demo.ksy"), "--port", "1"]) == EXIT_CONFIG_ERROR
    assert "a protocol is given by its name, not as a file" in capsys.readouterr().err
    assert not fake_app.created


def test_run_unknown_name(capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["run", "nothing", "--port", "5005"]) == EXIT_CONFIG_ERROR
    assert "no protocol 'nothing'" in capsys.readouterr().err


def test_incomplete_shutdown_is_reported(
    prepared: DataFolder, fake_app: type[FakeApp], capsys: pytest.CaptureFixture[str]
) -> None:
    fake_app.drained = False
    assert main(["run", PLAIN_PROTOCOL, "--port", "6000"]) == EXIT_SHUTDOWN_INCOMPLETE
    assert "shutdown timed out" in capsys.readouterr().err


def test_protocol_without_parser_is_a_config_error(prepared: DataFolder, capsys: pytest.CaptureFixture[str]) -> None:
    (prepared.protocol_folder("broken") / "parser").mkdir(parents=True)
    (prepared.protocol_folder("broken") / "broken.ksy").write_text("meta: {id: broken}\n", encoding="utf-8")
    assert main(["run", "broken", "--port", "5005"]) == EXIT_CONFIG_ERROR
    assert "protocol 'broken' has no parser" in capsys.readouterr().err


def test_port_in_use_is_a_startup_error(prepared: DataFolder, capsys: pytest.CaptureFixture[str]) -> None:
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as occupied:
        occupied.bind(("127.0.0.1", 0))
        port = occupied.getsockname()[1]
        assert main(["run", PLAIN_PROTOCOL, "--port", str(port)]) == EXIT_STARTUP_ERROR
    assert f"cannot listen on 127.0.0.1:{port}" in capsys.readouterr().err


def test_invalid_settings_report_error(write_settings: WriteSettings, capsys: pytest.CaptureFixture[str]) -> None:
    write_settings(monitor={"refresh_rate_hz": 0})
    assert main(["run", PLAIN_PROTOCOL, "--port", "5005"]) == EXIT_CONFIG_ERROR
    err = capsys.readouterr().err
    assert "settings.ini: [monitor] refresh_rate_hz: must be a finite number greater than 0" in err


def test_python_dash_m_entry_point() -> None:
    result = subprocess.run(
        [sys.executable, "-m", "sirr", "--version"],
        capture_output=True,
        text=True,
        env=subprocess_env(),
        check=False,
    )
    assert result.returncode == 0, result.stderr
    assert result.stdout.strip() == f"sirr {__version__}"


@pytest.mark.skipif(sys.platform == "win32", reason="requires POSIX signal delivery")
@pytest.mark.parametrize(
    "signum",
    [signal.SIGINT, signal.SIGTERM, getattr(signal, "SIGHUP", None)],
    ids=["SIGINT", "SIGTERM", "SIGHUP"],
)
def test_signal_shuts_down_gracefully(prepared: DataFolder, signum: signal.Signals) -> None:
    port = free_udp_port()
    process = subprocess.Popen(
        [sys.executable, "-m", "sirr", "run", PLAIN_PROTOCOL, "--port", str(port)],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        env=subprocess_env(),
    )
    try:
        assert process.stdout is not None
        for line in process.stdout:
            if line.startswith("Listening"):
                break
        payloads = [build_message(sequence=n) for n in range(4)] + [b"\x00"]
        assert udp_test_sender.send("127.0.0.1", port, iter(payloads), rate=1000, count=0) == 5
        time.sleep(0.5)
        process.send_signal(signum)
        stdout, stderr = process.communicate(timeout=10)
    finally:
        if process.poll() is None:
            process.kill()
            process.wait()

    assert process.returncode == EXIT_OK, stderr
    assert "Traceback" not in stderr
    # D-42: the datagram the protocol cannot read is in the port's unmatched session.
    assert f"{PLAIN_PROTOCOL}@{port}: received=4 decoded=4 errors=0" in stdout
    assert f"port-{port}-unmatched: received=1 " in stdout
    *_, stopped, session, view, unmatched, unmatched_view = stdout.rstrip().splitlines()
    assert stopped == "Stopped." and session.startswith("Session: ") and f"{PLAIN_PROTOCOL}@{port}" in session
    assert view.startswith("View it: sirr report ")
    assert unmatched.startswith("Session: ") and unmatched_view.startswith("View it: sirr report ")


def test_second_process_on_the_same_port_is_refused(prepared: DataFolder) -> None:
    port = free_udp_port()
    command = [sys.executable, "-m", "sirr", "run", PLAIN_PROTOCOL, "--port", str(port)]
    first = subprocess.Popen(
        command, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
        env=subprocess_env(),
    )
    try:
        assert first.stdout is not None
        for line in first.stdout:
            if line.startswith("Listening"):
                break
        second = subprocess.run(
            command, stdin=subprocess.DEVNULL, capture_output=True, text=True, env=subprocess_env(),
            timeout=60,
        )
    finally:
        first.kill()  # the operating system releases the port and the lock of a killed process
        first.wait()
    assert second.returncode == EXIT_STARTUP_ERROR
    assert "startup error" in second.stderr
    sessions = [path for path in (prepared.recordings / f"{PLAIN_PROTOCOL}@{port}").iterdir() if path.is_dir()]
    assert len(sessions) == 1  # the refused program created none

    third = subprocess.Popen(  # after the first one died, the port and the name are free again
        command,
        stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
        env=subprocess_env(),
    )
    try:
        assert third.stdout is not None
        assert any(line.startswith("Listening") for line in third.stdout)
    finally:
        third.kill()
        third.wait()


def test_console_script_entry_point() -> None:
    script = shutil.which("sirr", path=str(Path(sys.executable).parent)) or shutil.which(
        "sirr"
    )
    if script is None:
        pytest.skip("sirr console script is not installed (run: pip install -e .)")
    # subprocess_env: the sources under test, also when the script was installed from another
    # checkout of the repository (a git worktree).
    result = subprocess.run([script, "--version"], capture_output=True, text=True, check=False,
                            env=subprocess_env())
    assert result.returncode == 0, result.stderr
    assert result.stdout.strip() == f"sirr {__version__}"


def test_self_test(capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch) -> None:
    from sirr.cli import selftest

    assert main(["--self-test"]) in (EXIT_OK, EXIT_STARTUP_ERROR)  # the compiler may be missing
    out = capsys.readouterr().out
    for check in ("python", "packages", "data folder", "decoding", "rules", "compiler", "network"):
        assert f"  {check}" in out
    assert "OK    decoding     the demo message decodes" in out

    def broken() -> str:
        raise OSError("disk full")

    monkeypatch.setattr(selftest, "CHECKS", [("python", selftest._python), ("data folder", broken)])
    assert main(["--self-test"]) == EXIT_STARTUP_ERROR
    out = capsys.readouterr().out
    assert "FAIL  data folder  OSError: disk full" in out and out.rstrip().endswith("Self-test FAILED.")


def test_protocols_that_cannot_run_together(
    prepared: DataFolder, write_settings: WriteSettings, fake_app: type[FakeApp], capsys: pytest.CaptureFixture[str]
, monkeypatch: pytest.MonkeyPatch) -> None:
    install_protocol(prepared.root, "b", DEMO_PARSER_PATH)
    (prepared.protocol_folder("b") / "b.ksy").write_bytes((prepared.protocol_folder("demo") / "demo.ksy").read_bytes())
    write_settings(network={"bind_ip": "0.0.0.0"})
    write_settings("b", network={"bind_ip": "127.0.0.1"})
    assert main(["run", PLAIN_PROTOCOL, "b", "--port", "6001"]) == EXIT_CONFIG_ERROR
    assert (f"{PLAIN_PROTOCOL} and b use port 6001 on different addresses (0.0.0.0, 127.0.0.1): to share the port "
            "they must listen on the same address") in capsys.readouterr().err
    assert main(["run", "b", "b", "--port", "6001"]) == EXIT_CONFIG_ERROR
    assert "b is given twice" in capsys.readouterr().err
    assert fake_app.created == []
    # D-42: no limit on the number of runs (the terminal reaches those after the ninth with 0).
    from sirr.run.app import MonitorGroup

    monkeypatch.setattr(MonitorGroup, "run_until_stopped", lambda self, presenter: True)
    assert main(["run", "b", "--port", ",".join(str(5000 + n) for n in range(12))]) == EXIT_OK
    assert len(fake_app.created) == 12


def test_the_overview_is_colored_like_argparse_help(
    capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    """On a terminal, as on Python 3.14's argparse; plain text in a file or pipe (0.10.0)."""
    import io

    from rich.console import Console

    from sirr.cli import OVERVIEW
    from sirr.cli.help import (
        ACTION, HEADING, LABEL, LONG_OPTION, PROG, SUMMARY_LABEL, USAGE, overview_text,
    )

    assert main(["--help"]) == EXIT_OK
    assert capsys.readouterr().out == OVERVIEW + "\n"  # captured: not a terminal, no colors
    text = overview_text(OVERVIEW, "sirr")
    assert text.plain == OVERVIEW
    styled = {(str(text)[span.start:span.end], str(span.style)) for span in text.spans}
    assert ("COMMAND", SUMMARY_LABEL) in styled  # the usage line: no bold, as argparse
    assert {("usage: ", USAGE), ("sirr", PROG), ("Start here:", HEADING), ("commands:", HEADING),
            ("protocol", ACTION), ("NAME", LABEL), ("[NAME]", LABEL), ("--port", LONG_OPTION)} <= styled
    assert not any(part in ("SIRR:", "NAME is") for part, _ in styled)  # prose stays plain
    out = io.StringIO()
    Console(file=out, force_terminal=True, color_system="standard").print(text)
    assert "\x1b[1;34musage: " in out.getvalue()
    monkeypatch.setenv("NO_COLOR", "1")
    out = io.StringIO()
    Console(file=out, force_terminal=True, color_system="standard").print(text)
    assert "\x1b[34m" not in out.getvalue() and "\x1b[1;34m" not in out.getvalue()


def test_the_tools_of_the_windows_package_go_first_on_path(tmp_path: Path) -> None:
    # 0.23.1: the package keeps the Kaitai compiler and Java in <install>/tools. Only its
    # sirr.exe launcher put them on PATH, so `python -m sirr` (how VS Code starts SIRR) said
    # "the Kaitai Struct compiler was not found". sirr itself does it now, for both.
    import os

    from sirr.cli.common import use_package_tools

    python = tmp_path / "python" / "python.exe"
    compiler = tmp_path / "tools" / "kaitai-struct-compiler" / "bin"
    java = tmp_path / "tools" / "jre" / "bin"
    for folder in (python.parent, compiler, java):
        folder.mkdir(parents=True)
    environ = {"PATH": os.pathsep.join(["/usr/bin", "/bin"])}
    assert use_package_tools(str(python), environ) == [str(compiler), str(java)]
    assert environ["PATH"].split(os.pathsep) == [str(compiler), str(java), "/usr/bin", "/bin"]
    assert environ["JAVA_HOME"] == str(tmp_path / "tools" / "jre")
    use_package_tools(str(python), environ)  # a second time (a child of sirr report --serve): no repeats
    assert environ["PATH"].split(os.pathsep) == [str(compiler), str(java), "/usr/bin", "/bin"]

    elsewhere = {"PATH": "/usr/bin", "JAVA_HOME": "/opt/java"}  # not the package: nothing changes
    assert use_package_tools(str(tmp_path / "venv" / "bin" / "python"), elsewhere) == []
    assert elsewhere == {"PATH": "/usr/bin", "JAVA_HOME": "/opt/java"}


def test_output_to_a_pipe_on_windows_is_utf8(monkeypatch: pytest.MonkeyPatch) -> None:
    # On Windows a pipe or a file got cp1252: "⚠" stopped the command (UnicodeEncodeError) and
    # "µ" reached the VS Code extension, which reads UTF-8, as another character.
    import io

    from sirr.cli.common import use_utf8_output

    raw_out, raw_err = io.BytesIO(), io.BytesIO()
    out = io.TextIOWrapper(raw_out, encoding="cp1252")
    err = io.TextIOWrapper(raw_err, encoding="utf-8")  # already UTF-8: left as it is
    monkeypatch.setattr(sys, "stdout", out)
    monkeypatch.setattr(sys, "stderr", err)
    assert use_utf8_output(windows=False) == [] and out.encoding == "cp1252"  # elsewhere: nothing changes
    assert use_utf8_output(windows=True) == ["stdout"]
    print("⚠ 2 warnings ▸ 3.0 µs → done", end="")
    out.flush()
    assert raw_out.getvalue().decode("utf-8") == "⚠ 2 warnings ▸ 3.0 µs → done"


@pytest.mark.skipif(sys.platform != "win32", reason="the code page of a pipe is a Windows matter")
def test_sirr_writes_utf8_into_a_pipe_on_windows() -> None:
    script = "import sys; from sirr.cli.common import use_utf8_output; use_utf8_output(); print('⚠ → µ')"
    done = subprocess.run([sys.executable, "-c", script], capture_output=True, timeout=60)
    assert done.returncode == 0, done.stderr
    assert done.stdout.decode("utf-8").strip() == "⚠ → µ"
