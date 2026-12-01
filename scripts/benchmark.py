"""Measure the monitor's processing, recording and rendering capacity on this machine.

Usage:
    python scripts/benchmark.py [--messages 2000] [--directory DIR]

Uses synthetic demo protocol messages of 512 to 1400 bytes ("flat" messages) and
large nested messages of the nested bitfields example (schemas/demo/nested_bitfields.*,
about 1 KB and about 1,200 fields each), and compares each capacity with a reference
traffic of 200 messages per second.
"""

from __future__ import annotations

import argparse
import io
import random
import sys
import tempfile
import time
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from demo_messages import DEMO_PARSER_PATH, DemoSample, build_message  # noqa: E402

from hexpat2ksy.lexer import tokenize  # noqa: E402
from hexpat2ksy.parser import parse  # noqa: E402
from hexpat2ksy.sample import SampleGenerator  # noqa: E402

from sirr.core import (  # noqa: E402
    FieldChangeTracker,
    ProcessingResult,
    Rule,
    RuleEvaluator,
    process_packet,
)
from sirr.core.rules import WILDCARD  # noqa: E402
from sirr.decoding import KaitaiDecoder, load_parser_class  # noqa: E402
from sirr.network import RawPacket  # noqa: E402
from sirr.decoding.normalizer import NormalizedStruct, normalize  # noqa: E402
from sirr.recording import SessionWriter  # noqa: E402

TARGET_RATE = 200.0
MIN_PAYLOAD_SIZE = 512
MAX_PAYLOAD_SIZE = 1400
_SAMPLE_SIZE = 14  # bytes per demo sample
_FIXED_SIZE = 34  # demo message without samples and tags
NESTED_DIR = Path(__file__).resolve().parent.parent / "schemas" / "demo"
NESTED_PATTERN_PATH = NESTED_DIR / "nested_bitfields.hexpat"
NESTED_PARSER_PATH = NESTED_DIR / "generated" / "root.py"
# 4 docks, 4 aisles of 4 shelves of 14 parcels: 986 bytes; the values are random
NESTED_COUNTS: dict[tuple[str | int, ...], int] = {
    ("dock_count",): 4, ("aisle_count",): 4, ("aisles", "*", "shelf_count"): 4,
    ("aisles", "*", "shelves", "*", "parcel_count"): 14,
}


@dataclass(frozen=True)
class Measurement:
    name: str
    count: int
    seconds: float

    @property
    def rate(self) -> float:
        return self.count / self.seconds if self.seconds > 0 else float("inf")

    def __str__(self) -> str:
        headroom = self.rate / TARGET_RATE
        return f"{self.name:<44} {self.rate:>10,.0f} msg/s   {headroom:>6.1f}x the reference traffic"


def realistic_payloads(count: int, seed: int = 1) -> list[bytes]:
    """Demo messages of 512 to 1400 bytes with varying content."""
    rng = random.Random(seed)
    lowest = (MIN_PAYLOAD_SIZE - _FIXED_SIZE + _SAMPLE_SIZE - 1) // _SAMPLE_SIZE
    highest = (MAX_PAYLOAD_SIZE - _FIXED_SIZE) // _SAMPLE_SIZE
    payloads = []
    for sequence in range(count):
        samples = tuple(
            DemoSample(
                channel=index,
                kind=rng.choice((1, 2, 3)),
                value=rng.randrange(-1000, 1000),
                x=rng.randrange(-64, 64) * 0.25,
                y=rng.randrange(-64, 64) * 0.25,
            )
            for index in range(rng.randint(lowest, highest))
        )
        payloads.append(build_message(sequence=sequence, samples=samples, tags=()))
    return payloads


def nested_payloads(count: int, seed: int = 1) -> list[bytes]:
    """Nested bitfield messages of one layout (NESTED_COUNTS) with random values."""
    generator = SampleGenerator(parse(tokenize(NESTED_PATTERN_PATH.read_text())), max_count=0,
                                seed=seed, fixed=NESTED_COUNTS)
    return [generator.valid().payload for _ in range(count)]


def count_fields(node: object) -> int:
    """The leaf fields of a normalized message (array elements counted one by one)."""
    if isinstance(node, NormalizedStruct):
        return sum(count_fields(value) for value in node.fields.values())
    if isinstance(node, list):
        return sum(count_fields(value) for value in node)
    return 1


def _packets(payloads: Sequence[bytes]) -> list[RawPacket]:
    now = datetime.now(timezone.utc)
    return [RawPacket(payload, now, "127.0.0.1", 40000) for payload in payloads]


def _rules() -> RuleEvaluator:
    return RuleEvaluator([
        Rule(("header", "version"), expected=("2",)),
        Rule(("samples", WILDCARD, "value"), minimum=-900, maximum=900),
    ])


