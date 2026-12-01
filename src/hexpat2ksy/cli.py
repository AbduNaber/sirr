"""hexpat2ksy: convert ImHex patterns to draft Kaitai schemas and activate reviewed schemas.

Development utility; the monitor does not use it at runtime.
"""

from __future__ import annotations

import argparse
import os
import re
import sys
import tempfile
from collections.abc import Sequence
from datetime import datetime, timezone
from pathlib import Path

from hexpat2ksy.compiler import DEFAULT_COMPILER, compile_python, find_compiler
from hexpat2ksy.ksy import TODO_MARKER, Status, convert
from hexpat2ksy.lexer import HexpatSyntaxError, tokenize
from hexpat2ksy.model import Severity
from hexpat2ksy.parser import parse
from hexpat2ksy.report import render_report

PROG_NAME = "hexpat2ksy"
DEFAULT_DRAFTS_DIR = Path("schemas/drafts")
DEFAULT_ACTIVE_SCHEMA = Path("schemas/protocol.ksy")
DEFAULT_GENERATED_DIR = Path("schemas/generated")
# A name of --name: one file name, so that NAME.ksy stays next to the default active schema.
SCHEMA_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]*")

EXIT_OK = 0
EXIT_INCOMPLETE = 1  # a draft was written but needs manual completion
EXIT_FAILED = 2  # nothing was written or the request was refused


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog=PROG_NAME,
        description="Convert ImHex patterns (.hexpat) to draft Kaitai schemas (.ksy) "
        "and activate reviewed schemas.",
    )
    commands = parser.add_subparsers(dest="command", required=True)

    convert_parser = commands.add_parser(
        "convert", help="convert a .hexpat file into a draft .ksy and a conversion report"
    )
    convert_parser.add_argument("pattern", type=Path, help="ImHex pattern file")
    convert_parser.add_argument(
        "-o", "--output-dir", type=Path, default=DEFAULT_DRAFTS_DIR,
        help="directory for the draft and the report (default: %(default)s)",
    )
    convert_parser.add_argument(
        "--bit-order", choices=("msb", "lsb"), default="msb",
        help="bit order of bitfields: msb = first member in the most significant bits "
        "(default: %(default)s)",
    )
    convert_parser.add_argument(
        "--force", action="store_true", help="replace an existing draft and report"
    )
    _add_common(convert_parser)

    activate_parser = commands.add_parser(
        "activate", help="make a reviewed draft the active schema and generate its parser"
    )
    activate_parser.add_argument("draft", type=Path, help="reviewed .ksy draft")
    activate_parser.add_argument(
        "--replace", action="store_true",
        help="replace an existing active schema (a backup is kept)",
    )
    activate_parser.add_argument(
        "--generated-dir", type=Path, default=DEFAULT_GENERATED_DIR,
        help="output directory of the generated parser (default: %(default)s)",
    )
    activate_parser.add_argument(
        "--name", metavar="NAME",
        help="activate one of several protocols: as NAME.ksy next to the active schema "
        "(schemas/NAME.ksy), with its parser in GENERATED_DIR/NAME/",
    )
    _add_common(activate_parser)

    args = parser.parse_args(argv)
    return _convert(args) if args.command == "convert" else _activate(args)


def _add_common(parser: argparse.ArgumentParser) -> None:
    parser.add_argument(
        "--active-schema", type=Path, default=DEFAULT_ACTIVE_SCHEMA,
        help="the active schema, which is never overwritten silently (default: %(default)s)",
    )
    parser.add_argument(
        "--compiler", default=DEFAULT_COMPILER,
        help="Kaitai Struct compiler executable (default: %(default)s)",
    )


