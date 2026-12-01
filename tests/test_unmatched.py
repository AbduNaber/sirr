"""Messages of another type on a protocol's port: unmatched, not errors (D-17).

A protocol with an ID check (``std::assert(field == value, ...)`` in a pattern, ``contents``
or ``valid`` in a schema) is told apart from other message types on its port: a datagram
that fails an ID check is recorded and counted as unmatched, never shown or warned about.
A datagram that passes the ID checks and fails later is still a decoding error.
"""

from __future__ import annotations

import json
import socket
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from conftest import make_run, wait_until
from demo_messages import DEMO_PARSER_PATH, build_message
from sirr.run.app import MonitorApp, MonitorGroup, create_apps
from sirr.cli import EXIT_OK, main
from sirr.core import DecodeStatus, MonitorState, process_packet
from sirr.decoding import KaitaiDecoder
from sirr.network import RawPacket
from sirr.protocols.library import DataFolder
from sirr.protocols.recognition import recognition
from sirr.recording import SessionReader
from sirr.recording.index import Status

DEMO_SCHEMA = Path(__file__).resolve().parent.parent / "schemas" / "demo" / "demo_protocol.ksy"
NOW = datetime(2026, 11, 20, 9, 0, tzinfo=timezone.utc)
CHECKS = frozenset(recognition(DEMO_SCHEMA).places)  # header.magic: contents "DM"
OTHER_TYPE = b"XY" + build_message(sequence=1)[2:]  # another message type: another magic
BROKEN = build_message(sequence=1)[:12]  # the magic is right, the rest is cut off


def _packet(payload: bytes, seconds: float = 0) -> RawPacket:
    return RawPacket(payload, NOW + timedelta(seconds=seconds), "192.0.2.1", 4000)


def test_the_places_of_the_id_checks() -> None:
    found = recognition(DEMO_SCHEMA)
    assert found.checks == [("header.magic", "44 4d")] and found.places == ["/types/header/seq/0"]


@pytest.mark.parametrize(("payload", "checks", "status"), [
    (build_message(sequence=1), CHECKS, DecodeStatus.DECODED),
    (OTHER_TYPE, CHECKS, DecodeStatus.UNMATCHED),
    (BROKEN, CHECKS, DecodeStatus.ERROR),
    (b"", CHECKS, DecodeStatus.ERROR),  # stopped before the ID check: cannot tell
    (OTHER_TYPE, frozenset(), DecodeStatus.ERROR),  # no ID checks: an error, as before
])
def test_status(demo_decoder: KaitaiDecoder, payload: bytes, checks: frozenset[str],
                status: DecodeStatus) -> None:
    result = process_packet(_packet(payload), demo_decoder, id_checks=checks)
    assert result.decode_status is status
    if status is DecodeStatus.UNMATCHED:
        assert result.technical_error is not None and result.partial_message is None
        assert result.technical_error.schema_path == "/types/header/seq/0"


def test_the_state_counts_unmatched_messages_and_shows_none(demo_decoder: KaitaiDecoder) -> None:
    now = [0.0]
    state = MonitorState(no_data_timeout=5, clock=lambda: now[0], id_checked=True)
    good = process_packet(_packet(build_message(sequence=7)), demo_decoder, id_checks=CHECKS)
    state.record_received(good.raw_packet)
    state.record_result(good)
    for seconds in range(1, 10):
        now[0] = seconds
        other = process_packet(_packet(OTHER_TYPE, seconds), demo_decoder, id_checks=CHECKS)
        state.record_received(other.raw_packet)
        state.record_result(other)
    snapshot = state.snapshot()
    assert snapshot.unmatched_count == 9 and snapshot.parse_error_count == 0
    assert snapshot.latest_error is None and not snapshot.latest_message_partial
    assert snapshot.latest_message is not None
    assert snapshot.latest_message.fields["header"].fields["sequence"] == 7  # type: ignore[union-attr]
    assert snapshot.received_count == 10
    # Only messages of another type for 9 s: NO DATA from this protocol.
    assert snapshot.no_data
    broken = process_packet(_packet(BROKEN, 9), demo_decoder, id_checks=CHECKS)
    state.record_result(broken)
    snapshot = state.snapshot()
    assert not snapshot.no_data and snapshot.parse_error_count == 1 and snapshot.latest_error is not None


def test_without_id_checks_every_datagram_is_data() -> None:
    now = [0.0]
    state = MonitorState(no_data_timeout=5, clock=lambda: now[0])
    now[0] = 4
    state.record_received(_packet(b"anything"))
    now[0] = 8
    assert not state.snapshot().no_data


