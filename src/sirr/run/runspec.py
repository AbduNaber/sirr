"""What one ``sirr run`` monitors: a run description built from the command (D-20, D-26).

A protocol is its format and its rules; the command gives the port. The
settings of all protocols are in ``<data folder>/settings.ini`` (made with the
defaults), and a protocol may change some of them in ``protocols/<p>/<p>.ini``.
No file holds a port, and nothing here reads a config file.
"""

from __future__ import annotations

import configparser
import ipaddress
import math
import os
import re
import shlex
from dataclasses import dataclass, replace
from pathlib import Path

from sirr.protocols.library import RULES_SUFFIX, TRASH_FOLDER, DataFolder, protocol_parser, LibraryError

DEFAULT_BIND_IP = "0.0.0.0"
DEFAULT_QUEUE_CAPACITY = 1024
DEFAULT_REFRESH_RATE_HZ = 25.0
DEFAULT_NO_DATA_TIMEOUT_SECONDS = 5.0
DEFAULT_ARRAY_COLLAPSE_THRESHOLD = 16
DEFAULT_MAX_FILE_SIZE_MB = 100
DEFAULT_RECORDING_QUEUE_CAPACITY = 4096
DEFAULT_MAX_TOTAL_SIZE_MB = 10240

RUN_NAME = re.compile(r"(?P<protocol>[A-Za-z0-9][A-Za-z0-9_-]*)@(?P<port>\d{1,5})")


class SettingsError(Exception):
    """A settings file that cannot be read or holds an invalid value."""


class RunError(Exception):
    """A run that cannot be described: an unknown protocol, no parser, a missing rules file."""


@dataclass(frozen=True, slots=True)
class Settings:
    """The display and recording settings (``settings.ini``, then ``<p>.ini``)."""

    bind_ip: str = DEFAULT_BIND_IP
    queue_capacity: int = DEFAULT_QUEUE_CAPACITY
    refresh_rate_hz: float = DEFAULT_REFRESH_RATE_HZ
    no_data_timeout_seconds: float = DEFAULT_NO_DATA_TIMEOUT_SECONDS
    array_collapse_threshold: int = DEFAULT_ARRAY_COLLAPSE_THRESHOLD
    max_file_size_mb: int = DEFAULT_MAX_FILE_SIZE_MB
    max_total_size_mb: int = DEFAULT_MAX_TOTAL_SIZE_MB  # 0: unlimited
    recording_queue_capacity: int = DEFAULT_RECORDING_QUEUE_CAPACITY


# (section, key) -> Settings field and its parser.
_KEYS: dict[tuple[str, str], str] = {
    ("network", "bind_ip"): "bind_ip",
    ("processing", "queue_capacity"): "queue_capacity",
    ("monitor", "refresh_rate_hz"): "refresh_rate_hz",
    ("monitor", "no_data_timeout_seconds"): "no_data_timeout_seconds",
    ("monitor", "array_collapse_threshold"): "array_collapse_threshold",
    ("recording", "max_file_size_mb"): "max_file_size_mb",
    ("recording", "max_total_size_mb"): "max_total_size_mb",
    ("recording", "queue_capacity"): "recording_queue_capacity",
}
_SECTIONS = {section for section, _ in _KEYS}
# Keys of the configs of 0.18 and before that have no place in a settings file (D-20).
_NOT_SETTINGS: dict[tuple[str, str], str] = {
    ("network", "port"): "the command gives the port: sirr run NAME --port N",
    ("decoder", "protocol"): "the command names the protocol: sirr run NAME --port N",
    ("decoder", "parser_module"): "a protocol's parser is in its parser/ folder",
    ("decoder", "parser_class"): "the parser's class is found in the module",
    ("recording", "directory"): "sessions go to the data folder's recordings folder",
    ("recording", "enabled"): "recording is always on",
    ("rules", "file"): "rules files are in the protocol's folder: --rules NAME selects one",
}


