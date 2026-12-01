"""Measure what a live tab asks of the report server while a session is recorded.

Usage:
    python scripts/benchmark_live.py [--part all] [--quick] [--connections new|kept]
        [--look live|separate]
        [--lengths 20000,100000,300000] [--warning-lengths 100000]
        [--samples 8,60,200] [--size-messages 3000]
        [--tabs 1,3,9] [--tab-lengths 5000,100000] [--tab-seconds 6]
        [--sessions 20,120] [--removal-lefts 40000,200000] [--removals 6]
        [--rate 50] [--rounds 8] [--directory DIR]

Records a session with the demo protocol under <data>/recordings/<run>/, marks the run as
running (<data>/.running/<run>.json) and serves <data>/recordings with the real
ReportServer in a separate process, as `sirr report --serve` does. While a feeder writes
new messages at a fixed rate (50 a second), it times the requests over HTTP.

A live tab looks with one request, /api/live, on a kept connection (the server speaks
HTTP/1.1, the extension keeps its connections). The tabs part does so by default;
`--look separate --connections new` asks with separate requests (session, index, rows,
message, each on a new connection), for a before/after. The other parts time each request
alone, on a new connection by default.
The tabs part also gives the requests a second and the processor time of the server
process.

One part for each axis:

- length: the requests of a look, the Field panel and What changes, by session length;
- warnings: the same when each message breaks a rule;
- size: the same for messages of more fields;
- tabs: live tabs open together, each looking every 80 ms;
- folder: the list of a run folder with many sessions;
- removal: a session at its disk limit, its oldest data file removed every few seconds:
  the requests just after a removal against those before it, and the index a following
  tab reads at a removal.

--quick uses small sizes and ends in well under a minute.
"""

from __future__ import annotations

import argparse
import dataclasses
import http.client
import itertools
import json
import os
import shutil
import statistics
import subprocess
import sys
import tempfile
import threading
import time
from collections.abc import Callable, Iterator, Sequence
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any
from urllib.parse import urlencode

sys.path.insert(0, str(Path(__file__).resolve().parent))
from demo_messages import DEMO_PARSER_PATH, DemoSample, build_message  # noqa: E402

from sirr.core import ProcessingResult, Rule, RuleEvaluator, process_packet  # noqa: E402
from sirr.core.rules import WILDCARD  # noqa: E402
from sirr.decoding import KaitaiDecoder, load_parser_class  # noqa: E402
from sirr.network import RawPacket  # noqa: E402
from sirr.recording import SessionReader, SessionWriter  # noqa: E402

PROJECT_ROOT = Path(__file__).resolve().parent.parent
RATE = 50.0  # messages a second while the requests are timed
LOOK_PERIOD = 0.08  # a live tab looks every 80 ms (12.5 looks a second)
TARGET_LOOKS = 1 / LOOK_PERIOD
ROWS_BLOCK = 100  # a live tab asks for the rows of the last block of 100
INDEX_BACK = 8  # a live tab asks for the index from a few messages before the end
LOOK = ("session", "index", "rows", "message")
REQUESTS = LOOK + ("rule-hits", "fields", "chart", "changes", "value-matches")
CHART_FIELD = "samples[3].value"
# The value filter on a field that changes in every message (a match every 50th
# message: many runs), its latest page as a session tab asks first.
VALUE_FIELD, VALUE_TEXT = "samples[0].value", "7"
MAX_FILE_BYTES = 100 * 1024 * 1024  # the default of max_file_size_mb
QUEUE_CAPACITY = 4096  # the default of recording_queue_capacity
POOL = 200  # different messages; the session repeats them with new times
VALUE_LIMIT = 900  # the rule: samples[*].value from -VALUE_LIMIT to VALUE_LIMIT


class RequestFailed(Exception):
    """A request got no answer or an answer that is not 200."""


# Messages --------------------------------------------------------------------------------


def demo_rules() -> RuleEvaluator:
    """A range rule on every sample value. Messages made with ``warnings`` break it."""
    return RuleEvaluator([Rule(("samples", WILDCARD, "value"), minimum=-VALUE_LIMIT, maximum=VALUE_LIMIT)])


def message_results(samples: int = 8, warnings: bool = False, count: int = POOL) -> list[ProcessingResult]:
    """``count`` decoded demo messages of ``samples`` samples each. Each message changes the
    sequence and every sample value. With ``warnings``, every sample value is above the
    rule's maximum, so each message has ``samples`` warnings."""
    decoder = KaitaiDecoder(load_parser_class(DEMO_PARSER_PATH))
    rules = demo_rules()
    base = 5 * VALUE_LIMIT if warnings else 0
    now = datetime.now(timezone.utc)
    results = []
    for number in range(count):
        items = tuple(DemoSample(channel=i % 8, kind=1 + i % 3, value=base + (number + i) % 50, x=0.5, y=1.5)
                      for i in range(samples))
        packet = RawPacket(build_message(sequence=number, samples=items), now, "192.0.2.1", 4000)
        results.append(process_packet(packet, decoder, rules))
    return results


