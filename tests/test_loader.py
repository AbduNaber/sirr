from __future__ import annotations

import sys
from pathlib import Path

import pytest
from kaitaistruct import KaitaiStruct

from demo_messages import DEMO_PARSER_PATH
from sirr.decoding import ParserLoadError, load_parser_class

FAKE_PARSER_HEADER = "from kaitaistruct import KaitaiStruct\n"


def test_loads_demo_parser_root_class() -> None:
    parser_class = load_parser_class(DEMO_PARSER_PATH)
    assert parser_class.__name__ == "DemoProtocol"
    assert issubclass(parser_class, KaitaiStruct)


def test_explicit_class_name(tmp_path: Path) -> None:
    path = tmp_path / "multi.py"
    path.write_text(FAKE_PARSER_HEADER + "class A(KaitaiStruct): pass\nclass B(KaitaiStruct): pass\n")
    assert load_parser_class(path, class_name="B").__name__ == "B"


def test_ambiguous_root_class_is_rejected(tmp_path: Path) -> None:
    path = tmp_path / "multi.py"
    path.write_text(FAKE_PARSER_HEADER + "class A(KaitaiStruct): pass\nclass B(KaitaiStruct): pass\n")
    with pytest.raises(ParserLoadError, match="exactly one.*found: A, B"):
        load_parser_class(path)


def test_unknown_class_name_is_rejected(tmp_path: Path) -> None:
    path = tmp_path / "single.py"
    path.write_text(FAKE_PARSER_HEADER + "class A(KaitaiStruct): pass\n")
    with pytest.raises(ParserLoadError, match="'Missing' not found"):
        load_parser_class(path, class_name="Missing")


def test_module_without_parser_class_is_rejected(tmp_path: Path) -> None:
    path = tmp_path / "empty.py"
    path.write_text(FAKE_PARSER_HEADER)
    with pytest.raises(ParserLoadError, match="found: none"):
        load_parser_class(path)


def test_missing_module_is_rejected(tmp_path: Path) -> None:
    with pytest.raises(ParserLoadError, match="not found"):
        load_parser_class(tmp_path / "missing.py")


def test_failing_module_is_rejected(tmp_path: Path) -> None:
    path = tmp_path / "broken.py"
    path.write_text("raise RuntimeError('incompatible runtime')\n")
    with pytest.raises(ParserLoadError, match="incompatible runtime"):
        load_parser_class(path)


def test_sibling_modules_can_be_imported(tmp_path: Path) -> None:
    # Generated parsers import the modules of imported .ksy types by plain name.
    (tmp_path / "loader_test_imported_type.py").write_text(
        FAKE_PARSER_HEADER + "class Imported(KaitaiStruct): pass\n"
    )
    path = tmp_path / "root.py"
    path.write_text(
        FAKE_PARSER_HEADER
        + "import loader_test_imported_type\n"
        + "class Root(KaitaiStruct):\n"
        + "    imported = loader_test_imported_type.Imported\n"
    )
    path_before = list(sys.path)
    try:
        assert load_parser_class(path).__name__ == "Root"
        assert sys.path == path_before
    finally:
        sys.modules.pop("loader_test_imported_type", None)


@pytest.mark.parametrize("folder", ["session/parser", "protocols/demo"])
def test_loading_writes_no_bytecode_next_to_the_parser(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, folder: str
) -> None:
    # A session's parser copy and a protocol in the data folder: Python must not
    # write __pycache__ there, even when bytecode writing is on.
    directory = tmp_path / folder
    directory.mkdir(parents=True)
    path = directory / "demo.py"
    path.write_text(DEMO_PARSER_PATH.read_text())
    (directory / "loader_test_bytecode_type.py").write_text(
        FAKE_PARSER_HEADER + "class Imported(KaitaiStruct): pass\n"
    )
    root = directory / "root.py"
    root.write_text(
        FAKE_PARSER_HEADER
        + "import loader_test_bytecode_type\n"
        + "class Root(KaitaiStruct):\n"
        + "    imported = loader_test_bytecode_type.Imported\n"
    )
    monkeypatch.setattr(sys, "dont_write_bytecode", False)
    monkeypatch.delenv("PYTHONDONTWRITEBYTECODE", raising=False)
    try:
        assert load_parser_class(path).__name__ == "DemoProtocol"
        assert load_parser_class(root).__name__ == "Root"
        assert sys.dont_write_bytecode is False
    finally:
        sys.modules.pop("loader_test_bytecode_type", None)
    assert sorted(p.name for p in directory.iterdir()) == [
        "demo.py", "loader_test_bytecode_type.py", "root.py"
    ]