def _nested_rules() -> RuleEvaluator:
    return RuleEvaluator([
        Rule(("header", "revision", "release"), expected=("1",)),
        Rule(("aisles", WILDCARD, "shelves", WILDCARD, "parcels", WILDCARD, "grams"),
             minimum=0, maximum=7000),
    ])


def measure_processing(payloads: Sequence[bytes], nested: bool = False) -> Measurement:
    """Decoding, normalization, rule evaluation and change tracking."""
    decoder = KaitaiDecoder(load_parser_class(NESTED_PARSER_PATH if nested else DEMO_PARSER_PATH))
    rules, tracker = (_nested_rules() if nested else _rules()), FieldChangeTracker()
    packets = _packets(payloads)
    started = time.perf_counter()
    for packet in packets:
        result = process_packet(packet, decoder, rules)
        assert result.normalized_message is not None, result.technical_error
        tracker.update(result.normalized_message)
    kind = "nested" if nested else "flat"
    return Measurement(f"decode + normalize + rules + changes ({kind})", len(packets),
                       time.perf_counter() - started)


def measure_recording(payloads: Sequence[bytes], directory: Path, nested: bool = False) -> Measurement:
    """Recording (frames, index, anomalies, change files), synchronized to disk."""
    decoder = KaitaiDecoder(load_parser_class(NESTED_PARSER_PATH if nested else DEMO_PARSER_PATH))
    results: list[ProcessingResult] = [process_packet(p, decoder) for p in _packets(payloads)]
    written = [0]
    writer = SessionWriter(directory, max_file_bytes=100 * 1024 * 1024,
                         queue_capacity=len(results) + 1,
                         on_written=lambda path, count: written.__setitem__(0, written[0] + count))
    writer.start()
    started = time.perf_counter()
    for result in results:
        writer.submit(result)
    writer.stop(timeout=600)
    seconds = time.perf_counter() - started
    assert written[0] == len(results), f"only {written[0]} of {len(results)} records written"
    return Measurement(f"recording (fsync, {'nested' if nested else 'flat'})", len(results), seconds)


def measure_render(payloads: Sequence[bytes], frames: int = 40) -> Measurement:
    """Full-screen rendering of the largest message with every array expanded."""
    from rich.console import Console

    from sirr.core import MonitorState
    from sirr.ui import TerminalMonitor
    from sirr.ui.keys import Key

    decoder = KaitaiDecoder(load_parser_class(DEMO_PARSER_PATH))
    state = MonitorState(no_data_timeout=60)
    for packet in _packets(sorted(payloads, key=len)[-2:]):  # two largest: highlights present
        state.record_received(packet)
        state.record_result(process_packet(packet, decoder))
    console = Console(file=io.StringIO(), width=160, height=50, color_system="truecolor")
    monitor = TerminalMonitor("0.0.0.0:5005", collapse_threshold=16, console=console)
    monitor.handle_key(Key.EXPAND_ALL)
    snapshot = state.refresh()
    started = time.perf_counter()
    for _ in range(frames):
        console.print(monitor.render(snapshot))
    return Measurement("terminal frame (all arrays expanded)", frames,
                       time.perf_counter() - started)


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Measure processing and recording capacity.")
    parser.add_argument("--messages", type=int, default=2000, help="messages per measurement")
    parser.add_argument("--directory", type=Path,
                        help="directory for the recording measurement (default: a temporary one "
                        "on the system's temporary file system)")
    args = parser.parse_args(argv)

    payloads = realistic_payloads(args.messages)
    nested = nested_payloads(args.messages)
    sizes = sorted(len(payload) for payload in payloads)
    nested_message = KaitaiDecoder(load_parser_class(NESTED_PARSER_PATH)).decode(nested[0]).message
    assert nested_message is not None

    print(f"{len(payloads)} flat messages of {sizes[0]}-{sizes[-1]} bytes; {len(nested)} nested "
          f"messages of {len(nested[0])} bytes and {count_fields(normalize(nested_message))} fields; "
          f"reference traffic {TARGET_RATE:.0f} msg/s\n")
    print(measure_processing(payloads))
    print(measure_processing(nested, nested=True))
    for batch, is_nested in ((payloads, False), (nested, True)):
        if args.directory is not None:
            folder = args.directory / ("nested" if is_nested else "flat")
            folder.mkdir(parents=True, exist_ok=True)
            print(measure_recording(batch, folder, is_nested))
        else:
            with tempfile.TemporaryDirectory() as directory:
                print(measure_recording(batch, Path(directory), is_nested))
    render = measure_render(payloads)
    print(f"{render.name:<44} {1000 / render.rate:>10.1f} ms/frame  "
          f"(refresh interval at 25 Hz: 40 ms)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
