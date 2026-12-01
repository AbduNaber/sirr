"""``sirr send``: generated messages sent over UDP.

Messages come from a protocol's .ksy schema (``sirr.send.ksy_sample``) or
from an ImHex pattern (``hexpat2ksy.sample``). With a protocol, values follow its
rules (``sirr.send.send_rules``); every Nth message can break a rule or be cut short.
Fields used as array sizes are at most ``max_count``; ``PATH=VALUE`` fixes fields.
"""

from __future__ import annotations

import itertools
import json
import socket
import sys
import threading
import time
from collections.abc import Callable, Iterator, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from hexpat2ksy.lexer import HexpatSyntaxError, tokenize
from hexpat2ksy.model import Severity
from hexpat2ksy.parser import parse
from hexpat2ksy.sample import FieldPath, SampleError, SampleGenerator
from sirr.core.rules import RulesError, format_path, parse_path

__all__ = ["HexpatSyntaxError", "MessageSource", "Outgoing", "SampleError", "SendError",
           "load_generator", "parse_fixed", "parse_values", "pattern_payloads", "send", "send_messages"]


def pattern_payloads(
    generator: SampleGenerator, invalid_every: int = 0, save_dir: Path | None = None
) -> Iterator[bytes]:
    """Yield an endless sequence of payloads for a pattern, optionally with invalid ones.

    With ``save_dir``, each payload is also written there with its generated values.
    """
    if save_dir is not None:
        save_dir.mkdir(parents=True, exist_ok=True)
    for sequence in itertools.count(1):
        invalid = bool(invalid_every) and sequence % invalid_every == 0
        sample = generator.invalid() if invalid else generator.valid()
        if save_dir is not None:
            stem = save_dir / f"sample-{sequence:06d}"
            with open(stem.with_suffix(".bin"), "xb") as file:  # never overwrite
                file.write(sample.payload)
            details = {"valid": sample.valid, "size": len(sample.payload)}
            if invalid:
                details["note"] = "malformed copy of a message with these fields"
            details["fields"] = sample.fields
            stem.with_suffix(".json").write_text(json.dumps(details, indent=2) + "\n")
        yield sample.payload


def parse_fixed(assignments: Sequence[str]) -> dict[FieldPath, int]:
    """Parse ``PATH=VALUE`` assignments; raises ValueError."""
    fixed: dict[FieldPath, int] = {}
    for assignment in assignments:
        path_text, separator, value_text = assignment.partition("=")
        if not separator:
            raise ValueError(f"--set {assignment}: expected PATH=VALUE")
        try:
            path = parse_path(path_text.strip())
            value = int(value_text.strip(), 0)
        except (RulesError, ValueError) as error:
            raise ValueError(f"--set {assignment}: {error}") from None
        fixed[path] = value
    return fixed


def load_generator(
    path: Path, bit_order: str, max_count: int, seed: int | None,
    fixed: dict[FieldPath, int] | None = None,
) -> SampleGenerator:
    """Parse a pattern; report constructs that may make the payloads differ from ImHex."""
    pattern = parse(tokenize(path.read_text(encoding="utf-8")))
    for finding in pattern.findings:
        if finding.severity is Severity.UNSUPPORTED:
            print(f"warning: {path.name}:{finding.line}: {finding.construct}: {finding.message}",
                  file=sys.stderr)
    generator = SampleGenerator(pattern, bit_order, max_count, seed, fixed)
    generator.valid()  # fail now on unsupported members, not while sending
    for unmatched in generator.unmatched():
        print(f"warning: --set {format_path(unmatched)} matched no field "
              "(check the name, and that the array element exists)", file=sys.stderr)
    return generator


