"""The selection on a UDP port, for one protocol or several (docs/DECISIONS.md, D-06 to
D-08, D-17, D-42).

A ``SharedPort`` opens the port one time. Its dispatcher thread decodes each
datagram with each protocol, selects one by ``select_protocol`` and puts the
datagram, with the decode result, on that run's queue; the run's worker does not
decode it again. A datagram that no protocol takes goes to the port's unmatched
session. Reception itself never decodes: the receiver only queues.

A protocol whose schema fixes the size of its messages is not decoded first for a
datagram of another size: it cannot read that datagram to its end. It is
decoded only when the selection still needs it: when it has an ID check and no protocol
with an ID check reads the datagram whole (a datagram of another size can pass its ID
checks and fail later, D-17), or when no protocol takes the datagram (the unmatched
record names why each protocol does not). The selection is thus the same as when each
protocol decodes each datagram, only cheaper.

A protocol alone on its port works the same way, as a port with one run (D-17, D-42):
a datagram it does not read to its end goes to the port's unmatched session (with an ID
check, unless it passes the ID checks and fails later: then it is a broken message of the
protocol), so that its own session holds only its own messages.

``check_shared_port`` is the check before start: sample messages of each protocol
must go to their own protocol, or SIRR does not start. Its result is kept in the data
folder (``sirr.run.check_cache``): a next start with the same protocols
takes it at once.
"""

from __future__ import annotations

import queue
import threading
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from sirr.core import (
    DecodedPacket,
    MonitorState,
    QueueMarker,
    Selection,
    is_candidate,
    passed_id_checks,
    rejection,
    select_protocol,
)
from sirr.decoding import DecodeResult, KaitaiDecoder, TechnicalError
from sirr.network import RawPacket, UdpReceiver
from sirr.protocols.recognition import Recognition
from sirr.run.runspec import RunSpec

UNMATCHED = "Unmatched"
AMBIGUOUS = "Ambiguous"
SAMPLES_PER_PROTOCOL = 10
# The version of the check before start (``check_shared_port``): part of the key of its kept
# results (``sirr.run.check_cache``). Add one whenever the check can give another result for
# the same protocols: another sample, selection, refusal text, note or size.
# Version 2: a sample larger than a datagram is refused as soon as it is larger, so the
# note of a protocol whose smallest sample is too large no longer gives its exact size.
CHECK_VERSION = 2
# Largest array count of the samples: small, medium and large messages.
SAMPLE_COUNTS = (3, 20, 200)
_STOP = object()


def unmatched_name(port: int) -> str:
    """The name under which the unmatched datagrams of a port are recorded and shown."""
    return f"port-{port}-unmatched"


def schema_of(run: RunSpec) -> Path | None:
    """The .ksy of the run's protocol, if it is installed."""
    return run.schema


def shared_ports(runs: Sequence[RunSpec]) -> dict[int, list[int]]:
    """The ports that two or more of the runs use, with the indexes of those runs."""
    users: dict[int, list[int]] = {}
    for index, run in enumerate(runs):
        users.setdefault(run.port, []).append(index)
    return {port: indexes for port, indexes in users.items() if len(indexes) > 1}


def ports_of(runs: Sequence[RunSpec]) -> dict[int, list[int]]:
    """Each port of the runs, with the indexes of the runs that use it. Every port is
    selected, with an unmatched session: alone or shared, a protocol's session holds only
    the datagrams it reads (D-17, D-42)."""
    users: dict[int, list[int]] = {}
    for index, run in enumerate(runs):
        users.setdefault(run.port, []).append(index)
    return users


@dataclass(slots=True)
class _Member:
    name: str
    decoder: KaitaiDecoder | None  # None for the unmatched session
    has_id: bool
    packets: queue.Queue[object]
    state: MonitorState
    on_drop: Callable[[RawPacket], None]
    id_places: frozenset[str] = frozenset()  # where the ID checks are in the schema
    id_paths: tuple[str, ...] = ()  # the fields they check
    # The size of every message of the protocol, when the schema fixes it and the check
    # before start confirmed it (``SharedPort.use_sizes``); None: decoded for each datagram.
    size: int | None = None


