"""``/api/field-ranges``: which bytes of one message each field holds.

The Bytes view of VS Code asks it for the message it shows, to tell which field holds the byte
under the mouse. The payload is decoded once more with the protocol's position parser
(``protocols/<name>/parser-pos/``, made by ``sirr protocol add`` and ``update`` with the Kaitai
compiler's ``--read-pos``; sirr.decoding.positions). A session keeps a copy of the schema it
was recorded with (``parser/schema.ksy``); a position parser is used only when it was made from
the same schema, so that its ranges are those of the session's fields. A session with none (an
older protocol not updated yet, a protocol changed since, a session without a parser) answers
``available: false`` and the view shows what it showed before.

Bounded (D-37): one message a request, at most ``RANGES_LIMIT`` ranges (``more`` when there
are others).
"""

from __future__ import annotations

import hashlib
import threading
import time
from collections import OrderedDict
from pathlib import Path
from typing import Any

from kaitaistruct import KaitaiStruct

from sirr.decoding import ParserLoadError, load_parser_class
from sirr.decoding.positions import RANGES_LIMIT, field_ranges
from sirr.protocols.library import POSITION_PARSER, POSITION_SCHEMA
from sirr.recording import RecordUnavailable, SessionReader
from sirr.recording.frames import Status
from sirr.recording.session import PARSER_DIRECTORY
from sirr.report.queries import QueryError

# Position parsers loaded, by the schema they were made from; a schema with none is looked for
# again after NONE_SECONDS (a ``protocol update`` meanwhile makes one).
KEPT_PARSERS = 8
NONE_SECONDS = 5.0
SESSION_SCHEMA = "schema.ksy"  # the schema copy in a session's parser/ (recording/session.py)


class PositionParsers:
    """The position parsers of the data folder whose recordings ``root`` is."""

    def __init__(self, root: Path) -> None:
        self.protocols = root.parent / "protocols" if root.name == "recordings" else None
        self._lock = threading.Lock()
        self._kept: OrderedDict[tuple[str, str, str], tuple[type[KaitaiStruct] | None, float]] = OrderedDict()

    def of(self, reader: SessionReader) -> type[KaitaiStruct] | None:
        """The position parser for the session of ``reader``; None when there is none."""
        info = reader.info or {}
        module = str((info.get("parser_copy") or {}).get("file") or "")
        if self.protocols is None or not module:
            return None
        try:
            schema = (reader.directory / PARSER_DIRECTORY / SESSION_SCHEMA).read_bytes()
        except OSError:
            return None
        key = (hashlib.sha256(schema).hexdigest(), module, str(info.get("parser_class") or ""))
        now = time.monotonic()
        with self._lock:
            kept = self._kept.get(key)
            if kept is not None and (kept[0] is not None or now - kept[1] < NONE_SECONDS):
                self._kept.move_to_end(key)
                return kept[0]
        found = self._find(schema, module, key[2] or None, str(info.get("protocol") or ""))
        with self._lock:
            self._kept[key] = (found, now)
            self._kept.move_to_end(key)
            while len(self._kept) > KEPT_PARSERS:
                self._kept.popitem(last=False)
        return found

    def _find(self, schema: bytes, module: str, class_name: str | None, protocol: str) -> type[KaitaiStruct] | None:
        """The session's own protocol first, then any other made from the same schema (a copy)."""
        assert self.protocols is not None
        try:
            names = sorted(path.name for path in self.protocols.iterdir() if path.is_dir())
        except OSError:
            return None
        if protocol in names:
            names.remove(protocol)
            names.insert(0, protocol)
        for name in names:
            folder = self.protocols / name / POSITION_PARSER
            try:
                if (folder / POSITION_SCHEMA).read_bytes() != schema:
                    continue
                return load_parser_class(folder / module, class_name)
            except (OSError, ParserLoadError):
                continue
        return None


def field_ranges_answer(reader: SessionReader, number: int, parsers: PositionParsers,
                        limit: int | None = None) -> dict[str, Any]:
    """``/api/field-ranges?path=…&n=number``: {n, available, ranges: [{path, start, end}], more};
    ``start`` and ``end`` are offsets in the payload, ``end`` not included. An unmatched
    message (another type of message, D-17) has no field: no ranges."""
    if not 0 <= number < len(reader):
        raise QueryError(f"no message {number}")
    answer: dict[str, Any] = {"n": number, "available": False, "ranges": [], "more": False}
    parser = parsers.of(reader)
    if parser is None:
        return answer
    try:
        header, payload = reader.frame(number)
    except RecordUnavailable:
        return answer
    answer["available"] = True
    if header.status == Status.UNMATCHED:
        return answer
    found = field_ranges(parser, payload, RANGES_LIMIT if limit is None else limit)
    answer["ranges"] = [{"path": item.path, "start": item.start, "end": item.end} for item in found.ranges]
    answer["more"] = found.more
    return answer
