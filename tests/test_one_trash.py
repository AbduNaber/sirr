"""D-39: one trash. The terminal's r and "no" after q move a session into the
data folder's ``.trash`` as ``sirr session delete`` does; the disk limit of a run empties its
sessions there first, then those in an old ``recordings/<run>/.trash``, then recorded ones."""

from __future__ import annotations

import io
import json
import urllib.request
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from rich.console import Console

from conftest import make_snapshot
from sirr.cli.run import _report_sessions, create_presenter, trash_session
from sirr.protocols.library import DataFolder, LibraryError
from sirr.recording import SessionWriter
from sirr.recording.session import ConfigDirectoryLock, data_trash_sessions
from sirr.report import queries
from sirr.report.server import ReportServer
from sirr.run.runspec import RunSpec
from sirr.ui import TerminalMonitor
from sirr.ui.keys import Key

RUN = "demo@5001"
NOW = datetime(2026, 11, 28, 12, 0, 0, tzinfo=timezone.utc)


class Frozen(datetime):
    @classmethod
    def now(cls, tz: Any = None) -> Frozen:  # type: ignore[override]
        return cls(2026, 11, 28, 10, 15, 0)


def _session(folder: Path, size: int = 400, end: bool = True) -> Path:
    """A session folder of ``size`` bytes that ended (or not)."""
    folder.mkdir(parents=True)
    description = json.dumps({"format_version": 2, "start": "2026-11-24T14:58:00+00:00",
                              "end": "2026-11-24T15:10:00+00:00" if end else None,
                              "counters": {"recorded": 3}}).encode()
    (folder / "session.json").write_bytes(description)
    (folder / "0001.raw").write_bytes(b"x" * max(0, size - len(description)))
    return folder


def _in_data_trash(data: DataFolder, entry: str, run: str, session: str, size: int = 400) -> Path:
    return _session(data.root / ".trash" / entry / "recordings" / run / session, size)


@pytest.fixture
def data(tmp_path: Path) -> DataFolder:
    folder = DataFolder(tmp_path / "SIRR-Data")
    folder.recordings.mkdir(parents=True)
    return folder


def _trash(data: DataFolder) -> list[str]:
    trash = data.root / ".trash"
    return sorted(path.name for path in trash.iterdir()) if trash.is_dir() else []


# r and "no" after q --------------------------------------------------------------------------


