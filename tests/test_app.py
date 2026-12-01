from __future__ import annotations

import io
import json
import os
import signal
import socket
import sys
import threading
import time
from collections.abc import Callable
from pathlib import Path

import pytest

import udp_test_sender
from conftest import (
    NESTED_PARSER_PATH,
    NESTED_PATTERN_PATH,
    free_udp_port,
    install_protocol,
    make_run,
    payload_from_hex,
    session_records,
    wait_until,
)
from demo_messages import DEMO_PARSER_PATH, DemoSample, build_message
from hexpat2ksy.lexer import tokenize
from hexpat2ksy.parser import parse
from hexpat2ksy.sample import SampleGenerator
from sirr.run.app import MonitorApp, StartupError
from sirr.core import MonitorSnapshot, MonitorState
from sirr.protocols.library import DataFolder
from sirr.decoding import NormalizedStruct
from sirr.recording import SessionReader
from sirr.ui import PlainPresenter

WriteRules = Callable[..., Path]


@pytest.fixture
def app(prepared: DataFolder) -> MonitorApp:
    return MonitorApp.create(make_run(prepared, refresh_rate_hz=20, no_data_timeout_seconds=0.3))


def _send(app: MonitorApp, payloads: list[bytes]) -> None:
    host, port = app.receiver.address
    assert udp_test_sender.send(host, port, iter(payloads), rate=1000, count=0) == len(payloads)


def test_valid_and_invalid_datagrams_are_received_and_decoded(app: MonitorApp) -> None:
    app.start()
    try:
        _send(app, [build_message(sequence=1), b"garbage", build_message(sequence=2), b""])
        assert wait_until(lambda: app.state.snapshot().parse_error_count == 2)
        assert wait_until(lambda: app.state.snapshot().decoded_count == 2)
    finally:
        assert app.stop()

    snapshot = app.state.snapshot()
    assert snapshot.received_count == 4
    assert snapshot.dropped_packet_count == 0
    assert snapshot.last_packet_source is not None
    assert snapshot.last_packet_source[0] == "127.0.0.1"
    assert snapshot.latest_message is not None
    header = snapshot.latest_message.fields["header"]
    assert isinstance(header, NormalizedStruct) and header.fields["sequence"] == 2


def test_no_data_is_detected_and_listening_continues(app: MonitorApp) -> None:
    app.start()
    try:
        _send(app, [build_message(sequence=1)])
        assert wait_until(lambda: app.state.snapshot().decoded_count == 1)
        assert wait_until(lambda: app.state.snapshot().no_data, timeout=30)
        assert app.state.snapshot().latest_message is not None

        _send(app, [build_message(sequence=2)])
        assert wait_until(lambda: not app.state.snapshot().no_data)
        assert wait_until(lambda: app.state.snapshot().decoded_count == 2)
    finally:
        assert app.stop()


def test_generated_demo_traffic_with_invalid_messages(app: MonitorApp) -> None:
    payloads = udp_test_sender.demo_payloads(invalid_every=5)
    app.start()
    try:
        host, port = app.receiver.address
        assert udp_test_sender.send(host, port, payloads, rate=2000, count=50) == 50
        assert wait_until(lambda: app.state.snapshot().decoded_count == 40)
        assert wait_until(lambda: app.state.snapshot().parse_error_count == 10)
    finally:
        assert app.stop()


def test_run_until_stopped_reports_and_shuts_down(app: MonitorApp) -> None:
    out = io.StringIO()
    app.start()
    _send(app, [build_message(sequence=1), b"bad"])
    assert wait_until(lambda: app.state.snapshot().received_count == 2)

    timer = threading.Timer(0.5, app.request_stop)
    timer.start()
    assert app.run_until_stopped(PlainPresenter(out)) is True
    timer.join()

    lines = out.getvalue().splitlines()
    assert lines[-1].startswith("received=2 decoded=1 errors=1 dropped=0")
    assert any("last error:" in line for line in lines)
    assert not app.receiver._thread.is_alive()  # type: ignore[union-attr]


def test_missing_parser_is_a_startup_error(prepared: DataFolder) -> None:
    parser = install_protocol(prepared.root, "gone", DEMO_PARSER_PATH)
    config = make_run(prepared, "gone")
    parser.unlink()  # removed between the reading of the command and the start
    with pytest.raises(StartupError, match="parser module not found"):
        MonitorApp.create(config)


