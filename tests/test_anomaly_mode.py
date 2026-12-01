"""Tests of the anomaly mode (after ``r`` and ``sirr review``)."""

from __future__ import annotations

import io
import shutil
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from rich.console import Console

from conftest import make_snapshot
from demo_messages import DEMO_PARSER_PATH, DemoSample, build_message
from sirr.cli import EXIT_CONFIG_ERROR, EXIT_OK, main
from sirr.core import RuleEvaluator, load_rules, process_packet
from sirr.decoding import EnumValue, KaitaiDecoder, NormalizedStruct, load_parser_class, normalize
from sirr.network import RawPacket
from sirr.recording import DATAGRAMS_DROPPED, SessionWriter, SessionReader, record_for
from sirr.ui import TerminalMonitor
from sirr.ui.anomalies import REVIEW_HELP, AnomalyView, message_from_record
from sirr.ui.keys import Key
from sirr.ui.terminal import NO_SAVED_NOTICE, RESET_KEPT_NOTICE

START = datetime(2026, 11, 9, 14, 2, 10, tzinfo=timezone.utc)


def _console(height: int = 60) -> Console:
    return Console(file=io.StringIO(), width=160, height=height, color_system=None, record=True)


@pytest.fixture
def session(tmp_path: Path, demo_decoder: KaitaiDecoder) -> Path:
    """Five messages: fine, a rule warning, fine, a decoding error, fine; one dropped datagram."""
    rules_file = tmp_path / "rules.ini"
    rules_file.write_text("[header.version]\nexpected = 2\n")
    rules = RuleEvaluator(load_rules(rules_file))
    payloads = [
        build_message(sequence=1),
        build_message(sequence=2, version=3),
        build_message(sequence=3),
        build_message(sequence=4)[:12],  # cut off in header.timestamp_ms
        build_message(sequence=5),
    ]
    writer = SessionWriter(tmp_path / "records" / "a", 10**6, 100, clock=lambda: START,
                           parser_module=Path(DEMO_PARSER_PATH))
    writer.start()
    for number, payload in enumerate(payloads):
        packet = RawPacket(payload, START + timedelta(seconds=number), "192.0.2.1", 4000)
        writer.submit(process_packet(packet, demo_decoder, rules))
    writer.note_event(DATAGRAMS_DROPPED, START + timedelta(seconds=3.5))
    assert writer.stop(timeout=60)
    assert writer.session_directory is not None
    return writer.session_directory


def _render(view: AnomalyView, console: Console) -> str:
    console.print(view.render(console.size.height, [], REVIEW_HELP))
    return console.export_text()


def test_recorded_fields_become_a_tree_again(demo_decoder: KaitaiDecoder) -> None:
    samples = (DemoSample(channel=1, kind=2, value=-5, x=0.5, y=1.5),)
    packet = RawPacket(build_message(samples=samples), START, "192.0.2.1", 4000)
    record = record_for(process_packet(packet, demo_decoder))
    message = message_from_record(record)
    assert isinstance(message, NormalizedStruct) and message.type_name == "DemoProtocol"
    decoded = normalize(demo_decoder.decode(packet.payload).message)  # type: ignore[arg-type]
    header = message.fields["header"]
    assert isinstance(header, NormalizedStruct)
    assert header.fields["message_type"] == EnumValue("telemetry", 1)
    status = message.fields["status"]
    assert isinstance(status, NormalizedStruct)
    assert status.raw == decoded.fields["status"].raw  # type: ignore[union-attr]
    (sample,) = message.fields["samples"]  # type: ignore[misc]
    assert sample.fields["value"] == -5 and sample.fields["position"].fields == {"x": 0.5, "y": 1.5}
    assert message_from_record({"decode_status": "error"}) is None


def test_anomalies_are_shown_one_after_the_other(session: Path) -> None:
    console = _console()
    view = AnomalyView(SessionReader(session), collapse_threshold=16)
    assert [a.kind for a in view.anomalies] == ["warning", "error", DATAGRAMS_DROPPED]

    text = _render(view, console)
    assert "Anomaly 1 of 3" in text and "message 2 of 5" in text
    assert "1 warning" in text
    version = next(line for line in text.splitlines() if " version " in line)
    assert "! 3: expected 2" in version
    assert "changed since the previous decoded message" in text

    view.handle_key(Key.NEXT_ANOMALY, 10)
    text = _render(view, _console())
    assert "Anomaly 2 of 3" in text and "message 4 of 5" in text
    assert "Decoding error EndOfStreamError at offset 12 in header.timestamp_ms" in text
    assert "Fields read before decoding stopped" in text
    assert next(line for line in text.splitlines() if " sequence " in line).split()[-1] == "4"

    view.handle_key(Key.NEXT_ANOMALY, 10)
    text = _render(view, _console())
    assert "Anomaly 3 of 3" in text and "1 datagram dropped: the processing queue was full" in text

    view.handle_key(Key.NEXT_ANOMALY, 10)
    text = _render(view, _console())
    assert "Anomaly 3 of 3" in text and "No further anomaly" in text
    view.handle_key(Key.PREVIOUS_ANOMALY, 10)
    view.handle_key(Key.PREVIOUS_ANOMALY, 10)
    assert "Anomaly 1 of 3" in _render(view, _console())
    view.handle_key(Key.NEXT_CHANGE, 10)  # . moves to a changed field of this anomaly's message
    assert "Anomaly 1 of 3" in _render(view, _console()) and view.tree.cursor > 0


