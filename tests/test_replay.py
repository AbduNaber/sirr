"""sirr replay: a session's datagrams sent again with their recorded timing (0.8.0)."""

from __future__ import annotations

import shlex
import socket
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from demo_messages import DEMO_PARSER_PATH, build_message
from sirr.cli import EXIT_CONFIG_ERROR, EXIT_OK, main
from sirr.core import RuleEvaluator, process_packet
from sirr.decoding import KaitaiDecoder
from sirr.network import RawPacket
from sirr.protocols.library import DataFolder
from sirr.recording import SessionReader, SessionWriter
from sirr.send.replay import recorded, replay

START = datetime(2026, 11, 12, 9, 0, 0, tzinfo=timezone.utc)
GAPS_MS = [0, 10, 25, 25, 100, 3, 50]  # time from the previous message


def _session(root: Path, decoder: KaitaiDecoder) -> tuple[Path, list[bytes]]:
    writer = SessionWriter(root, 10**6, 100, clock=lambda: START, parser_module=Path(DEMO_PARSER_PATH))
    writer.start()
    payloads, moment = [], START
    for number, gap in enumerate(GAPS_MS):
        moment += timedelta(milliseconds=gap)
        payload = build_message(sequence=number)[:12] if number == 4 else build_message(sequence=number)
        payloads.append(payload)
        writer.submit(process_packet(RawPacket(payload, moment, "192.0.2.7", 4000), decoder, RuleEvaluator([])))
    assert writer.stop(timeout=60) and writer.session_directory is not None
    return writer.session_directory, payloads


def test_bytes_and_spacing_are_the_recorded_ones(tmp_path: Path, demo_decoder: KaitaiDecoder) -> None:
    session, payloads = _session(tmp_path / "records" / "demo", demo_decoder)
    now = [100.0]
    sent_at: list[float] = []
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as receiver:
        receiver.bind(("127.0.0.1", 0))
        receiver.settimeout(30)

        def sleep(seconds: float) -> None:
            now[0] += seconds

        def clock() -> float:
            return now[0]

        reader = SessionReader(session)
        items = list(recorded(reader, range(len(reader))))
        original = [(n, t, p) for n, t, p in items]

        def stamping():
            for item in original:
                yield item
                sent_at.append(now[0])

        count = replay("127.0.0.1", receiver.getsockname()[1], stamping(), clock=clock, sleep=sleep)
        received = [receiver.recv(4096) for _ in range(count)]
    assert count == len(payloads) and received == payloads  # the cut-off message too
    offsets = [round(t - 100.0, 6) for t in sent_at]
    expected = [round(sum(GAPS_MS[1:i + 1]) / 1000, 6) for i in range(len(GAPS_MS))]
    assert offsets == expected


@pytest.fixture
def data(data_folder: Path) -> DataFolder:
    folder = DataFolder(data_folder)
    folder.ensure()
    return folder


def test_replay_a_session_to_the_port_it_was_recorded_on(data: DataFolder, demo_decoder: KaitaiDecoder,
                                                         capsys: pytest.CaptureFixture[str]) -> None:
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as receiver:
        receiver.bind(("127.0.0.1", 0))
        receiver.settimeout(30)
        port = receiver.getsockname()[1]
        session, payloads = _session(data.recordings / f"demo@{port}", demo_decoder)
        assert main(["replay", "demo", "--from", "#2", "--until", "#4"]) == EXIT_OK
        received = [receiver.recv(4096) for _ in range(3)]
    assert received == payloads[1:4]
    out = capsys.readouterr().out
    assert f"Replaying 3 messages of {session.name} to 127.0.0.1:{port} with their recorded timing." in out
    assert "Sent 3 of 3 messages in" in out


def test_replay_errors(data: DataFolder, demo_decoder: KaitaiDecoder, tmp_path: Path,
                       capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["replay", "demo"]) == EXIT_CONFIG_ERROR
    assert "no session recorded yet for demo" in capsys.readouterr().err
    elsewhere, _ = _session(tmp_path / "other" / "unknown", demo_decoder)
    with pytest.raises(SystemExit):
        main(["replay", str(elsewhere)])
    err = capsys.readouterr().err
    assert "--port is needed" in err and "(unknown)" in err
    old, _ = _session(data.recordings / "demo", demo_decoder)  # a recording of 0.18: no port in its name
    with pytest.raises(SystemExit):
        main(["replay", str(old)])
    _session(data.recordings / "demo@5000", demo_decoder)
    assert main(["replay", "demo@5000", "--from", "noon"]) == EXIT_CONFIG_ERROR
    assert "not a time: noon" in capsys.readouterr().err


def test_a_replay_keeps_the_status_file_of_a_send(data: DataFolder, demo_decoder: KaitaiDecoder) -> None:
    """A replay started in a terminal is listed in the Send view (/api/sends) as a
    send is: it keeps the status file of ``sirr.send.progress``, with its kind, session and range."""
    import threading

    from conftest import wait_for
    from sirr.report.control import sends_status
    from sirr.send.progress import read_sends

    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as receiver:
        receiver.bind(("127.0.0.1", 0))
        receiver.settimeout(30)
        port = receiver.getsockname()[1]
        writer = SessionWriter(data.recordings / f"demo@{port}", 10**6, 100, clock=lambda: START,
                               parser_module=Path(DEMO_PARSER_PATH))
        writer.start()
        for number in range(6):  # 0.5 s apart: the replay takes 2 s from #2, time to look at it while it runs
            packet = RawPacket(build_message(sequence=number), START + timedelta(seconds=0.5 * number), "192.0.2.7", 4000)
            writer.submit(process_packet(packet, demo_decoder, RuleEvaluator([])))
        assert writer.stop(timeout=60) and writer.session_directory is not None
        session = writer.session_directory
        codes: list[int] = []
        thread = threading.Thread(target=lambda: codes.append(main(["replay", str(session), "--from", "#2"])))
        thread.start()
        try:
            # one read per poll: the states checked are the states kept (the replay rewrites its file)
            states = wait_for(lambda: read_sends(data.root), lambda found: any(state.get("sent") for state in found), 60)
            assert states is not None
            (state,) = states
            assert state["kind"] == "replay" and state["session"] == f"demo@{port}/{session.name}"
            assert (state["first"], state["until"], state["host"], state["port"], state["count"]) == \
                (2, 6, "127.0.0.1", port, 5)
            # quoted as command_line quotes: a path in '...' (on Windows the PowerShell form,
            # which is the same for a path without a quote in it)
            assert state["command"] == f"sirr replay {shlex.quote(str(session))} --from '#2'"
            listed_now = wait_for(lambda: sends_status(data), lambda found: len(found) == 1, 60)
            assert listed_now is not None
            (listed,) = listed_now
            assert listed["kind"] == "replay" and listed["started_here"] is False and listed["first"] == 2
        finally:
            thread.join(60)
        assert codes == [EXIT_OK] and read_sends(data.root) == []  # removed at the end
        assert len([receiver.recv(4096) for _ in range(5)]) == 5
