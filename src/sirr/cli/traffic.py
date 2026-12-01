"""``sirr send`` and ``replay``: sending datagrams."""

from __future__ import annotations

import argparse
import itertools
import sys
import time
from collections.abc import Callable, Iterator, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any, NoReturn

from sirr.protocols.library import DataFolder
from sirr.recording import SessionReader
from sirr.run.runspec import RunError, command_line, rules_file_of, run_name, split_run_name
from sirr.cli.common import EXIT_CONFIG_ERROR, EXIT_OK, PROG_NAME, _protocol_argument, _protocol_list, _session_argument, data_folder


class _LineParser(argparse.ArgumentParser):
    """The parser of a saved line: a usage error is a ``ValueError``, not an exit."""

    def error(self, message: str) -> None:  # type: ignore[override]
        raise ValueError(message)


def send_parser(cls: type[argparse.ArgumentParser] = argparse.ArgumentParser) -> argparse.ArgumentParser:
    parser = cls(
        prog=f"{PROG_NAME} send",
        usage=f"{PROG_NAME} send PROTOCOL --port PORT [options] [--save NAME]\n       "
        f"{PROG_NAME} send FILE.ksy|FILE.hexpat --port PORT [options]\n       "
        f"{PROG_NAME} send --saved NAME [--show]",
        description="Send generated messages to a running sirr run, without a device. "
        "With a PROTOCOL of the data folder, every value follows its rules (--rules NAME: "
        "another rules file of the protocol). --save NAME also adds the arguments as a line to "
        "saved/NAME.send; --saved NAME sends every line of that file, all lines at the same time.",
        epilog=f"examples:\n  {PROG_NAME} send alpha --port 5005\n  {PROG_NAME} send alpha --port 5005 "
        f"--invalid 10 --truncate 25 --count 200\n  {PROG_NAME} send alpha --port 6000 --host 203.0.113.7 --save bench"
        f"\n  {PROG_NAME} send --saved bench\n  {PROG_NAME} send C:\\inbox\\gamma.ksy --port 5007",
        formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("target", nargs="?", metavar="PROTOCOL", help="protocol name, or a .ksy / .hexpat file")
    parser.add_argument("--rules", metavar="NAME", help="another rules file of the protocol "
                        "(protocols/<p>/NAME.rules.ini) instead of <p>.rules.ini")
    testing = parser.add_argument_group("testing")
    testing.add_argument("--invalid", type=int, default=0, metavar="N",
                         help="every Nth message breaks one rule -> a warning")
    testing.add_argument("--truncate", type=int, default=0, metavar="N",
                         help="every Nth message is cut short -> a decode error")
    pace = parser.add_argument_group("pace and amount")
    pace.add_argument("--rate", type=float, default=10.0, help="messages per second (default: %(default)s)")
    pace.add_argument("--count", type=int, default=0, help="stop after N messages (default: until Ctrl+C)")
    values = parser.add_argument_group("values")
    values.add_argument("--set", action="append", default=[], metavar="FIELD=VALUE",
                        help="fix a field, e.g. --set status.mode=2; wins over rules and --invalid; repeatable")
    values.add_argument("--seed", type=int, help="the same messages every time")
    values.add_argument("--wild", action="store_true",
                        help="a new random value for every field in every message (default: steady "
                             "values, as a device sends: counters count, limits are kept, the rest "
                             "changes rarely)")
    values.add_argument("--max-count", type=int, default=3, metavar="N",
                        help="largest array size (default: %(default)s)")
    other = parser.add_argument_group("other")
    other.add_argument("--port", type=int, help="the UDP port to send to")
    other.add_argument("--host", default="127.0.0.1", help="send to another computer (default: %(default)s)")
    other.add_argument("--keep", action="store_true",
                       help="also write every message to SIRR-Data\\sent\\PROTOCOL@PORT\\<time>\\")
    other.add_argument("--bit-order", choices=("msb", "lsb"), default="msb",
                       help="bitfield bit order of a .hexpat file (default: %(default)s)")
    saved = parser.add_argument_group("saved sends")
    saved.add_argument("--save", metavar="NAME", help="also add this command's arguments as a line to "
                       "saved/NAME.send (sirr saved lists the files)")
    saved.add_argument("--saved", metavar="NAME", help="send every line of saved/NAME.send instead, all lines at the "
                       "same time; it ends when every line has ended, or on Ctrl+C")
    saved.add_argument("--show", action="store_true", help="with --saved: print the lines as commands and stop")
    return parser


def _check_send_args(args: argparse.Namespace, fail: Callable[[str], NoReturn]) -> None:
    """The checks of the arguments that need no data folder."""
    if args.target is None:
        fail("a protocol (or a .ksy / .hexpat file) is needed")
    if args.port is None:
        fail("--port is needed: the UDP port to send to")
    if args.rate <= 0 or args.count < 0 or args.invalid < 0 or args.truncate < 0 or args.max_count < 0:
        fail("--rate must be > 0; --count, --invalid, --truncate and --max-count must be >= 0")
    if not 1 <= args.port <= 65535:
        fail("--port must be 1-65535")


def check_send_line(data: DataFolder, words: list[str]) -> argparse.Namespace:
    """The arguments of one saved send line, checked as the command would (D-21, rule 5).

    Raises ``ValueError`` with the reason.
    """
    from sirr.protocols.library import LibraryError, protocol_parser
    from sirr.run.saved import check_words

    def fail(message: str) -> NoReturn:
        raise ValueError(message)

    try:
        check_words(words)
    except Exception as exc:  # noqa: BLE001 - SavedError: the reason is the message
        fail(str(exc))
    args = send_parser(_LineParser).parse_args(words)
    if args.save or args.saved or args.show:
        fail("a saved line holds a send, not --save, --saved or --show")
    _check_send_args(args, fail)
    target = Path(args.target)
    if target.suffix.lower() in (".ksy", ".hexpat") or target.parent != Path("."):
        fail("a saved line names a protocol of the data folder, not a file")
    found = _protocol_argument(data, args.target)
    if found != args.target:
        fail(found)
    if not (data.protocol_folder(args.target) / f"{args.target}.ksy").is_file():
        fail(f"{args.target} has no schema (.ksy) in its folder; sirr send makes messages from the schema")
    try:
        protocol_parser(data.protocol_folder(args.target))
        rules_file_of(data, args.target, args.rules)
    except (LibraryError, RunError) as exc:
        fail(str(exc))
    if args.invalid and rules_file_of(data, args.target, args.rules) is None:
        fail(f"{args.target} has no rules file; --invalid needs rules")
    return args


def send_main(argv: Sequence[str]) -> int:
    """``sirr send PROTOCOL --port N``: generated messages over UDP, following its rules."""
    from sirr.run.saved import SavedError, add_line, read_lines

    parser = send_parser()
    args = parser.parse_args(argv)
    data = data_folder()
    if args.saved:
        if args.target or args.port or args.save:
            parser.error("--saved NAME takes no protocol or port: the file holds them")
        try:
            lines = read_lines(data, args.saved, "send")
        except SavedError as exc:
            print(f"{PROG_NAME}: {exc}", file=sys.stderr)
            return EXIT_CONFIG_ERROR
        if args.show:
            for _, words in lines:
                print(command_line(["send", *words]))
            return EXIT_OK
        checked = []
        for number, words in lines:
            try:
                checked.append((number, words, check_send_line(data, words)))
            except ValueError as exc:
                print(f"{PROG_NAME}: saved/{args.saved}.send line {number} ({' '.join(words)}): {exc}",
                      file=sys.stderr)
                return EXIT_CONFIG_ERROR
        return _send_saved(data, argv, args.saved, checked)
    if args.show:
        parser.error("--show goes with --saved NAME")
    _check_send_args(args, parser.error)
    if args.save:
        target = Path(args.target)
        if target.suffix.lower() in (".ksy", ".hexpat") or target.parent != Path("."):
            parser.error("--save NAME needs a protocol of the data folder, not a file")
    with _Sending(data, argv) as sending:
        code = sending.code = _send(data, args, parser.error, sending.progress)
    if code == EXIT_OK and args.save:
        try:
            number = add_line(data, args.save, "send", _without_option(argv, "--save"))
        except SavedError as exc:
            print(f"{PROG_NAME}: {exc}", file=sys.stderr)
            return EXIT_CONFIG_ERROR
        print(f"Saved as line {number} of saved/{args.save}.send: {PROG_NAME} send --saved {args.save}")
    return code


class _Sending:
    """The status file of this send process (``sirr.send.progress``) while it
    sends, removed at the end however the send ends. A termination request (SIGTERM, as
    ``/api/send-stop`` sends on macOS and Linux) ends the send as Ctrl+C does, so that the
    totals are printed and the file is removed; a saved send ends all its lines."""

    def __init__(self, data: DataFolder, argv: Sequence[str], saved: str | None = None, verb: str = "send",
                 extra: dict[str, Any] | None = None) -> None:
        from sirr.send.progress import SendProgress

        # ``verb``: replay for ``sirr replay``, whose file says ``kind`` and its range (``extra``).
        self.progress = SendProgress(data.root, command_line([verb, *argv]), saved, extra=extra)
        self.code: int | None = None
        self.terminated = False
        self._previous: object = None

    def __enter__(self) -> _Sending:
        import signal
        import threading

        if threading.current_thread() is threading.main_thread():
            def terminate(signum: int, frame: object) -> None:
                self.terminated = True
                raise KeyboardInterrupt

            self._previous = signal.signal(signal.SIGTERM, terminate)
        return self

    def __exit__(self, *_: object) -> None:
        import signal

        if self._previous is not None:
            signal.signal(signal.SIGTERM, self._previous)  # type: ignore[arg-type]
        self.progress.finish(self.code if self.code is not None else EXIT_CONFIG_ERROR)


def _without_option(argv: Sequence[str], option: str) -> list[str]:
    from sirr.cli.run import _without_option as without

    return without(argv, option)


class SendSetupError(ValueError):
    """The messages of a send cannot be made; ``usage`` when the arguments are wrong."""

    def __init__(self, message: str, usage: bool = False) -> None:
        super().__init__(message)
        self.usage = usage


@dataclass(slots=True)
class PreparedSend:
    """What ``sirr send`` sends: its messages (the first one made already) and how."""

    messages: Iterator  # of sirr.send.sender.Outgoing
    generator: object
    chooser: object
    rules: list
    rules_file: Path | None
    decoder: object
    label: str
    is_file: bool
    save_dir: Path | None


def message_source(data: DataFolder, args: argparse.Namespace, keep_suffix: str = "") -> PreparedSend:
    """The messages ``args`` describe, made by the same generator for sending and for the
    send form's preview (``/api/send-preview``). The first message is made here, so that a
    schema or rules problem shows before anything is sent. ``keep_suffix`` ends the name of
    the ``--keep`` folder (two lines of a saved send with the same target). Raises
    SendSetupError."""
    import random
    import time as clock

    from sirr.core import RulesError, load_rules
    from sirr.send.ksy_sample import GenerationError, KsySampleGenerator
    from sirr.protocols.library import LibraryError, protocol_parser
    from sirr.send.send_rules import RuleValues
    from sirr.send.sender import (
        HexpatSyntaxError,
        MessageSource,
        SampleError,
        SendError,
        load_generator,
        parse_fixed,
        parse_values,
    )

    target = Path(args.target)
    is_file = target.suffix.lower() in (".ksy", ".hexpat") or target.parent != Path(".")
    rules: list = []
    rules_file = None
    decoder = None
    port = args.port
    if is_file:
        if not target.is_file():
            raise SendSetupError(f"file not found: {target}", usage=True)
        if args.invalid:
            raise SendSetupError("--invalid needs a protocol with rules: give a protocol name instead of a file",
                                 usage=True)
        if args.rules:
            raise SendSetupError("--rules needs a protocol of the data folder, not a file", usage=True)
        schema, label = target, target.stem
    else:
        found = _protocol_argument(data, args.target)
        if found != args.target:
            raise SendSetupError(f"{found}\n{_protocol_list(data)}")
        schema = data.protocol_folder(args.target) / f"{args.target}.ksy"
        try:
            module = protocol_parser(data.protocol_folder(args.target))
            rules_file = rules_file_of(data, args.target, args.rules)
        except (LibraryError, RunError) as exc:
            raise SendSetupError(str(exc)) from None
        if rules_file is not None:
            try:
                rules = load_rules(rules_file)
            except RulesError as exc:
                option = f" --rules {args.rules}" if args.rules else ""
                raise SendSetupError(f"{exc}; check it with: {PROG_NAME} rules check {args.target}{option}") from None
        from sirr.decoding import KaitaiDecoder, load_parser_class

        decoder = KaitaiDecoder(load_parser_class(module), whole=True)
        label = args.target
    if args.invalid and not rules:
        option = f" --rules {args.rules}" if args.rules else ""
        # --invalid needs a rule to break, so it stays refused;
        # the message says why and offers --wild, which needs no rule.
        raise SendSetupError(f"{args.target} has no active rules, so --invalid has no rule to break. "
                             f"For random values, use --wild; to switch rules on: "
                             f"{PROG_NAME} rules edit {args.target}{option}")
    saved_as = run_name(args.target, port) if not is_file else label
    save_dir = data.root / "sent" / saved_as / (clock.strftime("%Y%m%d-%H%M%S") + keep_suffix) \
        if args.keep else None
    try:
        if schema.suffix.lower() == ".hexpat":
            generator = load_generator(schema, args.bit_order, args.max_count, args.seed, parse_fixed(args.set))
            chooser = None
        else:
            fixed = parse_values(args.set)
            # Steady values need the chooser even without rules; wild without rules needs none.
            chooser = None if args.wild and not rules else \
                RuleValues(rules, random.Random(args.seed), fixed=list(fixed), wild=args.wild)
            generator = KsySampleGenerator(schema, args.max_count, args.seed, fixed, chooser)
        source = MessageSource(generator, chooser, rules, decoder, args.invalid, args.truncate,
                               args.seed, save_dir)
        messages = iter(source)
        first = next(messages)
    except SendSetupError:
        raise
    except ValueError as exc:
        raise SendSetupError(str(exc), usage=True) from None
    except (OSError, UnicodeDecodeError, HexpatSyntaxError, SampleError, GenerationError, SendError) as exc:
        raise SendSetupError(f"{schema.name}: {exc}") from None
    return PreparedSend(itertools.chain([first], messages), generator, chooser, rules, rules_file, decoder,
                        label, is_file, save_dir)


def _notes(prepared: PreparedSend, args: argparse.Namespace) -> list[tuple[str, bool]]:
    """What a send says before it starts, besides its start line: (text, to standard error)."""
    chooser = prepared.chooser
    notes = [(f"warning: --set {_path_text(path)} matched no field", True)
             for path in getattr(prepared.generator, "unmatched", lambda: [])()]
    notes += [(f"note: {line}", False) for line in getattr(chooser, "skipped", [])]
    if chooser is not None and args.invalid:
        notes += [(f"{_path_text(rule.pattern)} is fixed by --set; its rule will not be broken.", False)
                  for rule in prepared.rules if rule.pattern in chooser.fixed]
    return notes


def _following(prepared: PreparedSend) -> str:
    """", following demo.rules.ini (2 rules)", " (no active rules: random values)" or ""."""
    rules, rules_file = prepared.rules, prepared.rules_file
    if rules and rules_file is not None:
        return f", following {rules_file.name} ({len(rules)} rule{'s' if len(rules) != 1 else ''})"
    return " (no active rules: random values)" if not prepared.is_file else ""


def _totals_text(totals: dict[str, int]) -> str:
    """"Sent 200 datagrams, 20 breaking a rule, 8 cut short"."""
    parts = [f"Sent {totals['sent']} datagrams"]
    if totals["invalid"]:
        parts.append(f"{totals['invalid']} breaking a rule")
    if totals["truncated"]:
        parts.append(f"{totals['truncated']} cut short")
    return ", ".join(parts)


def _send(data: DataFolder, args: argparse.Namespace, fail: Callable[[str], NoReturn],
          progress: Any = None) -> int:
    """Send as ``args`` say; ``fail`` reports a usage problem (the parser's error).
    ``progress`` (a ``SendProgress``) gets the datagrams."""
    from sirr.send.ksy_sample import GenerationError
    from sirr.send.sender import SampleError, SendError, send_messages

    try:
        prepared = message_source(data, args)
    except SendSetupError as exc:
        if exc.usage:
            fail(str(exc))
        print(f"{PROG_NAME}: {exc}", file=sys.stderr)
        return EXIT_CONFIG_ERROR
    port = args.port
    for text, error in _notes(prepared, args):
        print(text, file=sys.stderr if error else sys.stdout)
    print(f"Sending {prepared.label} messages to {args.host}:{port}{_following(prepared)}.")
    if args.invalid:
        print(f"Every {_ordinal(args.invalid)} message breaks one rule.")
    if args.truncate:
        print(f"Every {_ordinal(args.truncate)} message is cut short.")
    print("Press Ctrl+C to stop.", flush=True)
    if progress is not None:
        progress.line(args.host, port, args.count)
    try:
        totals = send_messages(args.host, port, prepared.messages, args.rate, args.count,
                               report=lambda text: print(text, flush=True),
                               progress=progress.sent if progress is not None else None)
    except (SendError, GenerationError, SampleError) as exc:
        print(f"{PROG_NAME}: {exc}", file=sys.stderr)
        return EXIT_CONFIG_ERROR
    except OSError as exc:  # the host has no address, the network is down, a datagram is too long
        print(f"{PROG_NAME}: cannot send to {args.host}:{port}: {exc}", file=sys.stderr)
        return EXIT_CONFIG_ERROR
    print(_totals_text(totals) + ".")
    if prepared.save_dir is not None:
        print(f"Saved in {prepared.save_dir}")
    return EXIT_OK


@dataclass(slots=True)
class _SavedLine:
    """One line of a saved send while it sends."""

    number: int
    command: str
    args: argparse.Namespace
    index: int  # in the status file
    prepared: PreparedSend | None = None
    totals: dict[str, int] | None = None
    error: str | None = None


def _send_saved(data: DataFolder, argv: Sequence[str], name: str,
                checked: list[tuple[int, list[str], argparse.Namespace]]) -> int:
    """``sirr send --saved NAME``: every line of the file sends at the same
    time, as the lines of ``sirr run --saved`` listen at the same time; each line in its own
    thread with its own pace, count and target. It ends when every line has ended, or on
    Ctrl+C or SIGTERM, which end all lines. One process, one status file, one Stop. A line
    that fails (its target has no address, no message follows its rules) is reported and the
    other lines go on; the exit code is then not 0. The lines were checked as the command
    would check them (``check_send_line``) before: a line that is wrong stops the start."""
    import threading

    from sirr.send.sender import send_messages

    output = threading.Lock()

    def say(text: str, error: bool = False) -> None:
        stream = sys.stderr if error else sys.stdout
        with output:  # whole lines, from all threads
            stream.write(text + "\n")
            stream.flush()

    kept = [run_name(args.target, args.port) for _, _, args in checked if args.keep]
    lines: list[_SavedLine] = []
    stop = threading.Event()

    def prepare(line: _SavedLine) -> None:
        """The line's messages (the first one made), and its start line."""
        args, number = line.args, line.number
        suffix = f"-line{number}" if args.keep and kept.count(run_name(args.target, args.port)) > 1 else ""
        try:
            line.prepared = message_source(data, args, suffix)
        except SendSetupError as exc:
            line.error = str(exc)
            say(f"{PROG_NAME}: saved/{name}.send line {number}: {exc}", error=True)
            progress.line_ended(line.index, line.error)
            return
        for text, error in _notes(line.prepared, args):
            say(f"Line {number}: {text}", error)
        say(f"Line {number}: {line.command}{_following(line.prepared)}")

    def send_line(line: _SavedLine) -> None:
        """A thread: the line sends at its own pace until its count, ``stop`` or a failure."""
        args, number, prepared = line.args, line.number, line.prepared
        assert prepared is not None
        line.totals = {}
        try:
            send_messages(args.host, args.port, prepared.messages, args.rate, args.count,
                          report=lambda text: say(f"  line {number} {text.strip()}"),
                          progress=lambda: progress.sent(line.index), stop=stop, totals=line.totals)
        except OSError as exc:  # the host has no address, the network is down, ...
            line.error = f"cannot send to {args.host}:{args.port}: {exc}"
        except Exception as exc:  # noqa: BLE001 - SendError, GenerationError, ...: the other lines go on
            line.error = str(exc) or type(exc).__name__
        if line.error is not None:
            say(f"{PROG_NAME}: saved/{name}.send line {number}: {line.error}", error=True)
        progress.line_ended(line.index, line.error)

    with _Sending(data, argv, name) as sending:
        progress = sending.progress
        threads: list[threading.Thread] = []
        try:
            say(f"Saved send {name}: {len(checked)} line{'s' if len(checked) != 1 else ''} of "
                f"saved/{name}.send, all at the same time.")
            for number, words, args in checked:
                command = command_line(["send", *words])
                lines.append(_SavedLine(number, command, args,
                                        progress.line(args.host, args.port, args.count, number, command)))
                prepare(lines[-1])
            threads = [threading.Thread(target=send_line, args=(line,), name=f"sirr send line {line.number}",
                                        daemon=True) for line in lines if line.prepared is not None]
            if threads:
                say("Press Ctrl+C to stop.")
            for thread in threads:  # the first message of each is made: they start together
                thread.start()
            for thread in threads:
                while thread.is_alive():
                    thread.join(0.2)  # with a timeout: Ctrl+C reaches the main thread on Windows too
        except KeyboardInterrupt:
            stop.set()
            try:
                for thread in threads:
                    while thread.is_alive():
                        thread.join(0.2)
            except KeyboardInterrupt:
                pass  # a second Ctrl+C: do not wait for a line that is still making its message
        for line in lines:
            sent = line.totals["sent"] if line.totals else 0
            if line.error is not None and not sent:
                say(f"Line {line.number}: nothing was sent; it failed.")
                continue
            text = _totals_text(line.totals or {"sent": 0, "invalid": 0, "truncated": 0})
            say(f"Line {line.number}: {text[0].lower()}{text[1:]}{'; then it failed' if line.error else ''}.")
            if line.prepared is not None and line.prepared.save_dir is not None and sent:
                say(f"Line {line.number}: saved in {line.prepared.save_dir}")
        code = sending.code = EXIT_CONFIG_ERROR if any(line.error is not None for line in lines) else EXIT_OK
    return code


def _ordinal(number: int) -> str:
    """2nd, 3rd, 10th; 1 gives "single" for "every single message"."""
    if number == 1:
        return "single"
    suffix = "th" if 10 <= number % 100 <= 20 else {1: "st", 2: "nd", 3: "rd"}.get(number % 10, "th")
    return f"{number}{suffix}"


def _path_text(path: tuple) -> str:
    from sirr.core.rules import format_path

    return format_path(path)


def replay_main(argv: Sequence[str]) -> int:
    """``sirr replay NAME``: send one of NAME's sessions again, with its recorded timing."""
    from datetime import datetime

    from sirr.report.export import ExportError, message_range
    from sirr.send.replay import recorded, replay

    parser = argparse.ArgumentParser(
        prog=f"{PROG_NAME} replay",
        description="Send a recorded session's messages again, byte for byte and with their "
        "recorded timing, to the port it was recorded on (meter@5005: port 5005). With sirr run "
        "listening there, you watch the session again and it is recorded anew with today's "
        "parser and rules.",
        epilog=f"examples:\n  {PROG_NAME} replay alpha\n  {PROG_NAME} replay alpha@5005 --from 14:32 --until 14:35",
        formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("session", metavar="NAME", help="a protocol (its sessions are listed to "
                        "choose from), protocol@port, or a session folder")
    parser.add_argument("--from", dest="start", metavar="WHEN",
                        help="first message: a time (14:32, 14:32:05) or a message number (#1200)")
    parser.add_argument("--until", dest="end", metavar="WHEN", help="last message, as --from")
    parser.add_argument("--port", type=int, help="send to another port than the one recorded")
    parser.add_argument("--host", default="127.0.0.1", help="send to another computer (default: %(default)s)")
    args = parser.parse_args(argv)
    data = data_folder()
    session = _session_argument(args.session)
    if isinstance(session, str):
        print(f"{PROG_NAME}: {session}", file=sys.stderr)
        return EXIT_CONFIG_ERROR
    port = args.port
    if port is None:
        recorded_on = split_run_name(session.resolve().parent.name)
        if recorded_on is None:
            parser.error(f"--port is needed: the session's folder ({session.resolve().parent.name}) does "
                         "not name a port (recordings of 0.18 and before, or another folder)")
        port = recorded_on[1]
    if not 1 <= port <= 65535:
        parser.error("--port must be 1-65535")
    reader = SessionReader(session)
    try:
        numbers = message_range(reader, args.start, args.end)
    except ExportError as exc:
        print(f"{PROG_NAME}: {exc}", file=sys.stderr)
        return EXIT_CONFIG_ERROR
    if not len(numbers):
        print(f"{PROG_NAME}: no message in that range", file=sys.stderr)
        return EXIT_CONFIG_ERROR
    total = len(numbers)
    print(f"Replaying {total:,} messages of {session.name} to {args.host}:{port} with their recorded timing.")
    print("Press Ctrl+C to stop.", flush=True)

    def progress(number: int, time_us: int) -> None:
        moment = datetime.fromtimestamp(time_us / 1e6).strftime("%H:%M:%S")
        print(f"  #{number + 1:,} of {numbers[-1] + 1:,} ({moment} in the recording)", flush=True)

    # The status file of a send (sirr.send.progress): the Send view lists the replay and its
    # Stop ends it (a termination request ends it as Ctrl+C does).
    try:
        name = session.resolve().relative_to(data.recordings.resolve()).as_posix()
    except ValueError:
        name = str(session)
    extra = {"kind": "replay", "session": name, "first": numbers[0] + 1, "until": numbers[-1] + 1}
    started = time.monotonic()
    with _Sending(data, argv, verb="replay", extra=extra) as sending:
        sending.progress.line(args.host, port, total)
        sent = replay(args.host, port, recorded(reader, numbers), progress,
                      sent_one=lambda: sending.progress.sent(0))
        sending.progress.line_ended(0)
        sending.code = EXIT_OK
    took = time.monotonic() - started
    minutes, seconds = divmod(int(round(took)), 60)
    print(f"Sent {sent:,} of {total:,} messages in {minutes} min {seconds:02d} s." if minutes
          else f"Sent {sent:,} of {total:,} messages in {took:.1f} s.")
    return EXIT_OK
