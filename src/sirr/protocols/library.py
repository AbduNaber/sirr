"""The data folder: protocols, settings and recordings of one user (D-19, D-20).

``%USERPROFILE%\\SIRR-Data`` on Windows and ``~/SIRR-Data`` elsewhere, or the
folder ``SIRR_DATA`` names::

    protocols/<name>/   <name>.ksy (and the .hexpat it came from), its conversion
                        report, parser/ (the generated parser), parser-pos/ (the
                        same parser with field positions, for the report only), backups/, draft/,
                        <name>.rules.ini and other rules files (bench.rules.ini),
                        <name>.ini: the settings this protocol changes (optional)
    settings.ini        the display and recording settings of every protocol
    recordings/         sessions, one folder per protocol and port (meter@5005)
    exports/            what ``sirr export`` writes
    sent/               what ``sirr send --keep`` writes
    saved/              saved runs and sends: command lines (D-21)
    .trash/             the trash (D-39): what ``protocol delete``, ``session delete``,
                        ``migrate`` and the terminal's r and q (not kept) moved away
    .cache/checks/      the kept results of the check before start of a shared port
                        (``sirr.run.check_cache``)

No file holds a port: the command gives it (``sirr run meter --port 5005``).
SIRR writes nowhere else. ``protocol add`` fills a protocol folder from a .ksy
or .hexpat file; nothing here runs while monitoring.

``configs/`` and ``rules/`` are the folders of 0.18 and before; ``sirr migrate``
moves them to the new model. ``config_port`` and
``config_protocol`` read such a config for it.
"""

from __future__ import annotations

import ast
import os
import re
import shutil
from dataclasses import dataclass
from datetime import datetime
from importlib import resources
from pathlib import Path

from sirr import winfiles

DATA_ENVIRONMENT = "SIRR_DATA"
DEMO_PORT = 5000
DEMO_WITH_RULES = "demo_with_rule"
DEMO_WITH_RULES_PORT = 5001
CONFIG_SUFFIX = ".config.ini"
RULES_SUFFIX = ".rules.ini"
SETTINGS_FILE = "settings.ini"
# protocols/<name>/parser-pos/, a second parser of the same .ksy made with the
# Kaitai compiler's --read-pos (each field's start and end in ``_debug``), with a copy of the
# schema it was made from (POSITION_SCHEMA). Only the report server uses it (the field under
# the mouse in the Bytes view); the monitor never imports it.
POSITION_PARSER = "parser-pos"
POSITION_SCHEMA = "schema.ksy"
# The one trash (D-39): what protocol delete, session delete and the terminal's r and q move
# away goes to <data>/.trash/<time>-<name>/, keeping the folder each thing was in
# (protocols/meter/, recordings/meter@5005/20261124-145800/). The disk limit of a run removes that
# run's sessions there first (recording/session.py, data_trash_sessions).
TRASH_FOLDER = ".trash"
_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]*")
# A run folder (meter@5005, port-5005-unmatched) or a session folder (20261124-145800-2).
RECORDING_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]*(?:@[0-9]+)?")


class LibraryError(Exception):
    """A protocol that cannot be added or found; the message says why."""


def data_directory() -> Path:
    configured = os.environ.get(DATA_ENVIRONMENT, "").strip()
    return Path(configured).expanduser() if configured else Path.home() / "SIRR-Data"


def config_name(path: Path) -> str:
    """``alpha`` for ``alpha.config.ini`` (and for a plain ``alpha.ini``); for old configs."""
    name = path.name
    for suffix in (CONFIG_SUFFIX, ".ini"):
        if name.lower().endswith(suffix):
            return name[: -len(suffix)]
    return path.stem


