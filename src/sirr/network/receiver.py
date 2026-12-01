"""IPv4 unicast UDP reception on a dedicated thread."""

from __future__ import annotations

import queue
import socket
import threading
import time
from collections.abc import Callable
from datetime import datetime, timezone

from sirr.network.packet import RawPacket

# Largest possible UDP datagram; anything smaller would truncate payloads.
MAX_DATAGRAM_SIZE = 65535
DEFAULT_POLL_INTERVAL_SECONDS = 0.2


def _ignore(_: object) -> None:
    pass


class UdpReceiver:
    """Receives datagrams and puts ``RawPacket`` objects on a bounded queue.

    The receiver never blocks on the queue: when it is full, the packet is
    dropped and reported through ``on_drop``. Payloads are not interpreted.
    """

    def __init__(
        self,
        bind_ip: str,
        port: int,
        packets: queue.Queue[RawPacket],
        *,
        on_receive: Callable[[RawPacket], None] = _ignore,
        on_drop: Callable[[RawPacket], None] = _ignore,
        on_error: Callable[[OSError], None] = _ignore,
        poll_interval: float = DEFAULT_POLL_INTERVAL_SECONDS,
    ) -> None:
        self._bind_address = (bind_ip, port)
        self._packets = packets
        self._on_receive = on_receive
        self._on_drop = on_drop
        self._on_error = on_error
        self._poll_interval = poll_interval
        self._stop_event = threading.Event()
        # Held while a datagram is counted and queued, so that a marker queued by
        # put_marker falls between two datagrams of the counters too.
        self._queue_lock = threading.Lock()
        self._socket: socket.socket | None = None
        self._bound_address: tuple[str, int] | None = None
        self._thread: threading.Thread | None = None

    @property
    def address(self) -> tuple[str, int]:
        """Bound address once started; reports the actual port when port 0 was requested."""
        return self._bound_address or self._bind_address

    def start(self) -> None:
        """Bind the socket and start receiving. Raises ``OSError`` if binding fails."""
        if self._thread is not None:
            raise RuntimeError("receiver already started")
        sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        try:
            sock.bind(self._bind_address)
        except OSError:
            sock.close()
            raise
        sock.settimeout(self._poll_interval)
        host, port = sock.getsockname()[:2]
        self._bound_address = (host, port)
        self._socket = sock
        self._thread = threading.Thread(target=self._run, name="udp-receiver", daemon=True)
        self._thread.start()

    def stop(self, timeout: float = 5.0) -> None:
        self._stop_event.set()
        if self._thread is not None:
            self._thread.join(timeout)
        if self._socket is not None:
            self._socket.close()

    def _run(self) -> None:
        assert self._socket is not None
        while not self._stop_event.is_set():
            try:
                payload, (source_ip, source_port) = self._socket.recvfrom(MAX_DATAGRAM_SIZE)
            except TimeoutError:
                continue
            except OSError as exc:
                if self._stop_event.is_set():
                    break
                # For example ICMP port-unreachable reported as a reset on Windows.
                with self._queue_lock:
                    self._on_error(exc)
                self._stop_event.wait(self._poll_interval)
                continue

            packet = RawPacket(
                payload=payload,
                timestamp=datetime.now(timezone.utc),
                source_ip=source_ip,
                source_port=source_port,
            )
            with self._queue_lock:
                self._on_receive(packet)
                try:
                    self._packets.put_nowait(packet)
                except queue.Full:
                    self._on_drop(packet)

    def put_marker(self, marker: object, timeout: float,
                   on_queued: Callable[[], None] = lambda: None) -> bool:
        """Queue ``marker`` behind the datagrams received so far, never blocking reception.

        ``on_queued`` runs right after, before the next datagram is counted: what
        it reads of the counters belongs to the datagrams before the marker.
        Returns False if the queue had no room within ``timeout``.
        """
        deadline = time.monotonic() + timeout
        while True:
            with self._queue_lock:
                try:
                    self._packets.put_nowait(marker)  # type: ignore[arg-type]
                except queue.Full:
                    pass
                else:
                    on_queued()
                    return True
            if time.monotonic() >= deadline:
                return False
            time.sleep(0.01)