class SlowPresenter:
    """Presenter whose every refresh takes far longer than the refresh interval."""

    def __init__(self) -> None:
        self.refreshes = 0
        self.final: MonitorSnapshot | None = None

    def run(self, state: MonitorState, stop: threading.Event, interval: float) -> None:
        while not stop.is_set():
            state.refresh()
            self.refreshes += 1
            time.sleep(0.3)

    def finish(self, snapshot: MonitorSnapshot) -> None:
        self.final = snapshot


def test_slow_presentation_does_not_block_reception(app: MonitorApp) -> None:
    presenter = SlowPresenter()
    app.start()
    runner = threading.Thread(target=app.run_until_stopped, args=(presenter,))
    runner.start()
    try:
        _send(app, [build_message(sequence=n) for n in range(200)])
        assert wait_until(lambda: app.state.snapshot().decoded_count == 200, timeout=3)
        assert presenter.refreshes <= 10
    finally:
        app.request_stop()
        runner.join(30)
    assert presenter.final is not None and presenter.final.received_count == 200


class SigtermPresenter:
    """Sends SIGTERM to its own process from inside the presentation loop."""

    def __init__(self) -> None:
        self.final: MonitorSnapshot | None = None

    def run(self, state: MonitorState, stop: threading.Event, interval: float) -> None:
        os.kill(os.getpid(), signal.SIGTERM)
        stop.wait(5)  # interrupted by the SIGTERM handler
        raise AssertionError("SIGTERM did not stop the presenter")

    def finish(self, snapshot: MonitorSnapshot) -> None:
        self.final = snapshot


@pytest.mark.skipif(sys.platform == "win32", reason="requires POSIX signal delivery")
def test_sigterm_stops_gracefully_and_restores_handler(app: MonitorApp) -> None:
    previous = signal.getsignal(signal.SIGTERM)
    presenter = SigtermPresenter()
    app.start()
    _send(app, [build_message(sequence=1)])
    assert wait_until(lambda: app.state.snapshot().received_count == 1)

    assert app.run_until_stopped(presenter) is True
    assert presenter.final is not None and presenter.final.decoded_count == 1
    assert signal.getsignal(signal.SIGTERM) is previous


@pytest.mark.skipif(sys.platform == "win32", reason="requires POSIX signal delivery")
def test_repeated_sigterm_does_not_interrupt_draining(
    app: MonitorApp, monkeypatch: pytest.MonkeyPatch
) -> None:
    real_stop = app.stop

    def stop_with_second_sigterm() -> bool:
        os.kill(os.getpid(), signal.SIGTERM)
        return real_stop()

    monkeypatch.setattr(app, "stop", stop_with_second_sigterm)
    app.start()
    _send(app, [build_message(sequence=n) for n in range(20)])
    assert app.run_until_stopped(SigtermPresenter()) is True
    assert app.state.snapshot().decoded_count == app.state.snapshot().received_count


class SignalInspectingPresenter:
    def __init__(self) -> None:
        self.handlers: dict[str, object] = {}

    def run(self, state: MonitorState, stop: threading.Event, interval: float) -> None:
        self.handlers = {
            "SIGTERM": signal.getsignal(signal.SIGTERM),
            "SIGHUP": signal.getsignal(signal.SIGHUP),
        }

    def finish(self, snapshot: MonitorSnapshot) -> None:
        pass


@pytest.mark.skipif(sys.platform == "win32", reason="SIGHUP requires POSIX")
def test_ignored_sighup_stays_ignored(app: MonitorApp) -> None:
    previous = signal.signal(signal.SIGHUP, signal.SIG_IGN)  # as under nohup
    try:
        presenter = SignalInspectingPresenter()
        app.start()
        app.run_until_stopped(presenter)
        assert presenter.handlers["SIGHUP"] is signal.SIG_IGN
        assert callable(presenter.handlers["SIGTERM"])
        assert signal.getsignal(signal.SIGHUP) is signal.SIG_IGN
    finally:
        signal.signal(signal.SIGHUP, previous)


