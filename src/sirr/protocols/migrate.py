"""``sirr migrate``: a data folder of 0.18 and before moved to the model of 0.19 (D-24, D-27).

Until 0.18 a config (``configs/<name>.config.ini``) held the port, the settings
and the choice of a rules file (``rules/<name>.rules.ini``). Now a protocol is
its format and its rules, and the command gives the port (D-20). ``migrate``
turns each config into a saved run (``saved/<name>.run``, one line:
``<protocol> --port <port> [--rules <name>]``, D-21), moves its rules file next
to its protocol, writes the settings that differ from the defaults to
``protocols/<p>/<p>.ini``, and moves ``configs/`` and ``rules/`` to
``.trash/<time>-migrate/``. Recordings are not touched; they stay readable.

Configs are read with ``configparser`` alone, so folders of 0.7 to 0.18 migrate
in one step: the protocol comes from ``protocol = NAME`` or from the protocol
folder in a ``parser_module`` path, the rules file from ``[rules] file`` or from
the config's name. Nothing is read with the run description.
"""

from __future__ import annotations

import configparser
import re
import shutil
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

from sirr.protocols.library import RULES_SUFFIX, DataFolder, config_name
from sirr.run.runspec import Settings

TRASH_SUFFIX = "migrate"
_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]*")
# Config keys that become settings, with the Settings field they fill.
_SETTING_KEYS: dict[tuple[str, str], str] = {
    ("network", "bind_ip"): "bind_ip",
    ("processing", "queue_capacity"): "queue_capacity",
    ("monitor", "refresh_rate_hz"): "refresh_rate_hz",
    ("monitor", "no_data_timeout_seconds"): "no_data_timeout_seconds",
    ("monitor", "array_collapse_threshold"): "array_collapse_threshold",
    ("recording", "max_file_size_mb"): "max_file_size_mb",
    ("recording", "max_total_size_mb"): "max_total_size_mb",
    ("recording", "queue_capacity"): "recording_queue_capacity",
}


class MigrationNeeded(Exception):
    """The data folder still has ``configs/``: every command but ``sirr migrate`` stops."""

    def __init__(self, data: DataFolder) -> None:
        super().__init__(f"the data folder {data.root} is from a version before 0.19 (it has configs/): "
                         "run sirr migrate first (sirr migrate --dry-run shows what it changes)")


def needs_migration(data: DataFolder) -> bool:
    return data.configs.is_dir()


@dataclass(slots=True)
class OldConfig:
    """What ``migrate`` reads from one config of 0.18 and before."""

    name: str
    path: Path
    protocol: str | None
    port: int | None
    rules_file: Path | None  # the file the config used, when it exists
    settings: dict[str, str] = field(default_factory=dict)  # Settings field -> value as written
    problems: list[str] = field(default_factory=list)

    @property
    def line(self) -> str | None:
        """The saved line: ``<protocol> --port <port> [--rules <name>]``; None when it cannot be made."""
        if self.protocol is None or self.port is None:
            return None
        words = [self.protocol, "--port", str(self.port)]
        if self.rules_name is not None:
            words += ["--rules", self.rules_name]
        return " ".join(words)

    @property
    def rules_name(self) -> str | None:
        """The name the rules file gets in the protocol's folder (None: the protocol's own)."""
        if self.rules_file is None or self.protocol is None or self.name == self.protocol:
            return None
        return self.name


def read_old_config(data: DataFolder, path: Path) -> OldConfig:
    name = config_name(path)
    parser = configparser.ConfigParser(interpolation=None)
    old = OldConfig(name, path, None, None, None)
    try:
        with path.open(encoding="utf-8-sig") as file:
            parser.read_file(file)
    except (OSError, UnicodeDecodeError, configparser.Error) as exc:
        old.problems.append(f"cannot read it: {exc}")
        return old
    protocol = parser.get("decoder", "protocol", fallback="").strip()
    if not protocol:
        module = parser.get("decoder", "parser_module", fallback="")
        match = re.search(r"protocols[/\\](" + _NAME.pattern + r")[/\\]parser[/\\]", module)
        protocol = match.group(1) if match else ""
    if protocol and data.protocol_folder(protocol).is_dir():
        old.protocol = protocol
    elif protocol:
        old.problems.append(f"its protocol {protocol!r} is not installed")
    else:
        old.problems.append("it names no protocol of the data folder")
    try:
        port = parser.getint("network", "port")
        if 1 <= port <= 65535:
            old.port = port
        else:
            old.problems.append(f"its port {port} is not 1-65535")
    except (configparser.Error, ValueError):
        old.problems.append("it has no port")
    named = parser.get("rules", "file", fallback="").strip()
    if named:
        candidate = Path(named).expanduser()
        if not candidate.is_absolute():
            candidate = (path.resolve().parent / candidate).resolve()
        if candidate.is_file():
            old.rules_file = candidate
        else:
            old.problems.append(f"its rules file {named} does not exist")
    else:
        conventional = data.root / "rules" / f"{name}{RULES_SUFFIX}"
        if conventional.is_file():
            old.rules_file = conventional
    for (section, key), setting in _SETTING_KEYS.items():
        if parser.has_option(section, key):
            old.settings[setting] = parser.get(section, key).strip()
    return old


def old_configs(data: DataFolder) -> list[OldConfig]:
    if not data.configs.is_dir():
        return []
    paths = sorted(path for path in data.configs.glob("*.ini") if path.is_file())
    return [read_old_config(data, path) for path in paths]


