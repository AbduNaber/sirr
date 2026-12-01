"""ID checks: ``std::assert(field == value)`` in a pattern becomes ``valid`` in the schema.

Decision D-09 (docs/DECISIONS.md). Also the samples that use the checked value and the
recognition line of ``sirr protocol add`` (ID checks and size).
"""

from __future__ import annotations

import shutil
from pathlib import Path

import pytest
import yaml

from hexpat2ksy.compiler import compile_python
from hexpat2ksy.ksy import TODO_MARKER, Conversion, Status, convert
from hexpat2ksy.lexer import tokenize
from hexpat2ksy.model import Severity
from hexpat2ksy.parser import parse
from hexpat2ksy.sample import SampleGenerator
from sirr.decoding import KaitaiDecoder, load_parser_class
from sirr.protocols.add import add_protocol
from sirr.send.ksy_sample import KsySampleGenerator
from sirr.protocols.library import DataFolder
from sirr.protocols.recognition import recognition

COMPILER = shutil.which("kaitai-struct-compiler")
requires_compiler = pytest.mark.skipif(COMPILER is None, reason="Kaitai Struct compiler is not installed")

PATTERN = """
#pragma endian big
enum Kind : u8 { Meter = 1, Status = 5 };
bitfield Flags { version : 4; spare : 4; };
struct Msg {
    char magic[2];
    std::assert(magic == "WX", "bad magic");
    u32 counter;
    Kind kind;
    std::assert(kind == Kind::Status, "not status");
    Flags flags;
    u16 code;
    std::assert(0x1234 == code, "bad code");
    s8 offset;
    std::assert(offset == -3, "bad offset");
    char letter;
    std::assert(letter == 'Z', "bad letter");
    u8 count;
    u16 values[count];
};
Msg msg @ 0x00;
"""


def _convert(source: str) -> Conversion:
    return convert(parse(tokenize(source)), "test.hexpat")


def _seq(conversion: Conversion) -> dict[str, dict[str, object]]:
    document = yaml.safe_load(conversion.ksy)
    return {attribute["id"]: attribute for attribute in document["seq"] if "id" in attribute}


def _unsupported(conversion: Conversion) -> list[str]:
    return [f.construct for f in conversion.findings if f.severity is Severity.UNSUPPORTED]


class TestConversion:
    def test_each_form_becomes_valid(self) -> None:
        conversion = _convert(PATTERN)
        assert _unsupported(conversion) == []
        assert conversion.status != Status.INCOMPLETE
        seq = _seq(conversion)
        assert seq["magic"]["valid"] == '"WX"'
        assert seq["kind"]["valid"] == "kind::status"
        assert seq["code"]["valid"] == 0x1234  # the literal may stand on either side
        assert seq["offset"]["valid"] == -3
        assert seq["letter"]["valid"] == '"Z"'
        assert "valid" not in seq["counter"] and "valid" not in seq["values"]

    def test_integers_characters_and_bit_members(self) -> None:
        conversion = _convert("""
            enum Kind : u8 { Meter = 1, Status = 5 };
            bitfield B { tag : 3; rest : 5; std::assert(tag == 6, "t"); };
            struct M { u8 letter; std::assert(letter == 'A', "x");
                       Kind kind; std::assert(kind == 5, "x"); B b; };
            M m @ 0;
        """)
        assert _unsupported(conversion) == []
        document = yaml.safe_load(conversion.ksy)
        seq = {a["id"]: a for a in document["seq"]}
        assert seq["letter"]["valid"] == 65  # a character literal on an integer field
        assert seq["kind"]["valid"] == "kind::status"  # an enum value given as a number
        bits = {a["id"]: a for a in document["types"]["b"]["seq"]}
        assert bits["tag"]["valid"] == 6

    @pytest.mark.parametrize("body, reason", [
        ("u8 a; std::assert(a != 1, \"x\");", "another operator"),
        ("std::assert(a == 1, \"x\"); u8 a;", "a field declared after the assert"),
        ("u8 a; std::assert(b == 1, \"x\");", "an unknown field"),
        ("u8 a; if (a == 1) { std::assert(a == 1, \"x\"); }", "an assert with a condition"),
        ("u8 a; std::assert(a == 1 && a == 2, \"x\");", "a compound expression"),
        ("u8 a; std::assert(a == 1, \"x\"); std::assert(a == 2, \"y\");", "a second check"),
    ])
    def test_other_forms_stay_unsupported(self, body: str, reason: str) -> None:
        conversion = _convert(f"struct M {{ {body} u8 z; }}; M m @ 0;")
        assert "std::assert" in _unsupported(conversion), reason
        assert conversion.status == Status.INCOMPLETE
        assert TODO_MARKER in conversion.ksy
        assert "z" in _seq(conversion)  # the rest of the struct still converts

    @pytest.mark.parametrize("body, message", [
        ("u8 a; std::assert(a == 300, \"x\");", "300 does not fit a"),
        ("char t[3]; std::assert(t == \"AB\", \"x\");", "has 2 characters; t has 3"),
        ("u8 t[2]; std::assert(t == 1, \"x\");", "t is an array"),
        ("u16 a; std::assert(a == \"AB\", \"x\");", "a text value needs a char array"),
        ("float a; std::assert(a == 1, \"x\");", "a is not an integer"),
    ])
    def test_values_that_do_not_fit_keep_the_field_and_mark_it(self, body: str, message: str) -> None:
        conversion = _convert(f"struct M {{ {body} }}; M m @ 0;")
        assert conversion.status == Status.INCOMPLETE
        assert any(message in f.message for f in conversion.findings if f.construct == "std::assert")
        field_name = body.split()[1].split("[")[0].rstrip(";")
        assert field_name in _seq(conversion) and "valid" not in _seq(conversion)[field_name]
        assert f"{TODO_MARKER}: line 1: std::assert: {field_name} in M" in conversion.ksy

    @requires_compiler
    def test_the_parser_accepts_the_value_and_refuses_another(self, tmp_path: Path) -> None:
        assert COMPILER is not None
        schema = tmp_path / "msg.ksy"
        schema.write_text(_convert(PATTERN).ksy, encoding="utf-8")
        compiled = compile_python(schema, COMPILER, tmp_path / "generated")
        assert compiled.ok, compiled.output
        decoder = KaitaiDecoder(load_parser_class(compiled.generated[0]))
        payload = b"WX" + bytes(4) + b"\x05" + b"\x10" + b"\x12\x34" + b"\xfd" + b"Z" + b"\x01" + b"\x00\x07"
        assert decoder.decode(payload).ok
        for index, wrong in ((0, b"X"), (6, b"\x01"), (9, b"\x00"), (10, b"\x00"), (11, b"Y")):
            broken = payload[:index] + wrong + payload[index + 1:]
            result = decoder.decode(broken)
            assert not result.ok and result.error is not None
            assert result.error.kind.startswith("Validation"), (index, result.error)


