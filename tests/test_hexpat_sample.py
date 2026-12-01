"""Tests of the sample payload generator for ImHex patterns, and of the test sender using it."""

from __future__ import annotations

import itertools
import json
import shutil
import socket
from pathlib import Path

import pytest

import udp_test_sender
from conftest import NESTED_PARSER_PATH, NESTED_PATTERN_PATH, PROJECT_ROOT
from hexpat2ksy.compiler import compile_python
from hexpat2ksy.ksy import convert, kaitai_id
from hexpat2ksy.lexer import tokenize
from hexpat2ksy.parser import parse
from hexpat2ksy.sample import SampleError, SampleGenerator
from sirr.decoding import (
    EnumValue,
    KaitaiDecoder,
    NormalizedStruct,
    load_parser_class,
    normalize,
)

FIXTURES = PROJECT_ROOT / "tests" / "fixtures" / "imhex"
COMPILER = shutil.which("kaitai-struct-compiler")
requires_compiler = pytest.mark.skipif(
    COMPILER is None, reason="Kaitai Struct compiler is not installed"
)


def _generator(source: str, bit_order: str = "msb", seed: int = 1) -> SampleGenerator:
    return SampleGenerator(parse(tokenize(source)), bit_order, seed=seed)


def _decoder(source: str, bit_order: str, tmp_path: Path) -> KaitaiDecoder:
    assert COMPILER is not None
    schema = tmp_path / "draft.ksy"
    schema.write_text(convert(parse(tokenize(source)), "test.hexpat", bit_order).ksy)
    result = compile_python(schema, COMPILER, tmp_path / "generated")
    assert result.ok, result.output
    return KaitaiDecoder(load_parser_class(result.generated[0]))


def _plain(value: object) -> object:
    """Decoded values in the generator's form: Kaitai names, enums and bools as numbers."""
    if isinstance(value, NormalizedStruct):
        return {name: _plain(field) for name, field in value.fields.items()}
    if isinstance(value, list):
        return [_plain(item) for item in value]
    if isinstance(value, EnumValue):
        return value.value
    return int(value) if isinstance(value, bool) else value


def _kaitai_names(value: object) -> object:
    if isinstance(value, dict):
        return {kaitai_id(name): _kaitai_names(field) for name, field in value.items()}
    if isinstance(value, list):
        return [_kaitai_names(item) for item in value]
    return value


def _check_round_trip(generator: SampleGenerator, decoder: KaitaiDecoder, rounds: int = 40) -> None:
    for _ in range(rounds):
        sample = generator.valid()
        result = decoder.decode(sample.payload)
        assert result.message is not None, result.error
        assert result.trailing_bytes == 0
        assert _plain(normalize(result.message)) == _kaitai_names(sample.fields)
    for _ in range(rounds):
        sample = generator.invalid()
        assert not sample.valid
        assert not decoder.decode(sample.payload).ok


def test_samples_decode_with_the_shipped_nested_parser() -> None:
    decoder = KaitaiDecoder(load_parser_class(NESTED_PARSER_PATH))
    _check_round_trip(_generator(NESTED_PATTERN_PATH.read_text()), decoder, rounds=100)


@requires_compiler
@pytest.mark.parametrize(
    ("pattern", "bit_order"),
    [
        (NESTED_PATTERN_PATH, "lsb"),
        (FIXTURES / "supported_constructs.hexpat", "msb"),
        (FIXTURES / "telemetry_message.hexpat", "lsb"),
    ],
    ids=lambda value: value.stem if isinstance(value, Path) else value,
)
def test_samples_decode_with_the_converted_schema(
    tmp_path: Path, pattern: Path, bit_order: str
) -> None:
    source = pattern.read_text()
    _check_round_trip(_generator(source, bit_order), _decoder(source, bit_order, tmp_path))