def send(host: str, port: int, payloads: Iterator[bytes], rate: float, count: int) -> int:
    """Send ``count`` payloads (0 = until Ctrl+C) at ``rate`` per second.

    Returns the number of datagrams sent.
    """
    interval = 1.0 / rate
    sent = 0
    next_send = time.monotonic()
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
        try:
            for payload in payloads:
                delay = next_send - time.monotonic()
                if delay > 0:
                    time.sleep(delay)
                sock.sendto(payload, (host, port))
                sent += 1
                next_send += interval
                if count and sent >= count:
                    break  # before taking another payload, which may be saved
        except KeyboardInterrupt:
            pass
    return sent


# -- 0.8.0: messages from a protocol or a schema, following its rules ---------------


@dataclass(slots=True)
class Outgoing:
    number: int
    payload: bytes
    note: str | None  # what was broken, or None
    fields: dict
    kind: str = "valid"  # valid, invalid, truncated


class SendError(Exception):
    """The messages cannot be made; the message says why."""


class MessageSource:
    """An endless sequence of messages: valid ones that follow the rules, and every Nth
    one breaking a rule (``invalid_every``) or cut short (``truncate_every``).

    With a ``decoder``, every whole message is decoded and checked against the rules
    exactly as the monitor does, so the notes are the warnings the monitor will show.
    With ``values`` (rules), a message that should follow the rules but would get a
    warning is made again; when that keeps failing, SendError says why: no message that
    does not follow the rules is sent.
    """

    def __init__(self, generator, values=None, rules=(), decoder=None, invalid_every: int = 0,
                 truncate_every: int = 0, seed: int | None = None, save_dir: Path | None = None) -> None:
        import random

        from sirr.core import RuleEvaluator

        self._generator = generator
        self._values = values
        self._rules = list(rules)
        self._decoder = decoder
        self._evaluator = RuleEvaluator(self._rules) if self._rules else None
        self._invalid_every = invalid_every
        self._truncate_every = truncate_every
        self._random = random.Random(seed)
        self._save_dir = save_dir
        self._next_rule = 0
        self._prepared = False

    def __iter__(self) -> Iterator[Outgoing]:
        for number in itertools.count(1):
            message = self._message(number)
            if self._save_dir is not None:
                self._save(message)
            yield message

    def _message(self, number: int) -> Outgoing:
        from sirr.send.send_rules import ATTEMPTS, NoMessage

        truncate = bool(self._truncate_every) and number % self._truncate_every == 0
        invalid = bool(self._invalid_every) and number % self._invalid_every == 0 and not truncate
        if self._values is not None and not self._prepared:
            self._prepared = True
            try:
                self._values.prepare(self._generator)
            except NoMessage as exc:
                raise SendError(f"no message can follow the rules: {exc}") from None
        for _ in range(ATTEMPTS if self._values is not None else 1):
            sample = self._sample(invalid)
            if sample is None:
                raise SendError(f"no message can follow the rules: {self._values.failure}")
            if truncate and len(sample.payload) > 1:
                cut = self._random.randint(1, len(sample.payload) - 1)
                return Outgoing(number, sample.payload[:cut], f"cut after {cut} of {len(sample.payload)} bytes",
                                sample.fields, "truncated")
            warnings, evaluator = self._check(sample.payload)
            if invalid or not warnings:
                break
        else:
            if self._values is not None:
                raise SendError("no message follows the rules; the monitor would warn: " + "; ".join(warnings))
        self._evaluator = evaluator
        if self._values is not None:
            self._values.commit()
        if invalid:
            return Outgoing(number, sample.payload, "; ".join(warnings) or "no rule could be broken",
                            sample.fields, "invalid")
        note = f"unexpected warning: {'; '.join(warnings)}" if warnings else None
        return Outgoing(number, sample.payload, note, sample.fields)

    def _sample(self, invalid: bool):
        if not invalid or self._values is None:
            if self._values is not None:
                self._values.start(None)
                return self._values.sample(self._generator)
            return self._generator.valid()
        for attempt in range(len(self._rules)):
            index = (self._next_rule + attempt) % len(self._rules)
            if not self._values.breakable(index):
                continue
            self._values.start(index)
            sample = self._values.sample(self._generator)
            if sample is not None and self._values.broken is not None:
                self._next_rule = index + 1
                return sample
        self._values.start(None)
        return self._values.sample(self._generator)

    def _check(self, payload: bytes) -> tuple[list[str], Any]:
        """The warnings the monitor would give, and its rule state after this message
        (kept only when the message is sent)."""
        if self._decoder is None:
            return [], self._evaluator
        from sirr.decoding import normalize

        result = self._decoder.decode(payload)
        if result.error is not None or result.message is None:
            raise SendError(f"a generated message does not decode: {result.error}")
        if self._evaluator is None:
            return [], None
        evaluator = self._evaluator.copy()
        return [str(warning) for warning in evaluator.evaluate(normalize(result.message))], evaluator

    def _save(self, message: Outgoing) -> None:
        self._save_dir.mkdir(parents=True, exist_ok=True)
        stem = self._save_dir / f"sample-{message.number:06d}"
        stem.with_suffix(".bin").write_bytes(message.payload)
        details = {"number": message.number, "size": len(message.payload), "kind": message.kind,
                   "note": message.note, "fields": message.fields}
        stem.with_suffix(".json").write_text(json.dumps(details, indent=2, default=str) + "\n", encoding="utf-8")


