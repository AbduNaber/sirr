"""Files that another SIRR process reads or writes at the same time, on Windows (sirr.winfiles).

Windows refuses for a moment to open a file that another process replaces or removes, and
to replace, remove or rename a file (or a folder with a file) that another process has
open: ``PermissionError``. These tests make the Windows flag true on any platform and
refuse the open, replace, remove or rename once or twice (or always), then check that
each place tries again, never loses data, and, with the flag false, raises at once as
before.
"""

from __future__ import annotations

import json
import os
import shutil
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest

from conftest import make_run
from sirr import winfiles
from sirr.protocols import add as add_module
from sirr.protocols.library import DataFolder, LibraryError, move_to_data_trash
from sirr.recording.changes import read_changes, rebuild_changes
from sirr.recording.reader import read_json
from sirr.recording.session import SESSION_FILE
from sirr.report.queries import list_sessions
from sirr.run import saved
from sirr.run.check_cache import keep, read_kept
from sirr.run.running import (
    prune,
    read_running,
    register,
    running_path,
    stop_path,
    take_request,
    unregister,
)
from sirr.run.shared import CheckResult


@pytest.fixture
def windows(monkeypatch: pytest.MonkeyPatch) -> None:
    """Act as on Windows, without pauses."""
    monkeypatch.setattr(winfiles, "WINDOWS", True)
    monkeypatch.setattr(winfiles, "PAUSE_SECONDS", 0.0)


class Refusals:
    """Refuse a call (``PermissionError``) for the paths whose name ends with ``suffix``,
    ``times`` times (``None``: always); counts the refusals."""

    def __init__(self, monkeypatch: pytest.MonkeyPatch) -> None:
        self.monkeypatch = monkeypatch
        self.refused = 0

    def patch(self, owner: Any, name: str, suffix: str, times: int | None, argument: int = 0) -> None:
        real = getattr(owner, name)
        left = [times]

        def refusing(*args: Any, **kwargs: Any) -> Any:
            path = str(args[argument])
            if path.endswith(suffix) and (left[0] is None or left[0] > 0):
                if left[0] is not None:
                    left[0] -= 1
                self.refused += 1
                raise PermissionError(13, "The process cannot access the file because it is being used "
                                          "by another process", path)
            return real(*args, **kwargs)

        self.monkeypatch.setattr(owner, name, refusing)


@pytest.fixture
def refuse(monkeypatch: pytest.MonkeyPatch) -> Refusals:
    return Refusals(monkeypatch)


# The helpers ---------------------------------------------------------------------------------


