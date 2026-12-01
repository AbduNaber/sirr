from __future__ import annotations

from sirr.decoding import NormalizedStruct
from sirr.ui.rows import Row, build_rows
from sirr.ui.view import ViewState


def _message(items: int = 3, extra: bool = False) -> NormalizedStruct:
    fields: dict[str, object] = {
        "first": 1,
        "items": list(range(items)),
        "last": 2,
    }
    if extra:
        fields = {"extra": 0, **fields}
    return NormalizedStruct("Root", fields)  # type: ignore[arg-type]


def _rows(view: ViewState, message: NormalizedStruct) -> list[Row]:
    rows = build_rows(message, view.is_collapsed)
    view.sync(rows)
    return rows


def _cursor_path(view: ViewState, rows: list[Row]) -> tuple[object, ...]:
    return rows[view.cursor].path


def test_arrays_longer_than_threshold_start_collapsed() -> None:
    view = ViewState(collapse_threshold=3)
    assert view.is_collapsed(("a",), 3) is False
    assert view.is_collapsed(("a",), 4) is True


def test_toggle_at_cursor_and_ignore_non_arrays() -> None:
    view = ViewState(collapse_threshold=1)
    rows = _rows(view, _message())
    view.toggle_at_cursor(rows)  # cursor on "first": nothing happens
    assert len(_rows(view, _message())) == len(rows)

    view.move(1, rows)
    assert _cursor_path(view, rows) == ("items",)
    view.toggle_at_cursor(rows)
    expanded = _rows(view, _message())
    assert [row.path for row in expanded] == [
        ("first",), ("items",), ("items", 0), ("items", 1), ("items", 2), ("last",),
    ]
    view.toggle_at_cursor(expanded)
    assert len(_rows(view, _message())) == 3


def test_expand_all_and_collapse_all_override_individual_toggles() -> None:
    view = ViewState(collapse_threshold=1)
    rows = _rows(view, _message())
    view.move(1, rows)
    view.toggle_at_cursor(rows)

    view.collapse_all()
    assert len(_rows(view, _message())) == 3
    assert view.is_collapsed(("short",), 1) is True

    view.expand_all()
    assert len(_rows(view, _message(items=100))) == 1 + 1 + 100 + 1


def test_cursor_follows_its_field_when_rows_move() -> None:
    view = ViewState(collapse_threshold=10)
    rows = _rows(view, _message())
    view.move(5, rows)
    assert _cursor_path(view, rows) == ("last",)

    rows = _rows(view, _message(items=5, extra=True))
    assert _cursor_path(view, rows) == ("last",)


def test_cursor_moves_to_parent_when_its_row_disappears() -> None:
    view = ViewState(collapse_threshold=10)
    rows = _rows(view, _message())
    view.move(3, rows)
    assert _cursor_path(view, rows) == ("items", 1)

    view.collapse_all()
    rows = _rows(view, _message())
    assert _cursor_path(view, rows) == ("items",)


def test_move_is_clamped() -> None:
    view = ViewState(collapse_threshold=10)
    rows = _rows(view, _message())
    view.move(-5, rows)
    assert view.cursor == 0
    view.move(100, rows)
    assert view.cursor == len(rows) - 1


def test_visible_range_scrolls_with_cursor() -> None:
    view = ViewState(collapse_threshold=1000)
    rows = _rows(view, _message(items=50))
    assert view.visible_range(len(rows), 10) == (0, 10)

    view.move(15, rows)
    assert view.visible_range(len(rows), 10) == (6, 16)
    view.move(-12, rows)
    assert view.visible_range(len(rows), 10) == (3, 13)
    view.move(1000, rows)
    assert view.visible_range(len(rows), 10) == (len(rows) - 10, len(rows))


def test_visible_range_with_few_rows() -> None:
    view = ViewState(collapse_threshold=10)
    rows = _rows(view, _message())
    view.move(4, rows)
    assert view.visible_range(len(rows), 50) == (0, len(rows))
    assert view.visible_range(0, 50) == (0, 0)


def test_empty_rows() -> None:
    view = ViewState(collapse_threshold=10)
    view.sync([])
    view.move(1, [])
    view.toggle_at_cursor([])
    assert view.cursor == 0
