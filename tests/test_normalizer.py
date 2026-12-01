from __future__ import annotations

from io import BytesIO

import pytest
from kaitaistruct import KaitaiStream, KaitaiStruct

from demo_messages import DemoSample, build_message, status_byte
from sirr.decoding import (
    EnumValue,
    KaitaiDecoder,
    NormalizationError,
    NormalizedStruct,
    normalize,
)


def _normalized(decoder: KaitaiDecoder, payload: bytes) -> NormalizedStruct:
    result = decoder.decode(payload)
    assert result.message is not None, result.error
    return normalize(result.message)


def _struct(value: object) -> NormalizedStruct:
    assert isinstance(value, NormalizedStruct)
    return value


def test_fields_follow_schema_order_with_instances_last(demo_decoder: KaitaiDecoder) -> None:
    message = _normalized(demo_decoder, build_message())
    assert message.type_name == "DemoProtocol"
    assert message.raw is None
    assert list(message.fields) == [
        "header",
        "status",
        "device_name",
        "extension",
        "num_samples",
        "samples",
        "num_tags",
        "tags",
        "is_heartbeat",
    ]


def test_absent_conditional_field_is_omitted(demo_decoder: KaitaiDecoder) -> None:
    message = _normalized(demo_decoder, build_message(version=1))
    assert "extension" not in message.fields


def test_nested_structures(demo_decoder: KaitaiDecoder) -> None:
    message = _normalized(demo_decoder, build_message(sequence=7, timestamp_ms=2**40 + 5))
    header = _struct(message.fields["header"])

    assert header.type_name == "Header"
    assert header.raw is None
    assert header.fields == {
        "magic": b"DM",
        "version": 2,
        "message_type": EnumValue(name="telemetry", value=1),
        "sequence": 7,
        "timestamp_ms": 2**40 + 5,
    }


@pytest.mark.parametrize(
    ("message_type", "expected"),
    [(1, EnumValue("telemetry", 1)), (3, EnumValue("heartbeat", 3)), (99, 99)],
)
def test_enum_names_and_values(
    demo_decoder: KaitaiDecoder, message_type: int, expected: object
) -> None:
    message = _normalized(demo_decoder, build_message(message_type=message_type))
    assert _struct(message.fields["header"]).fields["message_type"] == expected
    assert message.fields["is_heartbeat"] is (message_type == 3)


@pytest.mark.parametrize(
    ("mode", "active", "fault", "reserved", "expected_mode"),
    [
        (2, True, False, 5, EnumValue("running", 2)),
        (3, False, True, 2, EnumValue("fault", 3)),
        (0, False, False, 0, EnumValue("idle", 0)),
        (7, True, True, 7, 7),  # value outside the enum stays numeric
    ],
)
def test_msb_first_bitfields_with_raw_byte(
    demo_decoder: KaitaiDecoder,
    mode: int,
    active: bool,
    fault: bool,
    reserved: int,
    expected_mode: object,
) -> None:
    raw = status_byte(mode, active, fault, reserved)
    status = _struct(_normalized(demo_decoder, build_message(status=raw)).fields["status"])

    assert status.type_name == "StatusFlags"
    assert status.raw == bytes([raw])
    assert status.fields == {
        "mode": expected_mode,
        "active": active,
        "fault": fault,
        "reserved": reserved,
    }
    assert type(status.fields["active"]) is bool


def test_msb_first_bit_order_is_explicit(demo_decoder: KaitaiDecoder) -> None:
    # 001 1 0 011: LSB-first reading would yield mode=3 and reserved=1 instead.
    status = _struct(_normalized(demo_decoder, build_message(status=0b0011_0011)).fields["status"])
    assert status.fields == {
        "mode": EnumValue("standby", 1),
        "active": True,
        "fault": False,
        "reserved": 3,
    }


