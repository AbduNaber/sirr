"""Tests of the .hexpat to .ksy converter (lexer, parser, conversion)."""

from __future__ import annotations

import shutil
import struct
from pathlib import Path

import pytest

from conftest import NESTED_PATTERN_PATH, NESTED_SCHEMA_PATH, PROJECT_ROOT
from hexpat2ksy.compiler import compile_python
from hexpat2ksy.ksy import TODO_MARKER, Conversion, Status, convert, kaitai_id
from hexpat2ksy.lexer import DIRECTIVE, IDENT, NUMBER, OP, STRING, HexpatSyntaxError, tokenize
from hexpat2ksy.model import Severity
from hexpat2ksy.parser import parse
from sirr.decoding import EnumValue, KaitaiDecoder, NormalizedStruct, load_parser_class, normalize

FIXTURES = PROJECT_ROOT / "tests" / "fixtures" / "imhex"
COMPILER = shutil.which("kaitai-struct-compiler")
requires_compiler = pytest.mark.skipif(
    COMPILER is None, reason="Kaitai Struct compiler is not installed"
)


def _convert(source: str, bit_order: str = "msb") -> Conversion:
    return convert(parse(tokenize(source)), "test.hexpat", bit_order)


def _findings(conversion: Conversion, severity: Severity) -> list[tuple[int, str]]:
    return [(f.line, f.construct) for f in conversion.findings if f.severity is severity]


def _decode(conversion: Conversion, tmp_path: Path, payload: bytes) -> NormalizedStruct:
    assert COMPILER is not None
    schema = tmp_path / "draft.ksy"
    schema.write_text(conversion.ksy)
    result = compile_python(schema, COMPILER, tmp_path / "generated")
    assert result.ok, result.output
    decoded = KaitaiDecoder(load_parser_class(result.generated[0])).decode(payload)
    assert decoded.message is not None, decoded.error
    assert decoded.trailing_bytes == 0
    return normalize(decoded.message)


class TestLexer:
    def test_tokens_with_positions(self) -> None:
        tokens = tokenize('#pragma endian big\nstruct A {\n  u8 x[0x10]; // note\n};\n')
        assert [(t.kind, t.value, t.line, t.column) for t in tokens[:4]] == [
            (DIRECTIVE, "#pragma endian big", 1, 1),
            (IDENT, "struct", 2, 1),
            (IDENT, "A", 2, 8),
            (OP, "{", 2, 10),
        ]
        assert [t.value for t in tokens[4:10]] == ["u8", "x", "[", "0x10", "]", ";"]
        assert tokens[7].kind == NUMBER and tokens[7].line == 3

    def test_comments_and_multi_character_operators(self) -> None:
        tokens = tokenize('/* a\n b */ x == y && !z :: [[name("n\\"q")]] 1...5')
        values = [t.value for t in tokens[:-1]]
        assert values == ["x", "==", "y", "&&", "!", "z", "::", "[[", "name", "(", '"n\\"q"', ")",
                          "]]", "1", "...", "5"]
        assert tokens[0].line == 2
        assert tokens[10].kind == STRING

    def test_hash_only_starts_directives_at_line_start(self) -> None:
        with pytest.raises(HexpatSyntaxError, match="unexpected character '#'"):
            tokenize("u8 x; #pragma endian big")

    @pytest.mark.parametrize(("source", "message"), [("/* open", "unterminated comment"),
                                                       ("u8 x = `;", "unexpected character")])
    def test_errors_report_location(self, source: str, message: str) -> None:
        with pytest.raises(HexpatSyntaxError, match=message) as exc_info:
            tokenize(source)
        assert exc_info.value.line == 1


@pytest.mark.parametrize(
    ("name", "converted"),
    [("TelemetryMessage", "telemetry_message"), ("sensor_count", "sensor_count"),
     ("itemCount", "item_count"), ("HTTPHeader", "http_header"), ("v2Value", "v2_value"),
     ("_private", "private"), ("123", "x_123")],
)
def test_kaitai_ids(name: str, converted: str) -> None:
    assert kaitai_id(name) == converted


