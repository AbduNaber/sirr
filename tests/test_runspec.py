"""The run description (D-20, D-26): settings files and ``build_runs``."""

from __future__ import annotations

import shlex
from collections.abc import Callable
from pathlib import Path

import pytest

from conftest import PLAIN_PROTOCOL, install_protocol, settings_text
from demo_messages import DEMO_PARSER_PATH
from sirr.protocols.library import DataFolder
from sirr.run.runspec import (
    DEFAULT_MAX_FILE_SIZE_MB,
    DEFAULT_MAX_TOTAL_SIZE_MB,
    DEFAULT_NO_DATA_TIMEOUT_SECONDS,
    DEFAULT_QUEUE_CAPACITY,
    DEFAULT_RECORDING_QUEUE_CAPACITY,
    DEFAULT_REFRESH_RATE_HZ,
    RunError,
    Settings,
    SettingsError,
    build_runs,
    command_line,
    load_settings,
    parse_ports,
    read_settings,
    run_name,
    settings_text as real_settings_text,
    split_run_name,
)

WriteSettings = Callable[..., Path]


class TestSettings:
    def test_the_data_folder_starts_with_the_defaults_written_out(self, prepared: DataFolder) -> None:
        text = real_settings_text()
        assert "bind_ip = 0.0.0.0" in text and "max_total_size_mb = 10240" in text
        assert not [line for line in text.splitlines() if line.startswith("port")]  # no port key
        fresh = DataFolder(prepared.root / "fresh")
        assert fresh.ensure()
        assert fresh.settings_file.read_text(encoding="utf-8") == text
        assert read_settings(fresh.settings_file) == Settings()
        assert not fresh.ensure()  # only once

    def test_values_and_defaults(self, write_settings: WriteSettings, prepared: DataFolder) -> None:
        write_settings(network={"bind_ip": "127.0.0.1"}, processing={"queue_capacity": 64},
                       monitor={"refresh_rate_hz": 10, "no_data_timeout_seconds": 2.5},
                       recording={"max_file_size_mb": 50})
        values = load_settings(prepared)
        assert values.bind_ip == "127.0.0.1"
        assert values.queue_capacity == 64
        assert values.refresh_rate_hz == 10.0 and isinstance(values.refresh_rate_hz, float)
        assert values.no_data_timeout_seconds == 2.5
        assert values.max_file_size_mb == 50
        assert values.max_total_size_mb == DEFAULT_MAX_TOTAL_SIZE_MB == 10240
        assert values.recording_queue_capacity == DEFAULT_RECORDING_QUEUE_CAPACITY
        assert values.array_collapse_threshold == 16
        prepared.settings_file.unlink()
        assert load_settings(prepared) == Settings()  # a missing file: the defaults
        assert (Settings().queue_capacity, Settings().refresh_rate_hz, Settings().no_data_timeout_seconds,
                Settings().max_file_size_mb) == (DEFAULT_QUEUE_CAPACITY, DEFAULT_REFRESH_RATE_HZ,
                                                 DEFAULT_NO_DATA_TIMEOUT_SECONDS, DEFAULT_MAX_FILE_SIZE_MB)

    def test_a_protocol_changes_settings_on_top(self, write_settings: WriteSettings, prepared: DataFolder) -> None:
        write_settings(monitor={"refresh_rate_hz": 10}, recording={"max_file_size_mb": 50})
        write_settings(PLAIN_PROTOCOL, monitor={"no_data_timeout_seconds": 0.5})
        values = load_settings(prepared, PLAIN_PROTOCOL)
        assert (values.refresh_rate_hz, values.no_data_timeout_seconds, values.max_file_size_mb) == (10, 0.5, 50)
        assert values.bind_ip == "127.0.0.1"  # from settings.ini
        other = load_settings(prepared, "demo")
        assert other.no_data_timeout_seconds == 5

    def test_the_protocol_file_made_by_edit_is_all_comments(self, prepared: DataFolder) -> None:
        text = real_settings_text(Settings(refresh_rate_hz=10), protocol="meter")
        assert "; refresh_rate_hz = 10" in text and "\nrefresh_rate_hz" not in text
        path = prepared.protocol_settings_path("meter")
        path.parent.mkdir()
        path.write_text(text, encoding="utf-8")
        assert read_settings(path, Settings()) == Settings()

    def test_files_saved_with_a_bom_are_read(self, write_settings: WriteSettings, prepared: DataFolder) -> None:
        path = write_settings(monitor={"refresh_rate_hz": 10})
        path.write_text("﻿" + path.read_text(encoding="utf-8"), encoding="utf-8")
        assert load_settings(prepared).refresh_rate_hz == 10

    @pytest.mark.parametrize(
        ("content", "message"),
        [
            ("refresh_rate_hz = 1\n", "invalid INI syntax"),
            ("[monitor]\nrefresh_rate_hz = 1\n[monitor]\n", "invalid INI syntax"),
            ("[DEFAULT]\nx = 1\n", r"\[DEFAULT\] section is not supported"),
            ("[unknown]\nx = 1\n", r"unknown section \[unknown\]"),
            ("[monitor]\nspeed = 1\n", r"unknown key \[monitor\] speed"),
            ("[network]\nport = 5005\n", r"\[network\] port is not a setting: the command gives the port"),
            ("[decoder]\nprotocol = demo\n", r"\[decoder\] protocol is not a setting"),
            ("[rules]\nfile = x\n", r"\[rules\] file is not a setting: rules files are in the protocol's folder"),
            ("[recording]\ndirectory = x\n", r"\[recording\] directory is not a setting"),
            ("[network]\nbind_ip = localhost\n", "expected an IPv4 address"),
            ("[network]\nbind_ip = 224.0.0.1\n", "multicast"),
            ("[monitor]\nrefresh_rate_hz = 0\n", "greater than 0"),
            ("[monitor]\nrefresh_rate_hz = nan\n", "finite"),
            ("[monitor]\nno_data_timeout_seconds = fast\n", "expected a number"),
            ("[processing]\nqueue_capacity = many\n", "expected an integer"),
            ("[processing]\nqueue_capacity = 0\n", "greater than 0"),
            ("[recording]\nmax_total_size_mb = -1\n", "must not be negative"),
            ("[recording]\nmax_total_size_mb = 50\n", r"at least max_file_size_mb \(100\)"),
            ("[monitor]\narray_collapse_threshold = 0\n", "greater than 0"),
        ],
    )
    def test_invalid_files_name_the_file_and_the_problem(self, prepared: DataFolder, content: str,
                                                         message: str) -> None:
        prepared.settings_file.write_text(content, encoding="utf-8")
        with pytest.raises(SettingsError, match=message) as error:
            load_settings(prepared)
        assert str(prepared.settings_file) in str(error.value)

    def test_total_size_limit_can_be_disabled(self, write_settings: WriteSettings, prepared: DataFolder) -> None:
        write_settings(recording={"max_total_size_mb": 0})
        assert load_settings(prepared).max_total_size_mb == 0