def settings_text(values: Settings | None = None, protocol: str | None = None) -> str:
    """The text of ``settings.ini`` (or of ``<p>.ini`` with ``protocol``) for ``values``.

    In ``<p>.ini`` every line is a comment: the protocol changes a setting by
    uncommenting it.
    """
    values = values or Settings()
    mark = "; " if protocol else ""
    if protocol:
        head = (f"; Settings that the protocol {protocol} changes. Each line here replaces the\n"
                f"; line of settings.ini for this protocol; remove the ';' before a line to use it.\n")
    else:
        head = ("; SIRR settings for every protocol. A protocol can change a setting in\n"
                "; protocols/<name>/<name>.ini (sirr protocol edit NAME). No port, no path:\n"
                "; the command gives the port (sirr run NAME --port N).\n")
    return head + f"""
[network]
; IPv4 address to listen on; 0.0.0.0 listens on all interfaces.
{mark}bind_ip = {values.bind_ip}

[processing]
; Datagrams waiting for decoding; when full, new datagrams are dropped and counted.
{mark}queue_capacity = {values.queue_capacity}

[monitor]
; Terminal refreshes per second.
{mark}refresh_rate_hz = {values.refresh_rate_hz:g}
; Seconds without datagrams before NO DATA.
{mark}no_data_timeout_seconds = {values.no_data_timeout_seconds:g}
; Arrays longer than this start collapsed.
{mark}array_collapse_threshold = {values.array_collapse_threshold}

[recording]
; A group of recording files rotates before it exceeds this size.
{mark}max_file_size_mb = {values.max_file_size_mb}
; Limit for all sessions of one protocol on one port together; 0 disables it.
{mark}max_total_size_mb = {values.max_total_size_mb}
; Records waiting to be written; when full, records are dropped and counted.
{mark}queue_capacity = {values.recording_queue_capacity}
"""


def read_settings(path: Path, base: Settings | None = None) -> Settings:
    """``base`` (the defaults) with the values of the file ``path`` applied.

    A file that does not exist changes nothing. Unknown sections and keys, and
    the keys of old configs, are errors that name the file.
    """
    values = base or Settings()
    if not path.is_file():
        return values
    parser = configparser.ConfigParser(interpolation=None)
    try:
        with path.open(encoding="utf-8-sig") as file:  # also as saved by Notepad with a BOM
            parser.read_file(file)
    except (OSError, UnicodeDecodeError) as exc:
        raise SettingsError(f"cannot read {path}: {exc}") from exc
    except configparser.Error as exc:
        raise SettingsError(f"invalid INI syntax in {path}: {exc}") from exc
    if parser.defaults():
        raise SettingsError(f"{path}: [DEFAULT] section is not supported")
    changes: dict[str, object] = {}
    for section in parser.sections():
        for key, value in parser[section].items():
            if (section, key) in _NOT_SETTINGS:
                raise SettingsError(f"{path}: [{section}] {key} is not a setting: "
                                    f"{_NOT_SETTINGS[(section, key)]}; remove this key")
            name = _KEYS.get((section, key))
            if name is None:
                raise SettingsError(f"{path}: unknown {'key' if section in _SECTIONS else 'section'} "
                                    f"[{section}]{' ' + key if section in _SECTIONS else ''}")
            try:
                changes[name] = _parse(section, key, name, value)
            except SettingsError as exc:
                raise SettingsError(f"{path}: {exc}") from None
    values = replace(values, **changes)  # type: ignore[arg-type]
    if 0 < values.max_total_size_mb < values.max_file_size_mb:
        raise SettingsError(
            f"{path}: [recording] max_total_size_mb: must be 0 (unlimited) or at least"
            f" max_file_size_mb ({values.max_file_size_mb}), got {values.max_total_size_mb}")
    return values


def load_settings(data: DataFolder, protocol: str | None = None) -> Settings:
    """The settings of ``protocol``: ``settings.ini`` with ``<p>.ini`` on top."""
    values = read_settings(data.settings_file)
    if protocol is not None:
        values = read_settings(data.protocol_settings_path(protocol), values)
    return values


