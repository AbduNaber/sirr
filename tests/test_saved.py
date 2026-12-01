"""Saved runs and saved sends (D-21 with its amendment, D-28)."""

from __future__ import annotations

import socket
from pathlib import Path

import pytest

from conftest import PLAIN_PROTOCOL, make_run
from sirr.cli import EXIT_CONFIG_ERROR, EXIT_OK, EXIT_USAGE, main
from sirr.cli.run import parse_run_line
from sirr.cli.traffic import check_send_line
from sirr.protocols.library import DataFolder
from sirr.run.saved import SavedError, add_line, list_saved, read_lines, remove, runs_using


class TestSavedFiles:
    def test_lines_are_shlex_words_without_paths_or_spaces(self, prepared: DataFolder) -> None:
        assert add_line(prepared, "lab", "run", ["meter", "status", "--port", "5005"]) == 1
        assert add_line(prepared, "lab", "run", ["demo", "--port", "5006", "--rules", "bench"]) == 2
        text = (prepared.saved / "lab.run").read_text(encoding="utf-8")
        assert text == "meter status --port 5005\ndemo --port 5006 --rules bench\n"
        assert read_lines(prepared, "lab", "run") == [(1, ["meter", "status", "--port", "5005"]),
                                                       (2, ["demo", "--port", "5006", "--rules", "bench"])]
        for bad in (["meter", "--port", "a b"], ["C:\\inbox\\x.ksy", "--port", "1"], ["meter", "--rules", "../x"], []):
            with pytest.raises(SavedError, match="never a path or a space|needs at least"):
                add_line(prepared, "lab", "run", bad)
        with pytest.raises(SavedError, match="invalid name"):
            add_line(prepared, "a b", "run", ["meter", "--port", "1"])

    def test_one_name_space(self, prepared: DataFolder) -> None:
        add_line(prepared, "lab", "run", ["demo", "--port", "5005"])
        with pytest.raises(SavedError, match="lab is a saved run already"):
            add_line(prepared, "lab", "send", ["demo", "--port", "5005"])
        with pytest.raises(SavedError, match="lab is a saved run, not a saved send"):
            read_lines(prepared, "lab", "send")
        with pytest.raises(SavedError, match=r"there is no saved run 'other' in .* \(there are: lab \(run\)\)"):
            read_lines(prepared, "other", "run")
        assert list_saved(prepared) == [("lab", "run", 1)]

    def test_a_line_that_does_not_split_names_the_file_and_line(self, prepared: DataFolder) -> None:
        prepared.saved.mkdir()
        (prepared.saved / "lab.run").write_text("demo --port 5005\n\n'unclosed --port 1\n", encoding="utf-8")
        with pytest.raises(SavedError, match="saved/lab.run line 3: No closing quotation"):
            read_lines(prepared, "lab", "run")
        (prepared.saved / "empty.run").write_text("\n\n", encoding="utf-8")
        with pytest.raises(SavedError, match="saved/empty.run has no lines"):
            read_lines(prepared, "empty", "run")

    def test_remove_a_line_or_the_file(self, prepared: DataFolder) -> None:
        add_line(prepared, "lab", "run", ["demo", "--port", "5005"])
        add_line(prepared, "lab", "run", ["demo", "--port", "5006"])
        assert remove(prepared, "lab", 1) == "Removed line 1 of saved/lab.run; 1 line left"
        assert read_lines(prepared, "lab", "run") == [(1, ["demo", "--port", "5006"])]
        with pytest.raises(SavedError, match=r"saved/lab.run has no line 3 \(it has 1\)"):
            remove(prepared, "lab", 3)
        assert remove(prepared, "lab", 1) == "Removed line 1 of saved/lab.run, its last one; the file is gone"
        add_line(prepared, "bench", "send", ["demo", "--port", "5005"])
        assert remove(prepared, "bench", None) == "Removed saved/bench.send"
        with pytest.raises(SavedError, match="there is no saved run or send 'bench'"):
            remove(prepared, "bench", None)

    def test_runs_using_a_protocol(self, prepared: DataFolder) -> None:
        add_line(prepared, "lab", "run", ["meter", "status", "--port", "5005"])
        add_line(prepared, "lab", "run", ["demo", "--port", "5006"])
        add_line(prepared, "bench", "send", ["status", "--port", "5005"])
        assert runs_using(prepared, "status") == [("lab", 1, ["meter", "status", "--port", "5005"])]
        assert runs_using(prepared, "demo") == [("lab", 2, ["demo", "--port", "5006"])]
        assert runs_using(prepared, "other") == []


