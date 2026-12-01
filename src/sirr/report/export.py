"""``sirr export``: a recorded session, or part of it, as JSONL or CSV for other tools.

Messages are decoded from their frames with the session's parser copy; a JSONL
line is the record of recording format 1 (so existing ``jq`` commands keep
working), a CSV row holds the chosen fields of one message. The file goes into
the data folder's ``exports/`` folder, named after the session, and never
replaces a file (docs/DECISIONS.md, D-19).
"""

from __future__ import annotations

import csv
import json
from collections.abc import Iterator
from datetime import datetime
from pathlib import Path
from typing import IO, Any

from sirr.core.rules import RulesError, parse_path
from sirr.recording import SessionReader
from sirr.recording.index import Status


class ExportError(ValueError):
    """Options that cannot be applied, such as an invalid field path or time."""


def export_name(session: Path) -> str:
    """What an export of ``session`` is called: its run's name and its start time
    (``demo-20261111-090000``), from the session folder's place in ``recordings/``."""
    return f"{session.resolve().parent.name}-{session.resolve().name}"


def create_export(folder: Path, session: Path, suffix: str) -> IO[str]:
    """A new file ``<export name><suffix>`` in ``folder``, open for writing.

    A file that exists is never replaced: the next free name gets ``-2``,
    ``-3``... The folder is created when needed.
    """
    folder.mkdir(parents=True, exist_ok=True)
    name = export_name(session)
    number = 1
    while True:
        candidate = folder / (f"{name}{suffix}" if number == 1 else f"{name}-{number}{suffix}")
        try:
            return candidate.open("x", encoding="utf-8", newline="")
        except FileExistsError:
            number += 1


def message_range(reader: SessionReader, start: str | None, end: str | None) -> range:
    """Messages from ``start`` to ``end`` (inclusive): ``#123`` is a message number (from 1),
    anything else a time (``HH:MM[:SS]`` on the session's first day, or ISO 8601)."""
    first, last = 0, len(reader) - 1
    if start:
        first = _position(reader, start, after=True)
    if end:
        last = _position(reader, end, after=False)
    return range(first, last + 1)


def _position(reader: SessionReader, text: str, after: bool) -> int:
    if text.startswith("#"):
        try:
            number = int(text[1:]) - 1
        except ValueError:
            raise ExportError(f"not a message number: {text}") from None
        return max(0, min(number, len(reader) - 1))
    if not len(reader):
        return 0
    first_time = reader.entry(0).timestamp.astimezone()
    try:
        moment = datetime.fromisoformat(text)
    except ValueError:
        try:
            clock = datetime.strptime(text, "%H:%M:%S" if text.count(":") == 2 else "%H:%M")
        except ValueError:
            raise ExportError(f"not a time: {text} (use HH:MM[:SS] or ISO 8601)") from None
        moment = first_time.replace(hour=clock.hour, minute=clock.minute, second=clock.second,
                                    microsecond=0)
    if moment.tzinfo is None:
        moment = moment.astimezone()
    times = [entry.timestamp for _, entry in reader.entries()]
    if after:
        return next((n for n, t in enumerate(times) if t >= moment), len(times))
    return next((n for n in range(len(times) - 1, -1, -1) if times[n] <= moment), -1)


def records(reader: SessionReader, numbers: range, only_anomalies: bool) -> Iterator[dict[str, Any]]:
    for number in numbers:
        if only_anomalies and reader.entry(number).status in (Status.DECODED, Status.UNMATCHED):
            continue
        yield reader.record(number)


def write_jsonl(reader: SessionReader, numbers: range, only_anomalies: bool, out: IO[str]) -> int:
    count = 0
    for record in records(reader, numbers, only_anomalies):
        out.write(json.dumps(record, ensure_ascii=False, allow_nan=False) + "\n")
        count += 1
    return count


def write_csv(reader: SessionReader, numbers: range, only_anomalies: bool, fields: list[str],
              out: IO[str]) -> int:
    try:
        paths = [parse_path(field) for field in fields]
    except RulesError as exc:
        raise ExportError(str(exc)) from exc
    writer = csv.writer(out)
    writer.writerow(["message", "timestamp", "decode_status", *fields])
    count = 0
    for number in numbers:
        if only_anomalies and reader.entry(number).status in (Status.DECODED, Status.UNMATCHED):
            continue
        record = reader.record(number)
        values = record.get("fields") or {}
        writer.writerow([number + 1, record["timestamp"], record["decode_status"],
                         *(_cell(_value_at(values, path)) for path in paths)])
        count += 1
    return count


def _value_at(value: Any, path: tuple[str | int, ...]) -> Any:
    found = [value]
    for part in path:
        following = []
        for item in found:
            if part == "*":
                following.extend(item if isinstance(item, list) else [])
            elif isinstance(part, int):
                if isinstance(item, list) and part < len(item):
                    following.append(item[part])
            elif isinstance(item, dict) and part in item:
                following.append(item[part])
        found = following
    if "*" in path:
        return found
    return found[0] if found else None


def _cell(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, dict) and set(value) == {"name", "value"}:
        return str(value["name"])
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, (list, dict)):
        return json.dumps(value, ensure_ascii=False, separators=(",", ":"))
    return str(value)
