"""Measure the selection of a shared port: N protocols on one UDP port.

Usage:
    python scripts/benchmark_shared.py [--protocols 9] [--cases all] [--sizes large,small]
        [--rate 900] [--seconds 2] [--no-search] [--quick] [--directory DIR]

On a shared port the dispatcher thread selects the protocol of each datagram (D-07). This
script makes N protocols on one port from small generated .ksy files (no protocol of a
user), adds them with the normal ``sirr protocol add`` path and builds the monitors as
``sirr run p1 ... pN --port P`` does (the check before start included). Then, for each
case:

- the cost of the selection of one datagram: the dispatcher's ``_dispatch`` alone, on
  valid messages of each protocol in turn, in this thread (microseconds of processor
  time; its share of one core at --rate is the rate times the cost);
- the real ``sirr run``: datagrams sent over UDP by a separate process at --rate for
  --seconds, the processor time of the dispatcher thread (its share of one core) and
  whether every datagram was recorded;
- the highest rate at which every datagram is recorded (all of ``sirr run``: receiver,
  dispatcher, workers and writers in one Python process), unless --no-search.

The cases: ``fixed`` (each protocol a different fixed size, no ID check), ``fixed-id``
(the same with an ID check), ``same-id`` (one fixed size, an ID check each),
``variable-id`` (a count and an array, an ID check each) and ``mixed`` (different fixed
sizes, an ID check in every second protocol). Message sizes: ``large`` about 1.4 KB
(100 items of 14 bytes), ``small`` about 40 bytes.

A sibling of benchmark_live.py, not one of its parts: that one measures the report
server on a session that is recorded; this one measures the receiving side of
``sirr run`` and shares none of its options.
"""

from __future__ import annotations

import argparse
import shutil
import statistics
import struct
import subprocess
import sys
import tempfile
import time
from collections.abc import Iterator, Sequence
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

from sirr.core import DecodedPacket
from sirr.network import RawPacket
from sirr.protocols.add import add_protocol
from sirr.protocols.library import DataFolder
from sirr.run.app import MonitorApp, MonitorGroup, create_apps
from sirr.run.runspec import build_runs
from sirr.run.shared import SharedPort

CASES = ("fixed", "fixed-id", "same-id", "variable-id", "mixed")
SIZES = ("large", "small")
RATE = 900.0
SECONDS = 2.0
DISPATCH_ROUNDS = 5  # timed rounds of the selection; the median is reported
DISPATCH_DATAGRAMS = 400  # datagrams of each round
LARGE_ITEMS = 100  # items of 14 bytes: about 1.4 KB
SMALL_ITEMS = 16  # items of 2 bytes: about 40 bytes
HIGHEST_RATE = 64_000.0  # the search stops here
SEARCH_STEPS = 4  # halvings between the last rate without loss and the first with loss


# The protocols -----------------------------------------------------------------------------


def has_id(case: str, index: int) -> bool:
    return case in ("fixed-id", "same-id", "variable-id") or (case == "mixed" and index % 2 == 1)


def item_count(case: str, size: str, index: int) -> int:
    """The items of a message of protocol ``index``: different for each protocol in the
    cases of different sizes."""
    base = LARGE_ITEMS if size == "large" else SMALL_ITEMS
    return base if case in ("same-id", "variable-id") else base + index


def schema_text(case: str, size: str, index: int) -> str:
    """A small .ksy: an ID field (with ``valid`` when the protocol has an ID check), a
    sequence number and an array of items, with a fixed count or a count field."""
    lines = ["meta:", f"  id: {protocol_name(case, size, index)}", "  endian: be", "seq:",
             "  - id: kind", "    type: u1"]
    if has_id(case, index):
        lines.append(f"    valid: {index + 1}")
    lines += ["  - id: sequence", "    type: u4"]
    item = "item" if size == "large" else "u2"
    if case == "variable-id":
        lines += ["  - id: count", "    type: u2", "  - id: items", f"    type: {item}",
                  "    repeat: expr", "    repeat-expr: count"]
    else:
        lines += ["  - id: items", f"    type: {item}", "    repeat: expr",
                  f"    repeat-expr: {item_count(case, size, index)}"]
    if size == "large":
        lines += ["types:", "  item:", "    seq:"]
        for name, kind in (("channel", "u1"), ("state", "u1"), ("value", "s4"), ("x", "f4"), ("y", "f4")):
            lines += [f"      - id: {name}", f"        type: {kind}"]
    return "\n".join(lines) + "\n"


