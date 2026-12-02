"""``sirr protocol add``, ``update`` and ``delete``: the protocols of the data folder.

``add`` makes a .ksy or .hexpat file a protocol ready to monitor; a protocol
that is installed already is refused (``update`` replaces it). ``update`` does
the same for an installed protocol and then tells which fields were added or
removed and checks every rules file of the protocol. ``delete`` moves a
protocol's folder (with its rules files) into the data folder's ``.trash``
(recordings stay: each session has its own parser copy).

A .hexpat is first converted to .ksy (the hexpat2ksy package). An incomplete conversion is
kept as a draft with its report and never becomes a parser. A schema the Kaitai
compiler rejects is not installed. Otherwise the schema is installed (the
previous one kept in backups/), its parser generated, and a rules template made
when there is none yet; existing rules files are never touched. No config and
no port: the command gives the port (D-20).

The same schema is also compiled with the compiler's ``--read-pos`` into
``parser-pos/`` (with a copy of the schema), which the report server uses to tell which field
holds a byte (the Bytes view). The monitor never imports it. If the compiler cannot make it,
the protocol is still installed, with a note.
"""

from __future__ import annotations

import json
import os
import shutil
import tempfile
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path

from sirr import winfiles
from sirr.protocols.library import (
    POSITION_PARSER,
    POSITION_SCHEMA,
    RULES_SUFFIX,
    DataFolder,
    LibraryError,
    backup,
    check_name,
    move_to_data_trash,
)
from sirr.protocols.problems import ERROR, Problem, kaitai_messages, origin_line
from sirr.protocols.recognition import recognition
from sirr.protocols.rules_tool import rules_template
from sirr.protocols.schema import SchemaError, schema_fields, schema_id


SOURCE_FILE = "source.json"  # where a protocol was added or updated from (D-36)


@dataclass(slots=True)
class AddResult:
    name: str
    lines: list[str] = field(default_factory=list)  # what happened, to print
    ok: bool = True
    # D-36: where each problem is in the file given (for an editor's Problems).
    problems: list[Problem] = field(default_factory=list)


def remembered_source(data: DataFolder, name: str) -> Path | None:
    """The file a protocol was last added or updated from (D-36); None when not known."""
    try:
        found = json.loads((data.protocol_folder(name) / SOURCE_FILE).read_text(encoding="utf-8"))
        return Path(found["path"])
    except (OSError, ValueError, KeyError, TypeError):
        return None


def protocol_of_source(data: DataFolder, source: Path) -> str | None:
    """The installed protocol last built from ``source``; None when none was."""
    wanted = _same_file_key(source)
    for folder in sorted(data.protocols.iterdir()) if data.protocols.is_dir() else []:
        known = remembered_source(data, folder.name)
        if known is not None and _same_file_key(known) == wanted and is_installed(data, folder.name):
            return folder.name
    return None


def _same_file_key(path: Path) -> str:
    text = str(path.resolve()) if path.exists() else str(path.absolute())
    return os.path.normcase(text)


def is_installed(data: DataFolder, name: str) -> bool:
    """Whether the protocol has a schema installed (a draft alone is not one)."""
    return (data.protocol_folder(name) / f"{name}.ksy").is_file()