class FailingOutputPresenter:
    """Output fails as on a vanished terminal."""

    def __init__(self) -> None:
        self.finished = False

    def run(self, state: MonitorState, stop: threading.Event, interval: float) -> None:
        raise OSError(5, "Input/output error")

    def finish(self, snapshot: MonitorSnapshot) -> None:
        self.finished = True
        raise OSError(5, "Input/output error")


def test_output_failure_shuts_down_gracefully(
    app: MonitorApp, monkeypatch: pytest.MonkeyPatch
) -> None:
    discarded: list[bool] = []
    monkeypatch.setattr(
        "sirr.run.app._discard_output",
        lambda terminals_only: discarded.append(terminals_only),
    )
    app.start()
    _send(app, [build_message(sequence=n) for n in range(10)])
    presenter = FailingOutputPresenter()

    assert app.run_until_stopped(presenter) is True
    assert presenter.finished
    assert discarded == [False, False]
    assert app.state.snapshot().decoded_count == app.state.snapshot().received_count


@pytest.mark.skipif(sys.platform == "win32", reason="requires POSIX signal delivery")
def test_signal_during_shutdown_after_quit_does_not_interrupt_draining(
    app: MonitorApp, monkeypatch: pytest.MonkeyPatch
) -> None:
    real_stop = app.stop

    def stop_with_sigterm() -> bool:
        os.kill(os.getpid(), signal.SIGTERM)
        return real_stop()

    monkeypatch.setattr(app, "stop", stop_with_sigterm)
    app.start()
    _send(app, [build_message(sequence=n) for n in range(20)])
    app.request_stop()  # like pressing q
    assert app.run_until_stopped(PlainPresenter(io.StringIO())) is True
    assert app.state.snapshot().decoded_count == app.state.snapshot().received_count


@pytest.fixture
def recording_app(prepared: DataFolder, write_rules: WriteRules) -> MonitorApp:
    write_rules("[header.version]\nexpected = 2\n\n[samples[*].value]\nmax = 1000\n")
    return MonitorApp.create(make_run(prepared))


def _recorded(app: MonitorApp) -> list[dict[str, object]]:
    session = app.writer.session_directory
    assert session is not None
    return session_records(session)


def _count_now(sessions: list[Path | None]) -> int | None:
    """The messages recorded in sessions being written now; None while a file cannot be read
    whole (on Windows a file being replaced refuses to open for a moment)."""
    try:
        return sum(len(SessionReader(s)) for s in sessions if s is not None)
    except (OSError, ValueError):
        return None


def test_every_accepted_datagram_is_recorded_with_its_payload(
    recording_app: MonitorApp, tmp_path: Path
) -> None:
    payloads = [build_message(sequence=n) for n in range(30)] + [b"", b"garbage", b"\xff" * 1400]
    recording_app.start()
    _send(recording_app, payloads)
    assert wait_until(lambda: recording_app.state.snapshot().received_count == len(payloads))
    assert recording_app.stop()

    records = _recorded(recording_app)
    snapshot = recording_app.state.snapshot()
    assert snapshot.dropped_packet_count == 0
    assert snapshot.recording is not None
    assert snapshot.recording.written_count == len(payloads) == len(records)
    assert snapshot.recording.error_count == snapshot.recording.dropped_count == 0
    recorded_payloads = [payload_from_hex(r["payload_hex"]) for r in records]  # type: ignore[arg-type]
    assert recorded_payloads == payloads
    assert [record["decode_status"] for record in records] == ["decoded"] * 30 + ["error"] * 3
    assert all(record["source_ip"] == "127.0.0.1" for record in records)


def test_warnings_are_shown_and_recorded_without_failing_decodes(
    recording_app: MonitorApp, tmp_path: Path
) -> None:
    payloads = [
        build_message(version=2),
        build_message(version=3, samples=(DemoSample(value=5000),)),
        build_message(version=2),
    ]
    recording_app.start()
    for count, payload in enumerate(payloads, start=1):  # one by one: deterministic latest
        _send(recording_app, [payload])
        assert wait_until(lambda n=count: recording_app.state.snapshot().decoded_count == n)
        if count == 2:
            snapshot = recording_app.state.snapshot()
            assert [str(w) for w in snapshot.latest_warnings] == [
                "header.version: 3: expected 2",
                "samples[0].value: 5000: above maximum 1000",
            ]
    assert recording_app.stop()

    snapshot = recording_app.state.snapshot()
    assert snapshot.decoded_count == 3 and snapshot.parse_error_count == 0
    assert snapshot.warned_message_count == 1
    assert snapshot.latest_warnings == ()
    records = _recorded(recording_app)
    assert [record["decode_status"] for record in records] == ["decoded"] * 3
    assert [len(record["warnings"]) for record in records] == [0, 2, 0]  # type: ignore[arg-type]


