"""``sirr protocol``, ``rules`` and ``config``: the data folder's protocols and rules."""

from __future__ import annotations

import argparse
import os
import sys
from collections.abc import Callable, Sequence
from pathlib import Path

from sirr.protocols.library import DataFolder, LibraryError
from sirr.cli.common import EXIT_CONFIG_ERROR, EXIT_OK, EXIT_STARTUP_ERROR, PROG_NAME, _protocol_argument, data_folder


def protocol_main(argv: Sequence[str]) -> int:
    """``sirr protocol add FILE``, ``update FILE``, ``copy NAME NEW``, ``delete NAME``, ``edit NAME``
    and ``list``."""
    parser = argparse.ArgumentParser(prog=f"{PROG_NAME} protocol",
                                     description="Add, update, copy, delete, list the protocols of the data folder, "
                                     "or edit the settings one of them changes.")
    commands = parser.add_subparsers(dest="command", required=True, metavar="{add,update,copy,delete,edit,list}")
    add = commands.add_parser(
        "add", help="add a protocol from a .ksy or .hexpat file",
        description="Add a protocol from a Kaitai schema (.ksy) or an ImHex pattern (.hexpat, "
        "converted to .ksy first). The Kaitai compiler checks the schema and generates its "
        "parser; a rules template is made when there is none. A protocol that exists already "
        "is not replaced: use update. The command gives the port: sirr run NAME --port N.")
    update = commands.add_parser(
        "update", help="replace a protocol's schema with a changed .ksy or .hexpat file",
        description="Replace the schema and parser of a protocol that exists, from a changed "
        ".ksy or .hexpat file (the old schema is kept in backups/). Its rules files and "
        "recordings stay as they are; the command tells which fields were added or "
        "removed and checks every rules file of the protocol.")
    for sub in (add, update):
        sub.add_argument("file", type=Path, help="the .ksy or .hexpat file" + (
            "; or the protocol's name: the file it was last built from (D-36)" if sub is update else ""))
        sub.add_argument("--name", help="protocol name (default: the file name)")
        sub.add_argument("--bit-order", choices=("msb", "lsb"), default="msb",
                         help="bitfield bit order of a .hexpat (default: %(default)s)")
    add.add_argument("--port", type=int, help="the port of the run command that is printed at the end")
    copy = commands.add_parser(
        "copy", help="copy a protocol under a new name (a variant: a malformed sender, a next revision)",
        description="Copy a protocol's folder under a new name: its source (.hexpat or .ksy), "
        "its settings and every rules file, PROTOCOL.* renamed NEW.*; the parser is generated "
        "again. The original is not touched. A name that exists is refused.")
    copy.add_argument("name", metavar="PROTOCOL", help="the protocol to copy")
    copy.add_argument("new", metavar="NEW", help="the name of the copy")
    delete = commands.add_parser(
        "delete", help="move a protocol, with its rules files, to the trash",
        description="Move a protocol's folder (schema, parser, rules files, settings) into the "
        "data folder's .trash folder, after asking. Recordings are not touched.")
    delete.add_argument("name", help="protocol name")
    delete.add_argument("--yes", action="store_true", help="do not ask")
    edit_text = "open the settings NAME changes (protocols/NAME/NAME.ini) in your editor; every save is checked"
    edit = commands.add_parser("edit", help=edit_text, description=edit_text[0].upper() + edit_text[1:]
                               + ". The file is made with every setting of settings.ini commented out.")
    edit.add_argument("name", metavar="NAME", help="protocol name")
    commands.add_parser("list", help="the protocols, their parsers, rules files and recorded ports",
                        description="List the protocols of the data folder.")
    args = parser.parse_args(argv)
    from sirr.protocols.add import add_protocol, copy_protocol, delete_protocol, deletion, list_protocols

    data = data_folder()
    if args.command == "list":
        rows = list_protocols(data)
        if not rows:
            print(f"No protocols in {data.protocols}.")
            return EXIT_OK
        width = max(len("PROTOCOL"), *(len(str(row["name"])) for row in rows)) + 2
        print(f"{'PROTOCOL':<{width}}{'FROM':<9}{'PARSER':<24}{'RULES':<28}RECORDED ON PORT")
        for row in rows:
            rules = ", ".join(row["rules"]) or "-"  # type: ignore[arg-type]
            ports = ", ".join(map(str, row["ports"])) or "-"  # type: ignore[arg-type]
            print(f"{row['name']!s:<{width}}{row['source'] or '-'!s:<9}{row['parser']!s:<24}{rules:<28}{ports}")
        print(f"\nData folder: {data.root}")
        print(f"Settings: {data.settings_file}")
        return EXIT_OK
    if args.command == "delete":
        return _delete_protocol(data, args.name, args.yes, deletion, delete_protocol)
    if args.command == "edit":
        return _edit_protocol_settings(data, args.name)
    if args.command == "copy":
        try:
            result = copy_protocol(data, args.name, args.new)
        except LibraryError as exc:
            print(f"{PROG_NAME}: {exc}", file=sys.stderr)
            return EXIT_CONFIG_ERROR
        for line in result.lines:
            print(line)
        return EXIT_OK
    port = getattr(args, "port", None)
    if port is not None and not 1 <= port <= 65535:
        parser.error("--port must be 1-65535")
    if args.command == "update" and not args.file.is_file() and args.name is None:
        # D-36: `sirr protocol update meter` builds meter again from the file it was built from.
        from sirr.protocols.add import is_installed, remembered_source

        named = str(args.file)
        known = remembered_source(data, named) if is_installed(data, named) else None
        if known is not None:
            args.file, args.name = known, named
    try:
        result = add_protocol(data, args.file, args.name, port, args.bit_order,
                              update=args.command == "update")
    except LibraryError as exc:
        print(f"{PROG_NAME}: {exc}", file=sys.stderr)
        return EXIT_CONFIG_ERROR
    for line in result.lines:
        print(line, file=sys.stdout if result.ok else sys.stderr)
    # Where each problem is, as compilers write it (an editor's terminal opens the place).
    for problem in result.problems:
        print(f"{problem.file}:{problem.line}:{problem.column}: {problem.severity}: {problem.message}",
              file=sys.stdout if result.ok else sys.stderr)
    return EXIT_OK if result.ok else EXIT_CONFIG_ERROR


