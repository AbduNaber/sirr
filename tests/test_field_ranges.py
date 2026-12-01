"""Which field holds a byte (the hover of the Bytes view in VS Code).

``sirr protocol add`` and ``update`` also make a position parser (the Kaitai compiler's
``--read-pos``) in ``protocols/<name>/parser-pos/``; the report server decodes one message with
it and answers each field's bytes (``/api/field-ranges``). The monitor never imports it.
"""

from __future__ import annotations

import ast
import json
import os
import shutil
import urllib.error
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import pytest

from conftest import PROJECT_ROOT, wait_until
from demo_messages import build_message
from hexpat2ksy import compiler as kaitai
from sirr.core import process_packet
from sirr.decoding import KaitaiDecoder, load_parser_class
from sirr.decoding.normalizer import EnumValue, NormalizedStruct, normalize
from sirr.decoding.positions import field_ranges
from sirr.network import RawPacket
from sirr.protocols.add import add_protocol
from sirr.protocols.library import POSITION_PARSER, POSITION_SCHEMA, DataFolder
from sirr.recording import SessionReader, SessionWriter
from sirr.report import ReportServer, ranges

DEMO = PROJECT_ROOT / "src" / "sirr" / "demo"
DEMO_SCHEMA = DEMO / "demo_protocol.ksy"
DEMO_POSITIONS = DEMO / "demo_protocol_pos.py"
START = datetime(2026, 11, 30, 9, 0, tzinfo=timezone.utc)
ID_CHECKS = frozenset({"/types/header/seq/0"})  # the demo's magic: another magic is unmatched (D-17)

requires_compiler = pytest.mark.skipif(
    shutil.which("kaitai-struct-compiler") is None, reason="Kaitai Struct compiler is not installed"
)

# Sized substreams in sized substreams, a processed field, an instance on the root's stream and
# bit fields: synthetic, not a protocol.
NESTED_KSY = """meta:
  id: nest_test
  endian: be
seq:
  - id: lead
    type: u2
  - id: outer
    size: 6
    type: outer
  - id: packed
    size: 2
    process: xor(0x55)
    type: word
  - id: flags
    type: flags
  - id: tail
    type: u1
types:
  outer:
    seq:
      - id: skip
        type: u1
      - id: inner
        size: 3
        type: inner
      - id: rest
        size-eos: true
  inner:
    seq:
      - id: pad
        type: u1
      - id: value
        type: u2
    instances:
      first:
        io: _root._io
        pos: 0
        type: u1
  word:
    seq:
      - id: w
        type: u2
  flags:
    seq:
      - id: high
        type: b4
      - id: low
        type: b4
"""


@pytest.fixture(scope="module")
def demo_positions() -> type:
    return load_parser_class(DEMO_POSITIONS)


def _ranges(found: Any) -> dict[str, tuple[int, int]]:
    return {item.path: (item.start, item.end) for item in found.ranges}


def _leaves(value: Any, prefix: str = "") -> list[str]:
    """The paths of the session tab's leaves (media/session.js ``leaves``)."""
    if isinstance(value, NormalizedStruct):
        return [path for name, item in value.fields.items()
                for path in _leaves(item, f"{prefix}.{name}" if prefix else name)]
    if isinstance(value, list):
        return [path for index, item in enumerate(value) for path in _leaves(item, f"{prefix}[{index}]")]
    return [prefix]


# The position parser: generated, shipped for the demo, never used by the monitor ------------

def test_the_monitor_never_imports_a_position_parser() -> None:
    for path in (PROJECT_ROOT / "src" / "sirr").rglob("*.py"):
        if path.parent.name == "report" or path.name in ("positions.py", "library.py", "add.py"):
            continue
        text = path.read_text(encoding="utf-8")
        assert "positions" not in {node.module.split(".")[-1] for node in ast.walk(ast.parse(text))
                                   if isinstance(node, ast.ImportFrom) and node.module}, path
        assert "parser-pos" not in text and "POSITION_PARSER" not in text, path
    # the decoding package does not load it on import: only the report server asks for it
    assert "positions" not in (PROJECT_ROOT / "src" / "sirr" / "decoding" / "__init__.py").read_text(encoding="utf-8")


@requires_compiler
def test_the_shipped_demo_position_parser_is_up_to_date(tmp_path: Path) -> None:
    import generate_parser

    assert generate_parser.main([str(DEMO_SCHEMA), "--out-dir", str(tmp_path), "--read-pos"]) == 0
    assert (tmp_path / "demo_protocol.py").read_text() == DEMO_POSITIONS.read_text(), (
        "the demo's position parser is stale; run: python scripts/generate_parser.py "
        "src/sirr/demo/demo_protocol.ksy --read-pos --out-dir DIR and copy DIR/demo_protocol.py "
        "to src/sirr/demo/demo_protocol_pos.py")
    assert "self._debug" in DEMO_POSITIONS.read_text()
    assert "_debug" not in (DEMO / "demo_protocol.py").read_text()  # the monitor's parser has none


