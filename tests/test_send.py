"""sirr send: protocols and their rules, --invalid, --truncate, --set, --save (D-20: --port)."""

from __future__ import annotations

import random
import socket
from datetime import datetime, timezone
from pathlib import Path

import pytest

from conftest import PROJECT_ROOT
from sirr.cli import EXIT_CONFIG_ERROR, EXIT_OK, main
from sirr.core import DecodeStatus, Rule, RuleEvaluator, load_rules, process_packet
from sirr.decoding import KaitaiDecoder, load_parser_class
from sirr.network import RawPacket
from sirr.send.ksy_sample import KsySampleGenerator, Leaf
from sirr.protocols.library import DataFolder
from sirr.send.send_rules import RuleValues
from sirr.send.sender import MessageSource

DEMO = PROJECT_ROOT / "schemas" / "demo"
RULES = "\n[status.mode]\nexpected = idle, running\n\n[samples[*].value]\nmin = -400\nmax = 400\n\n" \
        "[header.sequence]\nnever_decreases = true\n"


@pytest.fixture
def data(data_folder: Path) -> DataFolder:
    folder = DataFolder(data_folder)
    folder.ensure()
    with folder.rules_path("demo").open("a", encoding="utf-8") as file:
        file.write(RULES)
    return folder


def _source(data: DataFolder, invalid: int = 0, truncate: int = 0, fixed=None, seed: int = 4):
    rules = load_rules(data.rules_path("demo"))
    values = RuleValues(rules, random.Random(seed), fixed=list(fixed or {}))
    generator = KsySampleGenerator(DEMO / "demo_protocol.ksy", 3, seed, fixed, values)
    decoder = KaitaiDecoder(load_parser_class(DEMO / "generated" / "demo_protocol.py"))
    return MessageSource(generator, values, rules, decoder, invalid, truncate, seed), rules, decoder


def test_the_monitor_sees_exactly_what_send_reports(data: DataFolder) -> None:
    source, rules, decoder = _source(data, invalid=10, truncate=25)
    monitor = RuleEvaluator(rules)  # a monitor of its own, as sirr run has
    now = datetime(2026, 11, 12, tzinfo=timezone.utc)
    for message, _ in zip(source, range(200), strict=False):
        result = process_packet(RawPacket(message.payload, now, "127.0.0.1", 4000), decoder, monitor)
        warnings = [str(w) for w in result.warnings]
        if message.kind == "truncated":
            assert result.decode_status is DecodeStatus.ERROR
        elif message.kind == "invalid":
            assert len(warnings) == 1 and message.note == warnings[0], (message.number, warnings)
        else:
            assert warnings == [] and message.note is None, (message.number, warnings)
    assert monitor.unmatched == ()


def test_every_rule_kind_gets_broken_in_turn(data: DataFolder) -> None:
    source, _, _ = _source(data, invalid=1)
    notes = [m.note for m, _ in zip(source, range(9), strict=False)]
    assert any("expected one of idle, running" in n for n in notes)
    assert any("below minimum -400" in n or "above maximum 400" in n for n in notes)
    assert any("went back from" in n for n in notes[1:])


def test_set_wins_over_rules_and_invalid(data: DataFolder) -> None:
    source, _, _ = _source(data, invalid=1, fixed={("status", "mode"): "running"})
    notes = []
    for message, _ in zip(source, range(12), strict=False):
        assert message.fields["status"]["mode"] == 2
        notes.append(message.note or "")
    assert not any("status.mode" in note for note in notes)  # its rule is never the broken one
    assert all(notes)  # the other rules are


def test_values_follow_the_rules() -> None:
    rules = [Rule(("v",), minimum=10, maximum=12), Rule(("e",), expected=("idle", "2")),
             Rule(("t",), never_decreases=True), Rule(("b",), expected=("true",))]
    values = RuleValues(rules, random.Random(1))
    leaf = lambda name, kind="integer", **kw: Leaf((name,), kind, "u1", 0, 255, **kw)  # noqa: E731
    enum = leaf("e", "enum", enum_values=(0, 1, 2), enum_names=(("idle", 0), ("standby", 1), ("running", 2)))
    previous = -1
    for _ in range(50):
        values.start(None)
        assert 10 <= values(leaf("v")) <= 12
        assert values(enum) in (0, 2)
        assert values(leaf("b", "boolean")) is True
        t = values(leaf("t"))
        assert t >= previous
        previous = t
        values.commit()
        assert values(leaf("free")) is None
    for index, expected in [(0, (9, 13)), (1, (1,)), (3, (False,))]:
        values.start(index)
        name = "v" if index == 0 else "e" if index == 1 else "b"
        value = values(enum if name == "e" else leaf(name, "boolean" if name == "b" else "integer"))
        assert value in expected and values.broken == (name,)


def test_send_a_protocol_to_a_port(data: DataFolder, capsys: pytest.CaptureFixture[str]) -> None:
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as receiver:
        receiver.bind(("127.0.0.1", 0))
        port = receiver.getsockname()[1]
        receiver.settimeout(30)
        assert main(["send", "demo", "--port", str(port), "--count", "20", "--rate", "1000", "--invalid", "5",
                     "--truncate", "7", "--seed", "1", "--keep"]) == EXIT_OK
        payloads = [receiver.recv(4096) for _ in range(20)]
    out = capsys.readouterr().out
    assert f"Sending demo messages to 127.0.0.1:{port}, following demo.rules.ini (3 rules)." in out
    assert "Every 5th message breaks one rule." in out and "Every 7th message is cut short." in out
    assert "Sent 20 datagrams, 4 breaking a rule, 2 cut short." in out
    saved = sorted((data.root / "sent" / f"demo@{port}").iterdir())
    assert len(saved) == 1 and len(list(saved[0].glob("*.bin"))) == 20 and f"Saved in {saved[0]}" in out
    assert len(payloads) == 20