def _delete_protocol(data: DataFolder, name: str, yes: bool, deletion, delete_protocol) -> int:  # type: ignore[no-untyped-def]
    try:
        paths = deletion(data, name)
    except LibraryError as exc:
        print(f"{PROG_NAME}: {exc}", file=sys.stderr)
        return EXIT_CONFIG_ERROR
    print(f"Protocol {name}: these go to the trash ({data.root / '.trash'}):")
    for path in paths:
        print(f"  {path.relative_to(data.root)}{os.sep if path.is_dir() else ''}")
    print("Recordings stay.")
    if not yes:
        if not sys.stdin.isatty():
            print(f"{PROG_NAME}: nothing was deleted; to delete without a question add --yes", file=sys.stderr)
            return EXIT_CONFIG_ERROR
        try:
            answer = input(f"Delete protocol {name}? y/N ").strip().lower()
        except EOFError:
            answer = ""
        if answer not in ("y", "yes"):
            print("Nothing was deleted.")
            return EXIT_OK
    try:
        target = delete_protocol(data, name)
    except OSError as exc:
        print(f"{PROG_NAME}: cannot move {name} to the trash: {exc}", file=sys.stderr)
        return EXIT_STARTUP_ERROR
    print(f"Deleted: moved to {target}")
    return EXIT_OK


def _edit_protocol_settings(data: DataFolder, name: str) -> int:
    """``sirr protocol edit NAME``: the settings the protocol changes, ``<p>.ini``."""
    from sirr.run.runspec import SettingsError, load_settings, settings_text

    found = _protocol_argument(data, name)
    if found != name:
        print(f"{PROG_NAME}: {found}", file=sys.stderr)
        return EXIT_CONFIG_ERROR
    path = data.protocol_settings_path(name)
    if not path.exists():
        path.write_text(settings_text(load_settings(data), protocol=name), encoding="utf-8")

    def check() -> tuple[bool, list[str]]:
        try:
            values = load_settings(data, name)
        except SettingsError as exc:
            return False, [f"settings error: {exc}"]
        return True, [f"OK: {name} listens on {values.bind_ip}, refresh {values.refresh_rate_hz:g} Hz, "
                      f"NO DATA after {values.no_data_timeout_seconds:g} s, "
                      f"{values.max_file_size_mb} MB per file, "
                      f"{values.max_total_size_mb or 'no'} MB limit"]

    return _edit_and_check(path, check, f"{PROG_NAME} protocol edit {name}")


