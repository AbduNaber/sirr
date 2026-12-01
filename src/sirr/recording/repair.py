"""Completing sessions that ended without being shut down properly.

After a crash, SIGKILL or power loss, a session's ``session.json`` has no end,
the last index file may lack the entries of the last frames or end in a
partial entry, the last data file may end in a partial frame, and the last
change file may not cover every message. The next
start of the same run repairs such sessions; readers do not need it (they
read past the index) but are faster afterwards.
"""

from __future__ import annotations

import os
from datetime import datetime
from pathlib import Path
from typing import Any

from sirr.recording.index import (
    HEADER_SIZE,
    RECORD_SIZE,
    DataScan,
    IndexEntry,
    IndexFormatError,
    Status,
    check_header,
    data_files,
    header,
    index_path,
)
from sirr.recording.reader import SessionReader, read_json
from sirr.recording.session import (
    DATAGRAMS_DROPPED,
    RECORDS_DROPPED,
    SESSION_FILE,
    SESSION_FORMAT_VERSION,
    write_session_file,
)


def needs_repair(session: Path) -> bool:
    """A session without an end that was not repaired before."""
    info = read_json(session / SESSION_FILE)
    return info is None or (info.get("end") is None and "recovered" not in info)


def repair_session(session: Path, now: datetime) -> dict[str, Any]:
    """Complete the indexes and change files, cut partial frames and entries, update ``session.json``.

    The end stays null (the session did end improperly); ``recovered`` records
    when and what was repaired. Counters are recomputed from the recorded data
    and never lowered (data files removed for the disk limit are not counted).
    Returns the ``recovered`` description.
    """
    indexed = cut = 0
    for number, data_file in data_files(session):
        added, removed = _repair_file(number, data_file)
        indexed += added
        cut += removed

    reader = SessionReader(session)
    for part in range(reader.parts):
        try:
            reader.changes(part, writable=True)  # rebuilt when not current
        except OSError:
            pass  # derived: readers complete it later
    statuses = {status: 0 for status in Status}
    for _, entry in reader.entries():
        statuses[entry.status] += 1
    dropped = {DATAGRAMS_DROPPED: 0, RECORDS_DROPPED: 0}
    for event in reader.events():
        if event.get("event") in dropped:
            dropped[event["event"]] += int(event.get("count", 1))
    recorded = len(reader)
    counted = {
        "received": recorded + dropped[DATAGRAMS_DROPPED] + dropped[RECORDS_DROPPED],
        "decoded": statuses[Status.DECODED] + statuses[Status.WARNING],
        "errors": statuses[Status.ERROR],
        "unmatched": statuses[Status.UNMATCHED],
        "dropped": dropped[DATAGRAMS_DROPPED],
        "warned": statuses[Status.WARNING],
        "recorded": recorded,
        "recording_dropped": dropped[RECORDS_DROPPED],
    }
    info = reader.info or {"format_version": SESSION_FORMAT_VERSION, "start": None}
    counters = dict(info.get("counters") or {})
    for name, value in counted.items():
        counters[name] = max(int(counters.get(name, 0)), value)
    counters.setdefault("recording_failed", 0)
    counters.setdefault("anomalies_failed", 0)
    recovered = {"at": now.isoformat(), "records_indexed": indexed, "bytes_cut": cut}
    info.update(end=None, counters=counters, recovered=recovered)
    write_session_file(session, info)
    return recovered


def _repair_file(number: int, data_file: Path) -> tuple[int, int]:
    """Index the frames after the last index entry; returns (entries added, bytes cut)."""
    index_file = index_path(data_file)
    last: IndexEntry | None = None
    try:
        with index_file.open("rb") as file:
            check_header(file.read(HEADER_SIZE))
            size = file.seek(0, 2)
        complete = HEADER_SIZE + (size - HEADER_SIZE) // RECORD_SIZE * RECORD_SIZE
        if complete != size:
            os.truncate(index_file, complete)  # a partial last entry
        if complete > HEADER_SIZE:
            with index_file.open("rb") as file:
                file.seek(complete - RECORD_SIZE)
                last = IndexEntry.unpack(file.read(RECORD_SIZE))
    except (FileNotFoundError, IndexFormatError):
        index_file.write_bytes(header())  # missing or damaged: rebuilt from the data
    scan = DataScan(data_file, number, last)
    entries = list(scan)
    if entries:
        with index_file.open("ab") as file:
            file.write(b"".join(entry.pack() for entry in entries))
            file.flush()
            os.fsync(file.fileno())
    size = data_file.stat().st_size
    if size > scan.end:
        os.truncate(data_file, scan.end)  # a partial last frame
    return len(entries), size - scan.end
