"""``/api/live``: one request for each look of a live view (D-37).

A live tab looked every 80 ms with up to four requests (``session``, ``index``, ``rows``,
``message``) and asked for ``rule-hits`` about once a second, each on a new connection.
``/api/live`` gives what a look needs in one answer. For a session that is recorded now it
is made inside one refresh of its ``LiveSession`` (``LiveSession.look``); for any other
session from one ``SessionReader`` (``ReportServer``). The parts are the answers of the
requests of the same names, so a client has one code path for both.

The request: ``/api/live?looks=<JSON list>``, one look for each session (at most
LOOKS_LIMIT). A look::

    {"path": "demo@5005/20261128-090000",  the session
     "from": 1200,         the messages the client has (the index is given from here)
     "first": 1,           the first data file its numbers belong to (null: it has none)
     "rows": {"tail": 40} or {"from": 1100, "to": 1200},   rows of the new messages, or a range
     "message": "last" or 1199,   the latest message when it is new, or one message
     "hits": true,         the rule-hit overview
     "rule": {"rule": "<id>", "from": 1000},   a page of a rule's messages (or field=, when=)
     "value": {"field": "status.mode", "value": "{...}", "from": 1000},   a page of the messages
                           in which a field has a value (/api/value-matches)
     "drops": 12,          the drop events the client has (only newer ones come)
     "parts": 40,          the data file ranges it has (only the last one and newer ones come)
     "source": true}       the source of the latest message, when it is new

Every key but ``path`` may be left out. The answer is one line of JSON, a newline, then the
index bytes of each look one after the other (the columns of ``/api/index``: 13 bytes a
message). The JSON says for each look::

    {"path": ..., "first": 1, "reset": false, "count": 1234, "from": 1200, "to": 1234,
     "more": false, "index": 442, "session": {...}, "rows": {...}, "message": {...},
     "hits": {...}, "rule": {...}, "value": {...}, "source": {"n": 1233, "ip": "203.0.113.5", "port": 40001}}

``index`` is the byte count of its index part. ``reset``: the client's numbers are not the
session's any more (``first`` changed: the oldest data files were removed for the disk
limit; or the session has fewer messages than the client): the index starts at 0 and the
client reads its other numbers again. When the server knows how many messages
the removed data files had (a ``LiveSession`` saw them), the answer says ``removed`` instead:
the client takes that many messages away from the start of what it has and keeps the rest
(``from`` is then its count less ``removed``); the numbers the look gave (a range of rows, a
message, a rule or value page) were taken as the client's and moved the same way. With ``drops`` and
``parts`` the session part has only the drop events from ``dropsFrom`` on (``dropCount`` in
all, ``dropped`` the datagrams and records they lost) and the data file ranges from
``partsFrom`` on (all of them after a removal). A part that failed is ``{"error": text, "status":
404}`` (as the separate request would answer), a look that failed is ``{"path": ...,
"error": text, "status": ...}``; the other looks are answered.

Why one JSON line and the binary index, not base64 in JSON: the index of a tab that comes
back after a long time can be large, base64 makes it a third larger and costs a decode
loop in the page; binary columns go to the page as they are (an ArrayBuffer). JSON text
cannot hold a raw newline (``json.dumps`` writes it as ``\\n``), so the first newline
ends the header.

The size of an answer: its index has at most INDEX_LIMIT messages (1.3 MB) for all its
looks together; a look that did not get all says ``more`` and ``to``, and the client asks
again at once from ``to``. An answer with ``more`` has only the session and the index (the
rows and the message come with the last part). The other parts have the limits of their
requests: at most TAIL_LIMIT rows (ROWS_LIMIT for a range), one message, the overview
below 60 KB, a page of at most 5,000 rule messages (or messages with a value). ``source`` (the bar of a
live tab) is read from the frame header of the latest message alone (24 bytes), and only
when the answer has new messages: its cost does not follow the session's length (D-37).
"""

from __future__ import annotations

import json
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from sirr.recording import RecordUnavailable, SessionReader
from sirr.report import queries

LOOKS_LIMIT = 32  # sessions in one request (Together shows the sessions of one start)
INDEX_LIMIT = 100_000  # messages of index in one answer, for all its looks (13 bytes each)
TAIL_LIMIT = 500  # rows of a tail: more than a screen of the list


class Renumbered(Exception):
    """A part of a look read from the files after the oldest data files were removed: its
    numbers are not those of the look. It is answered 409; the next look starts again."""


