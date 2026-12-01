"""The items of a grouped row of What changes (docs/DECISIONS.md, D-53 point 5): with group=1,
a ``[*]`` row lists the array members that changed (path, changes, first, last), the most
changed first (ties: the lower index first); the others are ``members`` less those listed.
A LiveSession gives the same (tests/test_live.py compares it with the files at each moment)."""
from __future__ import annotations

import re
from pathlib import Path
from typing import Any

import pytest

from sirr.decoding import KaitaiDecoder
from sirr.recording import SessionReader
from sirr.recording.changes import flatten
from sirr.recording.index import Status
from sirr.report import queries
from test_report import _change_session


@pytest.fixture
def session(tmp_path: Path, demo_decoder: KaitaiDecoder) -> Path:
    return _change_session(tmp_path / "recordings", demo_decoder)


def _oracle(reader: SessionReader, begin: int, end: int) -> dict[str, list[int]]:
    """Each message decoded on its own: the messages in which each array member changed."""
    changed: dict[str, list[int]] = {}
    previous = None
    for n in range(len(reader)):
        if reader.entry(n).status is Status.ERROR:
            continue
        leaves = flatten(reader.fields(n))
        if previous is not None and begin <= n < end:
            for path in {*previous, *leaves}:
                if "[" in path and (previous.get(path) != leaves.get(path)
                                    or type(previous.get(path)) is not type(leaves.get(path))):
                    changed.setdefault(path, []).append(n)
        previous = leaves
    return changed


def _indexes(path: str) -> tuple[int, ...]:
    return tuple(int(i) for i in re.findall(r"\[(\d+)\]", path))


@pytest.mark.parametrize(("begin", "end"), [(0, 40), (12, 30)])
def test_the_items_of_each_group_are_those_of_decoding_every_message(session: Path, begin: int, end: int) -> None:
    reader = SessionReader(session)
    summary = queries.change_summary(reader, begin, end, group=True)
    expected = _oracle(reader, begin, end)
    seen: dict[str, dict[str, Any]] = {}
    for row in summary["fields"]:
        if "[*]" not in row["path"]:
            assert "items" not in row, row["path"]
            continue
        items = row["items"]
        # only members that changed, of this row, at most its members
        assert all(item["changes"] > 0 for item in items), row["path"]
        assert all(re.sub(r"\[\d+\]", "[*]", item["path"]) == row["path"] for item in items)
        assert len(items) <= row["members"]
        # the most changed first, ties: the lower index first
        assert items == sorted(items, key=lambda i: (-i["changes"], _indexes(i["path"]))), row["path"]
        # a group changes in a message when one of its members does
        assert row["changes"] <= sum(item["changes"] for item in items)
        assert (row["changes"] == 0) == (not items)
        if items:
            assert row["first"] == min(item["first"] for item in items)
            assert row["last"] == max(item["last"] for item in items)
        seen.update({item["path"]: item for item in items})
    assert {p: (i["changes"], i["first"], i["last"]) for p, i in seen.items()} == \
        {p: (len(ns), ns[0], ns[-1]) for p, ns in expected.items()}


def test_the_demo_values(session: Path) -> None:
    rows = {row["path"]: row for row in queries.change_summary(SessionReader(session), group=True)["fields"]}
    value = rows["samples[*].value"]
    assert value["members"] == 3
    # samples[0].value is n // 5 (7 changes; message 15 is cut off), samples[1].value 8 at
    # message 33 (2 changes), samples[2] comes and goes (20 to 24: 2 changes)
    assert [(i["path"], i["changes"]) for i in value["items"]] == [
        ("samples[0].value", 7), ("samples[1].value", 2), ("samples[2].value", 2)]
    never = value["members"] - len(value["items"])
    assert never == 0
    assert rows["tags[*]"]["items"] and rows["tags[*]"]["members"] == 2


def test_not_grouped_no_items(session: Path) -> None:
    summary = queries.change_summary(SessionReader(session), group=False)
    assert not any("items" in row for row in summary["fields"])


def test_served_in_one_answer(session: Path) -> None:
    from sirr.report import ReportServer

    server = ReportServer(session.parent.parent)
    got = server.change_summary(session, None, None, True)
    assert any(row.get("items") for row in got["fields"])
