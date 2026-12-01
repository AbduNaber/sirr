"""Measure what the viewer asks of `sirr report` on a large session.

Usage:
    python scripts/benchmark_viewer.py [--messages 90000] [--directory DIR]

Records a synthetic demo session in which every message carries 72 samples
(360 leaf fields under `samples`) and only a few values change from one message
to the next, then times the server's answers: the index, the field list, a
message, the chart of one field and the chart of the whole `samples` structure,
first and second time (the server keeps charts of ended sessions).
"""

from __future__ import annotations

import argparse
import sys
import tempfile
import time
from collections.abc import Callable, Sequence
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from demo_messages import DEMO_PARSER_PATH, DemoSample, build_message  # noqa: E402

from sirr.core import process_packet  # noqa: E402
from sirr.decoding import KaitaiDecoder, load_parser_class  # noqa: E402
from sirr.network import RawPacket  # noqa: E402
from sirr.recording import SessionReader, SessionWriter  # noqa: E402
from sirr.report import ReportServer, queries  # noqa: E402

SAMPLES = 72
START = datetime(2026, 11, 16, 12, 0, tzinfo=timezone.utc)


def record(directory: Path, count: int) -> Path:
    decoder = KaitaiDecoder(load_parser_class(DEMO_PARSER_PATH))
    samples = [DemoSample(channel=n % 8, kind=1 + n % 3, value=n, x=0.5, y=1.5) for n in range(SAMPLES)]
    now = [START]
    writer = SessionWriter(directory, 100 * 1024 * 1024, count + 1, clock=lambda: now[0],
                           parser_module=Path(DEMO_PARSER_PATH))
    writer.start()
    for number in range(count):
        # Two sample values change per message; everything else stays.
        for index in (number % SAMPLES, (number * 7) % SAMPLES):
            sample = samples[index]
            samples[index] = DemoSample(sample.channel, sample.kind, sample.value + 1, sample.x, sample.y)
        payload = build_message(sequence=number, samples=tuple(samples))
        packet = RawPacket(payload, START + timedelta(milliseconds=5 * number), "192.0.2.1", 4000)
        writer.submit(process_packet(packet, decoder))
    now[0] = START + timedelta(milliseconds=5 * count)
    assert writer.stop(timeout=600)
    assert writer.session_directory is not None
    return writer.session_directory


def timed(label: str, action: Callable[[], object]) -> float:
    begin = time.perf_counter()
    action()
    seconds = time.perf_counter() - begin
    print(f"  {label:<34} {seconds:8.2f} s", flush=True)
    return seconds


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Measure the viewer's server answers on a large session.")
    parser.add_argument("--messages", type=int, default=90_000)
    parser.add_argument("--directory", type=Path, help="keep the session here (default: a temporary folder)")
    args = parser.parse_args(argv)
    with tempfile.TemporaryDirectory() as temporary:
        root = args.directory or Path(temporary)
        session = next((p for p in sorted(root.glob("*/2*")) if (p / "session.json").exists()), None)
        if session is None or len(SessionReader(session)) != args.messages:
            print(f"Recording {args.messages} messages of {SAMPLES} samples ...", flush=True)
            begin = time.perf_counter()
            session = record(root / "bench", args.messages)
            print(f"  recorded in {time.perf_counter() - begin:.1f} s: {session}")
        reader = SessionReader(session)
        for part in range(reader.parts):  # change files as the writer left them
            reader.changes(part)
        print(f"Session: {len(reader)} messages in {reader.parts} data files")
        paths = queries.SessionPaths()
        timed("index", lambda: queries.index_bytes(reader))
        timed("field list", lambda: queries.field_list(reader, paths))
        timed("message (middle)", lambda: queries.message(reader, len(reader) // 2))
        timed("chart: one field", lambda: queries.chart(reader, paths, "samples[3].value"))
        timed("chart: samples (360 fields)", lambda: queries.chart(reader, paths, "samples"))
        timed("chart: samples[*].value (72)", lambda: queries.chart(reader, paths, "samples[*].value"))
        report = ReportServer(session.parent.parent)
        timed("served: samples, first time", lambda: report.chart(session, "samples", "bench", 1))
        timed("served: samples, second time", lambda: report.chart(session, "samples", "bench", 2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