class TestSavedLines:
    def test_a_saved_line_gives_the_same_runs_as_the_command(self, prepared: DataFolder) -> None:
        prepared.rules_path("demo", "bench").write_text("[num_tags]\nmax = 3\n", encoding="utf-8")
        plain = make_run(prepared, "demo", 5005, rules="bench")
        (saved,) = parse_run_line(prepared, ["demo", "--port", "5005", "--rules", "bench"], ("lab.run", 2))
        assert saved.saved == ("lab.run", 2) and saved.command == "sirr run demo --port 5005 --rules bench"
        from dataclasses import replace

        assert replace(saved, saved=None, command=plain.command) == plain
        assert saved.unmatched(5005).saved == ("lab.run", 2)

    @pytest.mark.parametrize(
        ("words", "message"),
        [
            (["gone", "--port", "5005"], "no protocol 'gone'"),
            (["demo"], "a saved line needs --port"),
            (["--port", "5005", "--rules", "bench"], "--rules needs a protocol"),  # a port alone is a run (D-23)
            (["demo", "--port", "x"], "not a port: 'x'"),
            (["demo", "--port", "5005", "--rules", "none"], "demo has no rules file 'none'"),
            (["demo", "--port", "5005", "--save", "x"], "a saved line holds a run, not --save"),
            (["demo", "--port", "5005", "--bogus"], "unrecognized arguments"),
            (["demo", "--port", "5005", "--rules", "a/b"], "never a path or a space"),
        ],
    )
    def test_a_run_line_is_checked_as_the_command_would(self, prepared: DataFolder, words: list[str],
                                                        message: str) -> None:
        with pytest.raises(ValueError, match=message):
            parse_run_line(prepared, words, ("lab.run", 1))

    @pytest.mark.parametrize(
        ("words", "message"),
        [
            (["gone", "--port", "5005"], "no protocol 'gone'"),
            (["demo"], "--port is needed"),
            (["demo", "--port", "5005", "--rules", "none"], "demo has no rules file 'none'"),
            (["demo", "--port", "5005", "--saved", "x"], "a saved line holds a send"),
            ([f"{PLAIN_PROTOCOL}", "--port", "5005"], "has no schema"),  # a parser alone cannot be sent from
            (["x.ksy", "--port", "5005"], "never a path or a space|not a file"),
            (["demo", "--port", "5005", "--rate", "0"], "--rate must be > 0"),
        ],
    )
    def test_a_send_line_is_checked_as_the_command_would(self, prepared: DataFolder, words: list[str],
                                                         message: str) -> None:
        with pytest.raises(ValueError, match=message):
            check_send_line(prepared, words)
        args = check_send_line(prepared, ["demo", "--port", "5005", "--count", "2", "--host", "203.0.113.7"])
        assert (args.target, args.port, args.count, args.host) == ("demo", 5005, 2, "203.0.113.7")


