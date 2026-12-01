"""Saved runs and saved sends (docs/DECISIONS.md, D-21 and D-28).

``<data folder>/saved/<name>.run`` and ``saved/<name>.send`` hold command
lines: the arguments of ``sirr run`` or ``sirr send`` after the command word,
one line each (``meter status --port 5005``). A saved file holds command lines,
never keys: a new need is first a flag, and then a line can hold it with no
other change. Lines are written with ``shlex.join`` and read with
``shlex.split`` in POSIX mode on every platform; a word never holds a space or
a path, so the quoting of Windows paths never comes up. One name space:
``lab`` is a saved run or a saved send, not both.
"""

from __future__ import annotations

import shlex
from collections.abc import Sequence
from pathlib import Path

from sirr import winfiles
from sirr.protocols.library import DataFolder, LibraryError, check_name

KINDS = ("run", "send")


class SavedError(Exception):
    """A saved file or line that cannot be used; the message names it."""


def saved_path(data: DataFolder, name: str, kind: str) -> Path:
    return data.saved / f"{name}.{kind}"


def kind_of(data: DataFolder, name: str) -> str | None:
    """``run`` or ``send`` when a saved file of that name exists; None otherwise."""
    for kind in KINDS:
        if saved_path(data, name, kind).is_file():
            return kind
    return None


def check_words(words: Sequence[str]) -> list[str]:
    """The words of a saved line: none may hold a space or a path (D-28)."""
    if not words:
        raise SavedError("a saved line needs at least a protocol and a port")
    for word in words:
        if any(character.isspace() for character in word) or "/" in word or "\\" in word:
            raise SavedError(f"{word!r} cannot be saved: a saved line holds protocol names, ports, hosts, "
                             "rules names and flags, never a path or a space")
    return list(words)


def add_line(data: DataFolder, name: str, kind: str, words: Sequence[str]) -> int:
    """Append a line to ``saved/<name>.<kind>``; returns its line number (from 1)."""
    try:
        check_name(name)
    except LibraryError as exc:
        raise SavedError(str(exc)) from None
    if kind not in KINDS:
        raise SavedError(f"a saved file is a run or a send, not {kind!r}")
    existing = kind_of(data, name)
    if existing is not None and existing != kind:
        raise SavedError(f"{name} is a saved {existing} already (saved/{name}.{existing}); a name is one "
                         "or the other")
    words = check_words(words)
    data.saved.mkdir(parents=True, exist_ok=True)
    path = saved_path(data, name, kind)
    number = len(read_lines(data, name, kind)) + 1 if path.is_file() else 1
    with path.open("a", encoding="utf-8") as file:
        file.write(shlex.join(words) + "\n")
    return number


def read_lines(data: DataFolder, name: str, kind: str) -> list[tuple[int, list[str]]]:
    """The lines of ``saved/<name>.<kind>`` as (line number, words); blank lines are skipped.

    Raises ``SavedError`` for a file that does not exist or a line that does not split.
    """
    path = saved_path(data, name, kind)
    if not path.is_file():
        other = kind_of(data, name)
        if other is not None:
            raise SavedError(f"{name} is a saved {other}, not a saved {kind} (saved/{name}.{other})")
        known = ", ".join(f"{found} ({found_kind})" for found, found_kind, _ in list_saved(data)) or "none"
        raise SavedError(f"there is no saved {kind} {name!r} in {data.saved} (there are: {known})")
    lines = []
    # Windows: the file cannot be opened for a moment while sirr saved remove replaces it.
    for number, text in enumerate(winfiles.read_text(path, "utf-8-sig").splitlines(), start=1):
        if not text.strip():
            continue
        try:
            words = shlex.split(text)
        except ValueError as exc:
            raise SavedError(f"saved/{path.name} line {number}: {exc}: {text!r}") from None
        lines.append((number, words))
    if not lines:
        raise SavedError(f"saved/{path.name} has no lines")
    return lines


def list_saved(data: DataFolder) -> list[tuple[str, str, int]]:
    """(name, kind, number of lines) of every saved file, by name."""
    if not data.saved.is_dir():
        return []
    found = []
    for path in sorted(data.saved.iterdir()):
        kind = path.suffix[1:]
        if path.is_file() and kind in KINDS:
            try:
                text = winfiles.read_text(path, "utf-8-sig")
            except PermissionError:
                if not winfiles.WINDOWS:
                    raise
                continue  # Windows: being removed at this moment
            count = len([line for line in text.splitlines() if line.strip()])
            found.append((path.stem, kind, count))
    return found


def remove(data: DataFolder, name: str, line: int | None) -> str:
    """Remove line ``line`` (from 1) of the saved file ``name``, or the whole file; says what was done."""
    kind = kind_of(data, name)
    if kind is None:
        raise SavedError(f"there is no saved run or send {name!r} in {data.saved}")
    path = saved_path(data, name, kind)
    if line is None:
        winfiles.remove(path)  # Windows: the report server may be reading it at this moment
        return f"Removed saved/{path.name}"
    texts = winfiles.read_text(path, "utf-8-sig").splitlines()
    numbered = [(number, text) for number, text in enumerate(texts, start=1) if text.strip()]
    if not any(number == line for number, _ in numbered):
        raise SavedError(f"saved/{path.name} has no line {line} (it has {len(numbered)})")
    kept = [text for number, text in enumerate(texts, start=1) if number != line and text.strip()]
    if kept:
        # Atomically: a reader (the report server, every second) never sees the file empty.
        winfiles.write_atomically(path, "\n".join(kept) + "\n", path.with_name(f".{path.name}.tmp"))
        return f"Removed line {line} of saved/{path.name}; {len(kept)} line{'s' if len(kept) != 1 else ''} left"
    winfiles.remove(path)
    return f"Removed line {line} of saved/{path.name}, its last one; the file is gone"


def runs_using(data: DataFolder, protocol: str) -> list[tuple[str, int, list[str]]]:
    """The saved run lines that name ``protocol``: (saved name, line number, words)."""
    found = []
    for name, kind, _ in list_saved(data):
        if kind != "run":
            continue
        try:
            lines = read_lines(data, name, kind)
        except SavedError:
            continue
        for number, words in lines:
            protocols = [word for word in words[:next((i for i, w in enumerate(words) if w.startswith("-")),
                                                       len(words))]]
            if protocol in protocols:
                found.append((name, number, words))
    return found
