"""The send form uses the full width of its tab (src/forms.js STYLE).

A wide tab (VS Code zoomed out) kept the form at 1200px, so Start sending stood in the middle
with empty space on its right. The form now has no cap; what would stretch too far has its own
limit: the settings grid has three columns at most, a Fixed fields row about 820px.
"""

from __future__ import annotations

import re
from pathlib import Path

FORMS = Path(__file__).resolve().parents[1] / "vscode" / "src" / "forms.js"


def _rule(selector: str) -> str:
    """The declarations of the one CSS rule of `selector` in the forms' STYLE."""
    text = FORMS.read_text(encoding="utf-8")
    found = re.findall(rf"^{re.escape(selector)} \{{([^}}]*)\}}", text, flags=re.MULTILINE)
    assert len(found) == 1, f"{selector}: {len(found)} rules"
    return found[0]


def test_the_send_form_has_no_width_cap() -> None:
    assert "max-width" not in _rule(".form")
    assert "max-width: 1200px" not in FORMS.read_text(encoding="utf-8")


def test_start_sending_stays_on_the_right_when_the_top_line_wraps() -> None:
    assert "margin-left: auto" in _rule(".headacts")


def test_the_settings_grid_has_three_columns_at_most() -> None:
    grid = _rule(".fgrid")
    # a column is never under a third of the width (less two 9px gaps), nor wider than the form
    assert "repeat(auto-fit, minmax(min(100%, max(260px, (100% - 18px) / 3)), 1fr))" in grid


def test_a_fixed_fields_row_does_not_stretch() -> None:
    row = _rule(".setrow")
    assert "grid-template-columns: minmax(0, 2fr) minmax(90px, 1fr) auto" in row
    assert "max-width: 820px" in row