class TestBuildRuns:
    def test_a_protocol_on_a_port(self, prepared: DataFolder) -> None:
        (run,) = build_runs(prepared, [PLAIN_PROTOCOL], [5005], None, "sirr run demo_parser --port 5005")
        assert run.name == "demo_parser@5005" and run.protocol == PLAIN_PROTOCOL and run.port == 5005
        assert run.bind_ip == "127.0.0.1"  # from settings.ini
        assert run.parser_module == prepared.protocol_folder(PLAIN_PROTOCOL) / "parser" / "demo_protocol.py"
        assert run.schema is None  # installed as a parser alone
        assert run.rules_file is None  # no demo_parser.rules.ini
        assert run.sessions_directory == prepared.recordings / "demo_parser@5005"
        assert run.command == "sirr run demo_parser --port 5005"
        assert not run.is_unmatched

    def test_the_demo_has_a_schema_and_rules(self, prepared: DataFolder) -> None:
        (run,) = build_runs(prepared, ["demo"], [5000], None, "")
        assert run.schema == prepared.protocol_folder("demo") / "demo.ksy"
        assert run.rules_file == prepared.rules_path("demo")

    def test_every_protocol_on_every_port_in_the_order_of_the_command(self, prepared: DataFolder) -> None:
        runs = build_runs(prepared, ["demo", PLAIN_PROTOCOL], [5005, 5006], None, "")
        assert [run.name for run in runs] == ["demo@5005", "demo@5006", "demo_parser@5005", "demo_parser@5006"]

    def test_another_rules_file(self, prepared: DataFolder, write_rules: Callable[..., Path]) -> None:
        bench = write_rules("[num_tags]\nmax = 3\n", "demo", "bench")
        (run,) = build_runs(prepared, ["demo"], [5000], "bench", "")
        assert run.rules_file == bench
        with pytest.raises(RunError, match=r"demo has no rules file 'other' \(other.rules.ini in .*; "
                                           r"there are: bench, demo\)"):
            build_runs(prepared, ["demo"], [5000], "other", "")

    def test_the_protocol_settings_and_the_unmatched_session(
        self, prepared: DataFolder, write_settings: WriteSettings
    ) -> None:
        write_settings("demo", recording={"max_file_size_mb": 7})
        demo, plain = build_runs(prepared, ["demo", PLAIN_PROTOCOL], [5005], None, "cmd")
        assert demo.settings.max_file_size_mb == 7 and plain.settings.max_file_size_mb == 100
        unmatched = demo.unmatched(5005)
        assert unmatched.is_unmatched and unmatched.name == "port-5005-unmatched"
        assert unmatched.sessions_directory == prepared.recordings / "port-5005-unmatched"
        assert unmatched.settings is demo.settings and unmatched.command == "cmd"
        assert unmatched.parser_module is None and unmatched.rules_file is None

    def test_errors(self, prepared: DataFolder) -> None:
        with pytest.raises(RunError, match="there is no protocol 'nothing' in .* \\(there are: demo, "
                                           "demo_parser, demo_with_rule\\)"):
            build_runs(prepared, ["nothing"], [5005], None, "")
        with pytest.raises(RunError, match="demo is given twice"):
            build_runs(prepared, ["demo", "demo"], [5005], None, "")
        (prepared.protocol_folder("empty") / "parser").mkdir(parents=True)
        with pytest.raises(RunError, match="protocol 'empty' has no parser"):
            build_runs(prepared, ["empty"], [5005], None, "")
        prepared.settings_file.write_text("[monitor]\nrefresh_rate_hz = 0\n", encoding="utf-8")
        with pytest.raises(SettingsError, match="greater than 0"):
            build_runs(prepared, ["demo"], [5005], None, "")

    def test_the_module_the_others_import_is_the_parser(self, prepared: DataFolder) -> None:
        parser = install_protocol(prepared.root, "alpha", DEMO_PARSER_PATH)
        (parser.parent / "header.py").write_text("x = 1\n", encoding="utf-8")
        parser.write_text("import header\n" + parser.read_text(encoding="utf-8"), encoding="utf-8")
        (parser.parent / "__init__.py").write_text("", encoding="utf-8")
        (run,) = build_runs(prepared, ["alpha"], [1], None, "")
        assert run.parser_module == parser
        (parser.parent / "other.py").write_text("", encoding="utf-8")
        with pytest.raises(RunError, match=r"cannot tell which parser .*\(demo_protocol\.py, other\.py\)"):
            build_runs(prepared, ["alpha"], [1], None, "")


