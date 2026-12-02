from __future__ import annotations

import hashlib
import json
import os
import shutil
import socket
import sys
import tempfile
import time
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

import pytest
from kaitaistruct import KaitaiStruct

from sirr.core import MonitorSnapshot
from sirr.decoding import KaitaiDecoder, load_parser_class
from sirr.protocols.library import DataFolder
from sirr.run.runspec import RunSpec, build_runs

PROJECT_ROOT = Path(__file__).resolve().parent.parent
SCRIPTS_DIR = PROJECT_ROOT / "scripts"

# Development scripts (parser generator, demo message builder, test sender).
sys.path.insert(0, str(SCRIPTS_DIR))

from demo_messages import DEMO_PARSER_PATH  # noqa: E402

# An xdist worker (pytest -n auto) gets COLUMNS=80 and LINES=24 in its environment, which a
# serial run does not have; Rich would take them over a terminal's own size (the tests in a
# pseudo-terminal set 120 columns). Each worker runs as a serial run does.
if os.environ.get("PYTEST_XDIST_WORKER"):
    os.environ.pop("COLUMNS", None)
    os.environ.pop("LINES", None)


# Running the tests: the slow ones, parallel runs (pytest-xdist) -------------------------

# A parallel run (``pytest -n auto``) is scheduled here (xdist's own ``xdist_group`` mark does
# not work with pytest 9.2: it renames ``item._nodeid``, which pytest no longer reads).
#
# Groups: their tests run one after the other on one worker, so that an expensive module
# fixture is made once: one headless browser, one bench of the live performance tests, one set
# of installed protocols. The first prefix that matches counts; None: the test alone.
XDIST_GROUPS: tuple[tuple[str, str | None], ...] = (
    ("tests/test_viewer_browser.py::test_the_page_time_of_a_look_does_not_grow_with_the_session", None),
    ("tests/test_viewer_browser.py::", "browser"),
    ("tests/test_live_performance.py::", "live_performance"),
    ("tests/test_shared_size.py::", "shared_size"),
)
# First: the longest test (about 100 s in a parallel run), so that it does not end the run late.
FIRST = ("tests/test_viewer_browser.py::test_the_page_time_of_a_look_does_not_grow_with_the_session",)
# Quiet: measurements of capacity and of time (synchronizations to disk a second, a request
# before and after a removal) that other tests running beside them make fail. They run last,
# when every other test has ended (except FIRST, which they may meet: one process).
QUIET = ("tests/test_performance.py::", "tests/test_live_performance.py::")


def xdist_group(nodeid: str) -> str | None:
    return next((group for prefix, group in XDIST_GROUPS if nodeid.startswith(prefix)), None)


@pytest.hookimpl(optionalhook=True)
def pytest_xdist_make_scheduler(config: pytest.Config, log: Any) -> Any:
    """``pytest -n auto`` (xdist's ``load``): each test goes to the next free worker in the order
    the workers sort them (``pytest_collection_modifyitems``), a group as one piece, and the
    quiet tests only when every other test has ended."""
    if config.getoption("dist") != "load":
        return None  # another --dist chosen on the command line
    from xdist.scheduler import LoadScopeScheduling

    config.option.loadscopereorder = False  # the order of the workers' collection, not by size

    class GroupScheduling(LoadScopeScheduling):
        """xdist's scope scheduling with the groups as scopes, and the quiet tests held back.

        A worker runs the last test it was given only when it gets more or is told to stop.
        So, once only quiet tests are left and every worker has at most that one test left
        (FIRST aside), every worker but one is stopped; when they have ended (each with its
        last test), the quiet tests are given to that one, to run one after the other."""

        def __init__(self, config: pytest.Config, log: Any = None) -> None:
            super().__init__(config, log)
            self._released = False
            self._stopped: list[Any] | None = None

        def _split_scope(self, nodeid: str) -> str:
            return xdist_group(nodeid) or nodeid

        def _quiet_next(self) -> bool:
            if not self.workqueue:
                return False
            return any(nodeid.startswith(QUIET) for nodeid in next(iter(self.workqueue.values())))

        def _left(self, node: Any) -> int:
            return sum(not done and not nodeid.startswith(FIRST)
                       for unit in self.assigned_work[node].values() for nodeid, done in unit.items())

        def _runs_first(self, node: Any) -> bool:
            return any(not done and nodeid.startswith(FIRST)
                       for unit in self.assigned_work[node].values() for nodeid, done in unit.items())

        def _assign_work_unit(self, node: Any) -> None:
            if self._quiet_next() and not self._released:
                return  # the node waits; _release gives it work later
            super()._assign_work_unit(node)

        def _reschedule(self, node: Any) -> None:
            if node.shutting_down or not self.workqueue or not self._runs_first(node):
                super()._reschedule(node)
                return
            # The worker of FIRST gets one test more, so that it starts FIRST, and the shortest:
            # the last of the queue that is not quiet. Nothing more until FIRST has ended.
            if self._left(node) == 0:
                short = next((scope for scope, unit in reversed(self.workqueue.items())
                              if not any(nodeid.startswith(QUIET) for nodeid in unit)), None)
                if short is None:
                    node.shutdown()  # only quiet tests are left: the worker runs FIRST and ends
                    return
                self.workqueue.move_to_end(short, last=False)
                super()._assign_work_unit(node)

        def _release(self) -> None:
            if self._released or not self._quiet_next():
                return
            if self._stopped is None:
                if any(self._left(node) > 1 for node in self.nodes):
                    return
                free = [node for node in self.nodes if not self._runs_first(node) and not node.shutting_down]
                self._stopped = free[1:]  # one worker: the quiet tests one after the other
                for node in self._stopped:
                    node.shutdown()  # it runs its last test and ends
            if any(node in self.assigned_work for node in self._stopped):
                return
            self._released = True
            for node in self.nodes:
                self._reschedule(node)

        def schedule(self) -> None:
            super().schedule()
            self._release()

        def mark_test_complete(self, node: Any, item_index: int, duration: float = 0) -> None:
            super().mark_test_complete(node, item_index, duration)
            self._release()

        def remove_node(self, node: Any) -> str | None:
            crashed = super().remove_node(node)
            self._release()
            return crashed

    return GroupScheduling(config, log)