def test_recording_does_not_depend_on_presentation(
    recording_app: MonitorApp, tmp_path: Path
) -> None:
    presenter = SlowPresenter()
    recording_app.start()
    runner = threading.Thread(target=recording_app.run_until_stopped, args=(presenter,))
    runner.start()
    try:
        _send(recording_app, [build_message(sequence=n) for n in range(100)])
        assert wait_until(lambda: _count_now([recording_app.writer.session_directory]) == 100,
                          timeout=3)  # quickly: the point of the test
        assert presenter.refreshes <= 10
    finally:
        recording_app.request_stop()
        runner.join(30)


def test_unwritable_recording_directory_is_a_startup_error(prepared: DataFolder) -> None:
    run = make_run(prepared)
    run.sessions_directory.write_text("")  # a file where the sessions folder goes
    app = MonitorApp.create(run)
    with pytest.raises(StartupError, match="cannot record to"):
        app.start()
    # The receiver was released again.
    rebind = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        rebind.bind(app.receiver.address)
    finally:
        rebind.close()


def test_invalid_rules_are_a_startup_error(prepared: DataFolder, write_rules: WriteRules) -> None:
    write_rules("[a]\nbad = 1\n")
    with pytest.raises(StartupError, match="unknown key 'bad'"):
        MonitorApp.create(make_run(prepared))


def test_every_run_is_a_recorded_session(recording_app: MonitorApp) -> None:
    recording_app.start()
    session = recording_app.writer.session_directory
    try:
        assert session is not None and session.parent == recording_app.config.sessions_directory
        assert session.parent.name == f"demo_parser@{recording_app.config.port}"
        _send(recording_app, [build_message(), b"garbage"])
        assert wait_until(lambda: recording_app.state.snapshot().received_count == 2)
    finally:
        assert recording_app.stop()

    description = json.loads((session / "session.json").read_text(encoding="utf-8"))
    assert description["end"] is not None
    # D-26: the run's protocol, port, rules file and command; no config_name, no config_path.
    assert description["protocol"] == "demo_parser" and description["port"] == recording_app.config.port
    assert description["rules_file"] == "demo_parser.rules.ini" and description["saved"] is None
    assert description["command"] == f"sirr run demo_parser --port {recording_app.config.port}"
    assert "config_name" not in description and "config_path" not in description
    assert description["parser_module"] == "demo_protocol.py"
    assert description["parser_class"] == "DemoProtocol"
    assert description["rules"] == [  # for the viewer's charts
        {"field": "header.version", "expected": ["2"], "min": None, "max": None, "never_decreases": False},
        {"field": "samples[*].value", "expected": [], "min": None, "max": 1000.0, "never_decreases": False},
    ]
    assert description["counters"] == {
        "received": 2, "decoded": 1, "errors": 1, "unmatched": 0, "dropped": 0, "warned": 0,
        "recorded": 2, "recording_dropped": 0, "recording_failed": 0, "anomalies_failed": 0,
    }
    assert recording_app.state.snapshot().recording is not None


def test_second_program_with_the_same_name_does_not_start(recording_app: MonitorApp) -> None:
    from dataclasses import replace

    recording_app.start()
    try:
        # The same name (the same sessions folder), listening on another port.
        second = MonitorApp.create(replace(recording_app.config, port=free_udp_port()))
        with pytest.raises(StartupError, match=f"another sirr records {recording_app.config.name} in") as error:
            second.start()
        assert str(recording_app.config.sessions_directory) in str(error.value)
        rebind = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)  # the port was released
        try:
            rebind.bind(second.receiver.address)
        finally:
            rebind.close()
    finally:
        assert recording_app.stop()