def add_protocol(data: DataFolder, source: Path, name: str | None = None, port: int | None = None,
                 bit_order: str = "msb", compiler_name: str | None = None, update: bool = False) -> AddResult:
    """Add a protocol; with ``update``, replace the schema of an installed one."""
    from hexpat2ksy.compiler import DEFAULT_COMPILER, compile_python, find_compiler

    if not source.is_file():
        raise LibraryError(f"file not found: {source}")
    suffix = source.suffix.lower()
    if suffix not in (".ksy", ".hexpat"):
        raise LibraryError(f"{source.name}: give a Kaitai schema (.ksy) or an ImHex pattern (.hexpat)")
    given = name
    name = check_name(name or source.stem)
    data.ensure()
    folder = data.protocol_folder(name)
    option = f" --name {name}" if given else ""
    if update and not is_installed(data, name):
        raise LibraryError(f"there is no protocol {name}; to add it: sirr protocol add {source}{option}")
    if not update and is_installed(data, name):
        raise LibraryError(f"protocol {name} exists already; to replace its schema: "
                           f"sirr protocol update {source}{option}")
    before = _fields_of(folder / f"{name}.ksy") if update else None
    result = AddResult(name)
    compiler = find_compiler(compiler_name or DEFAULT_COMPILER)
    if compiler is None:
        raise LibraryError("the Kaitai Struct compiler was not found; it comes with the "
                           "SIRR package (tools/)")

    origins: list[int | None] | None = None  # a .hexpat's converted lines -> its lines
    if suffix == ".hexpat":
        converted = _convert(source, folder, name, bit_order, compiler, result)
        if converted is None:
            result.ok = False
            return result
        schema_text, origins = converted
    else:
        try:
            schema_text = source.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError) as exc:
            raise LibraryError(f"cannot read {source}: {exc}") from exc
        from hexpat2ksy.ksy import TODO_MARKER

        markers = [number for number, line in enumerate(schema_text.splitlines(), start=1)
                   if TODO_MARKER in line]
        if markers:
            result.ok = False
            result.lines.append(f"{source.name} is an incomplete draft: complete it at the "
                                f"{TODO_MARKER} markers (lines {', '.join(map(str, markers))}) "
                                "and remove them; nothing was installed")
            result.problems += [Problem(str(source), number, 1, ERROR, f"{TODO_MARKER}: complete this part of the draft "
                                        "and remove the marker") for number in markers]
            return result

    # Check with the compiler before anything is replaced.
    staging = folder / ".staging"
    shutil.rmtree(staging, ignore_errors=True)
    staging.mkdir(parents=True, exist_ok=True)  # a file left in it (Windows) does not stop the command
    try:
        staged = staging / f"{name}.ksy"
        staged.write_text(schema_text, encoding="utf-8")
        check = compile_python(staged, compiler, staging / "parser")
        if not check.ok:
            result.ok = False
            result.lines.append(f"The Kaitai compiler rejected the schema; nothing was installed:\n{check.output}")
            result.problems += _kaitai_problems(source, check.output, schema_text, origins)
            return result
        try:
            module_name = schema_id(staged)
            fields = schema_fields(staged)
        except SchemaError as exc:
            raise LibraryError(str(exc)) from exc
        positions = compile_python(staged, compiler, staging / POSITION_PARSER, read_pos=True)
        parser = folder / "parser"
        # The old parsers go aside first, both or neither: on Windows a file that another sirr
        # reads at this moment keeps its folder in place, and then nothing is changed at all.
        _set_aside([parser, folder / POSITION_PARSER], Path(tempfile.mkdtemp(prefix="old-", dir=staging)))
        schema = folder / f"{name}.ksy"
        if schema.exists() and schema.read_text(encoding="utf-8") != schema_text:
            result.lines.append(f"Kept the previous schema as {backup(schema)}")
        schema.write_text(schema_text, encoding="utf-8")
        if positions.ok:  # the schema it was made from: the report compares a session's copy
            shutil.copyfile(schema, staging / POSITION_PARSER / POSITION_SCHEMA)
        if suffix == ".hexpat" and source.resolve() != (folder / source.name).resolve():
            shutil.copyfile(source, folder / f"{name}.hexpat")
        shutil.move(str(staging / "parser"), parser)
        if positions.ok:  # else none: never one of another schema
            shutil.move(str(staging / POSITION_PARSER), folder / POSITION_PARSER)
    finally:
        shutil.rmtree(staging, ignore_errors=True)
    shutil.rmtree(folder / "draft", ignore_errors=True)  # a draft completed and installed
    modules = sorted(parser.glob("*.py"))
    module = next((m for m in modules if m.stem == module_name), modules[0])
    result.lines.append(f"Installed {schema} and generated its parser {module}")
    if not positions.ok:
        reason = positions.output.strip().splitlines()[-1:] or ["no output"]
        result.lines.append("Note: the parser with field positions could not be generated "
                            f"({reason[0]}); the Bytes view shows no field under the mouse")
    result.lines.append(f"Recognized by {recognition(schema).describe()}")

    rules = data.rules_path(name)
    if rules.exists():
        result.lines.append(f"Kept the rules {rules}")
    else:
        rules.write_text(rules_template(name, fields), encoding="utf-8")
        result.lines.append(f"Created the rules template {rules} ({len([f for f in fields if not f.is_structure])} "
                            "fields, all commented out)")
    if before is not None:
        result.lines += _field_changes(before, fields)
        result.lines += _rules_checks(data, name, fields)
    result.lines.append(f"Ready: sirr run {name} --port {port if port is not None else 'PORT'}")
    if not source.resolve().is_relative_to(data.protocols.resolve()):  # not a draft, not a copy of a protocol
        (folder / SOURCE_FILE).write_text(json.dumps({"path": str(source.resolve())}, indent=2) + "\n", encoding="utf-8")
    return result