def pytest_collection_modifyitems(config: pytest.Config, items: list[pytest.Item]) -> None:
    """Browser and performance tests are ``slow`` too (``pytest -m "not slow"`` is the quick run).
    In a parallel run (each worker sorts the same way) FIRST comes first, then the other slow
    tests, the rest, and the QUIET tests last."""
    for item in items:
        if item.get_closest_marker("browser") or item.get_closest_marker("performance"):
            item.add_marker(pytest.mark.slow)
    if hasattr(config, "workerinput"):  # an xdist worker
        def rank(item: pytest.Item) -> int:
            if item.nodeid.startswith(FIRST):
                return 0
            if item.nodeid.startswith(QUIET):
                return 3
            return 1 if item.get_closest_marker("slow") else 2

        items.sort(key=rank)


# The Kaitai compiler (Java, about 0.5 s a call) is run more than 200 times by the suite, mostly
# on the same few schemas (``sirr protocol add`` compiles each schema twice). Its output depends
# only on the schema and the compiler, so a successful, silent compile of the real compiler is
# kept by the hash of the schema's text and reused by later calls in the same run (all xdist
# workers share the folder). The first compile of every schema is real, and every compile that
# fails or says something always runs. ``SIRR_TEST_COMPILE_CACHE=0`` turns the cache off.
@pytest.fixture(scope="session", autouse=True)
def compile_cache(tmp_path_factory: pytest.TempPathFactory) -> Iterator[Path | None]:
    from hexpat2ksy import compiler as kaitai

    real_compiler = kaitai.find_compiler()
    if os.environ.get("SIRR_TEST_COMPILE_CACHE") == "0" or real_compiler is None:
        yield None
        return
    base = tmp_path_factory.getbasetemp()
    cache = (base.parent if os.environ.get("PYTEST_XDIST_WORKER") else base) / "kaitai-compile-cache"
    cache.mkdir(exist_ok=True)
    real_path = os.path.realpath(real_compiler)
    real = kaitai.compile_python

    def compile_python(schema: Path, compiler: str, out_dir: Path | None = None,
                       read_pos: bool = False) -> kaitai.CompileResult:
        text = Path(schema).read_bytes()
        if os.path.realpath(shutil.which(compiler) or compiler) != real_path or b"imports:" in text:
            return real(schema, compiler, out_dir, read_pos)
        entry = cache / hashlib.sha256(text + (b"\0read-pos" if read_pos else b"\0")).hexdigest()
        if entry.is_dir():
            return _copied(entry, out_dir, "")
        with tempfile.TemporaryDirectory(dir=cache) as temporary:
            made = Path(temporary) / "out"
            result = real(schema, compiler, made, read_pos)
            if not result.ok:
                return kaitai.CompileResult(False, result.output)
            answer = _copied(made, out_dir, result.output)
            if not result.output:
                try:
                    os.rename(made, entry)  # whole, or not at all
                except OSError:
                    pass  # another worker kept the same compile first
            return answer

    def _copied(folder: Path, out_dir: Path | None, output: str) -> kaitai.CompileResult:
        """What ``compile_python`` answers for the modules in ``folder`` (as it copies them)."""
        if out_dir is None:
            return kaitai.CompileResult(True, output)
        out_dir.mkdir(parents=True, exist_ok=True)
        generated = []
        for module in sorted(folder.glob("*.py")):
            target = out_dir / module.name
            shutil.copyfile(module, target)
            generated.append(target)
        return kaitai.CompileResult(True, output, tuple(generated))

    kaitai.compile_python = compile_python
    try:
        yield cache
    finally:
        kaitai.compile_python = real