def _parse(section: str, key: str, name: str, value: str) -> object:
    where = f"[{section}] {key}"
    if name == "bind_ip":
        try:
            address = ipaddress.IPv4Address(value)
        except ipaddress.AddressValueError:
            raise SettingsError(f"{where}: expected an IPv4 address, got '{value}'") from None
        if address.is_multicast:
            raise SettingsError(f"{where}: multicast addresses are not supported, got '{value}'")
        return str(address)
    if name in ("refresh_rate_hz", "no_data_timeout_seconds"):
        try:
            number = float(value)
        except ValueError:
            raise SettingsError(f"{where}: expected a number, got '{value}'") from None
        if not math.isfinite(number) or number <= 0:
            raise SettingsError(f"{where}: must be a finite number greater than 0, got '{value}'")
        return number
    try:
        integer = int(value)
    except ValueError:
        raise SettingsError(f"{where}: expected an integer, got '{value}'") from None
    if name == "max_total_size_mb":
        if integer < 0:
            raise SettingsError(f"{where}: must not be negative, got {integer}")
    elif integer <= 0:
        raise SettingsError(f"{where}: must be greater than 0, got {integer}")
    return integer


def parse_port(text: str) -> int:
    """A port number from the command line; ``ValueError`` with the reason otherwise."""
    try:
        port = int(text)
    except ValueError:
        raise ValueError(f"not a port: {text!r}") from None
    if not 1 <= port <= 65535:
        raise ValueError(f"a port is 1-65535, not {port}")
    return port


def parse_ports(text: str) -> list[int]:
    """``5005`` or ``5005,5006`` (no port twice)."""
    ports = [parse_port(part.strip()) for part in text.split(",") if part.strip()]
    if not ports:
        raise ValueError("--port needs a port number")
    if len(set(ports)) != len(ports):
        raise ValueError(f"a port is given twice: {text}")
    return ports


def run_name(protocol: str, port: int) -> str:
    """The name of a protocol on a port, which names its recordings: ``meter@5005``."""
    return f"{protocol}@{port}"


def split_run_name(name: str) -> tuple[str, int] | None:
    """``("meter", 5005)`` for ``meter@5005``; None for any other text."""
    match = RUN_NAME.fullmatch(name)
    if match is None or not 1 <= int(match.group("port")) <= 65535:
        return None
    return match.group("protocol"), int(match.group("port"))


@dataclass(frozen=True, slots=True)
class RunSpec:
    """One protocol on one port, as a command described it; or a port's unmatched session."""

    name: str  # meter@5005, or port-5005-unmatched
    port: int
    bind_ip: str
    settings: Settings
    sessions_directory: Path  # <data>/recordings/<name>
    command: str  # the command line that started it, for session.json
    protocol: str | None = None  # None: the unmatched session of the port
    parser_module: Path | None = None
    schema: Path | None = None  # the protocol's .ksy, when it is installed
    rules_file: Path | None = None  # None: no rules
    saved: tuple[str, int] | None = None  # the saved file and line that started it (lab.run, 1), D-21
    bare: bool = False  # a port without a protocol (D-23): every datagram is recorded as bytes

    @property
    def is_unmatched(self) -> bool:
        return self.protocol is None

    @property
    def data_root(self) -> Path:
        """The data folder of the run: ``sessions_directory`` is ``<data>/recordings/<name>``."""
        return self.sessions_directory.parent.parent

    @property
    def data_trash(self) -> Path:
        """The data folder's ``.trash`` (D-39), where this run's sessions go when they are not
        kept."""
        return self.data_root / TRASH_FOLDER

    def unmatched(self, port: int) -> RunSpec:
        """The unmatched session of ``port``, with this run's settings (D-26: the first
        protocol named for the port gives them)."""
        from sirr.run.shared import unmatched_name

        name = unmatched_name(port)
        return RunSpec(name, port, self.bind_ip, self.settings, self.sessions_directory.with_name(name),
                       self.command, saved=self.saved)


