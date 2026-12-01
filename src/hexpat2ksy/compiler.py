"""Invocation of the Kaitai Struct compiler."""

from __future__ import annotations

import shutil
import subprocess
import sys
import tempfile
from dataclasses import dataclass
from pathlib import Path

DEFAULT_COMPILER = "kaitai-struct-compiler"


@dataclass(frozen=True, slots=True)
class CompileResult:
    ok: bool
    output: str
    generated: tuple[Path, ...] = ()


def find_compiler(name: str = DEFAULT_COMPILER) -> str | None:
    """Look on PATH, then next to the running interpreter (an inactive virtual environment)."""
    return shutil.which(name) or shutil.which(name, path=str(Path(sys.executable).parent))


def compile_python(schema: Path, compiler: str, out_dir: Path | None = None,
                   read_pos: bool = False) -> CompileResult:
    """Compile ``schema`` to Python; with ``out_dir``, copy the generated modules there.

    ``read_pos``: the compiler's ``--read-pos``, a parser that also keeps where each field
    starts and ends in ``_debug`` (SIRR's position parser; never the monitor's).

    Compiling into an empty temporary directory first tells exactly which
    modules belong to the schema and leaves ``out_dir`` untouched on failure.
    """
    with tempfile.TemporaryDirectory(prefix="hexpat2ksy-") as temporary:
        result = subprocess.run(
            [compiler, "--target", "python", *(["--read-pos"] if read_pos else []),
             "--outdir", temporary, str(schema)],
            capture_output=True,
            text=True,
            check=False,
        )
        output = (result.stdout + result.stderr).strip()
        modules = sorted(Path(temporary).glob("*.py"))
        if result.returncode != 0 or not modules:
            return CompileResult(False, output)
        if out_dir is None:
            return CompileResult(True, output)
        out_dir.mkdir(parents=True, exist_ok=True)
        generated = []
        for module in modules:
            target = out_dir / module.name
            shutil.copyfile(module, target)
            generated.append(target)
        return CompileResult(True, output, tuple(generated))