def _demo_run(data_folder: Path, protocol: str = "demo", port: int | None = None):  # type: ignore[no-untyped-def]
    """The demo protocol on a free port of 127.0.0.1."""
    data = DataFolder(data_folder)
    data.ensure()
    return make_run(data, protocol, port, bind_ip="127.0.0.1")


def _send_all(apps: list[MonitorApp], payloads: list[bytes]) -> None:
    group = MonitorGroup(apps)
    group.start()
    try:
        host, port = apps[0].receiver.address
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sender:
            for payload in payloads:
                sender.sendto(payload, (host, port))
        assert wait_until(lambda: sum(app.state.snapshot().recording.written_count  # type: ignore[union-attr]
                                      for app in apps) == len(payloads), 60)
    finally:
        assert group.stop()


def test_messages_of_another_type_go_to_the_port_unmatched_session(data_folder: Path) -> None:
    """Alone on its port, a protocol with an ID check keeps only its own
    messages, numbered among themselves; the others go to port-<N>-unmatched."""
    apps, notes = create_apps([_demo_run(data_folder)])
    assert notes == []  # the demo protocol has an ID check
    demo, unmatched = apps
    assert unmatched.config.name.endswith("-unmatched") and unmatched.unmatched_port is not None
    payloads = [build_message(sequence=1), OTHER_TYPE, b"garbage", BROKEN, build_message(sequence=2)]
    _send_all(apps, payloads)
    own, other = SessionReader(demo.writer.session_directory), SessionReader(unmatched.writer.session_directory)
    # numbered among themselves: the decoded messages are #1 and #3, the broken one #2
    assert [entry.status for _, entry in own.entries()] == [Status.DECODED, Status.ERROR, Status.DECODED]
    assert [own.frame(n)[1] for n in range(3)] == [payloads[0], BROKEN, payloads[4]]
    assert [other.frame(n)[1] for n in range(2)] == [OTHER_TYPE, b"garbage"]
    reason = other.record(0)["error"]["message"]
    assert reason.startswith("the protocol on port ") and "demo: ValidationNotEqualError at byte 2" in reason
    snapshot = demo.state.snapshot()
    assert (snapshot.decoded_count, snapshot.parse_error_count, snapshot.unmatched_count) == (2, 1, 0)
    assert unmatched.state.snapshot().latest_payload == b"garbage"
    assert unmatched.state.snapshot().previous_payload == OTHER_TYPE


def test_an_unmatched_session_of_0_16_0_still_reads(data_folder: Path) -> None:
    """0.16.0 recorded messages of another type in the protocol's own session (status 3)."""
    app = MonitorApp.create(_demo_run(data_folder))  # alone: the 0.16.0 way
    payloads = [build_message(sequence=1), OTHER_TYPE, b"garbage", BROKEN, build_message(sequence=2)]
    _send_all([app], payloads)
    snapshot = app.state.snapshot()
    assert (snapshot.decoded_count, snapshot.parse_error_count, snapshot.unmatched_count) == (2, 1, 2)
    session = app.writer.session_directory
    assert session is not None
    reader = SessionReader(session)
    assert [entry.status for _, entry in reader.entries()] == [
        Status.DECODED, Status.UNMATCHED, Status.UNMATCHED, Status.ERROR, Status.DECODED]
    info = json.loads((session / "session.json").read_text(encoding="utf-8"))
    assert info["counters"]["unmatched"] == 2 and info["counters"]["errors"] == 1
    assert [reader.frame(n)[1] for n in range(len(payloads))] == payloads
    record = reader.record(1)
    assert record["decode_status"] == "unmatched" and record["error"]["kind"] == "ValidationNotEqualError"
    assert "partial_fields" not in record and "fields" not in record
    assert reader.record(3)["decode_status"] == "error"
    assert reader.anomaly(1) is not None and "unmatched" in reader.anomaly(1)  # type: ignore[operator]
    # Not anomalies: the review and the export of anomalies leave them out.
    assert [anomaly.message for anomaly in reader.anomalies()] == [3]
    assert main(["export", "demo", "--only-anomalies", "--jsonl"]) == EXIT_OK
    (out,) = (data_folder / "exports").iterdir()
    assert [json.loads(line)["decode_status"] for line in out.read_text(encoding="utf-8").splitlines()] == ["error"]


def _plain_protocol(data_folder: Path) -> None:
    """The demo protocol without its magic check in the schema ("plain"): no ID check."""
    data = DataFolder(data_folder)
    data.ensure()
    folder = data.protocol_folder("plain")
    (folder / "parser").mkdir(parents=True)
    (folder / "plain.ksy").write_text(DEMO_SCHEMA.read_text(encoding="utf-8").replace("contents: [0x44, 0x4d]", "size: 2"),
                                      encoding="utf-8")
    (folder / "parser" / "demo_protocol.py").write_bytes(Path(DEMO_PARSER_PATH).read_bytes())


