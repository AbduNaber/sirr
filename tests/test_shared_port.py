"""Several configs on one UDP port (docs/DECISIONS.md, D-06 to D-08).

The selection of a datagram's protocol, the check before start, the shared port at
work (datagrams, sessions, switching, unmatched datagrams) and ``sirr run``.
"""

from __future__ import annotations

import queue
import shutil
import socket
import struct
from datetime import datetime, timezone
from pathlib import Path

import pytest

from conftest import free_udp_port, wait_until
from sirr.run.app import MonitorApp, MonitorGroup, StartupError, create_apps
from sirr.cli import EXIT_OK, main
from sirr.core import DecodedPacket, MonitorState, select_protocol
from sirr.decoding import DecodeResult, TechnicalError
from sirr.network import RawPacket
from sirr.protocols.add import add_protocol
from sirr.protocols.library import DataFolder
from sirr.recording import SessionReader
from sirr.run.shared import SharedPort, check_shared_port, unmatched_name

requires_compiler = pytest.mark.skipif(shutil.which("kaitai-struct-compiler") is None,
                                       reason="Kaitai Struct compiler is not installed")

METER = """#pragma endian big
struct Meter { u8 msg_id; std::assert(msg_id == 0x01, "not METER"); u32 time; s32 flow; s32 pressure; u16 level; };
Meter meter @ 0x00;
"""
STATUS = """#pragma endian big
struct Status { u32 counter; u16 mode; u16 voltage; u32 errors; u32 uptime; };
Status status @ 0x00;
"""
WEATHER = """#pragma endian big
struct Weather { char magic[2]; std::assert(magic == "WX", "not WEATHER"); u8 count; u16 readings[count]; };
Weather weather @ 0x00;
"""
# The same layout as STATUS, without an ID: SIRR cannot tell the two apart.
TWIN = STATUS.replace("Status", "Twin").replace("status", "twin")


def meter(n: int) -> bytes:
    return struct.pack(">BIiiH", 1, n, 100, -200, 5)


def status(n: int) -> bytes:
    return struct.pack(">IHHII", n, 1, 12, 0, n * 10)


def weather(n: int) -> bytes:
    return b"WX" + bytes([2]) + struct.pack(">HH", n, n + 1)


# The selection --------------------------------------------------------------------------


def _result(ok: bool = True, left: int = 0) -> DecodeResult:
    error = None if ok else TechnicalError("EndOfStreamError", "x", 4)
    return DecodeResult(object() if ok else None, error, 10 + left, 10)  # type: ignore[arg-type]


class TestSelection:
    def test_the_only_candidate_gets_it(self) -> None:
        selection = select_protocol([_result(False), _result(), _result(left=3)], [True, False, False])
        assert selection.index == 1 and not selection.ambiguous

    def test_bytes_left_or_an_error_is_no_candidate(self) -> None:
        assert select_protocol([_result(False), _result(left=1)], [False, False]).index is None

    def test_an_id_check_wins_over_no_id_check(self) -> None:
        selection = select_protocol([_result(), _result()], [False, True])
        assert selection.index == 1 and not selection.ambiguous

    def test_equal_candidates_go_to_the_first_and_are_ambiguous(self) -> None:
        selection = select_protocol([_result(), _result(False), _result(), _result()],
                                    [True, False, True, False])
        assert selection.index == 0 and selection.others == (2,)
        selection = select_protocol([_result(), _result()], [False, False])
        assert selection.index == 0 and selection.others == (1,)


class _FixedDecoder:
    def __init__(self, result: DecodeResult) -> None:
        self.result = result

    def decode(self, payload: bytes) -> DecodeResult:
        return self.result


def test_the_dispatcher_passes_the_decode_result_on_and_keeps_ambiguous_datagrams_apart() -> None:
    port = SharedPort("127.0.0.1", 0, 10)
    queues = [queue.Queue() for _ in range(3)]  # type: ignore[var-annotated]
    states = [MonitorState(no_data_timeout=5) for _ in range(3)]
    drops: list[RawPacket] = []
    a, b = _result(), _result(False)
    port.member("a", _FixedDecoder(a), None, queues[0], states[0], drops.append)  # type: ignore[arg-type]
    port.member("b", _FixedDecoder(b), None, queues[1], states[1], drops.append)  # type: ignore[arg-type]
    port.unmatched(queues[2], states[2], drops.append)
    packet = RawPacket(b"\x00" * 10, datetime.now(timezone.utc), "127.0.0.1", 9)
    port._dispatch(packet)
    item = queues[0].get_nowait()
    assert isinstance(item, DecodedPacket) and item.decoded is a and item.note is None  # not decoded again
    assert queues[1].empty() and states[0].snapshot().received_count == 1

    port._members[1].decoder = _FixedDecoder(_result())  # type: ignore[assignment]
    port._dispatch(packet)  # D-12: both read it, no ID check: it goes to neither
    assert queues[0].empty() and queues[1].empty()
    item = queues[2].get_nowait()
    assert item.decoded.error.kind == "Ambiguous"
    assert item.decoded.error.message == "a and b both read this datagram to its end, and no ID check decides"
    assert states[2].snapshot().received_count == 1
    assert states[0].snapshot().received_count == 1 and states[1].snapshot().received_count == 0

    port._members[0].decoder = _FixedDecoder(_result(False))  # type: ignore[assignment]
    port._members[1].decoder = _FixedDecoder(_result(left=2))  # type: ignore[assignment]
    port._dispatch(packet)
    item = queues[2].get_nowait()
    assert item.decoded.error.kind == "Unmatched"
    assert item.decoded.error.message == ("no protocol on port 0 reads this datagram to its end "
                                          "(a: EndOfStreamError at byte 4; b: 2 bytes left)")
    assert states[2].snapshot().received_count == 2 and not drops


