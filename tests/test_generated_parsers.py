"""Checks that committed generated parsers match their .ksy schemas."""

from __future__ import annotations

import shutil
from pathlib import Path

import pytest

import generate_parser
from conftest import NESTED_PARSER_PATH, NESTED_SCHEMA_PATH
from demo_messages import DEMO_PARSER_PATH, DEMO_SCHEMA_PATH

SHIPPED_PARSERS = [(DEMO_SCHEMA_PATH, DEMO_PARSER_PATH), (NESTED_SCHEMA_PATH, NESTED_PARSER_PATH)]

requires_compiler = pytest.mark.skipif(
    shutil.which(generate_parser.DEFAULT_COMPILER) is None,
    reason="Kaitai Struct compiler is not installed",
)


@requires_compiler
@pytest.mark.parametrize(("schema", "parser"), SHIPPED_PARSERS)
def test_shipped_parsers_are_up_to_date(tmp_path: Path, schema: Path, parser: Path) -> None:
    assert generate_parser.main([str(schema), "--out-dir", str(tmp_path)]) == 0
    regenerated = tmp_path / parser.name
    assert regenerated.read_text() == parser.read_text(), (
        f"generated parser is stale; run: python scripts/generate_parser.py "
        f"schemas/demo/{schema.name}"
    )


@pytest.mark.parametrize("parser", [parser for _, parser in SHIPPED_PARSERS])
def test_shipped_parsers_are_marked_as_generated(parser: Path) -> None:
    first_line = parser.read_text().splitlines()[0]
    assert first_line.startswith("# This is a generated file!")


def test_generator_rejects_missing_schema(tmp_path: Path) -> None:
    assert generate_parser.main([str(tmp_path / "missing.ksy")]) == 1


def test_generator_rejects_missing_compiler(tmp_path: Path) -> None:
    args = [str(DEMO_SCHEMA_PATH), "--out-dir", str(tmp_path), "--compiler", "no-such-ksc"]
    assert generate_parser.main(args) == 1
    assert not any(tmp_path.iterdir())


@requires_compiler
def test_generator_reports_compile_errors(tmp_path: Path) -> None:
    schema = tmp_path / "invalid.ksy"
    schema.write_text("meta:\n  id: invalid\nseq:\n  - id: field\n    type: unknown_type\n")
    assert generate_parser.main([str(schema), "--out-dir", str(tmp_path / "out")]) != 0
