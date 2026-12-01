"""Tests of the hexpat2ksy command line: conversion output and safe schema activation."""

from __future__ import annotations

import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from conftest import PROJECT_ROOT, subprocess_env
from hexpat2ksy.cli import EXIT_FAILED, EXIT_INCOMPLETE, EXIT_OK, main
from hexpat2ksy.ksy import TODO_MARKER

FIXTURES = PROJECT_ROOT / "tests" / "fixtures" / "imhex"
requires_compiler = pytest.mark.skipif(
    shutil.which("kaitai-struct-compiler") is None, reason="Kaitai Struct compiler is not installed"
)

VALID_KSY = "meta:\n  id: sample\n  endian: be\nseq:\n  - id: value\n    type: u2\n"
OTHER_KSY = "meta:\n  id: sample\n  endian: be\nseq:\n  - id: value\n    type: u4\n"


@pytest.fixture
def pattern(tmp_path: Path) -> Path:
    path = tmp_path / "telemetry_message.hexpat"
    shutil.copyfile(FIXTURES / "telemetry_message.hexpat", path)
    return path


def _convert(pattern: Path, out: Path, *extra: str) -> int:
    return main(["convert", str(pattern), "--output-dir", str(out),
                 "--active-schema", str(out.parent / "protocol.ksy"), *extra])


