"""JSON representation of processing results, one JSON object per datagram.

This is the shape ``sirr export --jsonl`` writes and readers return
for a message (the record of recording format 1).

Normalized values map to JSON as follows:

- structures become objects in field order; a structure read from a
  size-limited byte range also gets ``"_raw"`` with those bytes in hex
  (Kaitai field names cannot start with ``_``, so this never collides);
- enums become ``{"name": ..., "value": ...}``;
- byte fields become hex strings;
- the payload is written as ``"payload_hex"``, its bytes as ``0x..`` separated by
  spaces;
- NaN and infinite floats, which JSON cannot represent, become the strings
  ``"NaN"``, ``"Infinity"`` and ``"-Infinity"``.
"""

from __future__ import annotations

import json
import math
from typing import Any

from sirr.core import DecodeStatus, ProcessingResult
from sirr.core.rules import FieldWarning
from sirr.decoding import EnumValue, FieldValue, NormalizedStruct, TechnicalError


def encode_record(result: ProcessingResult) -> bytes:
    """Encode a result as one UTF-8 JSON line, including the trailing newline."""
    text = json.dumps(record_for(result), ensure_ascii=False, allow_nan=False)
    return text.encode("utf-8") + b"\n"


def record_for(result: ProcessingResult) -> dict[str, Any]:
    packet = result.raw_packet
    record: dict[str, Any] = {
        "timestamp": packet.timestamp.isoformat(),
        "source_ip": packet.source_ip,
        "source_port": packet.source_port,
        "payload_size": len(packet.payload),
        "payload_hex": payload_hex(packet.payload),
        "decode_status": result.decode_status.value,
    }
    if result.decode_status is DecodeStatus.DECODED and result.normalized_message is not None:
        record["root_type"] = result.normalized_message.type_name
        record["fields"] = _fields(result.normalized_message)
        record["warnings"] = [warning_json(warning) for warning in result.warnings]
    elif result.technical_error is not None:
        record["error"] = error_json(result.technical_error)
        if result.partial_message is not None:
            # What was read before decoding stopped at error.field_path.
            record["root_type"] = result.partial_message.type_name
            record["partial_fields"] = _fields(result.partial_message)
    return record


def payload_hex(payload: bytes) -> str:
    """``0x00 0xab ...``; empty for an empty payload."""
    return " ".join(f"0x{byte:02x}" for byte in payload)


def to_json_value(value: FieldValue) -> Any:
    if isinstance(value, NormalizedStruct):
        encoded = _fields(value)
        if value.raw is not None:
            encoded["_raw"] = value.raw.hex()
        return encoded
    if isinstance(value, list):
        return [to_json_value(item) for item in value]
    if isinstance(value, EnumValue):
        return {"name": value.name, "value": value.value}
    if isinstance(value, bytes):
        return value.hex()
    if isinstance(value, float) and not math.isfinite(value):
        return "NaN" if math.isnan(value) else ("Infinity" if value > 0 else "-Infinity")
    return value


def _fields(struct: NormalizedStruct) -> dict[str, Any]:
    return {name: to_json_value(value) for name, value in struct.fields.items()}


def warning_json(warning: FieldWarning) -> dict[str, str]:
    return {"field": warning.field, "message": warning.message}


def error_json(error: TechnicalError) -> dict[str, Any]:
    return {
        "kind": error.kind,
        "message": error.message,
        "offset": error.offset,
        "schema_path": error.schema_path,
        "field_path": error.field_path,
    }