def test_run_names() -> None:
    assert run_name("meter", 5005) == "meter@5005"
    assert split_run_name("meter@5005") == ("meter", 5005)
    assert split_run_name("port-5005-unmatched") is None
    assert split_run_name("meter") is None and split_run_name("meter@0") is None and split_run_name("meter@x") is None
    assert split_run_name("20261111-090000") is None


def test_ports_of_the_command_line() -> None:
    assert parse_ports("5005") == [5005] and parse_ports("5005, 5006") == [5005, 5006]
    for text, message in (("x", "not a port"), ("0", "1-65535"), ("5005,5005", "given twice"), ("", "needs a port")):
        with pytest.raises(ValueError, match=message):
            parse_ports(text)
    assert command_line(["run", "meter", "--port", "5005"]) == "sirr run meter --port 5005"


COPIED_WORDS = ["protocol", "add", r"C:\Users\O'Brien\alpha.ksy", r"C:\my data\a.ksy", "--from", "#3",
                "--port", "5005,5006", "--set", "items[*].value=3", ""]


def test_a_command_line_on_windows_is_quoted_for_powershell() -> None:
    # PowerShell doubles a quote inside '...'; every other word is written as shlex writes it.
    line = command_line(COPIED_WORDS, windows=True)
    assert line == (r"sirr protocol add 'C:\Users\O''Brien\alpha.ksy' 'C:\my data\a.ksy' --from '#3' "
                    r"--port 5005,5006 --set 'items[*].value=3' ''")
    assert command_line(["send", "it\u2019s"], windows=True) == "sirr send 'it\u2019\u2019s'"  # a typographic quote too
    without_quotes = [word for word in COPIED_WORDS if "'" not in word]
    assert command_line(without_quotes, windows=True) == command_line(without_quotes, windows=False)


def test_a_command_line_elsewhere_is_shlex_join() -> None:
    line = command_line(COPIED_WORDS, windows=False)
    assert line == shlex.join(["sirr", *COPIED_WORDS])
    assert r"""'C:\Users\O'"'"'Brien\alpha.ksy'""" in line and shlex.split(line)[1:] == COPIED_WORDS


def test_the_platform_chooses_the_quotes(monkeypatch: pytest.MonkeyPatch) -> None:
    import sirr.run.runspec as runspec

    monkeypatch.setattr(runspec.os, "name", "nt")
    assert command_line(["x", "O'B"]) == "sirr x 'O''B'"
    monkeypatch.setattr(runspec.os, "name", "posix")
    assert command_line(["x", "O'B"]) == """sirr x 'O'"'"'B'"""


def test_settings_text_helper_of_the_tests_matches_the_reader(prepared: DataFolder) -> None:
    prepared.settings_file.write_text(settings_text(monitor={"refresh_rate_hz": 3}), encoding="utf-8")
    assert load_settings(prepared).refresh_rate_hz == 3