def _rules_target(data: DataFolder, name: str, rules: str | None) -> tuple[Path, Path] | str:
    """A protocol's rules file (``<p>.rules.ini``, or ``<rules>.rules.ini``) and its schema."""
    found = _protocol_argument(data, name)
    if found != name:
        return found
    if rules is not None:
        from sirr.protocols.library import check_name

        try:
            check_name(rules)
        except LibraryError as exc:
            return str(exc)
    schema = data.protocol_folder(name) / f"{name}.ksy"
    path = data.rules_path(name, rules)
    if rules is not None and not path.is_file():
        # Since 0.23.4 a misspelt --rules name is an error, not a new empty
        # file that checks "OK" (a new rules file comes from sirr rules copy).
        names = ", ".join(sorted(f.name.removesuffix(".rules.ini") for f in data.rules_files(name))) or "none"
        return (f"{name} has no rules file {rules} ({rules}.rules.ini); its rules files: {names}. "
                f"A new one: {PROG_NAME} rules copy {name} {rules}")
    if not path.is_file():
        # The protocol's own rules file is missing: start one from the schema.
        from sirr.protocols.rules_tool import rules_template
        from sirr.protocols.schema import schema_fields

        path.write_text(rules_template(name, schema_fields(schema)), encoding="utf-8")
    return path, schema


def _rules_result(rules: Path, schema: Path | None, table: str | None = None,
                  as_json: bool = False, text: Path | None = None) -> tuple[bool, list[str], list[str]]:
    """Check a rules file: whether it is fine, notes on what was checked, and the result
    (its first line the summary, then the problems; with ``table``, the decision tables
    after them; with ``as_json``, the result as one JSON text instead). With ``text``, the
    file checked is that one (the unsaved text of ``rules``); the result names ``rules``."""
    import json

    from sirr.protocols.rules_tool import check_rules
    from sirr.protocols.schema import SchemaError, schema_fields

    notes = []
    fields = None
    if schema is not None:
        try:
            fields = schema_fields(schema)
        except SchemaError as exc:
            notes.append(f"  cannot read the schema: {exc}")
    if fields is None:
        notes.append("  (the protocol's schema is not in the data folder: only the file's syntax is checked)")
    if not (text or rules).is_file():
        return False, notes, ["the file does not exist yet"]
    result = check_rules(text or rules, fields, table)
    if as_json:
        data = {"file": str(rules.resolve()), "schema_checked": fields is not None, **result.as_json()}
        return result.ok, [], [json.dumps(data, indent=2)]
    tables: list[str] = []
    for item in result.tables or []:
        tables += ["", *item.lines()]
    if result.tables == []:
        tables = ["", f"no rules for {table}" if table else "no rules"]
    return result.ok, notes, [result.summary(), *map(str, result.problems), *tables]


def _check_and_print(rules: Path, schema: Path | None, table: str | None = None,
                     as_json: bool = False, text: Path | None = None) -> bool:
    ok, notes, lines = _rules_result(rules, schema, table, as_json, text)
    if as_json:
        print(lines[0])
        return ok
    print(f"Rules: {rules.resolve()}")
    for line in [*notes, *lines[1:], lines[0]]:  # the summary last
        print(line)
    return ok


def _check_text(data: DataFolder, rules: Path, schema: Path | None, table: str | None, as_json: bool) -> bool:
    """``rules check --stdin``: the text on standard input is checked as ``rules``'s text, from
    a file in the data folder's ``.tmp`` (never next to the user's file), removed after."""
    import tempfile

    text = sys.stdin.buffer.read().decode("utf-8-sig", errors="replace")
    data.temp.mkdir(parents=True, exist_ok=True)
    handle, name = tempfile.mkstemp(dir=data.temp, prefix="rules-check-", suffix=".rules.ini")
    try:
        with os.fdopen(handle, "w", encoding="utf-8", newline="") as file:
            file.write(text)
        return _check_and_print(rules, schema, table, as_json, Path(name))
    finally:
        Path(name).unlink(missing_ok=True)


