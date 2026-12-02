"""Wiring of receiver, processing worker, recording and monitoring state."""

from __future__ import annotations

import os
import queue
import signal
import threading
import time
from collections.abc import Callable, Iterator, Sequence
from contextlib import contextmanager
from pathlib import Path
from types import FrameType
from typing import Any, Protocol

from sirr.core import (
    DecodeStatus,
    MonitorSnapshot,
    MonitorState,
    ProcessingResult,
    ProcessingWorker,
    QueueMarker,
    ReceiverCounts,
    RuleEvaluator,
    RulesError,
    describe_rule,
    load_rules,
)
from sirr.decoding import (
    DecodeResult,
    KaitaiDecoder,
    ParserLoadError,
    TechnicalError,
    load_parser_class,
)
from sirr.network import RawPacket, UdpReceiver
from sirr.recording import (
    DATAGRAMS_DROPPED,
    SessionWriter,
    SessionLockedError,
    SessionSwitch,
)
from sirr.recording.session import ParserSnapshot, read_parser
from sirr.protocols.recognition import Recognition, recognition
from sirr.run.check_cache import check_port
from sirr.run.runspec import RunSpec
from sirr.run.shared import (
    UNMATCHED,
    MemberReceiver,
    SharedPort,
    ports_of,
    schema_of,
    shared_ports,
)

# Longest wait of each step of a stop (reception, decoding, writing) to finish what is queued.
# The writer is a daemon thread: one still writing when the wait ends is cut off with the
# process (the records left are lost and the session is not ended), so the wait is long; it
# only lasts that long on a slow disk (a virus scanner on Windows), a usual stop is at once.
SHUTDOWN_TIMEOUT_SECONDS = 30.0
# Longest wait of the presentation for a session switch to pass the queues.
SWITCH_TIMEOUT_SECONDS = 10.0
_MIB = 1024 * 1024


class StartupError(Exception):
    """Raised when the monitor cannot start (parser, rules, socket or recording setup)."""


class _UnmatchedDecoder(KaitaiDecoder):
    """The decoder of an unmatched session: its datagrams come decoded (as errors) already, or
    (a port without a protocol, D-23) are recorded as bytes with ``message`` as the reason."""

    def __init__(self, message: str = "no protocol reads this datagram") -> None:
        self._message = message

    def decode(self, payload: bytes) -> DecodeResult:
        return DecodeResult(None, TechnicalError(UNMATCHED, self._message), len(payload), 0)


def create_apps(runs: Sequence[RunSpec],
                report: Callable[[str], None] | None = None) -> tuple[list[MonitorApp], list[str]]:
    """The monitors of the runs, in their order, and notes on the check of shared ports.

    Every port is selected (D-17, D-42): one ``SharedPort`` for the protocols on it, and
    after the runs one more monitor for the port's unmatched datagrams. Protocols on the
    same port share it (D-06), checked before it opens (D-08). A protocol alone on its
    port gets the same, so that its session holds only the datagrams it reads to the end.

    The result of a check is kept in the data folder (``check_cache``): the
    same protocols on the same port are not checked again. ``report`` gets one line for
    each check, before a refusal too: how long it took, or that the kept result was used
    (``check_line``).
    """
    ports = ports_of(runs)
    shared = {port: SharedPort(runs[indexes[0]].bind_ip, port,
                               max(runs[i].settings.queue_capacity for i in indexes))
              for port, indexes in ports.items()}
    apps = [MonitorApp.create(run, shared[run.port]) for run in runs]
    notes: list[str] = []
    for port, indexes in shared_ports(runs).items():
        members = [apps[i] for i in indexes]
        schemas = [schema_of(app.config) for app in members]
        recognized = [recognition(schema) if schema is not None else None for schema in schemas]
        names = [app.config.protocol or app.config.name for app in members]
        began = time.perf_counter()
        result, kept = check_port(
            runs[indexes[0]].data_root, port, names, [app.worker.decoder for app in members],
            [found is not None and found.has_id for found in recognized], schemas, recognized,
            [app.parser.files if app.parser is not None else () for app in members])
        if report is not None:
            report(check_line(port, names, None if kept else time.perf_counter() - began))
        if result.problem:
            raise StartupError(result.problem)
        shared[port].use_sizes(result.sizes)  # Left out by size, where exact
        notes += [f"port {port}: {note}" for note in result.notes]
    # The unmatched session of a port takes the settings of the first protocol named for it (D-26).
    apps += [MonitorApp.create_unmatched(runs[indexes[0]].unmatched(port), shared[port])
             for port, indexes in ports.items()]
    return apps, notes


