from __future__ import annotations

import math

import pytest

from demo_messages import DemoSample, build_message, status_byte
from sirr.core import HIGHLIGHT_STABLE_REFRESHES, FieldChangeTracker, HighlightTracker
from sirr.decoding import EnumValue, KaitaiDecoder, NormalizedStruct, normalize


def _struct(type_name: str = "Root", raw: bytes | None = None, **fields: object) -> NormalizedStruct:
    return NormalizedStruct(type_name=type_name, fields=fields, raw=raw)  # type: ignore[arg-type]


def _changes(previous: NormalizedStruct, current: NormalizedStruct) -> set[tuple[object, ...]]:
    tracker = FieldChangeTracker()
    assert tracker.update(previous) == set()
    return tracker.update(current)


def test_first_message_reports_no_changes() -> None:
    assert FieldChangeTracker().update(_struct(a=1)) == set()


def test_identical_messages_report_no_changes() -> None:
    message = _struct(a=1, b=[1, 2], c=_struct("Inner", raw=b"\x01", x=EnumValue("on", 1)))
    assert _changes(message, message) == set()


def test_changed_leaf_values() -> None:
    previous = _struct(a=1, b="x", c=_struct("Inner", x=EnumValue("on", 1), y=1.5))
    current = _struct(a=2, b="x", c=_struct("Inner", x=EnumValue("off", 0), y=1.5))
    assert _changes(previous, current) == {("a",), ("c", "x")}


def test_each_message_is_compared_with_the_previous_one_only() -> None:
    tracker = FieldChangeTracker()
    tracker.update(_struct(a=1, b=1))
    assert tracker.update(_struct(a=2, b=1)) == {("a",)}
    assert tracker.update(_struct(a=2, b=1)) == set()
    assert tracker.update(_struct(a=2, b=3)) == {("b",)}


def test_type_change_of_a_leaf_is_a_change() -> None:
    assert _changes(_struct(a=1), _struct(a=True)) == {("a",)}
    assert _changes(_struct(a=1), _struct(a=EnumValue("one", 1))) == {("a",)}


def test_nan_is_stable() -> None:
    assert _changes(_struct(a=math.nan), _struct(a=math.nan)) == set()
    assert _changes(_struct(a=1.0), _struct(a=math.nan)) == {("a",)}


def test_raw_bytes_change_marks_the_structure() -> None:
    previous = _struct(flags=_struct("Flags", raw=b"\x80", on=True, level=0))
    current = _struct(flags=_struct("Flags", raw=b"\x81", on=True, level=1))
    assert _changes(previous, current) == {("flags",), ("flags", "level")}


def test_array_growth_marks_array_and_new_elements() -> None:
    previous = _struct(items=[_struct("Item", v=1)])
    current = _struct(items=[_struct("Item", v=1), _struct("Item", v=2)])
    assert _changes(previous, current) == {("items",), ("items", 1), ("items", 1, "v")}


def test_array_shrink_marks_the_array() -> None:
    assert _changes(_struct(items=[1, 2, 3]), _struct(items=[1, 2])) == {("items",)}


def test_array_element_change() -> None:
    assert _changes(_struct(items=[1, 2, 3]), _struct(items=[1, 5, 3])) == {("items", 1)}


def test_new_conditional_field_is_marked_with_its_children() -> None:
    previous = _struct(a=1)
    current = _struct(a=1, extra=_struct("Extra", x=1))
    assert _changes(previous, current) == {("extra",), ("extra", "x")}


def test_structure_type_change_marks_whole_subtree() -> None:
    previous = _struct(body=_struct("Ping", seq=1))
    current = _struct(body=_struct("Pong", seq=1))
    assert _changes(previous, current) == {("body",), ("body", "seq")}


def test_decoded_demo_messages(demo_decoder: KaitaiDecoder) -> None:
    def decode(payload: bytes) -> NormalizedStruct:
        result = demo_decoder.decode(payload)
        assert result.message is not None
        return normalize(result.message)

    samples = (DemoSample(channel=1, kind=1, value=10), DemoSample(channel=2, kind=2, value=20))
    previous = decode(build_message(sequence=1, samples=samples))
    current = decode(
        build_message(
            sequence=2,
            samples=(samples[0], DemoSample(channel=2, kind=2, value=21)),
            status=status_byte(mode=3, active=True, fault=False, reserved=5),
        )
    )
    assert _changes(previous, current) == {
        ("header", "sequence"),
        ("samples", 1, "value"),
        ("status",),
        ("status", "mode"),
    }


class TestHighlightTracker:
    def test_highlight_expires_after_four_stable_refreshes(self) -> None:
        assert HIGHLIGHT_STABLE_REFRESHES == 4
        tracker = HighlightTracker()
        assert tracker.refresh({("a",)}) == {("a",)}
        for _ in range(3):
            assert tracker.refresh(set()) == {("a",)}
        assert tracker.refresh(set()) == frozenset()

    def test_new_change_restarts_the_countdown(self) -> None:
        tracker = HighlightTracker()
        tracker.refresh({("a",)})
        tracker.refresh(set())
        tracker.refresh(set())
        assert tracker.refresh({("a",)}) == {("a",)}
        for _ in range(3):
            assert ("a",) in tracker.refresh(set())
        assert tracker.refresh(set()) == frozenset()

    def test_paths_expire_independently(self) -> None:
        tracker = HighlightTracker()
        tracker.refresh({("a",)})
        tracker.refresh({("b",)})
        tracker.refresh(set())
        tracker.refresh(set())
        assert tracker.refresh(set()) == {("b",)}
        assert tracker.refresh(set()) == frozenset()

    @pytest.mark.parametrize("stable_refreshes", [1, 2, 7])
    def test_configurable_count(self, stable_refreshes: int) -> None:
        tracker = HighlightTracker(stable_refreshes)
        tracker.refresh({("a",)})
        for _ in range(stable_refreshes - 1):
            assert tracker.refresh(set()) == {("a",)}
        assert tracker.refresh(set()) == frozenset()
