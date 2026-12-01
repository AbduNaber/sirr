"""Decoding of received packets on a dedicated worker thread."""

from __future__ import annotations

import logging
import queue
import threading
from collections.abc import Callable
from dataclasses import dataclass, replace
from enum import StrEnum

from kaitaistruct import KaitaiStruct

from sirr.core.rules import FieldWarning, RuleEvaluator
from sirr.decoding import (
    DecodeResult,
    KaitaiDecoder,
    NormalizationError,
    NormalizedStruct,
    TechnicalError,
    normalize,
)
from sirr.network import RawPacket

logger = logging.getLogger(__name__)

_STOP = object()


class QueueMarker:
    """Passed through the datagram queue in order with the datagrams.

    Everything queued before a marker is processed before the worker hands the
    marker to ``on_marker``; everything after it, after.
    """


def _ignore_marker(marker: QueueMarker) -> None:
    pass


class DecodeStatus(StrEnum):
    DECODED = "decoded"
    ERROR = "error"
    # Stopped at an ID check of the schema: a message of another type, not of this
    # protocol (docs/DECISIONS.md, D-17). Recorded and counted, never shown or warned about.
    UNMATCHED = "unmatched"


def is_id_mismatch(error: TechnicalError | None, id_checks: frozenset[str]) -> bool:
    """Whether a decoding error is the failure of one of the schema's ID checks
    (``id_checks``: their places in the schema, such as ``/types/header/seq/0``)."""
    return (error is not None and error.kind.startswith("Validation")
            and error.schema_path is not None and error.schema_path in id_checks)


@dataclass(frozen=True, slots=True)
class ProcessingResult:
    raw_packet: RawPacket
    decode_status: DecodeStatus
    decoded_message: KaitaiStruct | None = None
    normalized_message: NormalizedStruct | None = None
    technical_error: TechnicalError | None = None
    warnings: tuple[FieldWarning, ...] = ()
    # For a decoding error: the fields read before decoding stopped, if any.
    partial_message: NormalizedStruct | None = None


@dataclass(frozen=True, slots=True)
class DecodedPacket:
    """A datagram decoded already (by the selection of a shared port), with a note.

    The worker uses the decode result instead of decoding again; a note becomes a
    warning of the message.
    """

    packet: RawPacket
    decoded: DecodeResult
    note: str | None = None


_NO_RULES = RuleEvaluator(())


def process_packet(
    packet: RawPacket, decoder: KaitaiDecoder, rules: RuleEvaluator = _NO_RULES,
    decoded: DecodeResult | None = None, id_checks: frozenset[str] = frozenset(),
) -> ProcessingResult:
    """Decode, normalize and check one packet. Never raises for bad payloads.

    Rule violations become warnings and never change a successful decode
    status, not even if evaluating the rules fails unexpectedly. ``decoded`` is
    the decode result if the packet was decoded already. A decode that fails at
    one of ``id_checks`` is UNMATCHED rather than an error (D-17).
    """
    try:
        if decoded is None:
            decoded = decoder.decode(packet.payload)
        if decoded.message is None:
            if is_id_mismatch(decoded.error, id_checks):
                return ProcessingResult(packet, DecodeStatus.UNMATCHED, technical_error=decoded.error)
            return ProcessingResult(
                packet, DecodeStatus.ERROR, technical_error=decoded.error,
                partial_message=_normalize_partial(decoded.partial),
            )
        normalized = normalize(decoded.message)
    except NormalizationError as exc:
        return ProcessingResult(packet, DecodeStatus.ERROR, technical_error=exc.error)
    except Exception as exc:
        return ProcessingResult(
            packet, DecodeStatus.ERROR, technical_error=TechnicalError.from_exception(exc)
        )
    try:
        warnings = rules.evaluate(normalized)
    except Exception as exc:
        warnings = (FieldWarning((), f"rule evaluation failed: {type(exc).__name__}: {exc}"),)
    return ProcessingResult(
        packet,
        DecodeStatus.DECODED,
        decoded_message=decoded.message,
        normalized_message=normalized,
        warnings=warnings,
    )


def _normalize_partial(partial: KaitaiStruct | None) -> NormalizedStruct | None:
    if partial is None:
        return None
    try:
        message = normalize(partial, partial=True)
    except Exception:
        return None  # the error itself is still reported
    return message if _has_values(message) else None


def _has_values(value: object) -> bool:
    """Whether a partial message holds any field value, not only empty structures."""
    if isinstance(value, NormalizedStruct):
        return any(_has_values(field) for field in value.fields.values())
    if isinstance(value, list):
        return any(_has_values(item) for item in value)
    return True


class ProcessingWorker:
    """Consumes packets from a queue and reports a ``ProcessingResult`` for each.

    ``stop`` lets the worker finish every packet already queued before exiting.
    """

    def __init__(
        self,
        packets: queue.Queue[RawPacket],
        decoder: KaitaiDecoder,
        on_result: Callable[[ProcessingResult], None],
        rules: RuleEvaluator = _NO_RULES,
        on_marker: Callable[[QueueMarker], None] = _ignore_marker,
        id_checks: frozenset[str] = frozenset(),
    ) -> None:
        self._packets: queue.Queue[object] = packets  # type: ignore[assignment]
        self._decoder = decoder
        self._id_checks = id_checks
        self._rules = rules
        self._on_result = on_result
        self._on_marker = on_marker
        self._thread: threading.Thread | None = None

    @property
    def decoder(self) -> KaitaiDecoder:
        return self._decoder

    def start(self) -> None:
        if self._thread is not None:
            raise RuntimeError("worker already started")
        self._thread = threading.Thread(target=self._run, name="processing-worker", daemon=True)
        self._thread.start()

    def stop(self, timeout: float = 5.0) -> bool:
        """Drain queued packets and stop. Returns False if draining timed out."""
        if self._thread is None:
            return True
        try:
            self._packets.put(_STOP, timeout=timeout)
        except queue.Full:
            return False
        self._thread.join(timeout)
        return not self._thread.is_alive()

    def _run(self) -> None:
        while True:
            item = self._packets.get()
            if item is _STOP:
                return
            if isinstance(item, QueueMarker):
                try:
                    self._on_marker(item)
                except Exception:
                    logger.exception("unexpected error while handling a queue marker")
                continue
            try:
                if isinstance(item, DecodedPacket):
                    result = process_packet(item.packet, self._decoder, self._rules, item.decoded,
                                            self._id_checks)
                    if item.note:
                        result = replace(result, warnings=(*result.warnings, FieldWarning((), item.note)))
                else:
                    assert isinstance(item, RawPacket)
                    result = process_packet(item, self._decoder, self._rules, id_checks=self._id_checks)
                self._on_result(result)
            except Exception:
                logger.exception("unexpected error while handling a processing result")