@dataclass(frozen=True, slots=True)
class DataFolder:
    root: Path

    @property
    def protocols(self) -> Path:
        return self.root / "protocols"

    @property
    def recordings(self) -> Path:
        return self.root / "recordings"

    @property
    def exports(self) -> Path:
        return self.root / "exports"

    @property
    def settings_file(self) -> Path:
        return self.root / SETTINGS_FILE

    @property
    def saved(self) -> Path:
        """Saved runs and sends (D-21): ``saved/<name>.run``, ``saved/<name>.send``."""
        return self.root / "saved"

    @property
    def temp(self) -> Path:
        """Short-lived files of SIRR's own (such as unsaved text to check): ``.tmp``."""
        return self.root / ".tmp"

    @property
    def configs(self) -> Path:
        """The configs folder of 0.18 and before (``sirr migrate``)."""
        return self.root / "configs"

    def protocol_folder(self, name: str) -> Path:
        return self.protocols / name

    def rules_path(self, protocol: str, name: str | None = None) -> Path:
        """``protocols/<p>/<name>.rules.ini``; the protocol's own file without ``name``."""
        return self.protocol_folder(protocol) / f"{name or protocol}{RULES_SUFFIX}"

    def rules_files(self, protocol: str) -> list[Path]:
        folder = self.protocol_folder(protocol)
        return sorted(folder.glob(f"*{RULES_SUFFIX}")) if folder.is_dir() else []

    def protocol_settings_path(self, protocol: str) -> Path:
        return self.protocol_folder(protocol) / f"{protocol}.ini"

    def protocol_names(self) -> list[str]:
        if not self.protocols.is_dir():
            return []
        return sorted(path.name for path in self.protocols.iterdir() if path.is_dir())

    def config_names(self) -> list[str]:
        """The configs of 0.18 and before, for ``sirr migrate``."""
        if not self.configs.is_dir():
            return []
        return sorted(config_name(path) for path in self.configs.glob(f"*{CONFIG_SUFFIX}"))

    def config_path(self, name: str) -> Path:
        return self.configs / f"{name}{CONFIG_SUFFIX}"

    def recorded_ports(self, protocol: str) -> list[int]:
        """The ports the protocol was recorded on: the ``<p>@<port>`` folders of recordings/."""
        from sirr.run.runspec import split_run_name

        if not self.recordings.is_dir():
            return []
        ports = []
        for path in self.recordings.iterdir():
            split = split_run_name(path.name) if path.is_dir() else None
            if split is not None and split[0] == protocol:
                ports.append(split[1])
        return sorted(ports)

    def ensure(self) -> bool:
        """Create the folder with the demo protocols and the settings file if they are
        missing; True if something was created."""
        created = False
        for folder in (self.protocols, self.recordings):
            if not folder.is_dir():
                folder.mkdir(parents=True, exist_ok=True)
                created = True
        if not self.settings_file.is_file():
            from sirr.run.runspec import settings_text

            self.settings_file.write_text(settings_text(), encoding="utf-8")
            created = True
        created |= install_demo(self)
        return created


def install_demo(data: DataFolder) -> bool:
    """The synthetic demo protocols shipped with the program: ``demo`` with its rules
    template (switched off) and ``demo_with_rule``, the same format with its rules filled
    in (expected values, limits, never_decreases and conditional rules). Nothing that
    exists is replaced; True if a protocol was installed. A demo installed by an
    older version whose schema is still the shipped one gets its position parser."""
    from sirr.protocols.rules_tool import rules_template
    from sirr.protocols.schema import schema_fields

    demo = resources.files("sirr").joinpath("demo")
    installed = False
    for name in ("demo", DEMO_WITH_RULES):
        folder = data.protocol_folder(name)
        if (folder / f"{name}.ksy").is_file():
            _demo_positions(folder, name, demo)
            continue
        installed = True
        parser = folder / "parser"
        parser.mkdir(parents=True, exist_ok=True)
        (folder / f"{name}.ksy").write_bytes(demo.joinpath("demo_protocol.ksy").read_bytes())
        (parser / "demo_protocol.py").write_bytes(demo.joinpath("demo_protocol.py").read_bytes())
        _demo_positions(folder, name, demo)
        rules = data.rules_path(name)
        if not rules.exists():
            if name == DEMO_WITH_RULES:
                rules.write_bytes(demo.joinpath(f"{DEMO_WITH_RULES}.rules.ini").read_bytes())
            else:
                rules.write_text(rules_template(name, schema_fields(folder / f"{name}.ksy")),
                                 encoding="utf-8")
    return installed