def protocol_name(case: str, size: str, index: int) -> str:
    return f"bench_{case.replace('-', '_')}_{size}_{index + 1}"


def payload(case: str, size: str, index: int, number: int) -> bytes:
    """A valid message of protocol ``index`` (a fixture for the benchmark, not a parser:
    the protocols decode it with their generated parsers)."""
    count = item_count(case, size, index)
    head = struct.pack(">BI", index + 1, number)
    if case == "variable-id":
        head += struct.pack(">H", count)
    if size == "large":
        items = b"".join(struct.pack(">BBiff", n % 8, n % 3, number + n, 0.5 * n, -1.5)
                         for n in range(count))
    else:
        items = b"".join(struct.pack(">H", (number + n) & 0xFFFF) for n in range(count))
    return head + items


def add_protocols(data: DataFolder, case: str, size: str, count: int) -> list[str]:
    """The protocols of a case, added with the normal ``sirr protocol add`` path when they are
    not in the data folder yet."""
    names = []
    for index in range(count):
        name = protocol_name(case, size, index)
        if not (data.protocol_folder(name) / f"{name}.ksy").is_file():
            source = data.temp / f"{name}.ksy"
            source.parent.mkdir(parents=True, exist_ok=True)
            source.write_text(schema_text(case, size, index), encoding="utf-8")
            result = add_protocol(data, source)
            if not result.ok:
                raise SystemExit(f"{name} was not added: {result.lines}")
        names.append(name)
    return names


def free_udp_port() -> int:
    import socket

    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def monitors(data: DataFolder, names: Sequence[str], port: int) -> tuple[list[MonitorApp], SharedPort]:
    """The monitors of ``sirr run <names> --port <port>`` and their shared port."""
    data.settings_file.write_text("[network]\nbind_ip = 127.0.0.1\n", encoding="utf-8")
    runs = build_runs(data, list(names), [port], None, f"sirr run {' '.join(names)} --port {port}")
    apps, _ = create_apps(runs)
    shared = apps[0].receiver._port  # type: ignore[union-attr]
    assert isinstance(shared, SharedPort)
    return apps, shared


# The cost of the selection -----------------------------------------------------------------


def packets(case: str, size: str, count: int, datagrams: int) -> list[RawPacket]:
    now = datetime.now(timezone.utc)
    return [RawPacket(payload(case, size, number % count, number), now, "127.0.0.1", 4000)
            for number in range(datagrams)]


def selection_cost(shared: SharedPort, items: Sequence[RawPacket], rounds: int = DISPATCH_ROUNDS) -> float:
    """Seconds to select one datagram, processor time where its clock is fine enough (the
    median of ``rounds``); every datagram must go to a protocol."""
    queues = [member.packets for member in shared._members]
    # Windows counts thread time in steps of 15.6 ms, more than a round takes: there the
    # wall clock measures it (fine on an idle machine; the median leaves out busy rounds).
    # Windows counts thread time in 15.6 ms steps (its clock info claims 100 ns): a fine clock there.
    clock = time.perf_counter if sys.platform == "win32" else time.thread_time
    costs = []
    for _ in range(rounds):
        begin = clock()
        for packet in items:
            shared._dispatch(packet)
        costs.append((clock() - begin) / len(items))
        for packets_of_member in queues:
            while not packets_of_member.empty():
                item = packets_of_member.get_nowait()
                assert isinstance(item, DecodedPacket) and item.decoded.ok, "a valid message was not selected"
    unmatched = shared._unmatched
    assert unmatched is None or unmatched.packets.empty(), "a valid message went to the unmatched session"
    return statistics.median(costs)


# The real sirr run -----------------------------------------------------------------------

_SENDER = r"""
import socket, struct, sys, time
path, host, port, rate, seconds = sys.argv[1], sys.argv[2], int(sys.argv[3]), float(sys.argv[4]), float(sys.argv[5])
data = open(path, "rb").read()
payloads, at = [], 0
while at < len(data):
    (length,) = struct.unpack_from(">I", data, at)
    payloads.append(data[at + 4:at + 4 + length])
    at += 4 + length
sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
total = int(rate * seconds)
begin = time.perf_counter()
for number in range(total):
    due = begin + number / rate
    while True:
        wait = due - time.perf_counter()
        if wait <= 0:
            break
        time.sleep(min(wait, 0.001))
    sock.sendto(payloads[number % len(payloads)], (host, port))
print(total, time.perf_counter() - begin)
"""


