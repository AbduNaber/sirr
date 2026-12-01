"""Which protocol of a port a datagram belongs to (docs/DECISIONS.md, D-07, D-12, D-17).

In this order:

1. A protocol with an ID check that reads the datagram without an error and to
   its last byte (a candidate).
2. A protocol whose ID checks the datagram passes, but that fails later: the
   datagram is a broken message of that protocol, one of its decoding errors.
3. A candidate without an ID check.

Two or more at the first level that has any: the datagram is ambiguous (D-12:
the selection names the first, the caller gives it to no protocol). None at all:
the datagram is unmatched.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass

from sirr.core.processing import is_id_mismatch
from sirr.decoding import BYTES_LEFT, DecodeResult


@dataclass(frozen=True, slots=True)
class Selection:
    index: int | None  # the protocol that gets the datagram; None: unmatched
    others: tuple[int, ...] = ()  # equally good candidates: the datagram is ambiguous
    broken: bool = False  # it passed the protocol's ID checks and failed later (level 2)

    @property
    def ambiguous(self) -> bool:
        return bool(self.others)


def is_candidate(result: DecodeResult) -> bool:
    return result.ok and result.trailing_bytes == 0


def passed_id_checks(result: DecodeResult, places: frozenset[str], paths: Sequence[str]) -> bool:
    """Whether a failed decode read every ID check of the protocol and passed it.

    ``places`` are the checks' places in the schema (a failed check names its place),
    ``paths`` the fields they check (``header.kind``): all of them must be in what
    was read before decoding stopped.
    """
    if result.ok or not paths or result.partial is None or is_id_mismatch(result.error, places):
        return False
    for path in paths:
        value: object = result.partial
        for name in path.split("."):
            value = getattr(value, name, None)
            if value is None:
                return False
    return True


def select_protocol(results: Sequence[DecodeResult], has_id: Sequence[bool],
                    passed_id: Sequence[bool] | None = None) -> Selection:
    """The selection for one datagram, from the decode result of each protocol and
    whether each passed its ID checks before it failed (``passed_id``)."""
    candidates = [index for index, result in enumerate(results) if is_candidate(result)]
    identified = [index for index in candidates if has_id[index]]
    if identified:
        return Selection(identified[0], tuple(identified[1:]))
    broken = [index for index, result in enumerate(results)
              if passed_id is not None and passed_id[index] and has_id[index] and not is_candidate(result)]
    if broken:
        return Selection(broken[0], tuple(broken[1:]), broken=True)
    if candidates:
        return Selection(candidates[0], tuple(candidates[1:]))
    return Selection(None)


def rejection(result: DecodeResult) -> str:
    """Why a protocol is not a candidate, in a few words."""
    if result.error is not None and result.error.kind == BYTES_LEFT:
        return f"{result.payload_size - result.consumed_bytes} bytes left"
    if result.error is not None:
        where = f" at byte {result.error.offset}" if result.error.offset is not None else ""
        return f"{result.error.kind}{where}"
    return f"{result.trailing_bytes} bytes left"