def test_send_with_another_rules_file(data: DataFolder, capsys: pytest.CaptureFixture[str]) -> None:
    data.rules_path("demo", "bench").write_text("[num_tags]\nmax = 1\n", encoding="utf-8")
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as receiver:
        receiver.bind(("127.0.0.1", 0))
        port = receiver.getsockname()[1]
        receiver.settimeout(30)
        assert main(["send", "demo", "--port", str(port), "--rules", "bench", "--count", "2", "--rate", "1000",
                     "--invalid", "2", "--seed", "1"]) == EXIT_OK
        assert len([receiver.recv(4096) for _ in range(2)]) == 2
    assert "following bench.rules.ini (1 rule)" in capsys.readouterr().out


def test_send_errors(data: DataFolder, tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    data.rules_path("demo").write_text("; nothing switched on\n", encoding="utf-8")
    assert main(["send", "demo", "--port", "5999", "--invalid", "10", "--count", "1"]) == EXIT_CONFIG_ERROR
    err = capsys.readouterr().err  # refused, with why and --wild
    assert "demo has no active rules, so --invalid has no rule to break" in err and "--wild" in err and "sirr rules edit demo" in err
    assert main(["send", "nothing", "--port", "5999"]) == EXIT_CONFIG_ERROR
    assert "no protocol 'nothing'" in capsys.readouterr().err
    assert main(["send", "demo", "--port", "5999", "--rules", "other"]) == EXIT_CONFIG_ERROR
    assert "demo has no rules file 'other'" in capsys.readouterr().err
    with pytest.raises(SystemExit):
        main(["send", "demo"])
    assert "--port" in capsys.readouterr().err
    with pytest.raises(SystemExit):
        main(["send", str(DEMO / "demo_protocol.ksy"), "--port", "5999", "--invalid", "3"])
    assert "--invalid needs a protocol with rules" in capsys.readouterr().err


def test_send_refuses_a_message_larger_than_a_datagram_at_once(
        data: DataFolder, capsys: pytest.CaptureFixture[str]) -> None:
    """The message is refused as soon as it is larger (40 aisles of 40 shelves of 40 parcels would be
    about 256,000 bytes), so the text names the limit, not its size."""
    import time

    began = time.perf_counter()
    assert main(["send", str(DEMO / "nested_bitfields.ksy"), "--port", "5999", "--count", "1",
                 "--set", "aisle_count=40", "--set", "aisles[*].shelf_count=40",
                 "--set", "aisles[*].shelves[*].parcel_count=40"]) == EXIT_CONFIG_ERROR
    assert time.perf_counter() - began < 10
    assert ("sirr: nested_bitfields.ksy: the message is larger than 65,507 bytes (the most a UDP datagram "
            "holds); use --max-count or --set to make arrays smaller") in capsys.readouterr().err


def test_send_from_files(data: DataFolder, capsys: pytest.CaptureFixture[str]) -> None:
    for path in (DEMO / "demo_protocol.ksy", PROJECT_ROOT / "tests" / "fixtures" / "imhex" / "telemetry_message.hexpat"):
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as receiver:
            receiver.bind(("127.0.0.1", 0))
            receiver.settimeout(30)
            assert main(["send", str(path), "--port", str(receiver.getsockname()[1]), "--count", "3",
                         "--rate", "1000", "--truncate", "2"]) == EXIT_OK
            assert len([receiver.recv(4096) for _ in range(3)]) == 3
        assert "Sent 3 datagrams, 1 cut short." in capsys.readouterr().out


def test_never_decreases_on_a_u8_field_stays_exact() -> None:
    """Values of a u8 field are beyond what a float holds exactly: kept as int, a counter
    near 2**62 never goes back (it did by rounding before 0.16.1)."""
    rules = [Rule(("t",), never_decreases=True)]
    values = RuleValues(rules, random.Random(5))
    leaf = Leaf(("t",), "integer", "u8", 0, 2**64 - 1)
    previous = -1
    for _ in range(200):
        values.start(None)
        value = values(leaf)
        assert isinstance(value, int) and value >= previous, (value, previous)
        previous = value
        values.commit()


def test_steady_values(data: DataFolder) -> None:
    """D-18: as a device sends. A counter counts by one, a number with limits moves by small
    steps, most other fields keep their value; the text field keeps its value too."""
    source, rules, decoder = _source(data, seed=8)
    messages = [message.fields for message, _ in zip(source, range(200), strict=False)]
    sequences = [fields["header"]["sequence"] for fields in messages]
    assert all(b == a + 1 for a, b in zip(sequences, sequences[1:], strict=False))
    names = {fields["device_name"] for fields in messages}
    assert len(names) <= 4  # changes rarely
    versions = [fields["header"]["version"] for fields in messages]
    assert sum(1 for a, b in zip(versions, versions[1:], strict=False) if a != b) < 20
    first = [m["samples"][0]["value"] for m in messages if m["samples"]]
    jumps = [abs(b - a) for a, b in zip(first, first[1:], strict=False)]
    assert max(jumps) <= 800 // 50 + 1 or sum(1 for j in jumps if j > 17) < 10  # small steps


def test_wild_values(data: DataFolder) -> None:
    rules = load_rules(data.rules_path("demo"))
    values = RuleValues(rules, random.Random(8), wild=True)
    generator = KsySampleGenerator(DEMO / "demo_protocol.ksy", 3, 8, None, values)
    names = {generator.valid().fields["device_name"] for _ in range(20)}
    assert len(names) > 15  # a new random value every time