@dataclass(slots=True)
class Probe:
    rate: float
    sent: int
    recorded: int  # datagrams given to their protocol and written
    lost: int  # sent but not recorded: socket buffer, queues, writer
    dispatcher_cpu: float  # seconds of processor time of the dispatcher thread
    seconds: float

    @property
    def share(self) -> float:
        return self.dispatcher_cpu / self.seconds if self.seconds > 0 else 0.0


@dataclass(slots=True)
class _Timed:
    """Processor time of the dispatcher thread, counted around each selection (only that
    thread adds to it)."""

    cpu: float = 0.0


@contextmanager
def running(apps: Sequence[MonitorApp], shared: SharedPort) -> Iterator[_Timed]:
    timed = _Timed()
    dispatch = shared._dispatch

    def counted(packet: RawPacket) -> None:
        begin = time.thread_time()
        dispatch(packet)
        timed.cpu += time.thread_time() - begin

    shared._dispatch = counted  # type: ignore[method-assign]
    group = MonitorGroup(apps)
    group.start()
    try:
        yield timed
    finally:
        group.stop()


def _counts(apps: Sequence[MonitorApp]) -> tuple[int, int]:
    """(received, lost in SIRR) over all monitors of the port; the unmatched one's received
    count as lost too (valid messages only are sent)."""
    received = lost = 0
    for app in apps:
        snapshot = app.state.snapshot()
        recording = snapshot.recording
        writer_lost = (recording.dropped_count + recording.failed_count) if recording is not None else 0
        if app.unmatched_port is not None:
            lost += snapshot.received_count
        else:
            received += snapshot.received_count
            lost += snapshot.dropped_packet_count + writer_lost
    return received, lost


def _written(apps: Sequence[MonitorApp]) -> int:
    """Records written by the monitors of the protocols (not the unmatched one)."""
    written = 0
    for app in apps:
        recording = app.state.snapshot().recording
        if app.unmatched_port is None and recording is not None:
            written += recording.written_count
    return written


def probe(apps: Sequence[MonitorApp], timed: _Timed, payload_file: Path, port: int,
          rate: float, seconds: float) -> Probe:
    _, lost_before = _counts(apps)
    written_before = _written(apps)
    cpu_before = timed.cpu
    done = subprocess.run([sys.executable, "-c", _SENDER, str(payload_file), "127.0.0.1", str(port),
                           str(rate), str(seconds)], capture_output=True, text=True, check=True)
    sent, sending = int(done.stdout.split()[0]), float(done.stdout.split()[1])
    # Wait until everything received is written or lost, or nothing moves for 3 s.
    last: tuple[int, int, int] | None = None
    still = time.monotonic()
    while True:
        received, lost = _counts(apps)
        written = _written(apps)
        if written - written_before + lost - lost_before >= sent:
            break
        if (received, lost, written) != last:
            last, still = (received, lost, written), time.monotonic()
        elif time.monotonic() - still > 3.0:
            break
        time.sleep(0.05)
    cpu = timed.cpu - cpu_before
    recorded = _written(apps) - written_before
    return Probe(rate, sent, recorded, sent - recorded, cpu, sending)


def highest_rate(apps: Sequence[MonitorApp], timed: _Timed, payload_file: Path, port: int,
                 seconds: float, start: float) -> float:
    """The highest rate (to about 10 %) at which every datagram is recorded."""
    good, bad = 0.0, None
    rate = start
    while rate <= HIGHEST_RATE:
        result = probe(apps, timed, payload_file, port, rate, seconds)
        if result.lost:
            bad = rate
            break
        good, rate = rate, rate * 2
    if bad is None:
        return good
    for _ in range(SEARCH_STEPS):
        middle = (good + bad) / 2
        if probe(apps, timed, payload_file, port, middle, seconds).lost:
            bad = middle
        else:
            good = middle
    return good


# The cases -------------------------------------------------------------------------------


@dataclass(slots=True)
class Result:
    case: str
    size: str
    count: int
    payload_bytes: str
    cost: float  # seconds of processor time to select one datagram
    run: Probe | None
    highest: float | None