def build_runs(data: DataFolder, protocols: list[str], ports: list[int], rules: str | None,
               command: str, saved: tuple[str, int] | None = None) -> list[RunSpec]:
    """The runs of ``sirr run P... --port N[,M]``: every protocol on every port, in the
    order of the command. ``rules`` selects ``<rules>.rules.ini`` of each protocol.

    Raises ``RunError`` for a protocol that is not installed or has no parser, a
    rules file that does not exist, or a protocol named twice; ``SettingsError``
    for a settings file that does not load.
    """
    if len(set(protocols)) != len(protocols):
        twice = next(p for p in protocols if protocols.count(p) > 1)
        raise RunError(f"{twice} is given twice")
    base = read_settings(data.settings_file)
    runs = []
    for protocol in protocols:
        folder = data.protocol_folder(protocol)
        if not folder.is_dir():
            known = ", ".join(data.protocol_names()) or "none"
            raise RunError(f"there is no protocol {protocol!r} in {data.protocols} (there are: {known})")
        try:
            parser_module = protocol_parser(folder)
        except LibraryError as exc:
            raise RunError(str(exc)) from exc
        schema = folder / f"{protocol}.ksy"
        rules_file = rules_file_of(data, protocol, rules)
        settings = read_settings(data.protocol_settings_path(protocol), base)
        for port in ports:
            name = run_name(protocol, port)
            runs.append(RunSpec(name, port, settings.bind_ip, settings, data.recordings / name, command,
                                protocol, parser_module, schema if schema.is_file() else None, rules_file, saved))
    return runs


def build_port_runs(data: DataFolder, ports: list[int], command: str,
                    saved: tuple[str, int] | None = None) -> list[RunSpec]:
    """The runs of ``sirr run --port N[,M]`` without a protocol (D-23): one ``port-N-unmatched``
    session per port, with the settings of ``settings.ini``; every datagram is recorded as bytes."""
    from sirr.run.shared import unmatched_name

    settings = read_settings(data.settings_file)
    return [RunSpec(unmatched_name(port), port, settings.bind_ip, settings,
                    data.recordings / unmatched_name(port), command, saved=saved, bare=True)
            for port in ports]


def rules_file_of(data: DataFolder, protocol: str, rules: str | None) -> Path | None:
    """The rules file a run uses: ``<rules>.rules.ini`` of the protocol when ``rules`` is
    given (an error when it does not exist), else ``<p>.rules.ini`` when it exists."""
    if rules is None:
        own = data.rules_path(protocol)
        return own if own.is_file() else None
    chosen = data.rules_path(protocol, rules)
    if not chosen.is_file():
        files = sorted(path.name[:-len(RULES_SUFFIX)] for path in data.rules_files(protocol))
        listed = ", ".join(files) or "none"
        raise RunError(f"{protocol} has no rules file {rules!r} ({chosen.name} in {chosen.parent}; "
                       f"there are: {listed})")
    return chosen


# The characters of a word that needs no quotes: the same as shlex.quote's.
_PLAIN_WORD = re.compile(r"[\w@%+=:,./-]+", re.ASCII)
# The quote characters PowerShell ends a '...' string with: ' and the typographic single quotes.
_POWERSHELL_QUOTES = re.compile("([\u0027\u2018\u2019\u201a\u201b])")


def powershell_quote(word: str) -> str:
    """``word`` as PowerShell reads it as one word: the words shlex leaves bare stay bare;
    another word is put in single quotes, with each quote character in it doubled."""
    if word and _PLAIN_WORD.fullmatch(word):
        return word
    return "'" + _POWERSHELL_QUOTES.sub(r"\1\1", word) + "'"


def command_line(words: list[str], windows: bool | None = None) -> str:
    """The command as the user can type it again: ``sirr run meter --port 5005``.

    On Windows (``windows`` is ``os.name == "nt"`` when not given) the quotes are those of
    PowerShell, the default terminal of VS Code there; elsewhere those of a POSIX shell
    (shlex.join). Only a word with a quote character differs between the two."""
    if windows is None:
        windows = os.name == "nt"
    if windows:
        return " ".join(powershell_quote(word) for word in ["sirr", *words])
    return shlex.join(["sirr", *words])