def test_dynamic_array_of_structures(demo_decoder: KaitaiDecoder) -> None:
    samples = (
        DemoSample(channel=1, kind=1, value=-123_456, x=1.5, y=-2.25),
        DemoSample(channel=2, kind=9, value=2**31 - 1, x=0.0, y=8.0),
        DemoSample(channel=3, kind=2, value=-(2**31), x=-0.5, y=0.25),
    )
    message = _normalized(demo_decoder, build_message(samples=samples))

    assert message.fields["num_samples"] == 3
    normalized = message.fields["samples"]
    assert isinstance(normalized, list) and len(normalized) == 3

    first = _struct(normalized[0])
    assert first.type_name == "Sample"
    assert first.fields["kind"] == EnumValue("temperature", 1)
    assert first.fields["value"] == -123_456
    position = _struct(first.fields["position"])
    assert position.type_name == "Vector"
    assert position.fields == {"x": 1.5, "y": -2.25}

    assert _struct(normalized[1]).fields["kind"] == 9
    assert _struct(normalized[1]).fields["value"] == 2**31 - 1
    assert _struct(normalized[2]).fields["value"] == -(2**31)


def test_dynamic_array_of_primitives(demo_decoder: KaitaiDecoder) -> None:
    message = _normalized(demo_decoder, build_message(tags=(1, 0x0203, 0xFFFF)))
    assert message.fields["num_tags"] == 3
    assert message.fields["tags"] == [1, 0x0203, 0xFFFF]


def test_empty_dynamic_arrays(demo_decoder: KaitaiDecoder) -> None:
    message = _normalized(demo_decoder, build_message(samples=(), tags=()))
    assert message.fields["num_samples"] == 0
    assert message.fields["samples"] == []
    assert message.fields["tags"] == []


@pytest.mark.parametrize(
    ("raw", "expected"),
    [(b"SENSOR01", "SENSOR01"), (b"AB", "AB"), (b"", "")],
)
def test_fixed_size_char_array(demo_decoder: KaitaiDecoder, raw: bytes, expected: str) -> None:
    message = _normalized(demo_decoder, build_message(device_name=raw))
    assert message.fields["device_name"] == expected


def test_normalized_message_is_independent_of_parser_objects(
    demo_decoder: KaitaiDecoder,
) -> None:
    message = _normalized(demo_decoder, build_message())

    def walk(value: object) -> None:
        assert not isinstance(value, (KaitaiStruct, KaitaiStream))
        if isinstance(value, NormalizedStruct):
            for field in value.fields.values():
                walk(field)
        elif isinstance(value, list):
            for item in value:
                walk(item)

    walk(message)


class _FakeStruct(KaitaiStruct):
    """Test double standing in for generated code; it parses nothing."""

    def __init__(self, **fields: object) -> None:
        super().__init__(KaitaiStream(BytesIO(b"")))
        self.__dict__.update(fields)


def test_failing_instance_is_a_normalization_error() -> None:
    class WithBrokenInstance(_FakeStruct):
        @property
        def broken(self) -> int:
            raise ZeroDivisionError("division by zero")

    with pytest.raises(NormalizationError) as exc_info:
        normalize(WithBrokenInstance(value=1))
    assert exc_info.value.error.kind == "ZeroDivisionError"
    assert exc_info.value.error.message == "WithBrokenInstance.broken: division by zero"


def test_unsupported_value_type_is_a_normalization_error() -> None:
    with pytest.raises(NormalizationError) as exc_info:
        normalize(_FakeStruct(items=[object()]))
    assert exc_info.value.error.kind == "UnsupportedValue"
    assert "_FakeStruct.items[0]" in exc_info.value.error.message


def test_raw_bytes_of_size_limited_array_elements() -> None:
    inner = [_FakeStruct(bit=True), _FakeStruct(bit=False)]
    outer = _FakeStruct(items=inner, _raw_items=[b"\x80", b"\x00"])
    items = normalize(outer).fields["items"]
    assert isinstance(items, list)
    assert [_struct(item).raw for item in items] == [b"\x80", b"\x00"]
