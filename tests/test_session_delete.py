"""``sirr session delete``, its control API action and the list of sessions
with their counts (D-38 point 10)."""

from __future__ import annotations

import json
import os
import urllib.error
import urllib.request
from datetime import datetime
from pathlib import Path
from typing import Any

import pytest

from sirr.cli import EXIT_CONFIG_ERROR, EXIT_OK, OVERVIEW, main
from sirr.protocols.library import DataFolder
from sirr.recording.session import ConfigDirectoryLock
from sirr.report import queries
from sirr.report.server import ReportServer

INFO = {"format_version": 2, "start": "2026-11-24T14:58:00+00:00", "end": "2026-11-24T15:10:00+00:00",
        "counters": {"recorded": 100000, "warned": 3, "errors": 0}}


def _session(data: DataFolder, run: str, name: str, end: bool = True, recorded: int = 100000) -> Path:
    folder = data.recordings / run / name
    folder.mkdir(parents=True)
    info = {**INFO, "start": f"{name[:4]}-{name[4:6]}-{name[6:8]}T{name[9:11]}:{name[11:13]}:{name[13:15]}+00:00",
            "end": INFO["end"] if end else None, "counters": {**INFO["counters"], "recorded": recorded}}
    (folder / "session.json").write_text(json.dumps(info), encoding="utf-8")
    (folder / "0001.raw").write_bytes(b"x" * 100)
    return folder


@pytest.fixture
def data(data_folder: Path) -> DataFolder:
    folder = DataFolder(data_folder)
    folder.recordings.mkdir(parents=True)
    return folder


def _trash(data: DataFolder) -> list[Path]:
    return sorted((data.root / ".trash").iterdir()) if (data.root / ".trash").is_dir() else []