class TestConvert:
    def test_writes_draft_and_report(
        self, pattern: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]
    ) -> None:
        out = tmp_path / "drafts"
        assert _convert(pattern, out) == EXIT_OK

        draft = out / "telemetry_message.ksy"
        report = (out / "telemetry_message.report.md").read_text()
        assert draft.read_text() == (FIXTURES / "telemetry_message.expected.ksy").read_text()
        assert "- Status: **complete, review required**" in report
        assert "- Bit order: MSB-first (`--bit-order msb`)" in report
        assert "| 5 | 1 | review | bit order |" in report
        assert "| `TelemetryMessage` | `telemetry_message` |" in report
        assert f"hexpat2ksy activate {draft}" in report
        assert "Status: complete, review required (0 unsupported, 2 to review" in capsys.readouterr().out

    @requires_compiler
    def test_report_includes_the_compiler_check(self, pattern: Path, tmp_path: Path) -> None:
        _convert(pattern, tmp_path / "drafts")
        report = (tmp_path / "drafts" / "telemetry_message.report.md").read_text()
        assert "- Kaitai compiler check: passed" in report

    def test_compiler_check_is_skipped_without_compiler(self, pattern: Path, tmp_path: Path) -> None:
        _convert(pattern, tmp_path / "drafts", "--compiler", "no-such-compiler")
        report = (tmp_path / "drafts" / "telemetry_message.report.md").read_text()
        assert "- Kaitai compiler check: skipped (compiler not found)" in report

    def test_existing_outputs_are_not_overwritten_without_force(
        self, pattern: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]
    ) -> None:
        out = tmp_path / "drafts"
        assert _convert(pattern, out) == EXIT_OK
        draft = out / "telemetry_message.ksy"
        draft.write_text("edited by hand\n")

        assert _convert(pattern, out) == EXIT_FAILED
        assert "already exists; use --force" in capsys.readouterr().err
        assert draft.read_text() == "edited by hand\n"

        assert _convert(pattern, out, "--force") == EXIT_OK
        assert draft.read_text() != "edited by hand\n"

    def test_never_writes_the_active_schema(
        self, pattern: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]
    ) -> None:
        out = tmp_path / "schemas"
        active = out / "telemetry_message.ksy"
        out.mkdir()
        active.write_text(VALID_KSY)
        for extra in ([], ["--force"]):
            code = main(["convert", str(pattern), "--output-dir", str(out),
                         "--active-schema", str(active), *extra])
            assert code == EXIT_FAILED
            assert "it is the active schema" in capsys.readouterr().err
        assert active.read_text() == VALID_KSY
        assert not (out / "telemetry_message.report.md").exists()

    def test_incomplete_conversion(self, tmp_path: Path) -> None:
        out = tmp_path / "drafts"
        code = _convert(FIXTURES / "unsupported_constructs.hexpat", out)
        assert code == EXIT_INCOMPLETE
        assert TODO_MARKER in (out / "unsupported_constructs.ksy").read_text()
        report = (out / "unsupported_constructs.report.md").read_text()
        assert "- Status: **incomplete**" in report
        assert "| 12 | 9 | unsupported | type 'u24' |" in report
        assert f"Complete the draft manually at every `{TODO_MARKER}` marker" in report

    def test_syntax_error_writes_only_a_report(self, tmp_path: Path) -> None:
        source = tmp_path / "broken.hexpat"
        source.write_text("struct A {\n  u8 x;\n")
        out = tmp_path / "drafts"
        assert _convert(source, out) == EXIT_FAILED
        assert not (out / "broken.ksy").exists()
        report = (out / "broken.report.md").read_text()
        assert "- Status: **failed** (syntax error)" in report
        assert "line 3, column 1: missing '}'" in report

    def test_missing_pattern(self, tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
        assert _convert(tmp_path / "missing.hexpat", tmp_path / "drafts") == EXIT_FAILED
        assert "cannot read" in capsys.readouterr().err

    def test_lsb_option(self, pattern: Path, tmp_path: Path) -> None:
        _convert(pattern, tmp_path / "drafts", "--bit-order", "lsb")
        assert "  bit-endian: le\n" in (tmp_path / "drafts" / "telemetry_message.ksy").read_text()


@requires_compiler
class TestActivate:
    def _draft(self, tmp_path: Path, text: str = VALID_KSY) -> Path:
        draft = tmp_path / "drafts" / "sample.ksy"
        draft.parent.mkdir(exist_ok=True)
        draft.write_text(text)
        return draft

    def _activate(self, draft: Path, tmp_path: Path, *extra: str) -> int:
        return main(["activate", str(draft), "--active-schema", str(tmp_path / "protocol.ksy"),
                     "--generated-dir", str(tmp_path / "generated"), *extra])

    def test_first_activation_generates_the_parser(
        self, tmp_path: Path, capsys: pytest.CaptureFixture[str]
    ) -> None:
        assert self._activate(self._draft(tmp_path), tmp_path) == EXIT_OK
        assert (tmp_path / "protocol.ksy").read_text() == VALID_KSY
        assert (tmp_path / "generated" / "sample.py").exists()
        out = capsys.readouterr().out
        assert f"sirr protocol add {tmp_path / 'protocol.ksy'}" in out

    def test_existing_active_schema_needs_replace_and_is_backed_up(
        self, tmp_path: Path, capsys: pytest.CaptureFixture[str]
    ) -> None:
        active = tmp_path / "protocol.ksy"
        active.write_text(OTHER_KSY)
        draft = self._draft(tmp_path)

        assert self._activate(draft, tmp_path) == EXIT_FAILED
        assert "use --replace" in capsys.readouterr().err
        assert active.read_text() == OTHER_KSY

        assert self._activate(draft, tmp_path, "--replace") == EXIT_OK
        assert active.read_text() == VALID_KSY
        (backup,) = (tmp_path / "backups").iterdir()
        assert backup.name.startswith("protocol-") and backup.read_text() == OTHER_KSY
        assert f"Backed up {active} to {backup}" in capsys.readouterr().out

    def test_repeated_backups_do_not_overwrite_each_other(self, tmp_path: Path) -> None:
        active = tmp_path / "protocol.ksy"
        for content in (OTHER_KSY, VALID_KSY.replace("u2", "u1"), OTHER_KSY.replace("u4", "u8")):
            active.write_text(content)
            assert self._activate(self._draft(tmp_path), tmp_path, "--replace") == EXIT_OK
        assert len(list((tmp_path / "backups").iterdir())) == 3

    def test_identical_schema_is_accepted(self, tmp_path: Path) -> None:
        (tmp_path / "protocol.ksy").write_text(VALID_KSY)
        assert self._activate(self._draft(tmp_path), tmp_path) == EXIT_OK
        assert not (tmp_path / "backups").exists()

    def test_draft_with_todo_markers_is_refused(
        self, tmp_path: Path, capsys: pytest.CaptureFixture[str]
    ) -> None:
        draft = self._draft(tmp_path, VALID_KSY + f"  # {TODO_MARKER}: line 3: x\n")
        assert self._activate(draft, tmp_path) == EXIT_FAILED
        assert f"1 {TODO_MARKER} marker(s)" in capsys.readouterr().err
        assert not (tmp_path / "protocol.ksy").exists()

    def test_draft_rejected_by_the_compiler_is_refused(
        self, tmp_path: Path, capsys: pytest.CaptureFixture[str]
    ) -> None:
        active = tmp_path / "protocol.ksy"
        active.write_text(OTHER_KSY)
        draft = self._draft(tmp_path, VALID_KSY.replace("type: u2", "type: no_such_type"))
        assert self._activate(draft, tmp_path, "--replace") == EXIT_FAILED
        assert "the Kaitai compiler rejected" in capsys.readouterr().err
        assert active.read_text() == OTHER_KSY
        assert not (tmp_path / "backups").exists()
        assert not (tmp_path / "generated").exists()

    def test_draft_that_is_the_active_schema_is_refused(self, tmp_path: Path) -> None:
        active = tmp_path / "protocol.ksy"
        active.write_text(VALID_KSY)
        assert self._activate(active, tmp_path) == EXIT_FAILED

    def test_missing_compiler_is_refused(self, tmp_path: Path) -> None:
        code = self._activate(self._draft(tmp_path), tmp_path, "--compiler", "no-such-compiler")
        assert code == EXIT_FAILED
        assert not (tmp_path / "protocol.ksy").exists()

    def test_named_schemas_live_side_by_side(
        self, tmp_path: Path, capsys: pytest.CaptureFixture[str]
    ) -> None:
        default = tmp_path / "protocol.ksy"
        default.write_text(OTHER_KSY)
        draft = self._draft(tmp_path)
        assert self._activate(draft, tmp_path, "--name", "b") == EXIT_OK
        assert (tmp_path / "b.ksy").read_text() == VALID_KSY
        assert default.read_text() == OTHER_KSY  # the other protocols are not touched
        module = tmp_path / "generated" / "b" / "sample.py"
        assert module.exists() and not (tmp_path / "generated" / "sample.py").exists()
        assert f"sirr protocol add {tmp_path / 'b.ksy'}" in capsys.readouterr().out

        # A second name with the same meta id gets its own parser.
        assert self._activate(draft, tmp_path, "--name", "c") == EXIT_OK
        assert (tmp_path / "generated" / "c" / "sample.py").exists() and module.exists()

        # Replacing a named schema needs --replace and backs it up like the default one.
        changed = self._draft(tmp_path, VALID_KSY.replace("u2", "u1"))
        assert self._activate(changed, tmp_path, "--name", "b") == EXIT_FAILED
        assert "use --replace" in capsys.readouterr().err
        assert self._activate(changed, tmp_path, "--name", "b", "--replace") == EXIT_OK
        (backup,) = (tmp_path / "backups").iterdir()
        assert backup.name.startswith("b-") and backup.read_text() == VALID_KSY

    @pytest.mark.parametrize("name", ["../x", "a/b", "a.b", "", "_x", "protocol"])
    def test_invalid_names_are_refused(
        self, name: str, tmp_path: Path, capsys: pytest.CaptureFixture[str]
    ) -> None:
        assert self._activate(self._draft(tmp_path), tmp_path, "--name", name) == EXIT_FAILED
        assert "--name" in capsys.readouterr().err
        assert list(tmp_path.glob("*.ksy")) == [] and not (tmp_path / "generated").exists()

    def test_converted_draft_end_to_end(self, pattern: Path, tmp_path: Path) -> None:
        out = tmp_path / "drafts"
        assert _convert(pattern, out) == EXIT_OK
        assert self._activate(out / "telemetry_message.ksy", tmp_path) == EXIT_OK
        assert (tmp_path / "generated" / "telemetry_message.py").exists()


def test_python_dash_m_entry_point() -> None:
    result = subprocess.run(
        [sys.executable, "-m", "hexpat2ksy", "--help"],
        capture_output=True, text=True, env=subprocess_env(), check=False,
    )
    assert result.returncode == 0
    assert "convert" in result.stdout and "activate" in result.stdout


def test_monitor_runtime_does_not_import_the_converter() -> None:
    code = "import sys, sirr.cli; print('hexpat2ksy' in sys.modules)"
    result = subprocess.run(
        [sys.executable, "-c", code], capture_output=True, text=True, env=subprocess_env(),
        check=True,
    )
    assert result.stdout.strip() == "False"


@pytest.mark.skipif(sys.platform == "win32", reason="Windows finds executables by extension")
def test_compiler_is_found_next_to_the_interpreter(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from hexpat2ksy.compiler import find_compiler

    interpreter_dir = tmp_path / "venv" / "bin"
    interpreter_dir.mkdir(parents=True)
    tool = interpreter_dir / "fake-ksc"
    tool.write_text("#!/bin/sh\n")
    tool.chmod(0o755)
    monkeypatch.setenv("PATH", str(tmp_path / "empty"))
    monkeypatch.setattr(sys, "executable", str(interpreter_dir / "python"))
    assert find_compiler("fake-ksc") == str(tool)
    assert find_compiler("missing-ksc") is None
