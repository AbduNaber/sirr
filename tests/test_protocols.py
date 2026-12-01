"""The data folder and the protocol commands: protocol add/list, rules check/edit, send, run."""

from __future__ import annotations

import os
import shutil
import socket
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

from conftest import PROJECT_ROOT, make_run, wait_until
from sirr.cli import EXIT_CONFIG_ERROR, EXIT_OK, main
from sirr.decoding import load_parser_class
from sirr.protocols.add import add_protocol, list_protocols
from sirr.protocols.library import DataFolder, LibraryError, data_directory, protocol_parser
from sirr.protocols.rules_tool import check_rules, rules_template
from sirr.protocols.schema import SchemaError, schema_fields, schema_id

DEMO_SCHEMA = PROJECT_ROOT / "schemas" / "demo" / "demo_protocol.ksy"
IMHEX = PROJECT_ROOT / "tests" / "fixtures" / "imhex"

requires_compiler = pytest.mark.skipif(
    shutil.which("kaitai-struct-compiler") is None, reason="Kaitai Struct compiler is not installed"
)


@pytest.fixture
def data(data_folder: Path) -> DataFolder:
    folder = DataFolder(data_folder)
    folder.ensure()
    return folder


def test_packaged_demo_matches_the_repository_demo() -> None:
    demo = PROJECT_ROOT / "src" / "sirr" / "demo"
    assert (demo / "demo_protocol.ksy").read_bytes() == DEMO_SCHEMA.read_bytes()
    generated = PROJECT_ROOT / "schemas" / "demo" / "generated" / "demo_protocol.py"
    assert (demo / "demo_protocol.py").read_bytes() == generated.read_bytes()
    from demo_messages import build_message

    assert (demo / "demo_message.bin").read_bytes() == build_message(sequence=1)


