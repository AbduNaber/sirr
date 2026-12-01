"""Received datagram with its original payload and source metadata."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime


@dataclass(frozen=True, slots=True)
class RawPacket:
    payload: bytes
    timestamp: datetime
    source_ip: str
    source_port: int