def _kaitai_problems(source: Path, output: str, ksy_text: str, origins: list[int | None] | None) -> list[Problem]:
    """Kaitai's messages on the file given: its lines for a .ksy; for a .hexpat, the lines of
    the pattern the converted schema's lines came from."""
    found = []
    for line, column, message in kaitai_messages(output, ksy_text):
        if origins is not None:
            line, column = origin_line(origins, line), 1
            message = f"{message} (in the converted schema)"
        found.append(Problem(str(source), line, column, ERROR, f"Kaitai: {message}"))
    return found


def _fields_of(schema: Path) -> list[str] | None:
    try:
        return [item.path for item in schema_fields(schema) if not item.is_structure]
    except SchemaError:
        return None


def _field_changes(before: list[str] | None, fields: list) -> list[str]:  # type: ignore[type-arg]
    """Which fields the new schema added and removed."""
    if before is None:
        return []
    after = [item.path for item in fields if not item.is_structure]
    added = [path for path in after if path not in before]
    removed = [path for path in before if path not in after]
    if not added and not removed:
        return ["Fields: the same as before"]

    def listed(paths: list[str]) -> str:
        shown = ", ".join(paths[:10])
        return shown + (f" and {len(paths) - 10} more" if len(paths) > 10 else "")

    lines = []
    if added:
        lines.append(f"Fields added ({len(added)}): {listed(added)}")
    if removed:
        lines.append(f"Fields removed ({len(removed)}): {listed(removed)}")
    return lines


def _rules_checks(data: DataFolder, protocol: str, fields: list) -> list[str]:  # type: ignore[type-arg]
    """Every rules file of the protocol, checked against the new schema."""
    from sirr.protocols.rules_tool import check_rules

    lines = []
    for rules in data.rules_files(protocol):
        checked = check_rules(rules, fields)
        lines.append(f"Rules {rules.name}: {checked.summary()}")
        lines += [str(problem) for problem in checked.problems if problem.severity == "error"]
        if not checked.ok:
            name = rules.name[:-len(RULES_SUFFIX)]
            option = "" if name == protocol else f" --rules {name}"
            lines.append(f"  fix them with: sirr rules edit {protocol}{option}")
    return lines


def copy_rules(data: DataFolder, protocol: str, new: str, source: str | None = None) -> list[str]:
    """``sirr rules copy PROTOCOL NEW [--from NAME]`` (D-32): ``protocols/<p>/NEW.rules.ini``
    as a copy of ``<p>.rules.ini`` (or of ``NAME.rules.ini``); a name that exists is refused."""
    protocol = check_name(protocol)
    new = check_name(new)
    if not data.protocol_folder(protocol).is_dir():
        known = ", ".join(data.protocol_names()) or "none"
        raise LibraryError(f"there is no protocol {protocol} (protocols: {known})")
    original = data.rules_path(protocol, check_name(source) if source else None)
    if not original.is_file():
        names = ", ".join(path.name for path in data.rules_files(protocol)) or "none"
        raise LibraryError(f"{protocol} has no rules file {original.name} (its rules files: {names})")
    target = data.rules_path(protocol, new)
    if target.exists():
        raise LibraryError(f"{protocol} has a rules file {target.name} already; give another name")
    shutil.copyfile(original, target)
    option = "" if new == protocol else f" --rules {new}"
    return [f"Copied {original} to {target}",
            f"Edit it with: sirr rules edit {protocol}{option}",
            f"Use it with: sirr run {protocol} --port PORT{option}"]