def _edit_and_check(path: Path, check: Callable[[], tuple[bool, list[str]]], check_command: str) -> int:
    """Open ``path`` for editing and check it: after every save, or when the editor closes."""
    import subprocess

    from sirr.protocols import editor

    try:
        chosen = editor.choose_editor()
    except OSError as exc:
        print(f"{PROG_NAME}: {exc}. Edit {path} by hand, then run: {check_command}", file=sys.stderr)
        return EXIT_STARTUP_ERROR
    if chosen.command is None:
        try:
            editor.open_with_default_program(path)
        except (OSError, subprocess.CalledProcessError) as exc:
            print(f"{PROG_NAME}: cannot open {path} ({exc}). Edit it by hand, then run: {check_command}",
                  file=sys.stderr)
            return EXIT_STARTUP_ERROR
        print(f"Opened {path.resolve()} in your editor.")
        if not sys.stdin.isatty():
            print(f"Check it after saving: {check_command}")
            return EXIT_OK
        print("Every save is checked here. Press Enter when you are done.", flush=True)
        ok = editor.watch_edits(path, check, editor.enter_pressed(), lambda line: print(line, flush=True))
        print("Done." if ok else f"Done, with problems left (see above; {check_command} shows them again).")
        return EXIT_OK if ok else EXIT_CONFIG_ERROR
    while True:
        print(f"Opening {path.resolve()} - close the editor to check it.", flush=True)
        try:
            editor.edit_file(path, chosen.command)
        except OSError as exc:
            print(f"{PROG_NAME}: cannot open an editor ({exc}). Edit {path} by hand, then run: "
                  f"{check_command}", file=sys.stderr)
            return EXIT_STARTUP_ERROR
        ok, lines = check()
        for line in lines:
            print(line)
        if ok:
            return EXIT_OK
        if not sys.stdin.isatty():
            return EXIT_CONFIG_ERROR
        try:
            again = input("Open it again to correct it? [Y/n] ").strip().lower()
        except (EOFError, KeyboardInterrupt):
            again = "n"
        if again not in ("", "y", "yes"):
            return EXIT_CONFIG_ERROR


def config_main(argv: Sequence[str]) -> int:
    """``sirr config copy`` and ``config edit`` of 0.18: for one release, they print the new
    command (D-20, rule 6)."""
    parser = argparse.ArgumentParser(
        prog=f"{PROG_NAME} config",
        description="Configs are gone (0.19): a protocol is its format and its rules, and the "
        "command gives the port. This command only prints what to type instead.")
    commands = parser.add_subparsers(dest="command", required=True, metavar="{copy,edit}")
    edit = commands.add_parser("edit", help="(gone) where the settings are now")
    edit.add_argument("config", metavar="NAME")
    copy = commands.add_parser("copy", help="(gone) how to run a protocol on another port or with other rules")
    copy.add_argument("config", metavar="NAME")
    copy.add_argument("new", metavar="NEW")
    copy.add_argument("--port", type=int)
    args = parser.parse_args(argv)
    data = data_folder()
    protocol = args.config
    if args.command == "edit":
        print(f"{PROG_NAME}: configs are gone. The port is given on the command line: "
              f"{PROG_NAME} run {protocol} --port PORT. The settings of every protocol are in "
              f"{data.settings_file}; the settings one protocol changes: {PROG_NAME} protocol edit {protocol}",
              file=sys.stderr)
        return EXIT_CONFIG_ERROR
    port = args.port or "PORT"
    print(f"{PROG_NAME}: configs are gone. Another device or port: {PROG_NAME} run {protocol} --port {port}. "
          f"Another set of rules: copy {data.rules_path(protocol)} to {data.rules_path(protocol, args.new)}, "
          f"edit it with {PROG_NAME} rules edit {protocol} --rules {args.new}, and run "
          f"{PROG_NAME} run {protocol} --port {port} --rules {args.new}", file=sys.stderr)
    return EXIT_CONFIG_ERROR


