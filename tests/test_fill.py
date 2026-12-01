"""``$`` (the current offset): a message filled up to a fixed size.

``padding[1000 - $];`` (or ``u8 fill[1000 - $];``) after fields whose size depends on
counts: the converter writes ``_io.pos``, samples are 1000 bytes, and the recognition
gives the fixed size.
"""

from __future__ import annotations

import shutil
from pathlib import Path

import pytest
import yaml

from hexpat2ksy.compiler import compile_python
from hexpat2ksy.ksy import Status, convert
from hexpat2ksy.lexer import tokenize
from hexpat2ksy.model import Severity
from hexpat2ksy.parser import parse
from hexpat2ksy.sample import SampleGenerator
from sirr.decoding import BYTES_LEFT, KaitaiDecoder, load_parser_class
from sirr.send.ksy_sample import KsySampleGenerator
from sirr.protocols.recognition import recognition

COMPILER = shutil.which("kaitai-struct-compiler")
requires_compiler = pytest.mark.skipif(COMPILER is None, reason="Kaitai Struct compiler is not installed")

PATTERN = """
#pragma endian big
bitfield Flags { a : 3; b : 5; };
struct Item { u16 id; u8 value; };
struct Y {
    u8 kind;
    std::assert(kind == 7, "not Y");
    Flags flags;
    u8 count;
    Item items[count];
    FILL
};
Y y @ 0x00;
"""
PADDING = PATTERN.replace("FILL", "padding[1000 - $];")
ARRAY = PATTERN.replace("FILL", "u8 fill[1000 - $];")


def _seq(source: str) -> list[dict[str, object]]:
    conversion = convert(parse(tokenize(source)), "y.hexpat")
    assert conversion.status != Status.INCOMPLETE, conversion.findings
    return yaml.safe_load(conversion.ksy)["seq"]


def test_padding_and_an_array_up_to_a_size() -> None:
    assert _seq(PADDING)[-1] == {"size": "1000 - _io.pos"}
    assert _seq(ARRAY)[-1] == {"id": "fill", "type": "u1", "repeat": "expr",
                               "repeat-expr": "1000 - _io.pos"}


def test_the_offset_inside_a_bitfield_is_not_converted() -> None:
    conversion = convert(parse(tokenize(
        "bitfield B { a : 4; padding : 4; }; struct M { B b; u8 n[2 - $]; }; M m @ 0;")),
        "m.hexpat")
    assert conversion.status != Status.INCOMPLETE  # outside the bitfield it converts
    conversion = convert(parse(tokenize(
        "bitfield B { a : 4; if ($ == 0) { b : 4; } }; struct M { B b; }; M m @ 0;")), "m.hexpat")
    assert any("inside a bitfield" in f.message
               for f in conversion.findings if f.severity is Severity.UNSUPPORTED)


def test_the_recognized_size_is_the_size_filled_to(tmp_path: Path) -> None:
    for source in (PADDING, ARRAY):
        schema = tmp_path / "y.ksy"
        schema.write_text(convert(parse(tokenize(source)), "y.hexpat").ksy, encoding="utf-8")
        assert recognition(schema).describe() == "ID: kind = 7; size: 1000 bytes"
    nested = tmp_path / "n.ksy"
    nested.write_text("meta: {id: n}\nseq:\n  - {id: body, type: body}\ntypes:\n  body:\n"
                      "    seq:\n      - {id: x, type: u1}\n      - {size: 10 - _io.pos}\n", encoding="utf-8")
    assert recognition(nested).fixed_size is None  # only the root's position counts from the start


@requires_compiler
@pytest.mark.parametrize("source", [PADDING, ARRAY], ids=["padding", "array"])
def test_samples_fill_the_message_and_decode(source: str, tmp_path: Path) -> None:
    assert COMPILER is not None
    schema = tmp_path / "y.ksy"
    schema.write_text(convert(parse(tokenize(source)), "y.hexpat").ksy, encoding="utf-8")
    compiled = compile_python(schema, COMPILER, tmp_path / "generated")
    assert compiled.ok, compiled.output
    decoder = KaitaiDecoder(load_parser_class(compiled.generated[0]), whole=True)
    for seed in range(4):
        for payload in (KsySampleGenerator(schema, 3, seed).valid().payload,
                        SampleGenerator(parse(tokenize(source)), "msb", seed=seed).valid().payload):
            assert len(payload) == 1000
            assert decoder.decode(payload).ok
    longer = decoder.decode(payload + b"\x00")
    assert longer.error is not None and longer.error.kind == BYTES_LEFT
    assert not decoder.decode(payload[:-1]).ok