class TestExampleFixture:
    def test_converts_to_the_expected_draft(self) -> None:
        conversion = convert(
            parse(tokenize((FIXTURES / "telemetry_message.hexpat").read_text())),
            "telemetry_message.hexpat",
        )
        assert conversion.ksy == (FIXTURES / "telemetry_message.expected.ksy").read_text()
        assert conversion.status == Status.REVIEW
        assert _findings(conversion, Severity.REVIEW) == [(5, "bit order"), (25, "char array")]
        assert conversion.renames["TelemetryMessage"] == "telemetry_message"

    def test_nested_bitfields_pattern_converts_to_the_shipped_schema(self) -> None:
        conversion = convert(parse(tokenize(NESTED_PATTERN_PATH.read_text())),
                             NESTED_PATTERN_PATH.name)
        assert conversion.ksy == NESTED_SCHEMA_PATH.read_text(), (
            "schema is stale; run: hexpat2ksy convert schemas/demo/nested_bitfields.hexpat "
            "--output-dir schemas/demo --force"
        )
        assert conversion.status == Status.REVIEW
        assert [c for _, c in _findings(conversion, Severity.REVIEW)] == ["bit order"]

    def test_c_style_bit_members_convert_like_bitfield_blocks(self) -> None:
        source = (FIXTURES / "telemetry_message.hexpat").read_text()
        c_style = source.replace("bitfield StatusFlags {", "struct StatusFlags {").replace(
            "bitfield SensorFlags {", "struct SensorFlags {"
        )
        for name in ("active", "priority", "mode", "valid", "quality", "reserved"):
            c_style = c_style.replace(f"    {name} :", f"    u8 {name} :")
        assert "u8 active : 1;" in c_style and "bitfield" not in c_style
        assert convert(parse(tokenize(c_style)), "telemetry_message.hexpat").ksy == (
            FIXTURES / "telemetry_message.expected.ksy"
        ).read_text()

    @requires_compiler
    @pytest.mark.parametrize(
        ("bit_order", "flags_byte", "expected"),
        [
            ("msb", 0b1_011_0010, {"active": True, "priority": 3, "mode": 2}),
            ("lsb", 0b0010_011_1, {"active": True, "priority": 3, "mode": 2}),
        ],
    )
    def test_decodes_a_sample_payload(
        self, tmp_path: Path, bit_order: str, flags_byte: int, expected: dict[str, object]
    ) -> None:
        conversion = convert(
            parse(tokenize((FIXTURES / "telemetry_message.hexpat").read_text())),
            "telemetry_message.hexpat",
            bit_order,
        )
        sensors = struct.pack(">HIf", 7, 1000, 21.5) + bytes([0b1_10_00000 if bit_order == "msb"
                                                             else 0b00000_10_1])
        payload = b"TEST" + bytes([1, 1, flags_byte]) + sensors
        message = _decode(conversion, tmp_path, payload)

        header = message.fields["header"]
        assert isinstance(header, NormalizedStruct)
        assert header.fields["magic"] == "TEST"
        flags = header.fields["flags"]
        assert isinstance(flags, NormalizedStruct)
        assert flags.fields == expected and flags.raw == bytes([flags_byte])
        (sensor,) = message.fields["sensors"]  # type: ignore[misc]
        assert sensor.fields["temperature"] == 21.5
        assert sensor.fields["flags"].fields == {"valid": True, "quality": 2, "reserved": 0}