def _demo_positions(folder: Path, name: str, demo: object) -> None:
    """The demo's position parser (generated with --read-pos and shipped), when
    the demo has none and its schema is the shipped one."""
    positions = folder / POSITION_PARSER
    try:
        schema = demo.joinpath("demo_protocol.ksy").read_bytes()  # type: ignore[attr-defined]
        if positions.exists() or (folder / f"{name}.ksy").read_bytes() != schema:
            return
        positions.mkdir()
        (positions / "demo_protocol.py").write_bytes(
            demo.joinpath("demo_protocol_pos.py").read_bytes())  # type: ignore[attr-defined]
        (positions / POSITION_SCHEMA).write_bytes(schema)
    except OSError:
        pass  # the Bytes view then shows no field on hover


def protocol_parser(folder: Path) -> Path:
    """The generated parser module of a protocol folder: the one the others do not import.

    Found anew at every start, so that a schema with a new ``meta/id`` (which
    renames the generated module) keeps working.
    """
    parser_folder = folder / "parser"
    modules = (sorted(m for m in parser_folder.glob("*.py") if not m.name.startswith("_"))
               if parser_folder.is_dir() else [])
    if not modules:
        if not folder.is_dir():
            raise LibraryError(f"there is no protocol '{folder.name}' in {folder.parent}")
        raise LibraryError(f"protocol '{folder.name}' has no parser in {parser_folder}; "
                           "add its schema again with: sirr protocol add FILE")
    if len(modules) == 1:
        return modules[0]
    imported: set[str] = set()
    for module in modules:
        imported |= _imported_names(module)
    roots = [module for module in modules if module.stem not in imported]
    if len(roots) != 1:
        names = ", ".join(m.name for m in roots or modules)
        raise LibraryError(f"cannot tell which parser of {parser_folder} to use ({names}); "
                           "add the protocol's schema again with: sirr protocol update FILE")
    return roots[0]


