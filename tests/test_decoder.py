from __future__ import annotations

import random
import re
from io import BytesIO

import pytest
from kaitaistruct import KaitaiStream, KaitaiStruct

from conftest import NESTED_PARSER_PATH, NESTED_PATTERN_PATH
from demo_messages import build_message
from hexpat2ksy.lexer import tokenize
from hexpat2ksy.parser import parse
from hexpat2ksy.sample import SampleGenerator
from sirr.decoding import (
    BYTES_LEFT,
    KaitaiDecoder,
    NormalizationError,
    NormalizedStruct,
    load_parser_class,
    normalize,
)


def test_valid_message_decodes(demo_decoder: KaitaiDecoder) -> None:
    payload = build_message()
    result = demo_decoder.decode(payload)

    assert result.ok
    assert result.error is None
    assert isinstance(result.message, demo_decoder.parser_class)
    assert result.payload_size == result.consumed_bytes == len(payload)
    assert result.trailing_bytes == 0


def test_big_endian_integers(demo_decoder: KaitaiDecoder) -> None:
    result = demo_decoder.decode(build_message(sequence=0x01020304, timestamp_ms=0x0A0B0C0D0E0F))
    assert result.message is not None
    assert result.message.header.sequence == 0x01020304
    assert result.message.header.timestamp_ms == 0x0A0B0C0D0E0F


def test_trailing_bytes_are_reported_without_failing(demo_decoder: KaitaiDecoder) -> None:
    """Sessions recorded before 0.12.2 are read this way: bytes left are ignored."""
    payload = build_message() + b"\x00\x01\x02"
    result = demo_decoder.decode(payload)
    assert result.ok
    assert result.trailing_bytes == 3


def test_bytes_left_are_an_error_when_the_whole_datagram_must_be_read(
    demo_parser_class: type[KaitaiStruct],
) -> None:
    decoder = KaitaiDecoder(demo_parser_class, whole=True)
    message = build_message()
    assert decoder.decode(message).ok
    result = decoder.decode(message + b"\x00\x01\x02")
    assert not result.ok and result.error is not None
    assert result.error.kind == BYTES_LEFT and result.error.offset == len(message)
    assert result.error.message == f"3 bytes left: the schema ends at byte {len(message)} of {len(message) + 3}"
    assert result.partial is not None and result.consumed_bytes == len(message)  # the fields read stay
    single = decoder.decode(message + b"\x00")
    assert single.error is not None and single.error.message.startswith("1 byte left:")


def test_empty_payload_is_a_technical_error(demo_decoder: KaitaiDecoder) -> None:
    result = demo_decoder.decode(b"")
    assert not result.ok
    assert result.message is None
    assert result.error is not None
    assert result.error.kind == "EndOfStreamError"
    assert result.error.offset == 0
    assert result.trailing_bytes == 0


def test_every_truncation_is_a_technical_error(demo_decoder: KaitaiDecoder) -> None:
    payload = build_message()
    for length in range(len(payload)):
        result = demo_decoder.decode(payload[:length])
        assert not result.ok, f"truncated to {length} bytes"
        assert result.error is not None and result.error.message


def test_invalid_magic_reports_schema_location(demo_decoder: KaitaiDecoder) -> None:
    result = demo_decoder.decode(build_message(magic=b"XX"))
    assert result.error is not None
    assert result.error.kind == "ValidationNotEqualError"
    assert result.error.schema_path == "/types/header/seq/0"
    assert result.error.offset == 2


def test_count_beyond_payload_is_a_technical_error(demo_decoder: KaitaiDecoder) -> None:
    payload = bytearray(build_message(samples=()))
    count_offset = len(payload) - 1 - 2 * 2 - 2  # before num_tags and two tags
    payload[count_offset : count_offset + 2] = b"\xff\xff"
    result = demo_decoder.decode(bytes(payload))
    assert not result.ok
    assert result.error is not None and result.error.kind == "EndOfStreamError"


def test_invalid_character_data_is_a_technical_error(demo_decoder: KaitaiDecoder) -> None:
    result = demo_decoder.decode(build_message(device_name=b"\xffBAD"))
    assert result.error is not None
    assert result.error.kind == "UnicodeDecodeError"


