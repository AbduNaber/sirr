from __future__ import annotations

import itertools
import socket

import udp_test_sender
from sirr.decoding import KaitaiDecoder


def test_demo_payloads_decode(demo_decoder: KaitaiDecoder) -> None:
    payloads = list(itertools.islice(udp_test_sender.demo_payloads(), 30))
    assert all(demo_decoder.decode(payload).ok for payload in payloads)
    assert len(set(payloads)) == len(payloads)


def test_every_nth_payload_is_invalid(demo_decoder: KaitaiDecoder) -> None:
    payloads = list(itertools.islice(udp_test_sender.demo_payloads(invalid_every=3), 12))
    results = [demo_decoder.decode(payload) for payload in payloads]
    assert [result.ok for result in results] == [True, True, False] * 4
    kinds = {result.error.kind for result in results if result.error is not None}
    assert kinds == {"EndOfStreamError", "ValidationNotEqualError"}


def test_send_delivers_count_datagrams() -> None:
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as receiver:
        receiver.bind(("127.0.0.1", 0))
        receiver.settimeout(30)
        host, port = receiver.getsockname()
        sent = udp_test_sender.send(host, port, iter([b"a", b"b", b"c", b"d"]), rate=1000, count=3)
        assert sent == 3
        assert [receiver.recv(16) for _ in range(3)] == [b"a", b"b", b"c"]