def test_mistyped_rule_is_reported_as_unmatched(prepared: DataFolder, write_rules: WriteRules) -> None:
    write_rules(
        "[header.version]\nexpected = 2\n\n[header.verison]\nexpected = 2\n\n"
        "[extension]\nmin = 0\n"
    )
    app = MonitorApp.create(make_run(prepared))
    app.start()
    try:
        assert app.state.snapshot().unmatched_rules == ()  # nothing decoded yet
        _send(app, [build_message(version=1)])  # version 1 has no extension field
        assert wait_until(
            lambda: app.state.snapshot().unmatched_rules == ("header.verison", "extension")
        )
        _send(app, [build_message(version=2)])
        assert wait_until(lambda: app.state.snapshot().unmatched_rules == ("header.verison",))
    finally:
        assert app.stop()


def test_two_programs_record_side_by_side(prepared: DataFolder) -> None:
    """Different ports and parsers, one recording directory, at the same time."""
    install_protocol(prepared.root, "nested", NESTED_PARSER_PATH)

    def old_session(folder: Path) -> Path:
        session = folder / "20200101-000000"  # ended properly
        session.mkdir(parents=True)
        (session / "session.json").write_text('{"end": "2020-01-01T01:00:00+00:00"}')
        (session / "0001.raw").write_bytes(b"x" * 3 * 1024 * 1024)
        return session

    runs = {"a": make_run(prepared, "demo", max_file_size_mb=1, max_total_size_mb=0),
            "b": make_run(prepared, "nested", max_file_size_mb=1, max_total_size_mb=2)}
    old_a, old_b = old_session(runs["a"].sessions_directory), old_session(runs["b"].sessions_directory)
    apps = {name: MonitorApp.create(run) for name, run in runs.items()}
    generator = SampleGenerator(parse(tokenize(NESTED_PATTERN_PATH.read_text())), max_count=1,
                                seed=3)
    payloads = {
        "a": [build_message(sequence=n) for n in range(60)],
        "b": [generator.valid().payload for _ in range(20)],
    }
    for app in apps.values():
        app.start()
    try:
        senders = [threading.Thread(target=_send, args=(apps[name], payloads[name]))
                   for name in apps]
        for sender in senders:
            sender.start()
        for sender in senders:
            sender.join(10)
        for name, app in apps.items():
            assert wait_until(lambda a=app, n=name: a.state.snapshot().received_count
                              == len(payloads[n]))
    finally:
        for app in apps.values():
            assert app.stop()

    for name, app in apps.items():
        session = app.writer.session_directory
        assert session is not None and session.parent == runs[name].sessions_directory
        recorded = [payload_from_hex(r["payload_hex"]) for r in _recorded(app)]  # type: ignore[arg-type]
        assert recorded == payloads[name]  # all of its own messages, none of the other's
        assert all(r["decode_status"] == "decoded" for r in _recorded(app))
        description = json.loads((session / "session.json").read_text(encoding="utf-8"))
        assert description["parser_module"] == app.config.parser_module.name  # type: ignore[union-attr]
    # Retention of b removed b's old session to stay within 2 MB, never a's.
    assert not old_b.exists() and old_a.exists()


def _session_payloads(session: Path) -> list[bytes]:
    reader = SessionReader(session)
    return [payload_from_hex(reader.record(n)["payload_hex"]) for n in range(len(reader))]


def test_session_switch_splits_at_the_moment_of_the_switch(
    recording_app: MonitorApp, tmp_path: Path
) -> None:
    before = [build_message(sequence=n) for n in range(20)] + [b"broken"]
    after = [build_message(sequence=n) for n in range(100, 130)]
    recording_app.start()
    try:
        first = recording_app.writer.session_directory
        _send(recording_app, before)
        assert wait_until(lambda: recording_app.state.snapshot().received_count == len(before))
        ended = recording_app.switch_session()
        assert ended == first
        second = recording_app.writer.session_directory
        assert second is not None and second != first and second.parent == first.parent
        assert recording_app.state.snapshot().received_count == 0  # the new session counts
        _send(recording_app, after)
        assert wait_until(lambda: recording_app.state.snapshot().received_count == len(after))
    finally:
        assert recording_app.stop()

    assert _session_payloads(first) == before
    assert _session_payloads(second) == after
    ended_info = json.loads((first / "session.json").read_text(encoding="utf-8"))
    assert ended_info["end"] is not None
    assert ended_info["counters"]["received"] == len(before)
    assert ended_info["counters"]["recorded"] == len(before)
    assert ended_info["counters"]["errors"] == 1
    second_info = json.loads((second / "session.json").read_text(encoding="utf-8"))
    assert second_info["counters"]["received"] == second_info["counters"]["recorded"] == len(after)
    assert second_info["counters"]["errors"] == 0


