"""Two messages compared in the session tab (Ctrl+click a row, ⇄, Select for compare):
the pure helpers of media/session.js run in Node (skipped without it), and the page's wiring."""
from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

import pytest

VSCODE = Path(__file__).resolve().parents[1] / "vscode"
PAGE = VSCODE / "media" / "session.js"
NODE = shutil.which("node")


def _node(expr: str) -> object:
    script = f"const m = require({json.dumps(str(PAGE))}); console.log(JSON.stringify({expr}));"
    out = subprocess.run([NODE, "-e", script], capture_output=True, text=True, check=True, timeout=30)
    return json.loads(out.stdout)


@pytest.mark.skipif(NODE is None, reason="needs node")
def test_compare_leaves_counts_what_differs_and_what_only_the_other_has() -> None:
    now = {"a": 1, "mode": {"name": "run", "value": 2}, "items[0]": 5, "new": True}
    ref = {"a": 1, "mode": {"name": "idle", "value": 0}, "items[0]": 5, "items[1]": 7}
    assert _node(f"m.compareLeaves({json.dumps(now)}, {json.dumps(ref)})") == {"differ": 2, "only": ["items[1]"]}
    assert _node(f"m.compareLeaves({json.dumps(now)}, {json.dumps(now)})") == {"differ": 0, "only": []}


@pytest.mark.skipif(NODE is None, reason="needs node")
def test_compare_time() -> None:
    assert _node("[m.compareTime(1250000), m.compareTime(-4000), m.compareTime(0)]") == ["+1.250 s", "-0.004 s", "+0.000 s"]


def test_the_page_compares_on_ctrl_click_the_button_the_menu_and_ends_on_esc() -> None:
    page = PAGE.read_text(encoding="utf-8")
    assert "event.ctrlKey || event.metaKey" in page and "compareWith(Number(row.getAttribute" in page
    assert 'act === "compare"' in page and 'act === "compareOff"' in page
    assert 'name === "compare"' in page  # Select for compare, from the row's menu
    assert "if (S.cmp >= 0) { handled(); compareOff(); }" in page  # Esc ends it before the rule filter
    html = (VSCODE / "src" / "session.js").read_text(encoding="utf-8")
    assert 'id="cmpBtn" data-a="compare"' in html and '"sirr.session.compare":' in html