STOP_CHECK_SECONDS = 0.1  # a send with a ``stop`` event sees it within this time while it waits


def send_messages(host: str, port: int, messages: Iterator[Outgoing], rate: float, count: int,
                  report=print, progress: Callable[[], None] | None = None,
                  stop: threading.Event | None = None, totals: dict[str, int] | None = None) -> dict[str, int]:
    """Send ``count`` messages (0 = until Ctrl+C) at ``rate`` per second; ``report`` gets a
    line for every message that breaks a rule, is cut short, or warns unexpectedly;
    ``progress`` is called after each datagram (the status file, ``sirr.send.progress``).

    ``stop``: the send ends when it is set, as Ctrl+C ends it; for a send in a
    thread (the lines of a saved send), which never gets the KeyboardInterrupt. Its wait for
    the next datagram is in steps of at most ``STOP_CHECK_SECONDS``; each step is a
    ``time.sleep`` to the same absolute times, so the pace is that of a send without it.
    ``totals``: the dict to count in (it holds what was sent when the send fails)."""
    interval = 1.0 / rate
    if totals is None:
        totals = {}
    totals.update(sent=0, invalid=0, truncated=0)
    next_send = time.monotonic()
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
        try:
            for message in messages:
                delay = next_send - time.monotonic()
                if stop is None:
                    if delay > 0:
                        time.sleep(delay)
                else:
                    while delay > 0 and not stop.is_set():
                        time.sleep(min(delay, STOP_CHECK_SECONDS))
                        delay = next_send - time.monotonic()
                    if stop.is_set():
                        break
                sock.sendto(message.payload, (host, port))
                totals["sent"] += 1
                if progress is not None:
                    progress()
                if message.kind != "valid":
                    totals[message.kind] += 1
                if message.note:
                    report(f"  #{message.number:<6} {message.note}")
                next_send += interval
                if count and totals["sent"] >= count:
                    break
        except KeyboardInterrupt:
            pass
    return totals


def parse_values(assignments: Sequence[str]) -> dict[FieldPath, object]:
    """``PATH=VALUE`` assignments for .ksy messages: numbers, or names (enums, text)."""
    fixed: dict[FieldPath, object] = {}
    for assignment in assignments:
        path_text, separator, value_text = assignment.partition("=")
        if not separator:
            raise ValueError(f"--set {assignment}: expected PATH=VALUE")
        try:
            path = parse_path(path_text.strip())
        except RulesError as error:
            raise ValueError(f"--set {assignment}: {error}") from None
        text = value_text.strip()
        value: object = text
        for convert in (lambda t: int(t, 0), float):
            try:
                value = convert(text)
                break
            except ValueError:
                continue
        if text.lower() in ("true", "false"):
            value = text.lower() == "true"
        fixed[path] = value
    return fixed