def test_a_new_session_copies_the_parser_that_decodes(prepared: DataFolder) -> None:
    # The protocol is updated while monitoring: decoding goes on with the parser loaded at
    # the start, so the next session must get that parser too, not the new files.
    parser = install_protocol(prepared.root, "alpha", DEMO_PARSER_PATH)
    original = Path(DEMO_PARSER_PATH).read_bytes()
    app = MonitorApp.create(make_run(prepared, "alpha"))
    app.start()
    try:
        first = app.writer.session_directory
        _send(app, [build_message(sequence=1)])  # empty sessions are removed
        assert wait_until(lambda: app.state.snapshot().received_count == 1)
        parser.write_bytes(original + b"\n# a newer version\n")
        assert app.switch_session() == first
        second = app.writer.session_directory
        _send(app, [build_message(sequence=2)])
        assert wait_until(lambda: app.state.snapshot().received_count == 1)
    finally:
        assert app.stop()
    assert second is not None
    assert (second / "parser" / "demo_protocol.py").read_bytes() == original
    infos = [json.loads((s / "session.json").read_text(encoding="utf-8")) for s in (first, second)]
    assert infos[0]["parser_copy"] == infos[1]["parser_copy"]


def test_datagrams_after_the_switch_count_for_the_next_session(
    recording_app: MonitorApp, monkeypatch: pytest.MonkeyPatch
) -> None:
    # The worker is held up while the switch waits in the queue and more datagrams
    # arrive: those are the next session's, in its files and in its counters.
    release = threading.Event()
    decoder = recording_app.worker._decoder  # noqa: SLF001
    real_decode = decoder.decode

    def decode(payload: bytes):  # type: ignore[no-untyped-def]
        if payload == b"hold":
            release.wait(10)
        return real_decode(payload)

    monkeypatch.setattr(decoder, "decode", decode)
    before = [build_message(sequence=n) for n in range(5)] + [b"hold"]
    after = [build_message(sequence=n) for n in range(100, 107)]
    recording_app.start()
    try:
        first = recording_app.writer.session_directory
        _send(recording_app, before)
        assert wait_until(lambda: recording_app.state.snapshot().received_count == len(before))
        switching = threading.Thread(target=recording_app.switch_session)
        switching.start()
        assert wait_until(lambda: recording_app.receiver._packets.qsize() == 1)  # noqa: SLF001
        _send(recording_app, after)
        assert wait_until(lambda: recording_app.state.snapshot().received_count
                          == len(before) + len(after))
        release.set()
        switching.join(10)
        second = recording_app.writer.session_directory
        assert second != first
        assert wait_until(lambda: recording_app.state.snapshot().received_count == len(after))
        assert recording_app.state.snapshot().decoded_count == len(after)
    finally:
        release.set()
        assert recording_app.stop()

    assert first is not None and second is not None
    assert _session_payloads(first) == before and _session_payloads(second) == after
    for session, payloads in ((first, before), (second, after)):
        counters = json.loads((session / "session.json").read_text(encoding="utf-8"))["counters"]
        assert counters["received"] == counters["recorded"] == len(payloads)


def test_session_switches_under_traffic_lose_and_repeat_nothing(
    recording_app: MonitorApp, tmp_path: Path
) -> None:
    payloads = [build_message(sequence=n) for n in range(3000)]
    recording_app.start()
    sessions = [recording_app.writer.session_directory]
    sender = threading.Thread(
        target=udp_test_sender.send,
        args=(*recording_app.receiver.address, iter(payloads), 1000, 0),
    )
    try:
        sender.start()
        while sender.is_alive() and len(sessions) < 6:
            time.sleep(0.1)
            ended = recording_app.switch_session()
            assert ended == sessions[-1]
            sessions.append(recording_app.writer.session_directory)
        sender.join(30)
        assert wait_until(lambda: _count_now(sessions) == len(payloads), timeout=30)
    finally:
        assert recording_app.stop()

    assert len(sessions) > 2
    recorded = [payload for session in sessions for payload in _session_payloads(session)]
    assert recorded == payloads  # every message once, in order, across the sessions
    total = sum(json.loads((s / "session.json").read_text(encoding="utf-8"))["counters"]["recorded"]
                for s in sessions)
    assert total == len(payloads)
    for session in sessions:  # each session counted its own datagrams, none of another's
        counters = json.loads((session / "session.json").read_text(encoding="utf-8"))["counters"]  # type: ignore[union-attr]
        assert counters["received"] == counters["recorded"] == len(SessionReader(session))  # type: ignore[arg-type]


