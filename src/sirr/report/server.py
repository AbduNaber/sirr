"""``sirr report``: the viewer and the answers it needs, served on 127.0.0.1 only.

The server serves one recording directory (or one folder in it). Every request
must carry the run's random token; without it the answer is 403, so other users
of the same computer cannot read the recordings. Nothing listens on another
address than 127.0.0.1.
"""

from __future__ import annotations

import json
import secrets
import select
import socket
import threading
import time
from collections import OrderedDict
from collections.abc import Callable
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, quote, urlparse

from sirr.recording import RecordUnavailable, SessionReader
from sirr.recording.session import EVENTS_FILE
from sirr.report import control, events, looks, queries, ranges
from sirr.report.live import CannotCount, LiveSession, LiveSessionGone
from sirr.viewer import packaged_viewer

HOST = "127.0.0.1"
# Charts of ended sessions kept in memory; one chart of a large structure is a few hundred KB.
CHART_CACHE = 16
# Sessions recorded now that are followed (sirr.report.live, D-37): the latest used are
# kept; one that was not asked about for LIVE_IDLE_SECONDS is dropped. Whether a session
# is still recorded (``queries.is_running``) is looked at again after LIVE_RECHECK_SECONDS;
# an end in its session.json is seen at once.
LIVE_SESSIONS = 8
LIVE_IDLE_SECONDS = 60.0
LIVE_RECHECK_SECONDS = 1.0
_NOT_LIVE = object()
# Connections: HTTP/1.1, a connection stays open for more requests. One that
# has no request for KEEP_ALIVE_SECONDS is closed, so that its thread ends. At most
# KEPT_CONNECTIONS stay open at a time (one thread each); a connection over it gets one
# answer and is closed, as before. QUEUE_SIZE: connections that wait to be accepted.
KEEP_ALIVE_SECONDS = 15
KEPT_CONNECTIONS = 64
# A connection that waits for its next request looks this often whether the server stops:
# on Windows, shutting a socket down from another thread does not wake a thread that waits
# on it, so ``stop`` cannot end such a wait itself.
STOP_CHECK_SECONDS = 0.2
QUEUE_SIZE = 128


class _Server(ThreadingHTTPServer):
    request_queue_size = QUEUE_SIZE
    daemon_threads = True