def payload_size(samples: int) -> int:
    return len(build_message(sequence=0, samples=tuple(DemoSample() for _ in range(samples))))


# The recording ---------------------------------------------------------------------------


class Recording:
    """A session of the demo protocol that is recorded now, as ``sirr run`` records it.

    ``fill`` writes messages as fast as the writer takes them; ``feeding`` writes at a
    fixed rate in a thread. The messages repeat a pool of decoded messages with new times,
    so that the recording side costs little and the server is what is measured."""

    def __init__(self, data_root: Path, name: str, samples: int = 8, warnings: bool = False,
                 max_file_bytes: int = MAX_FILE_BYTES, max_total_bytes: int = 0) -> None:
        self.name = name
        self.samples = samples
        self.warnings = warnings
        self._results = message_results(samples, warnings)
        self._lock = threading.Lock()
        self._written = 0
        self._dropped = 0
        self.submitted = 0
        self._running_file = data_root / ".running" / f"{name}.json"
        # The writer's own limits (``max_file_size_mb``, ``max_total_size_mb``): with a total,
        # the oldest data files of the session are removed when it reaches it (--part removal).
        self._writer = SessionWriter(data_root / "recordings" / name, max_file_bytes, QUEUE_CAPACITY,
                                     max_total_bytes=max_total_bytes, parser_module=Path(DEMO_PARSER_PATH),
                                     on_written=self._count_written, on_drop=self._count_dropped)
        self._writer.start()
        self._running_file.parent.mkdir(parents=True, exist_ok=True)
        self._running_file.write_text("{}", encoding="utf-8")
        self._stopped = False

    def _count_written(self, path: Path, count: int) -> None:
        with self._lock:
            self._written += count

    def _count_dropped(self, result: ProcessingResult) -> None:
        with self._lock:
            self._dropped += 1

    @property
    def written(self) -> int:
        with self._lock:
            return self._written

    @property
    def dropped(self) -> int:
        with self._lock:
            return self._dropped

    @property
    def directory(self) -> Path:
        directory = self._writer.session_directory
        assert directory is not None
        return directory

    @property
    def path(self) -> str:
        """The session's ``path`` in the requests (relative to the served recordings)."""
        return f"{self.name}/{self.directory.name}"

    def submit(self) -> None:
        result = self._results[self.submitted % len(self._results)]
        packet = dataclasses.replace(result.raw_packet, timestamp=datetime.now(timezone.utc))
        self._writer.submit(dataclasses.replace(result, raw_packet=packet))
        self.submitted += 1

    def fill(self, count: int, timeout: float = 600, removed: bool = False) -> None:
        """Write messages until the session has ``count`` and a reader sees them all. Never
        more than half the queue waits, so that nothing is dropped. ``removed``: the oldest
        data files are removed meanwhile (a disk limit): wait until all are written."""
        deadline = time.monotonic() + timeout
        while self.submitted < count:
            room = QUEUE_CAPACITY // 2 - (self.submitted - self.written)
            for _ in range(min(room, count - self.submitted)):
                self.submit()
            if room <= 0:
                time.sleep(0.002)
            if time.monotonic() > deadline:
                raise TimeoutError(f"{self.name}: {self.written} of {count} messages written")
        while removed and self.written < self.submitted:
            if time.monotonic() > deadline:
                raise TimeoutError(f"{self.name}: {self.written} of {count} messages written")
            time.sleep(0.02)
        while not removed and len(SessionReader(self.directory)) < self.submitted:
            if time.monotonic() > deadline:
                raise TimeoutError(f"{self.name}: the reader does not see {count} messages")
            time.sleep(0.02)
        if self.dropped:
            raise RuntimeError(f"{self.name}: the writer dropped {self.dropped} messages")

    @contextmanager
    def feeding(self, rate: float = RATE) -> Iterator[None]:
        """Write ``rate`` messages a second in a thread while the block runs."""
        stop = threading.Event()

        def feed() -> None:
            begin, first = time.perf_counter(), self.submitted
            while not stop.is_set():
                delay = begin + (self.submitted - first) / rate - time.perf_counter()
                if delay > 0:
                    stop.wait(delay)
                    continue
                self.submit()

        thread = threading.Thread(target=feed, name=f"feed {self.name}", daemon=True)
        thread.start()
        try:
            yield
        finally:
            stop.set()
            thread.join()

    def stop(self) -> None:
        if self._stopped:
            return
        self._stopped = True
        try:
            if not self._writer.stop(timeout=120):
                raise RuntimeError(f"{self.name}: the writer did not stop")
        finally:
            self._running_file.unlink(missing_ok=True)


# The server ------------------------------------------------------------------------------