def test_lazy_instance_errors_are_reported_by_decode() -> None:
    class LazyFailure(KaitaiStruct):
        def __init__(self, _io: KaitaiStream) -> None:
            super().__init__(_io)

        def _fetch_instances(self) -> None:
            raise ValueError("instance outside payload")

    result = KaitaiDecoder(LazyFailure).decode(b"\x00")
    assert result.error is not None
    assert result.error.kind == "ValueError"
    assert result.error.message == "instance outside payload"


def test_random_and_mutated_payloads_never_raise(demo_decoder: KaitaiDecoder) -> None:
    rng = random.Random(1234)
    valid = build_message()
    payloads = [rng.randbytes(rng.randrange(0, 128)) for _ in range(500)]
    for _ in range(500):
        mutated = bytearray(valid)
        for _ in range(rng.randrange(1, 4)):
            mutated[rng.randrange(len(mutated))] = rng.randrange(256)
        payloads.append(bytes(mutated))

    for payload in payloads:
        result = demo_decoder.decode(payload)
        assert result.ok == (result.error is None) == (result.message is not None)
        if result.message is not None:
            try:
                normalize(result.message)
            except NormalizationError:
                pass


def test_decoder_matches_direct_parser_use(demo_parser_class: type[KaitaiStruct]) -> None:
    payload = build_message()
    reference = demo_parser_class(KaitaiStream(BytesIO(payload)))
    result = KaitaiDecoder(demo_parser_class).decode(payload)
    assert result.message is not None
    assert normalize(result.message) == normalize(reference)


@pytest.mark.parametrize("version", [1, 2])
def test_conditional_field_follows_schema(demo_decoder: KaitaiDecoder, version: int) -> None:
    result = demo_decoder.decode(build_message(version=version))
    assert result.message is not None
    assert hasattr(result.message, "extension") == (version >= 2)


def test_failed_decode_keeps_the_fields_read_before(demo_decoder: KaitaiDecoder) -> None:
    result = demo_decoder.decode(build_message(sequence=7)[:12])
    assert result.error is not None and result.error.kind == "EndOfStreamError"
    assert result.error.field_path == "header.timestamp_ms"
    assert result.partial is not None
    partial = normalize(result.partial, partial=True)
    header = partial.fields["header"]
    assert isinstance(header, NormalizedStruct)  # attached although not read completely
    assert header.fields["sequence"] == 7 and "timestamp_ms" not in header.fields
    assert "status" not in partial.fields


def test_partial_message_leaves_out_instances_it_cannot_compute(
    demo_decoder: KaitaiDecoder,
) -> None:
    result = demo_decoder.decode(build_message()[:3])  # message_type not read
    assert result.partial is not None and result.error is not None
    assert result.error.field_path == "header.message_type"
    partial = normalize(result.partial, partial=True)
    assert "is_heartbeat" not in partial.fields
    with pytest.raises(NormalizationError):
        normalize(result.partial)


def test_partial_tree_reaches_the_field_decoding_stopped_at() -> None:
    decoder = KaitaiDecoder(load_parser_class(NESTED_PARSER_PATH))
    pattern = parse(tokenize(NESTED_PATTERN_PATH.read_text()))
    for seed in range(10):
        payload = SampleGenerator(pattern, seed=seed, fixed={("aisle_count",): 2}).valid().payload
        result = decoder.decode(payload[: len(payload) * 2 // 3])
        assert result.error is not None and result.error.field_path is not None
        assert result.partial is not None
        node: object = normalize(result.partial, partial=True)
        *containers, last = re.findall(r"[A-Za-z_]\w*|\[\d+\]", result.error.field_path)
        for part in containers:  # every structure on the way was kept
            node = node[int(part[1:-1])] if part.startswith("[") else node.fields[part]  # type: ignore[index, attr-defined]
        if last.startswith("["):
            assert isinstance(node, list) and len(node) == int(last[1:-1])
        else:
            assert isinstance(node, NormalizedStruct) and last not in node.fields
