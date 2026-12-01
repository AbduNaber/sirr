"""Loading of Kaitai Struct generated Python parser modules from disk."""

from __future__ import annotations

import importlib.util
import sys
import threading
from pathlib import Path
from types import ModuleType

from kaitaistruct import KaitaiStruct


_LOAD_LOCK = threading.Lock()


class ParserLoadError(Exception):
    """Raised when a generated parser module cannot be loaded."""


def load_parser_class(module_path: str | Path, class_name: str | None = None) -> type[KaitaiStruct]:
    """Load a generated parser module and return its root parser class.

    Without ``class_name``, the module must define exactly one top-level
    ``KaitaiStruct`` subclass, which is the case for modules generated from a
    single .ksy file.
    """
    module = _load_module(Path(module_path))
    candidates = {
        name: obj
        for name, obj in vars(module).items()
        if isinstance(obj, type)
        and issubclass(obj, KaitaiStruct)
        and obj is not KaitaiStruct
        and obj.__module__ == module.__name__
    }
    if class_name is not None:
        if class_name not in candidates:
            raise ParserLoadError(f"parser class '{class_name}' not found in {module_path}")
        return candidates[class_name]
    if len(candidates) != 1:
        found = ", ".join(sorted(candidates)) or "none"
        raise ParserLoadError(
            f"expected exactly one top-level KaitaiStruct class in {module_path}, found: {found}"
        )
    return next(iter(candidates.values()))


def _load_module(path: Path) -> ModuleType:
    if not path.is_file():
        raise ParserLoadError(f"parser module not found: {path}")
    module_name = f"_sirr_parser_{path.stem}"
    spec = importlib.util.spec_from_file_location(module_name, path)
    if spec is None or spec.loader is None:
        raise ParserLoadError(f"cannot load parser module: {path}")
    module = importlib.util.module_from_spec(spec)

    # Parsers live in recordings and in the data folder: never write bytecode
    # (__pycache__) next to them. The module is compiled from its source here,
    # and bytecode writing is off while it runs, for the modules it imports.
    # Generated modules import the modules of imported .ksy types by plain
    # name, so the module's directory must be importable while it executes.
    module_dir = str(path.resolve().parent)
    with _LOAD_LOCK:
        dont_write_bytecode = sys.dont_write_bytecode
        sys.dont_write_bytecode = True
        sys.path.insert(0, module_dir)
        try:
            code = compile(path.read_bytes(), str(path), "exec", dont_inherit=True)
            exec(code, module.__dict__)
        except Exception as exc:
            raise ParserLoadError(f"cannot load parser module {path}: {exc}") from exc
        finally:
            sys.path.remove(module_dir)
            sys.dont_write_bytecode = dont_write_bytecode
    return module
