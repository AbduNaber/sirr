"""Builders for synthetic binary messages matching schemas/demo/demo_protocol.ksy.

Shared by the automated tests and the synthetic UDP test sender. These are
test fixtures, not a parser: decoding always uses the generated parser.
"""

from __future__ import annotations

import struct
from dataclasses import dataclass
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent

DEMO_SCHEMA_PATH = PROJECT_ROOT / "schemas" / "demo" / "demo_protocol.ksy"
DEMO_PARSER_PATH = PROJECT_ROOT / "schemas" / "demo" / "generated" / "demo_protocol.py"


@dataclass(frozen=True)
class DemoSample:
    channel: int = 1
    kind: int = 1
    value: int = 0
    x: float = 0.0
    y: float = 0.0


def status_byte(mode: int, active: bool, fault: bool, reserved: int) -> int:
    """Pack the status bitfields MSB-first: mode(3) active(1) fault(1) reserved(3)."""
    return (mode << 5) | (int(active) << 4) | (int(fault) << 3) | reserved


def build_message(
    *,
    magic: bytes = b"DM",
    version: int = 2,
    message_type: int = 1,
    sequence: int = 0x01020304,
    timestamp_ms: int = 1_700_000_000_123,
    status: int | None = None,
    device_name: bytes = b"SENSOR01",
    extension: int = 0xABCD,
    samples: tuple[DemoSample, ...] = (
        DemoSample(channel=1, kind=1, value=-123_456, x=1.5, y=-2.25),
        DemoSample(channel=2, kind=3, value=42, x=0.0, y=8.0),
    ),
    tags: tuple[int, ...] = (0x0102, 0xFFFF),
) -> bytes:
    if status is None:
        status = status_byte(mode=2, active=True, fault=False, reserved=5)
    out = bytearray()
    out += magic
    out += struct.pack(">BBIQ", version, message_type, sequence, timestamp_ms)
    out += bytes([status])
    out += device_name.ljust(8, b"\x00")[:8]
    if version >= 2:
        out += struct.pack(">H", extension)
    out += struct.pack(">H", len(samples))
    for sample in samples:
        out += struct.pack(">BBiff", sample.channel, sample.kind, sample.value, sample.x, sample.y)
    out += struct.pack(">B", len(tags))
    for tag in tags:
        out += struct.pack(">H", tag)
    return bytes(out)