def payload_from_hex(text: str) -> bytes:
    """The payload of a JSONL record from its ``payload_hex`` ("0x00 0xab ...")."""
    return bytes(int(byte, 16) for byte in text.split())


# Synthetic ImHex pattern of nested bitfields, its converted schema and generated parser.
NESTED_PATTERN_PATH = PROJECT_ROOT / "schemas" / "demo" / "nested_bitfields.hexpat"
NESTED_SCHEMA_PATH = PROJECT_ROOT / "schemas" / "demo" / "nested_bitfields.ksy"
NESTED_PARSER_PATH = PROJECT_ROOT / "schemas" / "demo" / "generated" / "root.py"

# The demo parser alone, without its schema, as the tests of reception, recording and
# stability have always used it: no ID check (D-17), so every datagram that does not decode
# is a decoding error of the run itself. The ``prepared`` fixture installs it.
PLAIN_PROTOCOL = "demo_parser"


def settings_text(**sections: dict[str, object]) -> str:
    """The text of a settings file (settings.ini or <p>.ini) with the given sections and keys
    (``network={"bind_ip": "127.0.0.1"}``, ``monitor={"refresh_rate_hz": 10}``)."""
    return "".join(
        f"[{section}]\n" + "".join(f"{key} = {value}\n" for key, value in entries.items())
        for section, entries in sections.items()
    )


def make_snapshot(**overrides: object) -> MonitorSnapshot:
    values: dict[str, object] = {
        "received_count": 0,
        "decoded_count": 0,
        "parse_error_count": 0,
        "dropped_packet_count": 0,
        "socket_error_count": 0,
        "current_rate": 0.0,
        "last_packet_timestamp": None,
        "last_packet_source": None,
        "latest_message": None,
        "latest_error": None,
        "highlighted_fields": frozenset(),
        "no_data": False,
    }
    values.update(overrides)
    return MonitorSnapshot(**values)  # type: ignore[arg-type]


def subprocess_env() -> dict[str, str]:
    """Environment for running the package from source in a subprocess."""
    env = os.environ.copy()
    src = str(PROJECT_ROOT / "src")
    env["PYTHONPATH"] = os.pathsep.join(filter(None, [src, env.get("PYTHONPATH")]))
    return env


def free_udp_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


def wait_until(condition: Callable[[], bool], timeout: float = 30.0) -> bool:
    """True as soon as ``condition()`` is; False after ``timeout`` seconds. The default is long
    for a slow shared machine: it costs time only when the condition never comes."""
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if condition():
            return True
        time.sleep(0.01)
    return condition()


def send_status_file(root: Path, pid: int, timeout: float = 60.0) -> Path:
    """The status file (``.sending/<pid>.json``) of the send started as process ``pid``: its
    own, or, when ``pid`` is a launcher (on Windows a virtual environment's python.exe starts
    the interpreter as its child), the child's, whose file names ``pid`` as its parent. Waits
    until one is there; after ``timeout``, the process's own path (missing)."""
    from sirr.send.progress import read_status, sending_folder, status_path

    own = status_path(root, pid)
    found: list[Path] = []

    def there() -> bool:
        if own.exists():
            found.append(own)
            return True
        for path in sending_folder(root).glob("*.json"):
            state = read_status(path)
            if state is not None and state.get("parent") == pid:
                found.append(path)
                return True
        return False

    wait_until(there, timeout)
    return found[0] if found else own


def read_text_now(path: Path) -> str | None:
    """The text of a file another process or thread may be writing or replacing: None while
    it cannot be read (missing; on Windows, refused for a moment while it is replaced)."""
    try:
        return path.read_text(encoding="utf-8")
    except OSError:
        return None


def read_json_now(path: Path) -> Any:
    """The JSON of such a file, or None while it cannot be read or is not whole yet."""
    text = read_text_now(path)
    if text is None:
        return None
    try:
        return json.loads(text)
    except ValueError:
        return None