@dataclass(slots=True)
class _Forward:
    """A marker for one member, kept in order with the datagrams of the port."""

    member: _Member
    marker: QueueMarker
    on_queued: Callable[[], None]


class MemberReceiver:
    """What a ``MonitorApp`` of a shared port uses in place of its own ``UdpReceiver``."""

    def __init__(self, port: SharedPort, member: _Member) -> None:
        self._port = port
        self._member = member

    @property
    def address(self) -> tuple[str, int]:
        return self._port.receiver.address

    def start(self) -> None:
        self._port.start()

    def stop(self, timeout: float = 5.0) -> None:
        self._port.stop(timeout)

    def put_marker(self, marker: object, timeout: float,
                   on_queued: Callable[[], None] = lambda: None) -> bool:
        """Queue ``marker`` behind the datagrams received so far.

        ``on_queued`` runs when the dispatcher passes the marker on: then every
        earlier datagram is counted, and no later one.
        """
        assert isinstance(marker, QueueMarker)
        try:
            self._port.incoming.put(_Forward(self._member, marker, on_queued), timeout=timeout)
        except queue.Full:
            return False
        return True


class SharedPort:
    def __init__(self, bind_ip: str, port: int, capacity: int) -> None:
        self.port = port
        self.incoming: queue.Queue[object] = queue.Queue(maxsize=capacity)
        self.receiver = UdpReceiver(bind_ip, port, self.incoming,  # type: ignore[arg-type]
                                    on_drop=self._dropped, on_error=self._error)
        self._members: list[_Member] = []
        self._unmatched: _Member | None = None
        self._lock = threading.Lock()
        self._thread: threading.Thread | None = None
        self._stopped = False

    def member(self, name: str, decoder: KaitaiDecoder, recognized: Recognition | None,
               packets: queue.Queue[object], state: MonitorState,
               on_drop: Callable[[RawPacket], None]) -> MemberReceiver:
        """Add a run, in the order of the command; ``recognized``: its protocol's ID checks."""
        has_id = recognized is not None and recognized.has_id
        member = _Member(name, decoder, has_id, packets, state, on_drop,
                         frozenset(recognized.places) if recognized is not None else frozenset(),
                         tuple(path for path, _ in recognized.checks) if recognized is not None else ())
        self._members.append(member)
        return MemberReceiver(self, member)

    def use_sizes(self, sizes: Sequence[int | None]) -> None:
        """The fixed message size of each member, in the order they were added
        (``CheckResult.sizes``); None for a protocol to decode with each datagram.

        Only a decoder that must read a datagram to its last byte (D-11) is left out by
        size: one that ignores the bytes left could read a longer datagram.
        """
        for member, size in zip(self._members, sizes, strict=True):
            member.size = size if getattr(member.decoder, "whole", False) else None

    def unmatched(self, packets: queue.Queue[object], state: MonitorState,
                  on_drop: Callable[[RawPacket], None]) -> MemberReceiver:
        """The session that records the datagrams no protocol reads to its end."""
        self._unmatched = _Member(unmatched_name(self.port), None, False, packets, state, on_drop)
        return MemberReceiver(self, self._unmatched)

    # Start and stop: the first member starts the port, the first stop stops it.

    def start(self) -> None:
        with self._lock:
            if self._thread is not None:
                return
            self.receiver.start()  # raises OSError if the port cannot be opened
            self._thread = threading.Thread(target=self._run, name=f"port-{self.port}", daemon=True)
            self._thread.start()

    def stop(self, timeout: float = 5.0) -> None:
        """Stop receiving, then pass every datagram received so far on."""
        with self._lock:
            if self._stopped or self._thread is None:
                self._stopped = True
                return
            self._stopped = True
        self.receiver.stop(timeout)
        try:
            self.incoming.put(_STOP, timeout=timeout)
        except queue.Full:
            return
        self._thread.join(timeout)

    # The dispatcher thread ---------------------------------------------------

    def _run(self) -> None:
        while True:
            item = self.incoming.get()
            if item is _STOP:
                return
            if isinstance(item, _Forward):
                item.on_queued()
                try:
                    item.member.packets.put(item.marker, timeout=5.0)
                except queue.Full:
                    pass  # the switch times out, as with a full queue of a single config
                continue
            assert isinstance(item, RawPacket)
            self._dispatch(item)

    def _dispatch(self, packet: RawPacket) -> None:
        members = self._members
        payload = packet.payload
        # None: left out, its fixed size is not the size of the datagram (not decoded yet).
        found: list[DecodeResult | None] = [
            _decode(member, payload) if member.size is None or member.size == len(payload) else None
            for member in members]
        selection = self._select(found)
        if None in found and not _identified(selection, members):
            # A protocol with an ID check can still take a datagram of another size as a
            # broken message of it (D-17): decode those left out. The others cannot change
            # the selection; they are decoded when no protocol takes it, for the reasons.
            found = [_decode(member, payload) if result is None and member.has_id else result
                     for member, result in zip(members, found, strict=True)]
            selection = self._select(found)
            if selection.index is None:
                found = [_decode(member, payload) if result is None else result
                         for member, result in zip(members, found, strict=True)]
        results = [result if result is not None else _LEFT_OUT for result in found]
        if selection.index is None:
            target = self._unmatched
            assert target is not None
            reasons = "; ".join(f"{member.name}: {rejection(result)}"
                                for member, result in zip(members, results, strict=True))
            what = "the protocol" if len(members) == 1 else "no protocol"
            verb = "does not read" if len(members) == 1 else "reads"
            error = TechnicalError(UNMATCHED, f"{what} on port {self.port} {verb} this "
                                              f"datagram to its end ({reasons})")
            item = DecodedPacket(packet, DecodeResult(None, error, len(packet.payload), 0))
        elif selection.ambiguous:
            # D-12: SIRR does not guess. The datagram goes to no protocol; it is kept
            # with the unmatched ones, with the protocols that could read it.
            target = self._unmatched
            assert target is not None
            names = [members[index].name for index in (selection.index, *selection.others)]
            listed = ", ".join(names[:-1]) + f" and {names[-1]}"
            every = "all" if len(names) > 2 else "both"
            if selection.broken:
                text = f"this datagram passes the ID checks of {every} {listed}, and fails later in each"
            else:
                text = f"{listed} {every} read this datagram to its end, and no ID check decides"
            error = TechnicalError(AMBIGUOUS, text)
            item = DecodedPacket(packet, DecodeResult(None, error, len(packet.payload), 0))
        else:
            target = members[selection.index]
            item = DecodedPacket(packet, results[selection.index])
        target.state.record_received(packet)
        try:
            target.packets.put_nowait(item)
        except queue.Full:
            target.on_drop(packet)

    def _select(self, found: Sequence[DecodeResult | None]) -> Selection:
        """The selection when the protocols left out (None) are not candidates and passed
        no ID check."""
        members = self._members
        passed = [result is not None and passed_id_checks(result, member.id_places, member.id_paths)
                  for member, result in zip(members, found, strict=True)]
        return select_protocol([result if result is not None else _LEFT_OUT for result in found],
                               [member.has_id for member in members], passed)

    def _dropped(self, packet: RawPacket) -> None:
        """No room to wait for the selection: counted with the unmatched session."""
        if self._unmatched is not None:
            self._unmatched.state.record_received(packet)
            self._unmatched.on_drop(packet)

    def _error(self, error: OSError) -> None:
        for member in [*self._members, *([self._unmatched] if self._unmatched else [])]:
            member.state.record_socket_error(error)