class TestCommands:
    @pytest.fixture
    def fake_app(self, monkeypatch: pytest.MonkeyPatch) -> list:  # type: ignore[type-arg]
        from types import SimpleNamespace

        from sirr.run.app import MonitorGroup

        created: list = []

        class FakeApp:
            unmatched_port = None
            recognized = None

            def __init__(self, config) -> None:  # type: ignore[no-untyped-def]
                self.config = config
                self.writer = SimpleNamespace(session_directory=config.sessions_directory / "S",
                                              recovered_sessions=[], session_removed=False)

            @classmethod
            def create(cls, config):  # type: ignore[no-untyped-def]
                created.append(cls(config))
                return created[-1]

            def start(self) -> None:
                pass

            def run_until_stopped(self, presenter) -> bool:  # type: ignore[no-untyped-def]
                return True

        monkeypatch.setattr("sirr.cli.run.MonitorApp", FakeApp)
        # Each run on its own monitor, without the selection of a port (tested elsewhere).
        monkeypatch.setattr("sirr.cli.run.create_apps", lambda runs, report=None: ([FakeApp.create(r) for r in runs], []))
        monkeypatch.setattr(MonitorGroup, "run_until_stopped", lambda self, presenter: True)
        return created

    def test_save_starts_and_adds_the_line(self, prepared: DataFolder, fake_app: list,  # type: ignore[type-arg]
                                           capsys: pytest.CaptureFixture[str]) -> None:
        assert main(["run", PLAIN_PROTOCOL, "--port", "5005", "--save", "lab"]) == EXIT_OK
        out = capsys.readouterr().out
        assert "Saved as line 1 of saved/lab.run: sirr run --saved lab" in out and "Listening" in out
        assert (prepared.saved / "lab.run").read_text() == f"{PLAIN_PROTOCOL} --port 5005\n"
        assert fake_app[0].config.saved is None  # an ad hoc run, even when it is saved
        assert main(["run", "demo", f"--save=lab", "--port", "5006,5007", "--rules", "demo"]) == EXIT_OK
        assert (prepared.saved / "lab.run").read_text().splitlines()[1] == "demo --port 5006,5007 --rules demo"
        assert main(["saved"]) == EXIT_OK
        out = capsys.readouterr().out
        assert "lab                  run   2 lines" in out and f"    1  sirr run {PLAIN_PROTOCOL} --port 5005" in out

    def test_saved_starts_every_line_and_the_sessions_know_it(
        self, prepared: DataFolder, fake_app: list, capsys: pytest.CaptureFixture[str],  # type: ignore[type-arg]
    ) -> None:
        add_line(prepared, "lab", "run", [PLAIN_PROTOCOL, "--port", "5005"])
        add_line(prepared, "lab", "run", ["demo", "--port", "5006,5007"])
        assert main(["run", "--saved", "lab", "--show"]) == EXIT_OK
        assert capsys.readouterr().out == f"sirr run {PLAIN_PROTOCOL} --port 5005\nsirr run demo --port 5006,5007\n"
        assert main(["run", "--saved", "lab"]) == EXIT_OK
        out = capsys.readouterr().out
        assert "Saved run lab: 3 runs from saved/lab.run" in out
        assert [app.config.name for app in fake_app] == [f"{PLAIN_PROTOCOL}@5005", "demo@5006", "demo@5007"]
        assert [app.config.saved for app in fake_app] == [("lab.run", 1), ("lab.run", 2), ("lab.run", 2)]
        assert fake_app[1].config.command == "sirr run demo --port 5006,5007"

    def test_a_bad_line_stops_the_start_and_names_it(self, prepared: DataFolder, fake_app: list,  # type: ignore[type-arg]
                                                     capsys: pytest.CaptureFixture[str]) -> None:
        add_line(prepared, "lab", "run", ["demo", "--port", "5005"])
        add_line(prepared, "lab", "run", ["gone", "--port", "5006"])
        assert main(["run", "--saved", "lab"]) == EXIT_CONFIG_ERROR
        assert "saved/lab.run line 2 (gone --port 5006): no protocol 'gone'" in capsys.readouterr().err
        assert fake_app == []
        remove(prepared, "lab", 2)
        add_line(prepared, "lab", "run", ["demo", "--port", "5005", "--rules", "demo"])
        assert main(["run", "--saved", "lab"]) == EXIT_CONFIG_ERROR
        assert "saved/lab.run: demo@5005 is in line 1 and line 2" in capsys.readouterr().err
        assert main(["run", "--saved", "nothing"]) == EXIT_CONFIG_ERROR
        assert "there is no saved run 'nothing'" in capsys.readouterr().err
        with pytest.raises(SystemExit):
            main(["run", "demo", "--port", "5005", "--saved", "lab"])
        assert "--saved NAME takes no protocol" in capsys.readouterr().err
        with pytest.raises(SystemExit):
            main(["run", "demo", "--port", "5005", "--show"])
        assert main(["run", "demo", "--port", "5005", "--rules", "a/b", "--save", "x"]) == EXIT_CONFIG_ERROR
        assert "demo has no rules file 'a/b'" in capsys.readouterr().err  # refused before it is saved
        assert not (prepared.saved / "x.run").exists()

    def test_run_without_a_port_names_the_saved_runs(self, prepared: DataFolder,
                                                     capsys: pytest.CaptureFixture[str]) -> None:
        add_line(prepared, "lab", "run", ["demo", PLAIN_PROTOCOL, "--port", "5005"])
        assert main(["run", "demo"]) == EXIT_USAGE
        err = capsys.readouterr().err
        assert f"saved run lab, line 1 (sirr run demo {PLAIN_PROTOCOL} --port 5005): sirr run --saved lab" in err

    def test_saved_add_and_remove_commands(self, prepared: DataFolder, capsys: pytest.CaptureFixture[str]) -> None:
        assert main(["saved"]) == EXIT_OK
        assert "No saved runs or sends yet" in capsys.readouterr().out
        assert main(["saved", "add", "lab", "demo", "--port", "5005"]) == EXIT_OK
        assert "Added line 1 to saved/lab.run: sirr run demo --port 5005" in capsys.readouterr().out
        assert main(["saved", "add", "lab", "gone", "--port", "5005"]) == EXIT_CONFIG_ERROR
        assert "no protocol 'gone'" in capsys.readouterr().err
        assert main(["saved", "add", "bench", "send", "demo", "--port", "5005", "--count", "2"]) == EXIT_OK
        assert "Added line 1 to saved/bench.send: sirr send demo --port 5005 --count 2" in capsys.readouterr().out
        assert main(["saved", "add", "bench", "demo", "--port", "5006"]) == EXIT_OK  # the file's kind: send
        assert (prepared.saved / "bench.send").read_text().splitlines() == ["demo --port 5005 --count 2",
                                                                            "demo --port 5006"]
        assert main(["saved", "add", "lab", "send", "demo", "--port", "1"]) == EXIT_CONFIG_ERROR
        assert "lab is a saved run already" in capsys.readouterr().err
        assert main(["saved", "add", "bench", "demo"]) == EXIT_CONFIG_ERROR
        assert "--port is needed" in capsys.readouterr().err
        assert main(["saved", "remove", "bench", "2"]) == EXIT_OK
        assert main(["saved", "remove", "lab"]) == EXIT_OK
        assert list_saved(prepared) == [("bench", "send", 1)]
        assert main(["saved", "remove", "lab"]) == EXIT_CONFIG_ERROR

    def test_send_save_saved_and_show(self, prepared: DataFolder, capsys: pytest.CaptureFixture[str]) -> None:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as receiver:
            receiver.bind(("127.0.0.1", 0))
            receiver.settimeout(30)
            port = receiver.getsockname()[1]
            assert main(["send", "demo", "--port", str(port), "--count", "2", "--rate", "1000", "--seed", "1",
                         "--save", "bench"]) == EXIT_OK
            assert len([receiver.recv(4096) for _ in range(2)]) == 2
            out = capsys.readouterr().out
            assert "Saved as line 1 of saved/bench.send: sirr send --saved bench" in out
            assert (prepared.saved / "bench.send").read_text() == f"demo --port {port} --count 2 --rate 1000 --seed 1\n"
            add_line(prepared, "bench", "send", ["demo_with_rule", "--port", str(port), "--count", "3", "--rate", "1000"])
            assert main(["send", "--saved", "bench", "--show"]) == EXIT_OK
            assert capsys.readouterr().out.splitlines() == [
                f"sirr send demo --port {port} --count 2 --rate 1000 --seed 1",
                f"sirr send demo_with_rule --port {port} --count 3 --rate 1000"]
            assert main(["send", "--saved", "bench"]) == EXIT_OK
            assert len([receiver.recv(4096) for _ in range(5)]) == 5
            out = capsys.readouterr().out
            assert "Saved send bench: 2 lines of saved/bench.send, all at the same time." in out
            assert f"Line 1: sirr send demo --port {port} --count 2 --rate 1000 --seed 1" in out
            assert "Line 1: sent 2 datagrams." in out and "Line 2: sent 3 datagrams." in out
        add_line(prepared, "bench", "send", ["gone", "--port", "5005"])
        assert main(["send", "--saved", "bench"]) == EXIT_CONFIG_ERROR
        assert "saved/bench.send line 3 (gone --port 5005): no protocol 'gone'" in capsys.readouterr().err
        with pytest.raises(SystemExit):
            main(["send", "demo", "--saved", "bench"])
        assert main(["send", "--saved", "nothing"]) == EXIT_CONFIG_ERROR
        with pytest.raises(SystemExit):
            main(["send", str(Path("x.ksy")), "--port", "5005", "--save", "f"])
        assert "--save NAME needs a protocol" in capsys.readouterr().err

    def test_keep_writes_the_sent_messages(self, prepared: DataFolder, capsys: pytest.CaptureFixture[str]) -> None:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as receiver:
            receiver.bind(("127.0.0.1", 0))
            receiver.settimeout(30)
            port = receiver.getsockname()[1]
            assert main(["send", "demo", "--port", str(port), "--count", "2", "--rate", "1000", "--keep"]) == EXIT_OK
            assert len([receiver.recv(4096) for _ in range(2)]) == 2
        (saved,) = (prepared.root / "sent" / f"demo@{port}").iterdir()
        assert len(list(saved.glob("*.bin"))) == 2 and f"Saved in {saved}" in capsys.readouterr().out