# The server process answers a line "cpu" with its processor time so far (user and system).
_SERVE = """
import json, sys, time
from pathlib import Path
from sirr.report import ReportServer
server = ReportServer(Path(sys.argv[1]))
server.start()
print(json.dumps({"port": server.port, "token": server.token}), flush=True)
for line in sys.stdin:
    print(json.dumps({"cpu": time.process_time()}), flush=True)
server.stop()
"""


class Server:
    """The real ``ReportServer`` on ``recordings``. By default in its own process, as
    ``sirr report --serve`` runs next to ``sirr run`` and VS Code; ``separate_process=False``
    serves on a thread of this process."""

    def __init__(self, recordings: Path, separate_process: bool = True) -> None:
        self._process: subprocess.Popen[str] | None = None
        self._server: Any = None
        if separate_process:
            env = os.environ.copy()
            env["PYTHONPATH"] = os.pathsep.join(filter(None, [str(PROJECT_ROOT / "src"), env.get("PYTHONPATH")]))
            self._process = subprocess.Popen([sys.executable, "-c", _SERVE, str(recordings)], env=env,
                                             stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True)
            assert self._process.stdout is not None
            line = self._process.stdout.readline()
            if not line:
                self._process.wait(10)
                raise RuntimeError("the report server did not start")
            started = json.loads(line)
            self.port, self.token = int(started["port"]), str(started["token"])
        else:
            from sirr.report import ReportServer

            self._server = ReportServer(recordings)
            self._server.start()
            self.port, self.token = self._server.port, self._server.token

    def cpu_seconds(self) -> float | None:
        """The processor time of the server process so far; None when it runs in this process."""
        if self._process is None or self._process.stdin is None or self._process.stdout is None:
            return None
        self._process.stdin.write("cpu\n")
        self._process.stdin.flush()
        return float(json.loads(self._process.stdout.readline())["cpu"])

    def stop(self) -> None:
        if self._process is not None:
            process, self._process = self._process, None
            try:
                assert process.stdin is not None
                process.stdin.close()
                process.wait(10)
            except (OSError, subprocess.TimeoutExpired):
                process.kill()
                process.wait(10)
            if process.stdout is not None:
                process.stdout.close()
        if self._server is not None:
            self._server.stop()
            self._server = None


class Client:
    """Asks the server as one tab of the extension does: a new connection for each
    request (``Connection: close``), or one kept connection (``new_connection=False``; it is
    opened again when the server closed it)."""

    _names = itertools.count(1)

    def __init__(self, server: Server, new_connection: bool = True, timeout: float = 60) -> None:
        self._server = server
        self._new_connection = new_connection
        self._timeout = timeout
        self._connection: http.client.HTTPConnection | None = None
        self.name = f"bench-{next(self._names)}"
        self._chart_number = 0
        self.requests = 0  # answered so far
        self.connections = 0  # opened so far

    def get(self, name: str, **query: Any) -> tuple[float, bytes]:
        """Seconds and the answer of ``/api/<name>``. ``RequestFailed`` when there is none."""
        if name == "chart":
            # The server answers 409 to a chart number that is not newer for the same client.
            self._chart_number += 1
            query.setdefault("client", self.name)
            query.setdefault("seq", self._chart_number)
        query["token"] = self._server.token
        target = f"/api/{name}?{urlencode(query)}"
        begin = time.perf_counter()
        connection = self._connection
        if connection is None or self._new_connection:
            connection = http.client.HTTPConnection("127.0.0.1", self._server.port, timeout=self._timeout)
            self.connections += 1
        try:
            connection.request("GET", target, headers={"Connection": "close"} if self._new_connection else {})
            answer = connection.getresponse()
            body = answer.read()
        except (OSError, http.client.HTTPException) as exc:
            connection.close()
            self._connection = None
            raise RequestFailed(f"{name}: {type(exc).__name__}: {exc}") from None
        seconds = time.perf_counter() - begin
        self.requests += 1
        if self._new_connection or answer.getheader("Connection", "").lower() == "close":
            connection.close()
            self._connection = None
        else:
            self._connection = connection
        if answer.status != 200:
            raise RequestFailed(f"{name}: {answer.status} {body[:200]!r}")
        return seconds, body

    def close(self) -> None:
        if self._connection is not None:
            self._connection.close()
            self._connection = None