def check_line(port: int, names: Sequence[str], seconds: float | None) -> str:
    """The line of ``sirr run`` on the check before start of a port: its time,
    or (``seconds`` None) that the kept result of an earlier start was used."""
    return f"Check of udp/{port} ({', '.join(names)}): {'kept result' if seconds is None else f'{seconds:.2f} s'}"


class Presenter(Protocol):
    """Presentation layer driven by the main thread."""

    def run(self, state: MonitorState, stop: threading.Event, interval: float) -> None:
        """Present ``state`` every ``interval`` seconds until ``stop`` is set."""

    def finish(self, snapshot: MonitorSnapshot) -> None:
        """Present the final state after shutdown."""


class GroupPresenter(Protocol):
    """Presentation of several runs monitored together (``sirr run a b --port N``)."""

    def run_many(self, states: Sequence[MonitorState], stop: threading.Event, interval: float) -> None:
        """Present the states, in the order of the runs, until ``stop`` is set."""

    def finish_many(self, snapshots: Sequence[MonitorSnapshot]) -> None:
        """Present the final states after shutdown."""


class MonitorApp:
    def __init__(
        self,
        config: RunSpec,
        state: MonitorState,
        receiver: UdpReceiver | MemberReceiver,
        worker: ProcessingWorker,
        writer: SessionWriter,
    ) -> None:
        self.config = config
        self.state = state
        self.receiver = receiver
        self.worker = worker
        self.writer = writer
        # Set for the session of a port's unmatched datagrams.
        self.unmatched_port: int | None = None
        # How the protocol's messages are recognized (its ID checks), when its schema is known.
        self.recognized: Recognition | None = None
        # The files of its parser as read at start: part of the key of the kept check.
        self.parser: ParserSnapshot | None = None
        self._stop_requested = threading.Event()
        self._stop_lock = threading.Lock()
        self._stopped: bool | None = None  # the result of stop(), once it ran

    @classmethod
    def create(cls, config: RunSpec, shared: SharedPort | None = None) -> MonitorApp:
        """The monitor of one run (a protocol on a port); with ``shared``, it receives
        through that port's selection (``create_apps`` gives every run one, D-42)."""
        module = config.parser_module
        if module is None:
            raise StartupError(f"{config.name} has no parser")
        try:
            # The files read before and after loading: every session gets a copy of
            # exactly the parser that decodes, even if the protocol is updated meanwhile.
            parser = read_parser(module)
            parser_class = load_parser_class(module)
            if read_parser(module) != parser:
                raise StartupError(f"the parser {module} changed while starting; start again")
        except ParserLoadError as exc:
            raise StartupError(str(exc)) from exc
        except OSError as exc:
            raise StartupError(f"cannot read the parser {module}: {exc}") from exc
        try:
            rule_list = load_rules(config.rules_file) if config.rules_file else []
        except RulesError as exc:
            raise StartupError(str(exc)) from exc
        rules = RuleEvaluator(rule_list)
        # In session.json, so that the viewer can draw the limits on its charts.
        rule_descriptions = [describe_rule(rule) for rule in rule_list]
        decoder = KaitaiDecoder(parser_class, whole=True)
        schema = schema_of(config)
        recognized = recognition(schema) if schema is not None else None
        has_id = recognized is not None and recognized.has_id
        # Without a selection (the 0.16.0 way, kept for tests and old sessions), a datagram
        # that fails an ID check is of another type (D-17); with one, the selection gives a
        # protocol only the datagrams it decodes, or breaks after its ID checks.
        id_checks = frozenset(recognized.places) if recognized is not None and shared is None else frozenset()

        def receiver(packets: queue.Queue[RawPacket], state: MonitorState,
                     on_drop: Callable[[RawPacket], None]) -> UdpReceiver | MemberReceiver:
            if shared is None:
                return UdpReceiver(config.bind_ip, config.port, packets,
                                   on_receive=state.record_received, on_drop=on_drop,
                                   on_error=state.record_socket_error)
            return shared.member(config.protocol or config.name, decoder, recognized,  # type: ignore[arg-type]
                                 packets, state, on_drop)

        app = cls._assemble(
            config, decoder, rules, parser, receiver,
            {"protocol": config.protocol,
             "port": config.port,
             "rules_file": config.rules_file.name if config.rules_file is not None else None,
             # A datagram must be read to its last byte to be decoded (D-11); readers decode alike.
             "whole_datagram": True,
             "parser_module": module.name,
             "parser_class": parser_class.__name__,
             "rules": rule_descriptions},
            no_data_timeout=config.settings.no_data_timeout_seconds,
            id_checks=id_checks,
        )
        app.recognized = recognized
        app.parser = parser
        return app

    @classmethod
    def create_unmatched(cls, config: RunSpec, shared: SharedPort) -> MonitorApp:
        """The session of a port's unmatched datagrams: raw, without a parser.

        ``config`` is ``RunSpec.unmatched`` of the first run on the port: it records
        as ``port-<N>-unmatched`` with that run's settings and shows no NO DATA.
        """

        def receiver(packets: queue.Queue[RawPacket], state: MonitorState,
                     on_drop: Callable[[RawPacket], None]) -> MemberReceiver:
            return shared.unmatched(packets, state, on_drop)  # type: ignore[arg-type]

        app = cls._assemble(
            config, _UnmatchedDecoder(), RuleEvaluator([]), None, receiver,
            {"protocol": None, "port": shared.port, "rules_file": None, "parser_module": None,
             "parser_class": None, "rules": [], "unmatched_port": shared.port},
            no_data_timeout=float("inf"),
            raw_view=True,
        )
        app.unmatched_port = shared.port
        return app

    @classmethod
    def create_bare(cls, config: RunSpec) -> MonitorApp:
        """A port without a protocol (D-23): every datagram is recorded as bytes in
        ``port-<N>-unmatched`` and shown as bytes; NO DATA as usual."""

        def receiver(packets: queue.Queue[RawPacket], state: MonitorState,
                     on_drop: Callable[[RawPacket], None]) -> UdpReceiver:
            return UdpReceiver(config.bind_ip, config.port, packets, on_receive=state.record_received,
                               on_drop=on_drop, on_error=state.record_socket_error)

        app = cls._assemble(
            config, _UnmatchedDecoder("no protocol on this port: recorded as bytes"), RuleEvaluator([]), None,
            receiver,
            {"protocol": None, "port": config.port, "rules_file": None, "parser_module": None,
             "parser_class": None, "rules": [], "unmatched_port": config.port},
            no_data_timeout=config.settings.no_data_timeout_seconds,
            raw_view=True,
        )
        app.unmatched_port = config.port
        return app

    @classmethod
    def _assemble(
        cls,
        config: RunSpec,
        decoder: KaitaiDecoder,
        rules: RuleEvaluator,
        parser: ParserSnapshot | None,
        make_receiver: Callable[..., UdpReceiver | MemberReceiver],
        description: dict[str, Any],
        no_data_timeout: float,
        id_checks: frozenset[str] = frozenset(),
        raw_view: bool = False,
    ) -> MonitorApp:
        state = MonitorState(no_data_timeout=no_data_timeout, recording_enabled=True,
                             id_checked=bool(id_checks), raw_view=raw_view)

        def describe() -> dict[str, Any]:
            """The session description written to session.json."""
            snapshot = state.snapshot()
            recording = snapshot.recording
            return {
                "command": config.command,
                # The saved file and line that started it (D-21), or null for an ad hoc run.
                "saved": {"file": config.saved[0], "line": config.saved[1]} if config.saved else None,
                **description,
                "counters": {
                    "received": snapshot.received_count,
                    "decoded": snapshot.decoded_count,
                    "errors": snapshot.parse_error_count,
                    "unmatched": snapshot.unmatched_count,
                    "dropped": snapshot.dropped_packet_count,
                    "warned": snapshot.warned_message_count,
                    "recorded": recording.written_count if recording else 0,
                    "recording_dropped": recording.dropped_count if recording else 0,
                    "recording_failed": recording.failed_count if recording else 0,
                },
            }

        writer = SessionWriter(
            config.sessions_directory,
            max_file_bytes=config.settings.max_file_size_mb * _MIB,
            queue_capacity=config.settings.recording_queue_capacity,
            max_total_bytes=config.settings.max_total_size_mb * _MIB,
            data_trash=config.data_trash,
            holder=f"{config.name}, process {os.getpid()}",
            describe=describe,
            parser_module=parser,
            on_written=state.record_written,
            on_drop=state.record_recording_dropped,
            on_error=state.record_recording_error,
            on_removed=state.record_recording_removed,
            on_session=lambda _: state.start_recording_session(),
        )

        def handle_drop(packet: RawPacket) -> None:
            state.record_dropped(packet)
            writer.note_event(DATAGRAMS_DROPPED, packet.timestamp)

        packets: queue.Queue[RawPacket] = queue.Queue(maxsize=config.settings.queue_capacity)
        receiver = make_receiver(packets, state, handle_drop)

        def handle_result(result: ProcessingResult) -> None:
            # Recording comes first and does not depend on the presentation state.
            writer.submit(result)
            state.record_result(result)
            # Runs on the processing worker, the only thread using the rules.
            if rules and result.decode_status is DecodeStatus.DECODED:
                state.record_unmatched_rules(rules.unmatched)

        def handle_marker(marker: QueueMarker) -> None:
            # Runs on the processing worker after every datagram queued before the
            # marker: the counters so far belong to the ending session.
            if isinstance(marker, SessionSwitch):
                counted = marker.receiver_counts or ReceiverCounts()
                # The receiver has counted on since the marker was queued; that is the next session's.
                marker.counters = {**describe()["counters"],
                                   "received": counted.received, "dropped": counted.dropped}
                if writer.switch(marker, SWITCH_TIMEOUT_SECONDS / 2):
                    state.start_session(counted)
                else:
                    marker.done.set()  # no room in the recording queue: not switched

        worker = ProcessingWorker(packets, decoder, handle_result, rules, on_marker=handle_marker,
                                  id_checks=id_checks)
        return cls(config, state, receiver, worker, writer)

    def start(self) -> None:
        try:
            self.receiver.start()
        except OSError as exc:
            ip, port = self.receiver.address
            raise StartupError(f"cannot listen on {ip}:{port}: {exc}") from exc
        try:
            self.writer.start()
        except SessionLockedError as exc:
            self.receiver.stop(SHUTDOWN_TIMEOUT_SECONDS)
            raise StartupError(
                f"another sirr records {self.config.name} in {exc.directory} "
                f"({exc.holder or 'unknown'}); stop it first"
            ) from exc
        except OSError as exc:
            self.receiver.stop(SHUTDOWN_TIMEOUT_SECONDS)
            directory = self.config.sessions_directory
            raise StartupError(f"cannot record to {directory}: {exc}") from exc
        self.worker.start()

    def stop(self) -> bool:
        """Stop receiving, then decode and record every queued packet.

        Returns False if queued packets or records could not be drained in time.
        A second call (a stop request ended the run before the process ends, D-22)
        does nothing and returns the first result.
        """
        with self._stop_lock:
            if self._stopped is not None:
                return self._stopped
            self.receiver.stop(SHUTDOWN_TIMEOUT_SECONDS)
            drained = self.worker.stop(SHUTDOWN_TIMEOUT_SECONDS)
            self._stopped = self.writer.stop(SHUTDOWN_TIMEOUT_SECONDS) and drained
            return self._stopped

    @property
    def stopped(self) -> bool:
        return self._stopped is not None

    def switch_session(self) -> Path | None:
        """End the current session and start the next one; returns the ended session.

        Every datagram received before the call is recorded in the ending
        session, every later one in the next; reception never pauses. Returns
        None if the switch did not happen within ``SWITCH_TIMEOUT_SECONDS``.
        """
        marker = SessionSwitch()

        def queued() -> None:
            marker.receiver_counts = self.state.receiver_counts()

        if not self.receiver.put_marker(marker, SWITCH_TIMEOUT_SECONDS / 2, queued):
            return None
        if not marker.done.wait(SWITCH_TIMEOUT_SECONDS):
            return None
        return marker.ended

    def request_stop(self) -> None:
        self._stop_requested.set()

    def run_until_stopped(self, presenter: Presenter) -> bool:
        """Present state until Ctrl+C, SIGTERM, SIGHUP or ``request_stop``, then stop.

        Returns False if queued packets could not be drained in time.
        """
        interval = 1.0 / self.config.settings.refresh_rate_hz
        return _present_until_stopped(
            lambda: presenter.run(self.state, self._stop_requested, interval),
            self.stop,
            lambda: presenter.finish(self.state.snapshot()),
        )