# Several configs together: `sirr run meter status` (0.10.0) ---------------------------------


def _group(prepared: DataFolder, names: tuple[str, ...]) -> list[MonitorApp]:
    apps = []
    for name in names:
        install_protocol(prepared.root, name, DEMO_PARSER_PATH)
        apps.append(MonitorApp.create(make_run(prepared, name)))
    return apps


def test_a_group_switches_every_session_at_once(prepared: DataFolder) -> None:
    from sirr.run.app import MonitorGroup

    meter, status = _group(prepared, ("meter", "status"))
    group = MonitorGroup([meter, status])
    group.start()
    try:
        first = [meter.writer.session_directory, status.writer.session_directory]
        _send(meter, [build_message(sequence=n) for n in range(2)])
        _send(status, [build_message(sequence=9)])
        assert wait_until(lambda: meter.state.snapshot().received_count == 2
                          and status.state.snapshot().received_count == 1)
        assert group.switch_sessions() == first
        _send(meter, [build_message(sequence=3)])  # status receives nothing more
        assert wait_until(lambda: meter.state.snapshot().received_count == 1)
        second = [meter.writer.session_directory, status.writer.session_directory]
    finally:
        assert group.stop()
    assert [len(SessionReader(s)) for s in first] == [2, 1]  # type: ignore[arg-type]
    assert len(SessionReader(second[0])) == 1  # type: ignore[arg-type]
    assert status.writer.session_removed and not second[1].exists()  # type: ignore[union-attr]


def test_a_group_starts_whole_or_not_at_all(prepared: DataFolder) -> None:
    from sirr.run.app import MonitorGroup

    meter, status = _group(prepared, ("meter", "status"))
    busy = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    busy.bind(status.receiver.address)
    try:
        with pytest.raises(StartupError, match=r"^status@\d+: cannot listen on"):
            MonitorGroup([meter, status]).start()
        probe = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        probe.bind(meter.receiver.address)  # meter's port was given back
        probe.close()
    finally:
        busy.close()
    assert meter.writer.session_removed  # meter's empty session is not left behind


def test_a_datagram_not_read_to_its_end_is_a_decoding_error(app: MonitorApp) -> None:
    """D-11: bytes the schema does not describe make the datagram an error, live and in the viewer."""
    app.start()
    try:
        session = app.writer.session_directory
        _send(app, [build_message(sequence=1), build_message(sequence=2) + b"\x00\x01"])
        assert wait_until(lambda: app.state.snapshot().received_count == 2)
        assert wait_until(lambda: app.state.snapshot().parse_error_count == 1)
    finally:
        assert app.stop()
    snapshot = app.state.snapshot()
    assert snapshot.decoded_count == 1
    reader = SessionReader(session)  # type: ignore[arg-type]
    assert reader.info is not None and reader.info["whole_datagram"] is True
    assert reader.record(0)["decode_status"] == "decoded"
    record = reader.record(1)
    assert record["decode_status"] == "error" and record["error"]["kind"] == "BytesLeft"
    assert record["error"]["message"].startswith("2 bytes left: the schema ends at byte ")
    assert record["partial_fields"]  # the fields read are shown


def test_a_session_from_before_0_12_2_keeps_ignoring_bytes_left(app: MonitorApp) -> None:
    app.start()
    try:
        session = app.writer.session_directory
        _send(app, [build_message(sequence=1)])
        assert wait_until(lambda: app.state.snapshot().decoded_count == 1)
    finally:
        assert app.stop()
    info_path = session / "session.json"  # type: ignore[operator]
    info = json.loads(info_path.read_text())
    del info["whole_datagram"]
    info_path.write_text(json.dumps(info))
    assert SessionReader(session).decoder.decode(build_message() + b"\x00").ok  # type: ignore[arg-type]
