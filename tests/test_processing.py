from __future__ import annotations

import queue
import threading
from datetime import datetime, timezone

import pytest

from demo_messages import build_message
from sirr.core import DecodeStatus, ProcessingResult, ProcessingWorker, process_packet
from sirr.decoding import DecodeResult, KaitaiDecoder, NormalizedStruct
from sirr.network import RawPacket


def _packet(payload: bytes) -> RawPacket:
    return RawPacket(payload, datetime.now(timezone.utc), "127.0.0.1", 40000)


def test_valid_packet_is_decoded_and_normalized(demo_decoder: KaitaiDecoder) -> None:
    packet = _packet(build_message(sequence=9))
    result = process_packet(packet, demo_decoder)

    assert result.decode_status is DecodeStatus.DECODED
    assert result.raw_packet is packet
    assert result.technical_error is None
    assert result.decoded_message is not None
    assert isinstance(result.normalized_message, NormalizedStruct)
    header = result.normalized_message.fields["header"]
    assert isinstance(header, NormalizedStruct) and header.fields["sequence"] == 9


def test_malformed_packet_is_a_technical_error(demo_decoder: KaitaiDecoder) -> None:
    packet = _packet(build_message()[:5])
    result = process_packet(packet, demo_decoder)

    assert result.decode_status is DecodeStatus.ERROR
    assert result.raw_packet.payload == build_message()[:5]
    assert result.decoded_message is None and result.normalized_message is None
    assert result.technical_error is not None
    assert result.technical_error.kind == "EndOfStreamError"


class _FailingDecoder(KaitaiDecoder):
    def __init__(self) -> None:
        pass

    def decode(self, payload: bytes) -> DecodeResult:
        raise RuntimeError("unexpected decoder failure")


def test_unexpected_decoder_exception_is_a_technical_error() -> None:
    result = process_packet(_packet(b"\x00"), _FailingDecoder())
    assert result.decode_status is DecodeStatus.ERROR
    assert result.technical_error is not None
    assert result.technical_error.kind == "RuntimeError"


def test_worker_processes_packets_in_order_and_survives_errors(
    demo_decoder: KaitaiDecoder,
) -> None:
    packets: queue.Queue[RawPacket] = queue.Queue()
    results: list[ProcessingResult] = []
    worker = ProcessingWorker(packets, demo_decoder, results.append)
    payloads = [build_message(sequence=1), b"", b"\xff" * 40, build_message(sequence=2)]
    for payload in payloads:
        packets.put(_packet(payload))

    worker.start()
    assert worker.stop(timeout=60)

    assert [result.raw_packet.payload for result in results] == payloads
    assert [result.decode_status for result in results] == [
        DecodeStatus.DECODED,
        DecodeStatus.ERROR,
        DecodeStatus.ERROR,
        DecodeStatus.DECODED,
    ]


def test_stop_drains_every_queued_packet(demo_decoder: KaitaiDecoder) -> None:
    packets: queue.Queue[RawPacket] = queue.Queue(maxsize=100)
    results: list[ProcessingResult] = []
    worker = ProcessingWorker(packets, demo_decoder, results.append)
    worker.start()
    for sequence in range(100):
        packets.put(_packet(build_message(sequence=sequence)))

    assert worker.stop(timeout=60)
    assert len(results) == 100
    assert packets.empty()


def test_result_handler_errors_do_not_stop_the_worker(
    demo_decoder: KaitaiDecoder, caplog: pytest.LogCaptureFixture
) -> None:
    packets: queue.Queue[RawPacket] = queue.Queue()
    handled: list[ProcessingResult] = []

    def handler(result: ProcessingResult) -> None:
        handled.append(result)
        if len(handled) == 1:
            raise ValueError("handler failure")

    worker = ProcessingWorker(packets, demo_decoder, handler)
    packets.put(_packet(build_message()))
    packets.put(_packet(build_message()))
    worker.start()
    assert worker.stop(timeout=60)

    assert len(handled) == 2
    assert "handler failure" in caplog.text


def test_stop_reports_timeout_when_worker_cannot_drain(demo_decoder: KaitaiDecoder) -> None:
    release = threading.Event()
    packets: queue.Queue[RawPacket] = queue.Queue(maxsize=1)
    worker = ProcessingWorker(packets, demo_decoder, lambda result: release.wait())
    worker.start()
    packets.put(_packet(build_message()))  # blocks the worker in the handler
    packets.put(_packet(build_message()))  # fills the queue

    try:
        assert worker.stop(timeout=0.2) is False
    finally:
        release.set()
    assert worker.stop(timeout=60)


def test_stop_without_start_is_a_no_op(demo_decoder: KaitaiDecoder) -> None:
    assert ProcessingWorker(queue.Queue(), demo_decoder, lambda result: None).stop()


def test_failed_packet_keeps_the_fields_read_before(demo_decoder: KaitaiDecoder) -> None:
    result = process_packet(_packet(build_message(sequence=3)[:12]), demo_decoder)
    assert result.decode_status is DecodeStatus.ERROR
    assert result.normalized_message is None and result.warnings == ()
    assert result.partial_message is not None
    header = result.partial_message.fields["header"]
    assert isinstance(header, NormalizedStruct) and header.fields["sequence"] == 3


def test_failed_packet_without_any_field_has_no_partial_message(
    demo_decoder: KaitaiDecoder,
) -> None:
    result = process_packet(_packet(b""), demo_decoder)
    assert result.decode_status is DecodeStatus.ERROR and result.partial_message is None