class TestSupportedConstructs:
    @pytest.fixture
    def conversion(self) -> Conversion:
        source = (FIXTURES / "supported_constructs.hexpat").read_text()
        return convert(parse(tokenize(source)), "supported_constructs.hexpat")

    def test_complete_with_review_notes(self, conversion: Conversion) -> None:
        assert conversion.status == Status.REVIEW
        assert TODO_MARKER not in conversion.ksy
        assert _findings(conversion, Severity.UNSUPPORTED) == []
        assert {construct for _, construct in _findings(conversion, Severity.REVIEW)} == {
            "bit order", "char array", "bool"
        }
        assert _findings(conversion, Severity.IGNORED) == [(4, "#pragma description")]

    def test_draft_content(self, conversion: Conversion) -> None:
        ksy = conversion.ksy
        assert "  id: packet\n  endian: le\n  bit-endian: be\n" in ksy
        assert "      - id: big_value\n        type: u4be\n" in ksy
        assert '        if: "kind == kind::temperature"\n' in ksy
        assert ('        if: "(not (kind == kind::temperature)) and (kind == kind::pressure)"\n'
                in ksy)
        assert '    repeat-expr: "item_count * 2"\n' in ksy
        assert "  - id: flags\n    size: 1\n    type: flags\n" in ksy
        assert '    doc: "Status flags"\n' in ksy
        assert "      - type: b1\n" in ksy  # bit padding
        assert "      - size: 1\n" in ksy  # byte padding
        assert '      - id: "y"\n' in ksy  # YAML would read a bare y as a boolean
        assert "  kind:\n    0: unknown\n    16: temperature\n    17: pressure\n    32: voltage\n" in ksy

    @requires_compiler
    def test_decodes_a_sample_payload(self, conversion: Conversion, tmp_path: Path) -> None:
        items = (
            bytes([0x10]) + struct.pack(">I", 0x01020304) + struct.pack("<f", 21.5) + b"\x00"
            + bytes([0x11]) + struct.pack(">I", 7) + struct.pack("<I", 101325) + b"\x00"
            + bytes([0x20]) + struct.pack(">I", 8) + bytes([9, 8]) + b"\x00"
        )
        path = b"".join(struct.pack("<hh", n, -n) for n in range(1, 7))
        payload = (
            b"TAG1" + bytes([2, 0b1_10_0_0101]) + struct.pack("<H", 3) + items + path
            + b"\x01" + struct.pack("<d", 0.5) + struct.pack("<Q", 0xDEADBEEF)
        )
        fields = _decode(conversion, tmp_path, payload).fields

        flags = fields["flags"]
        assert isinstance(flags, NormalizedStruct)
        assert flags.fields == {"enabled": True, "level": EnumValue("high", 2), "channel": 5}
        items_ = fields["items"]
        assert isinstance(items_, list)
        assert [item.fields for item in items_] == [  # type: ignore[union-attr]
            {"kind": EnumValue("temperature", 16), "big_value": 0x01020304, "celsius": 21.5},
            {"kind": EnumValue("pressure", 17), "big_value": 7, "pascal": 101325},
            {"kind": EnumValue("voltage", 32), "big_value": 8, "raw": [9, 8]},
        ]
        assert len(fields["path"]) == 6  # type: ignore[arg-type]
        assert fields["valid"] == 1 and fields["ratio"] == 0.5
        assert fields["checksum"] == 0xDEADBEEF


class TestUnsupportedConstructs:
    @pytest.fixture
    def conversion(self) -> Conversion:
        source = (FIXTURES / "unsupported_constructs.hexpat").read_text()
        return convert(parse(tokenize(source)), "unsupported_constructs.hexpat")

    def test_every_unsupported_construct_is_reported_with_its_line(
        self, conversion: Conversion
    ) -> None:
        assert conversion.status == Status.INCOMPLETE
        assert _findings(conversion, Severity.UNSUPPORTED) == [
            (3, "#include"),
            (4, "import"),
            (6, "fn"),
            (8, "union"),
            (12, "type 'u24'"),
            (13, "pointer"),
            (14, "match"),
            (18, "while array"),
            (19, "std::assert"),  # only "field == value" converts
            (23, "enum range"),
            (25, "placement offset"),
        ]
        assert _findings(conversion, Severity.IGNORED) == [(21, "[[color]]")]

    def test_draft_marks_each_member_in_place(self, conversion: Conversion) -> None:
        lines = conversion.ksy.splitlines()
        seq = lines[lines.index("seq:") + 1 : lines.index("enums:")]
        assert [line.strip()[:40] for line in seq] == [
            "- id: magic",
            "type: u1",
            "repeat: expr",
            "repeat-expr: 4",
            f"# {TODO_MARKER}: line 12: type 'u24': l"[:40],
            f"# {TODO_MARKER}: line 13: pointer: u32 *"[:40],
            f"# {TODO_MARKER}: line 14: match: match "[:40],
            f"# {TODO_MARKER}: line 18: while array: "[:40],
            f"# {TODO_MARKER}: line 19: std::assert("[:40],
            "- id: tail",
            "type: u1",
        ]
        assert "    10: high\n" in conversion.ksy

    @requires_compiler
    def test_incomplete_draft_still_compiles(self, conversion: Conversion, tmp_path: Path) -> None:
        schema = tmp_path / "draft.ksy"
        schema.write_text(conversion.ksy)
        assert COMPILER is not None
        assert compile_python(schema, COMPILER).ok