def copy_protocol(data: DataFolder, protocol: str, new: str) -> AddResult:
    """``sirr protocol copy PROTOCOL NEW`` (D-32): the protocol folder copied under a new
    name. The source (``.hexpat`` and ``.ksy``), the settings ``<p>.ini`` and every rules
    file are copied, ``<p>.*`` renamed ``NEW.*``; the parser is generated again from the
    copied schema. The original is not touched; a name that exists is refused."""
    protocol = check_name(protocol)
    new = check_name(new)
    folder = data.protocol_folder(protocol)
    if not is_installed(data, protocol):
        known = ", ".join(data.protocol_names()) or "none"
        raise LibraryError(f"there is no protocol {protocol} with a schema (protocols: {known})"
                           if not folder.is_dir() else f"protocol {protocol} has no schema installed: "
                           "complete its draft and add it first")
    target = data.protocol_folder(new)
    if target.exists():
        raise LibraryError(f"protocol {new} exists already; give another name")
    renamed = lambda path: path.name if not path.name.startswith(protocol + ".") \
        else new + path.name[len(protocol):]  # noqa: E731
    target.mkdir(parents=True)
    copied: list[str] = []
    try:
        # Rules and settings first: add_protocol keeps rules files that exist.
        for path in [*data.rules_files(protocol), data.protocol_settings_path(protocol)]:
            if path.is_file():
                shutil.copyfile(path, target / renamed(path))
                copied.append(renamed(path))
        result = add_protocol(data, folder / f"{protocol}.ksy", new)
        if not result.ok:
            raise LibraryError("\n".join(result.lines))
        for path in (folder / f"{protocol}.hexpat", folder / f"{protocol}.report.md"):
            if path.is_file():
                shutil.copyfile(path, target / renamed(path))
                copied.append(renamed(path))
    except BaseException:
        shutil.rmtree(target, ignore_errors=True)
        raise
    result.lines.insert(0, f"Copied protocol {protocol} to {target}"
                        + (f" ({', '.join(sorted(copied))})" if copied else ""))
    return result


def _set_aside(folders: list[Path], place: Path) -> None:
    """Move the generated parser folders that exist into ``place`` before the new ones take
    their place (the caller removes ``place``). All or nothing: when one cannot be moved
    because a file in it stays open in another program (Windows), those moved go back and
    LibraryError says so; nothing was changed then."""
    moved: list[Path] = []
    try:
        for folder in folders:
            if os.path.lexists(folder):
                winfiles.retry(lambda: os.rename(folder, place / folder.name), winfiles.MOVE_ATTEMPTS)
                moved.append(folder)
    except PermissionError:
        for folder in reversed(moved):
            os.rename(place / folder.name, folder)
        raise LibraryError(f"{folders[len(moved)]} could not be replaced: a file in it is open in another "
                           "program (a sirr run or sirr report reading it); nothing was changed, "
                           "run the command again") from None


def deletion(data: DataFolder, name: str) -> list[Path]:
    """What ``protocol delete`` moves to the trash: the protocol folder, with its rules
    files and settings. Raises LibraryError for an unknown protocol."""
    name = check_name(name)
    folder = data.protocol_folder(name)
    if not folder.is_dir():
        known = ", ".join(data.protocol_names()) or "none"
        raise LibraryError(f"there is no protocol {name} (protocols: {known})")
    return [folder]


def delete_protocol(data: DataFolder, name: str) -> Path:
    """Move what ``deletion`` lists into ``<data>/.trash/<time>-<name>/``, keeping the folder
    it was in (protocols/); returns that folder."""
    return move_to_data_trash(data, deletion(data, name), check_name(name))


