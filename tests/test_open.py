"""``sirr open``: a folder of the data folder in the file manager (0.19, D-19)."""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

import pytest

from sirr.cli import EXIT_OK, EXIT_USAGE, main
from sirr.cli import folders


class Started:
    """What the test's fake ``subprocess.Popen`` was started with."""

    def __init__(self, monkeypatch: pytest.MonkeyPatch) -> None:
        self.commands: list[list[str]] = []
        monkeypatch.setattr(subprocess, "Popen", self._popen)

    def _popen(self, command: list[str], **_: object) -> object:
        self.commands.append(command)
        return object()


@pytest.mark.parametrize("folder", ["exports", "recordings", "protocols"])
def test_macos_opens_the_folder_in_finder(
    folder: str, data_folder: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr(sys, "platform", "darwin")
    started = Started(monkeypatch)
    assert main(["open", folder]) == EXIT_OK
    path = data_folder / folder
    assert path.is_dir()  # created when needed (exports/ before the first export)
    assert started.commands == [["open", str(path)]]
    assert capsys.readouterr().out.strip() == f"{folder}: {path} (opened in Finder)"


def test_windows_opens_the_folder_in_explorer(
    data_folder: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    opened: list[Path] = []
    monkeypatch.setattr(sys, "platform", "win32")
    monkeypatch.setattr(os, "startfile", opened.append, raising=False)
    started = Started(monkeypatch)
    assert main(["open", "recordings"]) == EXIT_OK
    assert opened == [data_folder / "recordings"] and started.commands == []
    assert "(opened in Explorer)" in capsys.readouterr().out


def test_linux_with_a_desktop_uses_xdg_open(
    data_folder: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr(sys, "platform", "linux")
    monkeypatch.setenv("DISPLAY", ":0")
    monkeypatch.setattr(folders.shutil, "which", lambda name: f"/usr/bin/{name}")
    started = Started(monkeypatch)
    assert main(["open", "protocols"]) == EXIT_OK
    assert started.commands == [["/usr/bin/xdg-open", str(data_folder / "protocols")]]
    assert "(opened in the file manager)" in capsys.readouterr().out


@pytest.mark.parametrize("missing", ["display", "xdg-open"])
def test_linux_without_a_desktop_prints_the_path(
    missing: str, data_folder: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr(sys, "platform", "linux")
    monkeypatch.delenv("DISPLAY", raising=False)
    monkeypatch.delenv("WAYLAND_DISPLAY", raising=False)
    if missing == "xdg-open":
        monkeypatch.setenv("WAYLAND_DISPLAY", "wayland-0")
        monkeypatch.setattr(folders.shutil, "which", lambda name: None)
    started = Started(monkeypatch)
    assert main(["open", "exports"]) == EXIT_OK
    assert started.commands == []
    assert capsys.readouterr().out.strip() == f"exports: {data_folder / 'exports'}"


def test_a_failing_opener_still_prints_the_path(
    data_folder: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr(sys, "platform", "darwin")

    def failing(*_: object, **__: object) -> object:
        raise OSError("no open")

    monkeypatch.setattr(subprocess, "Popen", failing)
    assert main(["open", "exports"]) == EXIT_OK
    assert capsys.readouterr().out.strip() == f"exports: {data_folder / 'exports'}"


def test_only_the_three_folders(capsys: pytest.CaptureFixture[str]) -> None:
    with pytest.raises(SystemExit) as exc_info:
        main(["open", "configs"])
    assert exc_info.value.code == EXIT_USAGE
    assert "invalid choice" in capsys.readouterr().err
    with pytest.raises(SystemExit):
        main(["open"])