def wait_for(read: Callable[[], Any], wanted: Callable[[Any], bool], timeout: float = 30.0) -> Any:
    """Read until ``wanted(value)`` and return that value: one read for each poll, so the
    value checked is the value returned (a second read may see another state). None when
    it did not come within ``timeout``."""
    found: list[Any] = []

    def check() -> bool:
        value = read()
        if value is not None and wanted(value):
            found.append(value)
            return True
        return False

    return found[0] if wait_until(check, timeout) else None


@pytest.fixture(autouse=True)
def data_folder(tmp_path_factory: pytest.TempPathFactory, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Every test (and every program it starts) gets its own empty data folder."""
    folder = tmp_path_factory.mktemp("data") / "SIRR-Data"
    monkeypatch.setenv("SIRR_DATA", str(folder))
    return folder


@pytest.fixture(scope="session")
def demo_parser_class() -> type[KaitaiStruct]:
    return load_parser_class(DEMO_PARSER_PATH)


@pytest.fixture
def demo_decoder(demo_parser_class: type[KaitaiStruct]) -> KaitaiDecoder:
    return KaitaiDecoder(demo_parser_class)


def install_protocol(data_root: Path, name: str, parser: Path, schema: Path | None = None) -> Path:
    """Put a protocol into a data folder as ``sirr protocol add`` leaves it: its parser and,
    when given, its schema. Returns the installed parser module."""
    folder = data_root / "protocols" / name
    (folder / "parser").mkdir(parents=True, exist_ok=True)
    target = folder / "parser" / parser.name
    shutil.copyfile(parser, target)
    if schema is not None:
        shutil.copyfile(schema, folder / f"{name}.ksy")
    return target


@pytest.fixture
def prepared(data_folder: Path) -> DataFolder:
    """The test's data folder, created with the demo protocols, the plain protocol
    (``demo_parser``) and ``settings.ini`` listening on 127.0.0.1."""
    data = DataFolder(data_folder)
    data.ensure()
    install_protocol(data_folder, PLAIN_PROTOCOL, DEMO_PARSER_PATH)
    data.settings_file.write_text(settings_text(network={"bind_ip": "127.0.0.1"}), encoding="utf-8")
    return data


@pytest.fixture
def write_settings(prepared: DataFolder) -> Callable[..., Path]:
    """Write ``settings.ini`` (or ``protocols/<p>/<p>.ini`` with ``protocol``) with the given
    sections; the address stays 127.0.0.1 unless ``network`` is given."""

    def _write(protocol: str | None = None, **sections: dict[str, object]) -> Path:
        if protocol is None:
            sections.setdefault("network", {"bind_ip": "127.0.0.1"})
            path = prepared.settings_file
        else:
            path = prepared.protocol_settings_path(protocol)
        path.write_text(settings_text(**sections), encoding="utf-8")
        return path

    return _write


@pytest.fixture
def write_rules(prepared: DataFolder) -> Callable[..., Path]:
    """Write a rules file of ``protocol`` (``demo_parser`` by default): its own, or ``name``."""

    def _write(content: str, protocol: str = PLAIN_PROTOCOL, name: str | None = None) -> Path:
        path = prepared.rules_path(protocol, name)
        path.write_text(content, encoding="utf-8")
        return path

    return _write


def make_run(data: DataFolder, protocol: str = PLAIN_PROTOCOL, port: int | None = None,
             rules: str | None = None, **settings: object) -> RunSpec:
    """The run of ``sirr run <protocol> --port <port>`` in ``data`` (a free port when none is
    given); ``settings`` override fields of ``Settings`` (``no_data_timeout_seconds=0.3``)."""
    from dataclasses import replace

    port = port if port is not None else free_udp_port()
    command = f"sirr run {protocol} --port {port}" + (f" --rules {rules}" if rules else "")
    run = build_runs(data, [protocol], [port], rules, command)[0]
    if settings:
        values = replace(run.settings, **settings)  # type: ignore[arg-type]
        run = replace(run, settings=values, bind_ip=values.bind_ip)
    return run


def run_arguments(run: RunSpec) -> list[str]:
    """The arguments of ``sirr run`` for a run made by ``make_run``."""
    words = [run.protocol or "", "--port", str(run.port)]
    if run.rules_file is not None and run.rules_file.stem != f"{run.protocol}.rules":
        words += ["--rules", run.rules_file.name[: -len(".rules.ini")]]
    return words


def session_records(session: Path) -> list[dict[str, Any]]:
    """Every message of a recorded session, decoded as ``sirr export --jsonl`` writes it."""
    from sirr.recording import SessionReader

    reader = SessionReader(session)
    return [reader.record(number) for number in range(len(reader))]
