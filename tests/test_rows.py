from __future__ import annotations

import math

import pytest

from demo_messages import DemoSample, build_message, status_byte
from sirr.decoding import EnumValue, KaitaiDecoder, NormalizedStruct, normalize
from sirr.ui.rows import Row, RowKind, build_rows, format_bytes, format_raw, format_value


def _never(path: object, length: int) -> bool:
    return False


def _always(path: object, length: int) -> bool:
    return True


def _by_path(rows: list[Row]) -> dict[tuple[object, ...], Row]:
    return {row.path: row for row in rows}


@pytest.fixture
def demo_message(demo_decoder: KaitaiDecoder) -> NormalizedStruct:
    payload = build_message(
        status=status_byte(mode=2, active=True, fault=False, reserved=5),
        samples=(DemoSample(channel=1, kind=1, value=-5, x=1.5, y=2.0),),
        tags=(7, 8),
    )
    result = demo_decoder.decode(payload)
    assert result.message is not None
    return normalize(result.message)


def test_rows_follow_schema_order_with_depth(demo_message: NormalizedStruct) -> None:
    rows = build_rows(demo_message, _never)
    assert [(row.depth, row.label) for row in rows] == [
        (0, "header"),
        (1, "magic"),
        (1, "version"),
        (1, "message_type"),
        (1, "sequence"),
        (1, "timestamp_ms"),
        (0, "status"),
        (1, "mode"),
        (1, "active"),
        (1, "fault"),
        (1, "reserved"),
        (0, "device_name"),
        (0, "extension"),
        (0, "num_samples"),
        (0, "samples"),
        (1, "[0]"),
        (2, "channel"),
        (2, "kind"),
        (2, "value"),
        (2, "position"),
        (3, "x"),
        (3, "y"),
        (0, "num_tags"),
        (0, "tags"),
        (1, "[0]"),
        (1, "[1]"),
        (0, "is_heartbeat"),
    ]


def test_row_kinds_and_values(demo_message: NormalizedStruct) -> None:
    rows = _by_path(build_rows(demo_message, _never))

    assert rows[("header",)].kind is RowKind.STRUCT
    assert rows[("header",)].type_name == "Header"
    assert rows[("header", "message_type")].value == "telemetry (1)"
    assert rows[("header", "magic")].value == "44 4d"
    assert rows[("status", "mode")].value == "running (2)"
    assert rows[("status", "active")].value == "true"
    assert rows[("device_name",)].value == "'SENSOR01'"
    assert rows[("samples", 0, "value")].value == "-5"
    assert rows[("samples", 0, "position", "x")].value == "1.5"
    assert rows[("samples",)].kind is RowKind.ARRAY
    assert rows[("samples",)].value == "1 item"
    assert rows[("tags",)].value == "2 items"
    assert rows[("tags", 1)].value == "8"


def test_bitfield_structure_shows_raw_byte(demo_message: NormalizedStruct) -> None:
    status = _by_path(build_rows(demo_message, _never))[("status",)]
    assert status.type_name == "StatusFlags"
    assert status.value == "raw 0x55 = 0b01010101"


def test_collapsed_arrays_hide_their_elements(demo_message: NormalizedStruct) -> None:
    rows = _by_path(build_rows(demo_message, _always))
    assert rows[("samples",)].collapsed
    assert rows[("tags",)].collapsed
    assert not any(len(path) > 1 and path[0] in ("samples", "tags") for path in rows)


def test_collapse_decision_receives_path_and_length(demo_message: NormalizedStruct) -> None:
    calls: list[tuple[object, int]] = []

    def is_collapsed(path: object, length: int) -> bool:
        calls.append((path, length))
        return False

    build_rows(demo_message, is_collapsed)
    assert calls == [(("samples",), 1), (("tags",), 2)]


def test_highlighted_rows(demo_message: NormalizedStruct) -> None:
    highlighted = frozenset({("header", "sequence"), ("status",), ("tags", 1)})
    rows = build_rows(demo_message, _never, highlighted)
    assert {row.path for row in rows if row.highlighted} == highlighted


def test_collapsed_array_is_highlighted_when_hidden_content_changed(
    demo_message: NormalizedStruct,
) -> None:
    highlighted = frozenset({("samples", 0, "position", "x")})
    expanded = _by_path(build_rows(demo_message, _never, highlighted))
    collapsed = _by_path(build_rows(demo_message, _always, highlighted))

    assert not expanded[("samples",)].highlighted
    assert expanded[("samples", 0, "position", "x")].highlighted
    assert collapsed[("samples",)].highlighted
    assert not collapsed[("tags",)].highlighted


@pytest.mark.parametrize(
    ("value", "text"),
    [
        (None, "-"),
        (True, "true"),
        (False, "false"),
        (0, "0"),
        (-42, "-42"),
        (2**64 - 1, "18446744073709551615"),
        (0.1, "0.1"),
        (1 / 3, "0.3333333"),
        (math.nan, "nan"),
        ("ab\x00", "'ab\\x00'"),
        (EnumValue("running", 2), "running (2)"),
        (b"\x01\xff", "01 ff"),
    ],
)
def test_format_value(value: object, text: str) -> None:
    assert format_value(value) == text  # type: ignore[arg-type]


def test_long_bytes_are_truncated() -> None:
    assert format_bytes(b"") == "(empty)"
    assert format_bytes(bytes(range(20))) == bytes(range(16)).hex(" ") + " ... (20 bytes)"


def test_format_raw() -> None:
    assert format_raw(b"\x80") == "raw 0x80 = 0b10000000"
    assert format_raw(b"\x12\x34") == "raw 0x1234 = 0b00010010 00110100"
    assert format_raw(bytes(8)) == "raw 00 00 00 00 00 00 00 00"


def test_warnings_are_attached_to_rows(demo_message: NormalizedStruct) -> None:
    warnings = {
        ("header", "version"): "2: expected 3",
        ("samples", 0, "value"): "-5: below minimum 0",
    }
    rows = _by_path(build_rows(demo_message, _never, warnings=warnings))
    assert rows[("header", "version")].warning == "2: expected 3"
    assert rows[("samples", 0, "value")].warning == "-5: below minimum 0"
    assert rows[("samples",)].warning is None
    assert sum(row.warning is not None for row in rows.values()) == 2


def test_collapsed_array_reports_hidden_warnings(demo_message: NormalizedStruct) -> None:
    warnings = {("samples", 0, "value"): "bad", ("samples", 0, "kind"): "bad"}
    rows = _by_path(build_rows(demo_message, _always, warnings=warnings))
    assert rows[("samples",)].warning == "2 warnings inside"
    assert rows[("tags",)].warning is None