def test_a_new_data_folder_gets_the_demo_position_parser(data_folder: Path) -> None:
    data = DataFolder(data_folder)
    data.ensure()
    for name in ("demo", "demo_with_rule"):
        folder = data.protocol_folder(name) / POSITION_PARSER
        assert (folder / "demo_protocol.py").read_bytes() == DEMO_POSITIONS.read_bytes()
        assert (folder / POSITION_SCHEMA).read_bytes() == (data.protocol_folder(name) / f"{name}.ksy").read_bytes()
    # a demo of an older data folder gets it too; a demo whose schema was changed does not
    shutil.rmtree(data.protocol_folder("demo") / POSITION_PARSER)
    shutil.rmtree(data.protocol_folder("demo_with_rule") / POSITION_PARSER)
    changed = data.protocol_folder("demo_with_rule") / "demo_with_rule.ksy"
    changed.write_text(changed.read_text() + "# changed\n")
    data.ensure()
    assert (data.protocol_folder("demo") / POSITION_PARSER / "demo_protocol.py").is_file()
    assert not (data.protocol_folder("demo_with_rule") / POSITION_PARSER).exists()


@requires_compiler
class TestProtocolAdd:
    def test_add_and_update_make_the_position_parser(self, data_folder: Path, tmp_path: Path) -> None:
        data = DataFolder(data_folder)
        data.ensure()
        source = tmp_path / "nest.ksy"
        source.write_text(NESTED_KSY)
        result = add_protocol(data, source)
        assert result.ok, result.lines
        folder = data.protocol_folder("nest") / POSITION_PARSER
        assert (folder / POSITION_SCHEMA).read_bytes() == (data.protocol_folder("nest") / "nest.ksy").read_bytes()
        assert "self._debug" in (folder / "nest_test.py").read_text()
        assert "_debug" not in (data.protocol_folder("nest") / "parser" / "nest_test.py").read_text()
        assert not any(line.startswith("Note:") for line in result.lines)
        # update: made again from the new schema
        source.write_text(NESTED_KSY.replace("  - id: tail\n    type: u1\n", "  - id: tail\n    type: u2\n"))
        result = add_protocol(data, source, update=True)
        assert result.ok, result.lines
        assert (folder / POSITION_SCHEMA).read_text() == source.read_text()
        assert "read_u2be()" in (folder / "nest_test.py").read_text().split("'tail'")[-2]

    def test_a_position_parser_the_compiler_cannot_make_is_a_note(self, data_folder: Path, tmp_path: Path,
                                                                 monkeypatch: pytest.MonkeyPatch) -> None:
        data = DataFolder(data_folder)
        data.ensure()
        source = tmp_path / "nest.ksy"
        source.write_text(NESTED_KSY)
        assert add_protocol(data, source).ok
        real = kaitai.compile_python

        def without_positions(schema: Path, compiler: str, out_dir: Path | None = None,
                              read_pos: bool = False) -> kaitai.CompileResult:
            if read_pos:
                return kaitai.CompileResult(False, "error: --read-pos is not known")
            return real(schema, compiler, out_dir)

        monkeypatch.setattr(kaitai, "compile_python", without_positions)
        result = add_protocol(data, source, update=True)
        assert result.ok  # the protocol is installed all the same
        notes = [line for line in result.lines if line.startswith("Note:")]
        assert notes == ["Note: the parser with field positions could not be generated (error: --read-pos is not "
                         "known); the Bytes view shows no field under the mouse"]
        assert not (data.protocol_folder("nest") / POSITION_PARSER).exists()  # never the old schema's
        assert (data.protocol_folder("nest") / "parser" / "nest_test.py").is_file()


# The ranges ------------------------------------------------------------------------------

def test_the_ranges_of_the_demo(demo_positions: type, demo_parser_class: type) -> None:
    payload = build_message(sequence=7)
    found = field_ranges(demo_positions, payload)
    assert found.error is None and not found.more
    got = _ranges(found)
    # every leaf the session tab shows has a range, but a value instance (it holds no byte)
    leaves = _leaves(normalize(KaitaiDecoder(demo_parser_class).decode(payload).message))
    assert set(leaves) - set(got) == {"is_heartbeat"}
    assert all(0 <= start < end <= len(payload) for start, end in got.values())
    # nested structures and arrays: their own range, their items and their leaves
    assert got["header"] == (0, 16) and got["header.magic"] == (0, 2) and got["header.sequence"] == (4, 8)
    assert got["samples"] == (29, 57) and got["samples[1]"] == (43, 57) and got["samples[1].value"] == (45, 49)
    assert got["samples[1].position.y"] == (53, 57) and got["tags[1]"] == (60, 62)
    # status is a sized substream: its bit fields are at the status byte, not at 0 of the substream
    assert got["status"] == (16, 17)
    assert [got[f"status.{name}"] for name in ("mode", "active", "fault", "reserved")] == [(16, 17)] * 4
    # read order
    assert [item.path for item in found.ranges][:3] == ["header", "header.magic", "header.version"]


