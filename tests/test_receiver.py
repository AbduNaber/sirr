from __future__ import annotations

import queue
import socket
import time
from collections.abc import Iterator
from datetime import datetime, timezone

import pytest

from conftest import wait_until
from sirr.network import RawPacket, UdpReceiver


@pytest.fixture
def sender() -> Iterator[socket.socket]:
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
        sock.bind(("127.0.0.1", 0))
        yield sock


def _start(packets: queue.Queue[RawPacket], **callbacks: object) -> UdpReceiver:
    receiver = UdpReceiver("127.0.0.1", 0, packets, poll_interval=0.05, **callbacks)  # type: ignore[arg-type]
    receiver.start()
    return receiver


def test_receives_payload_and_source_metadata(sender: socket.socket) -> None:
    packets: queue.Queue[RawPacket] = queue.Queue()
    received: list[RawPacket] = []
    receiver = _start(packets, on_receive=received.append)
    try:
        before = datetime.now(timezone.utc)
        sender.sendto(b"\x01\x02\x03", receiver.address)
        packet = packets.get(timeout=30)
        after = datetime.now(timezone.utc)
    finally:
        receiver.stop()

    assert packet.payload == b"\x01\x02\x03"
    assert (packet.source_ip, packet.source_port) == sender.getsockname()
    assert before <= packet.timestamp <= after
    assert packet.timestamp.tzinfo is timezone.utc
    assert received == [packet]


@pytest.mark.parametrize("size", [0, 1, 512, 1400, 8192])
def test_payloads_are_preserved_byte_for_byte(sender: socket.socket, size: int) -> None:
    payload = bytes(index % 256 for index in range(size))
    packets: queue.Queue[RawPacket] = queue.Queue()
    receiver = _start(packets)
    try:
        sender.sendto(payload, receiver.address)
        assert packets.get(timeout=30).payload == payload
    finally:
        receiver.stop()


def test_datagrams_keep_their_boundaries(sender: socket.socket) -> None:
    packets: queue.Queue[RawPacket] = queue.Queue()
    receiver = _start(packets)
    try:
        for index in range(20):
            sender.sendto(bytes([index]) * (index + 1), receiver.address)
        payloads = [packets.get(timeout=30).payload for _ in range(20)]
    finally:
        receiver.stop()
    assert payloads == [bytes([index]) * (index + 1) for index in range(20)]


def test_full_queue_drops_new_packets_without_blocking(sender: socket.socket) -> None:
    packets: queue.Queue[RawPacket] = queue.Queue(maxsize=2)
    received: list[RawPacket] = []
    dropped: list[RawPacket] = []
    receiver = _start(packets, on_receive=received.append, on_drop=dropped.append)
    try:
        for index in range(6):
            sender.sendto(bytes([index]), receiver.address)
        assert wait_until(lambda: len(received) == 6, 30)
        # The receiver is still running after dropping.
        sender.sendto(b"late", receiver.address)
        assert wait_until(lambda: len(received) == 7, 30)
    finally:
        receiver.stop()

    assert [packets.get_nowait().payload for _ in range(2)] == [b"\x00", b"\x01"]
    assert [packet.payload for packet in dropped] == [b"\x02", b"\x03", b"\x04", b"\x05", b"late"]


def test_port_in_use_raises_on_start() -> None:
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as occupied:
        occupied.bind(("127.0.0.1", 0))
        receiver = UdpReceiver("127.0.0.1", occupied.getsockname()[1], queue.Queue())
        with pytest.raises(OSError):
            receiver.start()


def test_stop_is_prompt_and_releases_the_port() -> None:
    receiver = _start(queue.Queue())
    address = receiver.address
    started = time.monotonic()
    receiver.stop()
    assert time.monotonic() - started < 1.0

    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as rebind:
        rebind.bind(address)


def test_socket_errors_are_reported_and_reception_continues(sender: socket.socket) -> None:
    packets: queue.Queue[RawPacket] = queue.Queue()
    errors: list[OSError] = []
    receiver = _start(packets, on_error=errors.append)

    real_socket = receiver._socket
    assert real_socket is not None

    class FlakySocket:
        """Fails once, then delegates to the real socket."""

        failed = False

        def recvfrom(self, size: int) -> tuple[bytes, tuple[str, int]]:
            if not self.failed:
                self.failed = True
                raise ConnectionResetError("simulated reset")
            return real_socket.recvfrom(size)

        def __getattr__(self, name: str) -> object:
            return getattr(real_socket, name)

    receiver._socket = FlakySocket()  # type: ignore[assignment]
    try:
        assert wait_until(lambda: len(errors) == 1, 30)
        sender.sendto(b"after error", real_socket.getsockname())
        assert packets.get(timeout=30).payload == b"after error"
    finally:
        receiver.stop()
    assert isinstance(errors[0], ConnectionResetError)