def measure(data: DataFolder, case: str, size: str, count: int, rate: float, seconds: float,
            search: bool) -> Result:
    names = add_protocols(data, case, size, count)
    lengths = sorted({len(payload(case, size, index, 0)) for index in range(count)})
    shown = f"{lengths[0]}" if len(lengths) == 1 else f"{lengths[0]}-{lengths[-1]}"
    port = free_udp_port()
    apps, shared = monitors(data, names, port)
    cost = selection_cost(shared, packets(case, size, count, DISPATCH_DATAGRAMS))
    run = highest = None
    if seconds > 0:
        payload_file = data.temp / f"payloads-{case}-{size}-{count}.bin"
        payload_file.write_bytes(b"".join(struct.pack(">I", len(item)) + item
                                          for item in (payload(case, size, number % count, number)
                                                       for number in range(count * 50))))
        apps, shared = monitors(data, names, port)  # new monitors: the first ones were only timed
        with running(apps, shared) as timed:
            run = probe(apps, timed, payload_file, port, rate, seconds)
            if search:
                highest = highest_rate(apps, timed, payload_file, port, seconds, start=500.0)
    return Result(case, size, count, shown, cost, run, highest)


def print_result(result: Result, rate: float) -> None:
    cost_us = result.cost * 1e6
    line = (f"{result.case:<12} {result.size:<6} {result.count:>3} {result.payload_bytes:>10}  "
            f"{cost_us:>8.1f} us  {result.cost * rate * 100:>6.1f} %  {1 / result.cost:>9,.0f}/s")
    if result.run is not None:
        run = result.run
        line += f"   {run.share * 100:>6.1f} %  {run.lost:>6}"
    if result.highest is not None:
        line += f"   {result.highest:>9,.0f}/s"
    print(line, flush=True)


def _numbers(text: str) -> list[int]:
    try:
        return [int(word) for word in text.split(",") if word.strip()]
    except ValueError:
        raise argparse.ArgumentTypeError(f"not a list of numbers: {text}") from None


def _words(choices: Sequence[str]) -> object:
    def parse(text: str) -> list[str]:
        words = list(choices) if text == "all" else [word.strip() for word in text.split(",") if word.strip()]
        wrong = [word for word in words if word not in choices]
        if wrong:
            raise argparse.ArgumentTypeError(f"not one of {', '.join(choices)}: {', '.join(wrong)}")
        return words
    return parse


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Measure the selection of a shared port.")
    parser.add_argument("--protocols", type=_numbers, default=[9], help="protocols on the port (a list: 2,9,20)")
    parser.add_argument("--cases", type=_words(CASES), default=list(CASES), help=f"all, or some of {', '.join(CASES)}")
    parser.add_argument("--sizes", type=_words(SIZES), default=list(SIZES), help="large (1.4 KB), small (40 bytes)")
    parser.add_argument("--rate", type=float, default=RATE, help="datagrams a second of the real run")
    parser.add_argument("--seconds", type=float, default=SECONDS,
                        help="seconds of each real run (0: only the cost of the selection)")
    parser.add_argument("--no-search", action="store_true", help="do not search the highest rate")
    parser.add_argument("--quick", action="store_true", help="only the cost of the selection")
    parser.add_argument("--directory", type=Path,
                        help="the data folder (kept, and its protocols used again; default: a temporary one)")
    args = parser.parse_args(argv)
    if shutil.which("kaitai-struct-compiler") is None:
        from hexpat2ksy.compiler import find_compiler

        if find_compiler() is None:
            raise SystemExit("the Kaitai Struct compiler was not found")
    seconds = 0.0 if args.quick else args.seconds
    temporary = None
    if args.directory is None:
        temporary = tempfile.TemporaryDirectory(prefix="sirr-shared-")
        root = Path(temporary.name)
    else:
        root = args.directory
    data = DataFolder(root)
    data.ensure()
    print(f"Selection on a shared port; real run at {args.rate:g} datagrams/s for {seconds:g} s", flush=True)
    header = (f"{'case':<12} {'size':<6} {'N':>3} {'bytes':>10}  {'select':>11}  {'share':>8}  "
              f"{'capacity':>11}")
    if seconds > 0:
        header += f"   {'run share':>8}  {'lost':>6}"
        if not args.no_search:
            header += f"   {'highest':>11}"
    print(header)
    try:
        for count in args.protocols:
            for size in args.sizes:
                for case in args.cases:
                    print_result(measure(data, case, size, count, args.rate, seconds, not args.no_search),
                                 args.rate)
    finally:
        if temporary is not None:
            temporary.cleanup()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
