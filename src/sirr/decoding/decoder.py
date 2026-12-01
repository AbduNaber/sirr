"""Decoding of binary payloads with a Kaitai Struct generated parser class."""

from __future__ import annotations

import linecache
import re
import traceback
from dataclasses import dataclass
from io import BytesIO

from kaitaistruct import KaitaiStream, KaitaiStruct


@dataclass(frozen=True, slots=True)
class TechnicalError:
    """A failure to decode a payload according to the schema."""

    kind: str
    message: str
    offset: int | None = None
    schema_path: str | None = None
    field_path: str | None = None  # field being read when decoding stopped, e.g. "a.b[2].c"

    @classmethod
    def from_exception(
        cls, exc: Exception, offset: int | None = None, field_path: str | None = None
    ) -> TechnicalError:
        # Kaitai validation errors carry the location of the failing rule in the schema.
        schema_path = getattr(exc, "src_path", None)
        return cls(
            kind=type(exc).__name__,
            message=str(exc) or type(exc).__name__,
            offset=offset,
            schema_path=schema_path if isinstance(schema_path, str) else None,
            field_path=field_path,
        )


@dataclass(frozen=True, slots=True)
class DecodeResult:
    message: KaitaiStruct | None
    error: TechnicalError | None
    payload_size: int
    consumed_bytes: int
    # On failure: the fields read before decoding stopped, including the partly read
    # structures it stopped in. Fields not read yet are missing from it.
    partial: KaitaiStruct | None = None

    @property
    def ok(self) -> bool:
        return self.error is None

    @property
    def trailing_bytes(self) -> int:
        """Number of payload bytes left unread by a successful decode."""
        return self.payload_size - self.consumed_bytes if self.ok else 0


BYTES_LEFT = "BytesLeft"


class KaitaiDecoder:
    """Decodes payloads with a generated parser class without raising on bad input.

    With ``whole``, a decode that ends before the last byte of the payload is an error
    (``BytesLeft``, docs/DECISIONS.md D-11), with the fields read as the partial
    message: those bytes are not described by the schema, so the datagram is not a
    message of it. Without ``whole`` (sessions recorded before 0.12.2) they are ignored.
    """

    def __init__(self, parser_class: type[KaitaiStruct], whole: bool = False) -> None:
        self._parser_class = parser_class
        self._whole = whole

    @property
    def parser_class(self) -> type[KaitaiStruct]:
        return self._parser_class

    @property
    def whole(self) -> bool:
        """Whether a datagram must be read to its last byte (D-11)."""
        return self._whole

    def decode(self, payload: bytes) -> DecodeResult:
        stream = KaitaiStream(BytesIO(payload))
        # Created before it reads, so that what it has read is still there if reading fails.
        message = self._parser_class.__new__(self._parser_class)
        try:
            message.__init__(stream)  # type: ignore[misc]
            # Parse instances are lazy; fetching them surfaces their errors here.
            fetch_instances = getattr(message, "_fetch_instances", None)
            if fetch_instances is not None:
                fetch_instances()
        except Exception as exc:
            field_path = _recover_partial(message, exc)
            return DecodeResult(
                message=None,
                error=TechnicalError.from_exception(exc, stream.pos(), field_path),
                payload_size=len(payload),
                consumed_bytes=stream.pos(),
                partial=message,
            )
        consumed = stream.pos()
        if self._whole and consumed < len(payload):
            left = len(payload) - consumed
            return DecodeResult(
                message=None,
                error=TechnicalError(
                    BYTES_LEFT,
                    f"{left} byte{'' if left == 1 else 's'} left: the schema ends at byte {consumed} "
                    f"of {len(payload)}",
                    offset=consumed,
                ),
                payload_size=len(payload),
                consumed_bytes=consumed,
                partial=message,
            )
        return DecodeResult(
            message=message,
            error=None,
            payload_size=len(payload),
            consumed_bytes=consumed,
        )


# A field assignment in Kaitai-generated code: "self.name = ..." or "self.name.append(...)".
_ASSIGNMENT = re.compile(r"\s*self\.([A-Za-z_][A-Za-z0-9_]*)(?:(\.append\()| = )")


def _recover_partial(message: KaitaiStruct, exc: BaseException) -> str | None:
    """Attach the structures being read when ``exc`` occurred to their parents.

    A structure is assigned to its parent only once it has been read completely, so
    the structures decoding stopped in are reachable only from the traceback. Each
    generated ``_read`` frame there is reading one field of its object, the
    assignment on its current line. Returns the path of the field being read.
    """
    frames = [
        (frame, line)
        for frame, line in traceback.walk_tb(exc.__traceback__)
        if isinstance(frame.f_locals.get("self"), KaitaiStruct)
        and frame.f_code.co_name not in ("__init__", "_fetch_instances")
    ]
    if not frames or frames[0][0].f_locals["self"] is not message:
        return None
    path = ""
    for index, (frame, line) in enumerate(frames):
        obj = frame.f_locals["self"]
        if frame.f_code.co_name != "_read":  # a value or parse instance (a property)
            return path + ("." if path else "") + frame.f_code.co_name
        match = _ASSIGNMENT.match(linecache.getline(frame.f_code.co_filename, line))
        if match is None:
            return path or None
        name, append = match.groups()
        path += ("." if path else "") + name
        child = frames[index + 1][0].f_locals["self"] if index + 1 < len(frames) else None
        if append:
            items = getattr(obj, name, None)
            if not isinstance(items, list):
                return path
            path += f"[{len(items)}]"
            if child is not None:
                items.append(child)
        elif child is not None and name not in vars(obj):
            setattr(obj, name, child)
    return path