def test_session_without_anomalies(tmp_path: Path) -> None:
    writer = SessionWriter(tmp_path, 10**6, 10, clock=lambda: START,
                           parser_module=Path(DEMO_PARSER_PATH))
    writer.start()
    decoder = KaitaiDecoder(load_parser_class(DEMO_PARSER_PATH))
    writer.submit(process_packet(RawPacket(build_message(sequence=1), START, "192.0.2.1", 4000), decoder))
    assert writer.stop(timeout=60)
    text = _render(AnomalyView(SessionReader(writer.session_directory), 16), _console())  # type: ignore[arg-type]
    assert f"No anomalies in session {writer.session_directory.name}" in text  # type: ignore[union-attr]


def test_s_saves_the_session_and_a_shows_its_anomalies(
    session: Path, demo_decoder: KaitaiDecoder
) -> None:
    calls: list[int] = []

    def switch() -> Path:
        calls.append(1)
        return session

    console = _console()
    monitor = TerminalMonitor("0.0.0.0:5005", 16, console=console, switch_session=switch)
    live = make_snapshot(received_count=7, latest_message=normalize(
        demo_decoder.decode(build_message()).message))  # type: ignore[arg-type]
    monitor.render(live)
    monitor.handle_key(Key.SAVED_ANOMALIES)  # nothing saved yet
    assert not monitor.in_anomaly_mode and monitor._tree.notice == NO_SAVED_NOTICE  # noqa: SLF001
    monitor.handle_key(Key.SWITCH_SESSION)
    assert not monitor.in_anomaly_mode and calls == [1]  # s stays on the live view
    notice = monitor._tree.notice  # noqa: SLF001
    assert notice is not None and notice.startswith(f"New session started; {session.name} kept: ")
    assert notice.endswith(" · a: its anomalies")
    monitor.handle_key(Key.SAVED_ANOMALIES)
    assert monitor.in_anomaly_mode
    console.print(monitor.render(live))
    text = console.export_text()
    assert "ANOMALIES" in text and f"ended session {session.name}" in text
    assert "RECEIVING" in text and "Received 7" in text  # the running session goes on
    assert "Anomaly 1 of 3" in text

    for key in (Key.SWITCH_SESSION, Key.RESET_SESSION):  # ignored in the anomaly mode
        monitor.handle_key(key)
    assert calls == [1] and monitor.in_anomaly_mode
    monitor.handle_key(Key.QUIT)  # back to the live view
    assert not monitor.in_anomaly_mode
    monitor.handle_key(Key.SAVED_ANOMALIES)  # a opens the anomalies and a closes them
    assert monitor.in_anomaly_mode
    monitor.handle_key(Key.SAVED_ANOMALIES)
    assert not monitor.in_anomaly_mode
    console = _console()
    monitor._console = console
    console.print(monitor.render(live))
    assert "ANOMALIES" not in console.export_text()


def test_r_asks_and_y_moves_the_session_to_the_trash(tmp_path: Path) -> None:
    sessions = []
    for name in ("first", "second"):
        folder = tmp_path / "config" / name
        folder.mkdir(parents=True)
        sessions.append(folder)
    trashed: list[Path] = []

    def trash(session: Path) -> Path:  # the data folder's trash (D-39), see test_one_trash.py
        target = tmp_path / ".trash" / f"20261128-101500-{session.name}"
        target.mkdir(parents=True)
        session.rename(target / session.name)
        trashed.append(session)
        return target

    console = _console()
    monitor = TerminalMonitor("0.0.0.0:5005", 16, console=console,
                              switch_session=lambda: sessions.pop(0), trash_session=trash)
    monitor._snapshots = [make_snapshot(received_count=12)]  # noqa: SLF001
    monitor.handle_key(Key.RESET_SESSION)
    assert monitor._tree.notice == "Discard this session (12 messages)? y/N"  # noqa: SLF001
    monitor.handle_key(Key.DOWN)  # any other key keeps it
    assert monitor._tree.notice == RESET_KEPT_NOTICE and len(sessions) == 2  # noqa: SLF001
    monitor.handle_key(Key.RESET_SESSION)
    monitor.handle_key(Key.YES)
    assert len(sessions) == 1 and not (tmp_path / "config" / "first").exists()
    assert trashed == [tmp_path / "config" / "first"]
    assert (tmp_path / ".trash" / "20261128-101500-first" / "first").is_dir()
    assert monitor._tree.notice == (  # noqa: SLF001
        f"Discarded: moved to the trash, {tmp_path / '.trash'} (removed first when the disk limit "
        "is reached)")
    assert not monitor.in_anomaly_mode