def _convert(source: Path, folder: Path, name: str, bit_order: str, compiler: str,
             result: AddResult) -> tuple[str, list[int | None]] | None:
    """The converted schema of a complete conversion and, for each of its lines, the
    pattern line it came from; None (with the reasons and the problems) otherwise."""
    from hexpat2ksy.compiler import compile_python
    from hexpat2ksy.ksy import Status, convert
    from hexpat2ksy.lexer import HexpatSyntaxError, tokenize
    from hexpat2ksy.model import Severity
    from hexpat2ksy.parser import parse
    from hexpat2ksy.report import render_report

    try:
        text = source.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as exc:
        raise LibraryError(f"cannot read {source}: {exc}") from exc
    draft_folder = folder / "draft"
    draft_folder.mkdir(parents=True, exist_ok=True)
    draft = draft_folder / f"{name}.ksy"
    report = draft_folder / f"{name}.report.md"
    now = datetime.now(timezone.utc)
    install = f"Add the protocol from the completed draft: `sirr protocol add {draft}`"
    try:
        pattern = parse(tokenize(text))
    except HexpatSyntaxError as exc:
        report.write_text(render_report(None, source, None, now, bit_order, "not run",
                                        syntax_error=str(exc)), encoding="utf-8")
        result.lines.append(f"{source.name} has a syntax error: {exc}\nReport: {report}")
        result.problems.append(Problem(str(source), exc.line, exc.column, ERROR, f"syntax error: {exc}"))
        return None
    conversion = convert(pattern, source.name, bit_order)
    draft.write_text(conversion.ksy, encoding="utf-8")
    compiled = compile_python(draft, compiler)
    check = "passed" if compiled.ok else "failed:\n\n```\n" + compiled.output + "\n```"
    report.write_text(render_report(conversion, source, draft, now, bit_order, check,
                                    install_step=install), encoding="utf-8")
    unsupported = [f for f in conversion.findings if f.severity is Severity.UNSUPPORTED]
    review = [f for f in conversion.findings if f.severity is Severity.REVIEW]
    result.problems += [Problem(str(source), max(1, f.line), max(1, f.column),
                                ERROR if f.severity is Severity.UNSUPPORTED else "warning",
                                f"{f.construct}: {f.message}" + ("" if f.severity is Severity.UNSUPPORTED else " (review)"))
                        for f in conversion.findings if f.severity in (Severity.UNSUPPORTED, Severity.REVIEW)]
    if conversion.status == Status.INCOMPLETE:
        lines = [f"{source.name} could not be converted completely; no parser was made:"]
        lines += [f"  line {f.line}: {f.message}" for f in unsupported]
        lines += [f"The draft and its report are in {draft_folder}.",
                  f"Complete {draft} (remove its TODO markers) and run: sirr protocol add {draft}"]
        result.lines.append("\n".join(lines))
        return None
    if not compiled.ok:
        result.lines.append(f"The converted schema was rejected by the Kaitai compiler; see {report}")
        result.problems += _kaitai_problems(source, compiled.output, conversion.ksy, conversion.origins)
        return None
    result.lines.append(f"Converted {source.name}" + (f" ({len(review)} assumptions to review in {report})"
                                                      if review else ""))
    shutil.copyfile(report, folder / f"{name}.report.md")
    return conversion.ksy, conversion.origins


def list_protocols(data: DataFolder) -> list[dict[str, object]]:
    """Each protocol with its source, parser state, rules files and recorded ports."""
    rows = []
    for name in data.protocol_names():
        folder = data.protocol_folder(name)
        source = ".hexpat" if (folder / f"{name}.hexpat").exists() else ".ksy" if (folder / f"{name}.ksy").exists() \
            else (".hexpat" if (folder / "draft").is_dir() else "")
        if any((folder / "parser").glob("*.py")):
            state = "ok"
        elif (folder / "draft").is_dir():
            state = "draft needs completing"
        else:
            state = "no parser"
        rows.append({"name": name, "source": source, "parser": state,
                     "rules": [path.name[:-len(RULES_SUFFIX)] for path in data.rules_files(name)],
                     "ports": data.recorded_ports(name)})
    return rows