class Bench:
    """A data folder (temporary by default), the server on its recordings, and the
    recordings made in it. Everything stops at the end of the ``with`` block."""

    def __init__(self, directory: Path | None = None, separate_process: bool = True) -> None:
        self._temporary = tempfile.mkdtemp(prefix="sirr-bench-") if directory is None else None
        self.root = Path(self._temporary) if self._temporary else directory  # type: ignore[assignment]
        self.recordings = self.root / "recordings"
        self.recordings.mkdir(parents=True, exist_ok=True)
        self._recordings: list[Recording] = []
        self._separate_process = separate_process
        self.server: Server | None = None

    def __enter__(self) -> Bench:
        try:
            self.server = Server(self.recordings, self._separate_process)
        except BaseException:
            self.close()
            raise
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()

    def recording(self, name: str, samples: int = 8, warnings: bool = False, **limits: int) -> Recording:
        recording = Recording(self.root, name, samples, warnings, **limits)
        self._recordings.append(recording)
        return recording

    def client(self, new_connection: bool = True) -> Client:
        assert self.server is not None
        return Client(self.server, new_connection)

    def close(self) -> None:
        failure: BaseException | None = None
        try:
            while self._recordings:
                try:
                    self._recordings.pop().stop()
                except BaseException as exc:  # stop the others and the server first
                    failure = failure or exc
            if failure is not None:
                raise failure
        finally:
            if self.server is not None:
                self.server.stop()
                self.server = None
            if self._temporary:
                shutil.rmtree(self._temporary, ignore_errors=True)


# Measurements ----------------------------------------------------------------------------


@dataclass
class Timing:
    """The times of one request over several rounds and the size of its last answer."""

    name: str
    seconds: list[float] = field(default_factory=list)
    size: int = 0

    @property
    def median_ms(self) -> float:
        return statistics.median(self.seconds) * 1000

    @property
    def max_ms(self) -> float:
        return max(self.seconds) * 1000