def migrate_main(argv: Sequence[str]) -> int:
    """``sirr migrate [--dry-run]``: a data folder of 0.18 or before moved to the model of 0.19."""
    from sirr.protocols.library import data_directory
    from sirr.protocols.migrate import migrate, needs_migration

    parser = argparse.ArgumentParser(
        prog=f"{PROG_NAME} migrate",
        description="Move a data folder of a version before 0.19 to the layout of this version: "
        "each config becomes a saved run (saved/NAME.run: the protocol and the port, and --rules NAME "
        "when the config had its own rules file), rules files move next to their protocol, the "
        "settings a config changed go to protocols/<p>/<p>.ini, and configs/ and rules/ go to the "
        "data folder's .trash. Recordings are not touched and still open.")
    parser.add_argument("--dry-run", action="store_true", help="print the changes and change nothing")
    args = parser.parse_args(argv)
    data = DataFolder(data_directory())
    if not needs_migration(data):
        print(f"Nothing to migrate: {data.root} has no configs folder.")
        return EXIT_OK
    data.ensure()
    result = migrate(data, dry_run=args.dry_run)
    print("Would do:" if args.dry_run else "Done:")
    for line in result.lines:
        print(f"  {line}")
    for problem in result.problems:
        print(f"Note: {problem}", file=sys.stderr)
    if args.dry_run:
        print(f"Nothing was changed. Run {PROG_NAME} migrate to do it.")
    elif result.saved:
        first = next(iter(result.saved))
        print(f"Start a saved run with: {PROG_NAME} run --saved {first}; each line also works "
              f"as a command: {PROG_NAME} run {result.saved[first]}")
    return EXIT_OK


def rules_main(argv: Sequence[str]) -> int:
    """``sirr rules check PROTOCOL [--rules NAME]``, ``rules edit PROTOCOL [--rules NAME]`` and
    ``rules copy PROTOCOL NEW [--from NAME]``."""
    parser = argparse.ArgumentParser(prog=f"{PROG_NAME} rules",
                                     description="Check, edit or copy a rules file of a protocol: "
                                     "protocols/<p>/<p>.rules.ini, or --rules NAME for another one.")
    commands = parser.add_subparsers(dest="command", required=True, metavar="{check,edit,copy}")
    for command, text in (("check", "check the rules file against the protocol's schema"),
                          ("edit", "open the rules file in your editor; every save is checked")):
        sub = commands.add_parser(command, help=text, description=text[0].upper() + text[1:] + ".")
        sub.add_argument("protocol", metavar="PROTOCOL", help="protocol name")
        sub.add_argument("--rules", metavar="NAME", help="another rules file of the protocol "
                         "(protocols/<p>/NAME.rules.ini; it must exist: a new one comes from sirr rules copy)")
        if command == "check":
            sub.add_argument("--table", nargs="?", const="", metavar="FIELD",
                             help="also show the rules of every field (or of FIELD) as a decision table: "
                                  "one column per condition field, one row per alternative")
            sub.add_argument("--json", action="store_true", help="print the result as JSON")
            sub.add_argument("--stdin", action="store_true",
                             help="check the text on standard input as the rules file's text (an editor's "
                                  "unsaved text); the file itself is not read or changed")
    copy = commands.add_parser(
        "copy", help="a new rules file of the protocol, as a copy of one it has",
        description="Write protocols/<p>/NEW.rules.ini as a copy of <p>.rules.ini (or of "
        "NAME.rules.ini with --from NAME). A name that exists is refused. --rules NEW selects it.")
    copy.add_argument("protocol", metavar="PROTOCOL", help="protocol name")
    copy.add_argument("new", metavar="NEW", help="the name of the new rules file (NEW.rules.ini)")
    copy.add_argument("--from", dest="source", metavar="NAME", help="copy NAME.rules.ini instead of <p>.rules.ini")
    args = parser.parse_args(argv)
    if args.command == "copy":
        from sirr.protocols.add import copy_rules

        try:
            lines = copy_rules(data_folder(), args.protocol, args.new, args.source)
        except LibraryError as exc:
            print(f"{PROG_NAME}: {exc}", file=sys.stderr)
            return EXIT_CONFIG_ERROR
        for line in lines:
            print(line)
        return EXIT_OK
    data = data_folder()
    target = _rules_target(data, args.protocol, args.rules)
    if isinstance(target, str):
        print(f"{PROG_NAME}: {target}", file=sys.stderr)
        return EXIT_CONFIG_ERROR
    rules, schema = target
    option = f" --rules {args.rules}" if args.rules else ""
    if args.command == "check" and args.stdin:
        return EXIT_OK if _check_text(data, rules, schema, args.table, args.json) else EXIT_CONFIG_ERROR
    if args.command == "check":
        return EXIT_OK if _check_and_print(rules, schema, args.table, args.json) else EXIT_CONFIG_ERROR

    def check() -> tuple[bool, list[str]]:
        ok, notes, lines = _rules_result(rules, schema)
        return ok, [*lines, *(note.strip() for note in notes)]

    return _edit_and_check(rules, check, f"{PROG_NAME} rules check {args.protocol}{option}")