class ReportServer:
    """Serves ``root`` until ``stop``; ``url(folder)`` opens the viewer at a folder in it."""

    def __init__(self, root: Path, port: int = 0) -> None:
        self.root = root.resolve()
        self.token = secrets.token_urlsafe(24)
        self._paths: dict[Path, queries.SessionPaths] = {}
        self._lock = threading.Lock()
        # The latest chart request number of each viewer (page): an older chart still being
        # computed stops. The numbers come from the viewer, so that requests that overtake
        # each other on the way stop only older ones.
        self._chart_requests: dict[str, int] = {}
        # Charts of sessions that ended: they never change. Newest last, at most CHART_CACHE.
        self._charts: OrderedDict[tuple[Path, str, int], Any] = OrderedDict()
        self._live_lock = threading.Lock()  # only for the dictionary: a LiveSession has its own
        self._live: OrderedDict[Path, LiveSession] = OrderedDict()
        # The list rows of the sessions that ended, read once (queries.SessionRows).
        self.session_rows = queries.SessionRows()
        # The position parsers of the protocols, for /api/field-ranges.
        self.position_parsers = ranges.PositionParsers(self.root)
        handler = type("Handler", (_Handler,), {"report": self})
        self._connections_lock = threading.Lock()
        self._connections: set[socket.socket] = set()  # open now; closed by ``stop``
        self.connections_opened = 0  # all connections so far (for tests)
        self._server = _Server((HOST, port), handler)
        self._thread: threading.Thread | None = None
        self._serving = False
        self.stopped = threading.Event()  # set by ``stop``: kept connections end

    @property
    def port(self) -> int:
        return int(self._server.server_address[1])

    def url(self, folder: Path | None = None) -> str:
        relative = ""
        if folder is not None:
            relative = folder.resolve().relative_to(self.root).as_posix()
            relative = "" if relative == "." else relative
        address = f"http://{HOST}:{self.port}/?token={self.token}"
        return address + (f"&open={quote(relative)}" if relative else "")

    def start(self) -> None:
        """Serve on a background thread."""
        self._serving = True
        self._thread = threading.Thread(target=self._server.serve_forever, name="report-server",
                                        daemon=True)
        self._thread.start()

    def serve_forever(self) -> None:
        """Serve until ``stop`` from another thread, or until interrupted (Ctrl+C)."""
        self._serving = True
        try:
            self._server.serve_forever()
        finally:
            self._serving = False

    def stop(self) -> None:
        self.stopped.set()
        if self._thread is not None:
            self._server.shutdown()  # waits for the serving loop, which runs on that thread
            self._thread = None
        self._serving = False
        self._server.server_close()
        with self._connections_lock:
            kept = list(self._connections)
        for connection in kept:  # ends a read at once on POSIX; a wait for a request sees ``stopped``
            try:
                connection.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass

    def opened(self, connection: socket.socket) -> bool:
        """A new connection; whether it may stay open for more requests (KEPT_CONNECTIONS)."""
        with self._connections_lock:
            self.connections_opened += 1
            self._connections.add(connection)
            return len(self._connections) <= KEPT_CONNECTIONS

    def closed(self, connection: socket.socket) -> None:
        with self._connections_lock:
            self._connections.discard(connection)

    def shutdown(self) -> None:
        """End ``serve_forever`` from another thread (``--serve``: the program that started us closed our stdin)."""
        threading.Thread(target=self._server.shutdown, name="report-shutdown", daemon=True).start()

    def folder(self, relative: str) -> Path:
        """A folder below the root; ``QueryError`` for anything outside it."""
        path = (self.root / relative).resolve()
        if path != self.root and self.root not in path.parents:
            raise queries.QueryError("outside the recordings")
        if not path.is_dir():
            raise queries.QueryError(f"not a folder: {relative}")
        return path

    def session_paths(self, session: Path) -> queries.SessionPaths:
        with self._lock:
            return self._paths.setdefault(session, queries.SessionPaths())

    def chart(self, session: Path, field: str, client: str, number: int, first: Any = _NOT_LIVE) -> Any:
        """A chart, counted on for a session recorded now (its LiveSession), from the cache
        when the session has ended; it stops when the same viewer asks for a newer one
        (``queries.ChartCancelled``). ``first`` (``first=`` of the request): the
        first data file of the client's numbers; the answer says the session's, and how many
        messages were removed since when the LiveSession knows it (else ``reset``)."""
        with self._lock:
            self._chart_requests[client] = max(number, self._chart_requests.get(client, number))
        cancelled = lambda: self._chart_requests.get(client, number) > number  # noqa: E731
        if first is _NOT_LIVE:
            live = self.ask_live(session, lambda live: live.chart(field, cancelled))
        else:
            live = self.ask_live(session, lambda live: live.chart(field, cancelled, first))
        if live is not _NOT_LIVE:
            return live
        return _numbered(self._chart(session, field, cancelled), first, session)

    def _chart(self, session: Path, field: str, cancelled: Callable[[], bool] = lambda: False) -> Any:
        """``queries.chart`` of a session that is not followed by a LiveSession; kept when it has ended."""
        reader = SessionReader(session)
        key = (session, field, len(reader))
        with self._lock:
            if key in self._charts:
                self._charts.move_to_end(key)
                return self._charts[key]
        result = queries.chart(reader, self.session_paths(session), field, cancelled=cancelled)
        if reader.ended:
            with self._lock:
                self._charts[key] = result
                while len(self._charts) > CHART_CACHE:
                    self._charts.popitem(last=False)
        return result

    def chart_changes(self, session: Path, field: str, begin: int | None, end: int | None,
                      latest: bool, numbers: bool, first: Any = _NOT_LIVE) -> Any:
        """``/api/chart-changes``: a page of a chart's changes (``queries.chart_changes``)."""
        if first is _NOT_LIVE:
            live = self.ask_live(session, lambda live: live.chart_changes(field, begin, end, latest, numbers))
        else:
            live = self.ask_live(session, lambda live: live.chart_changes(field, begin, end, latest, numbers, first))
        if live is not _NOT_LIVE:
            return live
        answer = self._chart(session, field)
        return _numbered(queries.chart_changes(answer.pages, lambda: SessionReader(session), self.session_paths(session),
                                               begin, end, latest, numbers), first, session)

    def change_summary(self, session: Path, begin: int | None, end: int | None, group: bool) -> Any:
        """``queries.change_summary``, kept like charts when the session has ended."""
        reader = SessionReader(session)
        key = (session, f"changes {begin} {end} {group}", len(reader))
        with self._lock:
            if key in self._charts:
                self._charts.move_to_end(key)
                return self._charts[key]
        result = queries.change_summary(reader, begin, end, group)
        if reader.ended:
            with self._lock:
                self._charts[key] = result
                while len(self._charts) > CHART_CACHE:
                    self._charts.popitem(last=False)
        return result

    def live(self, session: Path) -> LiveSession | None:
        """The LiveSession of a session that is recorded now; None for any other session."""
        now = time.monotonic()
        with self._live_lock:
            for path, kept in list(self._live.items()):
                if now - kept.last_used > LIVE_IDLE_SECONDS:
                    del self._live[path]
            live = self._live.get(session)
            if live is not None and now - live.checked < LIVE_RECHECK_SECONDS:
                self._live.move_to_end(session)
                return live
        running = queries.is_running(self.root, session)  # reads files: not under the lock
        with self._live_lock:
            if not running:
                self._live.pop(session, None)
                return None
            live = self._live.get(session)
            if live is None:
                live = self._live[session] = LiveSession(session)
                while len(self._live) > LIVE_SESSIONS:
                    self._live.popitem(last=False)
            self._live.move_to_end(session)
            live.checked = now
            return live

    def ask_live(self, session: Path, ask: Callable[[LiveSession], Any]) -> Any:
        """``ask`` the LiveSession of a session recorded now; ``_NOT_LIVE`` when there is none
        (the session ended or is gone meanwhile: it is answered by a ``SessionReader``)."""
        live = self.live(session)
        if live is None:
            return _NOT_LIVE
        try:
            return ask(live)
        except CannotCount:
            return _NOT_LIVE  # this request from the files; the LiveSession stays
        except LiveSessionGone:
            with self._live_lock:
                if self._live.get(session) is live:
                    del self._live[session]
            return _NOT_LIVE

    def field_ranges(self, session: Path, number: int) -> dict[str, Any]:
        """``/api/field-ranges``: the fields' ranges of one message."""
        answer = lambda reader: ranges.field_ranges_answer(reader, number, self.position_parsers)  # noqa: E731
        found = self.ask_live(session, lambda live: live.ask_message(number, answer))
        return answer(SessionReader(session)) if found is _NOT_LIVE else found

    def live_answer(self, asked: list[looks.Look]) -> bytes:
        """``/api/live`` (``sirr.report.looks``): each look from the LiveSession of a session
        recorded now, or from one ``SessionReader``; the index of all looks within INDEX_LIMIT."""
        budget = looks.INDEX_LIMIT
        answers = []
        for look in asked:
            try:
                folder = self.folder(look.path)
                answer = self.ask_live(folder, lambda live: live.look(look, self.root, budget))  # noqa: B023
                if answer is _NOT_LIVE:
                    answer = self._look(folder, look, budget)
            except queries.QueryError as exc:
                answer = ({"path": look.path, **looks.failed(exc, 404)}, b"")
            except RecordUnavailable as exc:
                answer = ({"path": look.path, **looks.failed(exc, 410)}, b"")
            budget -= len(answer[1]) // 13
            answers.append(answer)
        return looks.encode(answers)

    def _look(self, folder: Path, look: looks.Look, budget: int) -> tuple[dict[str, Any], bytes]:
        """A look at a session that is not recorded now, from one ``SessionReader`` (with the
        caches of the server)."""
        reader = SessionReader(folder)
        return looks.from_reader(reader, look, self.root, budget, self.change_file(folder, reader),
                                 lambda query: self.rule_hits(folder, reader, query),
                                 lambda query: self.value_matches(folder, query, reader))

    def rule_hits(self, session: Path, reader: SessionReader, query: dict[str, str]) -> dict[str, Any]:
        """``/api/rule-hits`` of a session that is not recorded now; its hits are kept like
        charts when it has ended. (A session recorded now is counted on by its LiveSession.)"""
        key = (session, "rule-hits", len(reader))
        with self._lock:
            hits = self._charts.get(key)
            if hits is not None:
                self._charts.move_to_end(key)
        if hits is None:
            hits = queries.count_rule_hits(reader)
            if reader.ended:
                with self._lock:
                    self._charts[key] = hits
                    while len(self._charts) > CHART_CACHE:
                        self._charts.popitem(last=False)
        return queries.rule_hits(reader, query, hits)

    def value_matches(self, session: Path, query: dict[str, str], reader: SessionReader | None = None) -> dict[str, Any]:
        """``/api/value-matches``: a page of the messages in which a field has a
        value. A session recorded now is counted on by its LiveSession; for any other the
        matches are counted once from the change files and kept like charts when it has ended."""
        path, value = queries.value_choice(query)
        if reader is None:
            live = self.ask_live(session, lambda live: live.value_matches(path, value, query))
            if live is not _NOT_LIVE:
                return live
            reader = SessionReader(session)
        text = json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
        key = (session, f"value {path} = {text}", len(reader))
        with self._lock:
            counter = self._charts.get(key)
            if counter is not None:
                self._charts.move_to_end(key)
        if counter is None:
            counter = queries.count_values(reader, path, value)
            if reader.ended:
                with self._lock:
                    self._charts[key] = counter
                    while len(self._charts) > CHART_CACHE:
                        self._charts.popitem(last=False)
        return queries.value_page(counter, query)

    def events(self, session: Path, query: dict[str, str]) -> dict[str, Any]:
        """``/api/events`` (a window, ``events.window``): the events
        of Go to around ``at=`` (default: the end), ``before=`` and ``after=`` of them (default
        EVENTS_WINDOW each). A session recorded now is asked of its LiveSession (its indexed
        messages; the gap is the run's NO DATA timeout); for any other the window is read from
        the files. Only the drop events of an ended session are kept, like charts."""
        asked = events.Asked.of(query)
        running = self.live(session) is not None
        gap_us = round(events.gap_of(query, events.run_timeout(self.root, session) if running else None) * 1e6)
        live = self.ask_live(session, lambda live: live.events(gap_us, asked.at, asked.before, asked.after, asked.first))
        if live is not _NOT_LIVE:
            return live
        reader = SessionReader(session)
        try:
            size = (session / EVENTS_FILE).stat().st_size
        except OSError:
            size = 0
        key = (session, "drops", size)
        with self._lock:
            drops = self._charts.get(key)
            if drops is not None:
                self._charts.move_to_end(key)
        if drops is None:
            drops = events.DropIndex.read(session)
            if reader.ended:
                with self._lock:
                    self._charts[key] = drops
                    while len(self._charts) > CHART_CACHE:
                        self._charts.popitem(last=False)
        # A session that is recorded without a LiveSession: its indexed messages only.
        end = None if reader.ended or not reader.parts else len(reader) - (
            reader.part_range(reader.parts - 1)[1] - reader.part_range(reader.parts - 1)[0]
            - reader.indexed(reader.parts - 1))
        answer = events.window(reader, events.EventFields.of(session), gap_us, asked.at, asked.before, asked.after,
                               drops, live=running, end=end)
        if asked.first is not None and asked.first != answer["first"]:
            answer["reset"] = True  # the oldest data files were removed: the client reads again
        return answer

    def change_file(self, session: Path, reader: SessionReader) -> Any:
        """The change files of a session's data files for ``/api/rows`` of a session that is
        not recorded now, kept while the part's message count stays the same. (A session
        recorded now keeps its own, in its LiveSession.)"""
        def get(part: int) -> Any:
            start, stop = reader.part_range(part)
            key = (session, f"rows part {part}", stop - start)
            with self._lock:
                if key in self._charts:
                    self._charts.move_to_end(key)
                    return self._charts[key]
            found = reader.changes(part)
            with self._lock:
                self._charts[key] = found
                while len(self._charts) > CHART_CACHE:
                    self._charts.popitem(last=False)
            return found
        return get

    def stop_charts(self, client: str, number: int) -> None:
        """The viewer closed its chart: charts it asked for before ``number`` are not needed."""
        with self._lock:
            self._chart_requests[client] = max(number, self._chart_requests.get(client, number))