def _decode(member: _Member, payload: bytes) -> DecodeResult:
    assert member.decoder is not None
    return member.decoder.decode(payload)


def _identified(selection: Selection, members: Sequence[_Member]) -> bool:
    """Whether a protocol with an ID check reads the datagram to its end (the first level of
    the selection): no protocol left out could change it."""
    return selection.index is not None and not selection.broken and members[selection.index].has_id


# What the selection sees of a protocol left out by size: no candidate, no ID check passed.
_LEFT_OUT = DecodeResult(None, TechnicalError("LeftOut", "not decoded: another size"), 0, 0)


@dataclass(frozen=True, slots=True)
class CheckResult:
    problem: str | None  # why the protocols cannot share the port; None: they can
    notes: tuple[str, ...] = ()  # what the check could not do
    # For each protocol, the fixed size of its messages when its samples confirm the size
    # its schema fixes (``SharedPort.use_sizes``); None: decoded for each datagram.
    sizes: tuple[int | None, ...] = ()


def check_shared_port(port: int, names: Sequence[str], decoders: Sequence[KaitaiDecoder],
                      has_id: Sequence[bool], schemas: Sequence[Path | None],
                      recognized: Sequence[Recognition | None] | None = None,
                      samples: int = SAMPLES_PER_PROTOCOL) -> CheckResult:
    """Give sample messages of each protocol to the selection (D-08, D-12).

    A sample that goes to another protocol, or is ambiguous, is a problem: SIRR
    cannot tell the two protocols apart. Samples are made from each schema as
    ``sirr send`` makes them, with small and large array counts, so that sizes far
    from the smallest are tried too. Two protocols without an ID check whose sizes
    can be equal give a note: some of their datagrams may be ambiguous.

    The same samples confirm the exact size of a protocol's schema (``recognized``):
    its own parser must read one of them to its end, and every sample must have that
    size. Otherwise its size is not used to leave it out (``CheckResult.sizes``).
    """
    from sirr.send.ksy_sample import KsySampleGenerator  # only at start, only when shared
    from sirr.protocols.schema import SchemaError, read_schema

    notes: list[str] = []
    sizes: list[int | None] = [None] * len(names)
    for own, schema in enumerate(schemas):
        if schema is None:
            notes.append(f"{names[own]}: its schema (.ksy) was not found; it was not checked")
            continue
        try:
            document: Path | dict[str, Any] = read_schema(schema)  # once, not for each sample
        except SchemaError:
            document = schema  # the generator gives the error
        fixed = recognized[own].exact_size if recognized is not None and recognized[own] is not None else None
        confirmed = refuted = False
        for max_count in SAMPLE_COUNTS:
            payloads = []
            for seed in range(samples):
                try:
                    payloads.append(KsySampleGenerator(document, max_count, seed).valid().payload)
                except Exception as exc:  # a schema the generator cannot handle, or too large
                    if max_count == SAMPLE_COUNTS[0] and not payloads:
                        notes.append(f"{names[own]}: no sample messages could be made ({exc}); "
                                     "it was not checked")
                    break
            for payload in payloads:
                results = [decoder.decode(payload) for decoder in decoders]
                if len(payload) != fixed:
                    refuted = True
                elif is_candidate(results[own]):
                    confirmed = True
                selection = select_protocol(results, has_id)
                if selection.index is None or not is_candidate(results[own]):
                    continue  # not a message its own protocol reads to its end: no evidence
                if selection.index != own or selection.ambiguous:
                    other = selection.index if selection.index != own else selection.others[0]
                    return CheckResult(
                        f"{names[own]} and {names[other]} share port {port}, and SIRR cannot tell "
                        f"them apart: a sample message of {names[own]} ({len(payload)} bytes) is read "
                        f"to its end by {names[other]} too, and no ID check decides. Add an ID check "
                        f"to {names[own]} (std::assert(field == value, ...) in its pattern), or send "
                        "them to different ports.", tuple(notes))
            if not payloads:
                break  # larger samples cannot be made either
        if fixed is not None and confirmed and not refuted:
            sizes[own] = fixed
    if recognized is not None:
        notes += _size_overlaps(port, names, has_id, recognized)
    return CheckResult(None, tuple(notes), tuple(sizes))


def _size_overlaps(port: int, names: Sequence[str], has_id: Sequence[bool],
                   recognized: Sequence[Recognition | None]) -> list[str]:
    """Pairs of protocols without an ID check whose sizes can be equal."""
    notes = []
    for first in range(len(names)):
        for second in range(first + 1, len(names)):
            a, b = recognized[first], recognized[second]
            if has_id[first] or has_id[second] or a is None or b is None:
                continue
            if a.fixed_size is not None and b.fixed_size is not None and a.fixed_size != b.fixed_size:
                continue
            notes.append(f"{names[first]} and {names[second]} can have the same size and have no ID "
                         "check: SIRR may not tell some datagrams apart (they are kept in "
                         f"{unmatched_name(port)} as Ambiguous)")
    return notes
