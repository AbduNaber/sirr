"""The message index of a session, shared by writer, repair and readers.

Every data file ``NNNN.raw`` has an index file ``NNNN.idx`` listing its
frames, so that removing an old data file (disk limit) removes its index with
it. Format version 2, little-endian::

    header (16 bytes): magic b"UMIX", u16 version, u16 record size, 8 reserved bytes
    one 32-byte record per message, in recording order:
        u64 byte offset of the frame in its data file
        i64 timestamp, microseconds since 1970-01-01 UTC
        u32 data file number (0001.raw is 1)
        u32 length of the payload in bytes
        u8  status: 0 decoded, 1 decoded with warnings, 2 decoding error
        u8, u16, u32 reserved (zero)

Record ``n`` of a file (from 0) is at byte ``16 + 32 * n``; fixed-size records
allow random access and binary search by time. The messages of a session are
the records of its index files in file number order. The index is derived from
the data files: an entry is written only after the frame it points to is on
disk, and an index can always be rebuilt from its data file.
"""

from __future__ import annotations

import struct
from collections.abc import Iterator
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

from sirr.recording.frames import FRAME_SIZE, Status, scan_frames, status_of, timestamp_us
from sirr.recording.session import DATA_FILE

INDEX_SUFFIX = ".idx"
INDEX_MAGIC = b"UMIX"
INDEX_VERSION = 2
HEADER = struct.Struct("<4sHH8x")
RECORD = struct.Struct("<QqIIB3x4x")
HEADER_SIZE = HEADER.size
RECORD_SIZE = RECORD.size

__all__ = ["Status", "status_of", "timestamp_us"]


@dataclass(frozen=True, slots=True)
class IndexEntry:
    file_number: int
    offset: int  # of the frame
    length: int  # of the payload
    timestamp_us: int
    status: Status

    @property
    def timestamp(self) -> datetime:
        return datetime.fromtimestamp(self.timestamp_us / 1_000_000, timezone.utc)

    @property
    def end(self) -> int:
        """The offset just after the frame."""
        return self.offset + FRAME_SIZE + self.length

    def pack(self) -> bytes:
        return RECORD.pack(self.offset, self.timestamp_us, self.file_number, self.length,
                           self.status)

    @classmethod
    def unpack(cls, data: bytes) -> IndexEntry:
        offset, timestamp_us, file_number, length, status = RECORD.unpack(data)
        return cls(file_number, offset, length, timestamp_us, Status(status))


class IndexFormatError(ValueError):
    """The file is not an index of a supported format version."""


def header() -> bytes:
    return HEADER.pack(INDEX_MAGIC, INDEX_VERSION, RECORD_SIZE)


def check_header(data: bytes) -> None:
    if len(data) < HEADER_SIZE:
        raise IndexFormatError("incomplete index header")
    magic, version, record_size = HEADER.unpack(data[:HEADER_SIZE])
    if magic != INDEX_MAGIC:
        raise IndexFormatError("not a message index")
    if version != INDEX_VERSION or record_size != RECORD_SIZE:
        raise IndexFormatError(f"unsupported index format version {version}")


def index_path(data_file: Path) -> Path:
    return data_file.with_suffix(INDEX_SUFFIX)


def data_files(directory: Path) -> list[tuple[int, Path]]:
    """The data files of a session with their numbers, in recording order."""
    files = []
    for path in directory.iterdir():
        match = DATA_FILE.fullmatch(path.name)
        if match is not None:
            files.append((int(match.group(1)), path))
    return sorted(files)


class DataScan:
    """Index entries for the frames of one data file after ``after``.

    After iterating, ``end`` is the offset just after the last complete frame;
    bytes after it belong to an incomplete last frame.
    """

    def __init__(self, data_file: Path, file_number: int, after: IndexEntry | None) -> None:
        self._data_file = data_file
        self._file_number = file_number
        self.end = after.end if after is not None else 0

    def __iter__(self) -> Iterator[IndexEntry]:
        for offset, frame in scan_frames(self._data_file, self.end):
            self.end = offset + FRAME_SIZE + frame.length
            yield IndexEntry(self._file_number, offset, frame.length, frame.timestamp_us,
                             frame.status)


def read_index(path: Path) -> list[IndexEntry]:
    """The complete entries of an index file; empty if it is missing or not an index."""
    try:
        data = path.read_bytes()
        check_header(data)
    except (FileNotFoundError, IndexFormatError):
        return []
    end = HEADER_SIZE + (len(data) - HEADER_SIZE) // RECORD_SIZE * RECORD_SIZE
    return [IndexEntry.unpack(data[offset:offset + RECORD_SIZE])
            for offset in range(HEADER_SIZE, end, RECORD_SIZE)]