@dataclass(slots=True)
class Plan:
    """What ``migrate`` does; ``lines`` is the report, in order."""

    lines: list[str] = field(default_factory=list)
    saved: dict[str, str] = field(default_factory=dict)  # saved/<name>.run -> its line
    rules: dict[Path, Path] = field(default_factory=dict)  # rules file -> its new place
    protocol_settings: dict[str, dict[str, str]] = field(default_factory=dict)  # <p>.ini: the settings that differ
    problems: list[str] = field(default_factory=list)


def plan(data: DataFolder) -> Plan:
    """The changes for the configs of ``data``; nothing is changed."""
    result = Plan()
    defaults = Settings()
    by_protocol: dict[str, list[tuple[str, dict[str, str]]]] = {}  # protocol -> (config, differing settings)
    for old in old_configs(data):
        if old.problems:
            result.problems.append(f"{old.path.name}: {'; '.join(old.problems)}; no saved run was made")
        line = old.line
        if line is None:
            continue
        result.saved[old.name] = line
        result.lines.append(f"saved/{old.name}.run: {line}")
        if old.rules_file is not None and old.protocol is not None:
            target = data.rules_path(old.protocol, old.rules_name)
            if target.exists() and target.resolve() != old.rules_file.resolve():
                result.problems.append(f"{old.rules_file.name}: {target} exists already; the file stays in "
                                       f"the trash with the others")
            else:
                result.rules[old.rules_file] = target
                result.lines.append(f"{old.rules_file.relative_to(data.root).as_posix()} -> "
                                    f"{target.relative_to(data.root).as_posix()}")
        if old.protocol is not None:
            by_protocol.setdefault(old.protocol, []).append((old.name, _differing(old.settings, defaults)))
    # The settings of a protocol: those of the config named like it, else of the first config;
    # every other config of the protocol whose settings differ is reported (D-24).
    for protocol, configs in by_protocol.items():
        chosen_name, differing = next(((name, values) for name, values in configs if name == protocol), configs[0])
        for name, values in configs:
            if values != differing:
                result.problems.append(
                    f"{name} and {chosen_name} are both {protocol} and their settings differ; "
                    f"protocols/{protocol}/{protocol}.ini takes {chosen_name}'s "
                    f"({_shown(differing) or 'the defaults'}), {name}'s were {_shown(values) or 'the defaults'}")
        if not differing:
            continue
        try:
            _settings(differing)  # the values must be ones a settings file takes
        except ValueError as exc:
            result.problems.append(f"{chosen_name}: {exc}; its settings were not kept")
            continue
        result.protocol_settings[protocol] = differing
        result.lines.append(f"protocols/{protocol}/{protocol}.ini: {_shown(differing)}")
    result.lines.append("configs/ and rules/ -> .trash/<time>-migrate/")
    result.lines.append("recordings/ stays as it is; old sessions still open")
    return result


def _differing(written: dict[str, str], defaults: Settings) -> dict[str, str]:
    """The settings whose written value is not the default."""
    differing = {}
    for setting, text in written.items():
        default = getattr(defaults, setting)
        try:
            same = float(text) == float(default) if setting != "bind_ip" else text == default
        except ValueError:
            same = False
        if not same:
            differing[setting] = text
    return differing


def _settings(differing: dict[str, str]) -> Settings:
    """``Settings`` with the differing values applied; ``ValueError`` for a value that is not one."""
    from dataclasses import replace

    values: dict[str, object] = {}
    for setting, text in differing.items():
        if setting == "bind_ip":
            values[setting] = text
        elif setting in ("refresh_rate_hz", "no_data_timeout_seconds"):
            values[setting] = float(text)
        else:
            values[setting] = int(text)
    return replace(Settings(), **values)  # type: ignore[arg-type]


def protocol_settings_text(protocol: str, differing: dict[str, str]) -> str:
    """The ``<p>.ini`` of a migrated protocol: only the settings its config changed."""
    by_section: dict[str, list[str]] = {}
    for (section, key), setting in _SETTING_KEYS.items():
        if setting in differing:
            by_section.setdefault(section, []).append(f"{key} = {differing[setting]}")
    head = (f"; Settings that the protocol {protocol} changes, taken by sirr migrate from its config\n"
            f"; of 0.18. Each line replaces the line of settings.ini for this protocol.\n")
    return head + "".join(f"\n[{section}]\n" + "\n".join(lines) + "\n" for section, lines in by_section.items())


def _shown(settings: dict[str, str]) -> str:
    return ", ".join(f"{key} = {value}" for key, value in settings.items())


def migrate(data: DataFolder, dry_run: bool = False) -> Plan:
    """Apply the plan (unless ``dry_run``); returns it with its report."""
    result = plan(data)
    if dry_run:
        return result
    data.saved.mkdir(parents=True, exist_ok=True)
    for name, line in result.saved.items():
        path = data.saved / f"{name}.run"
        with path.open("a", encoding="utf-8") as file:
            file.write(line + "\n")
    for source, target in result.rules.items():
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(source, target)
    for protocol, differing in result.protocol_settings.items():
        data.protocol_settings_path(protocol).write_text(protocol_settings_text(protocol, differing),
                                                          encoding="utf-8")
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    trash = data.root / ".trash" / f"{stamp}-{TRASH_SUFFIX}"
    counter = 2
    while trash.exists():
        trash = data.root / ".trash" / f"{stamp}-{TRASH_SUFFIX}-{counter}"
        counter += 1
    trash.mkdir(parents=True)
    for folder in (data.configs, data.root / "rules"):
        if folder.is_dir():
            shutil.move(str(folder), trash / folder.name)
    result.lines.append(f"Moved configs/ and rules/ to {trash}")
    return result
