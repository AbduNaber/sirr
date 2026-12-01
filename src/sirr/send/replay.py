"""``sirr replay``: send a recorded session's datagrams again, with their recorded timing.

Every datagram goes out with the bytes it was recorded with, decoding errors
included, at the same distance in time from the first one as when it was
received. Whatever listens (normally ``sirr run`` of the same protocol) sees the
session again and records it as a new session with today's parser and rules.
Dropped datagrams were never recorded and are not replayed.
"""

from __future__ import annotations

import socket
import time
from collections.abc import Callable, Iterable

from sirr.recording import SessionReader


def recorded(reader: SessionReader, numbers: Iterable[int]) -> Iterable[tuple[int, int, bytes]]:
    """(message number, receive time in µs, payload) of the given messages."""
    for number in numbers:
        header, payload = reader.frame(number)
        yield number, header.timestamp_us, payload


def replay(host: str, port: int, items: Iterable[tuple[int, int, bytes]],
           progress: Callable[[int, int], None] | None = None,
           clock: Callable[[], float] = time.monotonic, sleep: Callable[[float], None] = time.sleep,
           sent_one: Callable[[], None] | None = None) -> int:
    """Send the items with their recorded spacing; returns how many were sent (Ctrl+C stops).

    ``progress`` is called about once a second with the last message number and its
    recorded time in µs; ``sent_one`` after each datagram (the status file of
    ``sirr.send.progress``, which writes at most twice a second).
    """
    sent = 0
    start: float | None = None
    first_us = 0
    last_report = 0.0
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
        try:
            for number, time_us, payload in items:
                if start is None:
                    start, first_us = clock(), time_us
                delay = start + (time_us - first_us) / 1e6 - clock()
                if delay > 0:
                    sleep(delay)
                sock.sendto(payload, (host, port))
                sent += 1
                if sent_one is not None:
                    sent_one()
                if progress is not None and clock() - last_report >= 1.0:
                    last_report = clock()
                    progress(number, time_us)
        except KeyboardInterrupt:
            pass
    return sent