class TestTheCommand:
    def test_it_moves_the_session_into_the_data_folders_trash(self, data: DataFolder,
                                                              capsys: pytest.CaptureFixture[str],
                                                              monkeypatch: pytest.MonkeyPatch) -> None:
        old = _session(data, "demo@5001", "20261124-145800")
        newer = _session(data, "demo@5001", "20261124-151200")
        capsys.readouterr()
        # without a terminal and without --yes nothing happens (as protocol delete)
        assert main(["session", "delete", "demo@5001/20261124-145800"]) == EXIT_CONFIG_ERROR
        out, err = capsys.readouterr()
        assert "nothing was deleted" in err and old.is_dir()
        assert "Session demo@5001/20261124-145800 (100,000 messages): it goes to the trash" in out
        # a question answered no, then yes
        monkeypatch.setattr("sys.stdin.isatty", lambda: True)
        monkeypatch.setattr("builtins.input", lambda prompt: "n")
        assert main(["session", "delete", str(old)]) == EXIT_OK
        assert "Nothing was deleted." in capsys.readouterr().out and old.is_dir()
        monkeypatch.setattr("builtins.input", lambda prompt: "y")
        assert main(["session", "delete", str(old)]) == EXIT_OK
        assert "Deleted: moved to" in capsys.readouterr().out
        assert not old.exists() and newer.is_dir()
        (trash,) = _trash(data)
        assert trash.name.endswith("-demo@5001-20261124-145800")
        assert (trash / "recordings" / "demo@5001" / "20261124-145800" / "session.json").is_file()
        assert (trash / "recordings" / "demo@5001" / "20261124-145800" / "0001.raw").is_file()
        # the readers do not see it any more
        assert [row["name"] for row in queries.list_sessions(data.recordings / "demo@5001")] == ["20261124-151200"]

    def test_a_name_taken_in_the_same_second_gets_a_number(self, data: DataFolder,
                                                           monkeypatch: pytest.MonkeyPatch) -> None:
        class Frozen(datetime):
            @classmethod
            def now(cls, tz: Any = None) -> Frozen:  # type: ignore[override]
                return cls(2026, 11, 28, 10, 15, 0)

        monkeypatch.setattr("sirr.protocols.library.datetime", Frozen)
        for _ in range(3):
            _session(data, "demo@5001", "20261124-145800")
            assert main(["session", "delete", "demo@5001/20261124-145800", "--yes"]) == EXIT_OK
        assert [path.name for path in _trash(data)] == [
            "20261128-101500-demo@5001-20261124-145800", "20261128-101500-demo@5001-20261124-145800-2",
            "20261128-101500-demo@5001-20261124-145800-3"]

    def test_a_session_recorded_now_is_refused(self, data: DataFolder, capsys: pytest.CaptureFixture[str]) -> None:
        older = _session(data, "demo@5001", "20261124-145800")
        latest = _session(data, "demo@5001", "20261124-151200", end=False)
        lock = ConfigDirectoryLock(latest.parent)
        lock.acquire("demo@5001, process 4242")  # what sirr run's writer holds while it records
        try:
            assert main(["session", "delete", "demo@5001/20261124-151200", "--yes"]) == EXIT_CONFIG_ERROR
            err = capsys.readouterr().err
            assert "demo@5001/20261124-151200 is recorded now (demo@5001, process 4242)" in err
            assert "sirr stop --port 5001" in err and latest.is_dir() and not _trash(data)
            # an earlier session of the same run can go while the run records
            assert main(["session", "delete", "demo@5001/20261124-145800", "--yes"]) == EXIT_OK
            assert not older.exists()
        finally:
            lock.release()
        # the run ended (the lock is free): a session that was not shut down properly can go
        assert main(["session", "delete", "demo@5001/20261124-151200", "--yes"]) == EXIT_OK
        assert not latest.exists() and len(_trash(data)) == 2

    @pytest.mark.parametrize("text", ["../demo@5001/20261124-145800", "demo@5001/../demo@5001/20261124-145800",
                                      "demo@5001", "demo@5001/notasession", "demo@5001/20261124-145800/0001.raw",
                                      "/etc", "..", "recordings/demo@5001/20261124-145800"])
    def test_what_is_not_a_session_folder_of_the_recordings_is_refused(
            self, data: DataFolder, text: str, capsys: pytest.CaptureFixture[str]) -> None:
        session = _session(data, "demo@5001", "20261124-145800")
        assert main(["session", "delete", text, "--yes"]) == EXIT_CONFIG_ERROR
        assert "sirr:" in capsys.readouterr().err and session.is_dir() and not _trash(data)

    def test_a_session_folder_outside_the_recordings_is_refused(self, data: DataFolder, tmp_path: Path,
                                                                capsys: pytest.CaptureFixture[str]) -> None:
        outside = tmp_path / "demo@5001" / "20261124-145800"
        outside.mkdir(parents=True)
        (outside / "session.json").write_text(json.dumps(INFO), encoding="utf-8")
        trashed = data.recordings / "demo@5001" / ".trash" / "20261124-145800"  # q, then n: not listed
        trashed.mkdir(parents=True)
        for path in (outside, trashed):
            assert main(["session", "delete", str(path), "--yes"]) == EXIT_CONFIG_ERROR
            assert "not a session folder of" in capsys.readouterr().err and path.is_dir()

    def test_a_protocol_name_chooses_only_in_a_terminal(self, data: DataFolder,
                                                        capsys: pytest.CaptureFixture[str]) -> None:
        session = _session(data, "demo@5001", "20261124-145800")
        assert main(["session", "delete", "demo", "--yes"]) == EXIT_CONFIG_ERROR
        assert "give the session to delete" in capsys.readouterr().err and session.is_dir()

    def test_the_help(self, capsys: pytest.CaptureFixture[str]) -> None:
        assert "  session delete SESSION  move a session to the trash" in OVERVIEW
        with pytest.raises(SystemExit):
            main(["session", "delete", "--help"])
        out = capsys.readouterr().out
        assert "usage: sirr session delete [-h] [--yes] SESSION" in out and "refused" in out and "--yes" in out


# The control API and the list -------------------------------------------------------------


@pytest.fixture
def server(data: DataFolder) -> Any:
    report = ReportServer(data.recordings)
    report.start()
    yield report
    report.stop()


def _get(report: ReportServer, name: str, **query: Any) -> Any:
    url = f"http://127.0.0.1:{report.port}/api/{name}?token={report.token}"
    url += "".join(f"&{key}={urllib.request.quote(str(value))}" for key, value in query.items())
    with urllib.request.urlopen(url, timeout=30) as response:
        return json.loads(response.read())