@requires_compiler
def test_substreams_in_substreams_are_absolute(tmp_path: Path) -> None:
    schema = tmp_path / "nest.ksy"
    schema.write_text(NESTED_KSY)
    compiled = kaitai.compile_python(schema, kaitai.find_compiler() or "", tmp_path / "pos", read_pos=True)
    assert compiled.ok, compiled.output
    payload = bytes([0, 1, 10, 11, 12, 13, 14, 15, 0x55, 0x54, 0xA5, 0xEE])
    found = field_ranges(load_parser_class(tmp_path / "pos" / "nest_test.py"), payload)
    assert found.error is None
    assert _ranges(found) == {
        "lead": (0, 2), "outer": (2, 8), "outer.skip": (2, 3),
        "outer.inner": (3, 6), "outer.inner.pad": (3, 4), "outer.inner.value": (4, 6),  # 2 + 1 + 1
        "outer.inner.first": (0, 1),  # an instance on the root's stream (io: _root._io)
        "outer.rest": (6, 8),
        "packed": (8, 10),  # processed (xor): what is read inside it is not in the payload
        "flags": (10, 11), "flags.high": (10, 11), "flags.low": (10, 11),  # two bit fields of one byte
        "tail": (11, 12)}


def test_a_decoding_error_gives_the_fields_read_before(demo_positions: type) -> None:
    payload = build_message(sequence=7)[:31]  # cut in samples[0].value
    found = field_ranges(demo_positions, payload)
    assert found.error is not None and found.error.field_path == "samples[0].value"
    got = _ranges(found)
    assert got["samples[0].channel"] == (29, 30) and got["samples[0].kind"] == (30, 31)
    assert "samples[0].value" not in got and "samples[0]" not in got and "num_tags" not in got
    assert got["header"] == (0, 16) and got["num_samples"] == (27, 29)


def test_the_ranges_have_a_limit(demo_positions: type) -> None:
    payload = build_message(sequence=7)
    found = field_ranges(demo_positions, payload, limit=5)
    assert [item.path for item in found.ranges] == ["header", "header.magic", "header.version",
                                                    "header.message_type", "header.sequence"]
    assert found.more
    assert not field_ranges(demo_positions, payload, limit=len(field_ranges(demo_positions, payload).ranges)).more


# The answer of the report server -----------------------------------------------------------

def _record(data: DataFolder, name: str, payloads: list[bytes], *, protocol: str = "demo",
            stop: bool = True) -> tuple[Path, SessionWriter]:
    module = data.protocol_folder("demo") / "parser" / "demo_protocol.py"
    writer = SessionWriter(data.recordings / name, 6000, 100, clock=lambda: START, parser_module=module,
                           describe=lambda: {"protocol": protocol, "port": 5005, "parser_class": "DemoProtocol"})
    writer.start()
    decoder = KaitaiDecoder(load_parser_class(module), whole=True)
    for n, payload in enumerate(payloads):
        packet = RawPacket(payload, START + timedelta(seconds=n), "192.0.2.1", 4000)
        writer.submit(process_packet(packet, decoder, id_checks=ID_CHECKS))
    if stop:
        assert writer.stop(timeout=60)
    assert writer.session_directory is not None
    return writer.session_directory, writer


def _count_now(session: Path) -> int | None:
    """The messages of a session the writer writes now; None while its files cannot be read
    whole (on Windows a file being replaced refuses to open for a moment)."""
    try:
        return len(SessionReader(session))
    except (OSError, ValueError):
        return None


def _get(report: ReportServer, **query: Any) -> Any:
    import urllib.request

    url = f"http://127.0.0.1:{report.port}/api/field-ranges?token={report.token}"
    url += "".join(f"&{key}={urllib.request.quote(str(value))}" for key, value in query.items())
    with urllib.request.urlopen(url, timeout=30) as response:
        return json.loads(response.read())


@pytest.fixture
def data(data_folder: Path) -> DataFolder:
    folder = DataFolder(data_folder)
    folder.ensure()
    folder.recordings.mkdir(exist_ok=True)
    return folder