def test_bits_are_packed_in_the_chosen_order() -> None:
    source = "bitfield B { a : 3; b : 5; c : 4; };\nstruct S { B b; u8 tail; };\nS s @ 0;"
    for bit_order in ("msb", "lsb"):
        sample = _generator(source, bit_order).valid()
        b = sample.fields["b"]
        assert isinstance(b, dict)
        if bit_order == "msb":
            first = b["a"] << 5 | b["b"]  # type: ignore[operator]
            second = b["c"] << 4  # type: ignore[operator]
        else:
            first = b["a"] | b["b"] << 3  # type: ignore[operator]
            second = b["c"]
        tail = sample.fields["tail"]
        assert sample.payload == bytes([first, second, tail])  # type: ignore[list-item]


def test_size_fields_stay_small() -> None:
    source = ("bitfield E { v : 4; };\nbitfield B { n : 64; E items[n]; };\n"
              "struct S { u32 count; B b[count]; };\nS s @ 0;")
    generator = SampleGenerator(parse(tokenize(source)), max_count=2, seed=3)
    for _ in range(20):
        fields = generator.valid().fields
        assert 0 <= fields["count"] <= 2  # type: ignore[operator]
        assert all(b["n"] <= 2 for b in fields["b"])  # type: ignore[index, union-attr]


def test_unsupported_constructs_raise() -> None:
    with pytest.raises(SampleError, match="no top-level placement"):
        _generator("struct S { u8 x; };")
    with pytest.raises(SampleError, match="line 1: .*not supported"):
        _generator("struct S { u8 x; match (x) { (1): u8 y; } };\nS s @ 0;").valid()
    with pytest.raises(SampleError, match="'missing' is not a field"):
        _generator("struct S { u8 data[missing]; };\nS s @ 0;").valid()


def test_same_seed_gives_same_samples() -> None:
    source = NESTED_PATTERN_PATH.read_text()
    first = [_generator(source, seed=7).valid().payload for _ in range(3)]
    assert first == [_generator(source, seed=7).valid().payload for _ in range(3)]
    generator = _generator(source, seed=7)
    assert len({generator.valid().payload for _ in range(5)}) == 5


def test_sender_sends_every_nth_pattern_payload_invalid() -> None:
    decoder = KaitaiDecoder(load_parser_class(NESTED_PARSER_PATH))
    generator = udp_test_sender.load_generator(NESTED_PATTERN_PATH, "msb", 2, seed=1)
    payloads = itertools.islice(udp_test_sender.pattern_payloads(generator, 3), 9)
    assert [decoder.decode(payload).ok for payload in payloads] == [True, True, False] * 3


