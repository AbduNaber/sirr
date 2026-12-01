"""Where a schema's problems are, for an editor's Problems (D-36, Build protocol).

``sirr protocol add`` and ``update`` already say what is wrong; this module says where, as
the file the user edits, a line and a column:

- Kaitai's messages name a line (``x.ksy:8:1:``, a YAML syntax error) or a YAML path
  (``x.ksy: /types/inner/seq/0/if:``); a path is found in the schema's text.
- For a ``.hexpat``, the converter keeps, for each line of the ``.ksy`` it writes, the
  line of the pattern it came from (``Conversion.origins``): a Kaitai message about the
  converted schema lands on the pattern's line.
- The converter's own findings (unsupported constructs, a syntax error) have their line.
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import asdict, dataclass

ERROR, WARNING = "error", "warning"


@dataclass(frozen=True, slots=True)
class Problem:
    file: str
    line: int  # 1-based
    column: int  # 1-based
    severity: str  # error, warning
    message: str

    def as_dict(self) -> dict[str, object]:
        return asdict(self)


_HEAD = re.compile(r"^(?P<file>\S.*?\.ksy):(?:(?P<line>\d+):(?P<column>\d+):|\s*(?P<path>/\S*):)\s*$")


def kaitai_messages(output: str, ksy_text: str) -> list[tuple[int, int, str]]:
    """Kaitai's messages as (line, column, message) in ``ksy_text``; a message that names
    no place is on line 1."""
    found: list[tuple[int, int, str]] = []
    place: tuple[int, int] | None = None
    text: list[str] = []

    def close() -> None:
        if place is not None:
            message = " ".join(part.strip() for part in text if part.strip())
            message = re.sub(r"^error:\s*", "", message)
            found.append((*place, message or "rejected by the Kaitai compiler"))

    for line in output.splitlines():
        head = _HEAD.match(line)
        if head:
            close()
            text = []
            if head["line"]:
                place = (int(head["line"]), int(head["column"]))
            else:
                place = path_place(ksy_text, head["path"])
        elif place is not None:
            text.append(line)
    close()
    if not found and output.strip():
        found.append((1, 1, " ".join(output.split())))
    return found


def path_place(text: str, path: str) -> tuple[int, int]:
    """The line and column (1-based) of a YAML path such as ``/types/inner/seq/0/if`` in
    ``text``: the deepest part of it that exists; (1, 1) when the text is not YAML."""
    import yaml

    try:
        node = yaml.compose(text)
    except yaml.YAMLError:
        return 1, 1
    place = (1, 1)
    for part in [p for p in path.split("/") if p]:
        if isinstance(node, yaml.MappingNode):
            pair = next(((key, value) for key, value in node.value if getattr(key, "value", None) == part), None)
            if pair is None:
                break
            place = (pair[0].start_mark.line + 1, pair[0].start_mark.column + 1)
            node = pair[1]
        elif isinstance(node, yaml.SequenceNode) and part.isdigit() and int(part) < len(node.value):
            node = node.value[int(part)]
            place = (node.start_mark.line + 1, node.start_mark.column + 1)
        else:
            break
    return place


def origin_line(origins: Sequence[int | None], ksy_line: int) -> int:
    """The pattern line a line of the converted ``.ksy`` came from: its own origin, else the
    nearest line above it that has one; 1 when none does."""
    for index in range(min(ksy_line, len(origins)) - 1, -1, -1):
        if origins[index]:
            return int(origins[index])  # type: ignore[arg-type]
    return 1