@dataclass(frozen=True)
class Look:
    """One session of a ``/api/live`` request."""

    path: str
    have: int = 0  # "from": the messages the client has
    first: int | None = None  # the first data file the client's numbers belong to
    tail: int | None = None  # rows of the new messages, at most this many
    rows: tuple[int, int] | None = None  # or rows of a range
    message: int | str | None = None  # a message number, or "last"
    hits: bool = False
    rule: dict[str, str] | None = None  # the query of a page of a rule's messages
    drops: int | None = None  # the drop events the client has (None: all are given)
    parts: int | None = None  # the data file ranges it has (None: all are given)
    source: bool = False  # the source of the latest message, when it is new
    value: dict[str, str] | None = None  # the query of a page of a value's messages


@dataclass(frozen=True)
class Plan:
    """What the answer of a look gives, from the session's count and first data file."""

    start: int  # the index from this message
    end: int  # to this one (not included)
    reset: bool
    rows: tuple[int, int] | None
    message: int | None
    removed: int | None = None  # the client takes this many messages away from its start
    parts_from: int | None = None  # the data file ranges from this one on (None: all, as before)
    rule: dict[str, str] | None = None  # the rule page asked for, in the session's numbers
    source: int | None = None  # the message whose source is given (the latest, when new)
    value: dict[str, str] | None = None  # the value page asked for, in the session's numbers


def parse(text: str) -> list[Look]:
    """The looks of ``/api/live?looks=``; ``QueryError`` for anything else."""
    try:
        value = json.loads(text)
    except ValueError:
        raise queries.QueryError("looks: not JSON") from None
    if not isinstance(value, list) or not value or len(value) > LOOKS_LIMIT:
        raise queries.QueryError(f"looks: a list of 1 to {LOOKS_LIMIT} looks")
    return [_look(item) for item in value]


def _look(item: Any) -> Look:
    if not isinstance(item, dict) or not isinstance(item.get("path"), str):
        raise queries.QueryError("a look needs a path")
    rows = item.get("rows")
    tail = span = None
    if isinstance(rows, dict) and "tail" in rows:
        tail = max(0, min(TAIL_LIMIT, _integer(rows["tail"], "rows.tail")))
    elif isinstance(rows, dict):
        span = (_integer(rows.get("from"), "rows.from"), _integer(rows.get("to"), "rows.to"))
    elif rows is not None:
        raise queries.QueryError("rows: {\"tail\": N} or {\"from\": A, \"to\": B}")
    message = item.get("message")
    if message is not None and message != "last":
        message = _integer(message, "message")
    rule = item.get("rule")
    if rule is not None:
        if not isinstance(rule, dict):
            raise queries.QueryError("rule: an object")
        rule = {str(key): str(value) for key, value in rule.items() if value is not None}
        if queries.rule_choice(rule) is None:
            raise queries.QueryError("rule: give rule=, or field= (and when=)")
    value = item.get("value")
    if value is not None:
        if not isinstance(value, dict):
            raise queries.QueryError("value: an object")
        value = {str(key): text if isinstance(text, str) else json.dumps(text) for key, text in value.items()
                 if text is not None}
        queries.value_choice(value)
    first = item.get("first")
    drops, parts = item.get("drops"), item.get("parts")
    return Look(item["path"], max(0, _integer(item.get("from", 0), "from")),
                None if first is None else _integer(first, "first"), tail, span, message,
                bool(item.get("hits")), rule,
                None if drops is None else max(0, _integer(drops, "drops")),
                None if parts is None else max(0, _integer(parts, "parts")), bool(item.get("source")), value)