def _convert(args: argparse.Namespace) -> int:
    source: Path = args.pattern
    try:
        text = source.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as exc:
        return _fail(f"cannot read {source}: {exc}")

    stem = source.name.removesuffix(".hexpat") or source.stem
    draft = args.output_dir / f"{stem}.ksy"
    report = args.output_dir / f"{stem}.report.md"
    active = args.active_schema.resolve()
    for path in (draft, report):
        if path.resolve() == active:
            return _fail(f"refusing to write {path}: it is the active schema; "
                         "choose another --output-dir")
        if path.exists() and not args.force:
            return _fail(f"{path} already exists; use --force to replace it")

    generated_at = datetime.now(timezone.utc)
    try:
        pattern = parse(tokenize(text))
    except HexpatSyntaxError as exc:
        _write(report, render_report(None, source, None, generated_at, args.bit_order,
                                     "not run", syntax_error=str(exc)), args.force)
        print(f"Report: {report}")
        return _fail(f"syntax error in {source}: {exc}")

    conversion = convert(pattern, source.name, args.bit_order)
    _write(draft, conversion.ksy, args.force)
    compiler = find_compiler(args.compiler)
    compiled = None
    if compiler is None:
        check = "skipped (compiler not found)"
    else:
        compiled = compile_python(draft, compiler)
        if not compiled.ok:
            check = "failed:\n\n```\n" + compiled.output + "\n```"
        elif compiled.output:
            check = "passed, with compiler messages:\n\n```\n" + compiled.output + "\n```"
        else:
            check = "passed"
    _write(report, render_report(conversion, source, draft, generated_at, args.bit_order, check),
           args.force)

    counts = {severity: 0 for severity in Severity}
    for finding in conversion.findings:
        counts[finding.severity] += 1
    print(f"Draft:  {draft}")
    print(f"Report: {report}")
    print(f"Status: {conversion.status} ({counts[Severity.UNSUPPORTED]} unsupported, "
          f"{counts[Severity.REVIEW]} to review, {counts[Severity.IGNORED]} ignored)")
    if compiled is not None and not compiled.ok:
        print("The Kaitai compiler rejected the draft; see the report.")
        return EXIT_INCOMPLETE
    return EXIT_INCOMPLETE if conversion.status == Status.INCOMPLETE else EXIT_OK


def _activate(args: argparse.Namespace) -> int:
    draft: Path = args.draft
    active: Path = args.active_schema
    generated_dir: Path = args.generated_dir
    if args.name is not None:
        if not SCHEMA_NAME.fullmatch(args.name):
            return _fail(f"invalid --name {args.name!r}: use letters, digits, '_' and '-'")
        if args.name == active.stem:
            return _fail(f"--name {args.name} is the default active schema {active}; omit --name")
        active = active.parent / f"{args.name}.ksy"
        generated_dir = generated_dir / args.name
    if not draft.is_file():
        return _fail(f"draft not found: {draft}")
    if draft.resolve() == active.resolve():
        return _fail(f"{draft} is already the active schema")
    text = draft.read_text(encoding="utf-8")
    todos = text.count(TODO_MARKER)
    if todos:
        return _fail(f"{draft} still contains {todos} {TODO_MARKER} marker(s); "
                     "complete the draft and remove them first")
    compiler = find_compiler(args.compiler)
    if compiler is None:
        return _fail(f"Kaitai Struct compiler not found: {args.compiler}; "
                     "it is needed to generate the parser")
    check = compile_python(draft, compiler)
    if not check.ok:
        return _fail(f"the Kaitai compiler rejected {draft}:\n{check.output}")

    if active.exists() and active.read_text(encoding="utf-8") == text:
        print(f"{active} already has this content; regenerating its parser.")
    else:
        if active.exists():
            if not args.replace:
                return _fail(f"{active} already exists; use --replace to replace it "
                             "(the current version is backed up first)")
            print(f"Backed up {active} to {_backup(active)}")
        _atomic_write(active, text)
        print(f"Activated {draft} as {active}")

    result = compile_python(active, compiler, generated_dir)
    if not result.ok:
        return _fail(f"generating the parser failed:\n{result.output}")
    for module in result.generated:
        print(f"Generated {module}")
    print(f"To monitor with it, add the reviewed schema as a protocol:\n\n  sirr protocol add {active}")
    return EXIT_OK


def _backup(path: Path) -> Path:
    directory = path.parent / "backups"
    directory.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S")
    content = path.read_bytes()
    for attempt in range(1, 1000):
        suffix = "" if attempt == 1 else f"-{attempt}"
        target = directory / f"{path.stem}-{stamp}{suffix}{path.suffix}"
        try:
            with target.open("xb") as file:
                file.write(content)
                file.flush()
                os.fsync(file.fileno())
        except FileExistsError:
            continue
        return target
    raise FileExistsError(f"cannot create a backup of {path}")


def _write(path: Path, text: str, replace: bool) -> None:
    if replace:
        _atomic_write(path, text)
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("x", encoding="utf-8") as file:
        file.write(text)


def _atomic_write(path: Path, text: str) -> None:
    """Write via a temporary file and rename, so readers never see a partial file."""
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, temporary = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as file:
            file.write(text)
            file.flush()
            os.fsync(file.fileno())
        os.replace(temporary, path)
    except BaseException:
        Path(temporary).unlink(missing_ok=True)
        raise


def _fail(message: str) -> int:
    print(f"{PROG_NAME}: {message}", file=sys.stderr)
    return EXIT_FAILED


if __name__ == "__main__":
    raise SystemExit(main())