def test_a_protocol_without_an_id_check_alone_on_its_port_is_selected(data_folder: Path) -> None:
    """D-42, Q-02: alone on its port, a protocol without an ID check
    keeps only the datagrams it reads to the end; the others go to port-<N>-unmatched, each
    with its reason. No note at start."""
    _plain_protocol(data_folder)
    run = _demo_run(data_folder, "plain")
    assert not recognition(run.schema).has_id  # type: ignore[arg-type]
    apps, notes = create_apps([run])
    assert notes == []  # before D-42: "plain: no ID check: messages of other types ... count as errors"
    plain, unmatched = apps
    assert unmatched.config.name == f"port-{run.port}-unmatched" and unmatched.unmatched_port == run.port
    longer = build_message(sequence=2) + b"abc"
    payloads = [build_message(sequence=1), longer, b"garbage", BROKEN, build_message(sequence=3)]
    _send_all(apps, payloads)
    own, other = SessionReader(plain.writer.session_directory), SessionReader(unmatched.writer.session_directory)
    assert [entry.status for _, entry in own.entries()] == [Status.DECODED, Status.DECODED]
    assert [own.frame(n)[1] for n in range(2)] == [payloads[0], payloads[4]]
    assert [other.frame(n)[1] for n in range(3)] == [longer, b"garbage", BROKEN]  # broken too: no ID check
    reasons = [other.record(n)["error"]["message"] for n in range(3)]
    assert reasons[0] == f"the protocol on port {run.port} does not read this datagram to its end (plain: 3 bytes left)"
    assert all("(plain: " in reason for reason in reasons)
    assert "EndOfStreamError" in reasons[2]
    snapshot = plain.state.snapshot()
    assert (snapshot.decoded_count, snapshot.parse_error_count, snapshot.unmatched_count) == (2, 0, 0)
    assert snapshot.latest_error is None  # no flicker: the latest message stays a plain message
    assert unmatched.state.snapshot().received_count == 3


def test_a_protocol_without_an_id_check_on_several_ports(data_folder: Path) -> None:
    """Each port has its own unmatched session, also for one protocol on two ports."""
    _plain_protocol(data_folder)
    data = DataFolder(data_folder)
    first, second = make_run(data, "plain", 5101), make_run(data, "plain", 5102)
    apps, notes = create_apps([first, second])
    assert notes == []
    assert [app.config.name for app in apps] == [first.name, second.name, "port-5101-unmatched",
                                                 "port-5102-unmatched"]
    assert [app.unmatched_port for app in apps] == [None, None, 5101, 5102]


def test_a_pattern_with_std_assert(tmp_path: Path) -> None:
    """The ID checks of an ImHex pattern (std::assert) tell its messages from others."""
    import shutil

    from hexpat2ksy.compiler import compile_python
    from sirr.decoding import load_parser_class
    from test_id_checks import PATTERN, _convert

    compiler = shutil.which("kaitai-struct-compiler")
    if compiler is None:
        pytest.skip("Kaitai Struct compiler is not installed")
    schema = tmp_path / "msg.ksy"
    schema.write_text(_convert(PATTERN).ksy, encoding="utf-8")
    compiled = compile_python(schema, compiler, tmp_path / "generated")
    assert compiled.ok, compiled.output
    decoder = KaitaiDecoder(load_parser_class(compiled.generated[0]), whole=True)
    checks = frozenset(recognition(schema).places)
    assert len(checks) == 5
    payload = b"WX" + bytes(4) + b"\x05" + b"\x10" + b"\x12\x34" + b"\xfd" + b"Z" + b"\x01" + b"\x00\x07"
    assert process_packet(_packet(payload), decoder, id_checks=checks).decode_status is DecodeStatus.DECODED
    # another kind (Meter = 1), another magic, another code: another type of message
    for index, wrong in ((6, b"\x01"), (0, b"X"), (9, b"\x00")):
        other = payload[:index] + wrong + payload[index + 1:]
        assert process_packet(_packet(other), decoder, id_checks=checks).decode_status is DecodeStatus.UNMATCHED
    # every ID check passed, then a value is missing: a broken message of this type
    assert process_packet(_packet(payload[:-1]), decoder, id_checks=checks).decode_status is DecodeStatus.ERROR


def test_the_viewer_has_an_unmatched_kind_off_at_first() -> None:
    from sirr.viewer import packaged_viewer

    page = packaged_viewer().decode("utf-8")
    assert '<button class="kind" id="kind-unmatched" aria-pressed="false" hidden' in page
    assert 'const STATUS = ["decoded", "warning", "error", "unmatched"];' in page
    assert "unmatched: false" in page