class _Handler(BaseHTTPRequestHandler):
    report: ReportServer
    server_version = "sirr-report"
    protocol_version = "HTTP/1.1"  # a connection stays open for more requests

    def setup(self) -> None:
        self.timeout = KEEP_ALIVE_SECONDS
        super().setup()
        self._keep = self.report.opened(self.connection)

    def handle(self) -> None:
        self.close_connection = True
        while self._next_request():
            self.handle_one_request()
            if self.close_connection:
                break

    def _next_request(self) -> bool:
        """Wait until the next request comes; False when the server stops or after
        KEEP_ALIVE_SECONDS without one."""
        if self._read_ahead():
            return True
        end = time.monotonic() + KEEP_ALIVE_SECONDS
        while not self.report.stopped.is_set():
            left = end - time.monotonic()
            if left <= 0:
                return False
            try:
                readable, _, _ = select.select([self.connection], [], [], min(left, STOP_CHECK_SECONDS))
            except (OSError, ValueError):  # closed
                return False
            if readable:  # a request, or the client closed (the request handling sees that)
                return True
        return False

    def _read_ahead(self) -> bool:
        """Whether bytes of the next request were already read with the last one (a
        client that sends it before the answer came); the socket does not show those."""
        self.connection.settimeout(0.0)
        try:
            return bool(self.rfile.peek(1))
        except OSError:
            return True  # the request handling sees the error
        finally:
            self.connection.settimeout(KEEP_ALIVE_SECONDS)

    def finish(self) -> None:
        try:
            super().finish()
        finally:
            self.report.closed(self.connection)

    def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
        pass  # quiet: the terminal shows what matters

    def do_GET(self) -> None:  # noqa: N802
        url = urlparse(self.path)
        query = {key: values[-1] for key, values in parse_qs(url.query).items()}
        if not self._allowed(query.get("token", "")):
            return
        try:
            if url.path == "/":
                self._send(HTTPStatus.OK, packaged_viewer(), "text/html; charset=utf-8")
                return
            if not url.path.startswith("/api/"):
                raise queries.QueryError(f"unknown address {url.path}")
            name = url.path[len("/api/"):]
            if name == "index":
                folder = self.report.folder(query.get("path", ""))
                first = _number(query.get("from", "0"))
                data = self.report.ask_live(folder, lambda live: live.index(first))
                if data is _NOT_LIVE:
                    data = queries.index_bytes(SessionReader(folder), first)
                self._send(HTTPStatus.OK, data, "application/octet-stream")
                return
            if name == "live":  # One request for each look (sirr.report.looks)
                answer = self.report.live_answer(looks.parse(query.get("looks", "")))
                self._send(HTTPStatus.OK, answer, "application/octet-stream")
                return
            self._json(self._answer(name, query))
        except queries.ChartCancelled:
            self._send(HTTPStatus.CONFLICT, b"a newer chart was asked for", "text/plain; charset=utf-8")
        except control.ControlError as exc:
            self._send(HTTPStatus.BAD_REQUEST, str(exc).encode("utf-8"), "text/plain; charset=utf-8")
        except queries.QueryError as exc:
            self._send(HTTPStatus.NOT_FOUND, str(exc).encode("utf-8"), "text/plain; charset=utf-8")
        except RecordUnavailable as exc:
            self._send(HTTPStatus.GONE, str(exc).encode("utf-8"), "text/plain; charset=utf-8")
        except (BrokenPipeError, ConnectionResetError):
            pass  # the browser went away
        except Exception as exc:  # an answer must not stop the server
            self._send(HTTPStatus.INTERNAL_SERVER_ERROR, f"{type(exc).__name__}: {exc}".encode(),
                       "text/plain; charset=utf-8")

    def do_POST(self) -> None:  # noqa: N802
        """The control API (D-30): a JSON body, the token in the query or in the body."""
        url = urlparse(self.path)
        query = {key: values[-1] for key, values in parse_qs(url.query).items()}
        try:
            length = int(self.headers.get("Content-Length") or 0)
            body = json.loads(self.rfile.read(length) or b"{}") if length else {}
            if not isinstance(body, dict):
                raise ValueError("the body must be a JSON object")
        except (ValueError, UnicodeDecodeError) as exc:
            self.close_connection = True  # the body may not be read whole: no next request on it
            if not self._allowed(query.get("token", "")):
                return
            self._send(HTTPStatus.BAD_REQUEST, f"bad request body: {exc}".encode(), "text/plain; charset=utf-8")
            return
        if not self._allowed(query.get("token") or str(body.get("token", ""))):
            return
        name = url.path[len("/api/"):] if url.path.startswith("/api/") else ""
        try:
            self._json(self._act(name, body))
        except control.ControlError as exc:
            self._send(HTTPStatus.BAD_REQUEST, str(exc).encode("utf-8"), "text/plain; charset=utf-8")
        except queries.QueryError as exc:
            self._send(HTTPStatus.NOT_FOUND, str(exc).encode("utf-8"), "text/plain; charset=utf-8")
        except (BrokenPipeError, ConnectionResetError):
            pass
        except Exception as exc:  # an answer must not stop the server
            self._send(HTTPStatus.INTERNAL_SERVER_ERROR, f"{type(exc).__name__}: {exc}".encode(),
                       "text/plain; charset=utf-8")

    def _allowed(self, token: str) -> bool:
        if secrets.compare_digest(token, self.report.token):
            return True
        self._send(HTTPStatus.FORBIDDEN, b"forbidden: open the address sirr report printed",
                   "text/plain; charset=utf-8")
        return False

    def _act(self, name: str, body: dict[str, Any]) -> Any:
        """One action of the control API: the same function as the command of the same name."""
        if name == "send-stop":
            return control.stop_send(body)
        data = control.data_folder_of(self.report.root)
        if name == "outline":  # an editor's unsaved text: nothing is written or changed
            text = body.get("text")
            return _outline(data, str(body.get("path", "")), text if isinstance(text, str) else None)
        actions = {"start": control.start_run, "stop": control.stop_runs, "saved-add": control.saved_add,
                   "saved-remove": control.saved_remove, "send": control.start_send,
                   "replay": control.start_replay,  # listed by /api/sends, ended by send-stop
                   # D-32: protocols and rules files, and the send form's preview.
                   "protocol-add": control.protocol_add, "protocol-copy": control.protocol_copy,
                   "protocol-delete": control.protocol_delete, "rules-copy": control.rules_copy,
                   "send-preview": control.send_preview,
                   "session-delete": control.session_delete,
                   # The terminal's s and r for a run that listens
                   "session-save": control.session_save, "session-reset": control.session_reset}
        if name not in actions:
            raise queries.QueryError(f"unknown action {name}")
        return actions[name](data, body)

    def _answer(self, name: str, query: dict[str, str]) -> Any:
        if name == "running":
            return queries.running_status(self.report.root)
        if name == "sends":
            try:
                data = control.data_folder_of(self.report.root)
            except control.ControlError:
                data = None  # not a data folder's recordings: only the sends started here
            return {"sends": control.sends_status(data)}
        if name in ("protocols", "saved"):
            data = control.data_folder_of(self.report.root)
            return {"protocols": control.protocols_status(data)} if name == "protocols" \
                else {"saved": control.saved_status(data)}
        if name == "outline":
            return _outline(control.data_folder_of(self.report.root), query.get("path", ""), None)
        if name == "schema":
            return control.schema_fields_of(control.data_folder_of(self.report.root), query.get("protocol", ""))
        folder = self.report.folder(query.get("path", ""))
        if name == "list":
            kind = queries.classify(folder)
            # "folder": where it is on this computer, for a UI that runs a command on it (D-30).
            answer: dict[str, Any] = {"kind": kind, "name": folder.name, "folder": str(folder)}
            if kind == "root":
                answer["configs"] = queries.list_configs(folder, self.report.root)
            elif kind == "config":
                answer["sessions"] = queries.list_sessions(folder, self.report.root, self.report.session_rows)
            return answer
        if name == "together":
            return queries.together(self.report.root, folder)
        if name == "moment":
            return queries.same_moment(self.report.root, folder, _number(query.get("ts")))
        first = _first(query)  # The first data file of the client's numbers
        if name == "chart":  # counted on by a LiveSession, or kept (in ReportServer.chart)
            return self.report.chart(folder, query.get("field", ""), query.get("client", ""),
                                     _number(query.get("seq", "0")), first)
        if name == "chart-changes":
            return self.report.chart_changes(folder, query.get("field", ""), _optional(query, "from"),
                                             _optional(query, "to"), query.get("last") == "1",
                                             query.get("numbers") == "1", first)
        if name == "value-matches":
            return self.report.value_matches(folder, query)
        if name == "events":  # The events of Go to (g)
            return self.report.events(folder, query)
        if name == "field-ranges":  # The field under the mouse in the Bytes view
            return self.report.field_ranges(folder, _number(query.get("n")))
        live = self._ask_live(name, query, folder)
        if live is not _NOT_LIVE:
            return live
        reader = SessionReader(folder)
        if name == "session":
            return queries.session_summary(reader, self.report.root)
        if name == "rule-hits":
            return self.report.rule_hits(folder, reader, query)
        if name == "message":
            return queries.message(reader, _number(query.get("n")))
        if name == "rows":
            begin = _number(query.get("from", "0"))
            return queries.rows(reader, begin, _number(query.get("to", str(begin + 200))),
                                self.report.change_file(folder, reader))
        if name == "fields":
            return queries.field_list(reader, self.report.session_paths(folder))
        if name == "changes":
            return self.report.change_summary(folder, _optional(query, "from"), _optional(query, "to"),
                                              query.get("group") == "1")
        if name == "chart-stop":
            self.report.stop_charts(query.get("client", ""), _number(query.get("seq", "0")))
            return {}
        raise queries.QueryError(f"unknown request {name}")

    def _ask_live(self, name: str, query: dict[str, str], folder: Path) -> Any:
        """The requests of a look about a session recorded now, from its LiveSession."""
        ask: Callable[[LiveSession], Any]
        if name == "session":
            root = self.report.root
            ask = lambda live: live.session(root)  # noqa: E731
        elif name == "rule-hits":
            ask = lambda live: live.rule_hits(query)  # noqa: E731
        elif name == "fields":
            ask = LiveSession.fields
        elif name == "changes" and not query.get("from") and not query.get("to"):
            group = query.get("group") == "1"  # a range is read from the files
            ask = lambda live: live.changes(group)  # noqa: E731
        elif name == "message":
            number = _number(query.get("n"))
            ask = lambda live: live.message(number)  # noqa: E731
        elif name == "rows":
            begin = _number(query.get("from", "0"))
            end = _number(query.get("to", str(begin + 200)))
            ask = lambda live: live.rows(begin, end)  # noqa: E731
        else:
            return _NOT_LIVE
        return self.report.ask_live(folder, ask)

    def _json(self, value: Any) -> None:
        data = json.dumps(value, ensure_ascii=False, allow_nan=False, separators=(",", ":"))
        self._send(HTTPStatus.OK, data.encode("utf-8"), "application/json")

    def _send(self, status: HTTPStatus, body: bytes, content_type: str) -> None:
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        if self._keep and not self.close_connection:  # closed after KEEP_ALIVE_SECONDS without a request
            self.send_header("Connection", "keep-alive")
            self.send_header("Keep-Alive", f"timeout={KEEP_ALIVE_SECONDS}")
        else:
            self.send_header("Connection", "close")
            self.close_connection = True
        self.end_headers()
        self.wfile.write(body)