def _post(report: ReportServer, name: str, body: dict[str, Any]) -> Any:
    request = urllib.request.Request(f"http://127.0.0.1:{report.port}/api/{name}?token={report.token}",
                                     data=json.dumps(body).encode("utf-8"), method="POST",
                                     headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(request, timeout=30) as response:
        return json.loads(response.read())


def _refused(report: ReportServer, body: dict[str, Any]) -> tuple[int, str]:
    with pytest.raises(urllib.error.HTTPError) as error:
        _post(report, "session-delete", body)
    return error.value.code, error.value.read().decode("utf-8")


def test_the_control_action(server: ReportServer, data: DataFolder) -> None:
    session = _session(data, "demo@5001", "20261124-145800")
    latest = _session(data, "demo@5001", "20261124-151200", end=False)
    answer = _post(server, "session-delete", {"path": "demo@5001/20261124-145800"})
    assert answer["command"] == "sirr session delete demo@5001/20261124-145800 --yes"
    assert Path(answer["trash"]).is_dir() and answer["message"] == f"Deleted: moved to {answer['trash']}"
    assert not session.exists()
    assert [row["name"] for row in _get(server, "list", path="demo@5001")["sessions"]] == ["20261124-151200"]
    code, text = _refused(server, {"path": "demo@5001/20261124-145800"})
    assert code == 400 and "not a session folder" in text
    for bad in ("../x/20261124-145800", "demo@5001/..", "demo@5001", "demo@5001/20261124-151200/0001.raw",
                str(latest), "/etc/passwd", ""):
        code, text = _refused(server, {"path": bad})
        assert code == 400, bad
    code, text = _refused(server, {})
    assert code == 400
    lock = ConfigDirectoryLock(latest.parent)
    lock.acquire("demo@5001, process 4242")
    try:
        code, text = _refused(server, {"path": "demo@5001/20261124-151200"})
        assert code == 400 and "is recorded now (demo@5001, process 4242)" in text and latest.is_dir()
    finally:
        lock.release()
    assert len(_trash(data)) == 1


def test_the_list_has_the_counts_and_reads_an_ended_session_once(server: ReportServer, data: DataFolder) -> None:
    for hour in range(120):  # the measure: 120 sessions in one run folder
        _session(data, "demo@5001", f"202611{1 + hour // 24:02d}-{hour % 24:02d}0000", recorded=hour)
    _session(data, "demo@5001", "20261124-235900", end=False)
    rows = _get(server, "list", path="demo@5001")["sessions"]
    assert len(rows) == 121 and rows[0]["name"] == "20261124-235900" and rows[0]["info"]["end"] is None
    first = rows[1]
    assert first["info"]["start"] and first["info"]["end"] and first["info"]["counters"]["recorded"] == 119
    assert first["info"]["counters"]["warned"] == 3 and first["info"]["counters"]["errors"] == 0
    assert first["size"] > 0 and first["running"] is False
    kept = server.session_rows
    assert kept.read == 121
    again = _get(server, "list", path="demo@5001")["sessions"]
    assert again == rows and kept.read == 122  # only the session that did not end is read again
    # a session.json that changes (sirr run repaired it) is read again
    changed = data.recordings / "demo@5001" / "20261101-000000" / "session.json"
    info = json.loads(changed.read_text(encoding="utf-8"))
    info["counters"]["warned"] = 7
    changed.write_text(json.dumps(info) + " ", encoding="utf-8")
    rows = {row["name"]: row for row in _get(server, "list", path="demo@5001")["sessions"]}
    assert rows["20261101-000000"]["info"]["counters"]["warned"] == 7 and kept.read == 124


def test_only_the_latest_session_is_looked_at_for_running(data: DataFolder, monkeypatch: pytest.MonkeyPatch) -> None:
    for name in ("20261124-145800", "20261124-151200", "20261124-153000"):
        _session(data, "demo@5001", name, end=False)
    asked: list[str] = []
    monkeypatch.setattr(queries, "is_running", lambda root, session: asked.append(session.name) or True)
    rows = queries.list_sessions(data.recordings / "demo@5001", data.recordings)
    assert asked == ["20261124-153000"] and [row["running"] for row in rows] == [True, False, False]


def test_the_rows_kept_have_a_limit(data: DataFolder) -> None:
    for name in ("20261124-145800", "20261124-151200", "20261124-153000"):
        _session(data, "demo@5001", name)
    kept = queries.SessionRows(limit=2)
    queries.list_sessions(data.recordings / "demo@5001", None, kept)
    queries.list_sessions(data.recordings / "demo@5001", None, kept)
    assert kept.read == 3 + 3  # newest first: each one pushes out the one used next
    assert len(kept._rows) == 2


def test_the_trash_of_the_data_folder_is_the_protocols_one(data: DataFolder) -> None:
    from sirr.protocols.add import delete_protocol

    os.makedirs(data.protocol_folder("alpha"))
    _session(data, "alpha@5005", "20261124-145800")
    protocol = delete_protocol(data, "alpha")
    assert main(["session", "delete", "alpha@5005/20261124-145800", "--yes"]) == EXIT_OK
    assert {path.parent for path in _trash(data)} == {protocol.parent} == {data.root / ".trash"}