def request_query(name: str, count: int) -> dict[str, Any]:
    """The query of a request of a live tab when the session has ``count`` messages."""
    last = max(0, count - 1)
    if name == "index":
        return {"from": max(0, count - INDEX_BACK)}
    if name == "rows":
        return {"from": last // ROWS_BLOCK * ROWS_BLOCK, "to": count}
    if name == "message":
        return {"n": last}
    if name == "chart":
        return {"field": CHART_FIELD}
    if name == "changes":
        return {"group": "1"}
    if name == "value-matches":
        return {"field": VALUE_FIELD, "value": VALUE_TEXT, "last": "1"}
    return {}


def measure_requests(client: Client, recording: Recording, requests: Sequence[str] = REQUESTS,
                     rounds: int = 8, rate: float = RATE, pause: float = LOOK_PERIOD) -> dict[str, Timing]:
    """Time each request ``rounds`` times while ``rate`` messages a second are written.
    A round asks ``session`` for the count, then each request. The first round only warms
    up (the server's caches of the session) and is not counted."""
    timings = {name: Timing(name) for name in requests}
    with recording.feeding(rate):
        for round_number in range(rounds + 1):
            seconds, body = client.get("session", path=recording.path)
            count = int(json.loads(body)["count"])
            for name in requests:
                if name == "session":
                    took, answer = seconds, body
                else:
                    took, answer = client.get(name, path=recording.path, **request_query(name, count))
                if round_number:
                    timings[name].seconds.append(took)
                    timings[name].size = len(answer)
            time.sleep(pause)
    return timings


@dataclass
class TabsResult:
    tabs: int
    seconds: float
    looks: list[float]
    failures: int
    errors: list[str]
    requests: int = 0
    connections: int = 0
    cpu: float | None = None  # processor seconds of the server process meanwhile

    @property
    def looks_per_tab(self) -> float:
        """Looks a second of each tab (the target is 12.5)."""
        return len(self.looks) / self.seconds / self.tabs

    @property
    def requests_per_second(self) -> float:
        return self.requests / self.seconds

    @property
    def cpu_percent(self) -> float | None:
        """The server process's processor time as a share of one core."""
        return None if self.cpu is None else 100 * self.cpu / self.seconds

    @property
    def median_ms(self) -> float:
        return statistics.median(self.looks) * 1000 if self.looks else float("nan")

    @property
    def p95_ms(self) -> float:
        if not self.looks:
            return float("nan")
        ordered = sorted(self.looks)
        return ordered[min(len(ordered) - 1, int(len(ordered) * 0.95))] * 1000


LOOKS = ("live", "separate")
TAIL_ROWS = 40  # the rows of the new messages a following tab asks for (about a screen)


class LiveTab:
    """What one live tab has: its count and first data file, as the session tab
    keeps them; ``look`` asks /api/live as the session tab does when it follows."""

    def __init__(self, client: Client, path: str) -> None:
        self.client, self.path = client, path
        self.count = 0
        self.first: int | None = None
        self.drops = 0  # the drop events and data file ranges the tab has
        self.parts = 0
        self.index_bytes = 0  # all index bytes read so far

    def look(self) -> dict[str, Any]:
        while True:
            asked = {"path": self.path, "from": self.count, "first": self.first, "rows": {"tail": TAIL_ROWS},
                     "message": "last", "drops": self.drops, "parts": self.parts}
            body = self.client.get("live", looks=json.dumps([asked]))[1]
            text, _, rest = body.partition(b"\n")
            answer = json.loads(text)["looks"][0]
            if "error" in answer:
                raise RequestFailed(f"live: {answer['error']}")
            self.index_bytes += len(rest)
            self.count, self.first = int(answer["to"]), answer["first"]
            session = answer.get("session", {})
            self.drops = int(session.get("dropCount", len(session.get("drops", []))))
            self.parts = int(session.get("partsFrom", 0)) + len(session.get("parts", []))
            if not answer["more"]:
                return answer


def measure_tabs(bench: Bench, recording: Recording, tabs: int, seconds: float = 6, rate: float = RATE,
                 period: float = LOOK_PERIOD, new_connection: bool = False, look: str = "live") -> TabsResult:
    """``tabs`` threads, each a live tab: a look every ``period`` from the start of the one
    before. ``look``: "live", one /api/live request; "separate", the requests
    session, index, rows and message (before it). A failed request ends the look; it is
    counted and the tab goes on after a short wait."""
    looks: list[float] = []
    errors: list[str] = []
    lock = threading.Lock()
    stop = threading.Event()
    clients: list[Client] = []

    def tab() -> None:
        client = bench.client(new_connection)
        with lock:
            clients.append(client)
        live = LiveTab(client, recording.path)
        try:
            while not stop.is_set():
                begin = time.perf_counter()
                try:
                    if look == "live":
                        live.look()
                    else:
                        count = int(json.loads(client.get("session", path=recording.path)[1])["count"])
                        for name in LOOK[1:]:
                            client.get(name, path=recording.path, **request_query(name, count))
                except (RequestFailed, ValueError, KeyError) as exc:
                    with lock:
                        errors.append(str(exc))
                    stop.wait(0.2)
                    continue
                took = time.perf_counter() - begin
                if stop.is_set():
                    break  # a look that ends after the time is not counted
                with lock:
                    looks.append(took)
                stop.wait(max(0.0, period - took))
        finally:
            client.close()

    assert bench.server is not None
    with recording.feeding(rate):
        threads = [threading.Thread(target=tab, name=f"tab {n}", daemon=True) for n in range(tabs)]
        cpu = bench.server.cpu_seconds()
        begin = time.perf_counter()
        for thread in threads:
            thread.start()
        stop.wait(seconds)
        stop.set()
        elapsed = time.perf_counter() - begin
        for thread in threads:
            thread.join()
        after = bench.server.cpu_seconds()
    return TabsResult(tabs, elapsed, looks, len(errors), errors[:5], sum(c.requests for c in clients),
                      sum(c.connections for c in clients), None if cpu is None or after is None else after - cpu)


REMOVAL_REQUESTS = ("live", "fields", "chart", "changes")
REMOVAL_RATE = 500.0  # messages a second while a session at its disk limit is timed
REMOVAL_SECONDS = 2.0  # a data file is full (and the oldest removed) about this often
PANEL_PERIOD = 0.5  # the Field panel, What changes and the fields are asked this often


@dataclass
class RemovalResult:
    """``measure_removal``: the times of the requests in rounds without a removal (before)
    and in the first round after each removal (after), and the index bytes a following tab
    read in the look that saw each removal."""

    left: int  # messages left at the limit (about)
    files: int  # data files left
    removals: int
    before: dict[str, list[float]]
    after: dict[str, list[float]]
    index_bytes: list[int]

    def median_ms(self, which: str, name: str) -> float:
        values = (self.before if which == "before" else self.after)[name]
        return statistics.median(values) * 1000 if values else float("nan")

    def max_ms(self, which: str, name: str) -> float:
        values = (self.before if which == "before" else self.after)[name]
        return max(values) * 1000 if values else float("nan")


def _group_bytes(bench: Bench, samples: int = 8) -> tuple[float, float, int]:
    """(bytes of a data file, bytes of all files of its group, for each message; the other
    files of a session) for the messages of the benchmark, from a small session."""
    folder = bench.root / "calibrate"
    recording = Recording(folder, "calibrate@5000", samples)
    try:
        recording.fill(2000)
        directory = recording.directory
    finally:
        recording.stop()
    raw = sum(path.stat().st_size for path in directory.glob("*.raw"))
    group = sum(path.stat().st_size for path in directory.iterdir() if path.is_file() and path.name[:4].isdigit())
    other = sum(path.stat().st_size for path in directory.rglob("*") if path.is_file()) - group
    shutil.rmtree(folder, ignore_errors=True)
    return raw / 2000, group / 2000, other


def measure_removal(bench: Bench, left: int, rate: float = REMOVAL_RATE, removals: int = 6,
                    period_seconds: float = REMOVAL_SECONDS, name: str = "removal@5010") -> RemovalResult:
    """A session at its disk limit with about ``left`` messages left, its data files full about
    every ``period_seconds`` at ``rate`` messages a second (the writer's own limits, as
    ``max_file_size_mb`` and ``max_total_size_mb``). While it is written, a following tab looks
    every 80 ms (/api/live) and the Field panel asks a chart, What changes and the fields every
    0.5 s, until ``removals`` removals were seen. A request of the panel is "after" when the first
    data file (from /api/session just before it) is not the one of its last request; one between
    two /api/session that see different first data files is not counted (removed meanwhile)."""
    raw, group, other = _group_bytes(bench)
    per_file = max(50, int(rate * period_seconds))
    files = max(1, round(left / per_file))
    max_file = int(raw * per_file)
    # The writer keeps room for the open data file: the files left are about ``files`` full ones.
    max_total = max_file + int(group * per_file * files) + other + 4096
    recording = bench.recording(name, max_file_bytes=max_file, max_total_bytes=max_total)
    client, panel = bench.client(new_connection=False), bench.client(new_connection=False)
    before: dict[str, list[float]] = {name: [] for name in REMOVAL_REQUESTS}
    after: dict[str, list[float]] = {name: [] for name in REMOVAL_REQUESTS}
    index_bytes: list[int] = []
    try:
        recording.fill(per_file * (files + 3), removed=True)
        tab = LiveTab(client, recording.path)
        tab.look()  # the whole index once, as a tab that opens
        for request in ("fields", "chart", "changes"):  # the first counts, from the files
            panel.get(request, path=recording.path, **request_query(request, tab.count))
        seen = 0
        asked_first = dict.fromkeys(("fields", "chart", "changes"), tab.first)
        panel_at = 0.0

        def first_now() -> Any:
            return json.loads(panel.get("session", path=recording.path)[1])["first"]

        deadline = time.monotonic() + removals * period_seconds * 6 + 120
        with recording.feeding(rate):
            while seen < removals and time.monotonic() < deadline:
                begin, first, read = time.perf_counter(), tab.first, tab.index_bytes
                tab.look()
                took = time.perf_counter() - begin
                if tab.first != first:
                    seen += 1
                    after["live"].append(took)
                    index_bytes.append(tab.index_bytes - read)
                else:
                    before["live"].append(took)
                if time.monotonic() - panel_at >= PANEL_PERIOD:
                    panel_at = time.monotonic()
                    # Each request between two /api/session that see the same first data file:
                    # "after" when that is not the one of its last request.
                    for request in ("fields", "chart", "changes"):
                        now = first_now()
                        seconds = panel.get(request, path=recording.path, **request_query(request, tab.count))[0]
                        if first_now() != now:
                            continue  # removed in the middle: not counted
                        (after if now != asked_first[request] else before)[request].append(seconds)
                        asked_first[request] = now
                time.sleep(max(0.0, LOOK_PERIOD - (time.perf_counter() - begin)))
    finally:
        client.close()
        panel.close()
        recording.stop()
    return RemovalResult(left, files, seen, before, after, index_bytes)


def print_removal(results: Sequence[RemovalResult]) -> None:
    for result in results:
        print(f"\n== a session at its disk limit: about {result.left:,} messages left in {result.files} data files, "
              f"{result.removals} removals ({REMOVAL_RATE:g} messages/s) ==")
        print(f"  {'request':<10} {'before ms':>10} {'after ms':>10} {'worst after':>12} {'asked before/after':>19}")
        for request in REMOVAL_REQUESTS:
            counts = f"{len(result.before[request])}/{len(result.after[request])}"
            print(f"  {request:<10} {result.median_ms('before', request):>10.1f} {result.median_ms('after', request):>10.1f} "
                  f"{result.max_ms('after', request):>12.1f} {counts:>19}")
        if result.index_bytes:
            median = statistics.median(result.index_bytes)
            print(f"  index read by a following tab at a removal: median {median / 1024:.1f} KB "
                  f"({median / 13:,.0f} messages), worst {max(result.index_bytes) / 1024:.1f} KB")


def make_sessions(bench: Bench, name: str, count: int) -> None:
    """Sessions of one message each in the run folder ``name`` until it holds ``count``."""
    folder = bench.recordings / name
    start = datetime(2026, 11, 1, 12, 0, tzinfo=timezone.utc)
    result = message_results(count=1)[0]
    def sessions() -> int:
        return sum(1 for path in folder.iterdir() if path.is_dir()) if folder.exists() else 0

    while (have := sessions()) < count:
        moment = start + timedelta(seconds=have)
        writer = SessionWriter(folder, MAX_FILE_BYTES, 16, parser_module=Path(DEMO_PARSER_PATH),
                               clock=lambda moment=moment: moment)
        writer.start()
        writer.submit(result)
        if not writer.stop(timeout=30):
            raise RuntimeError("the writer did not stop")


def measure_folder(bench: Bench, counts: Sequence[int] = (20, 120), repeats: int = 3,
                   new_connection: bool = True) -> list[tuple[int, float, float]]:
    """For each count of sessions in one run folder: the median ms of ``/api/list`` of
    that folder and of the root."""
    client = bench.client(new_connection)
    out = []
    try:
        for count in counts:
            make_sessions(bench, "many@5009", count)
            folder = [client.get("list", path="many@5009")[0] for _ in range(repeats)]
            root = [client.get("list", path="")[0] for _ in range(repeats)]
            out.append((count, statistics.median(folder) * 1000, statistics.median(root) * 1000))
    finally:
        client.close()
    return out


# Tables ----------------------------------------------------------------------------------


def print_timings(title: str, timings: dict[str, Timing]) -> None:
    print(f"\n== {title} ==")
    print(f"  {'request':<13} {'median ms':>10} {'max ms':>10} {'answer KB':>11}")
    for timing in timings.values():
        print(f"  {timing.name:<13} {timing.median_ms:>10.1f} {timing.max_ms:>10.1f} {timing.size / 1024:>11.1f}")


def print_tabs(title: str, results: Sequence[TabsResult]) -> None:
    print(f"\n== {title} ==")
    print(f"  {'tabs':>4} {'looks/s each':>13} {'median ms':>10} {'p95 ms':>8} {'failed':>7} {'requests/s':>11} "
          f"{'connections':>12} {'server CPU':>11}   (target {TARGET_LOOKS:.1f} looks/s)")
    for result in results:
        cpu = "" if result.cpu_percent is None else f"{result.cpu_percent:.0f} %"
        print(f"  {result.tabs:>4} {result.looks_per_tab:>13.1f} {result.median_ms:>10.1f} "
              f"{result.p95_ms:>8.1f} {result.failures:>7} {result.requests_per_second:>11.0f} "
              f"{result.connections:>12} {cpu:>11}")
        for error in result.errors:
            print(f"       {error}")


# Parts -----------------------------------------------------------------------------------


@dataclass
class Sizes:
    lengths: list[int]
    warning_lengths: list[int]
    samples: list[int]
    size_messages: int
    tabs: list[int]
    tab_lengths: list[int]
    tab_seconds: float
    sessions: list[int]
    rounds: int
    rate: float
    removal_lefts: list[int] = field(default_factory=lambda: [40_000, 200_000])
    removals: int = 6
    removal_period: float = 4.0  # seconds: a data file is full this often


DEFAULT = Sizes(lengths=[20_000, 100_000, 300_000], warning_lengths=[100_000], samples=[8, 60, 200],
                size_messages=3000, tabs=[1, 3, 9], tab_lengths=[5000, 100_000], tab_seconds=6,
                sessions=[20, 120], rounds=8, rate=RATE)
QUICK = Sizes(lengths=[2000, 10_000], warning_lengths=[2000, 10_000], samples=[8, 60], size_messages=1000,
              tabs=[1, 3], tab_lengths=[2000], tab_seconds=2, sessions=[5, 20], rounds=4, rate=RATE,
              removal_lefts=[2000, 40_000], removals=4, removal_period=2.0)


def part_length(bench: Bench, sizes: Sizes, mode: Mode, warnings: bool = False) -> None:
    lengths = sizes.warning_lengths if warnings else sizes.lengths
    name = "warn@5006" if warnings else "demo@5005"
    recording = bench.recording(name, warnings=warnings)
    client = bench.client(mode.new_connection("length"))
    try:
        for count in lengths:
            recording.fill(count)
            timings = measure_requests(client, recording, rounds=sizes.rounds, rate=sizes.rate)
            what = "each message breaks a rule (8 warnings)" if warnings else "no warnings"
            print_timings(f"{count:,} messages, {what}", timings)
    finally:
        client.close()
        recording.stop()


def part_size(bench: Bench, sizes: Sizes, mode: Mode) -> None:
    client = bench.client(mode.new_connection("size"))
    try:
        for samples in sizes.samples:
            recording = bench.recording(f"size{samples}@5007", samples=samples)
            try:
                recording.fill(sizes.size_messages)
                timings = measure_requests(client, recording, rounds=max(3, sizes.rounds // 2), rate=sizes.rate)
            finally:
                recording.stop()
            print_timings(f"{sizes.size_messages:,} messages of {samples} samples "
                          f"({payload_size(samples)} bytes)", timings)
    finally:
        client.close()


def part_tabs(bench: Bench, sizes: Sizes, mode: Mode) -> None:
    for count in sizes.tab_lengths:
        recording = bench.recording(f"tabs{count}@5008")
        try:
            recording.fill(count)
            results = [measure_tabs(bench, recording, tabs, sizes.tab_seconds, sizes.rate,
                                    new_connection=mode.new_connection("tabs"), look=mode.look) for tabs in sizes.tabs]
        finally:
            recording.stop()
        how = "one /api/live request" if mode.look == "live" else "session, index, rows, message"
        print_tabs(f"live tabs together, a session of {count:,} messages ({how} for each look)", results)


def part_removal(bench: Bench, sizes: Sizes, mode: Mode) -> None:
    results = []
    for k, left in enumerate(sizes.removal_lefts):
        results.append(measure_removal(bench, left, removals=sizes.removals, period_seconds=sizes.removal_period,
                                       name=f"removal{k}@5010"))
        print_removal(results[-1:])


def part_folder(bench: Bench, sizes: Sizes, mode: Mode) -> None:
    print("\n== sessions in one run folder ==")
    print(f"  {'sessions':>8} {'list(folder) ms':>16} {'list(root) ms':>14}")
    for count, folder, root in measure_folder(bench, sizes.sessions, new_connection=mode.new_connection("folder")):
        print(f"  {count:>8} {folder:>16.1f} {root:>14.1f}")


@dataclass
class Mode:
    """How the requests are asked: ``connections`` "new" or "kept" (None: kept for the tabs,
    new for the others); ``look`` of the tabs part."""

    connections: str | None = None
    look: str = "live"

    def new_connection(self, part: str) -> bool:
        if self.connections is None:
            return part != "tabs"
        return self.connections == "new"


PARTS: dict[str, Callable[[Bench, Sizes, Mode], None]] = {
    "length": part_length,
    "warnings": lambda bench, sizes, mode: part_length(bench, sizes, mode, warnings=True),
    "size": part_size,
    "tabs": part_tabs,
    "folder": part_folder,
    "removal": part_removal,
}


def _numbers(text: str) -> list[int]:
    try:
        return [int(word.replace("_", "")) for word in text.split(",") if word.strip()]
    except ValueError:
        raise argparse.ArgumentTypeError(f"not a list of numbers: {text}") from None


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Measure the live tab's requests while a session is recorded.")
    parser.add_argument("--part", choices=[*PARTS, "all"], default="all", help="the axis to measure")
    parser.add_argument("--quick", action="store_true", help="small sizes (ends in well under a minute)")
    parser.add_argument("--lengths", type=_numbers, help="session lengths of the length part")
    parser.add_argument("--warning-lengths", type=_numbers, help="session lengths of the warnings part")
    parser.add_argument("--samples", type=_numbers, help="samples per message of the size part")
    parser.add_argument("--size-messages", type=int, help="session length of the size part")
    parser.add_argument("--tabs", type=_numbers, help="numbers of live tabs of the tabs part")
    parser.add_argument("--tab-lengths", type=_numbers, help="session lengths of the tabs part")
    parser.add_argument("--tab-seconds", type=float, help="seconds for each number of tabs")
    parser.add_argument("--sessions", type=_numbers, help="session counts of the folder part")
    parser.add_argument("--removal-lefts", type=_numbers,
                        help="messages left at the disk limit of the removal part (about)")
    parser.add_argument("--removals", type=int, help="removals to see for each size of the removal part")
    parser.add_argument("--rounds", type=int, help="timed rounds of each request")
    parser.add_argument("--rate", type=float, help="messages a second written while timing")
    parser.add_argument("--connections", choices=["new", "kept"],
                        help="a new connection for each request, or one kept for each tab "
                             "(default: kept for the tabs part, new for the others)")
    parser.add_argument("--kept-connection", action="store_true", help="the same as --connections kept")
    parser.add_argument("--look", choices=LOOKS, default="live",
                        help="the tabs part: one /api/live request for each look (default), or the "
                             "separate requests")
    parser.add_argument("--same-process", action="store_true",
                        help="serve on a thread of this process (default: a separate process)")
    parser.add_argument("--directory", type=Path,
                        help="the data folder to record in (default: a temporary one, removed at the end)")
    args = parser.parse_args(argv)

    sizes = dataclasses.replace(QUICK if args.quick else DEFAULT)
    for key in ("lengths", "warning_lengths", "samples", "size_messages", "tabs", "tab_lengths",
                "tab_seconds", "sessions", "rounds", "rate", "removal_lefts", "removals"):
        if getattr(args, key) is not None:
            setattr(sizes, key, getattr(args, key))
    parts = list(PARTS) if args.part == "all" else [args.part]
    mode = Mode("kept" if args.kept_connection else args.connections, args.look)
    connections = {"new": "a new connection for each request", "kept": "kept connections",
                   None: "kept connections for the tabs, a new one for each other request"}[mode.connections]
    print(f"Parts: {', '.join(parts)}; {sizes.rate:g} messages/s written while timing; {connections}; "
          f"tabs look with {'/api/live' if mode.look == 'live' else 'separate requests'}; "
          f"server in {'this process' if args.same_process else 'a separate process'}", flush=True)
    for part in parts:
        directory = args.directory / part if args.directory is not None else None
        if directory is not None and directory.exists():
            raise SystemExit(f"{directory} exists: give a new --directory")
        begin = time.perf_counter()
        with Bench(directory, separate_process=not args.same_process) as bench:
            PARTS[part](bench, sizes, mode)
        print(f"  ({part}: {time.perf_counter() - begin:.1f} s)", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