class MonitorGroup:
    """Several runs monitored together; each keeps its own port, parser, rules and sessions.

    They start together (none if one cannot), switch sessions together and stop
    together.
    """

    def __init__(self, apps: Sequence[MonitorApp]) -> None:
        self.apps = list(apps)
        self._stop_requested = threading.Event()

    def start(self) -> None:
        """Start every app; if one cannot start, stop those started and raise its error."""
        started: list[MonitorApp] = []
        for app in self.apps:
            try:
                app.start()
            except StartupError as exc:
                for running in started:
                    running.stop()
                raise StartupError(f"{app.config.name}: {exc}") from exc
            started.append(app)

    def stop(self) -> bool:
        """Stop every app; False if one could not drain its queues in time."""
        results = [app.stop() for app in self.apps]
        return all(results)

    def switch_sessions(self) -> list[Path | None]:
        """End every app's session at the same moment; the ended sessions, in app order."""
        ended: list[Path | None] = [None] * len(self.apps)

        def switch(index: int) -> None:
            ended[index] = self.apps[index].switch_session()

        threads = [threading.Thread(target=switch, args=(index,), name="session-switch")
                   for index in range(len(self.apps))]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()
        return ended

    def request_stop(self) -> None:
        self._stop_requested.set()

    def run_until_stopped(self, presenter: GroupPresenter) -> bool:
        """Like ``MonitorApp.run_until_stopped``, for all apps at once."""
        interval = min(1.0 / app.config.settings.refresh_rate_hz for app in self.apps)
        states = [app.state for app in self.apps]
        return _present_until_stopped(
            lambda: presenter.run_many(states, self._stop_requested, interval),
            self.stop,
            lambda: presenter.finish_many([state.snapshot() for state in states]),
        )