def test_the_server_answers_the_ranges_of_one_message(data: DataFolder, monkeypatch: pytest.MonkeyPatch) -> None:
    good = build_message(sequence=1)
    session, _ = _record(data, "demo@5005", [good, good[:31], b"XX" + good[2:]])
    relative = session.relative_to(data.recordings).as_posix()
    server = ReportServer(data.recordings)
    server.start()
    try:
        answer = _get(server, path=relative, n=0)
        assert answer["n"] == 0 and answer["available"] and not answer["more"]
        assert {"path": "header.sequence", "start": 4, "end": 8} in answer["ranges"]
        assert {"path": "status.mode", "start": 16, "end": 17} in answer["ranges"]
        assert answer["ranges"] == [{"path": r.path, "start": r.start, "end": r.end}
                                    for r in field_ranges(load_parser_class(DEMO_POSITIONS), good).ranges]
        # a decoding error: the fields read before it
        cut = _get(server, path=relative, n=1)
        assert cut["available"] and cut["ranges"][-1] == {"path": "samples[0].kind", "start": 30, "end": 31}
        # a message that is not one of this protocol (an ID check, D-17): no field holds a byte
        assert _get(server, path=relative, n=2) == {"n": 2, "available": True, "ranges": [], "more": False}
        # the limit (D-37)
        monkeypatch.setattr(ranges, "RANGES_LIMIT", 3)
        limited = _get(server, path=relative, n=0)
        assert len(limited["ranges"]) == 3 and limited["more"]
        with pytest.raises(urllib.error.HTTPError) as error:
            _get(server, path=relative, n=3)
        assert error.value.code == 404
    finally:
        server.stop()


def test_no_position_parser_no_ranges(data: DataFolder, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(ranges, "NONE_SECONDS", 0.0)
    session, _ = _record(data, "demo@5005", [build_message(sequence=1)])
    relative = session.relative_to(data.recordings).as_posix()
    server = ReportServer(data.recordings)
    server.start()
    none = {"n": 0, "available": False, "ranges": [], "more": False}
    try:
        positions = data.protocol_folder("demo") / POSITION_PARSER
        kept = data.root / "kept"
        positions.rename(kept)
        shutil.rmtree(data.protocol_folder("demo_with_rule") / POSITION_PARSER)
        assert _get(server, path=relative, n=0) == none  # a protocol not updated yet
        # one made from another schema is never used
        kept.rename(positions)
        (positions / POSITION_SCHEMA).write_text((positions / POSITION_SCHEMA).read_text() + "# other\n")
        assert _get(server, path=relative, n=0) == none
        # after `sirr protocol update`: there (looked for again)
        (positions / POSITION_SCHEMA).write_bytes((session / "parser" / "schema.ksy").read_bytes())
        assert _get(server, path=relative, n=0)["available"]
    finally:
        server.stop()
    # a session of another protocol name with the same schema (a copy): found by its schema
    other, _ = _record(data, "copy@5006", [build_message(sequence=1)], protocol="copy")
    assert ranges.field_ranges_answer(SessionReader(other), 0, ranges.PositionParsers(data.recordings))["available"]
    # recordings outside a data folder: none
    assert ranges.field_ranges_answer(SessionReader(other), 0, ranges.PositionParsers(data.root))["available"] is False


def test_the_ranges_of_a_session_recorded_now(data: DataFolder) -> None:
    from sirr.run.running import running_folder

    folder = running_folder(data)
    folder.mkdir(exist_ok=True)
    (folder / "demo@5005.json").write_text(json.dumps({
        "name": "demo@5005", "pid": os.getpid(), "protocol": "demo", "port": 5005, "rules_file": None,
        "saved": None, "start": START.isoformat(), "command": "sirr run demo --port 5005"}), encoding="utf-8")
    session, writer = _record(data, "demo@5005", [build_message(sequence=n) for n in range(3)], stop=False)
    try:
        relative = session.relative_to(data.recordings).as_posix()
        server = ReportServer(data.recordings)
        server.start()
        try:
            assert wait_until(lambda: _count_now(session) == 3, 60)  # the writer's thread writes the frames
            answer = _get(server, path=relative, n=2)
            assert server.live(session) is not None  # answered from its LiveSession
            assert answer["available"] and {"path": "header.sequence", "start": 4, "end": 8} in answer["ranges"]
        finally:
            server.stop()
    finally:
        writer.stop()


def test_enum_and_bits_keep_their_values(demo_positions: type) -> None:
    # the position parser decodes as the monitor's parser: the same fields and values
    payload = build_message(sequence=9)
    fields = normalize(KaitaiDecoder(demo_positions).decode(payload).message).fields
    assert isinstance(fields["header"], NormalizedStruct)
    assert isinstance(fields["header"].fields["message_type"], EnumValue)
    assert "_debug" not in fields