class TestHelpers:
    def test_a_refusal_is_tried_again_on_windows_only(self, windows: None, monkeypatch: pytest.MonkeyPatch,
                                                      tmp_path: Path) -> None:
        calls: list[int] = []

        def action() -> str:
            calls.append(1)
            if len(calls) < 3:
                raise PermissionError("in use")
            return "done"

        assert winfiles.retry(action) == "done" and len(calls) == 3
        calls.clear()

        def always() -> None:
            calls.append(1)
            raise PermissionError("in use")

        with pytest.raises(PermissionError):
            winfiles.retry(always, attempts=3)
        assert len(calls) == 3
        calls.clear()
        monkeypatch.setattr(winfiles, "WINDOWS", False)
        with pytest.raises(PermissionError):
            winfiles.retry(action)
        assert len(calls) == 1  # elsewhere at once, as before

    def test_other_errors_are_not_tried_again(self, windows: None) -> None:
        calls: list[int] = []

        def action() -> None:
            calls.append(1)
            raise FileNotFoundError("gone")

        with pytest.raises(FileNotFoundError):
            winfiles.retry(action)
        assert calls == [1]

    def test_a_folder_move_that_stays_refused_leaves_the_folder_whole(
            self, windows: None, refuse: Refusals, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        source = tmp_path / "session"
        source.mkdir()
        (source / "0001.raw").write_bytes(b"frames")
        (source / SESSION_FILE).write_text("{}", encoding="utf-8")
        copied: list[Any] = []
        monkeypatch.setattr(shutil, "copytree", lambda *args, **kwargs: copied.append(args))
        refuse.patch(os, "rename", "session", None)
        with pytest.raises(PermissionError):
            winfiles.move(source, tmp_path / "trash" / "session")
        # Never copied then removed file by file (which stops at the open file).
        assert copied == [] and sorted(path.name for path in source.iterdir()) == ["0001.raw", SESSION_FILE]
        assert refuse.refused == winfiles.MOVE_ATTEMPTS

    def test_a_tree_that_stays_is_removed_again_then_reported(self, windows: None, tmp_path: Path,
                                                              monkeypatch: pytest.MonkeyPatch) -> None:
        folder = tmp_path / "parser"
        folder.mkdir()
        (folder / "meter.py").write_text("x", encoding="utf-8")
        real = shutil.rmtree
        tries: list[int] = []

        def rmtree(path: Any, ignore_errors: bool = False) -> None:
            tries.append(1)
            if len(tries) >= 3:
                real(path, ignore_errors=ignore_errors)

        monkeypatch.setattr(winfiles.shutil, "rmtree", rmtree)
        winfiles.remove_tree(folder)
        assert not folder.exists() and len(tries) == 3
        folder.mkdir()
        monkeypatch.setattr(winfiles.shutil, "rmtree", lambda path, ignore_errors=False: None)
        with pytest.raises(PermissionError):
            winfiles.remove_tree(folder)


# Running files (sirr run, sirr status, /api/running) ------------------------------------------


class TestRunningFiles:
    def test_register_waits_for_a_virus_scanner(self, windows: None, refuse: Refusals,
                                                 prepared: DataFolder) -> None:
        # A run that could not put its running file in place would not start.
        run = make_run(prepared, "demo", 5005)
        refuse.patch(os, "replace", "demo@5005.json", winfiles.WRITE_ATTEMPTS - 1, argument=1)
        path = register(prepared, run)
        assert [r.name for r in read_running(prepared)] == ["demo@5005"] and path.exists()

    def test_register_replaces_atomically_while_a_reader_holds_the_file(
            self, windows: None, refuse: Refusals, prepared: DataFolder) -> None:
        run = make_run(prepared, "demo", 5005)
        register(prepared, run)
        refuse.patch(os, "replace", "demo@5005.json", 2, argument=1)
        path = register(prepared, run)  # a stale file of the same name, held open by a reader
        assert refuse.refused == 2 and json.loads(path.read_text(encoding="utf-8"))["port"] == 5005
        assert sorted(entry.name for entry in path.parent.iterdir()) == ["demo@5005.json"]  # no temporary file

    def test_a_running_file_being_replaced_is_read_again(self, windows: None, refuse: Refusals,
                                                         prepared: DataFolder) -> None:
        register(prepared, make_run(prepared, "demo", 5005))
        refuse.patch(Path, "read_text", "demo@5005.json", 2)
        (found,) = read_running(prepared)  # not left out for a poll (a flicker in Monitor)
        assert found.name == "demo@5005" and refuse.refused == 2

    def test_unregister_tries_again_and_never_fails_at_the_end_of_a_run(
            self, windows: None, refuse: Refusals, prepared: DataFolder) -> None:
        run = make_run(prepared, "demo", 5005)
        register(prepared, run)
        stop_path(prepared, run.name).write_text("now", encoding="utf-8")
        refuse.patch(Path, "unlink", "demo@5005.json", 2)
        unregister(prepared, run.name)
        assert not running_path(prepared, run.name).exists() and not stop_path(prepared, run.name).exists()
        # A refusal that lasts: the file stays for the next prune, the run ends without an error.
        register(prepared, run)
        refuse.patch(Path, "unlink", "demo@5005.json", None)
        unregister(prepared, run.name)
        assert running_path(prepared, run.name).exists()

    def test_prune_of_a_dead_run_held_open_by_another_reader_does_not_fail(
            self, windows: None, refuse: Refusals, prepared: DataFolder) -> None:
        register(prepared, make_run(prepared, "demo", 5005), pid=2 ** 22 + 7)  # no such process
        refuse.patch(Path, "unlink", "demo@5005.json", None)
        alive, dead = prune(prepared)  # /api/running answers; the next prune removes it
        assert alive == [] and [run.name for run in dead] == ["demo@5005"]

    def test_unregister_raises_elsewhere_as_before(self, refuse: Refusals, prepared: DataFolder,
                                                   monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setattr(winfiles, "WINDOWS", False)  # "elsewhere" on Windows too
        run = make_run(prepared, "demo", 5005)
        register(prepared, run)
        refuse.patch(Path, "unlink", "demo@5005.json", 1)
        with pytest.raises(PermissionError):
            unregister(prepared, run.name)

    def test_a_session_request_is_taken_while_the_command_looks_at_it(
            self, windows: None, refuse: Refusals, tmp_path: Path) -> None:
        request = tmp_path / "demo@5005.abc.session"
        request.write_text("{}", encoding="utf-8")
        refuse.patch(Path, "unlink", ".session", 2)
        assert take_request(request) and not request.exists()
        assert not take_request(request)  # gone: withdrawn


# Saved runs and sends (sirr saved, /api/saved, /api/running) ----------------------------------


class TestSavedFiles:
    def test_lines_are_read_again_while_the_file_is_replaced(self, windows: None, refuse: Refusals,
                                                             prepared: DataFolder) -> None:
        saved.add_line(prepared, "lab", "run", ["demo", "--port", "5005"])
        refuse.patch(Path, "read_text", "lab.run", 4)
        assert saved.list_saved(prepared) == [("lab", "run", 1)]
        assert saved.read_lines(prepared, "lab", "run") == [(1, ["demo", "--port", "5005"])]
        assert refuse.refused == 4

    def test_a_file_being_removed_is_left_out_of_the_list(self, windows: None, refuse: Refusals,
                                                         prepared: DataFolder,
                                                         monkeypatch: pytest.MonkeyPatch) -> None:
        saved.add_line(prepared, "lab", "run", ["demo", "--port", "5005"])
        saved.add_line(prepared, "other", "send", ["demo", "--port", "5005"])
        refuse.patch(Path, "read_text", "lab.run", None)
        assert saved.list_saved(prepared) == [("other", "send", 1)]  # not an error of /api/running
        monkeypatch.setattr(winfiles, "WINDOWS", False)
        with pytest.raises(PermissionError):
            saved.list_saved(prepared)  # elsewhere a refusal lasts: an error, as before

    def test_removing_a_line_replaces_the_file_atomically(self, windows: None, refuse: Refusals,
                                                          prepared: DataFolder,
                                                          monkeypatch: pytest.MonkeyPatch) -> None:
        for port in (5005, 5006, 5007):
            saved.add_line(prepared, "lab", "run", ["demo", "--port", str(port)])
        path = prepared.saved / "lab.run"
        seen: list[str] = []
        real = os.replace

        def replace(source: Any, target: Any) -> None:
            seen.append(Path(target).read_text(encoding="utf-8"))  # what a reader sees meanwhile
            real(source, target)

        monkeypatch.setattr(os, "replace", replace)
        refuse.patch(os, "replace", "lab.run", 2, argument=1)
        assert saved.remove(prepared, "lab", 2).startswith("Removed line 2")
        assert path.read_text(encoding="utf-8") == "demo --port 5005\ndemo --port 5007\n"
        assert seen == ["demo --port 5005\ndemo --port 5006\ndemo --port 5007\n"]  # never empty or a part
        assert refuse.refused == 2 and sorted(p.name for p in prepared.saved.iterdir()) == ["lab.run"]

    def test_removing_the_file_tries_again(self, windows: None, refuse: Refusals, prepared: DataFolder) -> None:
        saved.add_line(prepared, "lab", "run", ["demo", "--port", "5005"])
        refuse.patch(Path, "unlink", "lab.run", 2)
        assert saved.remove(prepared, "lab", None) == "Removed saved/lab.run"
        assert not (prepared.saved / "lab.run").exists()


# The kept results of the check before start -------------------------------------------------


class TestCheckCache:
    def test_a_kept_result_is_written_and_read_while_another_run_has_it(
            self, windows: None, refuse: Refusals, tmp_path: Path) -> None:
        folder, key = tmp_path / "checks", "c" * 64
        assert keep(folder, key, CheckResult(None, (), (1, 2)))
        refuse.patch(os, "replace", f"{key}.json", 2, argument=1)
        assert keep(folder, key, CheckResult(None, ("again",), (1, 2)))
        refuse.patch(Path, "read_text", f"{key}.json", 2)
        assert read_kept(folder, key, 2) == CheckResult(None, ("again",), (1, 2))  # not a miss
        assert refuse.refused == 4

    def test_a_new_result_is_kept_while_a_virus_scanner_holds_it(
            self, windows: None, refuse: Refusals, tmp_path: Path) -> None:
        # A scanner opens a file just written and keeps it a while: more than the 5 tries of a
        # reader. Before, the result was not kept and the next start checked the port again.
        folder, key = tmp_path / "checks", "d" * 64
        refuse.patch(os, "replace", f"{key}.json", winfiles.WRITE_ATTEMPTS - 1, argument=1)
        assert keep(folder, key, CheckResult(None, (), (1, 2)))
        assert read_kept(folder, key, 2) == CheckResult(None, (), (1, 2))


# session.json (report server: sessions list, live views, unmatched counter) ---------------


class TestSessionFile:
    def test_session_json_being_replaced_is_read_again(self, windows: None, refuse: Refusals,
                                                       tmp_path: Path) -> None:
        run = tmp_path / "recordings" / "demo@5005"
        session = run / "20261124-145800"
        session.mkdir(parents=True)
        info = {"start": "2026-11-24T14:58:00+01:00", "end": None, "counters": {"received": 4}}
        (session / SESSION_FILE).write_text(json.dumps(info), encoding="utf-8")
        refuse.patch(Path, "read_text", SESSION_FILE, 2)
        assert read_json(session / SESSION_FILE) == info
        refuse.patch(Path, "read_text", SESSION_FILE, 2)
        (row,) = list_sessions(run)
        assert row["info"] == info  # not a row without its start and counters for a second
        assert refuse.refused == 4

    def test_a_refusal_that_lasts_is_not_readable_now(self, windows: None, refuse: Refusals,
                                                      tmp_path: Path) -> None:
        path = tmp_path / SESSION_FILE
        path.write_text("{}", encoding="utf-8")
        refuse.patch(Path, "read_text", SESSION_FILE, None)
        assert read_json(path) is None
        assert refuse.refused == winfiles.ATTEMPTS


# Change files (two viewer requests rebuild one at the same time) ---------------------------


class TestChangeFiles:
    def _rebuild(self, path: Path) -> None:
        rebuild_changes(path, 1, "hash", iter([(0, {"a": 1}), (1, {"a": 2})]))

    def test_a_change_file_is_replaced_and_read_while_the_other_request_has_it(
            self, windows: None, refuse: Refusals, tmp_path: Path) -> None:
        path = tmp_path / "0001.changes.jsonl"
        self._rebuild(path)
        refuse.patch(os, "replace", "0001.changes.jsonl", 2, argument=1)
        self._rebuild(path)
        refuse.patch(Path, "read_bytes", "0001.changes.jsonl", 2)
        found = read_changes(path)
        assert found is not None and found.covered == 2 and refuse.refused == 4
        assert sorted(p.name for p in tmp_path.iterdir()) == ["0001.changes.jsonl"]

    def test_a_change_file_that_stays_refused_is_made_again(self, windows: None, refuse: Refusals,
                                                             tmp_path: Path,
                                                             monkeypatch: pytest.MonkeyPatch) -> None:
        path = tmp_path / "0001.changes.jsonl"
        self._rebuild(path)
        refuse.patch(Path, "read_bytes", "0001.changes.jsonl", None)
        assert read_changes(path) is None  # not an error of the request: decoded again
        monkeypatch.setattr(winfiles, "WINDOWS", False)
        with pytest.raises(PermissionError):
            read_changes(path)


# The trash (sirr session delete, the terminal's r, /api/session-delete, protocol delete) -----


class TestTrash:
    def _session(self, data: DataFolder) -> Path:
        session = data.root / "recordings" / "demo@5005" / "20261124-145800"
        session.mkdir(parents=True)
        (session / "0001.raw").write_bytes(b"frames")
        (session / SESSION_FILE).write_text("{}", encoding="utf-8")
        return session

    def test_a_session_moves_once_the_reader_closes_its_file(self, windows: None, refuse: Refusals,
                                                             tmp_path: Path) -> None:
        data = DataFolder(tmp_path)
        session = self._session(data)
        refuse.patch(os, "rename", "20261124-145800", 3)
        target = move_to_data_trash(data, [session], "demo@5005-20261124-145800")
        moved = target / "recordings" / "demo@5005" / "20261124-145800"
        assert not session.exists() and (moved / "0001.raw").read_bytes() == b"frames"
        assert refuse.refused == 3

    def test_a_refusal_that_lasts_moves_nothing(self, windows: None, refuse: Refusals, tmp_path: Path) -> None:
        data = DataFolder(tmp_path)
        session = self._session(data)
        refuse.patch(os, "rename", "20261124-145800", None)
        with pytest.raises(PermissionError):  # control.session_delete says: cannot move ... to the trash
            move_to_data_trash(data, [session], "demo@5005-20261124-145800")
        assert sorted(p.name for p in session.iterdir()) == ["0001.raw", SESSION_FILE]
        trash = tmp_path / ".trash"
        assert not any(path.is_file() for path in trash.rglob("*"))  # no copy, no part of one

    def test_elsewhere_the_move_is_shutil_move_as_before(self, refuse: Refusals, tmp_path: Path,
                                                        monkeypatch: pytest.MonkeyPatch) -> None:
        data = DataFolder(tmp_path)
        session = self._session(data)
        moves: list[tuple[str, Path]] = []
        real: Callable[..., Any] = shutil.move
        monkeypatch.setattr(shutil, "move", lambda source, target: moves.append((source, target)) or real(source, target))
        monkeypatch.setattr(winfiles, "WINDOWS", False)  # "elsewhere" on Windows too
        move_to_data_trash(data, [session], "demo@5005-20261124-145800")
        assert [Path(source) for source, _ in moves] == [session] and not session.exists()


# A generated parser replaced by sirr protocol update ----------------------------------------


class TestParserFolder:
    def _parsers(self, tmp_path: Path) -> list[Path]:
        folders = [tmp_path / "parser", tmp_path / "parser-pos"]
        for folder in folders:
            folder.mkdir()
            (folder / "meter.py").write_text(folder.name, encoding="utf-8")
        return folders

    def test_old_parsers_go_aside_together(self, windows: None, tmp_path: Path) -> None:
        folders = self._parsers(tmp_path)
        place = tmp_path / "old"
        place.mkdir()
        add_module._set_aside(folders, place)
        assert not any(folder.exists() for folder in folders)
        assert sorted(p.name for p in place.iterdir()) == ["parser", "parser-pos"]
        add_module._set_aside(folders, place)  # none there: nothing to do

    def test_one_that_stays_open_puts_the_other_back_and_changes_nothing(
            self, windows: None, refuse: Refusals, tmp_path: Path) -> None:
        folders = self._parsers(tmp_path)
        place = tmp_path / "old"
        place.mkdir()
        refuse.patch(os, "rename", "parser-pos", None)  # the second: a file in it stays open
        with pytest.raises(LibraryError, match="parser-pos could not be replaced.*nothing was changed"):
            add_module._set_aside(folders, place)
        assert [(folder / "meter.py").read_text(encoding="utf-8") for folder in folders] == ["parser", "parser-pos"]
        assert list(place.iterdir()) == []

    def test_a_moment_of_refusal_is_waited_for(self, windows: None, refuse: Refusals, tmp_path: Path) -> None:
        folders = self._parsers(tmp_path)
        place = tmp_path / "old"
        place.mkdir()
        refuse.patch(os, "rename", "parser", 2)
        add_module._set_aside(folders, place)
        assert refuse.refused == 2 and not folders[0].exists()

    @pytest.mark.skipif(shutil.which("kaitai-struct-compiler") is None, reason="needs the Kaitai Struct compiler")
    def test_protocol_update_with_a_parser_open_changes_nothing(
            self, windows: None, refuse: Refusals, tmp_path: Path) -> None:
        # Before, the new schema was written (and the old one kept as a backup) and then the
        # removal of the open parser folder failed: a schema without its parser.
        from importlib import resources

        data = DataFolder(tmp_path / "SIRR-Data")
        data.ensure()
        source = tmp_path / "meter.ksy"
        source.write_text((resources.files("sirr") / "demo" / "demo_protocol.ksy").read_text(encoding="utf-8"),
                          encoding="utf-8")
        assert add_module.add_protocol(data, source, name="meter").ok
        folder = data.protocol_folder("meter")
        before = {path.relative_to(folder): path.read_bytes() for path in folder.rglob("*") if path.is_file()}
        source.write_text(source.read_text(encoding="utf-8") + "\n# a change\n", encoding="utf-8")
        refuse.patch(os, "rename", "parser-pos", None)
        with pytest.raises(LibraryError, match="nothing was changed"):
            add_module.add_protocol(data, source, name="meter", update=True)
        after = {path.relative_to(folder): path.read_bytes() for path in folder.rglob("*")
                 if path.is_file() and ".staging" not in path.parts}
        assert after == before
