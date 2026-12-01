"""D-36, Build protocol: where a schema's problems are (file, line, column), the file a
protocol was built from, and `sirr protocol update NAME` without the file."""

from __future__ import annotations

import json
import shutil
from pathlib import Path

import pytest

from hexpat2ksy.ksy import convert
from hexpat2ksy.lexer import tokenize
from hexpat2ksy.parser import parse
from sirr.cli import main
from sirr.protocols.add import (
    SOURCE_FILE, add_protocol, copy_protocol, protocol_of_source, remembered_source)
from sirr.protocols.library import DataFolder
from sirr.protocols.problems import kaitai_messages, origin_line, path_place
from sirr.report.control import protocols_status

requires_compiler = pytest.mark.skipif(
    shutil.which("kaitai-struct-compiler") is None, reason="Kaitai Struct compiler is not installed")

SCHEMA = """meta:
  id: alpha
  endian: le
seq:
  - id: magic
    type: u2
  - id: body
    type: inner
types:
  inner:
    seq:
      - id: x
        type: u4
        if: _parent.magic > 3
"""

PATTERN = """#pragma endian little

struct Header {
    u16 magic;
    u8 version;
};

struct Packet {
    Header header;
    u8 kind;
    if (nosuch == 3)
        u32 extra;
    u8 tail;
};

Packet packet @ 0x00;
"""


@pytest.fixture
def data(data_folder: Path) -> DataFolder:
    folder = DataFolder(data_folder)
    folder.ensure()
    return folder


class TestPlaces:
    def test_a_yaml_path_is_found_in_the_schema(self) -> None:
        assert path_place(SCHEMA, "/seq/1/type") == (8, 5)
        assert path_place(SCHEMA, "/types/inner/seq/0/if") == (14, 9)
        assert path_place(SCHEMA, "/types/inner/seq/7/if") == (11, 5)  # the deepest part that exists
        assert path_place("meta: [", "/seq") == (1, 1)  # not YAML

    def test_kaitai_messages_with_a_path_or_a_line(self) -> None:
        output = ("x.ksy: /seq/1/type:\n\terror: unable to find type 'nosuch', searching from x\n"
                  "x.ksy:8:1:\n\terror: could not find expected ':'\n")
        assert kaitai_messages(output, SCHEMA) == [(8, 5, "unable to find type 'nosuch', searching from x"),
                                                   (8, 1, "could not find expected ':'")]
        assert kaitai_messages("java not found", SCHEMA) == [(1, 1, "java not found")]
        assert kaitai_messages("", SCHEMA) == []

    def test_the_pattern_line_of_a_converted_line(self) -> None:
        conversion = convert(parse(tokenize(PATTERN)), "packet.hexpat")
        lines = conversion.ksy.splitlines()
        assert len(conversion.origins) == len(lines) and "\x00" not in conversion.ksy
        origin = dict(zip(lines, conversion.origins))
        assert origin["  - id: kind"] == 10 and origin["  - id: extra"] == 12 and origin["  - id: tail"] == 13
        assert origin["  header:"] == 3 and origin["      - id: magic"] == 4
        assert origin["meta:"] is None
        assert origin_line(conversion.origins, lines.index('    if: "nosuch == 3"') + 1) == 12
        assert origin_line([None, None], 2) == 1


@requires_compiler
class TestBuild:
    def test_a_rejected_ksy_has_its_problems_on_its_lines(self, data: DataFolder, tmp_path: Path) -> None:
        source = tmp_path / "alpha.ksy"
        source.write_text(SCHEMA.replace("if: _parent.magic > 3", "if: nosuch > 3"), encoding="utf-8")
        result = add_protocol(data, source)
        assert not result.ok and not (data.protocol_folder("alpha") / "alpha.ksy").exists()
        [problem] = result.problems
        assert (problem.file, problem.line, problem.column, problem.severity) == (str(source), 14, 9, "error")
        assert "nosuch" in problem.message
        assert remembered_source(data, "alpha") is None  # only a build that worked is remembered

    def test_a_rejected_conversion_is_shown_on_the_pattern(self, data: DataFolder, tmp_path: Path) -> None:
        source = tmp_path / "packet.hexpat"
        source.write_text(PATTERN, encoding="utf-8")
        result = add_protocol(data, source)
        assert not result.ok
        kaitai = [p for p in result.problems if p.message.startswith("Kaitai:")]
        assert [(p.file, p.line) for p in kaitai] == [(str(source), 12)] and "converted schema" in kaitai[0].message

    def test_converter_findings_and_a_syntax_error_have_their_place(self, data: DataFolder, tmp_path: Path) -> None:
        source = tmp_path / "packet.hexpat"
        source.write_text(PATTERN.replace("    if (nosuch == 3)\n        u32 extra;\n", "    Mystery body;\n"), encoding="utf-8")
        [problem] = add_protocol(data, source).problems
        assert (problem.line, problem.column, problem.severity) == (11, 13, "error") and "Mystery" in problem.message
        source.write_text("struct {", encoding="utf-8")
        [problem] = add_protocol(data, source).problems
        assert problem.line == 1 and problem.message.startswith("syntax error")

    def test_the_source_is_remembered_and_update_needs_no_file(
            self, data: DataFolder, tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
        source = tmp_path / "specs" / "alpha.ksy"
        source.parent.mkdir()
        source.write_text(SCHEMA, encoding="utf-8")
        assert add_protocol(data, source, name="meter").ok
        assert remembered_source(data, "meter") == source.resolve()
        assert protocol_of_source(data, source) == "meter"
        assert [row["built_from"] for row in protocols_status(data) if row["name"] == "meter"] == [str(source.resolve())]
        # sirr protocol update meter: the remembered file; its problems as compilers write them
        source.write_text(SCHEMA.replace("type: inner", "type: nosuch"), encoding="utf-8")
        assert main(["protocol", "update", "meter"]) != 0
        assert f"{source.resolve()}:8:5: error: Kaitai: unable to find type 'nosuch'" in capsys.readouterr().err
        source.write_text(SCHEMA, encoding="utf-8")
        assert main(["protocol", "update", "meter"]) == 0
        # a copy is not built from the file: it does not take it over (D-32)
        copy_protocol(data, "meter", "meter2")
        assert remembered_source(data, "meter2") is None and protocol_of_source(data, source) == "meter"
        assert json.loads((data.protocol_folder("meter") / SOURCE_FILE).read_text())["path"] == str(source.resolve())