def _present_until_stopped(run: Callable[[], None], stop: Callable[[], bool],
                           finish: Callable[[], None]) -> bool:
    """Present until Ctrl+C, SIGTERM, SIGHUP or a stop request, then stop and finish."""
    with _shutdown_signals() as signals:
        try:
            run()
        except KeyboardInterrupt:
            pass
        except OSError:
            # The terminal vanished (a hang-up can surface before SIGHUP arrives,
            # as a failed write or as end of input) or a pipe reader went away.
            _discard_output(terminals_only=False)
        finally:
            signals.stopping = True
            drained = stop()
        try:
            finish()
        except OSError:
            _discard_output(terminals_only=False)
    return drained


# SIGHUP does not exist on Windows.
_SHUTDOWN_SIGNALS = tuple(
    getattr(signal, name) for name in ("SIGTERM", "SIGHUP") if hasattr(signal, name)
)


class _ShutdownSignals:
    def __init__(self) -> None:
        self.stopping = False


@contextmanager
def _shutdown_signals() -> Iterator[_ShutdownSignals]:
    """Shut down on SIGTERM and SIGHUP exactly like on Ctrl+C.

    SIGTERM comes from ``kill`` or service managers, SIGHUP from closing the
    terminal. Raising ``KeyboardInterrupt`` reuses the Ctrl+C path, including
    terminal restoration and queue draining. Once ``stopping`` is set, signals
    no longer raise, so that they cannot interrupt the draining. Signals that
    were already ignored (for example SIGHUP under ``nohup``) stay ignored.
    Signal handlers can only be installed from the main thread; elsewhere the
    default behavior is kept.
    """
    control = _ShutdownSignals()
    if threading.current_thread() is not threading.main_thread():
        yield control
        return

    def handle(signum: int, frame: FrameType | None) -> None:
        if signum == getattr(signal, "SIGHUP", None):
            _discard_output(terminals_only=True)
        if not control.stopping:
            control.stopping = True
            raise KeyboardInterrupt

    installed = tuple(
        shutdown_signal
        for shutdown_signal in _SHUTDOWN_SIGNALS
        if signal.getsignal(shutdown_signal) is not signal.SIG_IGN
    )
    previous = {
        shutdown_signal: signal.signal(shutdown_signal, handle) for shutdown_signal in installed
    }
    try:
        yield control
    finally:
        for shutdown_signal, handler in previous.items():
            signal.signal(shutdown_signal, handler)  # type: ignore[arg-type]


def _discard_output(terminals_only: bool) -> None:
    """Point standard streams at the null device so that shutdown can finish.

    Used when the terminal vanished or output failed: further writes would
    fail and abort the shutdown. With ``terminals_only``, streams redirected
    to files or pipes keep working. Standard input is only replaced when it
    is a terminal.
    """
    null_fd = os.open(os.devnull, os.O_RDWR)
    try:
        for fd in (0, 1, 2):
            if os.isatty(fd) or (fd != 0 and not terminals_only):
                os.dup2(null_fd, fd)
    finally:
        os.close(null_fd)