def test_the_terminal_counts_them() -> None:
    from conftest import make_snapshot
    from sirr.ui.plain import format_counters
    from sirr.ui.terminal import TerminalMonitor as MonitorScreen

    assert "Unmatched" not in MonitorScreen._render_counters(make_snapshot()).plain
    assert MonitorScreen._render_counters(make_snapshot(unmatched_count=1240)).plain.endswith("   Unmatched 1,240")
    assert format_counters(make_snapshot(unmatched_count=3)).find("unmatched=3") > 0


def test_passed_id_checks(demo_decoder: KaitaiDecoder) -> None:
    from sirr.core import passed_id_checks

    paths = ("header.magic",)
    decode = KaitaiDecoder(demo_decoder.parser_class, whole=True).decode
    assert passed_id_checks(decode(BROKEN), CHECKS, paths)
    assert passed_id_checks(decode(build_message(sequence=1) + b"\x00"), CHECKS, paths)  # bytes left
    assert not passed_id_checks(decode(OTHER_TYPE), CHECKS, paths)
    assert not passed_id_checks(decode(b"D"), CHECKS, paths)  # stopped inside the check
    assert not passed_id_checks(decode(build_message(sequence=1)), CHECKS, paths)  # decoded
    assert not passed_id_checks(decode(BROKEN), CHECKS, ())  # no ID checks


def test_the_order_of_the_selection() -> None:
    """D-07 as changed by D-17: whole with an ID check, broken after the ID checks,
    whole without an ID check; more than one at the first level that has any: ambiguous."""
    from sirr.core import select_protocol
    from sirr.decoding import DecodeResult, TechnicalError

    whole = DecodeResult(object(), None, 10, 10)  # type: ignore[arg-type]
    failed = DecodeResult(None, TechnicalError("EndOfStreamError", "x"), 10, 4)
    # meter (ID) broken after its ID check, status (no ID) reads it whole: meter's error
    chosen = select_protocol([failed, whole], [True, False], [True, False])
    assert (chosen.index, chosen.broken, chosen.ambiguous) == (0, True, False)
    # a whole read with an ID check still comes first
    assert select_protocol([failed, whole], [True, True], [True, False]).index == 1
    # two broken after their ID checks: ambiguous
    chosen = select_protocol([failed, failed], [True, True], [True, True])
    assert chosen.ambiguous and chosen.broken
    # failed before or at the ID check: nobody's
    assert select_protocol([failed], [True], [False]).index is None
    # without passed_id (the check before start): as before
    assert select_protocol([failed, whole], [True, False]).index == 1


def test_a_broken_message_on_a_shared_port_is_its_protocols_error(data_folder: Path) -> None:
    data = DataFolder(data_folder)
    demo = _demo_run(data_folder)
    # a protocol without an ID check on the same port, which reads nothing of the demo's
    folder = data.protocol_folder("other")
    (folder / "parser").mkdir(parents=True)
    (folder / "other.ksy").write_text(DEMO_SCHEMA.read_text(encoding="utf-8").replace("contents: [0x44, 0x4d]", "size: 2"),
                                      encoding="utf-8")
    (folder / "parser" / "demo_protocol.py").write_bytes(Path(DEMO_PARSER_PATH).read_bytes())
    apps, _ = create_apps([demo, _demo_run(data_folder, "other", demo.port)])
    demo, other, unmatched = apps
    _send_all(apps, [BROKEN])
    assert demo.state.snapshot().parse_error_count == 1
    assert other.state.snapshot().received_count == unmatched.state.snapshot().received_count == 0


def test_the_bytes_of_the_latest_unmatched_datagram() -> None:
    from sirr.ui.terminal import render_bytes

    assert render_bytes(None, None, 80, 10).plain == "Waiting for the first datagram..."
    text = render_bytes(bytes(range(20)), bytes([0, 1, 9]), 88, 10)
    lines = text.plain.splitlines()
    assert lines[0] == "Latest datagram: 20 bytes, bytes that differ from the one before in color"
    assert lines[1].startswith("000000  0x00 0x01 0x02 0x03") and lines[2].startswith("000010  0x10")
    colored = [text.plain[span.start:span.end] for span in text.spans if "yellow" in str(span.style)]
    assert colored[0] == "0x02" and len(colored) == 18  # byte 2 differs, 3-19 are new
    many = render_bytes(bytes(1000), None, 88, 4)
    assert many.plain.splitlines()[-1] == "... 952 more bytes (a larger terminal shows more)"