def _imported_names(module: Path) -> set[str]:
    try:
        tree = ast.parse(module.read_text(encoding="utf-8"))
    except (OSError, SyntaxError, ValueError):
        return set()
    names: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            names.update(alias.name.split(".")[0] for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module and node.level == 0:
            names.add(node.module.split(".")[0])
    return names


def check_name(name: str) -> str:
    if not _NAME.fullmatch(name):
        raise LibraryError(f"invalid name {name!r}: use letters, digits, '_' and '-', "
                           "starting with a letter or digit")
    return name


def config_port(path: Path) -> int | None:
    """The port of a config of 0.18 and before (for ``sirr migrate``)."""
    import configparser

    parser = configparser.ConfigParser(interpolation=None)
    try:
        parser.read(path, encoding="utf-8-sig")
        return parser.getint("network", "port")
    except (configparser.Error, ValueError, OSError):
        return None


def config_protocol(path: Path) -> str | None:
    """The protocol of a config of 0.18 and before: ``protocol = NAME``, or the protocol
    folder of a ``parser_module`` path (for ``sirr migrate``)."""
    import configparser

    parser = configparser.ConfigParser(interpolation=None)
    try:
        parser.read(path, encoding="utf-8-sig")
    except (configparser.Error, OSError):
        return None
    named = parser.get("decoder", "protocol", fallback="").strip()
    if named:
        return named
    module = parser.get("decoder", "parser_module", fallback="")
    match = re.search(r"protocols[/\\](" + _NAME.pattern + r")[/\\]parser[/\\]", module)
    return match.group(1) if match else None


def backup(path: Path) -> Path:
    folder = path.parent / "backups"
    folder.mkdir(exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    target = folder / f"{path.stem}-{stamp}{path.suffix}"
    counter = 2
    while target.exists():
        target = folder / f"{path.stem}-{stamp}-{counter}{path.suffix}"
        counter += 1
    shutil.copyfile(path, target)
    return target


def move_to_data_trash(data: DataFolder, paths: list[Path], name: str) -> Path:
    """Move ``paths`` (inside the data folder) into ``<data>/.trash/<time>-<name>/``, each at
    the place it had (``protocols/meter/``); a name taken in the same second gets ``-2``,
    ``-3``. Returns that folder."""
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    target = data.root / TRASH_FOLDER / f"{stamp}-{name}"
    counter = 2
    while target.exists():
        target = data.root / TRASH_FOLDER / f"{stamp}-{name}-{counter}"
        counter += 1
    for path in paths:
        destination = target / path.relative_to(data.root)
        destination.parent.mkdir(parents=True, exist_ok=True)
        # Windows: a file in it may be open for a moment (the report server reads a session).
        winfiles.move(path, destination)
    return target


# Sessions (sirr session delete) ---------------------------------------------


def session_folder(data: DataFolder, text: str) -> Path:
    """The session folder ``text`` names: a folder (``.../recordings/meter@5005/20261124-145800``)
    or ``meter@5005/20261124-145800`` in the data folder's recordings. Only a session folder of
    a run folder of recordings/ is one; anything else raises LibraryError."""
    from sirr.recording.session import is_session_directory

    given = Path(text)
    parts = text.replace("\\", "/").split("/")
    if not given.is_dir() and len(parts) == 2 and all(RECORDING_NAME.fullmatch(part) for part in parts):
        given = data.recordings / parts[0] / parts[1]
    try:
        folder = given.resolve(strict=True)
        recordings = data.recordings.resolve(strict=True)
    except OSError:
        raise LibraryError(f"not a session folder: {text}") from None
    if folder.parent.parent != recordings or not is_session_directory(folder) \
            or folder.parent.name.startswith("."):
        raise LibraryError(f"not a session folder of {data.recordings}: {text}")
    return folder


def recorded_now(session: Path) -> str | None:
    """Who records ``session`` now (the holder of its run folder's lock), or None: a
    session is recorded now when it is the latest of its run folder and the lock is held."""
    from sirr.recording.session import ConfigDirectoryLock, SessionLockedError, is_session_directory, session_order

    run = session.parent
    latest = max((path for path in run.iterdir() if is_session_directory(path)), key=session_order, default=None)
    if latest is None or latest.name != session.name:
        return None
    lock = ConfigDirectoryLock(run)
    try:
        lock.acquire(f"sirr session delete, process {os.getpid()}")
    except SessionLockedError as exc:
        return exc.holder or "another sirr"
    lock.release()
    return None


def refuse_recorded_now(session: Path) -> None:
    """LibraryError when ``session`` is recorded now, saying how to stop its run."""
    holder = recorded_now(session)
    if holder is not None:
        run = session.parent.name
        raise LibraryError(f"{run}/{session.name} is recorded now ({holder}); stop the run first "
                           f"(sirr stop --port {_port_of(run)}), then delete the session")


def delete_session(data: DataFolder, session: Path) -> Path:
    """Move a session folder (from ``session_folder``) into
    ``<data>/.trash/<time>-<run>-<session>/recordings/<run>/<session>/``; returns the first
    folder. A session that is recorded now is refused (``refuse_recorded_now``). When the
    run folder's lock is free it is held during the move, so that no run starts meanwhile (a
    run that starts repairs the sessions that did not end, before it makes its own). Also the
    terminal's r and "no" after q (``sirr.cli.run.trash_session``, D-39)."""
    from sirr.recording.session import ConfigDirectoryLock, SessionLockedError

    run = session.parent
    name = f"{run.name}-{session.name}"
    lock = ConfigDirectoryLock(run)
    try:
        lock.acquire(f"sirr session delete, process {os.getpid()}")
    except SessionLockedError:  # a run has the folder: only a session before its own can go
        refuse_recorded_now(session)
        return move_to_data_trash(data, [session], name)
    try:
        return move_to_data_trash(data, [session], name)
    finally:
        lock.release()


def _port_of(run: str) -> str:
    """The port of a run folder's name (meter@5005, port-5005-unmatched); PORT when it has none."""
    match = re.fullmatch(r"(?:.+@|port-)(\d+)(?:-unmatched)?", run)
    return match.group(1) if match else "PORT"