class TestSamples:
    def test_pattern_samples_use_the_checked_values(self) -> None:
        for seed in range(5):
            sample = SampleGenerator(parse(tokenize(PATTERN)), "msb", seed=seed).valid()
            payload = sample.payload
            assert payload[:2] == b"WX" and payload[6] == 5 and payload[8:10] == b"\x12\x34"
            assert payload[10] == 0xFD and payload[11:12] == b"Z"

    @requires_compiler
    def test_schema_samples_use_the_checked_values(self, tmp_path: Path) -> None:
        assert COMPILER is not None
        schema = tmp_path / "msg.ksy"
        schema.write_text(_convert(PATTERN).ksy, encoding="utf-8")
        compiled = compile_python(schema, COMPILER, tmp_path / "generated")
        decoder = KaitaiDecoder(load_parser_class(compiled.generated[0]))
        for seed in range(5):
            result = decoder.decode(KsySampleGenerator(schema, 3, seed).valid().payload)
            assert result.ok and result.trailing_bytes == 0, result.error


def _schema(tmp_path: Path, text: str) -> Path:
    path = tmp_path / "s.ksy"
    path.write_text(text, encoding="utf-8")
    return path


class TestRecognition:
    def test_fixed_size_with_bits_nested_types_and_counts(self, tmp_path: Path) -> None:
        schema = _schema(tmp_path, """
meta: {id: s, endian: be}
seq:
  - {id: magic, contents: [0x44, 0x4d]}
  - {id: head, type: head}
  - {id: a, type: b3}
  - {id: b, type: b6}
  - {id: c, type: u2le}
  - {id: name, type: str, size: 4, encoding: ASCII}
  - {id: list, type: u1, repeat: expr, repeat-expr: 3}
types:
  head:
    seq:
      - {id: kind, type: u1, valid: 5}
      - {id: spare, size: 2}
""")
        result = recognition(schema)
        assert result.checks == [("magic", "44 4d"), ("head.kind", "5")]
        assert result.fixed_size == 2 + 3 + 2 + 2 + 4 + 3  # 9 bits take 2 bytes
        assert result.describe() == "ID: magic = 44 4d, head.kind = 5; size: 16 bytes"

    @pytest.mark.parametrize("attribute", [
        "{id: items, type: u1, repeat: expr, repeat-expr: n}",
        "{id: text, type: str, terminator: 0, encoding: ASCII}",
        "{id: rest, size-eos: true}",
        "{id: opt, type: u1, if: n > 1}",
        "{id: body, type: {switch-on: n, cases: {1: u1}}}",
    ])
    def test_variable_size(self, tmp_path: Path, attribute: str) -> None:
        schema = _schema(tmp_path, f"meta: {{id: s}}\nseq:\n  - {{id: n, type: u1}}\n  - {attribute}\n")
        result = recognition(schema)
        assert result.fixed_size is None and not result.has_id
        assert result.describe() == "no ID check; size: variable, checked for each datagram"

    def test_checks_on_conditional_or_repeated_fields_do_not_identify(self, tmp_path: Path) -> None:
        schema = _schema(tmp_path, """
meta: {id: s}
seq:
  - {id: n, type: u1}
  - {id: a, type: u1, valid: 1, if: n == 1}
  - {id: b, type: u1, valid: 2, repeat: expr, repeat-expr: 2}
  - {id: c, type: u1, valid: {eq: 3}}
  - {id: d, type: u1, valid: {min: 1, max: 4}}
""")
        assert recognition(schema).checks == [("c", "3")]

    @requires_compiler
    def test_protocol_add_tells_how_it_is_recognized(self, data_folder: Path, tmp_path: Path) -> None:
        data = DataFolder(data_folder)
        data.ensure()
        source = tmp_path / "status.hexpat"
        source.write_text("""
            struct Status { u32 counter; u8 status_type;
                            std::assert(status_type == 0x05, "not a STATUS message"); u16 value; };
            Status status @ 0x00;
        """, encoding="utf-8")
        result = add_protocol(data, source, port=6200)
        assert result.ok, result.lines
        assert "Recognized by ID: status_type = 5; size: 7 bytes" in result.lines
