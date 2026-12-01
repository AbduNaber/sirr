from __future__ import annotations

import pytest

from sirr.ui.keys import Key, parse_posix_input, parse_windows_key


@pytest.mark.parametrize(
    ("data", "keys"),
    [
        ("\x1b[A", [Key.UP]),
        ("\x1bOA", [Key.UP]),
        ("\x1b[B", [Key.DOWN]),
        ("k", [Key.UP]),
        ("j", [Key.DOWN]),
        ("\x1b[5~", [Key.PAGE_UP]),
        ("\x1b[6~", [Key.PAGE_DOWN]),
        ("\x1b[H", [Key.HOME]),
        ("\x1b[1~", [Key.HOME]),
        ("\x1b[F", [Key.END]),
        ("\x1b[4~", [Key.END]),
        (" ", [Key.TOGGLE]),
        ("\r", [Key.TOGGLE]),
        ("\n", [Key.TOGGLE]),
        ("e", [Key.EXPAND_ALL]),
        ("c", [Key.COLLAPSE_ALL]),
        ("q", [Key.QUIT]),
        ("Q", [Key.QUIT]),
        ("\t", [Key.NEXT_NODE]),
        ("\x1b[Z", [Key.PREVIOUS_NODE]),
        # docs/KEYS.md: n and N are the anomalies; . and , the changed fields.
        ("n", [Key.NEXT_ANOMALY]),
        ("N", [Key.PREVIOUS_ANOMALY]),
        (".", [Key.NEXT_CHANGE]),
        (",", [Key.PREVIOUS_CHANGE]),
        ("a", [Key.SAVED_ANOMALIES]),
    ],
)
def test_single_keys(data: str, keys: list[Key]) -> None:
    assert parse_posix_input(data) == keys


def test_multiple_keys_in_one_read() -> None:
    assert parse_posix_input("\x1b[B\x1b[Bjq") == [Key.DOWN, Key.DOWN, Key.DOWN, Key.QUIT]


def test_unknown_input_is_ignored() -> None:
    assert parse_posix_input("x\x1b\x1b[Yz") == []
    assert parse_posix_input("") == []


@pytest.mark.parametrize(
    ("first", "second", "key"),
    [
        ("\xe0", "H", Key.UP),
        ("\x00", "P", Key.DOWN),
        ("\xe0", "I", Key.PAGE_UP),
        ("\xe0", "Q", Key.PAGE_DOWN),
        ("\xe0", "G", Key.HOME),
        ("\xe0", "O", Key.END),
        ("\xe0", "M", None),
        (" ", None, Key.TOGGLE),
        ("\r", None, Key.TOGGLE),
        ("q", None, Key.QUIT),
        ("\t", None, Key.NEXT_NODE),
        ("\x00", "\x0f", Key.PREVIOUS_NODE),
        ("n", None, Key.NEXT_ANOMALY),
        ("N", None, Key.PREVIOUS_ANOMALY),
        (".", None, Key.NEXT_CHANGE),
        (",", None, Key.PREVIOUS_CHANGE),
        ("x", None, None),
    ],
)
def test_windows_keys(first: str, second: str | None, key: Key | None) -> None:
    assert parse_windows_key(first, second) == key