class TestDetails:
    def test_missing_endian_pragma_assumes_little_endian(self) -> None:
        conversion = _convert("struct A { u16 x; };\nA a @ 0;")
        assert "  endian: le\n" in conversion.ksy
        assert (2, "byte order") in _findings(conversion, Severity.REVIEW)

    def test_aliases_and_field_endianness(self) -> None:
        conversion = _convert(
            "#pragma endian big\nusing Word = le u16;\nusing Id = Word;\n"
            "struct A { Id id; be Word other; u8 small; };\nA a @ 0;"
        )
        assert "  - id: id\n    type: u2le\n  - id: other\n    type: u2be\n" in conversion.ksy
        assert "  - id: small\n    type: u1\n" in conversion.ksy

    def test_enum_values(self) -> None:
        conversion = _convert(
            "enum E : u16 { A, B = -2, C, D = 0b100, E = 0x10, F = A + 1, G = 0x10 };\n"
            "struct S { E e; };\nS s @ 0;"
        )
        assert "  e:\n    0: a\n    -2: b\n    -1: c\n    4: d\n    16: e\n" in conversion.ksy
        assert (1, "enum value expression") in _findings(conversion, Severity.UNSUPPORTED)
        assert (1, "duplicate enum value") in _findings(conversion, Severity.REVIEW)

    def test_root_without_placement(self) -> None:
        conversion = _convert("struct Inner { u8 x; };\nstruct Outer { Inner inner; };")
        assert "  id: outer\n" in conversion.ksy
        assert (2, "root type") in _findings(conversion, Severity.REVIEW)

    def test_ambiguous_root_without_placement(self) -> None:
        conversion = _convert("struct A { u8 x; };\nstruct B { u8 y; };")
        assert conversion.status == Status.INCOMPLETE
        assert f"# {TODO_MARKER}: no top-level placement found" in conversion.ksy
        assert "seq: []" in conversion.ksy

    def test_c_style_bit_members_are_read_from_whole_bytes(self) -> None:
        conversion = _convert("struct F { u8 a : 3; u8 b : 2; };\nstruct S { F f; };\nS s @ 0;")
        assert "      - id: b\n        type: b2\n" in conversion.ksy
        assert "- type: b3" not in conversion.ksy  # the substream ends at the byte boundary
        assert "  - id: f\n    size: 1\n    type: f\n" in conversion.ksy

    def test_lsb_bit_order(self) -> None:
        conversion = _convert("bitfield F { a : 4; b : 4; };\nstruct S { F f; };\nS s @ 0;", "lsb")
        assert "  bit-endian: le\n" in conversion.ksy

    def test_bit_members_mixed_with_bytes(self) -> None:
        conversion = _convert("struct S { u8 a; u8 b : 4; u8 c : 4; };\nS s @ 0;")
        assert "  - id: b\n    type: b4\n" in conversion.ksy
        assert _findings(conversion, Severity.REVIEW).count((1, "bit member")) == 2

    NESTED_BITFIELDS = (
        "#pragma endian big\n"
        "bitfield Pair { a : 2; b : 2; };\n"
        "bitfield Outer { x : 3; Pair pair; Pair pairs[2]; y : 1; };\n"
        "struct S { Outer outer; u8 tail; };\nS s @ 0;"
    )

    def test_nested_bitfields_are_packed_into_the_outer_width(self) -> None:
        conversion = _convert(self.NESTED_BITFIELDS)
        ksy = conversion.ksy
        assert "  - id: outer\n    size: 2\n    type: outer\n" in ksy  # 3 + 4 + 2 * 4 + 1 bits
        assert "      - id: pair\n        type: pair\n" in ksy  # no substream of its own
        assert "      - id: pairs\n        type: pair\n        repeat: expr\n" in ksy
        assert "  pair:\n    seq:\n      - id: a\n        type: b2\n      - id: b\n        type: b2\n" \
            "  outer:" in ksy  # no padding inside a nested bitfield
        assert _findings(conversion, Severity.UNSUPPORTED) == []

    @requires_compiler
    def test_decodes_nested_bitfields(self, tmp_path: Path) -> None:
        payload = bytes([0b101_10_01_1, 0b1_10_00_11_0, 0x7F])  # x pair pairs[0] pairs[1] y
        message = _decode(_convert(self.NESTED_BITFIELDS), tmp_path, payload)
        outer = message.fields["outer"]
        assert isinstance(outer, NormalizedStruct)
        assert outer.fields["x"] == 0b101 and outer.fields["y"] == 0
        assert outer.fields["pair"].fields == {"a": 0b10, "b": 0b01}  # type: ignore[union-attr]
        assert [p.fields for p in outer.fields["pairs"]] == [  # type: ignore[union-attr]
            {"a": 0b11, "b": 0b10}, {"a": 0b00, "b": 0b11}
        ]
        assert outer.raw == payload[:2] and message.fields["tail"] == 0x7F

    VARIABLE_BITFIELD = (
        "#pragma endian big\n"
        "bitfield Item { v : 4; };\n"
        "bitfield Outer { n : 4; Item items[n]; };\n"
        "struct S { Outer first; Outer rest[2]; u8 tail; };\nS s @ 0;"
    )

    def test_variable_width_bitfield_is_aligned_instead_of_sized(self) -> None:
        conversion = _convert(self.VARIABLE_BITFIELD)
        ksy = conversion.ksy
        assert "  - id: first\n    type: outer\n  - size: 0\n" in ksy
        assert ("  - id: rest\n    type: outer\n    repeat: expr\n    repeat-expr: 2\n"
                "  - size: 0\n") in ksy
        assert ksy.endswith('        repeat-expr: "n"\n')  # no alignment inside the type
        assert _findings(conversion, Severity.REVIEW).count((4, "packed bitfield")) == 2
        assert _findings(conversion, Severity.UNSUPPORTED) == []

    @requires_compiler
    def test_decodes_variable_width_bitfields(self, tmp_path: Path) -> None:
        # first: n=2, 12 bits, aligned to 2 bytes; rest: n=1 (8 bits) and n=0 (4 bits)
        # packed into 12 bits, aligned to 2 bytes
        payload = bytes([0x2A, 0xB0, 0x1C, 0x00, 0x7F])
        message = _decode(_convert(self.VARIABLE_BITFIELD), tmp_path, payload)
        first = message.fields["first"]
        assert isinstance(first, NormalizedStruct)
        assert [item.fields["v"] for item in first.fields["items"]] == [0xA, 0xB]  # type: ignore[union-attr]
        rest = message.fields["rest"]
        assert [[i.fields["v"] for i in r.fields["items"]] for r in rest] == [[0xC], []]  # type: ignore[union-attr]
        assert message.fields["tail"] == 0x7F

    PACKED_ARRAYS = (
        "#pragma endian big\n"
        "bitfield Nibble { v : 4; };\n"
        "bitfield Byte { hi : 4; lo : 4; };\n"
        "struct S { Nibble nibbles[3]; Nibble single; Byte bytes[2]; u8 tail; };\nS s @ 0;"
    )

    def test_bitfield_arrays_in_structs_are_packed(self) -> None:
        ksy = _convert(self.PACKED_ARRAYS).ksy
        assert "  - id: nibbles\n    type: nibble\n    repeat: expr\n" in ksy
        assert "  - id: single\n    size: 1\n    type: nibble\n" in ksy
        # Elements filling whole bytes keep their substreams and raw bytes.
        assert "  - id: bytes\n    size: 1\n    type: byte\n    repeat: expr\n" in ksy

    @requires_compiler
    def test_decodes_packed_bitfield_arrays(self, tmp_path: Path) -> None:
        payload = bytes([0xAB, 0xC0, 0xD0, 0x12, 0x34, 0x7F])  # 3 nibbles in 12 bits, aligned
        message = _decode(_convert(self.PACKED_ARRAYS), tmp_path, payload)
        assert [n.fields["v"] for n in message.fields["nibbles"]] == [0xA, 0xB, 0xC]  # type: ignore[union-attr]
        assert message.fields["single"].fields["v"] == 0xD  # type: ignore[union-attr]
        assert [b.raw for b in message.fields["bytes"]] == [b"\x12", b"\x34"]  # type: ignore[union-attr]
        assert message.fields["tail"] == 0x7F

    def test_variable_width_bitfield_used_in_bitfields_and_structs(self) -> None:
        conversion = _convert(
            "bitfield Item { n : 4; if (n > 1) m : 4; };\nbitfield Outer { Item item; x : 4; };\n"
            "struct S { Outer outer; Item item; };\nS s @ 0;"
        )
        assert _findings(conversion, Severity.UNSUPPORTED) == []
        assert "      - id: item\n        type: item\n" in conversion.ksy  # packed in Outer
        assert "  - id: item\n    type: item\n  - size: 0\n" in conversion.ksy

    def test_parent_references_and_operators(self) -> None:
        conversion = _convert(
            "struct C { u8 data[parent.count << 1]; if (parent.flag && !parent.off || true) "
            "u8 x; };\nstruct P { u8 count; bool flag; bool off; C child; };\nP p @ 0;"
        )
        assert '    repeat-expr: "_parent.count << 1"\n' in conversion.ksy
        assert '        if: "_parent.flag and not _parent.off or true"\n' in conversion.ksy

    @pytest.mark.parametrize(
        ("member", "construct"),
        [
            ("u8 data[sizeof(x)];", "array size"),
            ('u8 data[std::len("a")];', "array size"),
            ("u8 data[];", "unsized array"),
            ("u8 x @ 0x10;", "placement"),
            ("u8 x = 5;", "local variable"),
            ("Other<u8> x;", "template arguments"),
            ("Unknown x;", "unknown type 'Unknown'"),
            ("u128 big;", "type 'u128'"),
            ("char16 wide[4];", "type 'char16'"),
            ("u8 bits[2] : 3;", "array of bit members"),
            ("break;", "break"),
            ("u8 x [[no_unique_address]];", "[[no_unique_address]]"),
        ],
    )
    def test_unsupported_members(self, member: str, construct: str) -> None:
        conversion = _convert(f"struct S {{\n  u8 before;\n  {member}\n  u8 after;\n}};\nS s @ 0;")
        assert (3, construct) in _findings(conversion, Severity.UNSUPPORTED)
        assert conversion.status == Status.INCOMPLETE
        assert "  - id: before\n" in conversion.ksy and "  - id: after\n" in conversion.ksy

    @pytest.mark.parametrize(
        ("source", "construct"),
        [
            ("struct T<X> { X x; };", "template"),
            ("struct D : Base { u8 x; };", "inheritance"),
            ("namespace n { struct A { u8 x; }; }", "namespace"),
            ("#pragma unknown_thing", "#pragma unknown_thing"),
            ("#define X 1", "directive"),
        ],
    )
    def test_unsupported_top_level_statements(self, source: str, construct: str) -> None:
        conversion = _convert(f"{source}\nstruct S {{ u8 x; }};\nS s @ 0;")
        assert (1, construct) in _findings(conversion, Severity.UNSUPPORTED)
        assert "  - id: x\n" in conversion.ksy

    def test_attributes(self) -> None:
        conversion = _convert(
            'struct S { u8 a [[name("Alpha"), comment("first")]]; '
            'u8 b [[format("fmt"), color("00FF00")]]; u8 c [[transform("t")]]; '
            "u8 d [[inline]]; };\nS s @ 0;"
        )
        assert '    doc: "Alpha - first"\n' in conversion.ksy
        assert _findings(conversion, Severity.IGNORED) == [(1, "[[format]]"), (1, "[[color]]")]
        assert {c for _, c in _findings(conversion, Severity.REVIEW)} >= {"[[transform]]",
                                                                         "[[inline]]"}

    def test_native_endian_and_bitfield_order_pragmas_need_review(self) -> None:
        conversion = _convert("#pragma endian native\n#pragma bitfield_order left_to_right\n"
                              "struct S { u16 x; };\nS s @ 0;")
        assert {c for _, c in _findings(conversion, Severity.REVIEW)} >= {
            "#pragma endian native", "#pragma bitfield_order"
        }

    def test_additional_placements_are_reported(self) -> None:
        conversion = _convert("struct S { u8 x; };\nS a @ 0;\nS b @ 0;")
        assert (3, "additional placement") in _findings(conversion, Severity.UNSUPPORTED)

    def test_python_keyword_names_need_review(self) -> None:
        conversion = _convert("struct S { u8 from; };\nS s @ 0;")
        assert (0, "name") in _findings(conversion, Severity.REVIEW)

    @pytest.mark.parametrize(
        ("source", "message"),
        [
            ("struct A { u8 x;", "missing '}'"),
            ("struct { u8 x; };", "expected a name"),
            ("struct A { u8 x; };\nstruct A { u8 y; };", "'A' is defined twice"),
            ("struct A { else u8 x; };", "'else' without 'if'"),
            ("}", "unexpected '}'"),
        ],
    )
    def test_syntax_errors(self, source: str, message: str) -> None:
        with pytest.raises(HexpatSyntaxError, match=message):
            parse(tokenize(source))