class TestDataFolder:
    def test_location(self, data_folder: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        assert data_directory() == data_folder
        monkeypatch.delenv("SIRR_DATA")
        assert data_directory() == Path.home() / "SIRR-Data"

    def test_first_use_installs_the_demo(self, data: DataFolder) -> None:
        assert data.protocol_names() == ["demo", "demo_with_rule"]
        assert not data.configs.exists() and data.settings_file.is_file()  # no configs (D-20)
        run = make_run(data, "demo", 5000)
        assert run.parser_module == data.protocols / "demo" / "parser" / "demo_protocol.py"
        assert run.rules_file == data.rules_path("demo") == data.protocol_folder("demo") / "demo.rules.ini"
        assert run.sessions_directory == data.recordings / "demo@5000"
        assert load_parser_class(run.parser_module).__name__ == "DemoProtocol"
        assert not DataFolder(data.root).ensure()  # only once
        # The same format with its rules filled in; the rules check clean.
        assert "[status.active #working]" in data.rules_path("demo_with_rule").read_text()
        assert main(["rules", "check", "demo_with_rule"]) == EXIT_OK

    def test_edited_files_are_kept(self, data: DataFolder) -> None:
        data.rules_path("demo").write_text("[num_tags]\nmax = 3\n", encoding="utf-8")
        data.settings_file.unlink()
        assert data.ensure()  # the settings file is made again
        assert data.rules_path("demo").read_text() == "[num_tags]\nmax = 3\n"
        assert data.settings_file.is_file()

    def test_recorded_ports(self, data: DataFolder) -> None:
        assert data.recorded_ports("demo") == []
        for folder in ("demo@5010", "demo@5005", "demo", "demo_with_rule@5005", "port-5005-unmatched"):
            (data.recordings / folder).mkdir()
        assert data.recorded_ports("demo") == [5005, 5010]
        assert data.rules_files("demo") == [data.rules_path("demo")]


class TestSchema:
    def test_demo_fields(self) -> None:
        fields = {item.path: item for item in schema_fields(DEMO_SCHEMA)}
        assert schema_id(DEMO_SCHEMA) == "demo_protocol"
        assert fields["header"].is_structure and fields["header"].fields == 5
        assert (fields["header.version"].minimum, fields["header.version"].maximum) == (0, 255)
        assert fields["samples[*].value"].describe() == "s4: -2147483648 .. 2147483647"
        assert fields["status.mode"].enum_values == [("idle", 0), ("standby", 1), ("running", 2), ("fault", 3)]
        assert fields["status.active"].kind == "boolean"
        assert fields["status.reserved"].describe() == "b3: 0 .. 7"
        assert fields["extension"].conditional and not fields["num_samples"].conditional
        assert fields["samples[*].position.x"].kind == "float"
        assert fields["device_name"].kind == "string" and fields["header.magic"].kind == "bytes"
        assert fields["tags[*]"].kind == "integer" and fields["is_heartbeat"].kind == "computed"
        assert list(fields).index("samples[*]") < list(fields).index("samples[*].channel")

    def test_switch_and_nested_types(self, tmp_path: Path) -> None:
        schema = tmp_path / "s.ksy"
        schema.write_text("""meta: {id: s, endian: le}
seq:
  - {id: kind, type: u1}
  - id: body
    type:
      switch-on: kind
      cases: {1: a, 2: outer::inner}
types:
  a:
    seq: [{id: x, type: s2}]
  outer:
    types:
      inner:
        seq:
          - {id: y, type: u1, enum: color}
        enums:
          color: {0: red, 1: {id: green}}
""")
        fields = {item.path: item for item in schema_fields(schema)}
        assert fields["body"].type_name == "switch" and fields["body"].fields == 2
        assert fields["body.x"].conditional and fields["body.x"].minimum == -32768
        assert fields["body.y"].enum_values == [("red", 0), ("green", 1)]

    def test_not_a_schema(self, tmp_path: Path) -> None:
        bad = tmp_path / "bad.ksy"
        bad.write_text("seq: [\n", encoding="utf-8")
        with pytest.raises(SchemaError, match="not valid YAML"):
            schema_fields(bad)
        bad.write_text("seq: []\n", encoding="utf-8")
        with pytest.raises(SchemaError, match="no meta section"):
            schema_fields(bad)


class TestRules:
    def test_template_lists_every_field_commented_out(self, tmp_path: Path) -> None:
        fields = schema_fields(DEMO_SCHEMA)
        text = rules_template("demo", fields)
        for item in fields:
            if not item.is_structure:
                assert f";[{item.path}]" in text
        assert ";expected = idle, standby, running, fault" in text
        assert "(not in every message)" in text
        assert all(line == "" or line.startswith(";") for line in text.splitlines())
        path = tmp_path / "rules.ini"
        path.write_text(text, encoding="utf-8")
        result = check_rules(path, fields)
        assert result.ok and result.rules == 0

    def test_a_template_rule_switched_on_is_valid(self, tmp_path: Path) -> None:
        fields = schema_fields(DEMO_SCHEMA)
        text = rules_template("demo", fields).replace(";[status.mode]\n;expected", "[status.mode]\nexpected")
        path = tmp_path / "rules.ini"
        path.write_text(text, encoding="utf-8")
        assert check_rules(path, fields).ok and check_rules(path, fields).rules == 1

    def test_problems_against_the_schema(self, tmp_path: Path) -> None:
        path = tmp_path / "rules.ini"
        path.write_text("""[header.versoin]
max = 2

[status.mode]
expected = idle, moving

[device_name]
min = 1

[samples[*].channel]
min = 10
max = 300

[status.active]
expected = maybe

[samples[*]]
expected = 1
""")
        problems = check_rules(path, schema_fields(DEMO_SCHEMA)).problems
        text = "\n".join(str(problem) for problem in problems)
        assert "line 1" in text and "did you mean header.version?" in text
        assert "'moving' is not a value of enum operating_mode" in text
        assert "min/max need a number" in text
        assert "max 300 is outside what a u1 can hold (0 .. 255)" in text
        assert "'maybe' is not true or false" in text
        assert "is a structure" in text
        assert {problem.line for problem in problems} == {1, 4, 7, 10, 14, 17}

    def test_a_file_the_monitor_cannot_read(self, tmp_path: Path) -> None:
        path = tmp_path / "rules.ini"
        path.write_text("; comment\n\n[samples[2].value]\nmin = 5\nmax = 1\n", encoding="utf-8")
        (problem,) = check_rules(path, schema_fields(DEMO_SCHEMA)).problems
        assert problem.line == 3 and problem.section == "samples[2].value"
        assert "min must not be greater than max" in problem.message

    def test_syntax_errors_without_a_schema(self, tmp_path: Path) -> None:
        path = tmp_path / "rules.ini"
        path.write_text("[a]\nmin = low\n", encoding="utf-8")
        result = check_rules(path, None)
        assert not result.ok and "[a]" in str(result.problems[0])
        path.write_text("[a]\nmin = 1\n", encoding="utf-8")
        assert check_rules(path, None).ok


class TestRulesCommands:
    def test_check(self, data: DataFolder, capsys: pytest.CaptureFixture[str]) -> None:
        assert main(["rules", "check", "demo"]) == EXIT_OK
        out = capsys.readouterr().out
        assert str(data.rules_path("demo").resolve()) in out and "OK: 0 rules active" in out
        data.rules_path("demo").write_text("[num_tag]\nmax = 3\n", encoding="utf-8")
        assert main(["rules", "check", "demo"]) == EXIT_CONFIG_ERROR
        assert "did you mean num_tags?" in capsys.readouterr().out
        assert main(["rules", "check", "nothing"]) == EXIT_CONFIG_ERROR
        assert "no protocol 'nothing'" in capsys.readouterr().err

    def test_another_rules_file_of_the_protocol(self, data: DataFolder, capsys: pytest.CaptureFixture[str]) -> None:
        """--rules NAME: protocols/<p>/NAME.rules.ini. A name with no file is an error that lists
        the protocol's rules files (0.23.4: it made an empty file that checked "OK")."""
        bench = data.rules_path("demo", "bench")
        assert main(["rules", "check", "demo", "--rules", "bench"]) == EXIT_CONFIG_ERROR
        err = capsys.readouterr().err
        assert "demo has no rules file bench" in err and "its rules files: demo" in err and "rules copy demo bench" in err
        assert not bench.exists()
        assert main(["rules", "edit", "demo", "--rules", "bench"]) == EXIT_CONFIG_ERROR and not bench.exists()
        capsys.readouterr()
        assert main(["rules", "copy", "demo", "bench"]) == EXIT_OK
        assert main(["rules", "check", "demo", "--rules", "bench"]) == EXIT_OK
        assert str(bench.resolve()) in capsys.readouterr().out
        assert data.rules_files("demo") == [bench, data.rules_path("demo")]
        assert main(["rules", "check", "demo", "--rules", "a b"]) == EXIT_CONFIG_ERROR
        assert "invalid name" in capsys.readouterr().err

    def test_copy_a_rules_file(self, data: DataFolder, capsys: pytest.CaptureFixture[str]) -> None:
        """D-32: sirr rules copy PROTOCOL NEW [--from NAME]; a name that exists is refused."""
        data.rules_path("demo").write_text("[num_tags]\nmax = 3\n", encoding="utf-8")
        assert main(["rules", "copy", "demo", "bench"]) == EXIT_OK
        out = capsys.readouterr().out
        assert data.rules_path("demo", "bench").read_text() == "[num_tags]\nmax = 3\n"
        assert "Use it with: sirr run demo --port PORT --rules bench" in out
        data.rules_path("demo", "bench").write_text("[num_tags]\nmax = 4\n", encoding="utf-8")
        assert main(["rules", "copy", "demo", "bench"]) == EXIT_CONFIG_ERROR
        assert "demo has a rules file bench.rules.ini already" in capsys.readouterr().err
        assert data.rules_path("demo", "bench").read_text() == "[num_tags]\nmax = 4\n"  # untouched
        assert main(["rules", "copy", "demo", "lab", "--from", "bench"]) == EXIT_OK
        assert data.rules_path("demo", "lab").read_text() == "[num_tags]\nmax = 4\n"
        assert main(["rules", "copy", "demo", "x", "--from", "nothing"]) == EXIT_CONFIG_ERROR
        err = capsys.readouterr().err
        assert "demo has no rules file nothing.rules.ini" in err and "bench.rules.ini" in err
        assert main(["rules", "copy", "nothing", "x"]) == EXIT_CONFIG_ERROR
        assert "there is no protocol nothing" in capsys.readouterr().err
        assert main(["rules", "copy", "demo", "a b"]) == EXIT_CONFIG_ERROR
        assert "invalid name" in capsys.readouterr().err
        assert not data.rules_path("demo", "x").exists()

    def test_edit_with_editor_set_waits_for_it_then_checks(
        self, data: DataFolder, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
    ) -> None:
        opened: list[Path] = []

        def editor(path: Path, command: list[str]) -> None:
            assert command == ["my-editor", "--wait"]
            opened.append(path)
            path.write_text("[num_tags]\nmax = 3\n" if len(opened) > 1 else "[num_tag]\nmax = 3\n", encoding="utf-8")

        monkeypatch.setenv("VISUAL", "my-editor --wait")
        monkeypatch.setattr("sirr.protocols.editor.edit_file", editor)
        monkeypatch.setattr(sys, "stdin", SimpleNamespace(isatty=lambda: True))
        monkeypatch.setattr("builtins.input", lambda prompt: "")
        assert main(["rules", "edit", "demo"]) == EXIT_OK
        assert [path.resolve() for path in opened] == [data.rules_path("demo").resolve()] * 2
        out = capsys.readouterr().out
        assert "did you mean num_tags?" in out and "OK: 1 rule active" in out

    @staticmethod
    def _default_program(monkeypatch: pytest.MonkeyPatch, saves: list[str], target: Path) -> list[Path]:
        """No VISUAL/EDITOR: the default program 'opens' the file; a thread saves ``saves``
        one after the other, then presses Enter. Each save waits for the watch to take it
        (three polls after it: one may have started before the save), not for a fixed time:
        a slow machine that stalls the watch must not merge two saves or miss the first."""
        import threading

        from sirr.protocols import editor

        monkeypatch.delenv("VISUAL", raising=False)
        monkeypatch.delenv("EDITOR", raising=False)
        monkeypatch.setattr(editor, "POLL_SECONDS", 0.02)
        monkeypatch.setattr(editor, "choose_editor", lambda: editor.Editor(None))
        opened: list[Path] = []
        monkeypatch.setattr(editor, "open_with_default_program", opened.append)
        monkeypatch.setattr(sys, "stdin", SimpleNamespace(isatty=lambda: True))
        done = threading.Event()
        monkeypatch.setattr(editor, "enter_pressed", lambda: done)
        polls = [0]
        signature = editor._signature  # noqa: SLF001

        def counted(path: Path) -> object:
            value = signature(path)
            polls[0] += 1
            return value

        monkeypatch.setattr(editor, "_signature", counted)

        def user() -> None:
            wait_until(lambda: polls[0] >= 1, 60)  # the watch has the file as it was opened
            for number, text in enumerate(saves):
                target.write_text(text + " " * number, encoding="utf-8")  # another size: a new save
                seen = polls[0]
                wait_until(lambda seen=seen: polls[0] >= seen + 3, 60)
            done.set()

        threading.Thread(target=user, daemon=True).start()
        return opened

    def test_edit_with_the_default_program_checks_every_save(
        self, data: DataFolder, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
    ) -> None:
        rules = data.rules_path("demo")
        opened = self._default_program(monkeypatch, ["[num_tag]\nmax = 3\n", "[num_tags]\nmax = 3\n"], rules)
        assert main(["rules", "edit", "demo"]) == EXIT_OK
        assert opened == [rules]
        out = capsys.readouterr().out
        assert "Every save is checked here. Press Enter when you are done." in out
        saved = [line for line in out.splitlines() if "saved:" in line]
        assert len(saved) == 2
        assert saved[0].endswith("saved: 1 problem found") and saved[1].endswith("saved: OK: 1 rule active")
        assert "did you mean num_tags?" in out and out.rstrip().endswith("Done.")

    def test_problems_left_at_the_end_fail(
        self, data: DataFolder, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
    ) -> None:
        self._default_program(monkeypatch, ["[num_tag]\nmax = 3\n"], data.rules_path("demo"))
        assert main(["rules", "edit", "demo"]) == EXIT_CONFIG_ERROR
        assert "Done, with problems left" in capsys.readouterr().out

    def test_protocol_edit_checks_the_settings_at_every_save(
        self, data: DataFolder, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
    ) -> None:
        path = data.protocol_settings_path("demo")
        self._default_program(monkeypatch, ["[monitor]\nrefresh_rate_hz = 0\n",
                                            "[monitor]\nrefresh_rate_hz = 10\n"], path)
        assert main(["protocol", "edit", "demo"]) == EXIT_OK
        out = capsys.readouterr().out
        assert "saved: settings error: " in out and "[monitor] refresh_rate_hz: must be a finite number" in out
        assert "saved: OK: demo listens on 0.0.0.0, refresh 10 Hz, NO DATA after 5 s" in out
        assert make_run(data, "demo", 1).settings.refresh_rate_hz == 10

    def test_protocol_edit_starts_with_every_setting_commented_out(
        self, data: DataFolder, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
    ) -> None:
        from sirr.protocols import editor

        monkeypatch.setattr(editor, "choose_editor", lambda: editor.Editor(None))
        opened: list[Path] = []
        monkeypatch.setattr(editor, "open_with_default_program", opened.append)
        monkeypatch.setattr(sys, "stdin", SimpleNamespace(isatty=lambda: False))
        assert main(["protocol", "edit", "demo"]) == EXIT_OK
        path = data.protocol_settings_path("demo")
        assert opened == [path] and "; refresh_rate_hz = 25" in path.read_text(encoding="utf-8")
        assert "Check it after saving: sirr protocol edit demo" in capsys.readouterr().out
        assert main(["protocol", "edit", "nothing"]) == EXIT_CONFIG_ERROR

    def test_config_commands_print_the_new_command(self, data: DataFolder, capsys: pytest.CaptureFixture[str]) -> None:
        """D-20, rule 6: for one release, config copy and config edit say what to type instead."""
        assert main(["config", "edit", "demo"]) == EXIT_CONFIG_ERROR
        err = capsys.readouterr().err
        assert "configs are gone" in err and "sirr run demo --port PORT" in err
        assert str(data.settings_file) in err and "sirr protocol edit demo" in err
        assert main(["config", "copy", "demo", "demo-b", "--port", "5006"]) == EXIT_CONFIG_ERROR
        err = capsys.readouterr().err
        assert "sirr run demo --port 5006" in err and str(data.rules_path("demo", "demo-b")) in err
        assert "sirr run demo --port 5006 --rules demo-b" in err

    def test_a_save_just_before_enter_is_checked(self, tmp_path: Path) -> None:
        import threading
        from datetime import datetime

        from sirr.protocols.editor import watch_edits

        path = tmp_path / "x.ini"
        path.write_text("a", encoding="utf-8")
        checks: list[str] = []

        done = threading.Event()

        def check() -> tuple[bool, list[str]]:
            text = path.read_text(encoding="utf-8")
            checks.append(text)
            if len(checks) == 1:  # right after opening: saved, and Enter before the next poll
                path.write_text("ab", encoding="utf-8")
                done.set()
            return text == "ab", ["OK" if text == "ab" else "bad"]

        printed: list[str] = []
        assert watch_edits(path, check, done, printed.append, interval=10,
                           clock=lambda: datetime(2026, 11, 16, 12, 4, 31))
        assert checks == ["a", "ab"] and printed == ["12:04:31  saved: OK"]

    def test_choose_editor(self, monkeypatch: pytest.MonkeyPatch) -> None:
        from sirr.protocols import editor

        monkeypatch.setenv("EDITOR", "vim")
        assert editor.choose_editor().command == ["vim"]
        monkeypatch.delenv("EDITOR")
        monkeypatch.delenv("VISUAL", raising=False)
        for platform in ("win32", "darwin"):
            monkeypatch.setattr(sys, "platform", platform)
            assert editor.choose_editor().command is None  # the default program
        monkeypatch.setattr(sys, "platform", "linux")
        monkeypatch.delenv("DISPLAY", raising=False)
        monkeypatch.delenv("WAYLAND_DISPLAY", raising=False)
        monkeypatch.setattr(editor.shutil, "which", lambda name: f"/usr/bin/{name}")
        assert editor.choose_editor().command == ["nano"]  # no desktop: a terminal editor
        monkeypatch.setenv("DISPLAY", ":0")
        assert editor.choose_editor().command is None

    def test_editor_command(self, monkeypatch: pytest.MonkeyPatch) -> None:
        from sirr.protocols.editor import editor_command

        monkeypatch.setenv("VISUAL", "code --wait")
        assert editor_command() == ["code", "--wait"]
        monkeypatch.delenv("VISUAL")
        monkeypatch.setenv("EDITOR", "vim")
        assert editor_command() == ["vim"]


@requires_compiler
class TestProtocolAdd:
    def test_ksy(self, data: DataFolder, tmp_path: Path) -> None:
        source = tmp_path / "alpha.ksy"
        source.write_text(DEMO_SCHEMA.read_text(), encoding="utf-8")
        result = add_protocol(data, source, port=6100)
        assert result.ok, result.lines
        assert not data.configs.exists()  # no config (D-20)
        parser = protocol_parser(data.protocol_folder("alpha"))
        assert parser == data.protocols / "alpha" / "parser" / "demo_protocol.py"
        assert load_parser_class(parser).__name__ == "DemoProtocol"
        assert ";[samples[*].value]" in data.rules_path("alpha").read_text()
        assert result.lines[-1] == "Ready: sirr run alpha --port 6100"
        assert add_protocol(data, source, name="beta").lines[-1] == "Ready: sirr run beta --port PORT"
        assert {row["name"]: row["parser"] for row in list_protocols(data)} == {
            "alpha": "ok", "beta": "ok", "demo": "ok", "demo_with_rule": "ok"}

    def test_update_keeps_rules_and_backs_up_the_schema(
        self, data: DataFolder, tmp_path: Path
    ) -> None:
        source = tmp_path / "alpha.ksy"
        source.write_text(DEMO_SCHEMA.read_text(), encoding="utf-8")
        add_protocol(data, source)
        data.rules_path("alpha").write_text("[num_tags]\nmax = 3\n\n[extension]\nmax = 9\n", encoding="utf-8")
        with pytest.raises(LibraryError, match=r"protocol alpha exists already; to replace its schema: "
                                               r"sirr protocol update .*alpha\.ksy$"):
            add_protocol(data, source)
        # extension removed, extra added
        changed = DEMO_SCHEMA.read_text().replace("Synthetic demo", "Changed demo").replace(
            "  - id: extension\n", "  - id: extra\n")
        source.write_text(changed, encoding="utf-8")
        result = add_protocol(data, source, update=True)
        assert result.ok
        text = "\n".join(result.lines)
        assert "Kept the previous schema as" in text
        assert "Fields added (1): extra" in text and "Fields removed (1): extension" in text
        assert "Rules alpha.rules.ini: 1 problem found" in text
        assert "line 4    [extension]  no such field in the schema" in text
        assert "fix them with: sirr rules edit alpha" in text
        assert data.rules_path("alpha").read_text() == "[num_tags]\nmax = 3\n\n[extension]\nmax = 9\n"
        assert len(list((data.protocol_folder("alpha") / "backups").iterdir())) == 1
        source.write_text(changed, encoding="utf-8")
        assert "Fields: the same as before" in add_protocol(data, source, update=True).lines
        with pytest.raises(LibraryError, match="there is no protocol beta; to add it: sirr protocol add "
                                               ".* --name beta"):
            add_protocol(data, source, name="beta", update=True)

    def test_delete_moves_the_protocol_with_its_rules_to_the_trash(
        self, data: DataFolder, tmp_path: Path, capsys: pytest.CaptureFixture[str],
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        source = tmp_path / "alpha.ksy"
        source.write_text(DEMO_SCHEMA.read_text(), encoding="utf-8")
        assert add_protocol(data, source).ok
        data.rules_path("alpha", "bench").write_text("", encoding="utf-8")
        recording = data.recordings / "alpha@5005" / "kept.txt"
        recording.parent.mkdir(parents=True)
        recording.write_text("x", encoding="utf-8")
        capsys.readouterr()
        # without a terminal and without --yes nothing happens
        assert main(["protocol", "delete", "alpha"]) == EXIT_CONFIG_ERROR
        out, err = capsys.readouterr()
        assert "nothing was deleted" in err and data.protocol_folder("alpha").is_dir()
        assert "protocols" + os.sep + "alpha" + os.sep in out and "Recordings stay." in out
        # a question answered no
        monkeypatch.setattr("sys.stdin.isatty", lambda: True)
        monkeypatch.setattr("builtins.input", lambda prompt: "n")
        assert main(["protocol", "delete", "alpha"]) == EXIT_OK
        assert "Nothing was deleted." in capsys.readouterr().out and data.protocol_folder("alpha").is_dir()
        monkeypatch.setattr("builtins.input", lambda prompt: "y")
        assert main(["protocol", "delete", "alpha"]) == EXIT_OK
        assert "Deleted: moved to" in capsys.readouterr().out
        assert not data.protocol_folder("alpha").exists()
        assert recording.is_file() and data.protocol_folder("demo").is_dir()
        (trash,) = (data.root / ".trash").iterdir()
        assert (trash / "protocols" / "alpha" / "alpha.ksy").is_file()
        assert (trash / "protocols" / "alpha" / "alpha.rules.ini").is_file()
        assert (trash / "protocols" / "alpha" / "bench.rules.ini").is_file()
        assert [row["name"] for row in list_protocols(data)] == ["demo", "demo_with_rule"]
        # once gone, it can be added again
        assert add_protocol(data, source).ok
        assert main(["protocol", "delete", "nothing", "--yes"]) == EXIT_CONFIG_ERROR
        assert "there is no protocol nothing" in capsys.readouterr().err

    def test_copy_a_protocol(self, data: DataFolder, tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
        """D-32: sirr protocol copy PROTOCOL NEW copies the source, the settings and every rules
        file (<p>.* renamed NEW.*) and generates the parser again; the original stays."""
        source = tmp_path / "alpha.ksy"
        source.write_text(DEMO_SCHEMA.read_text(), encoding="utf-8")
        assert add_protocol(data, source).ok
        data.rules_path("alpha").write_text("[num_tags]\nmax = 3\n", encoding="utf-8")
        data.rules_path("alpha", "bench").write_text("[num_tags]\nmax = 5\n", encoding="utf-8")
        data.protocol_settings_path("alpha").write_text("[network]\nbind_ip = 127.0.0.1\n", encoding="utf-8")
        before = sorted(p.name for p in data.protocol_folder("alpha").rglob("*"))
        capsys.readouterr()
        assert main(["protocol", "copy", "alpha", "alpha-malformed"]) == EXIT_OK
        out = capsys.readouterr().out
        assert out.startswith("Copied protocol alpha to ") and "Ready: sirr run alpha-malformed --port PORT" in out
        copy = data.protocol_folder("alpha-malformed")
        assert (copy / "alpha-malformed.ksy").read_text() == source.read_text()
        assert data.rules_path("alpha-malformed").read_text() == "[num_tags]\nmax = 3\n"
        assert data.rules_path("alpha-malformed", "bench").read_text() == "[num_tags]\nmax = 5\n"
        assert data.protocol_settings_path("alpha-malformed").read_text() == "[network]\nbind_ip = 127.0.0.1\n"
        assert not (copy / "alpha.rules.ini").exists() and not (copy / "alpha.ini").exists()
        parser = protocol_parser(copy)  # generated again, in the copy's own folder
        assert parser.parent == copy / "parser" and load_parser_class(parser).__name__ == "DemoProtocol"
        assert sorted(p.name for p in data.protocol_folder("alpha").rglob("*")) == before
        # refused: a name that exists, an unknown protocol, a bad name
        assert main(["protocol", "copy", "alpha", "demo"]) == EXIT_CONFIG_ERROR
        assert "protocol demo exists already" in capsys.readouterr().err
        assert main(["protocol", "copy", "nothing", "x"]) == EXIT_CONFIG_ERROR
        assert "there is no protocol nothing" in capsys.readouterr().err
        assert main(["protocol", "copy", "alpha", "a b"]) == EXIT_CONFIG_ERROR
        assert "invalid name" in capsys.readouterr().err
        assert not data.protocol_folder("x").exists()

    def test_copy_of_a_hexpat_protocol_keeps_the_pattern_and_its_report(self, data: DataFolder) -> None:
        from sirr.protocols.add import copy_protocol

        pattern = IMHEX / "telemetry_message.hexpat"
        result = add_protocol(data, pattern, name="nest")
        assert result.ok, result.lines
        copy = copy_protocol(data, "nest", "nest-b")
        assert "nest-b.hexpat" in copy.lines[0] and "nest-b.report.md" in copy.lines[0]
        folder = data.protocol_folder("nest-b")
        assert (folder / "nest-b.hexpat").read_bytes() == pattern.read_bytes()
        assert {row["name"]: (row["source"], row["parser"]) for row in list_protocols(data)}["nest-b"] == (".hexpat", "ok")

    def test_a_copy_that_fails_leaves_nothing(self, data: DataFolder, monkeypatch: pytest.MonkeyPatch) -> None:
        from sirr.protocols import add as module

        monkeypatch.setattr(module, "add_protocol", lambda *args, **kwargs: module.AddResult("x", ["rejected"], ok=False))
        with pytest.raises(LibraryError, match="rejected"):
            module.copy_protocol(data, "demo", "demo-b")
        assert not data.protocol_folder("demo-b").exists()

    def test_rejected_schema_installs_nothing(self, data: DataFolder, tmp_path: Path) -> None:
        source = tmp_path / "beta.ksy"
        source.write_text("meta: {id: beta}\nseq:\n  - {id: x, type: no_such_type}\n", encoding="utf-8")
        result = add_protocol(data, source)
        assert not result.ok and "rejected" in result.lines[0]
        assert not any(data.protocol_folder("beta").glob("*.ksy"))

    def test_complete_hexpat(self, data: DataFolder) -> None:
        result = add_protocol(data, IMHEX / "telemetry_message.hexpat", name="telemetry")
        assert result.ok, result.lines
        folder = data.protocol_folder("telemetry")
        assert (folder / "telemetry.hexpat").is_file() and (folder / "telemetry.ksy").is_file()
        assert (folder / "telemetry.report.md").is_file() and not (folder / "draft").exists()
        assert ";[sensors[*].temperature]" in data.rules_path("telemetry").read_text()
        assert [row["source"] for row in list_protocols(data) if row["name"] == "telemetry"] == [".hexpat"]

    def test_incomplete_hexpat_leaves_a_draft(self, data: DataFolder) -> None:
        result = add_protocol(data, IMHEX / "unsupported_constructs.hexpat", name="gamma")
        assert not result.ok
        text = "\n".join(result.lines)
        assert "could not be converted completely" in text and "line 12" in text
        draft = data.protocol_folder("gamma") / "draft"
        assert (draft / "gamma.ksy").is_file()
        assert "sirr protocol add" in (draft / "gamma.report.md").read_text()
        assert not (data.protocol_folder("gamma") / "parser").exists()
        assert [row["parser"] for row in list_protocols(data) if row["name"] == "gamma"] == [
            "draft needs completing"]
        again = add_protocol(data, draft / "gamma.ksy")  # still with its TODO markers
        assert not again.ok and "incomplete draft" in again.lines[0]

    def test_errors(self, data: DataFolder, tmp_path: Path) -> None:
        with pytest.raises(LibraryError, match="file not found"):
            add_protocol(data, tmp_path / "missing.ksy")
        other = tmp_path / "x.txt"
        other.write_text("", encoding="utf-8")
        with pytest.raises(LibraryError, match=r"\.ksy"):
            add_protocol(data, other)
        with pytest.raises(LibraryError, match="invalid name"):
            add_protocol(data, IMHEX / "telemetry_message.hexpat", name="../x")

    def test_commands(self, data: DataFolder, capsys: pytest.CaptureFixture[str]) -> None:
        assert main(["protocol", "add", str(IMHEX / "telemetry_message.hexpat"), "--name", "tm",
                     "--port", "6200"]) == EXIT_OK
        out = capsys.readouterr().out
        assert "Created the rules template" in out and "Ready: sirr run tm --port 6200" in out
        (data.recordings / "tm@6200").mkdir()
        assert main(["protocol", "list"]) == EXIT_OK
        out = capsys.readouterr().out
        assert "RECORDED ON PORT" in out
        tm = next(line for line in out.splitlines() if line.startswith("tm "))
        assert ".hexpat" in tm and tm.rstrip().endswith("6200") and "  tm  " in tm  # its rules file
        assert f"Settings: {data.settings_file}" in out
        assert main(["protocol", "add", str(IMHEX / "unsupported_constructs.hexpat")]) == EXIT_CONFIG_ERROR
        assert "could not be converted completely" in capsys.readouterr().err


class TestSend:
    @requires_compiler
    def test_send_a_protocol_added_from_a_pattern(self, data: DataFolder, capsys: pytest.CaptureFixture[str]) -> None:
        assert add_protocol(data, IMHEX / "telemetry_message.hexpat", name="tm", port=6300).ok
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as receiver:
            receiver.bind(("127.0.0.1", 0))
            port = receiver.getsockname()[1]
            receiver.settimeout(30)
            assert main(["send", "tm", "--port", str(port), "--count", "3", "--rate", "1000",
                         "--seed", "1", "--set", "header.sensor_count=2"]) == EXIT_OK
            payloads = [receiver.recv(2048) for _ in range(3)]
        assert all(len(payload) == 7 + 2 * 11 for payload in payloads)
        out = capsys.readouterr().out
        assert "Sending tm messages to" in out and "(no active rules: random values)" in out
        assert "Sent 3 datagrams." in out

    def test_errors(self, data: DataFolder, capsys: pytest.CaptureFixture[str]) -> None:
        for arguments, message in (
            (["send", "x.ksy", "--port", "1"], "file not found: x.ksy"),
            (["send", str(IMHEX / "telemetry_message.hexpat")], "--port"),
        ):
            with pytest.raises(SystemExit):
                main(arguments)
            assert message in capsys.readouterr().err


class TestFoundation080:
    """File names, BOM and ASCII (0.8.0)."""

    def test_files_saved_with_a_bom_are_read(self, data: DataFolder) -> None:
        bom = "﻿"
        rules = data.rules_path("demo")
        rules.write_text(bom + "; switched on in Notepad\n[num_tags]\nmax = 3\n", encoding="utf-8")
        result = check_rules(rules, schema_fields(DEMO_SCHEMA))
        assert result.ok and result.rules == 1

    def test_rules_template_is_ascii(self) -> None:
        assert rules_template("demo", schema_fields(DEMO_SCHEMA)).isascii()

    def test_sessions_keep_the_schema_of_a_data_folder_protocol(self, data: DataFolder, tmp_path: Path) -> None:
        from sirr.recording.session import PARSER_DIRECTORY, copy_parser

        session = tmp_path / "session"
        session.mkdir()
        copy_parser(data.protocol_folder("demo") / "parser" / "demo_protocol.py", session)
        assert (session / PARSER_DIRECTORY / "schema.ksy").read_bytes() == \
            (data.protocol_folder("demo") / "demo.ksy").read_bytes()


def test_never_decreases_in_the_template_and_the_check(tmp_path: Path) -> None:
    fields = schema_fields(DEMO_SCHEMA)
    text = rules_template("demo", fields)
    assert "; header.sequence" in text and ";never_decreases = true" in text
    path = tmp_path / "rules.ini"
    path.write_text("[header.sequence]\nnever_decreases = true\n\n[device_name]\nnever_decreases = true\n",
                    encoding="utf-8")
    problems = check_rules(path, fields).problems
    assert [p.section for p in problems] == ["device_name"]
    assert "never_decreases needs a number" in problems[0].message


class TestProtocolsWithoutConfigs:
    """A protocol is its format and its rules; the command gives the port (D-20)."""

    @requires_compiler
    def test_a_new_meta_id_leaves_the_protocol_working(self, data: DataFolder, tmp_path: Path) -> None:
        source = tmp_path / "alpha.ksy"
        source.write_text(DEMO_SCHEMA.read_text(), encoding="utf-8")
        assert add_protocol(data, source).ok
        source.write_text(DEMO_SCHEMA.read_text().replace("id: demo_protocol", "id: alpha_v2"),
                          encoding="utf-8")
        result = add_protocol(data, source, update=True)
        assert result.ok
        run = make_run(data, "alpha", 5005)
        assert run.parser_module is not None and run.parser_module.name == "alpha_v2.py"
        assert load_parser_class(run.parser_module).__name__ == "AlphaV2"

    def test_rules_edit_starts_a_missing_rules_file(self, data: DataFolder) -> None:
        data.rules_path("demo").unlink()
        assert make_run(data, "demo", 5000).rules_file is None  # monitoring: no rules
        assert main(["rules", "check", "demo"]) == EXIT_OK
        assert ";[header.version]" in data.rules_path("demo").read_text()

    def test_no_file_holds_a_port(self, data: DataFolder) -> None:
        import re

        texts = [path.read_text(encoding="utf-8", errors="replace")
                 for path in data.root.rglob("*") if path.is_file() and path.suffix in (".ini", ".ksy")]
        assert texts and not any(re.search(r"(?m)^\s*port\s*=", text) for text in texts)