def test_sender_reports_an_unusable_pattern(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    pattern = tmp_path / "bad.hexpat"
    pattern.write_text("struct S { u8 x; };")
    assert udp_test_sender.main(["--hexpat", str(pattern), "--count", "1"]) == 2
    assert "no top-level placement" in capsys.readouterr().err


def test_sender_saves_the_messages_it_sends(tmp_path: Path) -> None:
    save_dir = tmp_path / "samples"
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as receiver:
        receiver.bind(("127.0.0.1", 0))
        receiver.settimeout(30)
        port = receiver.getsockname()[1]
        assert udp_test_sender.main([
            "--hexpat", str(NESTED_PATTERN_PATH), "--port", str(port), "--count", "4",
            "--rate", "1000", "--invalid-every", "2", "--save", str(save_dir), "--seed", "5",
        ]) == 0
        received = [receiver.recv(65535) for _ in range(4)]

    assert len(list(save_dir.iterdir())) == 8  # only the messages sent
    decoder = KaitaiDecoder(load_parser_class(NESTED_PARSER_PATH))
    for number, payload in enumerate(received, start=1):
        stem = save_dir / f"sample-{number:06d}"
        assert stem.with_suffix(".bin").read_bytes() == payload
        details = json.loads(stem.with_suffix(".json").read_text())
        assert details["valid"] == (number % 2 == 1) and details["size"] == len(payload)
        result = decoder.decode(payload)
        assert result.ok == details["valid"]
        if result.message is not None:
            assert _plain(normalize(result.message)) == _kaitai_names(details["fields"])


def test_sender_refuses_to_save_into_a_used_directory(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    (tmp_path / "old.bin").write_bytes(b"x")
    with pytest.raises(SystemExit):
        udp_test_sender.main(["--hexpat", str(NESTED_PATTERN_PATH), "--save", str(tmp_path)])
    assert "must be an empty directory" in capsys.readouterr().err
    assert [path.name for path in tmp_path.iterdir()] == ["old.bin"]


def _nested(fixed: dict[tuple[str | int, ...], int], seed: int = 1) -> SampleGenerator:
    pattern = parse(tokenize(NESTED_PATTERN_PATH.read_text()))
    return SampleGenerator(pattern, max_count=0, seed=seed, fixed=fixed)


def test_fixed_sizes_give_messages_of_one_size() -> None:
    fixed = {("dock_count",): 2, ("aisle_count",): 1, ("aisles", 0, "shelf_count"): 3,
             ("aisles", 0, "shelves", "*", "parcel_count"): 5}
    samples = [_nested(fixed, seed).valid() for seed in range(5)]
    assert len({sample.payload for sample in samples}) == 5  # random values ...
    assert len({len(sample.payload) for sample in samples}) == 1  # ... of the same layout
    decoder = KaitaiDecoder(load_parser_class(NESTED_PARSER_PATH))
    message = normalize(decoder.decode(samples[0].payload).message)  # type: ignore[arg-type]
    assert len(message.fields["docks"]) == 2  # type: ignore[arg-type]
    [aisle] = message.fields["aisles"]  # type: ignore[misc]
    assert isinstance(aisle, NormalizedStruct)
    shelves = aisle.fields["shelves"]
    assert len(shelves) == 3  # type: ignore[arg-type]
    assert [len(shelf.fields["parcels"]) for shelf in shelves] == [5, 5, 5]  # type: ignore[union-attr]


def test_fixed_paths_with_wildcards_and_indexes() -> None:
    generator = _nested({("aisle_count",): 3, ("aisles", "*", "code"): 9, ("aisles", 1, "code"): 4})
    fields = generator.valid().fields
    assert [element["code"] for element in fields["aisles"]] == [9, 4, 9]  # type: ignore[index, union-attr]
    assert generator.unmatched() == []


def test_unmatched_and_unfitting_fixed_values() -> None:
    generator = _nested({("aisle_count",): 0, ("aisles", 0, "code"): 1, ("missing",): 1})
    generator.valid()
    assert generator.unmatched() == [("aisles", 0, "code"), ("missing",)]
    with pytest.raises(SampleError, match="dock_count = 64 does not fit dock_count .*0 to 63"):
        _nested({("dock_count",): 64}).valid()
    with pytest.raises(SampleError, match="more than a UDP datagram holds"):
        _nested({("aisle_count",): 1, ("aisles", 0, "shelf_count"): 40_000}).valid()


def test_sender_parses_fixed_values(capsys: pytest.CaptureFixture[str]) -> None:
    assert udp_test_sender.parse_fixed(["dock_count=2", " aisles[*].code = 0x10 "]) == {
        ("dock_count",): 2, ("aisles", "*", "code"): 16
    }
    for bad in ("dock_count", "1x=2", "dock_count=two"):
        with pytest.raises(ValueError, match="--set"):
            udp_test_sender.parse_fixed([bad])
    with pytest.raises(SystemExit):
        udp_test_sender.main(["--set", "dock_count=2"])
    assert "--save and --set need --hexpat" in capsys.readouterr().err


def test_sizes_read_from_a_member_struct_stay_small() -> None:
    generator = _generator("""
struct Header { u8 count; };
struct Message { Header header; u16 items[header.count]; };
Message message @ 0x00;
""")
    for _ in range(20):
        payload = generator.valid().payload
        assert payload[0] <= 3 and len(payload) == 1 + 2 * payload[0]