# With compiled protocols -------------------------------------------------------------------


@pytest.fixture
def data(data_folder: Path) -> DataFolder:
    folder = DataFolder(data_folder)
    folder.ensure()
    return folder


def _add(data: DataFolder, tmp_path: Path, name: str, text: str, port: int) -> None:
    source = tmp_path / f"{name}.hexpat"
    source.write_text(text, encoding="utf-8")
    result = add_protocol(data, source, port=port)
    assert result.ok, result.lines
    _PORTS[name] = port


_PORTS: dict[str, int] = {}


def _runs(data: DataFolder, names: list[str]) -> list:  # type: ignore[type-arg]
    """The protocols on the port ``_add`` gave them, listening on 127.0.0.1."""
    from sirr.run.runspec import build_runs

    port = _PORTS[names[0]]
    data.settings_file.write_text("[network]\nbind_ip = 127.0.0.1\n", encoding="utf-8")
    return build_runs(data, names, [port], None, f"sirr run {' '.join(names)} --port {port}")


@requires_compiler
class TestWithProtocols:
    def test_the_check_before_start(self, data: DataFolder, tmp_path: Path) -> None:
        port = free_udp_port()
        for name, text in (("meter", METER), ("status", STATUS), ("weather", WEATHER), ("twin", TWIN)):
            _add(data, tmp_path, name, text, port)
        apps, notes = create_apps(_runs(data, ["meter", "status", "weather"]))
        assert [app.config.name for app in apps] == [f"meter@{port}", f"status@{port}", f"weather@{port}",
                                                     unmatched_name(port)]
        assert notes == []
        with pytest.raises(StartupError, match=(
                f"^status and twin share port {port}, and SIRR cannot tell them apart: a sample "
                r"message of status \(16 bytes\) is read to its end by twin too, and no ID check "
                r"decides. Add an ID check to status \(std::assert")):
            create_apps(_runs(data, ["meter", "status", "twin"]))

    def test_large_samples_find_an_overlap_that_small_ones_miss(self, data: DataFolder,
                                                                  tmp_path: Path) -> None:
        """A list of up to 3 one-byte items is never 5 bytes long; one of up to 20 can be."""
        port = free_udp_port()
        _add(data, tmp_path, "listed", "struct L { u8 count; u8 items[count]; }; L l @ 0;", port)
        _add(data, tmp_path, "five", "struct F { u8 a; u32 b; }; F f @ 0;", port)
        with pytest.raises(StartupError, match="^listed and five share port .* a sample message of "
                                               r"listed \(5 bytes\)"):
            create_apps(_runs(data, ["listed", "five"]))

    def test_sizes_that_can_be_equal_give_a_note(self) -> None:
        from sirr.protocols.recognition import Recognition

        result = check_shared_port(
            5000, ["a", "b", "c", "d"], [_FixedDecoder(_result(False))] * 4,  # type: ignore[list-item]
            [False, False, False, True], [None] * 4,
            [Recognition(fixed_size=16), Recognition(fixed_size=None), Recognition(fixed_size=20),
             Recognition(checks=[("kind", "1")], fixed_size=16)])
        assert result.problem is None
        assert [note for note in result.notes if "same size" in note] == [
            "a and b can have the same size and have no ID check: SIRR may not tell some datagrams "
            "apart (they are kept in port-5000-unmatched as Ambiguous)",
            "b and c can have the same size and have no ID check: SIRR may not tell some datagrams "
            "apart (they are kept in port-5000-unmatched as Ambiguous)",
        ]

    def test_the_check_reads_each_schema_once(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """Not once for each sample: reading a large schema 30 times made sirr run wait."""
        import sirr.send.ksy_sample as ksy_sample
        import sirr.protocols.schema as schema_module
        from conftest import PROJECT_ROOT

        reads: list[Path] = []
        real = schema_module.read_schema

        def counted(path: Path) -> dict:  # type: ignore[type-arg]
            reads.append(path)
            return real(path)

        monkeypatch.setattr(schema_module, "read_schema", counted)
        monkeypatch.setattr(ksy_sample, "read_schema", counted)
        demo = PROJECT_ROOT / "schemas" / "demo" / "demo_protocol.ksy"
        result = check_shared_port(5000, ["a", "b"], [_FixedDecoder(_result(False))] * 2,  # type: ignore[list-item]
                                   [False, False], [demo, demo])
        assert result.problem is None
        assert reads == [demo, demo]

    def test_the_check_skips_a_protocol_without_a_schema(self) -> None:
        result = check_shared_port(5000, ["a", "b"], [_FixedDecoder(_result())] * 2,  # type: ignore[list-item]
                                   [False, False], [None, None])
        assert result.problem is None
        assert result.notes == ("a: its schema (.ksy) was not found; it was not checked",
                                "b: its schema (.ksy) was not found; it was not checked")

    def test_datagrams_sessions_and_a_switch(self, data: DataFolder, tmp_path: Path) -> None:
        port = free_udp_port()
        for name, text in (("meter", METER), ("status", STATUS), ("weather", WEATHER)):
            _add(data, tmp_path, name, text, port)
        apps, _ = create_apps(_runs(data, ["meter", "status", "weather"]))
        meter_app, status_app, weather_app, unmatched = apps
        group = MonitorGroup(apps)
        group.start()
        sender = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        try:
            for n in range(5):
                for payload in (meter(n), status(n), weather(n)):
                    sender.sendto(payload, ("127.0.0.1", port))
            sender.sendto(b"\x09" * 40, ("127.0.0.1", port))  # no protocol reads it
            sender.sendto(struct.pack(">BIiiH", 2, 0, 0, 0, 0) + b"\x00", ("127.0.0.1", port))
            assert wait_until(lambda: sum(app.state.snapshot().received_count for app in apps) == 17, 30)
            first = [app.writer.session_directory for app in apps]
            ended = group.switch_sessions()
            assert ended == first
            sender.sendto(weather(9), ("127.0.0.1", port))
            assert wait_until(lambda: weather_app.state.snapshot().received_count == 1, 30)
        finally:
            sender.close()
            assert group.stop()
        counts = [len(SessionReader(session)) for session in first]  # type: ignore[arg-type]
        assert counts == [5, 6, 5, 1]  # a 16-byte datagram whose meter ID is wrong is a status
        reader = SessionReader(first[3])  # type: ignore[arg-type]
        record = reader.record(0)
        assert record["decode_status"] == "error" and record["error"]["kind"] == "Unmatched"
        assert record["payload_size"] == 40
        assert "meter: ValidationNotEqualError at byte 1" in record["error"]["message"]
        assert reader.info is not None and reader.info["unmatched_port"] == port
        assert len(SessionReader(weather_app.writer.session_directory)) == 1  # type: ignore[arg-type]
        assert unmatched.unmatched_port == port and meter_app.unmatched_port is None
        assert status_app.state.snapshot().received_count == 0  # counted for the new session

    def test_sirr_run_shares_the_port(self, data: DataFolder, tmp_path: Path,
                                      capsys: pytest.CaptureFixture[str],
                                      monkeypatch: pytest.MonkeyPatch) -> None:
        port = free_udp_port()
        for name, text in (("meter", METER), ("weather", WEATHER)):
            _add(data, tmp_path, name, text, port)
        monkeypatch.setattr(MonitorGroup, "run_until_stopped", lambda self, presenter: self.stop())
        data.settings_file.write_text("[network]\nbind_ip = 127.0.0.1\n", encoding="utf-8")
        assert main(["run", "meter", "weather", "--port", str(port)]) == EXIT_OK
        out = capsys.readouterr().out
        assert f"Port {port} is shared by meter, weather: SIRR selects the protocol of each datagram" in out
        assert f"Unmatched datagrams of port {port} (other message types: no protocol takes them)" in out


def test_a_datagram_with_bytes_left_is_rejected_with_their_number() -> None:
    from sirr.core import rejection
    from sirr.decoding import BYTES_LEFT

    result = DecodeResult(None, TechnicalError(BYTES_LEFT, "4 bytes left: ...", 12), 16, 12)
    assert rejection(result) == "4 bytes left"


def test_run_no_longer_names_other_protocols_of_the_port(
    data: DataFolder, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch,
) -> None:
    """D-20, rule 7: no file knows the port of a protocol, so there is nothing to name (D-11 ends)."""
    monkeypatch.setattr(MonitorApp, "start", lambda self: None)
    monkeypatch.setattr(MonitorApp, "run_until_stopped", lambda self, presenter: True)
    # demo has an ID check: its port gets an unmatched monitor too, so two run as a group
    monkeypatch.setattr(MonitorGroup, "start", lambda self: None)
    monkeypatch.setattr(MonitorGroup, "run_until_stopped", lambda self, presenter: True)
    (data.recordings / "demo_with_rule@5000").mkdir()
    assert main(["run", "demo", "--port", "5000"]) == EXIT_OK
    out = capsys.readouterr().out
    assert "Note:" not in out and "also uses port" not in out
    assert "Run: demo@5000" in out and "Unmatched datagrams of port 5000" in out


def test_a_shared_app_is_a_normal_app_without_sharing(data: DataFolder) -> None:
    from conftest import make_run

    app = MonitorApp.create(make_run(data, "demo", 5000))
    assert app.unmatched_port is None and app.worker.decoder is not None
