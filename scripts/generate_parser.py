"""Generate a Python parser from a Kaitai Struct .ksy schema.

Development utility; not used at application runtime. Generated files must
never be edited manually: change the .ksy file and run this script again.

Usage:
    python scripts/generate_parser.py SCHEMA.ksy [--out-dir DIR] [--read-pos]

The output directory defaults to a ``generated`` directory next to the schema.
``--read-pos`` makes the position parser (each field's start and end in
``_debug``), as the shipped src/sirr/demo/demo_protocol_pos.py.
"""

from __future__ import annotations

import argparse
import shutil
import subprocess
import sys
from collections.abc import Sequence
from pathlib import Path

DEFAULT_COMPILER = "kaitai-struct-compiler"


def build_command(compiler: str, schema: Path, out_dir: Path, read_pos: bool = False) -> list[str]:
    return [compiler, "--target", "python", *(["--read-pos"] if read_pos else []), "--outdir", str(out_dir),
            str(schema)]


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Generate a Python parser from a .ksy schema.")
    parser.add_argument("schema", type=Path, help="path to the .ksy schema")
    parser.add_argument("--out-dir", type=Path, help="output directory (default: <schema dir>/generated)")
    parser.add_argument(
        "--compiler",
        default=DEFAULT_COMPILER,
        help="Kaitai Struct compiler executable (default: %(default)s)",
    )
    parser.add_argument("--read-pos", action="store_true",
                        help="keep each field's start and end (the position parser of the report)")
    args = parser.parse_args(argv)

    schema: Path = args.schema
    if not schema.is_file():
        print(f"error: schema not found: {schema}", file=sys.stderr)
        return 1
    # Also look next to the interpreter, where an offline installation puts the compiler.
    compiler = shutil.which(args.compiler) or shutil.which(
        args.compiler, path=str(Path(sys.executable).parent)
    )
    if compiler is None:
        print(f"error: Kaitai Struct compiler not found: {args.compiler}", file=sys.stderr)
        return 1

    out_dir: Path = args.out_dir or schema.parent / "generated"
    out_dir.mkdir(parents=True, exist_ok=True)
    result = subprocess.run(build_command(compiler, schema, out_dir, args.read_pos), check=False)
    if result.returncode != 0:
        print(f"error: compilation failed with exit code {result.returncode}", file=sys.stderr)
        return result.returncode
    print(f"Generated Python parser for {schema} in {out_dir}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