def test_r_says_why_a_session_stays(tmp_path: Path) -> None:
    ended = tmp_path / "config" / "first"
    ended.mkdir(parents=True)

    def refuse(session: Path) -> Path:
        raise OSError("the disk is gone")

    monitor = TerminalMonitor("0.0.0.0:5005", 16, console=_console(), switch_session=lambda: ended,
                              trash_session=refuse)
    monitor._snapshots = [make_snapshot(received_count=1)]  # noqa: SLF001
    monitor.handle_key(Key.RESET_SESSION)
    monitor.handle_key(Key.YES)
    assert ended.is_dir()
    assert monitor._tree.notice == "Not moved to the trash: first: the disk is gone"  # noqa: SLF001


def test_r_does_nothing_without_a_trash(tmp_path: Path) -> None:
    calls: list[int] = []
    monitor = TerminalMonitor("0.0.0.0:5005", 16, console=_console(),
                              switch_session=lambda: calls.append(1) or None)  # type: ignore[func-returns-value]
    monitor.handle_key(Key.RESET_SESSION)
    monitor.handle_key(Key.YES)
    assert calls == [] and monitor._tree.notice is None  # noqa: SLF001


def test_failed_switch_shows_a_notice() -> None:
    console = _console()
    monitor = TerminalMonitor("0.0.0.0:5005", 16, console=console, switch_session=lambda: None)
    monitor.handle_key(Key.SWITCH_SESSION)
    assert not monitor.in_anomaly_mode
    console.print(monitor.render(make_snapshot()))
    assert "The session could not be switched" in console.export_text()


def test_review_prints_the_anomalies_when_not_on_a_terminal(
    session: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    assert main(["review", str(session)]) == EXIT_OK
    lines = capsys.readouterr().out.splitlines()
    assert lines[0] == f"Session {session}: 5 messages, 3 anomalies"
    assert "warning in message 2 (0001.raw@" in lines[1]
    assert lines[1].endswith("header.version: 3: expected 2")
    assert "error in message 4" in lines[2] and "(in header.timestamp_ms)" in lines[2]
    assert lines[3].endswith(f"{DATAGRAMS_DROPPED}: 1")


def test_review_rejects_a_directory_that_is_no_session(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    assert main(["review", str(tmp_path)]) == EXIT_CONFIG_ERROR
    assert "not a session folder" in capsys.readouterr().err


def test_session_removed_while_shown(session: Path) -> None:
    view = AnomalyView(SessionReader(session), collapse_threshold=16)
    shutil.rmtree(session)  # removed for the disk limit by the running program
    session.mkdir()
    text = _render(view, _console())
    assert "Anomaly 1 of 3" in text and "Data no longer available" in text
    view.handle_key(Key.NEXT_ANOMALY, 10)
    assert "Data no longer available" in _render(view, _console())


def test_plain_review_lists_at_most_five_warnings_per_message(
    tmp_path: Path, demo_decoder: KaitaiDecoder
) -> None:
    from sirr.ui.anomalies import anomaly_lines

    rules_file = tmp_path / "rules.ini"
    rules_file.write_text("[samples[*].value]\nmax = 0\n")
    rules = RuleEvaluator(load_rules(rules_file))
    writer = SessionWriter(tmp_path / "records" / "a", 10**6, 100, clock=lambda: START,
                           parser_module=Path(DEMO_PARSER_PATH))
    writer.start()
    samples = [DemoSample(value=n + 1) for n in range(7)]
    packet = RawPacket(build_message(samples=samples), START, "192.0.2.1", 4000)
    writer.submit(process_packet(packet, demo_decoder, rules))
    assert writer.stop(timeout=60) and writer.session_directory is not None
    _, line = anomaly_lines(SessionReader(writer.session_directory))
    assert line.count("above maximum 0") == 5 and line.endswith("; … and 2 more")