def _integer(value: Any, name: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise queries.QueryError(f"{name}: not a number: {value!r}")
    return value


def plan(look: Look, count: int, first: int | None, budget: int, removed: int | None = None) -> Plan:
    """The parts of the answer of ``look`` for a session of ``count`` messages whose first
    data file is ``first``; at most ``budget`` messages of index. ``removed``: the messages of
    the data files removed since the client's first data file, when known."""
    renumbered = look.first is not None and look.first != first
    shift = removed if renumbered else None
    have = look.have - shift if shift is not None else look.have
    reset = (renumbered and shift is None) or have > count or have < 0
    if reset:
        have, shift = 0, None
    parts_from = None if look.parts is None else 0 if renumbered else look.parts
    end = min(count, have + max(0, budget))
    if end < count:  # in parts: the rows and the message come with the last one
        return Plan(have, end, reset, None, None, shift, parts_from, None)
    moved = shift or 0
    rows = None
    if look.tail is not None:
        rows = (max(have, count - look.tail), count)
    elif look.rows is not None:
        rows = (max(0, look.rows[0] - moved), max(0, look.rows[1] - moved))
    message = None
    if look.message == "last":
        message = count - 1 if count and (count > have or reset) else None
    elif look.message is not None:
        message = int(look.message) - moved
        if message < 0:
            message = None  # the message asked for was removed
    rule, value = _moved(look.rule, moved), _moved(look.value, moved)
    source = count - 1 if look.source and count and (count > have or reset) else None
    return Plan(have, end, reset, rows, message, shift, parts_from, rule, source, value)


def _moved(query: dict[str, str] | None, moved: int) -> dict[str, str] | None:
    """The ``from`` and ``to`` of a page asked for, moved down by the messages removed."""
    if query is None or not moved:
        return query
    return {key: str(max(0, int(value) - moved)) if key in ("from", "to") and value.lstrip("-").isdigit() else value
            for key, value in query.items()}


def head(look: Look, plan_: Plan, first: int | None, count: int, index: bytes,
         session: dict[str, Any]) -> dict[str, Any]:
    """The JSON of a look's answer without its other parts."""
    answer = {"path": look.path, "first": first, "reset": plan_.reset, "count": count, "from": plan_.start,
              "to": plan_.end, "more": plan_.end < count, "index": len(index), "session": session}
    if plan_.removed is not None:
        answer["removed"] = plan_.removed
    return answer


def from_reader(reader: SessionReader, look: Look, root: Path | None, budget: int,
                changes: Callable[[int], Any] | None = None,
                rule_hits: Callable[[dict[str, str]], dict[str, Any]] | None = None,
                value_matches: Callable[[dict[str, str]], dict[str, Any]] | None = None) -> tuple[dict[str, Any], bytes]:
    """The answer of ``look`` from a ``SessionReader``: a session that is not recorded now.
    ``changes``, ``rule_hits`` and ``value_matches`` are the caches of the report server
    (``queries.rows``, ``queries.rule_hits``, ``queries.count_values``). A ``LiveSession`` answers with the same parts (``LiveSession.look``)."""
    ask_hits = rule_hits or (lambda query: queries.rule_hits(reader, query))
    first, count = queries.first_file(reader), len(reader)
    plan_ = plan(look, count, first, budget)
    index = queries.index_bytes(reader, plan_.start, plan_.end)
    answer = head(look, plan_, first, count, index,
                  queries.session_summary(reader, root, drops_from=look.drops, parts_from=plan_.parts_from))
    if plan_.rows is not None:
        begin, end = plan_.rows
        answer["rows"] = part(lambda: queries.rows(reader, begin, end, changes))
    if plan_.message is not None:
        number = plan_.message
        answer["message"] = part(lambda: queries.message(reader, number))
    if not answer["more"]:
        if look.hits:
            answer["hits"] = part(lambda: ask_hits({}))
        if plan_.rule is not None:
            rule = plan_.rule
            answer["rule"] = part(lambda: ask_hits(rule))
        if plan_.value is not None:
            asked = plan_.value
            ask_values = value_matches or (lambda query: queries.value_page(
                queries.count_values(reader, *queries.value_choice(query)), query))
            answer["value"] = part(lambda: ask_values(asked))
    if plan_.source is not None:
        newest = plan_.source
        answer["source"] = part(lambda: queries.source(reader, newest))
    return answer, index


def part(ask: Any) -> Any:
    """A part of an answer; an error as the separate request would answer it."""
    try:
        return ask()
    except queries.QueryError as exc:
        return failed(exc, 404)
    except RecordUnavailable as exc:
        return failed(exc, 410)
    except Renumbered:
        return failed("the messages were numbered again", 409)


def failed(exc: BaseException | str, status: int) -> dict[str, Any]:
    return {"error": str(exc), "status": status}


def encode(answers: list[tuple[dict[str, Any], bytes]]) -> bytes:
    """The answer of ``/api/live``: a line of JSON, then the index parts."""
    text = json.dumps({"looks": [answer for answer, _ in answers]}, ensure_ascii=False, allow_nan=False,
                      separators=(",", ":"))
    return text.encode("utf-8") + b"\n" + b"".join(index for _, index in answers)


def decode(data: bytes) -> list[tuple[dict[str, Any], bytes]]:
    """The looks of an answer with their index parts (for tests and the benchmark)."""
    text, _, rest = data.partition(b"\n")
    out, offset = [], 0
    for answer in json.loads(text)["looks"]:
        size = int(answer.get("index", 0))
        out.append((answer, rest[offset:offset + size]))
        offset += size
    return out


__all__ = ["INDEX_LIMIT", "LOOKS_LIMIT", "TAIL_LIMIT", "Look", "Plan", "Renumbered", "decode", "encode", "failed", "from_reader", "head",
           "parse", "part", "plan"]
