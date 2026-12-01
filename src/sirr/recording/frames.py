"""Frames of the ``NNNN.raw`` data files: every datagram as received.

A data file is a sequence of frames; each is a 24-byte header followed by the
payload (see docs/RECORDING_FORMAT.md)::

    2  magic b"UR"
    1  frame version (1)
    1  status: 0 decoded, 1 decoded with warnings, 2 decoding error
    4  u32 payload length
    8  i64 receive time, microseconds since 1970-01-01 UTC
    4  source IPv4 address
    2  u16 source port
    2  i16 UTC offset of the receive time, in minutes

Frames describe themselves, so a data file can be read, and its index
rebuilt, without the index. A truncated last frame (power loss) is ignored.
"""

from __future__ import annotations

import socket
import struct
from collections.abc import Iterator
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from enum import IntEnum
from pathlib import Path
from typing import BinaryIO

from sirr.core import DecodeStatus, ProcessingResult
from sirr.network import RawPacket

FRAME_MAGIC = b"UR"
FRAME_VERSION = 1
FRAME = struct.Struct("<2sBBIq4sHh")
FRAME_SIZE = FRAME.size  # 24
_EPOCH = datetime(1970, 1, 1, tzinfo=timezone.utc)


class Status(IntEnum):
    DECODED = 0
    WARNING = 1  # decoded, with rule warnings
    ERROR = 2  # technical decoding error
    UNMATCHED = 3  # stopped at an ID check: a message of another type (D-17, since 0.16.0)

    @property
    def decoded(self) -> bool:
        """Whether the message decoded (with or without warnings): it has fields."""
        return self is Status.DECODED or self is Status.WARNING


def status_of(result: ProcessingResult) -> Status:
    if result.decode_status is DecodeStatus.UNMATCHED:
        return Status.UNMATCHED
    if result.decode_status is DecodeStatus.ERROR:
        return Status.ERROR
    return Status.WARNING if result.warnings else Status.DECODED


def timestamp_us(timestamp: datetime) -> int:
    delta = timestamp - _EPOCH
    return (delta.days * 86_400 + delta.seconds) * 1_000_000 + delta.microseconds


def encode_frame(packet: RawPacket, status: Status) -> bytes:
    offset = packet.timestamp.utcoffset() or timedelta(0)
    try:
        address = socket.inet_aton(packet.source_ip)
    except OSError:
        address = bytes(4)
    header = FRAME.pack(FRAME_MAGIC, FRAME_VERSION, status, len(packet.payload),
                        timestamp_us(packet.timestamp), address, packet.source_port & 0xFFFF,
                        int(offset.total_seconds() // 60))
    return header + packet.payload


@dataclass(frozen=True, slots=True)
class FrameHeader:
    status: Status
    length: int  # of the payload
    timestamp_us: int
    source_ip: str
    source_port: int
    utc_offset_minutes: int

    @classmethod
    def unpack(cls, data: bytes) -> FrameHeader | None:
        """The header at the start of ``data``; None if it is not a frame header."""
        if len(data) < FRAME_SIZE:
            return None
        magic, version, status, length, time_us, address, port, offset = FRAME.unpack_from(data)
        if magic != FRAME_MAGIC or version != FRAME_VERSION or status > max(Status):
            return None
        return cls(Status(status), length, time_us, socket.inet_ntoa(address), port, offset)

    def packet(self, payload: bytes) -> RawPacket:
        zone = timezone(timedelta(minutes=self.utc_offset_minutes))
        moment = _EPOCH + timedelta(microseconds=self.timestamp_us)
        return RawPacket(payload, moment.astimezone(zone), self.source_ip, self.source_port)


def read_frame(file: BinaryIO, offset: int) -> tuple[FrameHeader, bytes]:
    """The frame at ``offset``; ``ValueError`` if there is none, or it is incomplete."""
    file.seek(offset)
    header = FrameHeader.unpack(file.read(FRAME_SIZE))
    if header is None:
        raise ValueError(f"no frame at offset {offset}")
    payload = file.read(header.length)
    if len(payload) != header.length:
        raise ValueError(f"incomplete frame at offset {offset}")
    return header, payload


def scan_frames(path: Path, start: int = 0) -> Iterator[tuple[int, FrameHeader]]:
    """The complete frames of a data file from ``start``, with their offsets.

    Stops at the first incomplete frame or bytes that are not a frame (a cut
    last frame). The frame after one at ``offset`` starts at
    ``offset + FRAME_SIZE + header.length``.
    """
    try:
        file = path.open("rb")
    except FileNotFoundError:
        return
    with file:
        size = file.seek(0, 2)
        offset = start
        while offset + FRAME_SIZE <= size:
            file.seek(offset)
            header = FrameHeader.unpack(file.read(FRAME_SIZE))
            if header is None or offset + FRAME_SIZE + header.length > size:
                return
            yield offset, header
            offset += FRAME_SIZE + header.length
