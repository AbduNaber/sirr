"""Send synthetic messages over UDP for development and tests.

Usage:
    python scripts/udp_test_sender.py [--host 127.0.0.1] [--port 5005]
        [--rate 10] [--count 0] [--invalid-every 0]
        [--hexpat PATTERN [--bit-order msb] [--max-count 3] [--seed N] [--save DIR]
         [--set PATH=VALUE ...]]

Without ``--hexpat``, messages match schemas/demo/demo_protocol.ksy; field values
change over time so that changes are visible in the monitor. With ``--hexpat``,
messages have random values laid out as the ImHex pattern describes (see
hexpat2ksy.sample); fields used as array sizes are at most ``--max-count``.
``--set PATH=VALUE`` fixes a field instead, for example the array sizes of a
message to get a message of its size: ``--set dock_count=2`` or
``--set "aisles[*].shelf_count=0"`` (paths as in rules.ini; ``[*]`` = every element).
With ``--invalid-every N`` every Nth datagram is malformed: truncated, or with a
wrong magic value (demo) or a too large array size (pattern).

``--save DIR`` also writes every pattern message to ``DIR/sample-NNNNNN.bin``,
with its generated values in ``sample-NNNNNN.json``, for example to open it in
ImHex with the same pattern and compare. DIR must be empty or not exist yet.
"""

from __future__ import annotations

import argparse
import itertools
import sys
import time
from collections.abc import Iterator, Sequence
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from demo_messages import DemoSample, build_message, status_byte  # noqa: E402

from sirr.send.sender import (  # noqa: E402
    HexpatSyntaxError,
    SampleError,
    load_generator,
    parse_fixed,
    pattern_payloads,
    send,
)


def demo_payloads(invalid_every: int = 0) -> Iterator[bytes]:
    """Yield an endless sequence of demo payloads, optionally with invalid ones."""
    for sequence in itertools.count(1):
        if invalid_every and sequence % invalid_every == 0:
            if (sequence // invalid_every) % 2:
                yield build_message(sequence=sequence)[:12]
            else:
                yield build_message(sequence=sequence, magic=b"XX")
            continue
        yield build_message(
            sequence=sequence,
            message_type=3 if sequence % 10 == 0 else 1,
            timestamp_ms=int(time.time() * 1000),
            status=status_byte(
                mode=(sequence // 20) % 4,
                active=sequence % 2 == 0,
                fault=sequence % 50 == 0,
                reserved=0,
            ),
            samples=(
                DemoSample(
                    channel=1, kind=1, value=sequence % 1000, x=(sequence % 40) * 0.25, y=1.0
                ),
                DemoSample(
                    channel=2, kind=2, value=-(sequence % 500), x=0.5, y=(sequence % 8) * 0.5
                ),
            ),
            tags=tuple(range(sequence % 4)),
        )


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Send synthetic demo messages over UDP.")
    parser.add_argument("--host", default="127.0.0.1", help="destination IPv4 address")
    parser.add_argument("--port", type=int, default=5005, help="destination UDP port")
    parser.add_argument("--rate", type=float, default=10.0, help="messages per second")
    parser.add_argument("--count", type=int, default=0, help="number of messages (0 = endless)")
    parser.add_argument(
        "--invalid-every", type=int, default=0, metavar="N",
        help="make every Nth message malformed (0 = never)",
    )
    parser.add_argument("--hexpat", type=Path, metavar="PATTERN",
                        help="send random messages laid out as this ImHex pattern describes")
    parser.add_argument("--bit-order", choices=("msb", "lsb"), default="msb",
                        help="bitfield bit order, as for hexpat2ksy (default: %(default)s)")
    parser.add_argument("--max-count", type=int, default=3, metavar="N",
                        help="largest value of fields used as array sizes (default: %(default)s)")
    parser.add_argument("--seed", type=int, help="random seed, for repeatable messages")
    parser.add_argument("--save", type=Path, metavar="DIR",
                        help="also write every pattern message to DIR (empty or new)")
    parser.add_argument("--set", action="append", default=[], metavar="PATH=VALUE",
                        help="fix a field of the pattern messages, e.g. dock_count=2 or "
                             "'aisles[*].shelf_count=0'; repeatable")
    args = parser.parse_args(argv)
    if args.rate <= 0 or args.count < 0 or args.invalid_every < 0 or args.max_count < 0:
        parser.error("--rate must be > 0; --count, --invalid-every and --max-count must be >= 0")

    if (args.save is not None or args.set) and args.hexpat is None:
        parser.error("--save and --set need --hexpat")
    try:
        fixed = parse_fixed(args.set)
    except ValueError as error:
        parser.error(str(error))
    if args.save is not None and args.save.exists() and (
        not args.save.is_dir() or any(args.save.iterdir())
    ):
        parser.error(f"--save: {args.save} must be an empty directory or not exist yet")

    if args.hexpat is None:
        payloads = demo_payloads(args.invalid_every)
    else:
        try:
            generator = load_generator(args.hexpat, args.bit_order, args.max_count, args.seed,
                                       fixed)
        except (OSError, UnicodeDecodeError, HexpatSyntaxError, SampleError) as error:
            print(f"error: {args.hexpat}: {error}", file=sys.stderr)
            return 2
        payloads = pattern_payloads(generator, args.invalid_every, args.save)

    sizes: list[int] = []  # smallest and largest sent

    def measured(payloads: Iterator[bytes]) -> Iterator[bytes]:
        for payload in payloads:
            if sizes:
                sizes[:] = [min(sizes[0], len(payload)), max(sizes[1], len(payload))]
            else:
                sizes[:] = [len(payload), len(payload)]
            yield payload

    print(f"Sending to {args.host}:{args.port} at {args.rate:g} msg/s. Press Ctrl+C to stop.")
    try:
        sent = send(args.host, args.port, measured(payloads), args.rate, args.count)
    except SampleError as error:
        print(f"error: {args.hexpat}: {error}", file=sys.stderr)
        return 2
    print(f"Sent {sent} datagrams.")
    if sizes:
        smallest, largest = sizes
        print(f"Message size: {smallest} bytes." if smallest == largest
              else f"Message sizes: {smallest} to {largest} bytes.")
    if args.save is not None:
        print(f"Saved them in {args.save}.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