def test_r_moves_the_ended_session_while_the_run_holds_its_lock(data: DataFolder,
                                                                monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("sirr.protocols.library.datetime", Frozen)
    ended = _session(data.recordings / RUN / "20261124-145800")
    writer = SessionWriter(data.recordings / RUN, 10**6, 10, clock=lambda: NOW)
    writer.start()  # holds the run folder's lock; its session is the latest, as after the switch of r
    try:
        target = trash_session(data, ended)
        assert target == data.root / ".trash" / f"20261128-101500-{RUN}-20261124-145800"
        assert (target / "recordings" / RUN / "20261124-145800" / "session.json").is_file()
        assert not ended.exists()
        current = writer.session_directory
        assert current is not None
        with pytest.raises(LibraryError, match="is recorded now"):  # the session recorded now stays
            trash_session(data, current)
        assert current.is_dir()
    finally:
        writer.stop(timeout=60)


def test_r_in_the_terminal_goes_to_the_data_trash(data: DataFolder, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("sirr.protocols.library.datetime", Frozen)
    ended = _session(data.recordings / RUN / "20261124-145800")
    _session(data.recordings / RUN / "20261124-151200", end=False)  # the next one, made by the switch
    monitor = TerminalMonitor("0.0.0.0:5001", 16,
                              console=Console(file=io.StringIO(), width=160, height=40, color_system=None),
                              switch_session=lambda: ended,
                              trash_session=lambda session: trash_session(data, session))
    monitor._snapshots = [make_snapshot(received_count=3)]  # noqa: SLF001
    monitor.handle_key(Key.RESET_SESSION)
    monitor.handle_key(Key.YES)
    assert _trash(data) == [f"20261128-101500-{RUN}-20261124-145800"]
    assert not (data.recordings / RUN / ".trash").exists()
    assert monitor._tree.notice == (  # noqa: SLF001
        f"Discarded: moved to the trash, {data.root / '.trash'} (removed first when the disk limit is reached)")


def test_the_presenter_gets_the_data_folders_trash(data: DataFolder, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("sys.stdin.isatty", lambda: True)
    monkeypatch.setattr("sys.stdout.isatty", lambda: True)
    monkeypatch.setattr("sirr.protocols.library.datetime", Frozen)
    ended = _session(data.recordings / RUN / "20261124-145800")
    run = SimpleNamespace(bare=False, bind_ip="0.0.0.0", port=5001,
                          settings=SimpleNamespace(array_collapse_threshold=16))
    presenter = create_presenter(run, SimpleNamespace(switch_session=lambda: ended), data)  # type: ignore[arg-type]
    assert isinstance(presenter, TerminalMonitor)
    presenter.handle_key(Key.RESET_SESSION)
    presenter.handle_key(Key.YES)
    assert _trash(data) == [f"20261128-101500-{RUN}-20261124-145800"]


def _app(name: str, session: Path) -> Any:
    return SimpleNamespace(config=SimpleNamespace(name=name),
                           writer=SimpleNamespace(session_directory=session, session_removed=False))


def test_no_after_q_moves_the_sessions_to_the_data_trash(data: DataFolder, monkeypatch: pytest.MonkeyPatch,
                                                         capsys: pytest.CaptureFixture[str]) -> None:
    monkeypatch.setattr("sirr.protocols.library.datetime", Frozen)
    first = _session(data.recordings / RUN / "20261124-145800")
    second = _session(data.recordings / "demo@5002" / "20261124-145800")
    questions: list[str] = []
    monkeypatch.setattr("builtins.input", lambda question: questions.append(question) or "n")
    _report_sessions(data, [_app(RUN, first), _app("demo@5002", second)], ask=True)
    assert questions == ["Keep these 2 sessions (demo@5001: 3 messages, demo@5002: 3 messages; 12 min)? "
                         "n moves them to the trash [Y/n] "]
    assert _trash(data) == [f"20261128-101500-{RUN}-20261124-145800", "20261128-101500-demo@5002-20261124-145800"]
    out = capsys.readouterr().out
    target = data.root / ".trash" / f"20261128-101500-{RUN}-20261124-145800"
    assert (f"{RUN}: moved to the trash, {target} (removed first when the disk limit is reached; "
            f"to keep it, move the folder 20261124-145800 in it back into {data.recordings / RUN})") in out
    assert not first.exists() and not second.exists()
    assert not (data.recordings / RUN / ".trash").exists()


def test_the_question_after_q_names_the_trash(data: DataFolder, monkeypatch: pytest.MonkeyPatch) -> None:
    session = _session(data.recordings / RUN / "20261124-145800")
    questions: list[str] = []
    monkeypatch.setattr("builtins.input", lambda question: questions.append(question) or "")
    _report_sessions(data, [_app(RUN, session)], ask=True)
    assert questions == ["Keep this session (3 messages, 12 min)? n moves it to the trash [Y/n] "]
    assert session.is_dir() and _trash(data) == []


def test_no_after_q_while_another_run_starts_keeps_the_session(data: DataFolder, monkeypatch: pytest.MonkeyPatch,
                                                               capsys: pytest.CaptureFixture[str]) -> None:
    # A run that took the lock but has not made its session yet: the session is the latest
    # of a folder whose lock is held, so it is refused as session delete refuses it.
    session = _session(data.recordings / RUN / "20261124-145800")
    lock = ConfigDirectoryLock(session.parent)
    lock.acquire("demo@5001, process 4242")
    monkeypatch.setattr("builtins.input", lambda question: "n")
    try:
        _report_sessions(data, [_app(RUN, session)], ask=True)
    finally:
        lock.release()
    assert session.is_dir() and _trash(data) == []
    assert "demo@5001: not moved to the trash: demo@5001/20261124-145800 is recorded now" in capsys.readouterr().err


def test_a_name_taken_in_the_same_second_gets_a_number(data: DataFolder, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("sirr.protocols.library.datetime", Frozen)
    _session(data.recordings / RUN / "20261124-151200", end=False)  # the latest, not trashed
    for _ in range(3):  # trashed, moved back, trashed again in the same second
        trash_session(data, _session(data.recordings / RUN / "20261124-145800"))
    assert _trash(data) == [f"20261128-101500-{RUN}-20261124-145800", f"20261128-101500-{RUN}-20261124-145800-2",
                            f"20261128-101500-{RUN}-20261124-145800-3"]


# The disk limit -------------------------------------------------------------------------------


def test_the_sessions_of_a_run_in_the_data_trash(data: DataFolder) -> None:
    trash = data.root / ".trash"
    assert data_trash_sessions(trash, RUN) == []  # no trash yet
    later = _in_data_trash(data, f"20261128-090000-{RUN}-20261103-080000", RUN, "20261103-080000")
    earlier = _in_data_trash(data, f"20261128-100000-{RUN}-20261102-080000", RUN, "20261102-080000")
    again = _in_data_trash(data, f"20261128-100000-{RUN}-20261102-080000-2", RUN, "20261102-080000-2")
    _in_data_trash(data, "20261128-090000-demo@5002-20261101-080000", "demo@5002", "20261101-080000")
    (trash / "20261128-090000-demo" / "protocols" / "demo").mkdir(parents=True)  # protocol delete
    (trash / "20261128-090000-migrate" / "configs").mkdir(parents=True)  # sirr migrate
    (trash / f"20261128-090000-{RUN}-notes").mkdir()  # named like the run, but no recordings/<run>
    (trash / "notes.txt").write_text("not a folder")
    assert data_trash_sessions(trash, RUN) == [earlier, again, later]  # in session order
    assert data_trash_sessions(trash, "demo@5002") == [trash / "20261128-090000-demo@5002-20261101-080000"
                                                       / "recordings" / "demo@5002" / "20261101-080000"]
    assert data_trash_sessions(trash, "demo") == []  # a protocol's entry holds no session


def _writer(data: DataFolder, total: int, errors: list[Exception] | None = None,
            removed: list[Path] | None = None) -> SessionWriter:
    return SessionWriter(data.recordings / RUN, 300, 100, max_total_bytes=total, data_trash=data.root / ".trash",
                         clock=lambda: NOW, on_removed=(removed if removed is not None else []).append,
                         on_error=lambda error, lost: (errors if errors is not None else []).append(error))


def test_the_disk_limit_empties_the_data_trash_of_its_run_first(data: DataFolder) -> None:
    trash = data.root / ".trash"
    recorded = _session(data.recordings / RUN / "20261101-080000")
    old_trash = _session(data.recordings / RUN / ".trash" / "20261101-090000")  # of an older version
    newer = _in_data_trash(data, f"20261128-090000-{RUN}-20261103-080000", RUN, "20261103-080000")
    older = _in_data_trash(data, f"20261128-100000-{RUN}-20261102-080000", RUN, "20261102-080000")
    other_run = _in_data_trash(data, "20261128-090000-demo@5002-20261101-080000", "demo@5002", "20261101-080000",
                               size=5000)
    protocol = trash / "20261128-090000-demo" / "protocols" / "demo" / "demo.ksy"
    protocol.parent.mkdir(parents=True)
    protocol.write_bytes(b"p" * 5000)
    removed: list[Path] = []
    errors: list[Exception] = []
    # 1050 - 300 reserved for the current group: 750 for the rest, so three of the four go.
    writer = _writer(data, 1050, errors, removed)
    writer.start()
    assert writer.stop(timeout=60)
    assert errors == []
    assert removed == [older, newer, old_trash]
    assert recorded.is_dir()
    # a trashed session goes with its <time>-<run>-<session> folder
    assert sorted(path.name for path in trash.iterdir()) == ["20261128-090000-demo",
                                                             "20261128-090000-demo@5002-20261101-080000"]
    assert other_run.is_dir() and protocol.is_file()


def test_the_sessions_in_the_data_trash_count_toward_the_limit(data: DataFolder) -> None:
    recorded = _session(data.recordings / RUN / "20261101-080000")
    trashed = _in_data_trash(data, f"20261128-090000-{RUN}-20261102-080000", RUN, "20261102-080000")
    removed: list[Path] = []
    writer = _writer(data, 1000, removed=removed)  # 700 for the rest: 800 is too much
    writer.start()
    assert writer.stop(timeout=60)
    assert removed == [trashed] and recorded.is_dir()


def test_what_else_is_in_the_trash_entry_stays(data: DataFolder) -> None:
    trashed = _in_data_trash(data, f"20261128-090000-{RUN}-20261102-080000", RUN, "20261102-080000")
    note = trashed.parent.parent.parent / "note.txt"  # put there by the user
    note.write_text("keep")
    removed: list[Path] = []
    writer = _writer(data, 400, removed=removed)
    writer.start()
    assert writer.stop(timeout=60)
    assert removed == [trashed] and not trashed.parent.exists() and note.is_file()


def test_an_unreadable_data_trash_does_not_stop_the_limit(data: DataFolder) -> None:
    (data.root / ".trash").write_text("a file where the trash goes")
    recorded = _session(data.recordings / RUN / "20261101-080000")
    removed: list[Path] = []
    writer = _writer(data, 400, removed=removed)
    writer.start()
    assert writer.stop(timeout=60)
    assert removed == [recorded]


def test_the_run_passes_the_data_folders_trash_to_the_writer(data: DataFolder) -> None:
    from sirr.run.runspec import Settings

    run = RunSpec(RUN, 5001, "0.0.0.0", Settings(), data.recordings / RUN, "sirr run demo --port 5001")
    assert run.data_trash == data.root / ".trash"
    assert run.unmatched(5001).data_trash == data.root / ".trash"


# The readers do not list trashed sessions -------------------------------------------------------


def test_the_report_server_does_not_list_trashed_sessions(data: DataFolder) -> None:
    kept = _session(data.recordings / RUN / "20261124-151200")
    _session(data.recordings / RUN / ".trash" / "20261124-140000")
    _in_data_trash(data, f"20261128-090000-{RUN}-20261124-145800", RUN, "20261124-145800")
    _in_data_trash(data, "20261128-090000-demo@5002-20261124-145800", "demo@5002", "20261124-145800")
    report = ReportServer(data.recordings)
    report.start()
    try:
        def get(**query: str) -> Any:
            url = f"http://127.0.0.1:{report.port}/api/list?token={report.token}"
            url += "".join(f"&{key}={urllib.request.quote(value)}" for key, value in query.items())
            with urllib.request.urlopen(url, timeout=30) as response:
                return json.loads(response.read())

        root = get(path="")
        assert [config["name"] for config in root["configs"]] == [RUN]  # Recent and the run list
        assert root["configs"][0]["sessions"] == 1
        assert [row["name"] for row in get(path=RUN)["sessions"]] == [kept.name]
    finally:
        report.stop()