def _outline(data: Any, path: str, text: str | None) -> Any:
    """``/api/outline``: the outline of a protocol file (sirr.protocols.outline)."""
    from sirr.protocols.outline import OutlineError, outline_file

    if not path:
        raise control.ControlError("outline: give the path of a .hexpat, .ksy or .rules.ini file")
    try:
        return outline_file(data, Path(path), text)
    except OutlineError as exc:
        raise control.ControlError(str(exc)) from None


def _first(query: dict[str, str]) -> Any:
    """``first=`` of a request: a data file number, empty for none (None); not given: _NOT_LIVE."""
    if "first" not in query:
        return _NOT_LIVE
    return _number(query["first"]) if query["first"] not in ("", "null") else None


def _numbered(answer: Any, first: Any, session: Path) -> Any:
    """``first`` of an answer from the files (a session not followed now), and ``reset`` when the
    client's first data file is another one (how many messages were removed is not known)."""
    if first is _NOT_LIVE:
        return answer
    now = queries.first_file(SessionReader(session))
    out = {**answer, "first": now}
    if first is not None and first != now:
        out["reset"] = True
    return out


def _optional(query: dict[str, str], key: str) -> int | None:
    return _number(query[key]) if query.get(key) else None


def _number(text: str | None) -> int:
    try:
        return int(text or "")
    except ValueError:
        raise queries.QueryError(f"not a message number: {text}") from None
